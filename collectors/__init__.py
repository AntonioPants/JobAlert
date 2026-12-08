"""Collector registry.

Every source is a ``Collector`` subclass with ``fetch() -> list[Job]``
(see collectors/base.py). To add a source, write collectors/<name>.py and add
one factory line to ``FACTORIES`` below.

Company career sites (Workday, SuccessFactors, sitemap-based sites) need no code:
add an entry to config/sources.yaml (see collectors/career_sites.py).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from collectors.arbeitsagentur import ArbeitsagenturCollector
from collectors import career_sites
from collectors.base import Collector
from collectors.email_alerts import EmailAlertsCollector
from collectors.sap import SapCollector
from collectors.tum_hiwi import TumHiwiCollector
from core import config

IsKnown = Callable[[str], bool]
Factory = Callable[[dict[str, Any], IsKnown], Collector]

FACTORIES: list[Factory] = [
    lambda profile, is_known: ArbeitsagenturCollector(
        terms=config.search_terms(profile),
        places=config.places(profile),
        include_remote=config.remote_ok(profile),
        days_back=config.days_back(profile),
        is_known=is_known,
    ),
    lambda profile, is_known: SapCollector(is_known=is_known),
    lambda profile, is_known: TumHiwiCollector(is_known=is_known),
    lambda profile, is_known: EmailAlertsCollector(is_known=is_known),
]


def build_collectors(profile: dict[str, Any], is_known: IsKnown,
                     sources: dict[str, Any] | None = None) -> list[Collector]:
    collectors = [factory(profile, is_known) for factory in FACTORIES]
    sources = config.load_sources() if sources is None else sources
    collectors += career_sites.build(sources, config.reachable_places(profile), is_known)
    names = [c.name for c in collectors]
    clash = {n for n in names if names.count(n) > 1}
    if clash:
        raise ValueError(f"source name(s) used twice: {', '.join(sorted(clash))}")
    return collectors


__all__ = ["Collector", "FACTORIES", "build_collectors"]
