import json
import re

import pytest
import responses

from collectors import career_sites
from collectors.base import RobotsError
from collectors.career_sites import SitemapJobsCollector, WorkdayCollector, place_regex, slugify
from core.models import make_job_id
from tests.conftest import fixture_text

PLACES = ["Heilbronn", "Neckarsulm", "Stuttgart", "Bad Friedrichshall", "Öhringen"]
LIDL = "https://jobs.lidl.de"
JOB_URL = r"^https://jobs\.lidl\.de/jobs/[^/?#]+-(?P<id>\d+)$"


def lidl(session, **kwargs):
    return SitemapJobsCollector(
        name="lidl", company="Lidl", sitemaps=[f"{LIDL}/sitemap.xml"], child_sitemaps="jobs",
        job_url=JOB_URL, places=PLACES, place_in_slug=True, company_from_page=True,
        session=session, request_delay=0, **kwargs)


def mock_lidl(job_status=200):
    responses.get(f"{LIDL}/robots.txt", body=fixture_text("career_sites", "lidl_robots.txt"))
    responses.get(f"{LIDL}/sitemap.xml", body=fixture_text("career_sites", "lidl_sitemap_index.xml"))
    responses.get(f"{LIDL}/sitemap-content.xml", body="<urlset/>")  # must not be fetched
    responses.get(f"{LIDL}/sitemap-jobs.xml", body=fixture_text("career_sites", "lidl_sitemap_jobs.xml"))
    responses.get(re.compile(rf"{LIDL}/jobs/.*"), body=fixture_text("career_sites", "lidl_job.html"),
                  status=job_status)


def test_slugify_and_places():
    assert slugify("Bad Friedrichshall") == "bad-friedrichshall"
    assert slugify("Öhringen") == "oehringen"
    regex = place_regex(PLACES)
    assert regex.search("praktikum-it-neckarsulm-771182")
    assert regex.search("aushilfe-ohringen-1") and regex.search("aushilfe-oehringen-1")
    assert not regex.search("praktikum-heilbronner-strasse-essen-1")  # whole words only


@responses.activate
def test_sitemap_keeps_student_jobs_in_reachable_towns(session):
    mock_lidl()
    c = lidl(session)
    jobs = c.fetch()
    urls = [call.request.url for call in responses.calls]
    assert f"{LIDL}/sitemap-content.xml" not in urls
    ids = sorted(j.source_job_id for j in jobs)
    # 2 Neckarsulm internships + 1 Stuttgart student job; not the Schülerpraktikum,
    # the apprenticeship (Ausbildung) or the student job in Essen
    assert ids == ["762793", "771819", "773344"]
    assert c.listed == 3
    job = next(j for j in jobs if j.source_job_id == "773344")
    assert job.source == "lidl" and job.title == "Praktikum Controlling International - Supply Chain"
    assert "Neckarsulm" in job.location and job.company and job.description
    assert job.url == f"{LIDL}/jobs/praktikum-controlling-international-supply-chain-neckarsulm-773344"


@responses.activate
def test_only_new_jobs_are_fetched_and_cap_applies(session):
    mock_lidl()
    known = {make_job_id("lidl", "773344")}
    jobs = lidl(session, is_known=lambda i: i in known, max_details=1).fetch()
    page_calls = [c for c in responses.calls if "/jobs/" in c.request.url]
    assert len(page_calls) == 1 and len(jobs) == 1 and jobs[0].source_job_id != "773344"


@responses.activate
def test_robots_txt_is_obeyed(session):
    responses.get(f"{LIDL}/robots.txt", body="User-agent: *\nDisallow: /sitemap\n")
    with pytest.raises(RobotsError):
        lidl(session).fetch()
    assert [c.request.url for c in responses.calls] == [f"{LIDL}/robots.txt"]


@responses.activate
def test_all_pages_failing_is_an_error(session):
    mock_lidl(job_status=500)
    with pytest.raises(RuntimeError, match="all 3 job pages failed"):
        lidl(session).fetch()


@responses.activate
def test_page_without_json_ld_uses_page_text(session):
    mock_lidl()
    responses.replace(responses.GET, re.compile(rf"{LIDL}/jobs/.*"),
                      body="<html><head><title>x</title><meta property='og:title' content='Praktikum IT'>"
                           "</head><body><h1>Praktikum IT</h1><p>Wir suchen dich in Neckarsulm.</p></body></html>")
    jobs = lidl(session).fetch()
    assert {j.title for j in jobs} == {"Praktikum IT"} and "Neckarsulm" in jobs[0].description


WD = "https://valeo.wd3.myworkdayjobs.com"
API = f"{WD}/wday/cxs/valeo/valeo_jobs"


def valeo(session, **kwargs):
    return WorkdayCollector(name="valeo", company="Valeo", url=f"{WD}/de-DE/valeo_jobs",
                            terms=["Werkstudent"], places=PLACES + ["Bietigheim-Bissingen"],
                            session=session, request_delay=0, **kwargs)


@responses.activate
def test_workday_search_filters_places_and_reads_details(session):
    search = json.loads(fixture_text("career_sites", "valeo_search.json"))
    detail = json.loads(fixture_text("career_sites", "valeo_detail.json"))
    responses.get(f"{WD}/robots.txt", body=fixture_text("career_sites", "valeo_robots.txt"))
    responses.post(f"{API}/jobs", json=search)
    responses.get(re.compile(rf"{re.escape(API)}/job/.*"), json=detail)

    c = valeo(session)
    jobs = c.fetch()

    body = json.loads(responses.calls[1].request.body)
    assert body["searchText"] == "Werkstudent" and body["offset"] == 0
    assert c.listed == 2                                    # only the 2 Bietigheim-Bissingen jobs
    assert len([x for x in responses.calls if "/job/" in x.request.url]) == 2
    job = jobs[0]
    info = detail["jobPostingInfo"]
    assert job.title == info["title"] and job.company == "Valeo"
    assert "Bietigheim-Bissingen" in job.location and job.url == info["externalUrl"]
    assert job.employment_type == "werkstudent" and job.description


def test_workday_url_parsing():
    c = WorkdayCollector(name="v", company="V", url="https://acme.wd5.myworkdayjobs.com/en-US/Careers/",
                         terms=["x"], places=["Heilbronn"])
    assert c.api == "https://acme.wd5.myworkdayjobs.com/wday/cxs/acme/Careers"
    with pytest.raises(ValueError):
        WorkdayCollector(name="v", company="V", url="https://acme.wd5.myworkdayjobs.com/",
                         terms=["x"], places=["Heilbronn"])


def test_build_from_config():
    sources = {
        "workday": [{"name": "valeo", "company": "Valeo", "url": f"{WD}/valeo_jobs"}],
        "successfactors": [{"name": "zf", "company": "ZF", "url": "https://jobs.zf.com/"}],
        "sitemap": [{"name": "lidl", "company": "Lidl", "sitemap": f"{LIDL}/sitemap.xml",
                     "job_url": JOB_URL, "place_in_slug": True, "min_interval_hours": 4},
                    {"name": "off", "company": "X", "sitemap": "https://x", "job_url": "x", "enabled": False}],
    }
    built = career_sites.build(sources, PLACES, lambda _i: False)
    assert [c.name for c in built] == ["lidl", "zf", "valeo"]
    assert built[0].min_interval_hours == 4 and built[1].sitemaps == ["https://jobs.zf.com/sitemap.xml"]
    with pytest.raises(ValueError, match="unknown option"):
        career_sites.build({"sitemap": [{**sources["sitemap"][0], "typo": 1}]}, PLACES, None)
    with pytest.raises(ValueError, match="duplicate"):
        career_sites.build({"workday": sources["workday"] * 2}, PLACES, None)


def test_shipped_sources_config_is_valid():
    from core import config

    built = career_sites.build(config.load_sources(), PLACES, lambda _i: False)
    assert {"lidl", "kaufland", "schwarz", "rheinmetall", "valeo"} <= {c.name for c in built}
    assert all(c.check_robots for c in built)
