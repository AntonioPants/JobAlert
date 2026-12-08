"""Notifications. run.py calls ``notify.send(jobs)`` and gets the delivered job ids.

Telegram is the main channel. If it is configured, its result decides which jobs
count as delivered; the optional e-mail digest is sent alongside as a bonus.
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


def send(jobs: Sequence[Job]) -> list[str]:
    jobs = list(jobs)
    if not jobs:
        return []
    digest_over = int((load_profile().get("notify") or {}).get("digest_over", 5))
    tg = telegram.configured()
    mail = email.configured()
    if not tg and not mail:
        log.warning("no notification channel configured (set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID)")
        return []
    delivered: list[str] = []
    if tg:
        delivered = telegram.send(jobs, digest_over=digest_over)
    if mail:
        mailed = email.send(jobs)
        if not tg:
            delivered = mailed
    return delivered


__all__ = ["send"]
