import json

import pytest
import requests
import responses

import notify
from core.models import StoredJob
from notify import email, telegram
from tests.conftest import make_job

TG_URL = "https://api.telegram.org/botTEST:TOKEN/sendMessage"


def stored(i, **kw):
    base = make_job("arbeitsagentur", str(i), title=kw.pop("title", f"Werkstudent <Data> {i}"), **kw)
    return StoredJob(**base.__dict__, score=80.0 + i,
                     match_reasons=["Werkstudent", "Neckarsulm: close to home", "matches python",
                                    "⚠ asks for very good German (you: B1)"])


@pytest.fixture
def tg_env(monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "TEST:TOKEN")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "12345")
    monkeypatch.delenv("RESEND_API_KEY", raising=False)
    monkeypatch.delenv("ALERT_EMAIL_TO", raising=False)
    monkeypatch.setattr(telegram.time, "sleep", lambda s: None)


def test_format_job_has_title_company_location_score_top2_reasons_and_link():
    text = telegram.format_job(stored(1, url="https://example.com/a?b=1&c=2"))
    assert "<b>Werkstudent &lt;Data&gt; 1</b>" in text           # HTML escaped
    assert "Example GmbH" in text and "Heilbronn" in text and "Score 81/100" in text
    assert "✅ Werkstudent" in text and "✅ Neckarsulm: close to home" in text
    assert "matches python" not in text                          # only top 2 reasons
    assert "⚠ asks for very good German" in text                 # warnings always shown
    assert 'href="https://example.com/a?b=1&amp;c=2"' in text


@responses.activate
def test_up_to_five_jobs_one_message_each(tg_env):
    responses.post(TG_URL, json={"ok": True})
    jobs = [stored(i) for i in range(3)]
    assert notify.send(jobs) == [j.id for j in jobs]
    assert len(responses.calls) == 3
    body = json.loads(responses.calls[0].request.body)
    assert body["chat_id"] == "12345" and body["parse_mode"] == "HTML"


@responses.activate
def test_more_than_five_jobs_become_a_digest(tg_env):
    responses.post(TG_URL, json={"ok": True})
    jobs = [stored(i) for i in range(7)]
    assert notify.send(jobs) == [j.id for j in jobs]
    assert len(responses.calls) == 1
    text = json.loads(responses.calls[0].request.body)["text"]
    assert text.startswith("<b>7 new matching jobs</b>") and text.count('<a href="') == 7


def test_long_digest_is_split_under_limit():
    jobs = [stored(i, title="Werkstudent " + "x" * 300) for i in range(30)]
    parts = telegram.format_digest(jobs)
    assert len(parts) > 1 and all(len(p) <= telegram.MAX_LEN for p in parts)
    assert sum(p.count('<a href="') for p in parts) == 30


@responses.activate
def test_failed_message_is_not_reported_delivered(tg_env):
    responses.post(TG_URL, json={"ok": True})
    responses.post(TG_URL, status=400, json={"ok": False, "description": "Bad Request"})
    responses.post(TG_URL, json={"ok": True})
    jobs = [stored(i) for i in range(3)]
    assert notify.send(jobs) == [jobs[0].id, jobs[2].id]


@responses.activate
def test_flood_control_is_retried(tg_env):
    responses.post(TG_URL, status=429, json={"ok": False, "parameters": {"retry_after": 1}})
    responses.post(TG_URL, json={"ok": True})
    job = stored(1)
    assert notify.send([job]) == [job.id]


def test_no_channel_configured_delivers_nothing(monkeypatch):
    for key in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "RESEND_API_KEY", "ALERT_EMAIL_TO"):
        monkeypatch.delenv(key, raising=False)
    assert notify.send([stored(1)]) == []


@responses.activate
def test_email_only(monkeypatch):
    for key in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("RESEND_API_KEY", "re_test")
    monkeypatch.setenv("ALERT_EMAIL_TO", "me@example.com")
    responses.post(email.API, json={"id": "abc"})
    jobs = [stored(1), stored(2)]
    assert notify.send(jobs) == [j.id for j in jobs]
    req = responses.calls[0].request
    assert req.headers["Authorization"] == "Bearer re_test"
    body = json.loads(req.body)
    assert body["to"] == ["me@example.com"] and body["subject"] == "2 new matching jobs"
    assert "Werkstudent &lt;Data&gt; 1" in body["html"]


@responses.activate
def test_telegram_decides_when_both_configured(tg_env, monkeypatch):
    monkeypatch.setenv("RESEND_API_KEY", "re_test")
    monkeypatch.setenv("ALERT_EMAIL_TO", "me@example.com")
    responses.post(TG_URL, status=400, json={"ok": False})
    responses.post(email.API, json={"id": "abc"})
    assert notify.send([stored(1)]) == []
    assert len(responses.calls) == 1


@responses.activate
def test_ambiguous_telegram_result_preserves_confirmed_ids_and_only_mails_those(tg_env, monkeypatch):
    monkeypatch.setenv("RESEND_API_KEY", "re_test")
    monkeypatch.setenv("ALERT_EMAIL_TO", "me@example.com")
    responses.post(TG_URL, body=requests.Timeout())
    responses.post(TG_URL, json={"ok": True})
    responses.post(email.API, json={"id": "abc"})
    unknown, delivered = stored(1, title="Unknown Telegram delivery"), stored(2)
    assert notify.send([unknown, delivered]) == {"delivered": [delivered.id], "unknown": [unknown.id]}
    assert len(responses.calls) == 3
    assert "Unknown Telegram delivery" not in json.loads(responses.calls[2].request.body)["html"]


@responses.activate
def test_ambiguous_email_only_digest_is_unconfirmed(tg_env, monkeypatch):
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN")
    monkeypatch.setenv("RESEND_API_KEY", "re_test")
    monkeypatch.setenv("ALERT_EMAIL_TO", "me@example.com")
    responses.post(email.API, status=503, json={"message": "Service unavailable"})
    jobs = [stored(1), stored(2)]
    assert notify.send(jobs) == {"delivered": [], "unknown": [job.id for job in jobs]}


@responses.activate
def test_application_buttons_link_to_right_job_in_digest(tg_env, monkeypatch):
    monkeypatch.setenv("DASHBOARD_BASE_URL", "https://dashboard.example/")
    responses.post(TG_URL, json={"ok": True})
    jobs = [stored(i) for i in range(6)]
    assert notify.send(jobs) == [job.id for job in jobs]
    markup = json.loads(responses.calls[0].request.body)["reply_markup"]["inline_keyboard"]
    assert [row[0]["url"] for row in markup] == [
        f"https://dashboard.example/jobs/{job.id}" for job in jobs
    ]
