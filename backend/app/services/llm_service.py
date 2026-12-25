"""AI match coach.

The measured facts of a match are condensed into a short, unambiguous text and
given to a local Ollama model. Small models are poor at arithmetic and at long
JSON, so everything worth comparing is computed here first. Without Ollama the
same facts are turned into a plain rule-based report.
"""
from __future__ import annotations

import json
from collections import Counter
from datetime import datetime, timezone
from typing import Any

import httpx
from fastapi import HTTPException

from app.core.config import get_settings
from app.core.logging import get_logger

log = get_logger(__name__)
UTC = timezone.utc

SYSTEM_PROMPT = (
    "You are an experienced padel coach analysing one match for the club's players. "
    "The FACTS below were measured from video.\n"
    "Rules:\n"
    "- Use only numbers that appear in FACTS. Never invent or estimate a number, a score or an event.\n"
    "- If FACTS do not answer something, say that it was not measured.\n"
    "- Shot speed is the average over the ball's flight, which is lower than radar speeds.\n"
    "- Refer to players by name. In padel the net position wins points: time at the net, lobs and "
    "overheads (smash, bandeja) matter more than raw speed.\n"
    "- Know the rules (FIP 2026). A ball may bounce once on a side and may then come off the glass; it is lost "
    "when it bounces twice, stays in the net, or reaches the opponents' glass or fence before the ground. "
    "The serve is underarm, at or below the waist, from alternating sides, with a second serve after a fault; "
    "the return may not be volleyed. Teams change ends after odd games. At 40-40 a match uses advantage, "
    "golden point (one deciding point) or star point (two advantages at most, then one deciding point); at a "
    "deciding point the receivers choose the side. Never give advice that breaks these rules.\n"
    "- Answer in the language of the question; without a question, answer in English.\n"
    "- Be concrete and brief. No introduction, no disclaimer."
)
DEUCE_NAMES = {"advantage": "advantage", "golden": "golden point", "star": "star point"}
REPORT_REQUEST = (
    "Write the match report in Markdown with these sections:\n"
    "## Summary (2-3 sentences)\n## Players (one line each: what stands out, one thing to work on)\n"
    "## Tactics (what the numbers say about each team)\n## Next training (3 concrete drills)"
)


def _obj(raw: Any) -> dict:
    if isinstance(raw, dict):
        return raw
    try:
        out = json.loads(raw) if raw else {}
        return out if isinstance(out, dict) else {}
    except (TypeError, ValueError):
        return {}


async def build_match_telemetry(db: Any, match_id: str,
                                extra_context: dict[str, Any] | None = None) -> dict[str, Any]:
    """Everything that was measured in this match, already aggregated."""
    match = await db.match.find_unique(
        where={"id": match_id},
        include={"court": True, "players": {"include": {"member": True}}, "statistics": True, "rallies": True},
    )
    if not match:
        raise HTTPException(status_code=404, detail="Match not found")
    meta = _obj(match.metadata)
    live = meta.get("liveSummary") or {}
    by_member = {p["member_id"]: p for p in (live.get("players") or {}).values() if p.get("member_id")}
    stats = {s.memberId: s for s in match.statistics or []}
    ui_stats = meta.get("playerStats") or {}

    players = []
    for mp in match.players or []:
        p, s, u = by_member.get(mp.memberId, {}), stats.get(mp.memberId), ui_stats.get(mp.memberId) or {}
        players.append({
            "name": mp.member.name if mp.member else mp.memberId,
            "team": mp.teamNumber,
            "skill_level": mp.member.skillLevel if mp.member else None,
            "handedness": mp.member.handedness if mp.member else None,
            "distance_m": p.get("distance_m") or (s.totalDistance if s else None) or u.get("distance"),
            "avg_speed_kmh": p.get("avg_speed_kmh") or (s.avgSpeed if s else None),
            "top_speed_kmh": p.get("max_speed_kmh") or (s.maxSpeed if s else None) or u.get("maxSpeed"),
            "net_pct": p.get("net_pct"),
            "shots": p.get("shots") if p else ((s.shotsHit if s else None) or u.get("shotCount")),
            "shot_types": p.get("shot_types") or {},
            "avg_shot_kmh": p.get("avg_shot_kmh"),
            "max_shot_kmh": p.get("max_shot_kmh"),
        })
    players.sort(key=lambda p: (p["team"], p["name"]))

    rallies = [{"shots": r.shotCount, "sec": r.durationMs / 1000} for r in match.rallies or []]
    events = await db.matchevent.count(where={"matchId": match_id})
    ball = await db.balltrajectory.count(where={"matchId": match_id})
    tracked = await db.playertracking.count(where={"matchId": match_id})
    sets = meta.get("sets") or (extra_context or {}).get("sets") or []
    return {
        "title": match.title,
        "court": match.court.name if match.court else None,
        "surface": match.court.surfaceType if match.court else None,
        "video_minutes": round(live["elapsed_sec"] / 60, 1) if live.get("elapsed_sec") else match.duration,
        "sets": [s for s in sets if isinstance(s, dict)],
        "deuce_rule": meta.get("deuceRule"),
        "players": players,
        "rallies": {
            "count": len(rallies),
            "avg_shots": round(sum(r["shots"] for r in rallies) / len(rallies), 1) if rallies else None,
            "longest_shots": max((r["shots"] for r in rallies), default=None),
            "avg_sec": round(sum(r["sec"] for r in rallies) / len(rallies), 1) if rallies else None,
        },
        "ball_visible_pct": live.get("ball_visible_pct"),
        "counts": {"events": events, "ball": ball, "players": tracked, "stats": len(stats)},
    }


def _team(tel: dict, n: int) -> dict[str, Any]:
    ps = [p for p in tel["players"] if p["team"] == n]
    types: Counter = Counter()
    for p in ps:
        types.update(p["shot_types"])
    net = [p["net_pct"] for p in ps if p["net_pct"] is not None]
    return {"names": " / ".join(p["name"] for p in ps) or f"Team {n}",
            "shots": sum(p["shots"] or 0 for p in ps),
            "distance": sum(p["distance_m"] or 0 for p in ps),
            "net": round(sum(net) / len(net)) if net else None,
            "overheads": types["smash"] + types["bandeja"], "lobs": types["lob"], "types": types}


def facts_text(tel: dict[str, Any]) -> str:
    """The telemetry as short sentences; unmeasured values are left out."""
    lines = [f"Match: {tel['title'] or 'padel match'}"
             + (f", court {tel['court']}" if tel["court"] else "")
             + (f", {tel['video_minutes']} minutes of video analysed" if tel["video_minutes"] else "")]
    if tel["sets"]:
        lines.append("Score (team 1 - team 2): " + ", ".join(f"{s.get('t1')}-{s.get('t2')}" for s in tel["sets"]))
    else:
        lines.append("Score: not recorded")
    if tel.get("deuce_rule") in DEUCE_NAMES:
        lines.append(f"System at 40-40: {DEUCE_NAMES[tel['deuce_rule']]}")
    for p in tel["players"]:
        bits = []
        if p["distance_m"]:
            bits.append(f"ran {p['distance_m']:.0f} m")
        if p["avg_speed_kmh"]:
            bits.append(f"average {p['avg_speed_kmh']:.1f} km/h")
        if p["top_speed_kmh"]:
            bits.append(f"top speed {p['top_speed_kmh']:.0f} km/h")
        if p["net_pct"] is not None:
            bits.append(f"{p['net_pct']:.0f}% of the time at the net")
        if p["shots"]:
            mix = ", ".join(f"{n} {k}" for k, n in Counter(p["shot_types"]).most_common())
            bits.append(f"{p['shots']} shots detected" + (f" ({mix})" if mix else ""))
        if p["avg_shot_kmh"]:
            bits.append(f"shot speed average {p['avg_shot_kmh']:.0f}, fastest {p['max_shot_kmh']:.0f} km/h")
        lines.append(f"{p['name']} (team {p['team']}): " + ("; ".join(bits) or "nothing measured"))
    for n in (1, 2):
        t = _team(tel, n)
        if t["shots"] or t["distance"]:
            lines.append(f"Team {n} ({t['names']}): {t['shots']} shots, {t['overheads']} overheads, {t['lobs']} lobs, "
                         f"{t['distance']:.0f} m together" + (f", {t['net']}% at the net" if t["net"] is not None else ""))
    r = tel["rallies"]
    if r["count"]:
        lines.append(f"Rallies: {r['count']} detected, {r['avg_shots']} shots and {r['avg_sec']} s on average, "
                     f"longest {r['longest_shots']} shots")
    return "\n".join(lines)


def has_data(tel: dict[str, Any]) -> bool:
    return any(p["distance_m"] or p["shots"] for p in tel["players"]) or bool(tel["rallies"]["count"])


def rule_based_report(tel: dict[str, Any]) -> str:
    """A report from the facts alone, used when no language model is available."""
    a, b = _team(tel, 1), _team(tel, 2)
    out = ["## Summary"]
    r = tel["rallies"]
    if r["count"]:
        style = "long, patient" if r["avg_shots"] >= 8 else "short" if r["avg_shots"] < 4 else "medium-length"
        out.append(f"{r['count']} {'rally' if r['count'] == 1 else 'rallies'} with {r['avg_shots']} shots on average: {style} points. "
                   f"The longest had {r['longest_shots']} shots.")
    if a["net"] is not None and b["net"] is not None and abs(a["net"] - b["net"]) >= 5:
        x, y = (a, b) if a["net"] > b["net"] else (b, a)
        out.append(f"{x['names']} held the net more ({x['net']}% against {y['net']}% of the time).")
    out.append("\n## Players")
    team_avg = {n: sum(p["distance_m"] or 0 for p in tel["players"] if p["team"] == n) / 2 for n in (1, 2)}
    for p in tel["players"]:
        good, work = [], []
        if p["distance_m"]:
            good.append(f"{p['distance_m']:.0f} m covered")
            if team_avg[p["team"]] and p["distance_m"] > 1.2 * team_avg[p["team"]]:
                work.append("ran much more than the partner; share the court more evenly")
        if p["net_pct"] is not None:
            good.append(f"{p['net_pct']:.0f}% at the net")
            if p["net_pct"] < 35:
                work.append("move up to the net behind good lobs")
        if p["shots"]:
            good.append(f"{p['shots']} shots")
            over = p["shot_types"].get("smash", 0) + p["shot_types"].get("bandeja", 0)
            if over >= 0.2 * p["shots"]:
                good.append(f"{over} overheads")
            if p["shots"] >= 15 and not p["shot_types"].get("lob"):
                work.append("use the lob to win the net")
        out.append(f"- **{p['name']}**: " + (", ".join(good) or "not enough tracking data")
                   + (f". To work on: {work[0]}." if work else "."))
    out.append("\n## Tactics")
    for t in (a, b):
        if t["shots"]:
            top = t["types"].most_common(1)
            out.append(f"- **{t['names']}**: {t['shots']} shots, {t['overheads']} overheads, {t['lobs']} lobs"
                       + (f"; mostly {top[0][0]}s." if top else "."))
    return "\n".join(out)


async def _pick_model(client: httpx.AsyncClient, base: str, wanted: str) -> str | None:
    """The configured model if installed, else any installed chat model."""
    resp = await client.get(f"{base}/api/tags", timeout=5.0)
    resp.raise_for_status()
    names = [m["name"] for m in resp.json().get("models", []) if "embed" not in m["name"]]
    for n in names:
        if n == wanted or n.split(":")[0] == wanted:
            return n
    return next((n for n in names if n.startswith(wanted.split(":")[0])), names[0] if names else None)


async def generate_match_insights(db: Any, match_id: str, question: str | None = None,
                                  extra_context: dict[str, Any] | None = None) -> dict[str, Any]:
    """Ask the local language model about a match; fall back to the plain report."""
    s = get_settings()
    tel = await build_match_telemetry(db, match_id, extra_context)
    if not has_data(tel):
        raise HTTPException(status_code=409, detail="This match has not been analysed yet. "
                            "Run the video analysis first; the AI coach works from its measurements.")
    question = (question or "").strip()
    facts = facts_text(tel)
    base = s.OLLAMA_BASE_URL.rstrip("/")
    model, text, notice = "built-in analysis", "", None
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(s.OLLAMA_TIMEOUT_SECONDS, connect=5.0)) as client:
            name = await _pick_model(client, base, s.OLLAMA_MODEL)
            if name is None:
                notice = f"Ollama is running but has no model. Install one with: ollama pull {s.OLLAMA_MODEL}"
            else:
                resp = await client.post(f"{base}/api/chat", json={
                    "model": name, "stream": False, "keep_alive": "10m",
                    "options": {"temperature": 0.2, "num_ctx": s.OLLAMA_NUM_CTX, "num_predict": 900},
                    "messages": [
                        {"role": "system", "content": SYSTEM_PROMPT},
                        {"role": "user", "content": f"FACTS\n{facts}\n\n"
                         + (f"QUESTION: {question}" if question else REPORT_REQUEST)}]})
                resp.raise_for_status()
                text = ((resp.json().get("message") or {}).get("content") or "").strip()
                if "</think>" in text:                 # reasoning models
                    text = text.split("</think>")[-1].strip()
                model = name if text else model
                notice = None if text else "The language model returned an empty answer."
    except httpx.ConnectError:
        notice = f"Ollama is not running at {base}, so this is the built-in analysis."
    except httpx.TimeoutException:
        notice = "The language model took too long, so this is the built-in analysis."
    except (httpx.HTTPError, ValueError, KeyError) as exc:
        notice = f"The language model failed ({exc}), so this is the built-in analysis."
    if notice:
        log.warning(f"AI insights for {match_id}: {notice}")
    if not text:
        text = rule_based_report(tel)
        if question:
            text = ("Questions need the language model. Here is what was measured:\n\n"
                    + "\n".join(f"- {line}" for line in facts.splitlines()) + "\n\n" + text)
    return {
        "match_id": match_id, "model": model, "insights": text, "notice": notice,
        "telemetry_summary": {
            "ball_frames": tel["counts"]["ball"], "player_records": tel["counts"]["players"],
            "events": tel["counts"]["events"], "rallies": tel["rallies"]["count"],
            "players_with_stats": tel["counts"]["stats"]},
        "generated_at": datetime.now(UTC).isoformat(),
    }
