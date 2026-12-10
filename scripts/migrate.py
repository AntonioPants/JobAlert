"""Set up or upgrade the database, and optionally copy jobs from a local SQLite file.

    python scripts/migrate.py                       create / upgrade tables in DATABASE_URL
    python scripts/migrate.py --check               ... and print what is in the database
    python scripts/migrate.py --from sqlite:///data/jobs.db
                                                    ... and copy all jobs from that SQLite file
                                                    (jobs already in the target are kept)
    python scripts/migrate.py --dashboard           ... and apply web/phase2.sql (dashboard tables:
                                                    feedback, applications; Postgres only)
    python scripts/migrate.py --print-sql           print the Postgres schema, change nothing

Safe to run any number of times: it only creates what is missing (tables, indexes,
columns added in later versions) and never deletes data. run.py does the same
upgrade at the start of every run, so this script is mainly for the first setup
and for moving local data to the hosted database (DEPLOY.md, step 3).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from core.db import JOB_FIELDS, Database, _schema  # noqa: E402

EXTRA_COLUMNS = ["score", "match_reasons", "notified_at", "status", "dedupe_key", "duplicate_of",
                 "scored_at", "notify_attempted_at"]


def describe(url: str) -> str:
    """The URL without the password, for printing."""
    if "@" in url and "://" in url:
        scheme, rest = url.split("://", 1)
        return f"{scheme}://***@{rest.rsplit('@', 1)[1]}"
    return url


def copy_jobs(source: Database, target: Database) -> tuple[int, int]:
    columns = JOB_FIELDS + EXTRA_COLUMNS
    rows = source._rows("SELECT * FROM jobs ORDER BY fetched_at, id")
    copied = 0
    for raw in rows:
        row = source._from_db(raw)
        values = []
        for name in columns:
            value = row.get(name)
            if name == "match_reasons":
                value = json.dumps(value or [], ensure_ascii=False)
            values.append(target._to_db(value, name))
        marks = ",".join(target._json_param() if c == "match_reasons" else "?" for c in columns)
        cur = target._execute(
            f"INSERT INTO jobs ({','.join(columns)}) VALUES ({marks}) ON CONFLICT (id) DO NOTHING", values
        )
        copied += max(cur.rowcount, 0)
    return len(rows), copied


def check(db: Database) -> None:
    print(f"  jobs: {db.count_jobs()}")
    for label, sql in (
        ("scored", "SELECT COUNT(*) AS n FROM jobs WHERE scored_at IS NOT NULL"),
        ("notified", "SELECT COUNT(*) AS n FROM jobs WHERE notified_at IS NOT NULL"),
        ("duplicates", "SELECT COUNT(*) AS n FROM jobs WHERE duplicate_of IS NOT NULL"),
    ):
        print(f"  {label}: {db._rows(sql)[0]['n']}")
    for row in db._rows("SELECT source, last_run_at, last_status, last_count FROM source_runs ORDER BY source"):
        print(f"  source {row['source']}: {row['last_status']} at {row['last_run_at']} ({row['last_count']} jobs)")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--from", dest="source", metavar="URL", help="copy jobs from this database (e.g. sqlite:///data/jobs.db)")
    parser.add_argument("--check", action="store_true", help="print row counts after migrating")
    parser.add_argument("--dashboard", action="store_true", help="also apply web/phase2.sql (Postgres)")
    parser.add_argument("--print-sql", action="store_true", help="print the Postgres schema and exit")
    args = parser.parse_args(argv)

    if args.print_sql:
        for statement in _schema("postgres"):
            print(" ".join(statement.split()) + ";")
        return 0

    url = os.environ.get("DATABASE_URL")
    if not url:
        print("DATABASE_URL is not set. Example (PowerShell):\n"
              '  $env:DATABASE_URL = "postgresql://user:password@host/neondb?sslmode=require"', file=sys.stderr)
        return 2
    print(f"target: {describe(url)}")
    with Database(url) as target:
        target.init_schema()
        print("schema: up to date")
        if args.dashboard:
            if target.dialect != "postgres":
                print("--dashboard needs Postgres (the dashboard does not use SQLite)", file=sys.stderr)
                return 2
            sql = (ROOT / "web" / "phase2.sql").read_text(encoding="utf-8")
            target._conn.execute(sql)  # several statements, no parameters
            print("dashboard tables (web/phase2.sql): up to date")
        if args.source:
            with Database(args.source) as source:
                total, copied = copy_jobs(source, target)
            print(f"copied {copied} of {total} jobs from {describe(args.source)} "
                  f"({total - copied} were already there)")
        if args.check or args.source:
            check(target)
    return 0


if __name__ == "__main__":
    sys.exit(main())
