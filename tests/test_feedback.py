from contextlib import nullcontext
from datetime import datetime, timedelta, timezone

import pytest

from matching.feedback import _load, adjustments
from tests.conftest import make_job


def test_feedback_uses_distinct_decisions_and_bounds_changes():
    reviews = [
        ("Python tutor", "Retail role", "applied"),
        ("Python developer", "", "applied"),
        ("Python engineer", "", "applied"),
        ("Retail", "", "dismissed"),
        ("Retail assistant", "", "dismissed"),
        ("Retail", "", "dismissed"),
        ("Java", "", "saved"),
    ]
    assert adjustments(reviews, ("python", "retail", "java")) == {"python": 2, "retail": -2}


def test_closed_week_uses_latest_decision_per_job(db, monkeypatch):
    if db.dialect != "postgres":
        pytest.skip("feedback uses PostgreSQL")
    import psycopg

    week = datetime(2030, 1, 7, tzinfo=timezone.utc)
    first, second = [make_job(source_job_id=str(i), title="Python role") for i in range(2)]
    for job in (first, second):
        db.insert_job(job)
    with db._conn.cursor() as cur:
        cur.execute(
            """CREATE TEMP TABLE job_feedback_events (
                event_id BIGINT GENERATED ALWAYS AS IDENTITY,
                job_id TEXT, status TEXT, recorded_at TIMESTAMPTZ
            )"""
        )
        cur.executemany(
            "INSERT INTO job_feedback_events (job_id, status, recorded_at) VALUES (%s, %s, %s)",
            [
                (first.id, "dismissed", week - timedelta(days=2)),
                (first.id, "applied", week - timedelta(days=1)),
                (second.id, "applied", week - timedelta(days=1)),
                (second.id, "dismissed", week),
            ],
        )
    monkeypatch.setenv("DATABASE_URL", db.url)
    monkeypatch.setattr(psycopg, "connect", lambda *args, **kwargs: nullcontext(db._conn))
    _load.cache_clear()
    try:
        assert _load(week, ("python",)) == {"python": 2}
    finally:
        _load.cache_clear()
