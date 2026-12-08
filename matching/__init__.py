"""Matching: decide how well a job fits the profile.

run.py calls ``matching.score(job, profile)`` and gets ``(score 0..100, reasons)``,
or ``(None, reasons)`` when a hard filter drops the job.
"""

from __future__ import annotations

from typing import Any

from core.models import Job
from matching import llm
from matching.score import WARN, score as rule_score

THRESHOLD = 50  # used only when config/profile.yaml has no matching.threshold


def score(job: Job, profile: dict[str, Any]) -> tuple[float | None, list[str]]:
    value, reasons = rule_score(job, profile)
    if value is None or not llm.enabled():
        return value, reasons
    cfg = llm.settings(profile)
    if value < cfg["min_rule_score"]:
        return value, reasons
    rating = llm.rate(job, profile)
    if rating is None:
        return value, reasons
    blended = round((1 - cfg["weight"]) * value + cfg["weight"] * rating.fit, 1)
    if blended < value:
        return blended, [*reasons, f"{WARN} AI rating reduced the score from {value:g} to {blended:g}. {rating.reason}"]
    return blended, [f"🤖 {rating.reason} (AI fit {rating.fit})", *reasons]


__all__ = ["THRESHOLD", "score"]
