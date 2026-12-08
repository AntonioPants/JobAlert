"""Company career sites, configured in config/sources.yaml (no code per company).

Three kinds of site:

``sitemap``         Any site that lists its job pages in a sitemap and marks each page
                    with schema.org JobPosting JSON-LD (Lidl, Kaufland, Schwarz Group,
                    Rheinmetall, ...).
``successfactors``  SAP SuccessFactors career sites (``jobs.<company>.com``). Same as
                    ``sitemap`` with the right defaults: give ``url`` and ``company``.
``workday``         Workday career sites (``<tenant>.wd3.myworkdayjobs.com/<site>``),
                    through the JSON search endpoint the site itself uses.

How each run stays polite:
  * robots.txt is read once per host and run, and every URL is checked against it;
  * only URLs whose slug looks like a student-type job are kept (``include``), and
    on sites that put the town in the URL, only reachable towns (``place_in_slug``);
  * job pages are fetched only for jobs not yet in the database, at most
    ``max_details`` per run, with ``request_delay`` seconds between requests;
  * the whole source runs at most every ``min_interval_hours``.
"""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import unquote, urljoin, urlsplit
from xml.etree import ElementTree

from bs4 import BeautifulSoup

from collectors import jsonld
from collectors.base import Collector
from collectors.text import guess_employment_type, guess_language, html_to_text, mentions_remote, parse_date
from core.models import Job, make_job_id

# Slug words that mark jobs a student can do alongside studies.
DEFAULT_INCLUDE = (
    r"(?:^|-)(?:working-students?|werkstudent\w*|werkstudierende\w*|studentenjob\w*|studentische\w*|"
    r"students?|student-assistant|interns?|internships?|praktik\w*|hiwi|aushilf\w*|minijob\w*|"
    r"nebenjob\w*|part-time|teilzeit)(?:-|$)"
)
DEFAULT_EXCLUDE = (
    r"(?:^|-)(?:schueler\w*|schuler\w*|ausbildung\w*|auszubildende\w*|azubi\w*|duales?|dual|"
    r"abschlussarbeit\w*|masterarbeit\w*|bachelorarbeit\w*|thesis|masterand\w*|bachelorand\w*|"
    r"pflichtpraktikum\w*)(?:-|$)"
)
_FOLD = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss"})


def slugify(text: str) -> str:
    """'Bad Friedrichshall' -> 'bad-friedrichshall'; 'Öhringen' -> 'oehringen'."""
    text = unquote(text).lower().translate(_FOLD)
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-")


def place_regex(places: list[str]) -> re.Pattern[str] | None:
    """Matches a slug that contains one of the towns as whole words."""
    variants: set[str] = set()
    for name in places:
        variants.add(slugify(name))
        # 'Öhringen' is also written 'ohringen' in some URLs
        variants.add(re.sub(r"[^a-z0-9]+", "-", unquote(name).lower()
                            .translate(str.maketrans("äöüß", "aous"))).strip("-"))
    variants.discard("")
    if not variants:
        return None
    alternatives = "|".join(sorted((re.escape(v) for v in variants), key=len, reverse=True))
    return re.compile(rf"(?:^|-)(?:{alternatives})(?:-|$)")


class SitemapJobsCollector(Collector):
    """Sitemap -> student-type slugs in reachable towns -> new job pages -> JSON-LD."""

    check_robots = True

    def __init__(
        self,
        *,
        name: str,
        company: str,
        sitemaps: list[str],
        job_url: str,
        places: list[str] | None = None,
        include: str | None = DEFAULT_INCLUDE,
        exclude: str | None = DEFAULT_EXCLUDE,
        place_in_slug: bool = False,
        child_sitemaps: str | None = None,
        company_from_page: bool = False,
        default_town: str | None = None,
        max_details: int = 30,
        request_delay: float = 2.0,
        min_interval_hours: float = 6.0,
        **kwargs: Any,
    ):
        self.name = name
        self.min_interval_hours = min_interval_hours
        super().__init__(request_delay=request_delay, **kwargs)
        self.company = company
        self.sitemaps = sitemaps
        self.job_url = re.compile(job_url)
        self.include = re.compile(include, re.I) if include else None
        self.exclude = re.compile(exclude, re.I) if exclude else None
        self.places = place_regex(places or []) if place_in_slug else None
        if place_in_slug and self.places is None:
            raise ValueError(f"{name}: place_in_slug needs a list of places")
        self.child_sitemaps = re.compile(child_sitemaps, re.I) if child_sitemaps else None
        self.company_from_page = company_from_page
        self.default_town = default_town
        self.max_details = max_details

    # -- sitemap -----------------------------------------------------------

    def _sitemap_urls(self, url: str, depth: int = 0) -> list[str]:
        root = ElementTree.fromstring(self.get(url).content)
        tag = root.tag.rsplit("}", 1)[-1]
        locs = [(el.text or "").strip() for el in root.iter() if el.tag.rsplit("}", 1)[-1] == "loc"]
        if tag != "sitemapindex":
            return locs
        if depth >= 2:
            return []
        urls: list[str] = []
        for loc in locs:
            child = urljoin(url, loc)
            if self.child_sitemaps and not self.child_sitemaps.search(urlsplit(child).path):  # not the host
                continue
            urls += self._sitemap_urls(child, depth + 1)
        return urls

    def candidates(self) -> list[tuple[str, str]]:
        """(source_job_id, url) of student-type jobs, in sitemap order, without duplicates."""
        out: dict[str, str] = {}
        for sitemap in self.sitemaps:
            for url in self._sitemap_urls(sitemap):
                match = self.job_url.search(url)
                if not match:
                    continue
                job_id = match.groupdict().get("id") or urlsplit(url).path.rstrip("/")
                slug = slugify(urlsplit(url).path)
                if self.include and not self.include.search(slug):
                    continue
                if self.exclude and self.exclude.search(slug):
                    continue
                if self.places and not self.places.search(slug):
                    continue
                out.setdefault(job_id, url)
        return list(out.items())

    # -- jobs --------------------------------------------------------------

    def fetch(self) -> list[Job]:
        candidates = self.candidates()
        self._listed = len(candidates)
        new = [(jid, url) for jid, url in candidates if not self.is_known(make_job_id(self.name, jid))]
        jobs: list[Job] = []
        failed = 0
        for job_id, url in new[: self.max_details]:
            try:
                job = self.parse_job_page(job_id, url, self.get(url).text)
            except Exception as exc:  # one broken page must not stop the rest
                failed += 1
                self.log.warning("job page %s failed: %s", url, exc)
                continue
            jobs.append(job)
        if new and failed == min(len(new), self.max_details):
            raise RuntimeError(f"all {failed} job pages failed")
        self.log.info(
            "sitemap: %d matching jobs, %d new, %d pages fetched (%d failed, %d left for next run)",
            len(candidates), len(new), min(len(new), self.max_details), failed,
            max(0, len(new) - self.max_details),
        )
        return jobs

    def parse_job_page(self, job_id: str, url: str, html: str) -> Job:
        posting = jsonld.find_job_posting(html)
        if posting is None:
            return self._job_without_jsonld(job_id, url, html)
        title = html_to_text(posting.get("title")) or _title_from_html(html) or job_id
        description = html_to_text(posting.get("description"))
        company = (jsonld.organisation(posting) if self.company_from_page else None) or self.company
        remote = True if (posting.get("jobLocationType") == "TELECOMMUTE" or mentions_remote(title)) else None
        return Job.create(
            source=self.name,
            source_job_id=job_id,
            title=title,
            company=company,
            location=jsonld.location(posting.get("jobLocation"), self.default_town),
            remote=remote,
            employment_type=jsonld.employment_type(posting, title),
            language=guess_language(title, description),
            description=description,
            url=url,  # the URL we checked against robots.txt, not one from the page
            posted_at=parse_date(posting.get("datePosted")),
        )

    def _job_without_jsonld(self, job_id: str, url: str, html: str) -> Job:
        """Fallback: page title + visible text. Stored, so it is not fetched again."""
        self.log.info("no JobPosting JSON-LD on %s; using the page text", url)
        soup = BeautifulSoup(html, "html.parser")
        for tag in soup(["script", "style", "nav", "header", "footer", "noscript"]):
            tag.decompose()
        title = _title_from_html(html) or job_id
        text = html_to_text(str(soup.body or soup))
        return Job.create(
            source=self.name, source_job_id=job_id, title=title, company=self.company,
            location=self.default_town or "", remote=True if mentions_remote(title) else None,
            employment_type=guess_employment_type(title), language=guess_language(title, text),
            description=text, url=url,
        )


def _title_from_html(html: str) -> str:
    soup = BeautifulSoup(html, "html.parser")
    meta = soup.find("meta", property="og:title")
    if meta and meta.get("content"):
        return str(meta["content"]).strip()
    h1 = soup.find("h1")
    return h1.get_text(" ", strip=True) if h1 else ""


class WorkdayCollector(Collector):
    """Workday career site via its JSON search (the endpoint the site's own page calls).

    ``url`` is the career site as you open it in the browser, e.g.
    https://valeo.wd3.myworkdayjobs.com/valeo_jobs (a language part like /de-DE/ is ignored).
    """

    check_robots = True
    PAGE_SIZE = 20

    def __init__(
        self,
        *,
        name: str,
        company: str,
        url: str,
        terms: list[str],
        places: list[str],
        tenant: str | None = None,
        max_pages: int = 5,
        max_details: int = 30,
        request_delay: float = 1.5,
        min_interval_hours: float = 6.0,
        **kwargs: Any,
    ):
        self.name = name
        self.min_interval_hours = min_interval_hours
        super().__init__(request_delay=request_delay, **kwargs)
        parts = urlsplit(url)
        segments = [s for s in parts.path.split("/") if s and not re.fullmatch(r"[a-z]{2}-[A-Z]{2}", s)]
        if not parts.netloc or not segments:
            raise ValueError(f"{name}: Workday url must look like https://<tenant>.wd3.myworkdayjobs.com/<site>")
        self.host = f"{parts.scheme or 'https'}://{parts.netloc}"
        self.site = segments[0]
        self.tenant = tenant or parts.netloc.split(".")[0]
        self.api = f"{self.host}/wday/cxs/{self.tenant}/{self.site}"
        self.company = company
        self.terms = terms
        self.places = place_regex(places)
        self.max_pages = max_pages
        self.max_details = max_details

    def _wanted(self, locations_text: str) -> bool:
        if re.fullmatch(r"\d+\s+\w+", locations_text.strip()):  # "3 Locations" / "3 Standorte"
            return True  # decided on the detail page
        return bool(self.places and self.places.search(slugify(locations_text)))

    def search(self) -> dict[str, dict[str, Any]]:
        """Postings per externalPath, from all search terms, in reachable places."""
        found: dict[str, dict[str, Any]] = {}
        for term in self.terms:
            for page in range(self.max_pages):
                data = self.post_json(f"{self.api}/jobs", {
                    "appliedFacets": {}, "limit": self.PAGE_SIZE,
                    "offset": page * self.PAGE_SIZE, "searchText": term,
                })
                postings = data.get("jobPostings") or []
                for posting in postings:
                    path = posting.get("externalPath")
                    if path and self._wanted(posting.get("locationsText") or ""):
                        found.setdefault(path, posting)
                total = int(data.get("total") or 0)
                if not postings or (page + 1) * self.PAGE_SIZE >= total:
                    break
        return found

    def fetch(self) -> list[Job]:
        found = self.search()
        self._listed = len(found)
        new = [path for path in found if not self.is_known(make_job_id(self.name, _workday_id(path)))]
        jobs: list[Job] = []
        failed = 0
        for path in new[: self.max_details]:
            try:
                info = self.get(f"{self.api}{path}").json().get("jobPostingInfo") or {}
                jobs.append(self.parse_detail(path, info))
            except Exception as exc:
                failed += 1
                self.log.warning("job %s failed: %s", path, exc)
        if new and failed == min(len(new), self.max_details):
            raise RuntimeError(f"all {failed} job details failed")
        self.log.info("search: %d jobs in reachable places, %d new, %d fetched (%d failed)",
                      len(found), len(new), min(len(new), self.max_details), failed)
        return jobs

    def parse_detail(self, path: str, info: dict[str, Any]) -> Job:
        title = info.get("title") or path.rsplit("/", 1)[-1]
        description = html_to_text(info.get("jobDescription"))
        locations = [info.get("location"), *(info.get("additionalLocations") or [])]
        country = (info.get("country") or {}).get("descriptor")
        location = "; ".join(dict.fromkeys(str(loc) for loc in locations if loc))
        if country and location and country not in location:
            location = f"{location}, {country}"
        time_type = (info.get("timeType") or "").lower()
        employment_type = guess_employment_type(title) or (
            "teilzeit" if "part" in time_type else "vollzeit" if "full" in time_type else None)
        remote_type = str(info.get("remoteType") or "")
        remote = True if (re.search(r"remote|home", remote_type, re.I) or mentions_remote(title)) else None
        return Job.create(
            source=self.name,
            source_job_id=_workday_id(path),
            title=title,
            company=self.company,
            location=location,
            remote=remote,
            employment_type=employment_type,
            language=guess_language(title, description),
            description=description,
            url=info.get("externalUrl") or f"{self.host}/{self.site}{path}",
            posted_at=parse_date(info.get("startDate")),
        )


def _workday_id(external_path: str) -> str:
    """'/job/Town/Title_REQ123-1' -> 'Title_REQ123-1' (stable while the posting exists)."""
    return external_path.rstrip("/").rsplit("/", 1)[-1]


# --- building collectors from config/sources.yaml -------------------------------

_SITEMAP_OPTIONS = {"include", "exclude", "place_in_slug", "child_sitemaps", "company_from_page",
                    "default_town", "max_details", "request_delay", "min_interval_hours"}
_WORKDAY_OPTIONS = {"tenant", "max_pages", "max_details", "request_delay", "min_interval_hours"}
DEFAULT_WORKDAY_TERMS = ["Werkstudent", "Working Student", "Praktikum", "Intern", "Student"]


def _options(entry: dict[str, Any], allowed: set[str]) -> dict[str, Any]:
    unknown = set(entry) - allowed - {"name", "company", "url", "sitemap", "sitemaps", "job_url",
                                      "terms", "enabled", "note"}
    if unknown:
        raise ValueError(f"{entry.get('name')}: unknown option(s) {', '.join(sorted(unknown))}")
    return {k: v for k, v in entry.items() if k in allowed}


def build(sources: dict[str, Any], places: list[str], is_known: Any) -> list[Collector]:
    """Collectors for every enabled entry in config/sources.yaml."""
    collectors: list[Collector] = []
    for entry in sources.get("sitemap") or []:
        if entry.get("enabled", True):
            sitemaps = entry.get("sitemaps") or [entry["sitemap"]]
            collectors.append(SitemapJobsCollector(
                name=entry["name"], company=entry["company"], sitemaps=sitemaps, job_url=entry["job_url"],
                places=places, is_known=is_known, **_options(entry, _SITEMAP_OPTIONS)))
    for entry in sources.get("successfactors") or []:
        if entry.get("enabled", True):
            base = entry["url"].rstrip("/")
            options = {"place_in_slug": True, **_options(entry, _SITEMAP_OPTIONS)}
            collectors.append(SitemapJobsCollector(
                name=entry["name"], company=entry["company"], sitemaps=[f"{base}/sitemap.xml"],
                job_url=entry.get("job_url") or r"/job/[^/]+/(?P<id>\d+)/?$",
                places=places, is_known=is_known, **options))
    for entry in sources.get("workday") or []:
        if entry.get("enabled", True):
            collectors.append(WorkdayCollector(
                name=entry["name"], company=entry["company"], url=entry["url"],
                terms=entry.get("terms") or DEFAULT_WORKDAY_TERMS, places=places, is_known=is_known,
                **_options(entry, _WORKDAY_OPTIONS)))
    names = [c.name for c in collectors]
    duplicates = {n for n in names if names.count(n) > 1}
    if duplicates:
        raise ValueError(f"config/sources.yaml: duplicate source name(s) {', '.join(sorted(duplicates))}")
    return collectors
