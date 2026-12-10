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
from urllib.parse import urlsplit

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from collectors import robots
from core.models import Job

DEFAULT_TIMEOUT = (10, 30)  # (connect, read) seconds
AGENT_TOKEN = "personal-job-alerts"  # product token of our User-Agent, matched in robots.txt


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

    # Set True to check robots.txt before every request (cached per host and run).
    check_robots: bool = False
    # False for sources where 0 results is normal (e.g. the e-mail inbox), so
    # monitoring does not warn about an empty result.
    expect_results: bool = True

    @abstractmethod
    def fetch(self) -> list[Job]:
        """Return the jobs currently listed by this source."""

    @property
    def listed(self) -> int | None:
        """How many postings the source listed in the last fetch, known or not.

        Monitoring uses it to spot a source that suddenly returns nothing. Collectors
        that skip already-known jobs set ``self._listed``; None means "use len(fetch())".
        """
        return getattr(self, "_listed", None)

    def allowed(self, url: str) -> bool:
        """True if robots.txt of the URL's host lets us fetch it (fails closed on errors)."""
        parts = urlsplit(url)
        host = f"{parts.scheme}://{parts.netloc}"
        cache: dict[str, robots.Rules] = self.__dict__.setdefault("_robots", {})
        if host not in cache:
            try:
                resp = self.session.get(f"{host}/robots.txt", timeout=self.timeout)
                self.requests_made += 1
            except requests.RequestException as exc:
                raise RobotsError(f"could not read {host}/robots.txt: {exc}") from exc
            if resp.status_code in (401, 403):
                cache[host] = robots.Rules(disallow_all=True)
            elif resp.status_code >= 500:  # RFC 9309: server error -> assume all disallowed
                raise RobotsError(f"{host}/robots.txt: HTTP {resp.status_code}")
            elif resp.status_code >= 400:
                cache[host] = robots.Rules(allow_all=True)   # no robots.txt: everything allowed
            else:
                cache[host] = robots.parse(resp.text, AGENT_TOKEN)
        return cache[host].can_fetch(url)

    def _before_request(self, url: str) -> None:
        if self.check_robots and not self.allowed(url):
            raise RobotsError(f"robots.txt disallows {url}")
        wait = self.request_delay - (time.monotonic() - self._last_request)
        if wait > 0 and self.requests_made:
            time.sleep(wait)

    def get(self, url: str, **kwargs: Any) -> requests.Response:
        """GET with timeout, retries (via session), a polite delay, and raise_for_status."""
        self._before_request(url)
        kwargs.setdefault("timeout", self.timeout)
        try:
            response = self.session.get(url, **kwargs)
        finally:
            self._last_request = time.monotonic()
            self.requests_made += 1
        response.raise_for_status()
        return response

    def post_json(self, url: str, payload: Any, **kwargs: Any) -> Any:
        """POST a JSON body (for search APIs like Workday's) and return the parsed JSON.

        Retried here on 429/5xx and network errors, because the session only
        retries GET. Search POSTs are read-only, so a retry is safe.
        """
        kwargs.setdefault("timeout", self.timeout)
        last_error: Exception | None = None
        for attempt in range(3):
            self._before_request(url)
            try:
                response = self.session.post(url, json=payload, **kwargs)
            except requests.RequestException as exc:
                last_error = exc
            else:
                if response.status_code not in (429, 500, 502, 503, 504):
                    response.raise_for_status()
                    return response.json()
                last_error = requests.HTTPError(f"HTTP {response.status_code} for {url}", response=response)
            finally:
                self._last_request = time.monotonic()
                self.requests_made += 1
            time.sleep(2.0 * 2 ** attempt)
        assert last_error is not None
        raise last_error


class RobotsError(RuntimeError):
    """robots.txt forbids the request, or could not be read."""
