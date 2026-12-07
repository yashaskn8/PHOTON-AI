"""Restricted async HTTP acquisition with SSRF defense, robots.txt, sitemap, and bounded multi-page crawl."""

from __future__ import annotations

import asyncio
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlparse, urlunparse

import httpx
from lxml import etree  # type: ignore[attr-defined]

from photon.engine01.acquisition.robots import RobotsPolicy
from photon.engine01.config import EngineConfig
from photon.engine01.contracts import SourceOrigin, sha256_bytes, utc_now_iso
from photon.engine01.security.url_guard import SSRFBlockedError, is_authorized_domain, validate_url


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


@dataclass(frozen=True)
class CrawlResult:
    pages: tuple[FetchedPage, ...]
    robots_loaded: bool
    sitemap_urls_discovered: int
    discovered_links: tuple[str, ...]
    skipped_or_failed: tuple[dict[str, str], ...] = field(default_factory=tuple)


_PAGE_RULES: tuple[tuple[tuple[str, ...], SourceOrigin, int], ...] = (
    (("/pricing", "/plans", "/billing", "/packages"), SourceOrigin.OFFICIAL_PRICING, 8),
    (
        ("/about", "/who-we-are", "/our-company", "/company", "/governance", "/ownership", "/history", "/leadership"),
        SourceOrigin.OFFICIAL_ABOUT,
        10,
    ),
    (
        ("/services", "/solutions", "/product", "/products", "/software", "/digital", "/platform", "/capabilities"),
        SourceOrigin.OFFICIAL_WEBSITE,
        12,
    ),
    (
        ("/docs", "/documentation", "/api", "/developer", "/reference", "/specs", "/rules", "/standards"),
        SourceOrigin.OFFICIAL_DOCS,
        15,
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
        ),
        SourceOrigin.OFFICIAL_DOCS,
        16,
    ),
    (
        ("/customers", "/case-studies", "/stories", "/industries", "/sectors", "/clients", "/marine", "/energy"),
        SourceOrigin.OFFICIAL_CUSTOMERS,
        18,
    ),
    (("/security", "/trust", "/compliance", "/privacy", "/safety"), SourceOrigin.OFFICIAL_SECURITY, 22),
    (("/terms", "/legal", "/sla"), SourceOrigin.OFFICIAL_LEGAL, 35),
    (("/news", "/press", "/insights", "/media", "/announcements", "/publications"), SourceOrigin.OFFICIAL_WEBSITE, 26),
)

_SKIP_EXTENSIONS = frozenset(
    {
        ".pdf", ".zip", ".gz", ".tar", ".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".ico",
        ".mp4", ".mp3", ".mov", ".avi", ".css", ".js", ".woff", ".woff2", ".ttf", ".eot", ".xml",
        ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx",
    }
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
_HREF_RE = re.compile(r"""href\s*=\s*["']([^"'#]+)["']""", re.IGNORECASE)


def normalize_crawl_url(url: str) -> str:
    parsed = urlparse(url)
    # Strip fragment and common tracking queries to prevent duplicate crawling
    clean_query = "" if any(k in parsed.query.lower() for k in ("utm_", "fbclid", "gclid", "page=")) else parsed.query
    path = parsed.path or "/"
    if len(path) > 1 and path.endswith("/"):
        path = path[:-1]
    return urlunparse((parsed.scheme.lower(), parsed.netloc.lower(), path, "", clean_query, ""))


def is_crawlable_html_candidate(url: str) -> bool:
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        return False
    low_path = parsed.path.lower()
    if any(low_path.endswith(ext) for ext in _SKIP_EXTENSIONS):
        return False
    if _SKIP_PATH_RE.search(low_path):
        return False
    if _NON_EN_LOCALE_RE.match(low_path):
        return False
    return len(parsed.query) <= 80


def classify_page_origin(url: str) -> SourceOrigin:
    path = urlparse(url).path.lower()
    for prefixes, origin, _ in _PAGE_RULES:
        if any(p in path for p in prefixes):
            return origin
    return SourceOrigin.OFFICIAL_WEBSITE


def page_priority(url: str) -> int:
    path = urlparse(url).path.lower().rstrip("/")
    if path in ("", "/en", "/en-gb", "/en-us"):
        return 5
    best = 60
    for prefixes, _, prio in _PAGE_RULES:
        if any(p in path for p in prefixes):
            best = min(best, prio)
    # Deprioritize dated archive press releases so evergreen corporate/service/product pages crawl first
    if _OLD_ARCHIVE_RE.search(path):
        best += 35
    if any(tok in path for tok in ("/press-release", "/press-room", "/news/")):
        best += 20
    # Prefer shallower, canonical landing pages over deep blog/archive URLs
    depth_penalty = min(20, max(0, path.count("/") - 2) * 3)
    return best + depth_penalty


class RestrictedFetcher:
    """Bounded, SSRF-defended, robots-respecting HTTP page fetcher and autonomous crawler."""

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
        self._robots_explicit = robots_policy is not None
        self._transport = transport
        self._allow_loopback = allow_loopback_for_tests
        self._dns_resolver = dns_resolver
        self._semaphore = asyncio.Semaphore(config.budget.max_concurrent_fetches)

    async def fetch_url(self, url: str, *, bypass_robots_for_robots_txt: bool = False) -> FetchedPage:
        if self._config.offline_only or not self._config.allow_live_acquisition:
            raise OfflinePolicyViolationError("network acquisition disabled in offline mode")

        current_url = validate_url(
            url,
            authorized_domains=self._authorized_domains,
            allow_loopback_for_tests=self._allow_loopback,
            dns_resolver=self._dns_resolver,
        )
        if not bypass_robots_for_robots_txt and not self._robots.can_fetch(current_url):
            raise SSRFBlockedError(f"disallowed by robots.txt: {current_url}")

        budget = self._config.budget
        headers = {
            "User-Agent": self._config.user_agent,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,text/plain;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
        }
        async with (
            self._semaphore,
            httpx.AsyncClient(
                transport=self._transport,
                follow_redirects=False,
                timeout=budget.request_timeout_seconds,
                headers=headers,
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
                        if not bypass_robots_for_robots_txt and not self._robots.can_fetch(current_url):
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

    async def load_robots_and_sitemaps(self, seed_url: str) -> tuple[bool, list[str]]:
        """Autonomously fetch /robots.txt (when not pre-configured) and parse sitemap URLs safely."""
        parsed = urlparse(seed_url)
        robots_url = f"{parsed.scheme}://{parsed.netloc}/robots.txt"
        sitemap_urls: list[str] = []
        robots_loaded = False

        if not self._robots_explicit:
            try:
                rpage = await self.fetch_url(robots_url, bypass_robots_for_robots_txt=True)
                if rpage.status_code == 200 and rpage.body.strip():
                    self._robots = RobotsPolicy(self._config.user_agent, rpage.body)
                    robots_loaded = True
                    for line in rpage.body.splitlines():
                        if line.lower().startswith("sitemap:"):
                            sm = line.split(":", 1)[1].strip()
                            if sm and is_authorized_domain(sm, self._authorized_domains):
                                sitemap_urls.append(sm)
            except Exception:
                robots_loaded = False

        if not sitemap_urls:
            sitemap_urls.append(f"{parsed.scheme}://{parsed.netloc}/sitemap.xml")

        discovered_from_sitemap: list[str] = []
        xml_parser = etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=False, recover=True)
        sitemap_errors: list[str] = []
        for sm_url in sitemap_urls[:2]:
            try:
                spage = await self.fetch_url(sm_url)
                if spage.status_code != 200 or "<loc>" not in spage.body.lower():
                    continue
                root = etree.fromstring(spage.body.encode("utf-8", errors="replace"), parser=xml_parser)
                for loc in root.xpath("//*[local-name()='loc']/text()"):
                    cand = str(loc).strip()
                    if (
                        cand
                        and is_authorized_domain(cand, self._authorized_domains)
                        and is_crawlable_html_candidate(cand)
                    ):
                        discovered_from_sitemap.append(normalize_crawl_url(cand))
                        if len(discovered_from_sitemap) >= 200:
                            break
            except Exception as exc:
                sitemap_errors.append(f"{sm_url}: {type(exc).__name__}")

        return robots_loaded, sorted(set(discovered_from_sitemap))

    async def crawl_authorized_site(self, seed_url: str, *, max_pages: int | None = None) -> CrawlResult:
        """Autonomously crawl up to max_pages prioritized authorized pages respecting robots.txt & budgets."""
        if self._config.offline_only or not self._config.allow_live_acquisition:
            raise OfflinePolicyViolationError("network acquisition disabled in offline mode")

        limit = max(1, min(max_pages or self._config.budget.max_pages, self._config.budget.max_pages))
        robots_loaded, sitemap_candidates = await self.load_robots_and_sitemaps(seed_url)

        visited: set[str] = set()
        pages: list[FetchedPage] = []
        skipped: list[dict[str, str]] = []
        discovered_all: set[str] = set()

        # Priority frontier: (priority, normalized_url)
        frontier: dict[str, int] = {normalize_crawl_url(seed_url): 0}
        for sm_url in sitemap_candidates:
            frontier.setdefault(sm_url, page_priority(sm_url))
            discovered_all.add(sm_url)

        while frontier and len(pages) < limit:
            # Select next batch of highest-priority unvisited URLs deterministically
            batch_size = min(self._config.budget.max_concurrent_fetches, limit - len(pages))
            ranked = sorted(frontier.items(), key=lambda kv: (kv[1], kv[0]))[:batch_size]
            batch_urls = [u for u, _ in ranked]
            for u in batch_urls:
                frontier.pop(u, None)
                visited.add(u)

            async def _safe_fetch(target_url: str) -> tuple[str, FetchedPage | None, str | None]:
                try:
                    p = await self.fetch_url(target_url)
                    return target_url, p, None
                except Exception as exc:
                    return target_url, None, f"{type(exc).__name__}: {exc}"

            results = await asyncio.gather(*(_safe_fetch(u) for u in batch_urls))
            for req_url, page, err in results:
                if err is not None:
                    skipped.append({"url": req_url, "reason": err})
                    continue
                if page is None:
                    continue
                if page.status_code != 200:
                    skipped.append({"url": req_url, "reason": f"http_{page.status_code}"})
                    continue
                if "html" not in page.content_type.lower() and "text/plain" not in page.content_type.lower():
                    skipped.append({"url": req_url, "reason": f"non_html_{page.content_type}"})
                    continue

                final_norm = normalize_crawl_url(page.final_url)
                if any(normalize_crawl_url(existing.final_url) == final_norm for existing in pages):
                    continue
                visited.add(final_norm)
                pages.append(page)

                # Discover links from fetched HTML for bounded priority expansion
                for raw_href in _HREF_RE.findall(page.body):
                    href = raw_href.strip()
                    if not href or href.startswith(("mailto:", "tel:", "javascript:", "data:")):
                        continue
                    resolved = normalize_crawl_url(urljoin(page.final_url, href))
                    discovered_all.add(resolved)
                    if (
                        resolved not in visited
                        and resolved not in frontier
                        and is_authorized_domain(resolved, self._authorized_domains)
                        and is_crawlable_html_candidate(resolved)
                        and len(frontier) < 400
                    ):
                        frontier[resolved] = page_priority(resolved)

        return CrawlResult(
            pages=tuple(pages),
            robots_loaded=robots_loaded,
            sitemap_urls_discovered=len(sitemap_candidates),
            discovered_links=tuple(sorted(discovered_all)),
            skipped_or_failed=tuple(skipped),
        )
