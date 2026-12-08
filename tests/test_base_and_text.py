import pytest
import requests
import responses

from collectors.base import Collector, user_agent
from collectors.text import (
    guess_employment_type, guess_language, html_to_text, mentions_remote, parse_date,
)
from core import config


class Dummy(Collector):
    name = "dummy"

    def fetch(self):
        return []


@responses.activate
def test_get_retries_5xx_then_succeeds(session):
    responses.get("https://example.org/x", status=503)
    responses.get("https://example.org/x", body="ok")
    resp = Dummy(session=session, request_delay=0).get("https://example.org/x")
    assert resp.text == "ok"
    assert len(responses.calls) == 2


@responses.activate
def test_get_raises_after_retries(session):
    responses.get("https://example.org/x", status=500)
    with pytest.raises(requests.HTTPError):
        Dummy(session=session, request_delay=0).get("https://example.org/x")
    assert len(responses.calls) == 3  # 1 + 2 retries


@responses.activate
def test_get_does_not_retry_404(session):
    responses.get("https://example.org/x", status=404)
    with pytest.raises(requests.HTTPError):
        Dummy(session=session, request_delay=0).get("https://example.org/x")
    assert len(responses.calls) == 1


@responses.activate
def test_get_sets_timeout_and_user_agent(session, monkeypatch):
    seen = {}
    original = session.get

    def spy(url, **kwargs):
        seen.update(kwargs)
        return original(url, **kwargs)

    monkeypatch.setattr(session, "get", spy)
    responses.get("https://example.org/x", body="ok")
    Dummy(session=session, request_delay=0).get("https://example.org/x")
    assert seen["timeout"] == (10, 30)
    assert responses.calls[0].request.headers["User-Agent"].startswith("personal-job-alerts/")


def test_user_agent_contact(monkeypatch):
    monkeypatch.setenv("JOB_ALERTS_CONTACT", "https://github.com/someone/job-alerts")
    assert "contact: https://github.com/someone/job-alerts" in user_agent()


@pytest.mark.parametrize("title, expected", [
    ("Werkstudent Softwareentwicklung (m/w/d)", "werkstudent"),
    ("Working Student Data Analytics", "werkstudent"),
    ("Studentische Hilfskraft (m/w/d) im Bereich Events", "hiwi"),
    ("HiWi Machine Learning", "hiwi"),
    ("Praktikum Controlling", "praktikum"),
    ("Internship - Application Developer", "praktikum"),
    ("Mathe-Nachhilfe Lehrer (m/w/d)", "nachhilfe"),
    ("Tutor Mathematik", "nachhilfe"),
    ("Minijob Verkauf", "minijob"),
    ("Verkäufer auf 603 € Basis", "minijob"),
    ("Aushilfe Kasse (m/w/d)", "aushilfe"),
    ("Mitarbeiter Teilzeit", "teilzeit"),
    ("International Tax Manager", None),
])
def test_guess_employment_type(title, expected):
    assert guess_employment_type(title) == expected


def test_guess_language():
    assert guess_language("Wir suchen dich für unser Team und du bist motiviert") == "de"
    assert guess_language("We are looking for you to join our team and you are motivated") == "en"
    assert guess_language("Werkstudent IT") is None


def test_html_to_text_and_remote():
    text = html_to_text("<p>Hallo<br>Welt</p><ul><li>A</li></ul><script>x()</script>")
    assert [line for line in text.splitlines() if line] == ["Hallo", "Welt", "A"]
    assert "\n\n\n" not in text
    assert mentions_remote("Garching · Mobiles Arbeiten möglich")
    assert mentions_remote("Germany (Remote)")
    assert not mentions_remote("Heilbronn")


def test_parse_date():
    assert parse_date("2026-12-02").tzinfo is not None
    assert parse_date("2026-12-05T09:02:31.788").hour == 9
    assert parse_date("garbage") is None and parse_date(None) is None


def test_config_defaults_and_overrides(tmp_path):
    assert config.search_terms({}) == config.DEFAULT_TERMS
    assert config.places({})[0] == config.Place("Heilbronn", 25)
    assert config.threshold({}) is None
    profile = {
        "search": {"terms": ["Werkstudent", " "], "days_back": 500},
        "locations": {"default_radius_km": 12, "remote": False,
                      "places": ["Stuttgart", {"name": "Heilbronn", "radius_km": 30}]},
        "matching": {"threshold": 0.7},
        "notify": {"max_per_run": 5},
    }
    assert config.search_terms(profile) == ["Werkstudent"]
    assert config.days_back(profile) == 100
    assert config.places(profile) == [config.Place("Stuttgart", 12), config.Place("Heilbronn", 30)]
    assert config.remote_ok(profile) is False
    assert config.threshold(profile) == 0.7
    assert config.max_per_run(profile) == 5
    # flat style
    assert config.places({"locations": ["Ludwigsburg"], "radius_km": 8}) == [config.Place("Ludwigsburg", 8)]

    path = tmp_path / "profile.yaml"
    path.write_text("search:\n  terms: [Minijob]\n", encoding="utf-8")
    assert config.search_terms(config.load_profile(path)) == ["Minijob"]
    assert config.load_profile(tmp_path / "missing.yaml") == {}
