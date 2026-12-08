"""Common plumbing for every collector.

To add a new source (e.g. a company career page), subclass ``Collector``,
set ``name`` and implement ``fetch()``; then register it in
``collectors/__init__.py``. See README "Adding a new source".
"""

from __future__ import annotations

import logging
import os
import time
from abc import ABC, abstractmethod
from collections.abc import Callable
from typing import Any

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from core.models import Job

DEFAULT_TIMEOUT = (10, 30)  # (connect, read) seconds


def user_agent() -> str:
    """Identify ourselves honestly. Set JOB_ALERTS_CONTACT to a URL or e-mail."""
    contact = os.environ.get("JOB_ALERTS_CONTACT", "").strip()
    base = "personal-job-alerts/1.0 (single-user personal job alert; low traffic"
    return f"{base}; contact: {contact})" if contact else f"{base})"


def make_session(retries: int = 3, backoff: float = 2.0) -> requests.Session:
    """A requests session with retries + exponential backoff on 429/5xx and network errors."""
    session = requests.Session()
    retry = Retry(
        total=retries,
        connect=retries,
        read=retries,
        status=retries,
        backoff_factor=backoff,          # 0s, 4s, 8s, ... between attempts
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=frozenset({"GET", "HEAD"}),
        respect_retry_after_header=True,
        raise_on_status=False,
    )
    adapter = HTTPAdapter(max_retries=retry)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    session.headers["User-Agent"] = user_agent()
    return session


class Collector(ABC):
    """Base class. Subclasses set ``name`` and implement ``fetch()``.

    ``min_interval_hours``: the orchestrator skips this collector if it ran
    successfully less than this many hours ago (politeness for HTML sources).

    ``is_known(job_id)``: injected by run.py; True if the job is already stored.
    Collectors use it to fetch detail pages only for new jobs, and may leave
    known jobs out of their result.
    """

    name: str = "base"
    min_interval_hours: float = 0.0

    def __init__(
        self,
        *,
        session: requests.Session | None = None,
        is_known: Callable[[str], bool] | None = None,
        request_delay: float = 1.0,
        timeout: Any = DEFAULT_TIMEOUT,
    ):
        self.session = session or make_session()
        self.is_known = is_known or (lambda _job_id: False)
        self.request_delay = request_delay
        self.timeout = timeout
        self.log = logging.getLogger(f"collectors.{self.name}")
        self._last_request = 0.0
        self.requests_made = 0

    @abstractmethod
    def fetch(self) -> list[Job]:
        """Return the jobs currently listed by this source."""

    def get(self, url: str, **kwargs: Any) -> requests.Response:
        """GET with timeout, retries (via session), a polite delay, and raise_for_status."""
        wait = self.request_delay - (time.monotonic() - self._last_request)
        if wait > 0 and self.requests_made:
            time.sleep(wait)
        kwargs.setdefault("timeout", self.timeout)
        try:
            response = self.session.get(url, **kwargs)
        finally:
            self._last_request = time.monotonic()
            self.requests_made += 1
        response.raise_for_status()
        return response
