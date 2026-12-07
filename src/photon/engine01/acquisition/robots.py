"""RFC 9309 compliant deterministic robots.txt policy enforcement."""

from __future__ import annotations

from urllib.robotparser import RobotFileParser


class RobotsPolicy:
    """Evaluates robots.txt directives per RFC 9309 §2.3.1.4.

    - 2xx response: enforce parsed directives.
    - 4xx response (unavailable, e.g. 404): allow all.
    - 5xx response or unreachable/network error: fail conservatively (disallow all).
    """

    def __init__(
        self,
        user_agent: str,
        robots_txt: str | None = None,
        *,
        disallow_all: bool = False,
        status_note: str = "explicit",
    ) -> None:
        self._user_agent = user_agent
        self._parser = RobotFileParser()
        self._disallow_all = disallow_all
        self._allow_all = (robots_txt is None) and not disallow_all
        self.status_note = status_note
        if robots_txt is not None and not disallow_all:
            self._parser.parse(robots_txt.splitlines())

    @classmethod
    def from_http_response(cls, user_agent: str, status_code: int, body: str) -> RobotsPolicy:
        """Apply RFC 9309 status semantics: 2xx=parse, 4xx=allow, 5xx/other=disallow."""
        if 200 <= status_code < 300:
            return cls(user_agent, body, status_note=f"http_{status_code}_parsed")
        if 400 <= status_code < 500:
            return cls(user_agent, None, disallow_all=False, status_note=f"http_{status_code}_unavailable_allow")
        return cls(user_agent, None, disallow_all=True, status_note=f"http_{status_code}_unreachable_disallow")

    @classmethod
    def unreachable(cls, user_agent: str, reason: str = "network_error") -> RobotsPolicy:
        """RFC 9309 conservative fail-closed policy when robots.txt cannot be retrieved."""
        return cls(user_agent, None, disallow_all=True, status_note=f"unreachable_{reason}")

    def can_fetch(self, url: str) -> bool:
        if self._disallow_all:
            return False
        if self._allow_all:
            return True
        return bool(self._parser.can_fetch(self._user_agent, url))

    def crawl_delay(self) -> float | None:
        if self._disallow_all or self._allow_all:
            return None
        delay = self._parser.crawl_delay(self._user_agent)
        return float(delay) if delay is not None else None
