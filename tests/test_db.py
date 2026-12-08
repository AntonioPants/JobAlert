from datetime import timedelta

import pytest

from core.db import Database
from core.models import utcnow
from tests.conftest import make_job


def test_insert_is_idempotent_and_roundtrips(db):
    job = make_job(remote=True, employment_type="werkstudent", language="de")
    assert db.insert_job(job) is True
    assert db.insert_job(job) is False
    stored = db.get_job(job.id)
    assert stored.title == job.title
    assert stored.remote is True
    assert stored.posted_at == job.posted_at
    assert stored.fetched_at == job.fetched_at
    assert stored.status == "new" and stored.score is None and stored.match_reasons == []
    assert db.count_jobs() == 1


def test_known_ids(db):
    a, b = make_job(source_job_id="a"), make_job(source_job_id="b")
    db.insert_job(a)
    assert db.known_ids([a.id, b.id]) == {a.id}
    assert db.job_exists(a.id) and not db.job_exists(b.id)
    assert db.known_ids([]) == set()


def test_find_by_dedupe_key(db):
    a = make_job("arbeitsagentur", "1", company="Bosch GmbH")
    b = make_job("linkedin_email", "2", company="Bosch")
    db.insert_job(a)
    assert db.find_by_dedupe_key(b.dedupe_key, exclude_id=b.id) == a.id
    assert db.find_by_dedupe_key(a.dedupe_key, exclude_id=a.id) is None


def test_score_and_pending_and_mark_notified(db):
    good, weak, unscored = make_job(source_job_id="g"), make_job(source_job_id="w", title="Other"), \
        make_job(source_job_id="u", title="Third")
    for job in (good, weak, unscored):
        db.insert_job(job)
    db.set_score(good.id, 0.9, ["python", "Heilbronn"])
    db.set_score(weak.id, 0.2, ["far away"])
    since = utcnow() - timedelta(days=1)

    pending = db.pending_notifications(0.5, since)
    assert [j.id for j in pending] == [good.id]
    assert pending[0].match_reasons == ["python", "Heilbronn"]
    assert pending[0].scored_at is not None

    assert db.mark_notified([good.id]) == 1
    assert db.mark_notified([good.id]) == 0  # never twice
    assert db.pending_notifications(0.5, since) == []
    assert db.get_job(good.id).notified_at is not None


def test_pending_excludes_duplicates_dismissed_and_already_notified_keys(db):
    first = make_job("arbeitsagentur", "1")
    same_key = make_job("linkedin_email", "2")          # same title + company
    dup = make_job("indeed_email", "3", title="Other job")
    dismissed = make_job("tum", "4", title="Dismissed job")
    db.insert_job(first)
    db.insert_job(same_key)
    db.insert_job(dup, duplicate_of=first.id)
    db.insert_job(dismissed)
    for job in (first, same_key, dup, dismissed):
        db.set_score(job.id, 0.9, [])
    db.set_status(dismissed.id, "dismissed")
    since = utcnow() - timedelta(days=1)

    assert {j.id for j in db.pending_notifications(0.5, since)} == {first.id, same_key.id}
    db.mark_notified([first.id])
    # same normalised title+company as a notified job -> not pending any more
    assert db.pending_notifications(0.5, since) == []


def test_pending_respects_lookback_and_limit(db):
    old = make_job(source_job_id="old", title="Old", fetched_at=utcnow() - timedelta(days=30))
    db.insert_job(old)
    db.set_score(old.id, 1.0, [])
    jobs = [make_job(source_job_id=str(i), title=f"Job {i}") for i in range(5)]
    for i, job in enumerate(jobs):
        db.insert_job(job)
        db.set_score(job.id, i / 10 + 0.5, [])
    pending = db.pending_notifications(0.5, utcnow() - timedelta(days=7), limit=3)
    assert [j.title for j in pending] == ["Job 4", "Job 3", "Job 2"]  # best first, old one excluded


def test_unscored_jobs(db):
    a, b, c = (make_job(source_job_id=x, title=x) for x in "abc")
    db.insert_job(a)
    db.insert_job(b)
    db.insert_job(c, duplicate_of=a.id)
    db.set_score(a.id, None, ["rejected"])  # rejected still counts as scored
    assert [j.id for j in db.unscored_jobs(utcnow() - timedelta(days=1))] == [b.id]


def test_set_status_validates(db):
    job = make_job()
    db.insert_job(job)
    db.set_status(job.id, "applied")
    assert db.get_job(job.id).status == "applied"
    with pytest.raises(ValueError):
        db.set_status(job.id, "whatever")


def test_source_runs(db):
    assert db.last_run("sap") is None
    db.record_run("sap", "ok", 5)
    first = db.last_run("sap")
    db.record_run("sap", "error", 0, "boom")
    assert db.last_run("sap") >= first


def test_init_schema_is_repeatable_and_migrates_old_tables(tmp_path):
    url = f"sqlite:///{(tmp_path / 'old.db').as_posix()}"
    with Database(url) as old:
        old._execute("CREATE TABLE jobs (id TEXT PRIMARY KEY, source TEXT, source_job_id TEXT, title TEXT, "
                     "company TEXT, location TEXT, remote INTEGER, employment_type TEXT, language TEXT, "
                     "description TEXT, url TEXT, posted_at TEXT, fetched_at TEXT, score REAL, "
                     "match_reasons TEXT DEFAULT '[]', notified_at TEXT, status TEXT DEFAULT 'new', "
                     "dedupe_key TEXT)")
    with Database(url) as db:
        db.init_schema()
        db.init_schema()
        assert {"duplicate_of", "scored_at"} <= db._columns("jobs")


def test_rejects_unknown_url():
    with pytest.raises(ValueError):
        Database("mysql://nope")
