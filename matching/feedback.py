"""Small, weekly keyword adjustments from recorded application decisions."""

from __future__ import annotations

import logging
import os
from collections import Counter
from datetime import datetime, timedelta, timezone
from functools import lru_cache

log = logging.getLogger(__name__)


def adjustments(rows: list[tuple[str, str, str]], keywords: tuple[str, ...]) -> dict[str, int]:
    from matching.score import keyword_match

    evidence: Counter[str] = Counter()
    for title, description, status in rows:
        direction = {"applied": 1, "dismissed": -1}.get(status, 0)
        if direction == 0:
            continue
        title_l = f" {title.lower()} "
        text_l = f"{title_l}\n{description.lower()} "
        for keyword in keywords:
            if keyword_match(keyword, title_l, text_l):
                evidence[keyword] += direction
    return {
        keyword: max(-2, min(2, votes))
        for keyword, votes in evidence.items() if abs(votes) >= 2
    }


@lru_cache(maxsize=8)
def _load(week: datetime, keywords: tuple[str, ...]) -> dict[str, int]:
    import psycopg

    try:
        with psycopg.connect(os.environ["DATABASE_URL"], connect_timeout=5) as conn, conn.cursor() as cur:
            cur.execute(
                """SELECT j.title, j.description, latest.status
                   FROM (
                      SELECT DISTINCT ON (job_id) job_id, status
                      FROM job_feedback_events
                      WHERE recorded_at >= %s AND recorded_at < %s
                      ORDER BY job_id, recorded_at DESC, event_id DESC
                   ) AS latest
                   JOIN jobs AS j ON j.id = latest.job_id""",
                (week - timedelta(weeks=8), week),
            )
            return adjustments(cur.fetchall(), keywords)
    except psycopg.errors.UndefinedTable:
        log.warning("Keyword feedback unavailable: apply web/phase2.sql")
    except psycopg.Error as error:
        log.warning("Keyword feedback unavailable: %s", type(error).__name__)
    return {}


def weekly_adjustments(keywords: tuple[str, ...]) -> dict[str, int]:
    url = os.getenv("DATABASE_URL", "")
    if os.getenv("KEYWORD_FEEDBACK") != "1" or not url.startswith(("postgres://", "postgresql://")):
        return {}
    now = datetime.now(timezone.utc)
    week = (now - timedelta(days=now.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
    return _load(week, keywords)
