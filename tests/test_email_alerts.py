import imaplib

import pytest

from collectors.email_alerts import EmailAlertsCollector, parse_message
from tests.conftest import fixture_path


def raw(name: str) -> bytes:
    return fixture_path("email", name).read_bytes()


def test_linkedin_html_cards():
    site, cards, sent = parse_message(raw("linkedin_alert.eml"))
    assert site.source == "linkedin_email"
    assert sent.isoformat() == "2026-12-07T08:12:00+00:00"
    assert [(c.title, c.company, c.location) for c in cards] == [
        ("Werkstudent Softwareentwicklung Python (m/w/d)", "Robert Bosch GmbH",
         "Heilbronn, Baden-Württemberg, Germany"),
        ("Working Student Data Analytics", "Schwarz IT", "Neckarsulm, Baden-Württemberg, Germany (Hybrid)"),
        ("Werkstudent IT-Support (w/m/d)", "Kaufland", "Germany (Remote)"),
    ]
    # tracking parameters stripped, canonical public URL
    assert cards[0].url == "https://www.linkedin.com/jobs/view/4087654321/"


def test_linkedin_plain_text_fallback():
    site, cards, _ = parse_message(raw("linkedin_alert_text_only.eml"))
    assert site.source == "linkedin_email"
    assert [c.job_id for c in cards] == ["4087654321", "4091112223", "4099990001"]
    assert cards[1].company == "Schwarz IT"
    assert cards[2].location == "Germany (Remote)"


def test_indeed_cards_including_wrapped_tracking_links():
    site, cards, _ = parse_message(raw("indeed_alert.eml"))
    assert site.source == "indeed_email"
    assert [(c.job_id, c.title, c.company, c.location) for c in cards] == [
        ("1a2b3c4d5e6f7a8b", "Aushilfe Kasse (m/w/d) – Minijob", "Kaufland", "74072 Heilbronn"),
        ("9f8e7d6c5b4a3921", "Mathe-Nachhilfe Lehrer (m/w/d)", "Schülerhilfe", "Neckarsulm"),
        ("0011223344556677", "Lagerhelfer Minijob", "ALDI SÜD", "Bad Friedrichshall"),
    ]
    assert cards[1].url == "https://de.indeed.com/viewjob?jk=9f8e7d6c5b4a3921"


def test_unrelated_email_gives_no_cards():
    site, cards, _ = parse_message(raw("unrelated.eml"))
    assert site is None and cards == []


class FakeIMAP:
    """Stands in for imaplib.IMAP4_SSL; records calls."""

    def __init__(self, messages, select_status="OK"):
        self.messages = messages
        self.select_status = select_status
        self.calls = []

    def login(self, user, password):
        self.calls.append(("login", user, password))

    def select(self, mailbox, readonly=False):
        self.calls.append(("select", mailbox, readonly))
        return self.select_status, [b"0"]

    def search(self, charset, *criteria):
        self.calls.append(("search", *criteria))
        return "OK", [b" ".join(str(i + 1).encode() for i in range(len(self.messages)))]

    def fetch(self, msg_id, spec):
        self.calls.append(("fetch", msg_id, spec))
        return "OK", [(b"1 (BODY[] {123}", self.messages[int(msg_id) - 1]), b")"]

    def logout(self):
        self.calls.append(("logout",))


def make_collector(fake, **kwargs):
    return EmailAlertsCollector(address="me@example.com", app_password="abcd efgh ijkl mnop",
                                label="job-alerts", imap_factory=lambda: fake, **kwargs)


def test_collector_reads_label_read_only_and_builds_jobs():
    fake = FakeIMAP([raw("linkedin_alert.eml"), raw("indeed_alert.eml"), raw("unrelated.eml"),
                     raw("linkedin_alert_text_only.eml")])
    jobs = make_collector(fake).fetch()

    assert ("login", "me@example.com", "abcdefghijklmnop") in fake.calls  # spaces removed
    assert ("select", '"job-alerts"', True) in fake.calls                 # read-only
    assert all(c[2] == "(BODY.PEEK[])" for c in fake.calls if c[0] == "fetch")  # never marks as read
    search = next(c for c in fake.calls if c[0] == "search")
    assert search[1] == "SINCE" and len(search[2].split("-")) == 3
    assert fake.calls[-1] == ("logout",)

    # 3 LinkedIn (the text-only mail repeats them) + 3 Indeed
    assert len(jobs) == 6
    by_title = {j.title: j for j in jobs}
    remote = by_title["Werkstudent IT-Support (w/m/d)"]
    assert remote.source == "linkedin_email" and remote.remote is True
    assert remote.employment_type == "werkstudent"
    assert by_title["Aushilfe Kasse (m/w/d) – Minijob"].employment_type == "minijob"
    assert by_title["Mathe-Nachhilfe Lehrer (m/w/d)"].employment_type == "nachhilfe"
    assert all(j.description == "" for j in jobs)


def test_not_configured_is_skipped_without_connecting(monkeypatch):
    monkeypatch.delenv("GMAIL_ADDRESS", raising=False)
    monkeypatch.delenv("GMAIL_APP_PASSWORD", raising=False)

    def boom():
        raise AssertionError("must not connect")

    collector = EmailAlertsCollector(imap_factory=boom)
    assert not collector.configured
    assert collector.fetch() == []


def test_missing_label_is_a_clear_error():
    with pytest.raises(RuntimeError, match="label 'job-alerts' not found"):
        make_collector(FakeIMAP([], select_status="NO")).fetch()


def test_network_errors_are_retried(monkeypatch):
    monkeypatch.setattr("collectors.email_alerts.time.sleep", lambda s: None)
    attempts = []

    def flaky():
        attempts.append(1)
        if len(attempts) < 3:
            raise imaplib.IMAP4.abort("connection reset")
        return FakeIMAP([raw("indeed_alert.eml")])

    collector = EmailAlertsCollector(address="a@b.c", app_password="x", imap_factory=flaky)
    assert len(collector.fetch()) == 3
    assert len(attempts) == 3
