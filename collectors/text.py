"""Small text heuristics shared by collectors (HTML to text, job type, language, remote)."""

from __future__ import annotations

import re
from datetime import datetime, timezone

from bs4 import BeautifulSoup

# Order matters: the first matching pattern wins.
_EMPLOYMENT_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("hiwi", re.compile(r"studentische[rn]?\s+(?:hilfskraft|hilfskr)|\bhiwi\b|student assistant|"
                        r"wissenschaftliche[rn]?\s+hilfskraft", re.I)),
    ("werkstudent", re.compile(r"werkstudent|working student|studentische[rn]? mitarbeiter", re.I)),
    ("praktikum", re.compile(r"praktik|internship|\bintern\b|\binterns\b", re.I)),
    ("nachhilfe", re.compile(r"nachhilfe|\btutor|lernbegleit", re.I)),
    ("minijob", re.compile(r"mini-?job|geringf[uü]gig|\b(?:520|538|556|603)\s?(?:€|euro\b|eur\b)", re.I)),
    ("aushilfe", re.compile(r"aushilf|\bhelfer|\bhilfskraft", re.I)),
    ("ausbildung", re.compile(r"\bausbildung|\bazubi|duales studium|apprentice", re.I)),
    ("teilzeit", re.compile(r"teilzeit|part[- ]time", re.I)),
    ("vollzeit", re.compile(r"vollzeit|full[- ]time", re.I)),
]

_REMOTE = re.compile(
    r"\bremote\b|home[- ]?office|mobile[sn]? arbeiten|mobile work|work from home|"
    r"telearbeit|ortsunabh[aä]ngig",
    re.I,
)

_DE_WORDS = {"und", "der", "die", "das", "mit", "für", "fuer", "wir", "sie", "du", "ist", "eine",
             "ein", "zur", "zum", "bei", "auf", "von", "deine", "ihre", "unser", "unsere", "oder",
             "nicht", "werden", "sind", "auch", "als", "dich"}
_EN_WORDS = {"and", "the", "with", "for", "we", "you", "is", "are", "our", "your", "of", "to",
             "in", "will", "be", "this", "a", "an", "or", "as", "on", "who", "have"}


def html_to_text(html: str | None) -> str:
    """Convert an HTML fragment to readable plain text (keeps line breaks)."""
    if not html:
        return ""
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style"]):
        tag.decompose()
    for br in soup.find_all("br"):
        br.replace_with("\n")
    text = soup.get_text("\n")
    lines = [" ".join(line.split()) for line in text.splitlines()]
    out: list[str] = []
    for line in lines:
        if line or (out and out[-1]):
            out.append(line)
    return "\n".join(out).strip()


def guess_employment_type(*texts: str | None) -> str | None:
    """Guess the employment type from the title first, then the other texts."""
    for text in texts:
        if not text:
            continue
        for label, pattern in _EMPLOYMENT_PATTERNS:
            if pattern.search(text):
                return label
    return None


def guess_language(*texts: str | None, min_hits: int = 3) -> str | None:
    """'de' or 'en' by counting common words; None if there is too little text."""
    words = re.findall(r"[a-zäöüß]+", " ".join(t for t in texts if t).lower())
    de = sum(1 for w in words if w in _DE_WORDS)
    en = sum(1 for w in words if w in _EN_WORDS)
    if max(de, en) < min_hits:
        return None
    return "de" if de >= en else "en"


def mentions_remote(*texts: str | None) -> bool:
    return any(text and _REMOTE.search(text) for text in texts)


def parse_date(value: str | None) -> datetime | None:
    """Parse an ISO date/datetime string; naive values are taken as UTC."""
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).strip())
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
