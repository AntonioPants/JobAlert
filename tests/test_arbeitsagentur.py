import base64
import json

import pytest
import responses

from collectors.arbeitsagentur import DETAIL_URL, SEARCH_URL, ArbeitsagenturCollector
from core.config import Place
from core.models import make_job_id
from tests.conftest import fixture_text

STUTTGART = json.loads(fixture_text("arbeitsagentur", "search_werkstudent_stuttgart.json"))
REMOTE = json.loads(fixture_text("arbeitsagentur", "search_werkstudent_remote.json"))
EMPTY = json.loads(fixture_text("arbeitsagentur", "search_empty.json"))


def detail_url(refnr: str) -> str:
    return DETAIL_URL.format(code=base64.b64encode(refnr.encode()).decode())


def add_details(rsps, refnrs):
    for refnr in refnrs:
        path = f"detail_{refnr}.json"
        try:
            body = json.loads(fixture_text("arbeitsagentur", path))
        except FileNotFoundError:
            body = {"referenznummer": refnr}  # minimal detail for jobs without a fixture
        rsps.get(detail_url(refnr), json=body)


def collector(session, **kwargs):
    defaults = dict(terms=["Werkstudent"], places=[Place("Stuttgart", 15)], include_remote=False,
                    session=session, request_delay=0)
    defaults.update(kwargs)
    return ArbeitsagenturCollector(**defaults)


@responses.activate
def test_maps_search_and_detail_fields(session):
    responses.get(SEARCH_URL, json=STUTTGART)
    add_details(responses, [j["referenznummer"] for j in STUTTGART["ergebnisliste"]])

    jobs = collector(session).fetch()

    assert len(jobs) == 4
    job = next(j for j in jobs if j.source_job_id == "20506-1730-S")
    assert job.id == make_job_id("arbeitsagentur", "20506-1730-S")
    assert job.title == "Werkstudent:in (m/w/d) Betontechnologie"
    assert job.company == "TPA GmbH"
    assert job.location == "70567 Stuttgart"  # plz + ort from stellenlokationen
    assert job.employment_type == "werkstudent"
    assert job.remote is False                     # homeofficemoeglich == false
    assert job.url == "https://www.arbeitsagentur.de/jobsuche/jobdetail/20506-1730-S"
    assert job.posted_at is not None and job.posted_at.tzinfo is not None
    assert len(job.description) > 200              # from the detail endpoint
    assert job.language == "de"

    search_call = responses.calls[0].request
    assert search_call.headers["X-API-Key"] == "jobboerse-jobsuche"
    assert "was=Werkstudent" in search_call.url and "wo=Stuttgart" in search_call.url
    assert "umkreis=15" in search_call.url and "veroeffentlichtseit=7" in search_call.url


@responses.activate
def test_details_only_for_new_jobs(session):
    responses.get(SEARCH_URL, json=STUTTGART)
    refnrs = [j["referenznummer"] for j in STUTTGART["ergebnisliste"]]
    known = {make_job_id("arbeitsagentur", r) for r in refnrs[1:]}
    add_details(responses, refnrs[:1])

    jobs = collector(session, is_known=lambda job_id: job_id in known).fetch()

    detail_calls = [c for c in responses.calls if "/jobdetails/" in c.request.url]
    assert len(detail_calls) == 1
    assert len(jobs) == 4  # known jobs are still returned (cheap), run.py skips them


@responses.activate
def test_remote_queries_and_dedupe_across_queries(session):
    # Both the local and the remote searches return results; refnrs are merged.
    responses.get(SEARCH_URL, json=STUTTGART)
    responses.get(SEARCH_URL, json=REMOTE)
    responses.get(SEARCH_URL, json=REMOTE)
    add_details(responses, [j["referenznummer"] for j in STUTTGART["ergebnisliste"] + REMOTE["ergebnisliste"]])

    jobs = collector(session, include_remote=True).fetch()

    searches = [c.request.url for c in responses.calls if c.request.url.startswith(SEARCH_URL)]
    assert len(searches) == 3
    assert any("was=Werkstudent+remote" in u and "wo=" not in u for u in searches)
    assert any("was=Werkstudent+Homeoffice" in u for u in searches)
    assert len(jobs) == 4 + 3
    by_ref = {j.source_job_id: j for j in jobs}
    assert by_ref["10001-1004101597-S"].remote is True    # homeofficemoeglich == true
    assert by_ref["12465-1660860-1-S"].remote is None     # found via remote search, flag false: unknown


@responses.activate
def test_empty_result_has_no_list_key(session):
    responses.get(SEARCH_URL, json=EMPTY)
    assert collector(session).fetch() == []


@responses.activate
def test_one_failing_query_does_not_lose_the_others(session):
    responses.get(SEARCH_URL, status=500)  # first query: retried, then fails
    responses.get(SEARCH_URL, status=500)
    responses.get(SEARCH_URL, status=500)
    responses.get(SEARCH_URL, json=STUTTGART)
    add_details(responses, [j["referenznummer"] for j in STUTTGART["ergebnisliste"]])

    jobs = collector(session, places=[Place("Heilbronn", 25), Place("Stuttgart", 15)]).fetch()
    assert len(jobs) == 4


@responses.activate
def test_all_queries_failing_raises(session):
    responses.get(SEARCH_URL, status=503)
    with pytest.raises(RuntimeError, match="all 1 Arbeitsagentur searches failed"):
        collector(session).fetch()


@responses.activate
def test_job_without_detail_page_keeps_search_data(session):
    responses.get(SEARCH_URL, json=STUTTGART)
    for job in STUTTGART["ergebnisliste"]:
        responses.get(detail_url(job["referenznummer"]), status=404)
    jobs = collector(session).fetch()
    assert len(jobs) == 4 and all(j.description == "" for j in jobs)


@responses.activate
def test_temporary_detail_failure_postpones_the_job(session):
    """A new job is not stored without its description; the next run tries again."""
    responses.get(SEARCH_URL, json=STUTTGART)
    refnrs = [j["referenznummer"] for j in STUTTGART["ergebnisliste"]]
    add_details(responses, refnrs[1:])
    responses.get(detail_url(refnrs[0]), status=503)
    jobs = collector(session).fetch()
    assert sorted(j.source_job_id for j in jobs) == sorted(refnrs[1:])


@responses.activate
def test_detail_cap_postpones_the_rest(session):
    responses.get(SEARCH_URL, json=STUTTGART)
    add_details(responses, [j["referenznummer"] for j in STUTTGART["ergebnisliste"]])
    c = collector(session, max_details=2)
    jobs = c.fetch()
    assert len(jobs) == 2 and all(j.description is not None for j in jobs)
    assert c.listed == 4  # monitoring still sees what the source listed


@responses.activate
def test_minijob_flag_sets_employment_type(session):
    item = {**STUTTGART["ergebnisliste"][0], "stellenangebotsTitel": "Verkäufer (m/w/d)",
            "istGeringfuegigeBeschaeftigung": True, "referenznummer": "X-1"}
    responses.get(SEARCH_URL, json={"ergebnisliste": [item], "maxErgebnisse": 1})
    responses.get(detail_url("X-1"), status=404)
    [job] = collector(session).fetch()
    assert job.employment_type == "minijob"


@responses.activate
def test_paginates_until_all_results(session):
    page1 = {"ergebnisliste": STUTTGART["ergebnisliste"][:2], "maxErgebnisse": 4}
    page2 = {"ergebnisliste": STUTTGART["ergebnisliste"][2:], "maxErgebnisse": 4}
    responses.get(SEARCH_URL, json=page1)
    responses.get(SEARCH_URL, json=page2)
    add_details(responses, [j["referenznummer"] for j in STUTTGART["ergebnisliste"]])
    jobs = collector(session, page_size=2).fetch()
    assert len(jobs) == 4
    pages = [c.request.url for c in responses.calls if c.request.url.startswith(SEARCH_URL)]
    assert "page=1" in pages[0] and "page=2" in pages[1]
