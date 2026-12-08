"""Collector registry.

Every source is a ``Collector`` subclass with ``fetch() -> list[Job]``
(see collectors/base.py). To add a source, write collectors/<name>.py and add
one factory line to ``FACTORIES`` below.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from collectors.arbeitsagentur import ArbeitsagenturCollector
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


def build_collectors(profile: dict[str, Any], is_known: IsKnown) -> list[Collector]:
    return [factory(profile, is_known) for factory in FACTORIES]


__all__ = ["Collector", "FACTORIES", "build_collectors"]
