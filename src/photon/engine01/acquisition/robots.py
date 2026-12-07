"""Deterministic robots.txt policy enforcement."""

from __future__ import annotations

from urllib.robotparser import RobotFileParser


class RobotsPolicy:
    """Evaluates robots.txt directives for a given User-Agent."""

    def __init__(self, user_agent: str, robots_txt: str | None = None) -> None:
        self._user_agent = user_agent
        self._parser = RobotFileParser()
        self._allow_all = robots_txt is None
        if robots_txt is not None:
            self._parser.parse(robots_txt.splitlines())

    def can_fetch(self, url: str) -> bool:
        if self._allow_all:
            return True
        return bool(self._parser.can_fetch(self._user_agent, url))

    def crawl_delay(self) -> float | None:
        delay = self._parser.crawl_delay(self._user_agent)
        return float(delay) if delay is not None else None
