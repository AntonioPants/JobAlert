"""Orchestrator: collect -> dedupe -> save -> score -> notify.

    python run.py              normal run (what GitHub Actions does every 2 hours)
    python run.py --dry-run    collect, save and score, but send nothing
    python run.py --force      ignore per-source minimum intervals (SAP 6h, TUM 3h)
    python run.py --only tum   run only some sources (repeatable)

Guarantees:
  * one failing source never stops the others;
  * a job is notified at most once: by id, and by normalised title+company
    across sources (a LinkedIn copy of an Arbeitsagentur job is not re-sent,
    nor a copy whose title one source cut off);
  * at most once even if a run crashes: jobs are reserved before sending; only
    jobs notify.send() reports as NOT delivered are retried. Jobs whose delivery
    is unknown are never re-sent; monitoring lists them in a Telegram warning.

Interfaces expected from Agent B (see HANDOFF.md):
  matching.score(job, profile) -> (score, reasons) | score | None
  notify.send(jobs) -> list of delivered job ids | None (= all delivered)
                       | {"delivered": [...], "unknown": [...]}
"""

from __future__ import annotations

import argparse
import importlib
import logging
import os
import sys
import time
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

from collectors import build_collectors
from collectors.base import Collector
from core import config
from core.db import Database
from core.models import Job, StoredJob, utcnow

log = logging.getLogger("run")

DEFAULT_THRESHOLD = config.DEFAULT_THRESHOLD
SIMILAR_DAYS = 90  # look this far back for the same job written differently


@dataclass
class SourceResult:
    name: str
    status: str            # "ok" | "error" | "skipped"
    found: int = 0
    new: int = 0
    seconds: float = 0.0
    error: str | None = None


@dataclass
class RunReport:
    sources: list[SourceResult] = field(default_factory=list)
    new_jobs: int = 0
    duplicates: int = 0
    scored: int = 0
    notified: int = 0
    unconfirmed: int = 0
    notify_error: str | None = None


# --- plugins from Agent B ---------------------------------------------------

def load_plugin(module: str, attr: str) -> Callable[..., Any] | None:
    """Import ``module.attr``; None (with a warning) if it does not exist yet."""
    try:
        mod = importlib.import_module(module)
    except ModuleNotFoundError as exc:
        if exc.name == module:
            log.warning("module %r not found: %s step skipped", module, module)
            return None
        raise  # a missing dependency inside the module is a real bug: surface it
    func = getattr(mod, attr, None)
    if not callable(func):
        log.warning("%s.%s() not found: %s step skipped", module, attr, module)
        return None
    return func


def normalise_score(result: Any) -> tuple[float | None, list[str]]:
    """Accept the shapes matching.score() may return (see HANDOFF.md)."""
    if result is None:
        return None, []
    if isinstance(result, (int, float)) and not isinstance(result, bool):
        return float(result), []
    if isinstance(result, dict):
        score = result.get("score")
        reasons = result.get("reasons", result.get("match_reasons", []))
    elif isinstance(result, (tuple, list)) and len(result) == 2:
        score, reasons = result
    elif hasattr(result, "score"):
        score = result.score
        reasons = getattr(result, "reasons", getattr(result, "match_reasons", []))
    else:
        raise TypeError(f"unsupported score result: {result!r}")
    return (None if score is None else float(score)), [str(r) for r in (reasons or [])]


def delivered_ids(result: Any, sent: Sequence[Job]) -> set[str]:
    """Interpret notify.send()'s return value (see HANDOFF.md)."""
    if result is None or result is True:
        return {job.id for job in sent}
    if result is False:
        return set()
    if isinstance(result, (list, tuple, set, frozenset)):
        ids = {item.id if isinstance(item, Job) else str(item) for item in result}
        return ids & {job.id for job in sent}
    if isinstance(result, int):  # a count: assume the first N were delivered
        return {job.id for job in list(sent)[: max(0, result)]}
    raise TypeError(f"unsupported notify.send() result: {result!r}")


def send_outcome(result: Any, sent: Sequence[Job]) -> tuple[set[str], set[str]]:
    """(delivered ids, ids whose delivery is unknown) from notify.send()'s return value."""
    if isinstance(result, dict):
        delivered = delivered_ids(list(result.get("delivered") or []), sent)
        unknown = delivered_ids(list(result.get("unknown") or []), sent) - delivered
        return delivered, unknown
    return delivered_ids(result, sent), set()


# --- pipeline steps ---------------------------------------------------------

def collect(
    collectors: Iterable[Collector], db: Database, *, force: bool = False,
) -> tuple[list[Job], list[SourceResult]]:
    jobs: list[Job] = []
    results: list[SourceResult] = []
    for collector in collectors:
        last = db.last_success(collector.name)  # a failed run does not delay the retry
        if (not force and collector.min_interval_hours and last
                and utcnow() - last < timedelta(hours=collector.min_interval_hours)):
            log.info("[%s] skipped: last run %s, minimum interval %.0fh",
                     collector.name, last.strftime("%Y-%m-%d %H:%M UTC"), collector.min_interval_hours)
            results.append(SourceResult(collector.name, "skipped"))
            continue
        started = time.monotonic()
        try:
            found = collector.fetch()
        except Exception as exc:  # one failing source must never stop the others
            seconds = time.monotonic() - started
            message = f"{type(exc).__name__}: {exc}"
            log.error("[%s] FAILED after %.1fs: %s", collector.name, seconds, message)
            log.debug("traceback", exc_info=True)
            db.record_run(collector.name, "error", 0, message, listed=None)
            results.append(SourceResult(collector.name, "error", seconds=seconds, error=message))
            continue
        seconds = time.monotonic() - started
        listed = collector.listed if collector.listed is not None else len(found)
        db.record_run(collector.name, "ok", len(found), listed=listed)
        log.info("[%s] ok: %d jobs in %.1fs (%d requests)",
                 collector.name, len(found), seconds, collector.requests_made)
        results.append(SourceResult(collector.name, "ok", found=len(found), seconds=seconds))
        jobs.extend(found)
    return jobs, results


def save_new(db: Database, jobs: Iterable[Job]) -> tuple[list[Job], int]:
    """Store jobs not seen before. Returns (new non-duplicate jobs, number of duplicates).

    A job whose normalised title+company matches an earlier job (from any source)
    is stored with ``duplicate_of`` set. It is scored too, and replaces the earlier
    job if it fits better (Database.promote_duplicates); only one of them is ever sent.
    """
    unique: dict[str, Job] = {}
    for job in jobs:
        unique.setdefault(job.id, job)
    known = db.known_ids(unique)
    fresh: list[Job] = []
    duplicates = 0
    for job in unique.values():
        if job.id in known:
            continue
        original = db.find_by_dedupe_key(job.dedupe_key, exclude_id=job.id) or db.find_similar(
            job.title, job.company, exclude_id=job.id, since=utcnow() - timedelta(days=SIMILAR_DAYS))
        if db.insert_job(job, duplicate_of=original):
            if original:
                duplicates += 1
                log.debug("duplicate: %s [%s] = %s", job.title, job.source, original)
            else:
                fresh.append(job)
    return fresh, duplicates


def score_jobs(db: Database, profile: dict[str, Any], score_fn: Callable[..., Any] | None,
               lookback_days: int) -> int:
    """Score every unscored job of the last ``lookback_days`` (new ones and leftovers)."""
    if score_fn is None:
        return 0
    scored = 0
    for job in db.unscored_jobs(since=utcnow() - timedelta(days=lookback_days)):
        try:
            score, reasons = normalise_score(score_fn(job, profile))
        except Exception as exc:
            log.error("scoring %s (%s) failed: %s", job.id, job.title, exc)
            continue
        db.set_score(job.id, score, reasons)
        scored += 1
    return scored


def notify_pending(
    db: Database, *, send_fn: Callable[..., Any] | None, threshold: float,
    lookback_days: int, max_per_run: int, dry_run: bool = False,
    report: RunReport | None = None,
) -> int:
    pending = db.pending_notifications(
        threshold, since=utcnow() - timedelta(days=lookback_days), limit=max_per_run
    )
    batch: list[StoredJob] = []
    keys: set[str] = set()
    for job in pending:  # same title+company twice in one batch: send once
        if job.dedupe_key not in keys:
            keys.add(job.dedupe_key)
            batch.append(job)
    if not batch:
        log.info("notify: nothing above threshold %.2f", threshold)
        return 0
    if dry_run or send_fn is None:
        reason = "dry run" if dry_run else "no notify module"
        log.info("notify: %d jobs would be sent (%s):", len(batch), reason)
        for job in batch:
            log.info("   %.2f  %s | %s | %s", job.score or 0, job.title, job.company, job.url)
        return 0
    # Claim first: if this process dies while sending, these jobs are not sent again,
    # and a run happening at the same time cannot send them too.
    claimed = db.reserve(job.id for job in batch)
    if len(claimed) < len(batch):
        log.info("notify: %d jobs claimed by another run, skipped", len(batch) - len(claimed))
        batch = [job for job in batch if job.id in claimed]
        if not batch:
            return 0
    try:
        result = send_fn(batch)
    except Exception:
        if report is not None:
            report.unconfirmed = len(batch)
        log.error("notify.send() raised: delivery of %d jobs unknown; they will not be re-sent "
                  "(monitoring lists them)", len(batch))
        raise
    ids, unknown = send_outcome(result, batch)
    db.mark_notified(ids)
    failed = {job.id for job in batch} - ids - unknown
    db.release(failed)  # known not delivered: retry next run
    if report is not None:
        report.unconfirmed = len(unknown)
    if failed or unknown:
        log.warning("notify: %d of %d delivered, %d failed (retried next run), %d unknown (not re-sent)",
                    len(ids), len(batch), len(failed), len(unknown))
    else:
        log.info("notify: %d jobs sent", len(ids))
    if failed and not ids and not unknown:
        # Nothing got through (e.g. wrong bot token or chat id). Fail the run, so GitHub
        # marks it red and e-mails the repository owner: a channel that does not depend
        # on Telegram working.
        raise RuntimeError(f"no alert delivered: all {len(failed)} were rejected; they will be retried")
    return len(ids)


def resolve_threshold(profile: dict[str, Any]) -> float:
    value = config.threshold(profile)
    if value is None:
        try:
            value = getattr(importlib.import_module("matching"), "THRESHOLD", None)
        except ModuleNotFoundError:
            value = None
    return float(DEFAULT_THRESHOLD if value is None else value)


# --- main -------------------------------------------------------------------

def run(
    *, db: Database, profile: dict[str, Any], collectors: list[Collector] | None = None,
    score_fn: Callable[..., Any] | None = None, send_fn: Callable[..., Any] | None = None,
    force: bool = False, dry_run: bool = False, monitor: bool = False,
) -> RunReport:
    report = RunReport()
    db.init_schema()
    if collectors is None:
        collectors = build_collectors(profile, is_known=db.job_exists)

    jobs, report.sources = collect(collectors, db, force=force)
    fresh, report.duplicates = save_new(db, jobs)
    report.new_jobs = len(fresh)
    per_source: dict[str, int] = {}
    for job in fresh:
        per_source[job.source] = per_source.get(job.source, 0) + 1
    for result in report.sources:
        result.new = sum(n for src, n in per_source.items()
                         if src == result.name or (result.name == "email_alerts" and src.endswith("_email")))
    log.info("saved %d new jobs (%d cross-source duplicates)", report.new_jobs, report.duplicates)

    lookback = config.lookback_days(profile)
    report.scored = score_jobs(db, profile, score_fn, lookback)
    promoted = db.promote_duplicates()
    if promoted:
        log.info("%d duplicate(s) replaced a worse-scoring copy of the same job", promoted)
    try:
        report.notified = notify_pending(
            db, send_fn=send_fn, threshold=resolve_threshold(profile), lookback_days=lookback,
            max_per_run=config.max_per_run(profile), dry_run=dry_run, report=report,
        )
    except Exception as exc:
        report.notify_error = f"{type(exc).__name__}: {exc}"
        log.error("notify FAILED: %s", report.notify_error)

    if monitor:
        try:
            from monitoring import after_run

            after_run(db, report, collectors, dry_run=dry_run)
        except Exception as exc:  # monitoring must never break the run itself
            log.error("monitoring failed: %s: %s", type(exc).__name__, exc)
            log.debug("traceback", exc_info=True)
    return report


def _github_summary(report: RunReport) -> None:
    lines = ["## Job alerts run", "", "| Source | Status | Found | New | Time |", "|---|---|---|---|---|"]
    for r in report.sources:
        status = r.status if not r.error else f"error: {r.error[:80]}"
        lines.append(f"| {r.name} | {status} | {r.found} | {r.new} | {r.seconds:.0f}s |")
    lines += ["", f"New jobs: **{report.new_jobs}**, duplicates: {report.duplicates}, "
                  f"scored: {report.scored}, notified: **{report.notified}**"
                  + (f", delivery unknown: {report.unconfirmed}" if report.unconfirmed else "")]
    if report.notify_error:
        lines.append(f"\nNotify error: `{report.notify_error}`")
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
    if os.environ.get("GITHUB_ACTIONS"):
        for r in report.sources:
            if r.status == "error":
                print(f"::warning title=Source {r.name} failed::{r.error}")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dry-run", action="store_true", help="collect, save and score, but send nothing")
    parser.add_argument("--force", action="store_true", help="ignore per-source minimum intervals")
    parser.add_argument("--only", action="append", metavar="SOURCE", help="run only this source (repeatable)")
    parser.add_argument("--verbose", "-v", action="store_true", help="debug logging")
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    for noisy in ("urllib3", "charset_normalizer"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    profile = config.load_profile()
    with Database() as db:
        log.info("database: %s", db.dialect)
        db.init_schema()
        collectors = build_collectors(profile, is_known=db.job_exists)
        if args.only:
            unknown = set(args.only) - {c.name for c in collectors}
            if unknown:
                parser.error(f"unknown source(s): {', '.join(sorted(unknown))}; "
                             f"choose from {', '.join(c.name for c in collectors)}")
            collectors = [c for c in collectors if c.name in args.only]
        report = run(
            db=db, profile=profile, collectors=collectors,
            score_fn=load_plugin("matching", "score"), send_fn=load_plugin("notify", "send"),
            force=args.force, dry_run=args.dry_run, monitor=True,
        )
    _github_summary(report)

    failed = [r.name for r in report.sources if r.status == "error"]
    ran = [r for r in report.sources if r.status != "skipped"]
    log.info("done: %d new, %d notified%s", report.new_jobs, report.notified,
             f", failed sources: {', '.join(failed)}" if failed else "")
    if report.notify_error or (ran and len(failed) == len(ran)):
        return 1
    return 0


def load_dotenv(path: str = ".env") -> None:
    """Minimal .env reader for local runs: KEY=VALUE lines; real env vars win."""
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key, value = key.strip(), value.strip().strip('"').strip("'")
            if key and value and key not in os.environ:
                os.environ[key] = value


if __name__ == "__main__":
    load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))
    sys.exit(main())
