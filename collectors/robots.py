"""A small robots.txt parser following RFC 9309 (Google's rules).

Python's urllib.robotparser ignores ``*`` and ``$`` wildcards, which many career
sites use (e.g. ``Disallow: /career*``), so we parse it ourselves:

* the group for our user agent wins over ``User-agent: *``;
* the longest matching rule decides; on a tie, ``Allow`` wins;
* ``*`` matches any characters, ``$`` anchors the end of the URL.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import unquote, urlsplit


@dataclass
class Rules:
    rules: list[tuple[bool, str, re.Pattern[str]]] = field(default_factory=list)  # (allow, path, regex)
    allow_all: bool = False
    disallow_all: bool = False

    def can_fetch(self, url: str) -> bool:
        if self.disallow_all:
            return False
        if self.allow_all:
            return True
        parts = urlsplit(url)
        target = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
        best: tuple[int, bool] | None = None
        for allow, path, regex in self.rules:
            if regex.match(target) or regex.match(unquote(target)):
                key = (len(path), allow)
                if best is None or key > best:
                    best = key
        return True if best is None else best[1]


def _compile(path: str) -> re.Pattern[str]:
    anchored = path.endswith("$")
    body = path[:-1] if anchored else path
    pattern = ".*".join(re.escape(part) for part in body.split("*"))
    return re.compile(pattern + ("$" if anchored else ""))


def parse(text: str, agent: str) -> Rules:
    """Rules that apply to ``agent`` (the product token, e.g. "personal-job-alerts")."""
    agent = agent.lower()
    groups: list[tuple[set[str], list[tuple[bool, str]]]] = []
    current: tuple[set[str], list[tuple[bool, str]]] | None = None
    last_was_agent = False
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if ":" not in line:
            continue
        key, value = (s.strip() for s in line.split(":", 1))
        key = key.lower()
        if key == "user-agent":
            if current is None or not last_was_agent:
                current = (set(), [])
                groups.append(current)
            current[0].add(value.lower())
            last_was_agent = True
        elif key in ("allow", "disallow"):
            last_was_agent = False
            if current is not None and value:
                current[1].append((key == "allow", value))
        else:
            last_was_agent = False  # sitemap, crawl-delay, ...

    own = [rules for agents, rules in groups if any(a != "*" and a in agent for a in agents)]
    chosen = own or [rules for agents, rules in groups if "*" in agents]
    result = Rules()
    for rules in chosen:
        for allow, path in rules:
            result.rules.append((allow, path, _compile(path)))
    return result
