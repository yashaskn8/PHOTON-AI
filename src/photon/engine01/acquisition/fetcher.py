"""Restricted async HTTP acquisition with SSRF defense, redirect validation, and byte caps."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import urljoin, urlparse

import httpx

from photon.engine01.acquisition.robots import RobotsPolicy
from photon.engine01.config import EngineConfig
from photon.engine01.contracts import SourceOrigin, sha256_bytes, utc_now_iso
from photon.engine01.security.url_guard import SSRFBlockedError, validate_url


class OfflinePolicyViolationError(RuntimeError):
    """Raised if live network acquisition is attempted when offline_only=True."""


@dataclass(frozen=True)
class FetchedPage:
    url: str
    final_url: str
    status_code: int
    content_type: str
    body: str
    raw_sha256: str
    byte_length: int
    origin: SourceOrigin
    retrieved_at: str


_PAGE_RULES: tuple[tuple[tuple[str, ...], SourceOrigin, int], ...] = (
    (("/pricing", "/plans", "/billing", "/packages"), SourceOrigin.OFFICIAL_PRICING, 10),
    (("/docs", "/documentation", "/api", "/developer", "/reference", "/specs"), SourceOrigin.OFFICIAL_DOCS, 15),
    (("/product", "/products", "/platform", "/features", "/solutions", "/services"), SourceOrigin.OFFICIAL_WEBSITE, 20),
    (("/customers", "/case-studies", "/stories", "/industries", "/use-cases"), SourceOrigin.OFFICIAL_CUSTOMERS, 25),
    (("/security", "/trust", "/compliance", "/privacy"), SourceOrigin.OFFICIAL_SECURITY, 30),
    (("/about", "/company", "/mission", "/team", "/careers"), SourceOrigin.OFFICIAL_ABOUT, 35),
    (("/terms", "/legal", "/sla"), SourceOrigin.OFFICIAL_LEGAL, 40),
)


def classify_page_origin(url: str) -> SourceOrigin:
    path = urlparse(url).path.lower()
    for prefixes, origin, _ in _PAGE_RULES:
        if any(p in path for p in prefixes):
            return origin
    return SourceOrigin.OFFICIAL_WEBSITE


def page_priority(url: str) -> int:
    path = urlparse(url).path.lower()
    if path in ("", "/"):
        return 5
    for prefixes, _, prio in _PAGE_RULES:
        if any(p in path for p in prefixes):
            return prio
    return 60


class RestrictedFetcher:
    """Bounded, SSRF-defended, robots-respecting HTTP page fetcher."""

    def __init__(
        self,
        config: EngineConfig,
        authorized_domains: tuple[str, ...],
        *,
        robots_policy: RobotsPolicy | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        allow_loopback_for_tests: bool = False,
        dns_resolver: Callable[[str], list[str]] | None = None,
    ) -> None:
        config.validate()
        self._config = config
        self._authorized_domains = authorized_domains
        self._robots = robots_policy or RobotsPolicy(config.user_agent)
        self._transport = transport
        self._allow_loopback = allow_loopback_for_tests
        self._dns_resolver = dns_resolver
        self._semaphore = asyncio.Semaphore(config.budget.max_concurrent_fetches)

    async def fetch_url(self, url: str) -> FetchedPage:
        if self._config.offline_only or not self._config.allow_live_acquisition:
            raise OfflinePolicyViolationError("network acquisition disabled in offline mode")

        current_url = validate_url(
            url,
            authorized_domains=self._authorized_domains,
            allow_loopback_for_tests=self._allow_loopback,
            dns_resolver=self._dns_resolver,
        )
        if not self._robots.can_fetch(current_url):
            raise SSRFBlockedError(f"disallowed by robots.txt: {current_url}")

        budget = self._config.budget
        async with (
            self._semaphore,
            httpx.AsyncClient(
                transport=self._transport,
                follow_redirects=False,
                timeout=budget.request_timeout_seconds,
                headers={"User-Agent": self._config.user_agent},
            ) as client,
        ):
            for _ in range(budget.max_redirects + 1):
                async with client.stream("GET", current_url) as resp:
                    if resp.status_code in (301, 302, 303, 307, 308):
                        location = resp.headers.get("location")
                        if not location:
                            raise SSRFBlockedError("redirect without Location header")
                        next_url = urljoin(current_url, location)
                        current_url = validate_url(
                            next_url,
                            authorized_domains=self._authorized_domains,
                            allow_loopback_for_tests=self._allow_loopback,
                            dns_resolver=self._dns_resolver,
                        )
                        if not self._robots.can_fetch(current_url):
                            raise SSRFBlockedError(f"redirect target disallowed by robots.txt: {current_url}")
                        continue

                    chunks: list[bytes] = []
                    total = 0
                    async for chunk in resp.aiter_bytes():
                        total += len(chunk)
                        if total > budget.max_page_bytes:
                            raise ValueError(
                                f"response exceeded max_page_bytes={budget.max_page_bytes}"
                            )
                        chunks.append(chunk)
                    raw = b"".join(chunks)
                    content_type = resp.headers.get("content-type", "text/html").split(";")[0].strip()
                    text = raw.decode(resp.encoding or "utf-8", errors="replace")
                    return FetchedPage(
                        url=url,
                        final_url=current_url,
                        status_code=resp.status_code,
                        content_type=content_type,
                        body=text,
                        raw_sha256=sha256_bytes(raw),
                        byte_length=len(raw),
                        origin=classify_page_origin(current_url),
                        retrieved_at=utc_now_iso(),
                    )
            raise SSRFBlockedError(f"exceeded max_redirects={budget.max_redirects}")
