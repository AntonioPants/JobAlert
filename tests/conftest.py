from __future__ import annotations

import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest
import requests

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from collectors.base import make_session  # noqa: E402
from core.db import Database  # noqa: E402
from core.models import Job  # noqa: E402

FIXTURES = ROOT / "tests" / "fixtures"

_BACKENDS = ["sqlite"] + (["postgres"] if os.environ.get("TEST_DATABASE_URL") else [])


def fixture_path(*parts: str) -> Path:
    return FIXTURES.joinpath(*parts)


def fixture_text(*parts: str) -> str:
    return fixture_path(*parts).read_text(encoding="utf-8")


@pytest.fixture(autouse=True)
def _no_real_network(monkeypatch):
    """Tests must never hit the network: anything not mocked by `responses` fails."""
    import socket

    real_create, real_connect = socket.create_connection, socket.socket.connect
    local = {"localhost", "127.0.0.1", "::1"}

    def _host(address):
        return address[0] if isinstance(address, tuple) else None

    def guarded_create(address, *args, **kwargs):
        if _host(address) in local:
            return real_create(address, *args, **kwargs)
        raise RuntimeError(f"network access to {address!r} in tests; use fixtures")

    def guarded_connect(sock, address):
        if _host(address) in local or not isinstance(address, tuple):
            return real_connect(sock, address)
        raise RuntimeError(f"network access to {address!r} in tests; use fixtures")

    monkeypatch.setattr(socket, "create_connection", guarded_create)
    monkeypatch.setattr(socket.socket, "connect", guarded_connect)


@pytest.fixture(params=_BACKENDS)
def db(request, tmp_path):
    if request.param == "sqlite":
        database = Database(f"sqlite:///{(tmp_path / 'jobs.db').as_posix()}")
    else:
        database = Database(os.environ["TEST_DATABASE_URL"])
        for table in ("jobs", "source_runs", "run_log", "monitor_state"):
            database._execute(f"DROP TABLE IF EXISTS {table}")
    database.init_schema()
    yield database
    database.close()


@pytest.fixture
def session() -> requests.Session:
    """A real session (retries on) without backoff sleeps."""
    return make_session(retries=2, backoff=0)


def make_job(source: str = "test", source_job_id: str = "1", **overrides) -> Job:
    values = dict(
        title="Werkstudent Softwareentwicklung (m/w/d)",
        company="Example GmbH",
        location="Heilbronn",
        url=f"https://example.com/jobs/{source_job_id}",
        description="Python und Java",
        posted_at=datetime(2026, 12, 1, tzinfo=timezone.utc),
    )
    values.update(overrides)
    return Job.create(source=source, source_job_id=source_job_id, **values)
