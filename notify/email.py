"""Optional e-mail digest via Resend (https://resend.com/docs/api-reference/emails/send-email).

Settings: RESEND_API_KEY, ALERT_EMAIL_TO, ALERT_EMAIL_FROM
(ALERT_EMAIL_FROM defaults to Resend's test sender onboarding@resend.dev, which can
only send to the address of your Resend account).
"""

from __future__ import annotations

import html
import logging
import os
from collections.abc import Sequence

import requests

from core.models import Job

log = logging.getLogger("notify.email")
API = "https://api.resend.com/emails"


def configured() -> bool:
    return bool(os.environ.get("RESEND_API_KEY") and os.environ.get("ALERT_EMAIL_TO"))


def render(jobs: Sequence[Job]) -> str:
    e = html.escape
    rows = []
    for job in jobs:
        reasons = "<br>".join(e(r) for r in (getattr(job, "match_reasons", None) or [])[:4])
        score = getattr(job, "score", None)
        rows.append(
            f'<tr><td style="padding:8px 0;border-bottom:1px solid #ddd">'
            f'<a href="{e(job.url, quote=True)}"><b>{e(job.title)}</b></a><br>'
            f"{e(job.company)} · {e(job.location)} · score {score if score is not None else '?'}<br>"
            f'<span style="color:#555;font-size:13px">{reasons}</span></td></tr>'
        )
    return f'<table style="font-family:sans-serif;max-width:640px">{"".join(rows)}</table>'


def send(jobs: Sequence[Job], *, session: requests.Session | None = None) -> tuple[list[str], list[str]]:
    """Return confirmed and unconfirmed delivery IDs."""
    if not jobs:
        return [], []
    session = session or requests.Session()
    payload = {
        "from": os.environ.get("ALERT_EMAIL_FROM") or "Job alerts <onboarding@resend.dev>",
        "to": [a.strip() for a in os.environ["ALERT_EMAIL_TO"].split(",") if a.strip()],
        "subject": f"{len(jobs)} new matching job{'s' if len(jobs) != 1 else ''}",
        "html": render(jobs),
    }
    try:
        resp = session.post(API, json=payload, timeout=20,
                            headers={"Authorization": f"Bearer {os.environ['RESEND_API_KEY']}"})
    except requests.RequestException as exc:
        log.error("e-mail failed: %s", type(exc).__name__)
        return [], [job.id for job in jobs]
    if 200 <= resp.status_code < 300:
        log.info("e-mail: %d jobs sent", len(jobs))
        return [job.id for job in jobs], []
    log.error("Resend returned HTTP %s", resp.status_code)
    if 400 <= resp.status_code < 500 and resp.status_code != 408:
        return [], []
    return [], [job.id for job in jobs]
