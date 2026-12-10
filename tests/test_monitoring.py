from datetime import timedelta

import responses

import monitoring
from core.models import utcnow
from run import RunReport, SourceResult
from tests.conftest import make_job


class Src:
    def __init__(self, name, expect_results=True):
        self.name = name
        self.expect_results = expect_results


def report_for(*names):
    return RunReport(sources=[SourceResult(n, "ok") for n in names])


def run_monitor(db, sources, now, sent):
    return monitoring.after_run(db, report_for(*[s.name for s in sources]), sources,
                                now=now, send=lambda text: sent.append(text) or True)


def test_three_failures_in_a_row_warn_once_then_recovery(db):
    now = utcnow()
    sent: list[str] = []
    src = [Src("sap")]
    db.set_state("summary:last_sent", now.isoformat())  # keep the weekly summary out of this test
    for i in range(2):
        db.record_run("sap", "error", error="HTTP 500", when=now + timedelta(minutes=i))
        run_monitor(db, src, now, sent)
    assert sent == []
    db.record_run("sap", "error", error="HTTP 500", when=now + timedelta(minutes=3))
    run_monitor(db, src, now, sent)
    assert len(sent) == 1 and "sap failed 3 runs in a row" in sent[0] and "HTTP 500" in sent[0]
    db.record_run("sap", "error", error="HTTP 500", when=now + timedelta(minutes=4))
    run_monitor(db, src, now, sent)
    assert len(sent) == 1  # not repeated
    db.record_run("sap", "ok", 3, listed=3, when=now + timedelta(minutes=5))
    run_monitor(db, src, now, sent)
    assert len(sent) == 2 and "works again" in sent[1]


def test_zero_results_warns_only_when_source_normally_has_jobs(db):
    now = utcnow()
    sent: list[str] = []
    db.set_state("summary:last_sent", now.isoformat())
    for i in range(4):
        db.record_run("lidl", "ok", 0, listed=50, when=now + timedelta(minutes=i))
    db.record_run("lidl", "ok", 0, listed=0, when=now + timedelta(minutes=5))
    run_monitor(db, [Src("lidl")], now, sent)
    assert len(sent) == 1 and "lidl returned 0 jobs" in sent[0]

    # e-mail inbox: zero is normal, no warning
    for i in range(4):
        db.record_run("email_alerts", "ok", 2, listed=2, when=now + timedelta(minutes=i))
    db.record_run("email_alerts", "ok", 0, listed=0, when=now + timedelta(minutes=5))
    run_monitor(db, [Src("email_alerts", expect_results=False)], now, sent)
    assert len(sent) == 1


def test_new_source_with_zero_results_does_not_warn(db):
    now = utcnow()
    sent: list[str] = []
    db.set_state("summary:last_sent", now.isoformat())
    db.record_run("zf", "ok", 0, listed=0, when=now)
    run_monitor(db, [Src("zf")], now, sent)
    assert sent == []


def test_weekly_summary_first_run_then_every_seven_days(db):
    now = utcnow()
    sent: list[str] = []
    job = make_job("arbeitsagentur", "1")
    db.insert_job(job)
    db.mark_notified([job.id], when=now)
    db.record_run("arbeitsagentur", "ok", 10, listed=10, when=now)
    db.record_run("sap", "error", error="timeout", when=now)
    run_monitor(db, [Src("arbeitsagentur"), Src("sap")], now, sent)
    assert len(sent) == 1
    summary = sent[0]
    assert "still alive" in summary and "Alerts sent: 1" in summary
    assert "✅ arbeitsagentur: 1 new jobs" in summary and "❌ sap" in summary and "timeout" in summary

    run_monitor(db, [Src("arbeitsagentur")], now + timedelta(days=6), sent)
    assert len(sent) == 1
    run_monitor(db, [Src("arbeitsagentur")], now + timedelta(days=7, minutes=1), sent)
    assert len(sent) == 2


def test_unknown_deliveries_are_listed_once(db):
    now = utcnow()
    sent: list[str] = []
    db.set_state("summary:last_sent", now.isoformat())
    job = make_job("tum", "1", title="HiWi <Python>")
    db.insert_job(job)
    db.reserve([job.id], when=now)
    run_monitor(db, [], now, sent)
    assert len(sent) == 1 and "may not have arrived" in sent[0]
    assert "HiWi &lt;Python&gt;" in sent[0] and job.url in sent[0]
    run_monitor(db, [], now, sent)
    assert len(sent) == 1


def test_dry_run_sends_and_remembers_nothing(db):
    now = utcnow()
    for i in range(3):
        db.record_run("sap", "error", error="x", when=now + timedelta(minutes=i))
    calls: list[str] = []
    messages = monitoring.after_run(db, report_for("sap"), [Src("sap")], dry_run=True, now=now,
                                    send=lambda t: calls.append(t) or True)
    assert calls == [] and len(messages) == 2  # failure warning + first summary, logged only
    assert db.get_state("fail:sap") is None and db.get_state("summary:last_sent") is None


@responses.activate
def test_send_message_uses_bot_api_and_never_logs_token(monkeypatch, caplog):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:SECRET")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "42")
    responses.post("https://api.telegram.org/bot123:SECRET/sendMessage", status=400, json={"ok": False})
    assert monitoring.send_message("hi") is False
    assert "SECRET" not in caplog.text
    responses.replace(responses.POST, "https://api.telegram.org/bot123:SECRET/sendMessage", json={"ok": True})
    assert monitoring.send_message("hi") is True
