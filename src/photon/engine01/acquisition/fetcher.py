"""Restricted async HTTP acquisition: shared pool, RFC 9309 robots, circuit breaker, sitemaps & gap-driven crawl."""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum
from urllib.parse import parse_qsl, urlencode, urljoin, urlparse, urlunparse

import httpx
from lxml import etree  # type: ignore[attr-defined]

from photon.engine01.acquisition.robots import RobotsPolicy
from photon.engine01.config import EngineConfig
from photon.engine01.contracts import SourceOrigin, sha256_bytes, utc_now_iso
from photon.engine01.security.url_guard import (
    CachedAsyncDnsResolver,
    SSRFBlockedError,
    is_authorized_domain,
    validate_url_async,
)


class OfflinePolicyViolationError(RuntimeError):
    """Raised if live network acquisition is attempted when offline_only=True."""


class FailureReason(StrEnum):
    DNS_FAILURE = "dns_failure"
    CONNECT_TIMEOUT = "connect_timeout"
    READ_TIMEOUT = "read_timeout"
    HTTP_403_DENIED = "http_403_denied"
    HTTP_404_NOT_FOUND = "http_404_not_found"
    HTTP_429_RATE_LIMITED = "http_429_rate_limited"
    HTTP_5XX_SERVER_ERROR = "http_5xx_server_error"
    HTTP_OTHER_ERROR = "http_other_error"
    ROBOTS_DISALLOWED = "robots_disallowed"
    UNSUPPORTED_CONTENT_TYPE = "unsupported_content_type"
    REDIRECT_BLOCKED = "redirect_blocked"
    SSRF_BLOCKED = "ssrf_blocked"
    SIZE_LIMIT_EXCEEDED = "size_limit_exceeded"
    DEADLINE_EXCEEDED = "deadline_exceeded"
    ORIGIN_CIRCUIT_OPEN = "origin_circuit_open"
    ATTEMPT_BUDGET_EXHAUSTED = "attempt_budget_exhausted"
    NETWORK_ERROR = "network_error"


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
    category: str = "general"


@dataclass(frozen=True)
class CrawlTelemetry:
    requests_attempted: int
    requests_succeeded: int
    bytes_downloaded: int
    dns_lookups: int
    dns_cache_hits: int
    sitemaps_parsed: int
    failure_counts: dict[str, int]
    tripped_origins: tuple[str, ...]
    deadline_reached: bool
    elapsed_seconds: float
    robots_policies: dict[str, str]

    def to_dict(self) -> dict[str, object]:
        return {
            "requests_attempted": self.requests_attempted,
            "requests_succeeded": self.requests_succeeded,
            "bytes_downloaded": self.bytes_downloaded,
            "dns_lookups": self.dns_lookups,
            "dns_cache_hits": self.dns_cache_hits,
            "sitemaps_parsed": self.sitemaps_parsed,
            "failure_counts": dict(self.failure_counts),
            "tripped_origins": list(self.tripped_origins),
            "deadline_reached": self.deadline_reached,
            "elapsed_seconds": self.elapsed_seconds,
            "robots_policies": dict(self.robots_policies),
        }


@dataclass(frozen=True)
class CrawlResult:
    pages: tuple[FetchedPage, ...]
    robots_loaded: bool
    sitemap_urls_discovered: int
    discovered_links: tuple[str, ...]
    discovered_documents: tuple[str, ...] = ()
    skipped_or_failed: tuple[dict[str, str], ...] = field(default_factory=tuple)
    telemetry: CrawlTelemetry | None = None


_PAGE_RULES: tuple[tuple[tuple[str, ...], SourceOrigin, str, int], ...] = (
    (("/pricing", "/plans", "/billing", "/packages"), SourceOrigin.OFFICIAL_PRICING, "pricing", 8),
    (
        (
            "/about",
            "/who-we-are",
            "/our-company",
            "/company",
            "/governance",
            "/ownership",
            "/investor",
            "/corporate",
            "/history",
            "/leadership",
            "/group",
            "/subsidiar",
        ),
        SourceOrigin.OFFICIAL_ABOUT,
        "identity_governance",
        10,
    ),
    (
        (
            "/services",
            "/solutions",
            "/product",
            "/products",
            "/software",
            "/digital",
            "/platform",
            "/capabilities",
            "/portfolio",
        ),
        SourceOrigin.OFFICIAL_WEBSITE,
        "services_products",
        11,
    ),
    (
        ("/docs", "/documentation", "/api", "/developer", "/reference", "/specs", "/rules", "/standards"),
        SourceOrigin.OFFICIAL_DOCS,
        "technical_docs",
        14,
    ),
    (
        (
            "/ai",
            "/artificial-intelligence",
            "/autonomy",
            "/assurance",
            "/certification",
            "/sustainability",
            "/decarbon",
            "/strategy",
        ),
        SourceOrigin.OFFICIAL_DOCS,
        "ai_strategy",
        15,
    ),
    (
        ("/customers", "/case-studies", "/stories", "/industries", "/sectors", "/clients", "/marine", "/energy"),
        SourceOrigin.OFFICIAL_CUSTOMERS,
        "customers_cases",
        16,
    ),
    (
        ("/security", "/trust", "/compliance", "/privacy", "/safety", "/quality"),
        SourceOrigin.OFFICIAL_SECURITY,
        "security_regulatory",
        18,
    ),
    (("/terms", "/legal", "/sla"), SourceOrigin.OFFICIAL_LEGAL, "security_regulatory", 32),
    (
        ("/news", "/press", "/insights", "/media", "/announcements", "/publications"),
        SourceOrigin.OFFICIAL_WEBSITE,
        "news",
        28,
    ),
)

_BINARY_SKIP_EXT = frozenset(
    {
        ".zip", ".gz", ".tar", ".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".ico",
        ".mp4", ".mp3", ".mov", ".avi", ".css", ".js", ".woff", ".woff2", ".ttf", ".eot",
        ".xml", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx",
    }
)
_DOCUMENT_ARTIFACT_EXT = frozenset({".pdf"})
_TRACKING_PARAMS = frozenset(
    {"fbclid", "gclid", "msclkid", "mc_cid", "mc_eid", "_ga", "_gl", "ref", "source"}
)
_NON_EN_LOCALE_RE = re.compile(
    r"^/(?:ar|bg|cs|da|de|el|es|fi|fr|he|hi|hr|hu|id|it|ja|ko|lt|lv|ms|nb|nl|no|pl|pt|ro|ru|sk|sl|sr|sv|th|tr|uk|vi|zh)(?:-[a-z]{2})?(?:/|$)",
    re.IGNORECASE,
)
_SKIP_PATH_RE = re.compile(
    r"(?:/login|/signin|/sign-in|/register|/cart|/checkout|/search|/cookie|/careers/apply|/wp-json|/feed|"
    r"/office-finder|/port-finder|/locations|/store-locator|/branch-finder|/sitemap)",
    re.IGNORECASE,
)
_OLD_ARCHIVE_RE = re.compile(r"/(?:200\d|201\d|2020)/")
_LOG = logging.getLogger(__name__)
_HREF_RE = re.compile(r"""href\s*=\s*["']([^"'#]+)["']""", re.IGNORECASE)


def normalize_crawl_url(url: str) -> str:
    """Normalize URL while stripping ONLY tracking params and preserving legitimate pagination/IDs."""
    parsed = urlparse(url)
    kept_params = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=False)
        if not k.lower().startswith("utm_") and k.lower() not in _TRACKING_PARAMS
    ]
    kept_params.sort()
    clean_query = urlencode(kept_params)
    path = parsed.path or "/"
    if len(path) > 1 and path.endswith("/"):
        path = path[:-1]
    return urlunparse((parsed.scheme.lower(), parsed.netloc.lower(), path, "", clean_query, ""))


def is_document_artifact_url(url: str) -> bool:
    low_path = urlparse(url).path.lower()
    return any(low_path.endswith(ext) for ext in _DOCUMENT_ARTIFACT_EXT)


def is_crawlable_html_candidate(url: str) -> bool:
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        return False
    low_path = parsed.path.lower()
    if any(low_path.endswith(ext) for ext in _BINARY_SKIP_EXT | _DOCUMENT_ARTIFACT_EXT):
        return False
    if _SKIP_PATH_RE.search(low_path):
        return False
    if _NON_EN_LOCALE_RE.match(low_path):
        return False
    return len(parsed.query) <= 120


def classify_page_origin(url: str) -> SourceOrigin:
    path = urlparse(url).path.lower()
    for prefixes, origin, _, _ in _PAGE_RULES:
        if any(p in path for p in prefixes):
            return origin
    return SourceOrigin.OFFICIAL_WEBSITE


def classify_page_category(url: str) -> str:
    path = urlparse(url).path.lower().rstrip("/")
    if path in ("", "/en", "/en-gb", "/en-us"):
        return "homepage"
    for prefixes, _, cat, _ in _PAGE_RULES:
        if any(p in path for p in prefixes):
            return cat
    return "general"


def page_priority(url: str) -> int:
    path = urlparse(url).path.lower().rstrip("/")
    if path in ("", "/en", "/en-gb", "/en-us"):
        return 5
    best = 60
    for prefixes, _, _, prio in _PAGE_RULES:
        if any(p in path for p in prefixes):
            best = min(best, prio)
    if _OLD_ARCHIVE_RE.search(path):
        best += 35
    if any(tok in path for tok in ("/press-release", "/press-room", "/news/")):
        best += 20
    depth_penalty = min(20, max(0, path.count("/") - 2) * 3)
    return best + depth_penalty


def _origin_key(url: str) -> str:
    p = urlparse(url)
    return f"{p.scheme.lower()}://{p.netloc.lower()}"


def _classify_exception(exc: Exception) -> FailureReason:
    msg = str(exc).lower()
    if isinstance(exc, SSRFBlockedError):
        if "robots.txt" in msg:
            return FailureReason.ROBOTS_DISALLOWED
        if "dns" in msg:
            return FailureReason.DNS_FAILURE
        if "redirect" in msg:
            return FailureReason.REDIRECT_BLOCKED
        return FailureReason.SSRF_BLOCKED
    if isinstance(exc, httpx.ConnectTimeout):
        return FailureReason.CONNECT_TIMEOUT
    if isinstance(exc, (httpx.ReadTimeout, httpx.PoolTimeout, httpx.WriteTimeout)):
        return FailureReason.READ_TIMEOUT
    if isinstance(exc, ValueError) and "max_page_bytes" in msg:
        return FailureReason.SIZE_LIMIT_EXCEEDED
    return FailureReason.NETWORK_ERROR


def _classify_http_status(code: int) -> FailureReason:
    if code == 403:
        return FailureReason.HTTP_403_DENIED
    if code == 404:
        return FailureReason.HTTP_404_NOT_FOUND
    if code == 429:
        return FailureReason.HTTP_429_RATE_LIMITED
    if 500 <= code < 600:
        return FailureReason.HTTP_5XX_SERVER_ERROR
    return FailureReason.HTTP_OTHER_ERROR


class RestrictedFetcher:
    """Bounded, pooled, SSRF-defended, RFC 9309 robots-compliant HTTP fetcher & adaptive crawler."""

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
        self._explicit_robots = robots_policy
        self._robots_by_origin: dict[str, RobotsPolicy] = {}
        self._transport = transport
        self._allow_loopback = allow_loopback_for_tests
        self._dns = CachedAsyncDnsResolver(sync_override=dns_resolver)
        self._semaphore = asyncio.Semaphore(config.budget.max_concurrent_fetches)

    def _build_client(self) -> httpx.AsyncClient:
        budget = self._config.budget
        headers = {
            "User-Agent": self._config.user_agent,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,text/plain;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
        }
        limits = httpx.Limits(
            max_connections=max(4, budget.max_concurrent_fetches * 2),
            max_keepalive_connections=max(2, budget.max_concurrent_fetches),
        )
        return httpx.AsyncClient(
            transport=self._transport,
            follow_redirects=False,
            trust_env=False,  # Prevent ambient HTTP_PROXY/HTTPS_PROXY from bypassing SSRF isolation
            timeout=budget.request_timeout_seconds,
            headers=headers,
            limits=limits,
        )

    def _policy_for_url(self, url: str) -> RobotsPolicy:
        if self._explicit_robots is not None:
            return self._explicit_robots
        origin = _origin_key(url)
        if origin in self._robots_by_origin:
            return self._robots_by_origin[origin]
        # Default fail-open only when fetch_url() called directly without crawl_authorized_site
        return RobotsPolicy(self._config.user_agent)

    async def _ensure_robots_for_origin(
        self,
        origin_url: str,
        client: httpx.AsyncClient,
        *,
        _holds_semaphore: bool = False,
    ) -> tuple[RobotsPolicy, list[str]]:
        """Fetch /robots.txt once per origin following RFC 9309 status semantics."""
        origin = _origin_key(origin_url)
        if self._explicit_robots is not None:
            self._robots_by_origin[origin] = self._explicit_robots
            return self._explicit_robots, []
        if origin in self._robots_by_origin:
            return self._robots_by_origin[origin], []

        robots_url = f"{origin}/robots.txt"
        sitemap_urls: list[str] = []
        try:
            rpage = await self.fetch_url(
                robots_url,
                bypass_robots_for_robots_txt=True,
                client=client,
                _holds_semaphore=_holds_semaphore,
            )
            policy = RobotsPolicy.from_http_response(
                self._config.user_agent, rpage.status_code, rpage.body
            )
            if 200 <= rpage.status_code < 300:
                for line in rpage.body.splitlines():
                    if line.lower().startswith("sitemap:"):
                        sm = line.split(":", 1)[1].strip()
                        if sm and is_authorized_domain(sm, self._authorized_domains):
                            sitemap_urls.append(sm)
        except Exception as exc:
            # RFC 9309 §2.3.1.4: unreachable robots.txt -> conservative disallow
            policy = RobotsPolicy.unreachable(self._config.user_agent, type(exc).__name__)

        self._robots_by_origin[origin] = policy
        return policy, sitemap_urls

    async def fetch_url(
        self,
        url: str,
        *,
        bypass_robots_for_robots_txt: bool = False,
        client: httpx.AsyncClient | None = None,
        _holds_semaphore: bool = False,
    ) -> FetchedPage:
        if self._config.offline_only or not self._config.allow_live_acquisition:
            raise OfflinePolicyViolationError("network acquisition disabled in offline mode")

        current_url = await validate_url_async(
            url,
            authorized_domains=self._authorized_domains,
            allow_loopback_for_tests=self._allow_loopback,
            async_resolver=self._dns,
        )
        if not bypass_robots_for_robots_txt and not self._policy_for_url(current_url).can_fetch(current_url):
            raise SSRFBlockedError(f"disallowed by robots.txt: {current_url}")

        owns_client = client is None
        active_client = self._build_client() if client is None else client
        budget = self._config.budget

        async def _execute_fetch() -> FetchedPage:
            nonlocal current_url
            for _ in range(budget.max_redirects + 1):
                redirect_target: str | None = None
                async with active_client.stream("GET", current_url) as resp:
                    if resp.status_code in (301, 302, 303, 307, 308):
                        location = resp.headers.get("location")
                        if not location:
                            raise SSRFBlockedError("redirect without Location header")
                        redirect_target = urljoin(current_url, location)
                    else:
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
                            category=classify_page_category(current_url),
                        )

                # Handle redirect AFTER closing the prior stream to avoid holding sockets/deadlocks
                if redirect_target is None:
                    raise SSRFBlockedError("redirect without Location header")
                current_url = await validate_url_async(
                    redirect_target,
                    authorized_domains=self._authorized_domains,
                    allow_loopback_for_tests=self._allow_loopback,
                    async_resolver=self._dns,
                )
                if not bypass_robots_for_robots_txt:
                    if _origin_key(current_url) not in self._robots_by_origin:
                        await self._ensure_robots_for_origin(
                            current_url, active_client, _holds_semaphore=True
                        )
                    if not self._policy_for_url(current_url).can_fetch(current_url):
                        raise SSRFBlockedError(
                            f"redirect target disallowed by robots.txt: {current_url}"
                        )
            raise SSRFBlockedError(f"exceeded max_redirects={budget.max_redirects}")

        try:
            hard_timeout = max(2.0, budget.request_timeout_seconds * 2.5)
            if _holds_semaphore:
                return await asyncio.wait_for(_execute_fetch(), timeout=hard_timeout)
            async with self._semaphore:
                return await asyncio.wait_for(_execute_fetch(), timeout=hard_timeout)
        except TimeoutError as exc:
            raise httpx.ReadTimeout(f"hard request timeout after {budget.request_timeout_seconds}s") from exc
        finally:
            if owns_client:
                await active_client.aclose()

    async def _discover_sitemaps(
        self,
        initial_sitemaps: list[str],
        client: httpx.AsyncClient,
        deadline: float,
    ) -> tuple[list[str], list[str], int]:
        """Bounded recursive <sitemapindex> and <urlset> traversal (XXE-disabled)."""
        max_sitemaps = self._config.budget.max_sitemaps
        queue = list(initial_sitemaps)
        seen_sm: set[str] = set()
        html_urls: list[str] = []
        doc_urls: list[str] = []
        sitemaps_parsed = 0
        xml_parser = etree.XMLParser(
            resolve_entities=False, no_network=True, huge_tree=False, recover=True
        )

        while queue and sitemaps_parsed < max_sitemaps and time.monotonic() < deadline:
            sm_url = queue.pop(0)
            norm_sm = normalize_crawl_url(sm_url)
            if norm_sm in seen_sm:
                continue
            seen_sm.add(norm_sm)
            try:
                spage = await self.fetch_url(sm_url, client=client)
            except Exception as exc:
                _LOG.debug("sitemap fetch skipped for %s: %s", sm_url, exc)
                continue
            if spage.status_code != 200 or "<loc>" not in spage.body.lower():
                continue
            sitemaps_parsed += 1
            try:
                root = etree.fromstring(spage.body.encode("utf-8", errors="replace"), parser=xml_parser)
            except Exception as exc:
                _LOG.debug("sitemap xml parse failed for %s: %s", sm_url, exc)
                continue

            # Check if sitemap index (<sitemapindex>) -> enqueue nested child sitemaps prioritizing EN/main
            nested_locs = [
                str(x).strip()
                for x in root.xpath("//*[local-name()='sitemap']/*[local-name()='loc']/text()")
            ]
            if nested_locs:
                nested_locs.sort(key=lambda u: (0 if ("en" in u.lower() or "page" in u.lower()) else 1, u))
                for child in nested_locs:
                    if child and is_authorized_domain(child, self._authorized_domains):
                        queue.append(child)
                continue

            for loc in root.xpath("//*[local-name()='url']/*[local-name()='loc']/text()"):
                cand = str(loc).strip()
                if not cand or not is_authorized_domain(cand, self._authorized_domains):
                    continue
                if is_document_artifact_url(cand):
                    doc_urls.append(normalize_crawl_url(cand))
                elif is_crawlable_html_candidate(cand):
                    html_urls.append(normalize_crawl_url(cand))
                    if len(html_urls) >= 300:
                        break

        return sorted(set(html_urls)), sorted(set(doc_urls)), sitemaps_parsed

    async def crawl_authorized_site(
        self,
        seed_url: str,
        *,
        max_pages: int | None = None,
        extra_seed_urls: tuple[str, ...] = (),
        priority_categories: tuple[str, ...] = (),
        already_visited: frozenset[str] = frozenset(),
    ) -> CrawlResult:
        """Bounded, pooled, circuit-broken, evidence-gap-driven autonomous site crawl."""
        if self._config.offline_only or not self._config.allow_live_acquisition:
            raise OfflinePolicyViolationError("network acquisition disabled in offline mode")

        t0 = time.monotonic()
        budget = self._config.budget
        limit = max(1, min(max_pages or budget.max_pages, budget.max_pages))
        deadline = t0 + budget.acquisition_timeout_seconds

        pages: list[FetchedPage] = []
        skipped: list[dict[str, str]] = []
        failure_counts: dict[str, int] = {}
        discovered_all: set[str] = set()
        discovered_docs: set[str] = set()
        visited: set[str] = {normalize_crawl_url(u) for u in already_visited}
        category_counts: dict[str, int] = {}
        origin_consecutive_failures: dict[str, int] = {}
        tripped_origins: set[str] = set()
        requests_attempted = 0
        requests_succeeded = 0
        bytes_downloaded = 0
        deadline_reached = False
        sitemaps_parsed = 0
        sitemap_candidates: list[str] = []
        robots_loaded = False

        def _record_failure(url: str, reason: FailureReason, detail: str) -> None:
            failure_counts[reason.value] = failure_counts.get(reason.value, 0) + 1
            skipped.append({"url": url, "reason": reason.value, "detail": detail[:160]})

        async with self._build_client() as client:
            policy, sm_hints = await self._ensure_robots_for_origin(seed_url, client)
            robots_loaded = policy.status_note.startswith("http_2")

            if policy.can_fetch(seed_url):
                if not sm_hints:
                    p = urlparse(seed_url)
                    sm_hints = [f"{p.scheme}://{p.netloc}/sitemap.xml"]
                sitemap_candidates, sm_docs, sitemaps_parsed = await self._discover_sitemaps(
                    sm_hints, client, deadline
                )
                discovered_docs.update(sm_docs)

            frontier: dict[str, tuple[int, str]] = {}
            norm_seed = normalize_crawl_url(seed_url)
            if norm_seed not in visited:
                frontier[norm_seed] = (0, "homepage")
            for extra in extra_seed_urls:
                if is_authorized_domain(extra, self._authorized_domains) and is_crawlable_html_candidate(extra):
                    norm_e = normalize_crawl_url(extra)
                    if norm_e not in visited:
                        frontier.setdefault(norm_e, (4, classify_page_category(norm_e)))
            for sm_url in sitemap_candidates:
                if sm_url not in visited:
                    frontier.setdefault(sm_url, (page_priority(sm_url), classify_page_category(sm_url)))
                discovered_all.add(sm_url)

            boost_set = set(priority_categories)

            def _effective_score(url: str, base_prio: int, cat: str) -> tuple[int, str]:
                # Evidence-gap-driven category quota: boost missing/requested categories, penalize saturated ones
                cat_penalty = category_counts.get(cat, 0) * 14
                gap_boost = -10 if (cat in boost_set and category_counts.get(cat, 0) == 0) else 0
                return (base_prio + cat_penalty + gap_boost, url)

            while frontier and len(pages) < limit:
                if time.monotonic() >= deadline:
                    deadline_reached = True
                    break
                if requests_attempted >= budget.max_request_attempts:
                    _record_failure(seed_url, FailureReason.ATTEMPT_BUDGET_EXHAUSTED, "max_request_attempts reached")
                    break

                batch_cap = min(
                    budget.max_concurrent_fetches,
                    limit - len(pages),
                    budget.max_request_attempts - requests_attempted,
                )
                ranked = sorted(
                    frontier.items(),
                    key=lambda kv: _effective_score(kv[0], kv[1][0], kv[1][1]),
                )
                batch_urls: list[str] = []
                for cand_url, _ in ranked:
                    origin = _origin_key(cand_url)
                    if origin in tripped_origins:
                        frontier.pop(cand_url, None)
                        _record_failure(cand_url, FailureReason.ORIGIN_CIRCUIT_OPEN, f"circuit open for {origin}")
                        continue
                    frontier.pop(cand_url, None)
                    visited.add(cand_url)
                    batch_urls.append(cand_url)
                    if len(batch_urls) >= batch_cap:
                        break

                if not batch_urls:
                    break

                async def _safe_fetch(target_url: str) -> tuple[str, FetchedPage | None, FailureReason | None, str]:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0.05:
                        return target_url, None, FailureReason.DEADLINE_EXCEEDED, "acquisition deadline exceeded"
                    try:
                        # Ensure RFC 9309 robots loaded for any newly encountered authorized subdomain
                        await asyncio.wait_for(
                            self._ensure_robots_for_origin(target_url, client),
                            timeout=min(budget.request_timeout_seconds + 1.0, remaining),
                        )
                        rem2 = deadline - time.monotonic()
                        if rem2 <= 0.05:
                            return target_url, None, FailureReason.DEADLINE_EXCEEDED, "acquisition deadline exceeded"
                        page_obj = await asyncio.wait_for(
                            self.fetch_url(target_url, client=client),
                            timeout=min(budget.request_timeout_seconds * 2.0, rem2),
                        )
                        return target_url, page_obj, None, ""
                    except TimeoutError:
                        return target_url, None, FailureReason.READ_TIMEOUT, "request/deadline timeout"
                    except Exception as exc:
                        return target_url, None, _classify_exception(exc), f"{type(exc).__name__}: {exc}"

                requests_attempted += len(batch_urls)
                results = await asyncio.gather(*(_safe_fetch(u) for u in batch_urls))

                for req_url, page, err_reason, err_detail in results:
                    origin = _origin_key(req_url)
                    if err_reason is not None:
                        _record_failure(req_url, err_reason, err_detail)
                        if err_reason in (
                            FailureReason.CONNECT_TIMEOUT,
                            FailureReason.READ_TIMEOUT,
                            FailureReason.DNS_FAILURE,
                            FailureReason.NETWORK_ERROR,
                            FailureReason.ROBOTS_DISALLOWED,
                            FailureReason.SSRF_BLOCKED,
                            FailureReason.REDIRECT_BLOCKED,
                        ):
                            origin_consecutive_failures[origin] = origin_consecutive_failures.get(origin, 0) + 1
                            if origin_consecutive_failures[origin] >= budget.max_consecutive_origin_failures:
                                tripped_origins.add(origin)
                        continue

                    if page is None:
                        continue
                    bytes_downloaded += page.byte_length

                    if page.status_code != 200:
                        h_reason = _classify_http_status(page.status_code)
                        _record_failure(req_url, h_reason, f"HTTP {page.status_code}")
                        if h_reason in (
                            FailureReason.HTTP_403_DENIED,
                            FailureReason.HTTP_429_RATE_LIMITED,
                            FailureReason.HTTP_5XX_SERVER_ERROR,
                        ):
                            origin_consecutive_failures[origin] = origin_consecutive_failures.get(origin, 0) + 1
                            if origin_consecutive_failures[origin] >= budget.max_consecutive_origin_failures:
                                tripped_origins.add(origin)
                        continue

                    # Successful 200 resets consecutive origin failure counter
                    origin_consecutive_failures[origin] = 0
                    if "html" not in page.content_type.lower() and "text/plain" not in page.content_type.lower():
                        _record_failure(
                            req_url, FailureReason.UNSUPPORTED_CONTENT_TYPE, f"content-type={page.content_type}"
                        )
                        continue

                    final_norm = normalize_crawl_url(page.final_url)
                    if any(normalize_crawl_url(existing.final_url) == final_norm for existing in pages):
                        continue
                    visited.add(final_norm)
                    pages.append(page)
                    requests_succeeded += 1
                    category_counts[page.category] = category_counts.get(page.category, 0) + 1

                    for raw_href in _HREF_RE.findall(page.body):
                        href = raw_href.strip()
                        if not href or href.startswith(("mailto:", "tel:", "javascript:", "data:")):
                            continue
                        resolved = normalize_crawl_url(urljoin(page.final_url, href))
                        if is_authorized_domain(resolved, self._authorized_domains):
                            discovered_all.add(resolved)
                            if is_document_artifact_url(resolved):
                                discovered_docs.add(resolved)
                            elif (
                                resolved not in visited
                                and resolved not in frontier
                                and is_crawlable_html_candidate(resolved)
                                and len(frontier) < 400
                            ):
                                frontier[resolved] = (
                                    page_priority(resolved),
                                    classify_page_category(resolved),
                                )

        telemetry = CrawlTelemetry(
            requests_attempted=requests_attempted,
            requests_succeeded=requests_succeeded,
            bytes_downloaded=bytes_downloaded,
            dns_lookups=self._dns.lookups_performed,
            dns_cache_hits=self._dns.cache_hits,
            sitemaps_parsed=sitemaps_parsed,
            failure_counts=dict(sorted(failure_counts.items())),
            tripped_origins=tuple(sorted(tripped_origins)),
            deadline_reached=deadline_reached,
            elapsed_seconds=round(time.monotonic() - t0, 4),
            robots_policies={k: v.status_note for k, v in sorted(self._robots_by_origin.items())},
        )
        return CrawlResult(
            pages=tuple(pages),
            robots_loaded=robots_loaded,
            sitemap_urls_discovered=len(sitemap_candidates),
            discovered_links=tuple(sorted(discovered_all)),
            discovered_documents=tuple(sorted(discovered_docs))[:50],
            skipped_or_failed=tuple(skipped),
            telemetry=telemetry,
        )
