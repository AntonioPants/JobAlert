"""LinkedIn and Indeed job-alert e-mails, read from a Gmail label over IMAP.

LinkedIn and Indeed forbid scraping, so we never fetch their websites. Instead
the user subscribes to their e-mail job alerts, a Gmail filter puts those
e-mails under a label (default "job-alerts"), and this collector reads that
label (read-only: nothing is marked as read, moved or deleted) and extracts
title, company, location and link from each job card.

Settings (environment variables / GitHub Secrets):
  GMAIL_ADDRESS        the Gmail address that receives the alerts
  GMAIL_APP_PASSWORD   a Google "app password" (needs 2-Step Verification)
  GMAIL_LABEL          label to read (default: job-alerts)
  EMAIL_LOOKBACK_DAYS  only e-mails from the last N days (default: 3)

Without GMAIL_ADDRESS / GMAIL_APP_PASSWORD the collector is skipped.

Check what it extracts from your real inbox with:
  python -m collectors.email_alerts
"""

from __future__ import annotations

import email
import imaplib
import os
import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from email.policy import default as default_policy
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

from bs4 import BeautifulSoup, Tag

from collectors.base import Collector
from collectors.text import guess_employment_type, guess_language, mentions_remote
from core.models import Job, utcnow

IMAP_HOST = "imap.gmail.com"
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")

# Lines in a job card that are badges / noise, not company or location.
_NOISE = re.compile(
    r"^(?:view job|view jobs?|see all jobs|apply( now)?|easy apply|einfach bewerben|leicht bewerben|"
    r"jetzt bewerben|schnell bewerben|neu|new|actively recruiting|aktiv auf der suche|promoted|"
    r"gesponsert|sponsored|beworben|applied|be an early applicant|frühzeitig bewerben|"
    r"top applicant|alumni.*|.*\bconnections?\b.*|.*\bkontakte?\b.*|.*\bapplicants?\b.*|"
    r".*\bbewerber(?:innen)?\b.*|vor \d+.*|\d+\s*(?:minutes?|hours?|days?|weeks?)\s+ago|"
    r"(?:just )?posted.*|heute|today|gestern|yesterday|\d[.,]\d\s*★?|★+|"
    r".*\b(?:pro stunde|per hour|pro monat|per month|pro jahr|per year)\b.*|.*[€$£]\s*\d.*|"
    r"responds? .*|antwortet .*|urgently hiring|dringend gesucht|·)$",
    re.I,
)


@dataclass
class AlertCard:
    job_id: str
    title: str
    company: str
    location: str
    url: str


@dataclass(frozen=True)
class AlertSite:
    source: str                       # Job.source value
    sender: re.Pattern[str]           # matches the From: header
    job_id: Callable[[str], str | None]
    canonical_url: Callable[[str, str], str]  # (job_id, original href) -> clean URL


def _linkedin_job_id(href: str) -> str | None:
    match = re.search(r"linkedin\.com/(?:comm/)?jobs/view/(?:[^/?#\s]*?-)?(\d{6,})", unquote(href))
    return match.group(1) if match else None


def _indeed_job_id(href: str) -> str | None:
    url = href
    for _ in range(3):  # tracking links can wrap the real URL (url-encoded) once or twice
        parts = urlsplit(url)
        if "indeed." not in parts.netloc and "indeed." not in url:
            return None
        query = parse_qs(parts.query)
        for key in ("jk", "vjk"):
            for value in query.get(key, []):
                if re.fullmatch(r"[0-9a-f]{16}", value):
                    return value
        match = re.search(r"[?&](?:jk|vjk)=([0-9a-f]{16})", url)
        if match:
            return match.group(1)
        url = unquote(url)
    return None


def _indeed_url(job_id: str, href: str) -> str:
    host = urlsplit(href).netloc
    if not re.fullmatch(r"(?:[a-z]{2}\.)?indeed\.(?:com|de)", host):
        host = "de.indeed.com"
    return f"https://{host}/viewjob?jk={job_id}"


LINKEDIN = AlertSite(
    source="linkedin_email",
    sender=re.compile(r"linkedin\.com", re.I),
    job_id=_linkedin_job_id,
    canonical_url=lambda job_id, _href: f"https://www.linkedin.com/jobs/view/{job_id}/",
)
INDEED = AlertSite(
    source="indeed_email",
    sender=re.compile(r"indeed\.(?:com|de)", re.I),
    job_id=_indeed_job_id,
    canonical_url=_indeed_url,
)
SITES = (LINKEDIN, INDEED)


# --- parsing ---------------------------------------------------------------

def parse_message(raw: bytes | str) -> tuple[AlertSite | None, list[AlertCard], datetime | None]:
    """Parse one alert e-mail. Returns (site, cards, sent_date)."""
    msg = (email.message_from_bytes(raw, policy=default_policy) if isinstance(raw, bytes)
           else email.message_from_string(raw, policy=default_policy))
    assert isinstance(msg, EmailMessage)
    sender = str(msg.get("From", ""))
    site = next((s for s in SITES if s.sender.search(sender)), None)
    try:
        sent = parsedate_to_datetime(str(msg["Date"])) if msg["Date"] else None
    except (TypeError, ValueError):
        sent = None

    html_part = msg.get_body(preferencelist=("html",))
    text_part = msg.get_body(preferencelist=("plain",))
    html = html_part.get_content() if html_part else ""
    text = text_part.get_content() if text_part else ""

    candidates = [site] if site else list(SITES)  # unknown sender (e.g. forwarded): try both
    for candidate in candidates:
        cards = parse_html_cards(html, candidate) if html else []
        if not cards and text:
            cards = parse_text_cards(text, candidate)
        if cards:
            return candidate, cards, sent
    return site, [], sent


def parse_html_cards(html: str, site: AlertSite) -> list[AlertCard]:
    soup = BeautifulSoup(html, "html.parser")
    anchors: dict[str, list[Tag]] = {}
    for a in soup.find_all("a", href=True):
        job_id = site.job_id(a["href"])
        if job_id:
            anchors.setdefault(job_id, []).append(a)

    cards = []
    for job_id, links in anchors.items():
        texts = [_text(a) for a in links]
        title_index = max(range(len(links)), key=lambda i: (not _NOISE.match(texts[i]), len(texts[i])))
        title_link, title = links[title_index], texts[title_index]
        if not title or _NOISE.match(title):
            continue
        container = _card_container(title_link, job_id, site)
        lines = [line for line in _lines(container) if line != title and not _NOISE.match(line)]
        company, location = _company_location(lines)
        cards.append(AlertCard(job_id, title, company, location,
                               site.canonical_url(job_id, title_link["href"])))
    return cards


def parse_text_cards(text: str, site: AlertSite) -> list[AlertCard]:
    """Plain-text alerts: blocks of title / company / location followed by a job link."""
    cards: list[AlertCard] = []
    block: list[str] = []  # informative lines since the last job link / separator
    for raw_line in text.splitlines():
        line = " ".join(raw_line.split())
        urls = re.findall(r"https?://\S+", line)
        job_id = next((site.job_id(u) for u in urls if site.job_id(u)), None)
        if job_id:
            info = block[-3:]  # title, company, location come right before the link
            if info and job_id not in {c.job_id for c in cards}:
                company, location = _company_location(info[1:])
                cards.append(AlertCard(job_id, info[0], company, location,
                                       site.canonical_url(job_id, urls[0])))
            block = []
        elif line and set(line) <= set("-=_*~"):
            block = []  # separator line between cards
        elif line and not urls and not _NOISE.match(line):
            block.append(line)
    return cards


def _text(tag: Tag) -> str:
    return " ".join(tag.get_text(" ", strip=True).split())


def _lines(tag: Tag) -> list[str]:
    out = []
    for s in tag.stripped_strings:
        s = " ".join(s.split())
        if s and s not in out:
            out.append(s)
    return out


def _card_container(link: Tag, job_id: str, site: AlertSite) -> Tag:
    """The largest ancestor of ``link`` that contains no link to another job."""
    node: Tag = link
    while isinstance(node.parent, Tag) and node.parent.name not in ("body", "html", "[document]"):
        ids = {site.job_id(a["href"]) for a in node.parent.find_all("a", href=True)}
        ids.discard(None)
        if ids - {job_id}:
            break
        node = node.parent
    return node


def _company_location(lines: list[str]) -> tuple[str, str]:
    if not lines:
        return "", ""
    first = lines[0]
    for sep in (" · ", " • "):
        if sep in first:
            company, location = first.split(sep, 1)
            return company.strip(), location.strip()
    return first, (lines[1] if len(lines) > 1 else "")


# --- collector -------------------------------------------------------------

class EmailAlertsCollector(Collector):
    name = "email_alerts"
    expect_results = False  # an inbox without new alert e-mails is normal
    min_interval_hours = 0.0

    def __init__(
        self,
        *,
        address: str | None = None,
        app_password: str | None = None,
        label: str | None = None,
        lookback_days: int | None = None,
        max_messages: int = 200,
        imap_factory: Callable[[], Any] | None = None,
        **kwargs: Any,
    ):
        super().__init__(**kwargs)
        self.address = address if address is not None else os.environ.get("GMAIL_ADDRESS", "").strip()
        self.app_password = (app_password if app_password is not None
                             else os.environ.get("GMAIL_APP_PASSWORD", "")).replace(" ", "")
        self.label = label or os.environ.get("GMAIL_LABEL", "").strip() or "job-alerts"
        self.lookback_days = int(lookback_days if lookback_days is not None
                                 else os.environ.get("EMAIL_LOOKBACK_DAYS") or 3)
        self.max_messages = max_messages
        self.imap_factory = imap_factory or (lambda: imaplib.IMAP4_SSL(IMAP_HOST, 993, timeout=30))

    @property
    def configured(self) -> bool:
        return bool(self.address and self.app_password)

    def fetch(self) -> list[Job]:
        if not self.configured:
            self.log.info("skipped: GMAIL_ADDRESS / GMAIL_APP_PASSWORD not set")
            return []
        messages = self._with_retries(self._read_messages)
        jobs: dict[str, Job] = {}
        unparsed = 0
        for raw in messages:
            site, cards, sent = parse_message(raw)
            if not cards:
                unparsed += 1
                continue
            assert site is not None
            for card in cards:
                job = Job.create(
                    source=site.source,
                    source_job_id=card.job_id,
                    title=card.title,
                    company=card.company,
                    location=card.location,
                    remote=True if mentions_remote(card.location, card.title) else None,
                    employment_type=guess_employment_type(card.title),
                    language=guess_language(card.title),
                    description="",
                    url=card.url,
                    posted_at=sent,
                )
                jobs.setdefault(job.id, job)
        self.log.info("%d e-mails in label %r, %d jobs, %d e-mails without job cards",
                      len(messages), self.label, len(jobs), unparsed)
        return list(jobs.values())

    def _with_retries(self, func: Callable[[], Any], attempts: int = 3) -> Any:
        for attempt in range(1, attempts + 1):
            try:
                return func()
            except (OSError, imaplib.IMAP4.abort) as exc:  # network trouble: retry
                if attempt == attempts:
                    raise
                wait = 2 ** attempt
                self.log.warning("IMAP attempt %d failed (%s); retrying in %ds", attempt, exc, wait)
                time.sleep(wait)
        raise AssertionError("unreachable")

    def _read_messages(self) -> list[bytes]:
        since = utcnow() - timedelta(days=self.lookback_days)
        since_str = f"{since.day:02d}-{_MONTHS[since.month - 1]}-{since.year}"  # locale-independent
        imap = self.imap_factory()
        try:
            imap.login(self.address, self.app_password)
            status, _ = imap.select(_quote_mailbox(self.label), readonly=True)
            if status != "OK":
                raise RuntimeError(f"Gmail label {self.label!r} not found (create it, see README)")
            status, data = imap.search(None, "SINCE", since_str)
            if status != "OK":
                raise RuntimeError(f"IMAP search failed: {status}")
            ids = (data[0] or b"").split()[-self.max_messages:]
            messages = []
            for msg_id in ids:
                status, parts = imap.fetch(msg_id, "(BODY.PEEK[])")  # PEEK: do not mark as read
                if status == "OK":
                    messages.extend(p[1] for p in parts if isinstance(p, tuple) and len(p) > 1)
            return messages
        finally:
            try:
                imap.logout()
            except Exception:
                pass


def _quote_mailbox(name: str) -> str:
    return '"' + name.replace("\\", "\\\\").replace('"', '\\"') + '"'


if __name__ == "__main__":  # manual check against the real inbox
    import logging

    logging.basicConfig(level=logging.INFO, format="%(name)s: %(message)s")
    collector = EmailAlertsCollector()
    if not collector.configured:
        raise SystemExit("Set GMAIL_ADDRESS and GMAIL_APP_PASSWORD first (see README).")
    for job in collector.fetch():
        print(f"[{job.source}] {job.title} | {job.company} | {job.location} | {job.url}")
