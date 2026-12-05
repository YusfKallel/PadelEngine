"""Generate standalone HTML match reports (for email + download).

The report is a single self-contained HTML document (inline CSS, no external
assets). Style follows the IBM Carbon Dark palette used by the app so the
email reads like a natural extension of the live dashboard.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any


_CSS = """
<style>
  body {font-family: 'IBM Plex Sans', -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, Arial, sans-serif;
        margin: 0; padding: 0; background: #0d0d0d; color: #f4f4f4;}
  .wrap {max-width: 720px; margin: 0 auto; padding: 32px 24px;}
  h1 {font-size: 28px; margin: 0 0 8px 0; color: #ffffff;}
  h2 {font-size: 18px; margin: 32px 0 12px 0; color: #a6c8ff;
      padding-bottom: 6px; border-bottom: 1px solid #393939;}
  .muted {color: #8d8d8d; font-size: 13px;}
  .chip  {display:inline-block; padding:3px 10px; border-radius:999px;
          background:#0f62fe; color:#fff; font-size:12px; font-weight:600;}
  .card  {background:#161616; border:1px solid #262626;
          border-radius:10px; padding:16px 18px; margin: 10px 0;}
  .grid  {display:grid; grid-template-columns: repeat(4, 1fr); gap:12px;}
  .stat  {background:#161616; border:1px solid #262626; border-radius:10px;
          padding:14px 16px;}
  .stat .k {color:#8d8d8d; font-size:11px; text-transform:uppercase; letter-spacing:.5px;}
  .stat .v {font-size:22px; color:#fff; margin-top:4px; font-weight:600;}
  table {width:100%; border-collapse: collapse; margin-top:8px;}
  th, td {text-align:left; padding:10px 8px; border-bottom:1px solid #262626; font-size:14px;}
  th {color:#8d8d8d; font-weight:500; font-size:12px; text-transform:uppercase; letter-spacing:.5px;}
  .team1 {color:#78a9ff;}
  .team2 {color:#42be65;}
  .footer {margin-top:40px; padding-top:20px; border-top:1px solid #262626;
           color:#8d8d8d; font-size:12px; text-align:center;}
  a {color:#78a9ff;}
</style>
"""


def _fmt_duration(seconds: float | int | None) -> str:
    if not seconds:
        return "—"
    s = int(seconds)
    h, m, s = s // 3600, (s % 3600) // 60, s % 60
    return f"{h}h {m:02d}m" if h else f"{m}m {s:02d}s"


def render_match_report_html(
    *,
    match: dict[str, Any],
    players: list[dict[str, Any]],       # [{name, team, distance_m, max_speed_kmh, shots}]
    events: list[dict[str, Any]] | None = None,
    score: dict[str, Any] | None = None,
    app_url: str = "http://localhost:5173",
) -> str:
    """Build the full HTML report."""
    title    = match.get("title") or "Padel match"
    date     = match.get("date")  or datetime.now().strftime("%Y-%m-%d")
    location = match.get("location") or "—"
    duration = _fmt_duration(match.get("duration_sec") or match.get("duration"))

    # ── Team summaries
    t1 = [p for p in players if p.get("team") == 1]
    t2 = [p for p in players if p.get("team") == 2]

    total_distance = sum(p.get("distance_m", 0) for p in players)
    top_speed      = max((p.get("max_speed_kmh", 0) for p in players), default=0)
    total_shots    = sum(p.get("shots", 0) for p in players)

    events = events or []

    def _row(p: dict) -> str:
        cls = "team1" if p.get("team") == 1 else "team2"
        return (
            f"<tr>"
            f"<td><span class='{cls}'>●</span> {p.get('name','—')}</td>"
            f"<td>{round(p.get('distance_m', 0))} m</td>"
            f"<td>{round(p.get('max_speed_kmh', 0), 1)} km/h</td>"
            f"<td>{int(p.get('shots', 0))}</td>"
            f"</tr>"
        )

    rows = "".join(_row(p) for p in players) or (
        "<tr><td colspan='4' class='muted'>No per-player data captured.</td></tr>"
    )

    score_html = ""
    if score:
        s1 = score.get("team1_sets", score.get("scoreTeam1", 0))
        s2 = score.get("team2_sets", score.get("scoreTeam2", 0))
        score_html = (
            f"<div class='card'>"
            f"<span class='team1' style='font-size:24px; font-weight:700'>{s1}</span>"
            f"<span class='muted' style='margin:0 12px'>vs</span>"
            f"<span class='team2' style='font-size:24px; font-weight:700'>{s2}</span>"
            f"<div class='muted' style='margin-top:6px'>Final sets</div>"
            f"</div>"
        )

    events_html = ""
    if events:
        items = "".join(
            f"<tr><td>{e.get('t', '—')}</td><td>{e.get('type','—').replace('_',' ').title()}</td>"
            f"<td>{e.get('player','—')}</td></tr>"
            for e in events[-25:]
        )
        events_html = f"""
        <h2>Recent events</h2>
        <table>
          <tr><th>Time</th><th>Event</th><th>Player</th></tr>
          {items}
        </table>
        """

    return f"""<!doctype html>
<html><head><meta charset="utf-8"><title>{title} — Match report</title>{_CSS}</head>
<body><div class="wrap">
  <span class="chip">PadelEngine · Match report</span>
  <h1 style="margin-top:14px">{title}</h1>
  <div class="muted">{date} · {location} · Duration {duration}</div>

  {score_html}

  <h2>Match totals</h2>
  <div class="grid">
    <div class="stat"><div class="k">Total distance</div><div class="v">{round(total_distance)} m</div></div>
    <div class="stat"><div class="k">Top speed</div><div class="v">{round(top_speed,1)} km/h</div></div>
    <div class="stat"><div class="k">Shots tracked</div><div class="v">{total_shots}</div></div>
    <div class="stat"><div class="k">Players</div><div class="v">{len(players)}</div></div>
  </div>

  <h2>Per-player performance</h2>
  <table>
    <tr><th>Player</th><th>Distance</th><th>Top speed</th><th>Shots</th></tr>
    {rows}
  </table>

  {events_html}

  <div class="footer">
    Generated by PadelEngine · <a href="{app_url}">Open in app</a>
  </div>
</div></body></html>
"""


def render_plain_text_fallback(match: dict[str, Any], players: list[dict[str, Any]]) -> str:
    """Plain-text fallback for clients that can't render HTML."""
    lines = [
        f"{match.get('title') or 'Padel match'} — match report",
        f"Date: {match.get('date') or datetime.now().strftime('%Y-%m-%d')}",
        f"Duration: {_fmt_duration(match.get('duration_sec') or match.get('duration'))}",
        "",
        "Per-player performance:",
    ]
    for p in players:
        lines.append(
            f"  - {p.get('name','—')} (Team {p.get('team','?')}): "
            f"{round(p.get('distance_m',0))} m, "
            f"{round(p.get('max_speed_kmh',0),1)} km/h, "
            f"{int(p.get('shots',0))} shots"
        )
    lines.append("")
    lines.append("— PadelEngine")
    return "\n".join(lines)
