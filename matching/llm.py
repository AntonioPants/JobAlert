"""Optional AI rating of a job with the Claude API.

Off by default. Turned on when LLM_SCORING=1 and ANTHROPIC_API_KEY are set.
Asks Claude for a 0..100 fit rating and one sentence why, as structured JSON.

Daily cost cap: every call's cost (from the token usage) is added to the
``llm_usage`` table in the same database as the jobs; once today's total (UTC)
reaches ``llm.daily_budget_usd`` from config/profile.yaml, no more calls are made
until tomorrow. Any error simply means "no AI rating" - the rule score is used.
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Any

from core.models import Job

log = logging.getLogger("matching.llm")

DEFAULT_MODEL = "claude-opus-5-5"
# USD per million tokens (input, output). Unknown models are priced like Opus.
PRICES = {
    "claude-opus-5-5": (4.00, 20.00),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-haiku-5-5": (0.10, 0.50),
}
MAX_DESCRIPTION_CHARS = 6000

SYSTEM = """You rate how well a job posting fits one specific student. Be strict and concrete.

The student: Antonio, B.Sc. Information Engineering (3rd semester) at TUM Campus Heilbronn, Germany.
Lives in Heilbronn and has no car: the job must be reachable by train/bus from Heilbronn, or remote.
Skills: Python and Java (advanced), basic web development, strong maths (A* A-level), 1 year of maths tutoring.
Languages: English native, German B1. No French or Spanish.
Wants: part-time work alongside studies, 10-15 hours per week, starting January 2027 or later.
Welcome: working student / internships in software, data, IT, AI, digitalisation, finance, risk;
HiWi jobs at TUM; tutoring (maths, physics, English); student jobs in retail, gastronomy, hotels, warehouse.

Return fit 0-100 (80+ = apply now, 50 = possible, below 30 = poor fit) and one short sentence
(max 25 words, in English) giving the most important reason."""

SCHEMA = {
    "type": "object",
    "properties": {
        "fit": {"type": "integer", "minimum": 0, "maximum": 100},
        "reason": {"type": "string"},
    },
    "required": ["fit", "reason"],
    "additionalProperties": False,
}


@dataclass
class Rating:
    fit: int
    reason: str
    cost_usd: float


def enabled() -> bool:
    return os.environ.get("LLM_SCORING", "").strip().lower() in {"1", "true", "yes", "on"} and bool(
        os.environ.get("ANTHROPIC_API_KEY")
    )


def settings(profile: dict[str, Any]) -> dict[str, Any]:
    cfg = profile.get("llm") or {}
    return {
        "model": os.environ.get("LLM_MODEL") or cfg.get("model") or DEFAULT_MODEL,
        "min_rule_score": float(cfg.get("min_rule_score", 40)),
        "weight": min(1.0, max(0.0, float(cfg.get("weight", 0.4)))),
        "daily_budget_usd": float(os.environ.get("LLM_DAILY_BUDGET_USD") or cfg.get("daily_budget_usd", 0.5)),
    }


def cost_of(model: str, input_tokens: int, output_tokens: int) -> float:
    price_in, price_out = PRICES.get(model, PRICES[DEFAULT_MODEL])
    return (input_tokens * price_in + output_tokens * price_out) / 1_000_000


class Budget:
    """Today's spend, kept in the jobs database (table llm_usage)."""

    def __init__(self, db: Any):
        self.db = db
        self.db._execute(
            "CREATE TABLE IF NOT EXISTS llm_usage (day TEXT PRIMARY KEY, cost_usd DOUBLE PRECISION NOT NULL DEFAULT 0, calls INTEGER NOT NULL DEFAULT 0)"
            if db.dialect == "postgres" else
            "CREATE TABLE IF NOT EXISTS llm_usage (day TEXT PRIMARY KEY, cost_usd REAL NOT NULL DEFAULT 0, calls INTEGER NOT NULL DEFAULT 0)"
        )

    @staticmethod
    def today() -> str:
        return datetime.now(timezone.utc).date().isoformat()

    def spent_today(self) -> float:
        rows = self.db._rows("SELECT cost_usd FROM llm_usage WHERE day = ?", (self.today(),))
        return float(rows[0]["cost_usd"]) if rows else 0.0

    def add(self, cost: float) -> None:
        self.db._execute(
            "INSERT INTO llm_usage (day, cost_usd, calls) VALUES (?, ?, 1) "
            "ON CONFLICT (day) DO UPDATE SET cost_usd = llm_usage.cost_usd + excluded.cost_usd, "
            "calls = llm_usage.calls + 1",
            (self.today(), cost),
        )


_client: Any = None
_budget: Budget | None = None
_budget_exhausted_logged: date | None = None


def _get_budget() -> Budget:
    global _budget
    if _budget is None:
        from core.db import Database

        _budget = Budget(Database())
    return _budget


def _get_client() -> Any:
    global _client
    if _client is None:
        import anthropic

        _client = anthropic.Anthropic(max_retries=2, timeout=60)
    return _client


def rate(job: Job, profile: dict[str, Any], *, client: Any = None, budget: Budget | None = None) -> Rating | None:
    """Ask Claude for a fit rating. None when disabled, over budget, refused or failed."""
    global _budget_exhausted_logged
    cfg = settings(profile)
    budget = budget or _get_budget()
    if budget.spent_today() >= cfg["daily_budget_usd"]:
        if _budget_exhausted_logged != date.today():
            log.info("daily AI budget of $%.2f reached; rule scores only until tomorrow", cfg["daily_budget_usd"])
            _budget_exhausted_logged = date.today()
        return None

    posting = (
        f"Title: {job.title}\nCompany: {job.company}\nLocation: {job.location}\n"
        f"Remote: {job.remote}\nType: {job.employment_type}\nSource: {job.source}\n\n"
        f"Description:\n{(job.description or '(no description)')[:MAX_DESCRIPTION_CHARS]}"
    )
    try:
        import anthropic

        client = client or _get_client()
        response = client.beta.messages.create(
            model=cfg["model"],
            max_tokens=1024,
            system=SYSTEM,
            messages=[{"role": "user", "content": posting}],
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": SCHEMA}},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        )
    except anthropic.APIStatusError as exc:
        log.warning("AI rating failed (%s %s); using rule score", exc.status_code, exc.message)
        return None
    except anthropic.APIConnectionError as exc:
        log.warning("AI rating failed (network: %s); using rule score", exc)
        return None

    usage = response.usage
    cost = cost_of(getattr(response, "model", None) or cfg["model"], usage.input_tokens, usage.output_tokens)
    budget.add(cost)
    if response.stop_reason != "end_turn":
        log.warning("AI rating stopped with %s; using rule score", response.stop_reason)
        return None
    text = next((b.text for b in response.content if b.type == "text"), "")
    try:
        data = json.loads(text)
        return Rating(fit=max(0, min(100, int(data["fit"]))), reason=str(data["reason"]).strip(), cost_usd=cost)
    except (ValueError, KeyError, TypeError):
        log.warning("AI rating returned unexpected JSON; using rule score")
        return None
