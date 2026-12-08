"""Notifications. run.py gets the delivered and optionally the unknown job IDs.

Telegram is the main channel. If it is configured, its result decides which jobs
count as delivered. The optional e-mail digest includes confirmed Telegram jobs.
Without Telegram, the e-mail result decides. With neither configured nothing is
delivered, so the jobs stay pending until a channel is set up.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence

from core.config import load_profile
from core.models import Job
from notify import email, telegram

log = logging.getLogger("notify")


def send(jobs: Sequence[Job]) -> list[str] | dict[str, list[str]]:
    jobs = list(jobs)
    if not jobs:
        return []
    digest_over = int((load_profile().get("notify") or {}).get("digest_over", 5))
    tg = telegram.configured()
    mail = email.configured()
    if not tg and not mail:
        log.warning("no notification channel configured (set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID)")
        return []
    if tg:
        delivered, unknown = telegram.send(jobs, digest_over=digest_over)
        if mail and delivered:
            confirmed = set(delivered)
            email.send([job for job in jobs if job.id in confirmed])
    else:
        delivered, unknown = email.send(jobs)
    if unknown:
        return {"delivered": delivered, "unknown": unknown}
    return delivered


__all__ = ["send"]
