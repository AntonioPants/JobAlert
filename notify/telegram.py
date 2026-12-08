"""Telegram notifications via the Bot API (https://core.telegram.org/bots/api#sendmessage).

Settings: TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID (README step 2).
Up to ``digest_over`` jobs -> one message per job; more -> digest message(s).
"""

from __future__ import annotations

import html
import logging
import os
import time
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
        if len(current) + len(entry) + 2 > MAX_LEN:
            messages.append(current.rstrip())
            current = ""
        current += entry + "\n\n"
    if current.strip():
        messages.append(current.rstrip())
    return messages


def _send_text(text: str, session: requests.Session) -> bool:
    token, chat = os.environ["TELEGRAM_BOT_TOKEN"], os.environ["TELEGRAM_CHAT_ID"]
    payload = {"chat_id": chat, "text": text, "parse_mode": "HTML", "disable_web_page_preview": True}
    for attempt in range(3):
        try:
            resp = session.post(API.format(token=token), json=payload, timeout=20)
        except requests.RequestException as exc:
            log.warning("Telegram request failed (%s), attempt %d", type(exc).__name__, attempt + 1)
            time.sleep(2 ** attempt)
            continue
        if resp.status_code == 429:  # flood control: wait as told
            wait = int((resp.json().get("parameters") or {}).get("retry_after", 5))
            time.sleep(min(wait, 60))
            continue
        if resp.ok and resp.json().get("ok"):
            return True
        # never log the URL: it contains the bot token
        log.error("Telegram rejected the message: HTTP %s %s", resp.status_code, resp.text[:300])
        if 400 <= resp.status_code < 500:
            return False
        time.sleep(2 ** attempt)
    return False


def send(jobs: Sequence[Job], *, digest_over: int = 5, session: requests.Session | None = None) -> list[str]:
    """Send jobs; returns the ids that were delivered."""
    if not jobs:
        return []
    session = session or requests.Session()
    delivered: list[str] = []
    if len(jobs) <= digest_over:
        for job in jobs:
            if _send_text(format_job(job), session):
                delivered.append(job.id)
    else:
        parts = format_digest(jobs)
        # a job counts as delivered if the message part containing it went out
        per_part: list[list[str]] = []
        idx = 0
        for part in parts:
            n = part.count('<a href="')
            per_part.append([j.id for j in jobs[idx: idx + n]])
            idx += n
        for part, ids in zip(parts, per_part):
            if _send_text(part, session):
                delivered.extend(ids)
    log.info("telegram: %d of %d jobs delivered", len(delivered), len(jobs))
    return delivered
