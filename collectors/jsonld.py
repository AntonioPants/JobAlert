"""Read schema.org ``JobPosting`` JSON-LD, which most career sites embed in job pages."""

from __future__ import annotations

import json
import re
from typing import Any

from bs4 import BeautifulSoup

from collectors.text import guess_employment_type

# schema.org employmentType values (and the German words some sites put there)
_SCHEMA_TYPE = {
    "PART_TIME": "teilzeit", "INTERN": "praktikum", "FULL_TIME": "vollzeit",
    "TEILZEIT": "teilzeit", "VOLLZEIT": "vollzeit", "PRAKTIKUM": "praktikum",
    "WERKSTUDENT": "werkstudent", "MINIJOB": "minijob", "AUSHILFE": "aushilfe",
}


def find_job_posting(html: str) -> dict[str, Any] | None:
    soup = BeautifulSoup(html, "html.parser")
    for script in soup.find_all("script", type="application/ld+json"):
        try:
            # strict=False: some sites put raw newlines inside JSON strings
            data = json.loads(script.string or script.get_text() or "", strict=False)
        except json.JSONDecodeError:
            continue
        items = data if isinstance(data, list) else data.get("@graph", [data]) if isinstance(data, dict) else []
        for item in items:
            if isinstance(item, dict) and _is_job_posting(item.get("@type")):
                return item
    return None


def _is_job_posting(value: Any) -> bool:
    return value == "JobPosting" or (isinstance(value, list) and "JobPosting" in value)


def _first(value: Any) -> Any:
    if isinstance(value, list):
        return next((v for v in value if v), None)
    return value


def location(value: Any, default_town: str | None = None) -> str:
    """"Town, Country"-style text from ``jobLocation`` (one place or a list)."""
    places = value if isinstance(value, list) else [value] if value else []
    names: list[str] = []
    for place in places:
        if not isinstance(place, dict):
            continue
        address = place.get("address") or {}
        if not isinstance(address, dict):
            address = {}
        town = _first(address.get("addressLocality"))
        postal = _first(address.get("postalCode"))
        if not town and default_town:
            town = default_town
        parts = [" ".join(str(p) for p in (postal, town) if p)]
        country = _first(address.get("addressCountry"))
        if isinstance(country, dict):
            country = country.get("name")
        if country and parts[0]:
            parts.append(str(country))
        name = place.get("name") or address.get("name") or ", ".join(p for p in parts if p)
        if name and name not in names:
            names.append(str(name))
    return "; ".join(names)


def employment_type(posting: dict[str, Any], title: str) -> str | None:
    types = posting.get("employmentType") or []
    if isinstance(types, str):
        types = re.split(r"[,;/]\s*", types)
    from_schema = next((_SCHEMA_TYPE[t.strip().upper()] for t in types
                        if isinstance(t, str) and t.strip().upper() in _SCHEMA_TYPE), None)
    return guess_employment_type(title) or from_schema


def organisation(posting: dict[str, Any]) -> str | None:
    org = posting.get("hiringOrganization")
    if isinstance(org, dict):
        return org.get("name") or None
    return org if isinstance(org, str) and org else None
