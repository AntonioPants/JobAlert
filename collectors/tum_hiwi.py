"""TUM student-assistant (HiWi) jobs from the official TUM job portal.

What we found (December 2026), see README "Sources":
  * The old board (portal.mytum.de/schwarzesbrett/hiwi_stellen) is gone: the
    MyTUM portal was shut down and points to the new portal https://jobs.tum.de
    (archive of old ads: jobs.mytum.de).
  * jobs.tum.de has an official RSS feed per category; students' jobs are
    category=student: https://jobs.tum.de/stellen/feed.xml?category=student&lang=de
  * Campus Heilbronn has no separate job board (chn.tum.de has no job pages);
    its HiWi jobs are posted on jobs.tum.de like every other TUM unit.
  * robots.txt allows /stellen and the feed.

The feed has no location, so for each NEW item we fetch its page once and read
the "Auf einen Blick" facts (Standort, Umfang, Beginn, Bewerbungsfrist) and the
schema.org JobPosting JSON-LD.
"""

from __future__ import annotations

import json
import re
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import urlsplit, urlunsplit
from xml.etree import ElementTree

from bs4 import BeautifulSoup

from collectors.base import Collector
from collectors.text import guess_language, html_to_text, mentions_remote, parse_date
from core.models import Job, make_job_id

FEED_URL = "https://jobs.tum.de/stellen/feed.xml?category=student&lang=de"
CAMPUSES = ("Heilbronn", "München", "Garching", "Freising", "Straubing", "Weihenstephan", "Ottobrunn")
UNKNOWN_LOCATION = "TUM (Standort siehe Anzeige)"
_FACTS_IN_DESCRIPTION = ("Einheit", "Umfang", "Laufzeit", "Beginn", "Bewerbungsfrist")


class TumHiwiCollector(Collector):
    name = "tum"
    min_interval_hours = 3.0

    def __init__(self, *, feed_url: str = FEED_URL, max_details: int = 40,
                 request_delay: float = 2.0, **kwargs: Any):
        super().__init__(request_delay=request_delay, **kwargs)
        self.feed_url = feed_url
        self.max_details = max_details

    def fetch(self) -> list[Job]:
        items = parse_feed(self.get(self.feed_url).text)
        new = [i for i in items if not self.is_known(make_job_id(self.name, i["guid"]))]
        jobs: list[Job] = []
        failed = 0
        for item in new[: self.max_details]:
            try:
                html = self.get(item["link"]).text
                jobs.append(self._to_job(item, html))
            except Exception as exc:
                # Skip for now; the job is not stored, so the next run retries it.
                failed += 1
                self.log.warning("job page %s failed: %s", item["link"], exc)
        self._listed = len(items)
        self.log.info("feed: %d items, %d new, %d pages failed", len(items), len(new), failed)
        return jobs

    def _to_job(self, item: dict[str, Any], html: str) -> Job:
        soup = BeautifulSoup(html, "html.parser")
        facts = _facts(soup)
        posting = _job_posting(soup)

        title = posting.get("title") or item["title"]
        body = html_to_text(posting.get("description"))
        unit = facts.get("Einheit") or item.get("unit") or ""
        fact_line = "; ".join(f"{k}: {facts[k]}" for k in _FACTS_IN_DESCRIPTION if facts.get(k))
        description = f"{fact_line}\n\n{body}".strip() if fact_line else body

        standort = facts.get("Standort", "")
        location = standort.split("·")[0].strip() if standort else _posting_locality(posting)
        if not location or location.lower().startswith("weitere"):
            mentioned = [c for c in CAMPUSES if c.lower() in f"{title}\n{body}".lower()]
            location = ", ".join(mentioned) or UNKNOWN_LOCATION

        return Job.create(
            source=self.name,
            source_job_id=item["guid"],
            title=title,
            company=f"TUM – {unit}" if unit else "Technische Universität München",
            location=location,
            remote=True if mentions_remote(standort, title) else None,
            employment_type="hiwi",
            language=guess_language(title, body),
            description=description,
            url=item["link"],
            posted_at=parse_date(posting.get("datePosted")) or item.get("pub_date"),
        )


def parse_feed(xml_text: str) -> list[dict[str, Any]]:
    root = ElementTree.fromstring(xml_text.encode("utf-8") if isinstance(xml_text, str) else xml_text)
    items = []
    for node in root.iter("item"):
        link = _clean_link((node.findtext("link") or "").strip())
        guid = (node.findtext("guid") or "").strip() or link
        if not link or not guid:
            continue
        pub = node.findtext("pubDate")
        try:
            pub_date = parsedate_to_datetime(pub) if pub else None
        except (TypeError, ValueError):
            pub_date = None
        items.append({
            "guid": guid,
            "title": (node.findtext("title") or "").strip(),
            "link": link,
            "unit": (node.findtext("description") or "").strip(),
            "pub_date": pub_date,
        })
    return items


def _clean_link(link: str) -> str:
    """Drop the feed's tracking query (?lang=de&ref=feed) for a stable, clean URL."""
    if not link:
        return link
    parts = urlsplit(link)
    return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))


def _facts(soup: BeautifulSoup) -> dict[str, str]:
    facts: dict[str, str] = {}
    for dt in soup.find_all("dt"):
        dd = dt.find_next_sibling("dd")
        key = dt.get_text(" ", strip=True)
        if dd and key and key not in facts:
            facts[key] = " ".join(dd.get_text(" ", strip=True).split())
    return facts


def _job_posting(soup: BeautifulSoup) -> dict[str, Any]:
    for script in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(script.string or script.get_text() or "")
        except json.JSONDecodeError:
            continue
        for item in data if isinstance(data, list) else [data]:
            if isinstance(item, dict) and item.get("@type") == "JobPosting":
                return item
    return {}


def _posting_locality(posting: dict[str, Any]) -> str:
    location = posting.get("jobLocation") or {}
    if isinstance(location, list):
        location = location[0] if location else {}
    return ((location.get("address") or {}).get("addressLocality") or "").strip()
