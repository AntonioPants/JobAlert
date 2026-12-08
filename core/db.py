"""Database access for the job-alert pipeline.

One small class, ``Database``, talks to either
  * SQLite  (local development; default file ``data/jobs.db``), or
  * Postgres (production: Neon / Supabase; used by the dashboard).

Choose with the ``DATABASE_URL`` environment variable:
  DATABASE_URL=sqlite:///data/jobs.db                   (default when unset)
  DATABASE_URL=postgresql://user:pass@host/db?sslmode=require

Table ``jobs`` = the ``Job`` contract fields plus
  score, match_reasons, notified_at, status       (shared contract)
  dedupe_key    normalised "title|company" for cross-source dedupe
  duplicate_of  id of an earlier job with the same dedupe_key (never notified)
  scored_at     when matching.score() last ran for this job (NULL = not yet)
  notify_attempted_at  set just before the job is sent; with notified_at still NULL
                it means "delivery unknown" (run crashed or Telegram did not answer),
                and the job is not sent again (at most once, see run.notify_pending)

Table ``source_runs`` remembers when each collector last ran, so slow / polite
sources (SAP, TUM) are not fetched more often than they allow.
Table ``run_log`` keeps one row per source and run (90 days) for monitoring.
Table ``monitor_state`` remembers which warnings were sent (key/value).
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
from collections.abc import Iterable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import fields
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from core.models import STATUSES, Job, StoredJob, companies_match, normalise_company, titles_match, utcnow

log = logging.getLogger(__name__)

DEFAULT_SQLITE_URL = "sqlite:///data/jobs.db"

JOB_FIELDS = [f.name for f in fields(Job)]
_TIMESTAMP_COLUMNS = {"posted_at", "fetched_at", "notified_at", "scored_at", "last_run_at",
                      "notify_attempted_at", "run_at"}


def _schema(dialect: str) -> list[str]:
    pg = dialect == "postgres"
    ts = "TIMESTAMPTZ" if pg else "TEXT"            # SQLite: ISO-8601 strings in UTC
    boolean = "BOOLEAN" if pg else "INTEGER"         # SQLite: 0 / 1
    real = "DOUBLE PRECISION" if pg else "REAL"
    json_type = "JSONB" if pg else "TEXT"            # SQLite: JSON text
    statuses = ", ".join(f"'{s}'" for s in STATUSES)
    return [
        f"""
        CREATE TABLE IF NOT EXISTS jobs (
            id              TEXT PRIMARY KEY,
            source          TEXT NOT NULL,
            source_job_id   TEXT NOT NULL,
            title           TEXT NOT NULL,
            company         TEXT NOT NULL,
            location        TEXT NOT NULL,
            remote          {boolean},
            employment_type TEXT,
            language        TEXT,
            description     TEXT NOT NULL DEFAULT '',
            url             TEXT NOT NULL,
            posted_at       {ts},
            fetched_at      {ts} NOT NULL,
            score           {real},
            match_reasons   {json_type} NOT NULL DEFAULT '[]',
            notified_at     {ts},
            status          TEXT NOT NULL DEFAULT 'new' CHECK (status IN ({statuses})),
            dedupe_key      TEXT NOT NULL,
            duplicate_of    TEXT,
            scored_at       {ts},
            notify_attempted_at {ts}
        )
        """,
        "CREATE INDEX IF NOT EXISTS jobs_dedupe_key_idx ON jobs (dedupe_key)",
        "CREATE INDEX IF NOT EXISTS jobs_notified_at_idx ON jobs (notified_at)",
        "CREATE INDEX IF NOT EXISTS jobs_fetched_at_idx ON jobs (fetched_at)",
        f"""
        CREATE TABLE IF NOT EXISTS source_runs (
            source       TEXT PRIMARY KEY,
            last_run_at  {ts} NOT NULL,
            last_status  TEXT NOT NULL,
            last_count   INTEGER NOT NULL DEFAULT 0,
            last_error   TEXT
        )
        """,
        f"""
        CREATE TABLE IF NOT EXISTS run_log (
            source   TEXT NOT NULL,
            run_at   {ts} NOT NULL,
            status   TEXT NOT NULL,
            found    INTEGER NOT NULL DEFAULT 0,
            listed   INTEGER,
            error    TEXT
        )
        """,
        "CREATE INDEX IF NOT EXISTS run_log_source_idx ON run_log (source, run_at)",
        """
        CREATE TABLE IF NOT EXISTS monitor_state (
            key    TEXT PRIMARY KEY,
            value  TEXT NOT NULL
        )
        """,
    ]


class Database:
    """Thin wrapper over sqlite3 / psycopg. Every call commits immediately."""

    def __init__(self, url: str | None = None):
        self.url = url or os.environ.get("DATABASE_URL") or DEFAULT_SQLITE_URL
        if self.url.startswith(("postgres://", "postgresql://")):
            self.dialect = "postgres"
            import psycopg  # imported lazily: not needed for SQLite

            # prepare_threshold=None: works behind PgBouncer / Supabase pooler.
            self._conn = psycopg.connect(self.url, autocommit=True, prepare_threshold=None)
        elif self.url.startswith("sqlite://"):
            self.dialect = "sqlite"
            path = self.url.removeprefix("sqlite://").removeprefix("/") or ":memory:"
            if path != ":memory:":
                Path(path).parent.mkdir(parents=True, exist_ok=True)
            self._conn = sqlite3.connect(path, isolation_level=None)
            self._conn.row_factory = sqlite3.Row
            self._conn.execute("PRAGMA journal_mode=WAL")
        else:
            raise ValueError(
                "DATABASE_URL must start with sqlite://, postgres:// or postgresql:// "
                f"(got {self.url.split(':', 1)[0]}://...)"
            )

    # -- plumbing ----------------------------------------------------------

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> "Database":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _sql(self, sql: str) -> str:
        """Queries are written with ``?`` placeholders; psycopg wants ``%s``."""
        return sql.replace("?", "%s") if self.dialect == "postgres" else sql

    def _execute(self, sql: str, params: Sequence[Any] = ()) -> Any:
        if self.dialect == "postgres":
            cur = self._conn.cursor()
            cur.execute(self._sql(sql), params)
            return cur
        return self._conn.execute(sql, params)

    def _rows(self, sql: str, params: Sequence[Any] = ()) -> list[dict[str, Any]]:
        cur = self._execute(sql, params)
        if cur.description is None:
            return []
        names = [d[0] for d in cur.description]
        return [dict(zip(names, row)) for row in cur.fetchall()]

    def _to_db(self, value: Any, column: str) -> Any:
        if self.dialect == "sqlite":
            if isinstance(value, datetime):
                # Fixed width so text comparison == time comparison.
                return _as_utc(value).isoformat(timespec="microseconds")
            if isinstance(value, bool):
                return int(value)
        elif isinstance(value, datetime):
            return _as_utc(value)
        return value

    def _from_db(self, row: dict[str, Any]) -> dict[str, Any]:
        out = dict(row)
        for col in _TIMESTAMP_COLUMNS & out.keys():
            value = out[col]
            if isinstance(value, str):
                value = datetime.fromisoformat(value)
            out[col] = _as_utc(value) if value is not None else None
        if "remote" in out and out["remote"] is not None:
            out["remote"] = bool(out["remote"])
        if "match_reasons" in out:
            reasons = out["match_reasons"]
            out["match_reasons"] = json.loads(reasons) if isinstance(reasons, str) else list(reasons or [])
        return out

    def _json_param(self) -> str:
        return "CAST(? AS JSONB)" if self.dialect == "postgres" else "?"

    # -- schema ------------------------------------------------------------

    def init_schema(self) -> None:
        """Create tables and indexes if they do not exist (safe to call every run)."""
        for statement in _schema(self.dialect):
            self._execute(statement)
        # Add columns introduced after a database was first created.
        ts = "TIMESTAMPTZ" if self.dialect == "postgres" else "TEXT"
        existing = self._columns("jobs")
        for column, sql_type in (("duplicate_of", "TEXT"), ("scored_at", ts), ("notify_attempted_at", ts)):
            if column not in existing:
                self._execute(f"ALTER TABLE jobs ADD COLUMN {column} {sql_type}")

    def _columns(self, table: str) -> set[str]:
        if self.dialect == "postgres":
            rows = self._rows(
                "SELECT column_name AS name FROM information_schema.columns "
                "WHERE table_name = ? AND table_schema = current_schema()",
                (table,),
            )
        else:
            rows = self._rows(f"PRAGMA table_info({table})")
        return {r["name"] for r in rows}

    # -- jobs --------------------------------------------------------------

    def known_ids(self, ids: Iterable[str]) -> set[str]:
        """Return the subset of ``ids`` already stored."""
        ids = list(dict.fromkeys(ids))
        found: set[str] = set()
        for start in range(0, len(ids), 500):
            chunk = ids[start : start + 500]
            marks = ",".join("?" for _ in chunk)
            for row in self._rows(f"SELECT id FROM jobs WHERE id IN ({marks})", chunk):
                found.add(row["id"])
        return found

    def job_exists(self, job_id: str) -> bool:
        return bool(self.known_ids([job_id]))

    def find_by_dedupe_key(self, dedupe_key: str, exclude_id: str | None = None) -> str | None:
        """Id of the oldest stored job with this dedupe_key (other than ``exclude_id``)."""
        rows = self._rows(
            "SELECT id FROM jobs WHERE dedupe_key = ? AND id <> ? ORDER BY fetched_at, id LIMIT 1",
            (dedupe_key, exclude_id or ""),
        )
        return rows[0]["id"] if rows else None

    def find_similar(self, title: str, company: str, exclude_id: str | None = None,
                     since: datetime | None = None) -> str | None:
        """Id of an earlier job that is the same posting written slightly differently.

        Catches what the exact dedupe_key misses: a title cut off by one source
        ("... Qualität und Nachhalti") and a longer company name
        ("Lidl Dienstleistung GmbH & Co. KG" vs "Lidl"). See core.models.titles_match.
        """
        words = normalise_company(company).split()
        if not words:
            return None
        rows = self._rows(
            "SELECT id, title, company FROM jobs WHERE duplicate_of IS NULL AND id <> ? "
            "AND dedupe_key LIKE ? AND fetched_at >= ? ORDER BY fetched_at, id LIMIT 1000",
            (exclude_id or "", f"%|{words[0]}%",
             self._to_db(since or datetime(2000, 1, 1, tzinfo=timezone.utc), "fetched_at")),
        )
        for row in rows:
            if titles_match(title, row["title"]) and companies_match(company, row["company"]):
                return row["id"]
        return None

    def insert_job(self, job: Job, duplicate_of: str | None = None) -> bool:
        """Insert a job. Returns False (and changes nothing) if its id already exists."""
        columns = JOB_FIELDS + ["dedupe_key", "duplicate_of"]
        values = [self._to_db(getattr(job, name), name) for name in JOB_FIELDS]
        values += [job.dedupe_key, duplicate_of]
        marks = ",".join("?" for _ in columns)
        cur = self._execute(
            f"INSERT INTO jobs ({','.join(columns)}) VALUES ({marks}) ON CONFLICT (id) DO NOTHING",
            values,
        )
        return cur.rowcount == 1

    def get_job(self, job_id: str) -> StoredJob | None:
        rows = self._rows("SELECT * FROM jobs WHERE id = ?", (job_id,))
        return _stored_job(self._from_db(rows[0])) if rows else None

    def set_score(self, job_id: str, score: float | None, reasons: list[str]) -> None:
        """Store a score. ``None`` means "rejected by matching" (still counts as scored)."""
        self._execute(
            f"UPDATE jobs SET score = ?, match_reasons = {self._json_param()}, scored_at = ? WHERE id = ?",
            (score, json.dumps(list(reasons), ensure_ascii=False),
             self._to_db(utcnow(), "scored_at"), job_id),
        )

    def unscored_jobs(self, since: datetime, limit: int = 2000) -> list[StoredJob]:
        """Jobs fetched after ``since`` that were never scored.

        Includes duplicates whose main job was not sent yet (see promote_duplicates).
        """
        rows = self._rows(
            """
            SELECT * FROM jobs j
            WHERE j.scored_at IS NULL AND j.fetched_at >= ?
              AND (j.duplicate_of IS NULL OR NOT EXISTS (
                  SELECT 1 FROM jobs c WHERE c.id = j.duplicate_of
                    AND (c.notified_at IS NOT NULL OR c.notify_attempted_at IS NOT NULL)))
            ORDER BY j.fetched_at, j.id
            LIMIT ?
            """,
            (self._to_db(since, "fetched_at"), int(limit)),
        )
        return [_stored_job(self._from_db(r)) for r in rows]

    def set_status(self, job_id: str, status: str) -> None:
        if status not in STATUSES:
            raise ValueError(f"status must be one of {STATUSES}, got {status!r}")
        self._execute("UPDATE jobs SET status = ? WHERE id = ?", (status, job_id))

    def pending_notifications(
        self, threshold: float, since: datetime, limit: int = 20
    ) -> list[StoredJob]:
        """Jobs that should be sent now, best score first.

        A job is pending when it scored >= threshold, was fetched after ``since``,
        is still ``new``, is not a cross-source duplicate, has never been notified,
        and no other job with the same dedupe_key has been notified either.
        """
        rows = self._rows(
            """
            SELECT * FROM jobs j
            WHERE j.notified_at IS NULL
              AND j.notify_attempted_at IS NULL
              AND j.duplicate_of IS NULL
              AND j.status = 'new'
              AND j.score IS NOT NULL AND j.score >= ?
              AND j.fetched_at >= ?
              AND NOT EXISTS (
                  SELECT 1 FROM jobs k
                  WHERE k.dedupe_key = j.dedupe_key
                    AND (k.notified_at IS NOT NULL OR k.notify_attempted_at IS NOT NULL)
              )
            ORDER BY j.score DESC, j.fetched_at ASC, j.id ASC
            LIMIT ?
            """,
            (threshold, self._to_db(since, "fetched_at"), int(limit)),
        )
        return [_stored_job(self._from_db(r)) for r in rows]

    def mark_notified(self, job_ids: Iterable[str], when: datetime | None = None) -> int:
        """Set notified_at for jobs not yet notified. Returns how many rows changed."""
        when_db = self._to_db(when or utcnow(), "notified_at")
        changed = 0
        for job_id in dict.fromkeys(job_ids):
            cur = self._execute(
                "UPDATE jobs SET notified_at = ? WHERE id = ? AND notified_at IS NULL",
                (when_db, job_id),
            )
            changed += max(cur.rowcount, 0)
        return changed

    def reserve(self, job_ids: Iterable[str], when: datetime | None = None) -> set[str]:
        """Claim jobs for sending. Returns the ids this caller got.

        Each claim is one conditional UPDATE, so when two runs overlap (a local run and
        GitHub Actions), only one of them gets a given job. Until released, a claimed job
        is never picked again.
        """
        when_db = self._to_db(when or utcnow(), "notify_attempted_at")
        claimed: set[str] = set()
        for job_id in dict.fromkeys(job_ids):
            cur = self._execute(
                "UPDATE jobs SET notify_attempted_at = ? "
                "WHERE id = ? AND notified_at IS NULL AND notify_attempted_at IS NULL",
                (when_db, job_id),
            )
            if cur.rowcount == 1:
                claimed.add(job_id)
        return claimed

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """Run several statements atomically."""
        if self.dialect == "postgres":
            with self._conn.transaction():
                yield
            return
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self._conn.execute("ROLLBACK")
            raise
        self._conn.execute("COMMIT")

    def promote_duplicates(self) -> int:
        """Let a better copy of a job become the one that is sent.

        Cross-source duplicates are scored too. When a copy scores higher than the
        job it was filed under (e.g. a chain's "Aushilfe" ad: first seen in a far-away
        town and rejected, then in Heilbronn), and nothing of the group was sent or
        claimed yet, the copy becomes the main job and the others point to it.
        Returns how many groups changed.
        """
        rows = self._rows(
            """
            SELECT d.id AS dup, c.id AS canon FROM jobs d JOIN jobs c ON c.id = d.duplicate_of
            WHERE d.score IS NOT NULL AND c.scored_at IS NOT NULL
              AND (c.score IS NULL OR d.score > c.score)
              AND c.notified_at IS NULL AND c.notify_attempted_at IS NULL
              AND NOT EXISTS (
                  SELECT 1 FROM jobs k WHERE k.duplicate_of = c.id
                    AND (k.notified_at IS NOT NULL OR k.notify_attempted_at IS NOT NULL))
            ORDER BY d.score DESC, d.fetched_at, d.id
            """
        )
        done: set[str] = set()
        for row in rows:
            if row["canon"] in done:
                continue
            done.add(row["canon"])
            with self.transaction():
                self._execute("UPDATE jobs SET duplicate_of = ? WHERE duplicate_of = ? AND id <> ?",
                              (row["dup"], row["canon"], row["dup"]))
                self._execute("UPDATE jobs SET duplicate_of = ? WHERE id = ?", (row["dup"], row["canon"]))
                self._execute("UPDATE jobs SET duplicate_of = NULL WHERE id = ?", (row["dup"],))
            log.info("promoted %s over %s (better score)", row["dup"], row["canon"])
        return len(done)

    def release(self, job_ids: Iterable[str]) -> None:
        """Undo ``reserve`` for jobs known NOT to have been delivered, so they are retried."""
        for job_id in dict.fromkeys(job_ids):
            self._execute("UPDATE jobs SET notify_attempted_at = NULL WHERE id = ? AND notified_at IS NULL",
                          (job_id,))

    def unconfirmed(self, since: datetime) -> list[StoredJob]:
        """Jobs whose delivery is unknown (reserved but never confirmed) since ``since``."""
        rows = self._rows(
            "SELECT * FROM jobs WHERE notify_attempted_at IS NOT NULL AND notified_at IS NULL "
            "AND notify_attempted_at >= ? ORDER BY notify_attempted_at",
            (self._to_db(since, "notify_attempted_at"),),
        )
        return [_stored_job(self._from_db(r)) for r in rows]

    def count_jobs(self) -> int:
        return int(self._rows("SELECT COUNT(*) AS n FROM jobs")[0]["n"])

    # -- source runs -------------------------------------------------------

    def last_run(self, source: str) -> datetime | None:
        rows = self._rows("SELECT last_run_at FROM source_runs WHERE source = ?", (source,))
        return self._from_db(rows[0])["last_run_at"] if rows else None

    def last_success(self, source: str) -> datetime | None:
        """When ``source`` last ran successfully (None if its latest run failed)."""
        rows = self._rows(
            "SELECT last_run_at FROM source_runs WHERE source = ? AND last_status = 'ok'", (source,)
        )
        return self._from_db(rows[0])["last_run_at"] if rows else None

    def record_run(
        self, source: str, status: str, count: int = 0, error: str | None = None,
        when: datetime | None = None, listed: int | None = None,
    ) -> None:
        when_db = self._to_db(when or utcnow(), "last_run_at")
        error = (error or None) and error[:2000]
        self._execute(
            "INSERT INTO run_log (source, run_at, status, found, listed, error) VALUES (?, ?, ?, ?, ?, ?)",
            (source, when_db, status, count, listed, error),
        )
        self._execute(
            """
            INSERT INTO source_runs (source, last_run_at, last_status, last_count, last_error)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT (source) DO UPDATE SET
                last_run_at = excluded.last_run_at,
                last_status = excluded.last_status,
                last_count  = excluded.last_count,
                last_error  = excluded.last_error
            """,
            (source, when_db, status, count, error),
        )

    def recent_runs(self, source: str, limit: int = 10) -> list[dict[str, Any]]:
        """The latest runs of ``source``, newest first."""
        rows = self._rows(
            "SELECT * FROM run_log WHERE source = ? ORDER BY run_at DESC LIMIT ?", (source, int(limit))
        )
        return [self._from_db(r) for r in rows]

    def runs_since(self, since: datetime) -> list[dict[str, Any]]:
        rows = self._rows("SELECT * FROM run_log WHERE run_at >= ? ORDER BY run_at",
                          (self._to_db(since, "run_at"),))
        return [self._from_db(r) for r in rows]

    def prune_run_log(self, before: datetime) -> None:
        self._execute("DELETE FROM run_log WHERE run_at < ?", (self._to_db(before, "run_at"),))

    def jobs_since(self, since: datetime) -> list[dict[str, Any]]:
        """source, notified_at and notify_attempted_at of jobs fetched or notified since ``since``."""
        since_db = self._to_db(since, "fetched_at")
        rows = self._rows(
            "SELECT source, fetched_at, notified_at, notify_attempted_at, duplicate_of FROM jobs "
            "WHERE fetched_at >= ? OR notified_at >= ?",
            (since_db, since_db),
        )
        return [self._from_db(r) for r in rows]

    # -- monitor state -----------------------------------------------------

    def get_state(self, key: str) -> str | None:
        rows = self._rows("SELECT value FROM monitor_state WHERE key = ?", (key,))
        return rows[0]["value"] if rows else None

    def set_state(self, key: str, value: str | None) -> None:
        if value is None:
            self._execute("DELETE FROM monitor_state WHERE key = ?", (key,))
            return
        self._execute(
            "INSERT INTO monitor_state (key, value) VALUES (?, ?) "
            "ON CONFLICT (key) DO UPDATE SET value = excluded.value",
            (key, value),
        )


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _stored_job(row: dict[str, Any]) -> StoredJob:
    row.pop("dedupe_key", None)
    return StoredJob(**row)
