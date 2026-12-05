"""SMTP email service.

Non-blocking SMTP sender using :mod:`aiosmtplib` when available, falling
back to stdlib :mod:`smtplib` run on a thread. Configured entirely via env:

    SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_PASSWORD,
    SMTP_USE_TLS (default 1), SMTP_USE_STARTTLS (default 1),
    SMTP_FROM        (e.g. "PadelEngine <reports@padelengine.app>"),
    SMTP_DRY_RUN     (1 to log instead of send — useful for dev).

If nothing is configured, ``send_html_email`` silently returns
``{"delivered": False, "dry_run": True}`` — callers should still consider
the share flow successful so the UI isn't blocked on infra.
"""
from __future__ import annotations

import asyncio
import os
import smtplib
from email.message import EmailMessage
from typing import Iterable

from loguru import logger


def _cfg() -> dict:
    return {
        "host"      : os.getenv("SMTP_HOST", ""),
        "port"      : int(os.getenv("SMTP_PORT", "587")),
        "user"      : os.getenv("SMTP_USER", ""),
        "password"  : os.getenv("SMTP_PASSWORD", ""),
        "from_"     : os.getenv("SMTP_FROM", "PadelEngine <no-reply@padelengine.local>"),
        "use_tls"   : os.getenv("SMTP_USE_TLS", "1") == "1",
        "starttls"  : os.getenv("SMTP_USE_STARTTLS", "1") == "1",
        "dry_run"   : os.getenv("SMTP_DRY_RUN", "").lower() in ("1", "true", "yes"),
        "timeout"   : int(os.getenv("SMTP_TIMEOUT", "15")),
    }


async def send_html_email(
    *,
    to: Iterable[str],
    subject: str,
    html: str,
    text_fallback: str | None = None,
    cc: Iterable[str] | None = None,
    attachments: list[tuple[str, bytes, str]] | None = None,
) -> dict:
    """Send a multipart HTML email. Returns ``{"delivered": bool, ...}``."""
    cfg = _cfg()
    recipients = [r.strip() for r in to if r and r.strip()]
    if not recipients:
        return {"delivered": False, "reason": "no_recipients"}

    # Dry-run / unconfigured: don't fail, just log.
    if cfg["dry_run"] or not cfg["host"]:
        logger.info(
            f"[email:dry-run] to={recipients} subject={subject!r} "
            f"(SMTP_HOST={'set' if cfg['host'] else 'unset'})"
        )
        return {"delivered": False, "dry_run": True, "recipients": recipients}

    msg = EmailMessage()
    msg["From"]    = cfg["from_"]
    msg["To"]      = ", ".join(recipients)
    if cc:
        msg["Cc"]  = ", ".join(cc)
    msg["Subject"] = subject
    msg.set_content(text_fallback or "This email contains an HTML payload.")
    msg.add_alternative(html, subtype="html")

    if attachments:
        for filename, blob, mime in attachments:
            maintype, _, subtype = mime.partition("/")
            msg.add_attachment(blob, maintype=maintype or "application",
                               subtype=subtype or "octet-stream", filename=filename)

    # Prefer aiosmtplib if installed, else thread-pool smtplib.
    try:
        import aiosmtplib  # type: ignore
        await aiosmtplib.send(
            msg,
            hostname=cfg["host"],
            port=cfg["port"],
            username=cfg["user"] or None,
            password=cfg["password"] or None,
            use_tls=cfg["use_tls"] and not cfg["starttls"],
            start_tls=cfg["starttls"],
            timeout=cfg["timeout"],
        )
        logger.info(f"[email] sent to={recipients} subject={subject!r}")
        return {"delivered": True, "recipients": recipients}
    except ImportError:
        pass
    except Exception as exc:  # noqa: BLE001
        logger.error(f"[email] aiosmtplib failed: {exc}")
        # fall through to smtplib retry

    def _send_sync() -> None:
        if cfg["use_tls"] and not cfg["starttls"]:
            srv = smtplib.SMTP_SSL(cfg["host"], cfg["port"], timeout=cfg["timeout"])
        else:
            srv = smtplib.SMTP(cfg["host"], cfg["port"], timeout=cfg["timeout"])
            if cfg["starttls"]:
                srv.starttls()
        try:
            if cfg["user"]:
                srv.login(cfg["user"], cfg["password"])
            srv.send_message(msg)
        finally:
            try: srv.quit()
            except Exception: pass

    try:
        await asyncio.get_event_loop().run_in_executor(None, _send_sync)
        logger.info(f"[email] sent (smtplib) to={recipients}")
        return {"delivered": True, "recipients": recipients}
    except Exception as exc:  # noqa: BLE001
        logger.error(f"[email] send failed: {exc}")
        return {"delivered": False, "error": str(exc)}
