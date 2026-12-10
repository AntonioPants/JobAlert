"""Health monitoring: Telegram warnings when a source breaks, and a weekly summary.

Called by run.py after every run (``after_run``). It sends, via the same Telegram bot:

* a warning when a source failed FAIL_STREAK runs in a row, and a note when it works again;
* a warning when a source that normally lists jobs suddenly lists none
  (e.g. the site changed and our parser finds nothing);
* a warning listing jobs whose delivery is unknown (the run crashed or Telegram
  did not answer while sending), so no alert is silently lost;
* a "still alive" summary: right after the first run, then every 7 days.

Each warning is sent once (remembered in table ``monitor_state``) until the
problem is gone. In --dry-run nothing is sent and nothing is remembered.
"""

from __future__ import annotations

import html
import logging
import os
from collections import Counter, defaultdict
from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Any

import requests

from core.db import Database
from core.models import utcnow

log = logging.getLogger("monitoring")

FAIL_STREAK = 3            # failed runs in a row before warning
ZERO_HISTORY = 10          # earlier successful runs to compare an empty result with
ZERO_MIN_NONEMPTY = 3      # ... of which at least this many must have listed jobs
SUMMARY_EVERY = timedelta(days=7)
KEEP_RUN_LOG = timedelta(days=90)
API = "https://api.telegram.org/bot{token}/sendMessage"


# --- sending ----------------------------------------------------------------

def telegram_configured() -> bool:
    return bool(os.environ.get("TELEGRAM_BOT_TOKEN") and os.environ.get("TELEGRAM_CHAT_ID"))


def send_message(text: str, session: requests.Session | None = None) -> bool:
    """Send one HTML message to the alert chat. Never logs the token."""
    if not telegram_configured():
        log.info("Telegram not configured; monitoring message not sent:\n%s", text)
        return False
    session = session or requests.Session()
    payload = {"chat_id": os.environ["TELEGRAM_CHAT_ID"], "text": text[:4000],
               "parse_mode": "HTML", "disable_web_page_preview": True}
    try:
        resp = session.post(API.format(token=os.environ["TELEGRAM_BOT_TOKEN"]), json=payload, timeout=20)
    except requests.RequestException as exc:
        log.warning("monitoring message failed: %s", type(exc).__name__)
        return False
    if resp.ok:
        return True
    log.warning("Telegram rejected the monitoring message: HTTP %s %s", resp.status_code, resp.text[:200])
    return False


# --- checks -----------------------------------------------------------------

def source_warnings(db: Database, name: str, expect_results: bool = True) -> list[tuple[str, str | None]]:
    """(state key, message or None to clear) for one source, based on its latest runs."""
    runs = db.recent_runs(name, limit=max(FAIL_STREAK, ZERO_HISTORY + 1))
    if not runs:
        return []
    out: list[tuple[str, str | None]] = []
    e = html.escape

    streak = 0
    for run in runs:
        if run["status"] != "error":
            break
        streak += 1
    fail_key = f"fail:{name}"
    if streak >= FAIL_STREAK:
        out.append((fail_key, f"⚠️ <b>Source {e(name)} failed {streak} runs in a row.</b>\n"
                              f"Last error: <code>{e((runs[0].get('error') or '?')[:300])}</code>"))
    elif runs[0]["status"] == "ok":
        out.append((fail_key, None))

    zero_key = f"zero:{name}"
    latest = runs[0]
    if latest["status"] == "ok" and expect_results:
        listed = latest.get("listed")
        listed = latest.get("found", 0) if listed is None else listed
        earlier = [r for r in runs[1:] if r["status"] == "ok"][:ZERO_HISTORY]
        nonempty = [r for r in earlier if (r.get("listed") if r.get("listed") is not None else r.get("found", 0)) > 0]
        if listed == 0 and len(nonempty) >= ZERO_MIN_NONEMPTY:
            out.append((zero_key, f"⚠️ <b>Source {e(name)} returned 0 jobs</b> although it normally "
                                  f"lists some (e.g. {nonempty[0].get('listed') or nonempty[0].get('found')}). "
                                  "The site may have changed."))
        elif listed > 0:
            out.append((zero_key, None))
    return out


def recovery_message(key: str) -> str | None:
    kind, _, name = key.partition(":")
    name = html.escape(name)
    if kind == "fail":
        return f"✅ Source {name} works again."
    if kind == "zero":
        return f"✅ Source {name} lists jobs again."
    return None


def unconfirmed_warning(db: Database, since: datetime) -> tuple[list[str], str | None]:
    jobs = db.unconfirmed(since)
    known = set(filter(None, (db.get_state("unconfirmed:reported") or "").split(",")))
    fresh = [j for j in jobs if j.id not in known]
    if not fresh:
        return [], None
    e = html.escape
    lines = [f"⚠️ <b>{len(fresh)} alert(s) may not have arrived</b> (the run was interrupted while "
             "sending). They will not be sent again, so here they are:"]
    for job in fresh[:20]:
        lines.append(f'• <a href="{e(job.url, quote=True)}">{e(job.title)}</a> – {e(job.company)}')
    return [j.id for j in fresh], "\n".join(lines)


def weekly_summary(db: Database, now: datetime, since: datetime) -> str:
    runs = db.runs_since(since)
    jobs = db.jobs_since(since)
    per_source: dict[str, dict[str, Any]] = defaultdict(lambda: {"runs": 0, "errors": 0, "last_error": None})
    for run in runs:
        stats = per_source[run["source"]]
        stats["runs"] += 1
        if run["status"] == "error":
            stats["errors"] += 1
            stats["last_error"] = run.get("error")
    new_per_source = Counter(j["source"] for j in jobs
                             if j["fetched_at"] and j["fetched_at"] >= since and not j["duplicate_of"])
    email_sources = [s for s in new_per_source if s.endswith("_email")]
    sent = sum(1 for j in jobs if j["notified_at"] and j["notified_at"] >= since)
    unknown = sum(1 for j in jobs if j["notify_attempted_at"] and not j["notified_at"]
                  and j["notify_attempted_at"] >= since)
    days = max(1, round((now - since).total_seconds() / 86400))
    e = html.escape
    lines = [f"🩺 <b>Job alerts: still alive</b> (last {days} day{'s' if days != 1 else ''})", ""]
    for name in sorted(per_source):
        stats = per_source[name]
        new = new_per_source.get(name, 0)
        if name == "email_alerts":
            new = sum(new_per_source[s] for s in email_sources)
        status = "✅" if stats["errors"] == 0 else ("❌" if stats["errors"] == stats["runs"] else "⚠️")
        line = f"{status} {e(name)}: {new} new jobs, {stats['runs']} runs"
        if stats["errors"]:
            line += f", {stats['errors']} errors (last: {e((stats['last_error'] or '?')[:120])})"
        lines.append(line)
    if not per_source:
        lines.append("No runs recorded. Is the GitHub Actions schedule on?")
    lines += ["", f"📨 Alerts sent: {sent}" + (f" (+{unknown} delivery unknown)" if unknown else "")]
    total_runs = max((s["runs"] for s in per_source.values()), default=0)
    lines.append(f"🔁 Runs: {total_runs} (expected: one every 2 hours = 84 per week)")
    return "\n".join(lines)


# --- entry point ------------------------------------------------------------

def after_run(db: Database, report: Any, collectors: Sequence[Any], *, dry_run: bool = False,
              now: datetime | None = None, send: Any = None) -> list[str]:
    """Run all checks; returns the messages that were (or in dry run would be) sent."""
    now = now or utcnow()
    send = send or send_message
    messages: list[str] = []

    def deliver(text: str) -> bool:
        messages.append(text)
        if dry_run:
            log.info("monitoring (dry run, not sent):\n%s", text)
            return False
        return send(text)

    ran = {r.name for r in getattr(report, "sources", []) if r.status != "skipped"}
    for collector in collectors:
        if collector.name not in ran:
            continue
        for key, message in source_warnings(db, collector.name, getattr(collector, "expect_results", True)):
            active = db.get_state(key) is not None
            if message and not active:
                if deliver(message) and not dry_run:
                    db.set_state(key, now.isoformat())
            elif message is None and active:
                recovery = recovery_message(key)
                if recovery and deliver(recovery) and not dry_run:
                    db.set_state(key, None)

    ids, warning = unconfirmed_warning(db, since=now - timedelta(days=7))
    if warning and deliver(warning) and not dry_run:
        known = set(filter(None, (db.get_state("unconfirmed:reported") or "").split(",")))
        db.set_state("unconfirmed:reported", ",".join(sorted(known | set(ids)))[-20000:])

    last = db.get_state("summary:last_sent")
    last_at = datetime.fromisoformat(last) if last else None
    if last_at is None or now - last_at >= SUMMARY_EVERY:
        since = last_at or now - SUMMARY_EVERY
        if deliver(weekly_summary(db, now, since)) and not dry_run:
            db.set_state("summary:last_sent", now.isoformat())

    if not dry_run:
        db.prune_run_log(now - KEEP_RUN_LOG)
    return messages


__all__ = ["after_run", "send_message", "source_warnings", "weekly_summary"]
