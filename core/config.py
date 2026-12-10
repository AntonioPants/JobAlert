"""Read config/profile.yaml (owned by Agent B) for the settings the pipeline needs.

The pipeline only reads these keys (all optional; defaults below):

    search:
      terms: [Werkstudent, Minijob, ...]   # Arbeitsagentur "was" queries
      days_back: 7                         # only jobs published in the last N days
    locations:
      default_radius_km: 15
      remote: true                         # also search remote / home-office jobs
      places:
        - {name: Heilbronn, radius_km: 25}
        - Stuttgart                         # plain string -> default radius
    matching:
      threshold: 50                        # notify when score >= threshold (scores 0..100)
    notify:
      max_per_run: 20                      # cap messages per run (no flooding)
      lookback_days: 7                     # only notify jobs fetched in the last N days

For convenience it also accepts ``search_terms``, ``radius_km`` and ``remote``
at the top level, and ``locations`` as a plain list.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

log = logging.getLogger(__name__)

DEFAULT_PROFILE_PATH = Path(__file__).resolve().parent.parent / "config" / "profile.yaml"

DEFAULT_TERMS = [
    "Werkstudent",
    "Working Student",
    "studentische Hilfskraft",
    "Praktikum",
    "Minijob",
    "Aushilfe",
    "Nachhilfe",
]
DEFAULT_PLACES = [
    {"name": "Heilbronn", "radius_km": 25},  # also covers Neckarsulm, Bad Friedrichshall
    {"name": "Bietigheim-Bissingen", "radius_km": 10},
    {"name": "Ludwigsburg", "radius_km": 10},
    {"name": "Stuttgart", "radius_km": 15},
]
DEFAULT_RADIUS_KM = 15
DEFAULT_DAYS_BACK = 7
DEFAULT_THRESHOLD = 50.0  # scores are 0..100
DEFAULT_MAX_PER_RUN = 20
DEFAULT_LOOKBACK_DAYS = 7


@dataclass(frozen=True)
class Place:
    name: str
    radius_km: int


def load_profile(path: str | os.PathLike | None = None) -> dict[str, Any]:
    """Load the profile YAML. A missing file gives ``{}`` (defaults apply)."""
    path = Path(path or os.environ.get("PROFILE_PATH") or DEFAULT_PROFILE_PATH)
    if not path.exists():
        log.warning("profile file %s not found, using built-in defaults", path)
        return {}
    with path.open(encoding="utf-8") as fh:
        data = yaml.safe_load(fh) or {}
    if not isinstance(data, dict):
        raise ValueError(f"{path} must contain a YAML mapping at the top level")
    return data


def _section(profile: dict[str, Any], name: str) -> dict[str, Any]:
    value = profile.get(name)
    return value if isinstance(value, dict) else {}


def search_terms(profile: dict[str, Any]) -> list[str]:
    terms = _section(profile, "search").get("terms") or profile.get("search_terms") or DEFAULT_TERMS
    return [str(t).strip() for t in terms if str(t).strip()]


def days_back(profile: dict[str, Any]) -> int:
    value = _section(profile, "search").get("days_back", DEFAULT_DAYS_BACK)
    return max(0, min(100, int(value)))  # the BA API accepts 0..100


def places(profile: dict[str, Any]) -> list[Place]:
    raw = profile.get("locations")
    section = raw if isinstance(raw, dict) else {}
    default_radius = int(section.get("default_radius_km") or profile.get("radius_km") or DEFAULT_RADIUS_KM)
    entries = section.get("places") if isinstance(raw, dict) else raw
    if not entries:
        entries = DEFAULT_PLACES
    result = []
    for entry in entries:
        if isinstance(entry, str):
            result.append(Place(entry.strip(), default_radius))
        elif isinstance(entry, dict) and entry.get("name"):
            result.append(Place(str(entry["name"]).strip(), int(entry.get("radius_km") or default_radius)))
    return result


def remote_ok(profile: dict[str, Any]) -> bool:
    raw = profile.get("locations")
    if isinstance(raw, dict) and "remote" in raw:
        return bool(raw["remote"])
    return bool(profile.get("remote", True))


def threshold(profile: dict[str, Any]) -> float | None:
    """The score threshold from the profile, or None if the profile does not set one."""
    value = _section(profile, "matching").get("threshold", profile.get("threshold"))
    return None if value is None else float(value)


def max_per_run(profile: dict[str, Any]) -> int:
    return int(_section(profile, "notify").get("max_per_run", DEFAULT_MAX_PER_RUN))


def lookback_days(profile: dict[str, Any]) -> int:
    return int(_section(profile, "notify").get("lookback_days", DEFAULT_LOOKBACK_DAYS))


def reachable_places(profile: dict[str, Any]) -> list[str]:
    """Towns the user can reach without a car: locations.home + locations.reachable + search places."""
    section = _section(profile, "locations")
    names: list[str] = []
    for key in ("home", "reachable"):
        names += [str(n).strip() for n in (section.get(key) or []) if str(n).strip()]
    names += [p.name for p in places(profile)]
    return list(dict.fromkeys(names))


DEFAULT_SOURCES_PATH = Path(__file__).resolve().parent.parent / "config" / "sources.yaml"


def load_sources(path: str | os.PathLike | None = None) -> dict[str, Any]:
    """Company career sites from config/sources.yaml (``{}`` if the file is missing)."""
    path = Path(path or os.environ.get("SOURCES_PATH") or DEFAULT_SOURCES_PATH)
    if not path.exists():
        return {}
    with path.open(encoding="utf-8") as fh:
        data = yaml.safe_load(fh) or {}
    if not isinstance(data, dict):
        raise ValueError(f"{path} must contain a YAML mapping at the top level")
    return data
