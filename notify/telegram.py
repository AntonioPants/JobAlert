"""Telegram notifications via the Bot API (https://core.telegram.org/bots/api#sendmessage).

Settings: TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID (README step 2).
Up to ``digest_over`` jobs -> one message per job; more -> digest message(s).
"""

from __future__ import annotations

import html
import logging
import os
import time
from urllib.parse import urlsplit
from collections.abc import Sequence

import requests

from core.models import Job

log = logging.getLogger("notify.telegram")

API = "https://api.telegram.org/bot{token}/sendMessage"
MAX_LEN = 4000  # Telegram limit is 4096 characters per message


def configured() -> bool:
    return bool(os.environ.get("TELEGRAM_BOT_TOKEN") and os.environ.get("TELEGRAM_CHAT_ID"))


def _reasons(job: Job) -> tuple[list[str], list[str]]:
    reasons = list(getattr(job, "match_reasons", None) or [])
    warnings = [r for r in reasons if r.startswith("⚠")]
    positives = [r for r in reasons if not r.startswith("⚠")]
    return positives[:2], warnings


def _score(job: Job) -> str:
    value = getattr(job, "score", None)
    return f"{value:.0f}" if isinstance(value, (int, float)) else "?"


def format_job(job: Job) -> str:
    e = html.escape
    positives, warnings = _reasons(job)
    lines = [
        f"<b>{e(job.title)}</b>",
        f"🏢 {e(job.company or '–')}",
        f"📍 {e(job.location or 'location unknown')}{' · remote possible' if job.remote else ''}",
        f"⭐ Score {_score(job)}/100",
    ]
    lines += [f"✅ {e(r)}" for r in positives]
    lines += [e(w) for w in warnings]
    lines.append(f'<a href="{e(job.url, quote=True)}">Open job ({e(job.source)})</a>')
    return "\n".join(lines)


def format_digest(jobs: Sequence[Job]) -> list[str]:
    """Digest text split into messages under Telegram's length limit."""
    e = html.escape
    header = f"<b>{len(jobs)} new matching jobs</b>\n"
    entries = []
    for i, job in enumerate(jobs, 1):
        positives, warnings = _reasons(job)
        detail = "; ".join(positives[:2])
        entry = (f'{i}. <a href="{e(job.url, quote=True)}">{e(job.title)}</a> ({_score(job)})\n'
                 f"   {e(job.company or '–')} · {e(job.location or '?')}")
        if detail:
            entry += f"\n   {e(detail)}"
        if warnings:
            entry += f"\n   {e(warnings[0])}"
        entries.append((job, entry))
    messages: list[str] = []
    current = header
    for _, entry in entries:
        if current.strip() != header.strip() and current and len(current) + len(entry) + 2 > MAX_LEN:
            messages.append(current.rstrip())
            current = ""
        current += entry + "\n\n"
    if current.strip():
        messages.append(current.rstrip())
    return messages


def _application_buttons(jobs: Sequence[Job]) -> dict | None:
    origin = os.environ.get("DASHBOARD_BASE_URL", "").strip().rstrip("/")
    try:
        parts = urlsplit(origin)
        if parts.scheme != "https" or not parts.hostname or parts.path or parts.username or parts.password or parts.query or parts.fragment:
            return None
    except ValueError:
        return None
    prefix = "Application helper" if len(jobs) == 1 else "Apply"
    return {"inline_keyboard": [
        [{"text": prefix if len(jobs) == 1 else f"{prefix}: {job.title[:42]}",
          "url": f"{origin}/jobs/{job.id}"}]
        for job in jobs
    ]}


def _send_text(text: str, session: requests.Session, jobs: Sequence[Job]) -> bool | None:
    """Return None when Telegram's delivery could not be confirmed."""
    token, chat = os.environ["TELEGRAM_BOT_TOKEN"], os.environ["TELEGRAM_CHAT_ID"]
    payload = {"chat_id": chat, "text": text, "parse_mode": "HTML", "disable_web_page_preview": True}
    buttons = _application_buttons(jobs)
    if buttons:
        payload["reply_markup"] = buttons
    for _ in range(3):
        try:
            resp = session.post(API.format(token=token), json=payload, timeout=20)
        except requests.RequestException as exc:
            log.warning("Telegram delivery is uncertain (%s)", type(exc).__name__)
            return None
        if resp.status_code == 429:  # flood control: wait as told
            try:
                wait = int((resp.json().get("parameters") or {}).get("retry_after", 5))
            except (TypeError, ValueError):
                wait = 5
            time.sleep(max(0, min(wait, 60)))
            continue
        try:
            result = resp.json()
            if resp.ok and isinstance(result, dict) and result.get("ok") is True:
                return True
        except ValueError:
            log.warning("Telegram returned an unreadable delivery response")
            return None
        # never log the URL: it contains the bot token
        log.error("Telegram returned HTTP %s", resp.status_code)
        if 400 <= resp.status_code < 500 and resp.status_code != 408 and isinstance(result, dict) and result.get("ok") is False:
            return False
        return None
    return False


def send(jobs: Sequence[Job], *, digest_over: int = 5, session: requests.Session | None = None) -> tuple[list[str], list[str]]:
    """Return confirmed and unconfirmed delivery IDs."""
    if not jobs:
        return [], []
    session = session or requests.Session()
    delivered: list[str] = []
    unknown: list[str] = []
    if len(jobs) <= digest_over:
        messages = [(format_job(job), [job]) for job in jobs]
    else:
        messages = []
        idx = 0
        for part in format_digest(jobs):
            count = part.count('<a href="')
            messages.append((part, list(jobs[idx: idx + count])))
            idx += count
    for text, chunk in messages:
        result = _send_text(text, session, chunk)
        if result is True:
            delivered.extend(job.id for job in chunk)
        elif result is None:
            unknown.extend(job.id for job in chunk)
    log.info("telegram: %d of %d jobs delivered", len(delivered), len(jobs))
    return delivered, unknown
