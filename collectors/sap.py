"""SAP careers (jobs.sap.com).

What we found (December 2026), see README "Sources" for details:
  * No RSS feed and no public JSON search endpoint on jobs.sap.com.
  * The search page (/en/jobs/?employment=...) is a Next.js app that loads
    results in the browser, so its HTML contains no jobs.
  * The postings come from SmartRecruiters, but api.smartrecruiters.com's
    robots.txt disallows all bots except LinkedIn, so we do not use it.
  * robots.txt of jobs.sap.com allows everything except ?q= / ?search= /
    ?keyword= / ?query= URLs, and publishes a sitemap of all job pages.
  * Every job page carries schema.org ``JobPosting`` JSON-LD.

So: 1 request for the sitemap -> keep job URLs whose slug looks like a
student job (working student, intern, ...) -> fetch the page only for jobs
not yet in the database (capped per run, with a delay) -> parse JSON-LD.
Runs at most every ``min_interval_hours``.
"""

from __future__ import annotations

import json
import re
from typing import Any
from xml.etree import ElementTree

from bs4 import BeautifulSoup

from collectors.base import Collector
from collectors.text import guess_employment_type, guess_language, html_to_text, mentions_remote, parse_date
from core.models import Job, make_job_id

SITEMAP_URL = "https://jobs.sap.com/en/jobs/sitemap.xml"
_JOB_URL = re.compile(r"^https://jobs\.sap\.com/en/jobs/(\d+)/([^/?#]+)/?$")
# Slug words (between hyphens) that mark student-type jobs. "intern" must be a
# whole word, so "international-..." does not match.
DEFAULT_SLUG_PATTERN = (
    r"(?:^|-)(?:working-student|werkstudent\w*|students?|interns?|internships?|"
    r"praktik\w*|part-time|teilzeit|hiwi)(?:-|$)"
)
_GERMAN_HINT = re.compile(r"working-student|werkstudent|praktik|-fmd-|-mwd-|-wmd-|germany|deutschland", re.I)
_SCHEMA_TYPE = {"PART_TIME": "teilzeit", "INTERN": "praktikum", "FULL_TIME": "vollzeit"}


class SapCollector(Collector):
    name = "sap"
    min_interval_hours = 6.0

    def __init__(
        self,
        *,
        slug_pattern: str = DEFAULT_SLUG_PATTERN,
        max_details: int = 40,
        request_delay: float = 2.0,
        **kwargs: Any,
    ):
        super().__init__(request_delay=request_delay, **kwargs)
        self.slug_pattern = re.compile(slug_pattern, re.I)
        self.max_details = max_details

    def fetch(self) -> list[Job]:
        candidates = self._candidates(self.get(SITEMAP_URL).text)
        new = [(job_id, url) for job_id, url in candidates if not self.is_known(make_job_id(self.name, job_id))]
        # German-market slugs first ("working-student-fmd-..."), so the per-run cap
        # spends its page fetches on the most relevant jobs.
        new.sort(key=lambda pair: not _GERMAN_HINT.search(pair[1]))
        jobs: list[Job] = []
        failed = 0
        for job_id, url in new[: self.max_details]:
            try:
                job = self._parse_job_page(job_id, url, self.get(url).text)
            except Exception as exc:
                failed += 1
                self.log.warning("job page %s failed: %s", url, exc)
                continue
            if job:
                jobs.append(job)
        self.log.info(
            "sitemap: %d student-type jobs, %d new, %d pages fetched (%d failed, %d left for next run)",
            len(candidates), len(new), min(len(new), self.max_details), failed,
            max(0, len(new) - self.max_details),
        )
        return jobs

    def _candidates(self, sitemap_xml: str) -> list[tuple[str, str]]:
        root = ElementTree.fromstring(sitemap_xml.encode("utf-8"))
        out: list[tuple[str, str]] = []
        seen: set[str] = set()
        for loc in root.iter("{http://www.sitemaps.org/schemas/sitemap/0.9}loc"):
            match = _JOB_URL.match((loc.text or "").strip())
            if not match:
                continue
            job_id, slug = match.groups()
            if job_id in seen or not self.slug_pattern.search(slug):
                continue
            seen.add(job_id)
            out.append((job_id, match.group(0)))
        return out

    def _parse_job_page(self, job_id: str, url: str, html: str) -> Job | None:
        posting = _find_job_posting(html)
        if posting is None:
            self.log.warning("no JobPosting JSON-LD on %s", url)
            return None
        title = posting.get("title") or ""
        description = html_to_text(posting.get("description"))
        schema_types = posting.get("employmentType") or []
        if isinstance(schema_types, str):
            schema_types = [schema_types]
        employment_type = guess_employment_type(title) or next(
            (_SCHEMA_TYPE[t] for t in schema_types if t in _SCHEMA_TYPE), None
        )
        remote = True if (posting.get("jobLocationType") == "TELECOMMUTE"
                          or mentions_remote(title)) else None
        return Job.create(
            source=self.name,
            source_job_id=job_id,
            title=title,
            company="SAP",
            location=_location(posting.get("jobLocation")),
            remote=remote,
            employment_type=employment_type,
            language=guess_language(title, description),
            description=description,
            url=posting.get("url") or url,
            posted_at=parse_date(posting.get("datePosted")),
        )


def _find_job_posting(html: str) -> dict[str, Any] | None:
    soup = BeautifulSoup(html, "html.parser")
    for script in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(script.string or script.get_text() or "")
        except json.JSONDecodeError:
            continue
        for item in data if isinstance(data, list) else [data]:
            if isinstance(item, dict) and item.get("@type") == "JobPosting":
                return item
    return None


def _location(value: Any) -> str:
    places = value if isinstance(value, list) else [value] if value else []
    names = []
    for place in places:
        if not isinstance(place, dict):
            continue
        address = place.get("address") or {}
        name = place.get("name") or address.get("name") or ", ".join(
            p for p in (address.get("addressLocality"), address.get("addressCountry")) if p
        )
        if name and name not in names:
            names.append(name)
    return "; ".join(names)
