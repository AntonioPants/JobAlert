import re

import responses

from collectors.tum_hiwi import FEED_URL, UNKNOWN_LOCATION, TumHiwiCollector, parse_feed
from core.models import make_job_id
from tests.conftest import fixture_text

FEED = fixture_text("tum", "student_feed.xml")
URL_150 = ("https://jobs.tum.de/stellen/150-studentische-hilfskraft-mwd-fur-it-automatisierung-"
           "software-asset-management-8-1")
URL_184 = ("https://jobs.tum.de/stellen/184-studentische-hilfskraft-hiwi-wissenschaftliche-"
           "softwareentwicklung-fur-eine-agen")
ALL_PAGES = re.compile(r"https://jobs\.tum\.de/stellen/\d+-.*")


def collector(session, **kwargs):
    return TumHiwiCollector(session=session, request_delay=0, **kwargs)


def test_parse_feed():
    items = parse_feed(FEED)
    assert len(items) == 14
    first = items[0]
    assert first["guid"] == "TUM-2026-00189"
    assert first["link"].startswith("https://jobs.tum.de/stellen/189-")
    assert "?" not in first["link"]  # tracking query removed
    assert first["unit"].startswith("Klinik und Poliklinik")
    assert first["pub_date"].year == 2026


@responses.activate
def test_fetches_details_only_for_new_items(session):
    known_guids = {i["guid"] for i in parse_feed(FEED)} - {"TUM-2026-00150", "TUM-2026-00184"}
    known = {make_job_id("tum", g) for g in known_guids}
    responses.get(FEED_URL, body=FEED, content_type="application/rss+xml")
    responses.get(URL_150, body=fixture_text("tum", "detail_150.html"))
    responses.get(URL_184, body=fixture_text("tum", "detail_184.html"))

    jobs = collector(session, is_known=lambda job_id: job_id in known).fetch()

    assert len(responses.calls) == 3  # feed + 2 new detail pages
    by_id = {j.source_job_id: j for j in jobs}
    job = by_id["TUM-2026-00150"]
    assert job.id == make_job_id("tum", "TUM-2026-00150")
    assert job.title.startswith("Studentische Hilfskraft (m/w/d) für IT-Automatisierung")
    assert job.company == "TUM – IT-Management"
    assert job.location == "Garching"
    assert job.remote is True                       # "Mobiles Arbeiten möglich"
    assert job.employment_type == "hiwi"
    assert job.language == "de"
    assert job.url == URL_150
    assert job.posted_at.date().isoformat() == "2026-12-01"
    assert "Bewerbungsfrist: 15.12.2026" in job.description
    assert "Software-Asset-Managements" in job.description

    other = by_id["TUM-2026-00184"]
    # "Weitere Standorte" and no campus named in the text -> explicit "unknown" marker
    assert other.location == UNKNOWN_LOCATION
    assert other.remote is True


@responses.activate
def test_failed_detail_is_skipped_for_retry(session):
    responses.get(FEED_URL, body=FEED)
    responses.get(ALL_PAGES, status=500)
    jobs = collector(session, max_details=2).fetch()
    assert jobs == []  # not returned -> not stored -> retried next run


@responses.activate
def test_heilbronn_location_from_standort(session):
    feed = """<?xml version="1.0"?><rss version="2.0"><channel>
      <item><title>Studentische Hilfskraft Data Science (m/w/d)</title>
      <link>https://jobs.tum.de/stellen/999-hiwi-data-science?lang=de&amp;ref=feed</link>
      <guid isPermaLink="false">TUM-2026-00999</guid>
      <description>Professur für Data Science (Prof. X)</description>
      <pubDate>Mon, 07 Dec 2026 10:00:00 +0100</pubDate></item></channel></rss>"""
    page = """<html><body><dl>
      <div><dt>Einheit</dt><dd>Professur für Data Science</dd></div>
      <div><dt>Standort</dt><dd>Heilbronn</dd></div>
      <div><dt>Beginn</dt><dd>01.01.2027</dd></div></dl>
      <p>Wir suchen Verstärkung am Campus Heilbronn.</p></body></html>"""
    responses.get(FEED_URL, body=feed)
    responses.get("https://jobs.tum.de/stellen/999-hiwi-data-science", body=page)
    [job] = collector(session).fetch()
    assert job.location == "Heilbronn"
    assert job.remote is None
    assert job.company == "TUM – Professur für Data Science"
    assert "Beginn: 01.01.2027" in job.description
    assert job.posted_at.year == 2026  # from the feed's pubDate (no JSON-LD on this page)
