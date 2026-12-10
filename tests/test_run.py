import sys
import types
from datetime import timedelta

import pytest

import run
from collectors.base import Collector
from core.models import utcnow
from tests.conftest import make_job

PROFILE = {"matching": {"threshold": 50}, "notify": {"max_per_run": 20, "lookback_days": 7}}


class FakeCollector(Collector):
    def __init__(self, name, batches, min_interval_hours=0.0):
        super().__init__(request_delay=0)
        self.name = name
        self.min_interval_hours = min_interval_hours
        self.batches = list(batches)  # one entry per run: list of jobs, or an Exception
        self.calls = 0

    def fetch(self):
        self.calls += 1
        batch = self.batches.pop(0) if self.batches else []
        if isinstance(batch, Exception):
            raise batch
        return batch


def score_by_title(job, profile):
    """Fake matching.score: 'Werkstudent' jobs match, everything else does not."""
    if "Werkstudent" in job.title:
        return 90.0, ["werkstudent"]
    return 10.0, []


class Outbox:
    """Fake notify.send that records every job it was asked to send."""

    def __init__(self, result="all"):
        self.sent = []
        self.result = result

    def __call__(self, jobs):
        self.sent.extend(jobs)
        if self.result == "all":
            return None
        if callable(self.result):
            return self.result(jobs)
        return self.result


def do_run(db, collectors, outbox, score_fn=score_by_title, **kwargs):
    return run.run(db=db, profile=PROFILE, collectors=collectors, score_fn=score_fn,
                   send_fn=outbox, **kwargs)


def test_pipeline_notifies_matching_jobs_exactly_once(db):
    good = make_job("arbeitsagentur", "1", title="Werkstudent Python")
    bad = make_job("arbeitsagentur", "2", title="Senior Manager", company="Other AG")
    collector = FakeCollector("arbeitsagentur", [[good, bad], [good, bad], [good, bad]])
    outbox = Outbox()

    report = do_run(db, [collector], outbox)
    assert report.new_jobs == 2 and report.scored == 2 and report.notified == 1
    assert [j.id for j in outbox.sent] == [good.id]
    sent_job = outbox.sent[0]
    assert sent_job.score == 90.0 and sent_job.match_reasons == ["werkstudent"]

    # Same jobs again on later runs: nothing new, nothing sent again.
    for _ in range(2):
        report = do_run(db, [collector], outbox)
        assert report.new_jobs == 0 and report.notified == 0
    assert len(outbox.sent) == 1
    assert db.get_job(good.id).notified_at is not None


def test_failing_source_does_not_stop_others(db):
    broken = FakeCollector("sap", [RuntimeError("site down")])
    ok = FakeCollector("tum", [[make_job("tum", "T1", title="Werkstudent HiWi")]])
    outbox = Outbox()
    report = do_run(db, [broken, ok], outbox)
    statuses = {r.name: r.status for r in report.sources}
    assert statuses == {"sap": "error", "tum": "ok"}
    assert len(outbox.sent) == 1
    assert db.last_run("sap") is not None  # error recorded


def test_same_job_from_two_sources_is_sent_once_same_run(db):
    ba = make_job("arbeitsagentur", "1", title="Werkstudent IT (m/w/d)", company="Bosch GmbH")
    li = make_job("linkedin_email", "99", title="Werkstudent IT (w/m/d)", company="Bosch")
    outbox = Outbox()
    report = do_run(db, [FakeCollector("arbeitsagentur", [[ba]]), FakeCollector("email_alerts", [[li]])],
                    outbox)
    assert report.notified == 1 and report.duplicates == 1
    assert [j.id for j in outbox.sent] == [ba.id]
    assert db.get_job(li.id).duplicate_of == ba.id


def test_same_job_from_another_source_later_is_not_resent(db):
    ba = make_job("arbeitsagentur", "1", title="Werkstudent IT", company="Bosch GmbH")
    li = make_job("linkedin_email", "99", title="Werkstudent IT", company="Bosch")
    outbox = Outbox()
    do_run(db, [FakeCollector("arbeitsagentur", [[ba]])], outbox)
    do_run(db, [FakeCollector("email_alerts", [[li]])], outbox)
    assert [j.id for j in outbox.sent] == [ba.id]


def test_duplicate_ids_within_one_batch(db):
    job = make_job("arbeitsagentur", "1", title="Werkstudent Data")
    outbox = Outbox()
    do_run(db, [FakeCollector("arbeitsagentur", [[job, job]])], outbox)
    assert len(outbox.sent) == 1


def test_known_failed_send_is_retried_next_run_and_not_duplicated(db):
    job = make_job("tum", "1", title="Werkstudent Web")
    collector = FakeCollector("tum", [[job], [job], [job]])

    report = do_run(db, [collector], Outbox(result=False))  # Telegram said no: nothing delivered
    assert report.notified == 0 and db.get_job(job.id).notified_at is None

    outbox = Outbox()
    report = do_run(db, [collector], outbox)
    assert report.notified == 1 and [j.id for j in outbox.sent] == [job.id]
    report = do_run(db, [collector], outbox)
    assert len(outbox.sent) == 1


def test_send_that_crashes_is_never_repeated(db):
    """At most once: if send() raises, the jobs may have gone out, so they are not sent again."""
    job = make_job("tum", "1", title="Werkstudent Web")
    collector = FakeCollector("tum", [[job], [job]])

    def explode(jobs):
        raise ConnectionError("telegram down")

    report = do_run(db, [collector], explode)
    assert report.notify_error and report.notified == 0 and report.unconfirmed == 1
    outbox = Outbox()
    do_run(db, [collector], outbox)
    assert outbox.sent == []
    assert [j.id for j in db.unconfirmed(since=job.fetched_at.replace(year=2000))] == [job.id]


def test_unknown_delivery_is_not_retried_but_failed_is(db):
    a = make_job("tum", "1", title="Werkstudent A")
    b = make_job("tum", "2", title="Werkstudent B")
    c = make_job("tum", "3", title="Werkstudent C")
    collector = FakeCollector("tum", [[a, b, c], [a, b, c]])
    first = Outbox(result=lambda jobs: {"delivered": [a.id], "unknown": [b.id]})
    report = do_run(db, [collector], first)
    assert report.notified == 1 and report.unconfirmed == 1
    second = Outbox()
    do_run(db, [collector], second)
    assert [j.id for j in second.sent] == [c.id]  # c failed for sure: retried; b unknown: not re-sent


def test_crash_after_reserve_prevents_resend(db):
    """Simulates the process dying after jobs were reserved but before results were stored."""
    job = make_job("tum", "1", title="Werkstudent Web")
    db.init_schema()
    db.insert_job(job)
    db.set_score(job.id, 90, [])
    db.reserve([job.id])
    outbox = Outbox()
    do_run(db, [FakeCollector("tum", [[job]])], outbox)
    assert outbox.sent == []


def test_partial_delivery_marks_only_delivered(db):
    a = make_job("tum", "1", title="Werkstudent A")
    b = make_job("tum", "2", title="Werkstudent B")
    first = Outbox(result=lambda jobs: [jobs[0].id])  # only the first one went through
    do_run(db, [FakeCollector("tum", [[a, b]])], first)
    assert len(first.sent) == 2
    second = Outbox()
    do_run(db, [FakeCollector("tum", [])], second)
    assert len(second.sent) == 1  # only the undelivered one is retried
    sent_ids = {first.sent[0].id, second.sent[0].id}
    assert sent_ids == {a.id, b.id}


def test_max_per_run_caps_and_rest_follows(db):
    jobs = [make_job("arbeitsagentur", str(i), title=f"Werkstudent {i}") for i in range(5)]
    profile = {**PROFILE, "notify": {"max_per_run": 2}}
    outbox = Outbox()
    collectors = [FakeCollector("arbeitsagentur", [jobs])]
    for expected_total in (2, 4, 5, 5):
        run.run(db=db, profile=profile, collectors=collectors, score_fn=score_by_title, send_fn=outbox)
        assert len(outbox.sent) == expected_total
    assert len({j.id for j in outbox.sent}) == 5


def test_min_interval_skips_polite_sources_unless_forced(db):
    collector = FakeCollector("sap", [[], [], []], min_interval_hours=6)
    outbox = Outbox()
    do_run(db, [collector], outbox)
    report = do_run(db, [collector], outbox)
    assert collector.calls == 1 and report.sources[0].status == "skipped"
    do_run(db, [collector], outbox, force=True)
    assert collector.calls == 2
    db.record_run("sap", "ok", 0, when=utcnow() - timedelta(hours=7))
    do_run(db, [collector], outbox)
    assert collector.calls == 3


def test_failed_run_is_not_counted_for_min_interval(db):
    collector = FakeCollector("sap", [RuntimeError("x"), []], min_interval_hours=6)
    do_run(db, [collector], Outbox())
    # The failed run is recorded, but intervals only count *successful* runs:
    assert db.last_run("sap") is not None and db.last_success("sap") is None
    report = do_run(db, [collector], Outbox())
    assert collector.calls == 2 and report.sources[0].status == "ok"


def test_without_matching_nothing_is_sent_and_later_scoring_catches_up(db):
    job = make_job("arbeitsagentur", "1", title="Werkstudent Java")
    outbox = Outbox()
    report = do_run(db, [FakeCollector("arbeitsagentur", [[job]])], outbox, score_fn=None)
    assert report.scored == 0 and outbox.sent == []
    # matching module deployed later: the unscored job is scored and sent
    report = do_run(db, [FakeCollector("arbeitsagentur", [[]])], outbox)
    assert report.scored == 1 and [j.id for j in outbox.sent] == [job.id]


def test_rejected_jobs_are_not_rescored_every_run(db):
    calls = []

    def reject(job, profile):
        calls.append(job.id)
        return None

    job = make_job("arbeitsagentur", "1")
    do_run(db, [FakeCollector("arbeitsagentur", [[job]])], Outbox(), score_fn=reject)
    do_run(db, [FakeCollector("arbeitsagentur", [[job]])], Outbox(), score_fn=reject)
    assert calls == [job.id]


def test_dry_run_sends_nothing_and_marks_nothing(db):
    job = make_job("tum", "1", title="Werkstudent X")
    outbox = Outbox()
    do_run(db, [FakeCollector("tum", [[job]])], outbox, dry_run=True)
    assert outbox.sent == [] and db.get_job(job.id).notified_at is None


@pytest.mark.parametrize("result, expected", [
    (0.7, (0.7, [])),
    ((0.7, ["a", "b"]), (0.7, ["a", "b"])),
    ({"score": 0.3, "reasons": ["x"]}, (0.3, ["x"])),
    (types.SimpleNamespace(score=0.2, reasons=["y"]), (0.2, ["y"])),
    (None, (None, [])),
    ((None, ["filtered: needs car"]), (None, ["filtered: needs car"])),
])
def test_normalise_score(result, expected):
    assert run.normalise_score(result) == expected


def test_delivered_ids_shapes():
    jobs = [make_job(source_job_id="1"), make_job(source_job_id="2")]
    ids = [j.id for j in jobs]
    assert run.delivered_ids(None, jobs) == set(ids)
    assert run.delivered_ids(True, jobs) == set(ids)
    assert run.delivered_ids(False, jobs) == set()
    assert run.delivered_ids([ids[1]], jobs) == {ids[1]}
    assert run.delivered_ids([jobs[0]], jobs) == {ids[0]}
    assert run.delivered_ids(1, jobs) == {ids[0]}
    assert run.delivered_ids(["unknown-id"], jobs) == set()


def test_main_end_to_end_with_plugins(tmp_path, monkeypatch):
    """`python run.py` with fake matching/notify packages and fake collectors."""
    sent = []
    matching = types.ModuleType("matching")
    matching.score = score_by_title
    notify = types.ModuleType("notify")
    notify.send = lambda jobs: sent.extend(jobs)
    monkeypatch.setitem(sys.modules, "matching", matching)
    monkeypatch.setitem(sys.modules, "notify", notify)

    collectors = [FakeCollector("arbeitsagentur", [[make_job("arbeitsagentur", "1", title="Werkstudent IT")]]),
                  FakeCollector("sap", [RuntimeError("boom")])]
    monkeypatch.setattr(run, "build_collectors", lambda profile, is_known: collectors)
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{(tmp_path / 'jobs.db').as_posix()}")
    monkeypatch.setenv("PROFILE_PATH", str(tmp_path / "missing.yaml"))
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))

    assert run.main([]) == 0
    assert [j.title for j in sent] == ["Werkstudent IT"]
    text = summary.read_text(encoding="utf-8")
    assert "| arbeitsagentur | ok | 1 | 1 |" in text and "| sap | error" in text


def test_main_returns_1_when_every_source_fails(tmp_path, monkeypatch):
    monkeypatch.setattr(run, "build_collectors",
                        lambda profile, is_known: [FakeCollector("tum", [RuntimeError("down")])])
    monkeypatch.setattr(run, "load_plugin", lambda module, attr: None)
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{(tmp_path / 'jobs.db').as_posix()}")
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    assert run.main([]) == 1


def test_main_rejects_unknown_only(tmp_path, monkeypatch):
    monkeypatch.setattr(run, "build_collectors", lambda profile, is_known: [FakeCollector("tum", [])])
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{(tmp_path / 'jobs.db').as_posix()}")
    with pytest.raises(SystemExit):
        run.main(["--only", "nope"])


def test_load_plugin_missing_module_returns_none():
    assert run.load_plugin("definitely_not_a_module_xyz", "score") is None


def test_load_dotenv(tmp_path, monkeypatch):
    env = tmp_path / ".env"
    env.write_text("# comment\nJA_TEST_A=1\nJA_TEST_B='two'\nJA_TEST_EMPTY=\nJA_TEST_SET=fromfile\n", encoding="utf-8")
    monkeypatch.delenv("JA_TEST_A", raising=False)
    monkeypatch.delenv("JA_TEST_B", raising=False)
    monkeypatch.delenv("JA_TEST_EMPTY", raising=False)
    monkeypatch.setenv("JA_TEST_SET", "real")
    run.load_dotenv(str(env))
    import os
    assert os.environ["JA_TEST_A"] == "1" and os.environ["JA_TEST_B"] == "two"
    assert "JA_TEST_EMPTY" not in os.environ
    assert os.environ["JA_TEST_SET"] == "real"
    for key in ("JA_TEST_A", "JA_TEST_B"):
        monkeypatch.delenv(key)


def test_cut_off_copy_from_another_source_is_a_duplicate(db):
    ba = make_job("arbeitsagentur", "1", company="Lidl Dienstleistung GmbH & Co. KG",
                  title="Werkstudent Datenanalyse & Reporting - Qualität und Nachhalti")
    own = make_job("lidl", "2", company="Lidl",
                   title="Werkstudent Datenanalyse & Reporting – Qualität und Nachhaltigkeit (m/w/d)")
    outbox = Outbox()
    report = do_run(db, [FakeCollector("arbeitsagentur", [[ba]]), FakeCollector("lidl", [[own]])], outbox)
    assert report.duplicates == 1 and len(outbox.sent) == 1


def test_all_alerts_rejected_fails_the_run(db):
    job = make_job("tum", "1", title="Werkstudent Web")
    report = do_run(db, [FakeCollector("tum", [[job]])], Outbox(result=[]))
    assert report.notify_error and "no alert delivered" in report.notify_error
    assert db.get_job(job.id).notify_attempted_at is None  # released: retried next run


def test_migrate_copies_jobs_once(tmp_path, capsys, monkeypatch):
    import importlib.util

    from core.db import Database

    spec = importlib.util.spec_from_file_location("migrate", "scripts/migrate.py")
    migrate = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migrate)
    src_url = f"sqlite:///{(tmp_path / 'src.db').as_posix()}"
    with Database(src_url) as src:
        src.init_schema()
        src.insert_job(make_job("tum", "1"))
        src.set_score(make_job("tum", "1").id, 70, ["ü reason"])
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{(tmp_path / 'dst.db').as_posix()}")
    assert migrate.main(["--from", src_url]) == 0
    assert migrate.main(["--from", src_url]) == 0
    out = capsys.readouterr().out
    assert "copied 1 of 1" in out and "copied 0 of 1" in out
    with Database() as dst:
        job = dst.get_job(make_job("tum", "1").id)
        assert job.score == 70 and job.match_reasons == ["ü reason"]
