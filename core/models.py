"""Shared data contract between the pipeline (Agent A) and matching/notify/web (Agent B).

Every collector returns ``list[Job]``. The fields of ``Job`` are fixed by the
shared contract; do not add, rename or reorder them without agreeing in HANDOFF.md.

``StoredJob`` is a ``Job`` as it lives in the database: the same fields plus the
columns the pipeline adds (score, match_reasons, notified_at, status, ...).
It is still a ``Job`` (subclass), so ``notify.send(jobs)`` can treat it as one.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime, timezone

# Allowed values of the ``status`` column.
STATUSES = ("new", "saved", "applied", "dismissed")


@dataclass
class Job:
    id: str              # stable hash of source + source_job_id
    source: str          # "arbeitsagentur" | "sap" | "tum" | "linkedin_email" | "indeed_email" | ...
    source_job_id: str
    title: str
    company: str
    location: str        # free text, e.g. "Heilbronn"
    remote: bool | None
    employment_type: str | None   # "werkstudent" | "minijob" | "teilzeit" | "praktikum" | "hiwi" | ...
    language: str | None          # "de" | "en"
    description: str              # plain text, may be truncated
    url: str                      # link the user opens to apply
    posted_at: datetime | None
    fetched_at: datetime

    @classmethod
    def create(
        cls,
        *,
        source: str,
        source_job_id: str,
        title: str,
        company: str,
        location: str = "",
        remote: bool | None = None,
        employment_type: str | None = None,
        language: str | None = None,
        description: str = "",
        url: str,
        posted_at: datetime | None = None,
        fetched_at: datetime | None = None,
    ) -> "Job":
        """Build a Job and compute its ``id`` (collectors should use this)."""
        source_job_id = str(source_job_id).strip()
        return cls(
            id=make_job_id(source, source_job_id),
            source=source,
            source_job_id=source_job_id,
            title=_clean(title),
            company=_clean(company),
            location=_clean(location),
            remote=remote,
            employment_type=employment_type,
            language=language,
            description=fix_mojibake(description or "")[:MAX_DESCRIPTION_CHARS],
            url=url,
            posted_at=posted_at,
            fetched_at=fetched_at or utcnow(),
        )

    @property
    def dedupe_key(self) -> str:
        """Normalised ``title|company``, used to spot the same job from two sources."""
        return normalise_key(self.title, self.company)


@dataclass
class StoredJob(Job):
    """A Job read back from the database, with the pipeline's extra columns."""

    score: float | None = None
    match_reasons: list[str] = field(default_factory=list)
    notified_at: datetime | None = None
    status: str = "new"
    duplicate_of: str | None = None
    scored_at: datetime | None = None
    notify_attempted_at: datetime | None = None  # reserved for sending (see Database.reserve)


# Descriptions are trimmed so one huge posting cannot bloat the database.
MAX_DESCRIPTION_CHARS = 20_000


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def make_job_id(source: str, source_job_id: str) -> str:
    """Stable id: first 20 hex chars of sha256("<source>:<source_job_id>")."""
    raw = f"{source.strip().lower()}:{str(source_job_id).strip()}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:20]


# --- normalisation for cross-source dedupe ---------------------------------

_UMLAUTS = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss"})

# "(m/w/d)", "(w/m/d)", "(f/m/d)", "(all genders)", "(gn)", "m/w/d", "(m/f/x)" ...
_GENDER_TAGS = re.compile(
    r"\(?\b(?:[mwfdxi](?:\s*/\s*[mwfdxi]){1,3}|all genders?|alle geschlechter|gn\*?|div)\b\)?",
    re.IGNORECASE,
)

# Legal forms that differ between sources ("Bosch GmbH" vs "Bosch").
_LEGAL_FORMS = re.compile(
    r"\b(?:gmbh|mbh|ag|se|kg|kgaa|ohg|gbr|ug|e\s?v|ev|co|inc|ltd|llc|plc|sa|bv|"
    r"haftungsbeschraenkt|holding|group|gruppe|deutschland|germany)\b"
)


def _fold(text: str) -> str:
    text = (text or "").lower().translate(_UMLAUTS)
    text = unicodedata.normalize("NFKD", text)
    return "".join(c for c in text if not unicodedata.combining(c))


def normalise_title(title: str) -> str:
    text = _GENDER_TAGS.sub(" ", (title or "").lower())
    text = _fold(text)
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return " ".join(text.split())


def normalise_company(company: str) -> str:
    text = _fold(company)
    text = re.sub(r"[^a-z0-9]+", " ", text)
    text = _LEGAL_FORMS.sub(" ", text)
    return " ".join(text.split())


def normalise_key(title: str, company: str) -> str:
    return f"{normalise_title(title)}|{normalise_company(company)}"


def _clean(text: str | None) -> str:
    return " ".join(fix_mojibake(text or "").split())


# UTF-8 text that was decoded as Latin-1/cp1252 somewhere upstream: "QualitÃ¤t" -> "Qualität".
# A lead byte (Ã, Â, â as Latin-1) followed by a continuation byte (0x80-0xBF, shown as
# Latin-1 or cp1252 characters).
_CONT = "\\x80-\\xbf€‚ƒ„…†‡ˆ‰Š‹ŒŽ‘’“”•–—˜™š›œžŸ"
_MOJIBAKE = re.compile(f"[ÃÂâ][{_CONT}]")
_MOJIBAKE_RUN = re.compile(f"(?:[ÃÂâ][{_CONT}]{{1,2}})+")


def _redecode(text: str) -> str | None:
    for codec in ("cp1252", "latin-1"):
        try:
            return text.encode(codec).decode("utf-8")
        except UnicodeError:
            continue
    return None


def fix_mojibake(text: str) -> str:
    """Repair double-encoded umlauts. Text without the tell-tale pattern is returned as is."""
    if not text or not _MOJIBAKE.search(text):
        return text
    whole = _redecode(text)
    if whole is not None:
        return whole
    # mixed text (some characters fine, some broken): repair piece by piece
    return _MOJIBAKE_RUN.sub(lambda m: _redecode(m.group(0)) or m.group(0), text)


def titles_match(a: str, b: str, min_prefix: int = 30) -> bool:
    """Same normalised title, or one is a cut-off version of the other (some feeds cut at 60 chars)."""
    a, b = normalise_title(a), normalise_title(b)
    if a == b:
        return True
    short, long = sorted((a, b), key=len)
    return len(short) >= min_prefix and long.startswith(short)


def companies_match(a: str, b: str) -> bool:
    """'Lidl Dienstleistung GmbH & Co. KG' ~ 'Lidl': same normalised name, or one starts with the other."""
    a, b = normalise_company(a), normalise_company(b)
    if not a or not b:
        return False
    short, long = sorted((a, b), key=len)
    return long == short or long.startswith(short + " ")
