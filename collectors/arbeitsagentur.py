"""Bundesagentur für Arbeit (Jobbörse) via its public REST API.

Docs: https://github.com/bundesAPI/jobsuche-api
  search : GET /pc/v6/jobs?was=..&wo=..&umkreis=..   (the old /pc/v4/jobs returns 403 since 2026)
  details: GET /pc/v4/jobdetails/{base64(referenznummer)}
  header : X-API-Key: jobboerse-jobsuche

For every (search term x place) we run one search. For remote jobs we search
nationwide for "<term> remote" and "<term> Homeoffice" (the documented
``arbeitszeit=ho`` filter returns nothing on v6). Details (the description) are
fetched only for jobs that are not in the database yet.
"""

from __future__ import annotations

import base64
from collections.abc import Iterable
from typing import Any

from collectors.base import Collector
from collectors.text import guess_employment_type, guess_language, mentions_remote, parse_date
from core.config import Place
from core.models import Job, make_job_id

API_BASE = "https://rest.arbeitsagentur.de/jobboerse/jobsuche-service"
SEARCH_URL = f"{API_BASE}/pc/v6/jobs"
DETAIL_URL = f"{API_BASE}/pc/v4/jobdetails/{{code}}"
PUBLIC_URL = "https://www.arbeitsagentur.de/jobsuche/jobdetail/{refnr}"
API_KEY = "jobboerse-jobsuche"

# stellenangebotsart -> employment_type, used only when the title says nothing.
_ART_TO_TYPE = {"PRAKTIKUM_TRAINEE": "praktikum", "AUSBILDUNG": "ausbildung"}


class ArbeitsagenturCollector(Collector):
    name = "arbeitsagentur"
    min_interval_hours = 0.0  # official API: fine to call every run

    def __init__(
        self,
        *,
        terms: Iterable[str],
        places: Iterable[Place],
        include_remote: bool = True,
        days_back: int = 7,
        page_size: int = 100,
        max_pages: int = 3,
        max_details: int = 400,
        request_delay: float = 0.3,
        **kwargs: Any,
    ):
        super().__init__(request_delay=request_delay, **kwargs)
        self.terms = list(terms)
        self.places = list(places)
        self.include_remote = include_remote
        self.days_back = days_back
        self.page_size = page_size
        self.max_pages = max_pages
        self.max_details = max_details
        self.session.headers["X-API-Key"] = API_KEY

    # -- public ------------------------------------------------------------

    def fetch(self) -> list[Job]:
        items: dict[str, tuple[dict[str, Any], bool]] = {}  # refnr -> (item, from_remote_query)
        failures = 0
        queries = self._queries()
        for params, remote_query in queries:
            try:
                for item in self._search(params):
                    refnr = item.get("referenznummer")
                    if not refnr:
                        continue
                    _, seen_remote = items.get(refnr, (None, False))
                    items[refnr] = (item, seen_remote or remote_query)
            except Exception as exc:  # one bad query must not lose the others
                failures += 1
                self.log.warning("search %s failed: %s", params, exc)
        if queries and failures == len(queries):
            raise RuntimeError(f"all {failures} Arbeitsagentur searches failed")

        jobs: list[Job] = []
        details_fetched = 0
        for refnr, (item, remote_query) in items.items():
            detail: dict[str, Any] | None = None
            if not self.is_known(make_job_id(self.name, refnr)) and details_fetched < self.max_details:
                detail = self._detail(refnr)
                details_fetched += 1
            jobs.append(self._to_job(item, detail, remote_query))
        self.log.info(
            "%d queries (%d failed), %d unique jobs, %d detail pages fetched",
            len(queries), failures, len(jobs), details_fetched,
        )
        return jobs

    # -- internals ---------------------------------------------------------

    def _queries(self) -> list[tuple[dict[str, Any], bool]]:
        base = {"size": self.page_size, "veroeffentlichtseit": self.days_back}
        queries = [
            ({**base, "was": term, "wo": place.name, "umkreis": place.radius_km}, False)
            for term in self.terms
            for place in self.places
        ]
        if self.include_remote:
            queries += [
                ({**base, "was": f"{term} {word}"}, True)
                for term in self.terms
                for word in ("remote", "Homeoffice")
            ]
        return queries

    def _search(self, params: dict[str, Any]) -> Iterable[dict[str, Any]]:
        for page in range(1, self.max_pages + 1):
            data = self.get(SEARCH_URL, params={**params, "page": page}).json()
            results = data.get("ergebnisliste") or []  # key is absent when there are no hits
            yield from results
            total = int(data.get("maxErgebnisse") or 0)
            if len(results) < self.page_size or page * self.page_size >= total:
                break

    def _detail(self, refnr: str) -> dict[str, Any] | None:
        code = base64.b64encode(refnr.encode("utf-8")).decode("ascii")
        try:
            return self.get(DETAIL_URL.format(code=code)).json()
        except Exception as exc:
            self.log.warning("details for %s failed (%s); keeping search data only", refnr, exc)
            return None

    def _to_job(self, item: dict[str, Any], detail: dict[str, Any] | None, remote_query: bool) -> Job:
        data = {**item, **(detail or {})}
        refnr = data["referenznummer"]
        title = data.get("stellenangebotsTitel") or data.get("hauptberuf") or ""
        description = (detail or {}).get("stellenangebotsBeschreibung") or ""

        homeoffice = data.get("homeofficemoeglich")
        if homeoffice is True or mentions_remote(title):
            remote: bool | None = True
        elif homeoffice is False and not remote_query:
            remote = False
        else:
            remote = None

        employment_type = guess_employment_type(title)
        if employment_type is None and data.get("istGeringfuegigeBeschaeftigung"):
            employment_type = "minijob"
        if employment_type is None:
            employment_type = _ART_TO_TYPE.get(data.get("stellenangebotsart", ""))
        if employment_type is None and any(
            data.get(k) for k in ("arbeitszeitTeilzeitFlexibel", "arbeitszeitTeilzeitVormittag",
                                  "arbeitszeitTeilzeitNachmittag", "arbeitszeitTeilzeitAbend")
        ):
            employment_type = "teilzeit"

        return Job.create(
            source=self.name,
            source_job_id=refnr,
            title=title,
            company=data.get("firma") or "",
            location=_location(data.get("stellenlokationen") or []),
            remote=remote,
            employment_type=employment_type,
            language=guess_language(title, description),
            description=description,
            url=PUBLIC_URL.format(refnr=refnr),
            posted_at=parse_date(data.get("datumErsteVeroeffentlichung")
                            or (data.get("veroeffentlichungszeitraum") or {}).get("von")),
        )


def _location(locations: list[dict[str, Any]]) -> str:
    names = []
    for loc in locations:
        address = loc.get("adresse") or {}
        name = " ".join(p for p in (address.get("plz"), address.get("ort")) if p)
        if name and name not in names:
            names.append(name)
    return "; ".join(names)
