import re

import responses

from collectors.sap import SITEMAP_URL, SapCollector
from core.models import make_job_id
from tests.conftest import fixture_text

SITEMAP = fixture_text("sap", "jobs_sitemap.xml")
POTSDAM_ID = "744000164758145"
BRATISLAVA_ID = "744000165032839"


def job_url(job_id: str) -> str:
    return re.search(rf"https://jobs\.sap\.com/en/jobs/{job_id}/[^<]+", SITEMAP).group(0)


def collector(session, **kwargs):
    return SapCollector(session=session, request_delay=0, **kwargs)


@responses.activate
def test_sitemap_filters_student_jobs_and_parses_json_ld(session):
    responses.get(SITEMAP_URL, body=SITEMAP, content_type="application/xml")
    responses.get(job_url(POTSDAM_ID), body=fixture_text("sap", f"detail_{POTSDAM_ID}.html"))
    responses.get(job_url(BRATISLAVA_ID), body=fixture_text("sap", f"detail_{BRATISLAVA_ID}.html"))
    responses.get(re.compile(r"https://jobs\.sap\.com/en/jobs/\d+/.*"), status=404)  # others: no fixture

    jobs = collector(session).fetch()

    fetched = [c.request.url for c in responses.calls]
    # 1 sitemap + 4 student-type pages; the 4 non-student jobs are never fetched
    assert len(fetched) == 5
    assert not any("data-engineer" in u or "principal" in u for u in fetched)
    # German working-student slugs are fetched first
    assert "working-student" in fetched[1] and "working-student" in fetched[2]

    by_id = {j.source_job_id: j for j in jobs}
    assert set(by_id) == {POTSDAM_ID, BRATISLAVA_ID}  # the 404 pages are skipped, retried next run
    potsdam = by_id[POTSDAM_ID]
    assert potsdam.id == make_job_id("sap", POTSDAM_ID)
    assert potsdam.title == "Working Student (f/m/d) - Full-Stack Software Developer for Applied AI Topics"
    assert potsdam.company == "SAP"
    assert potsdam.location == "Potsdam, BB, Germany"
    assert potsdam.employment_type == "werkstudent"
    assert potsdam.language == "en"
    assert potsdam.posted_at.date().isoformat() == "2026-12-02"
    assert potsdam.url.startswith("https://jobs.sap.com/en/jobs/744000164758145/")
    assert "Python" in potsdam.description and "<p>" not in potsdam.description
    assert by_id[BRATISLAVA_ID].employment_type == "praktikum"
    assert "Slovakia" in by_id[BRATISLAVA_ID].location


@responses.activate
def test_known_jobs_are_not_fetched_again(session):
    responses.get(SITEMAP_URL, body=SITEMAP)
    known_ids = {make_job_id("sap", i) for i in re.findall(r"/en/jobs/(\d+)/", SITEMAP)}
    jobs = collector(session, is_known=lambda job_id: job_id in known_ids).fetch()
    assert jobs == []
    assert len(responses.calls) == 1  # only the sitemap


@responses.activate
def test_max_details_caps_page_fetches(session):
    responses.get(SITEMAP_URL, body=SITEMAP)
    responses.get(job_url(POTSDAM_ID), body=fixture_text("sap", f"detail_{POTSDAM_ID}.html"))
    responses.get(re.compile(r"https://jobs\.sap\.com/en/jobs/\d+/.*"), status=404)
    collector(session, max_details=1).fetch()
    assert len(responses.calls) == 2


@responses.activate
def test_page_without_json_ld_is_skipped(session):
    responses.get(SITEMAP_URL, body=SITEMAP)
    responses.get(re.compile(r"https://jobs\.sap\.com/en/jobs/\d+/.*"), body="<html><body>No data</body></html>")
    assert collector(session).fetch() == []


def test_robots_disallowed_query_urls_are_never_requested():
    # robots.txt disallows ?q= / ?search= / ?keyword= / ?query= ; we only use the sitemap and job pages.
    assert "?" not in SITEMAP_URL
