"""Regression tests for acquisition, RFC 9309, circuit breaker, PG lifecycle, and intelligence precision."""

from __future__ import annotations

import asyncio
from typing import Any

import httpx
import pytest

from photon.engine01.acquisition.fetcher import (
    FailureReason,
    RestrictedFetcher,
    normalize_crawl_url,
)
from photon.engine01.acquisition.robots import RobotsPolicy
from photon.engine01.config import EngineConfig, ResourceBudget
from photon.engine01.contracts import (
    AssertionOrigin,
    BusinessInput,
    EvidenceSection,
    RegisteredEvidence,
    SourceOrigin,
)
from photon.engine01.engine import BusinessUnderstandingEngine
from photon.engine01.evidence.registry import build_claim, count_independent_sources
from photon.engine01.security.url_guard import is_authorized_domain, registrable_domain


def test_rfc9309_robots_status_semantics() -> None:
    p200 = RobotsPolicy.from_http_response("PhotonBUE/1.0", 200, "User-agent: *\nDisallow: /private/\n")
    assert p200.can_fetch("https://acme.example/about") is True
    assert p200.can_fetch("https://acme.example/private/secret") is False

    p404 = RobotsPolicy.from_http_response("PhotonBUE/1.0", 404, "Not Found")
    assert p404.can_fetch("https://acme.example/anything") is True

    p503 = RobotsPolicy.from_http_response("PhotonBUE/1.0", 503, "Service Unavailable")
    assert p503.can_fetch("https://acme.example/about") is False

    p_unreach = RobotsPolicy.unreachable("PhotonBUE/1.0", "ConnectTimeout")
    assert p_unreach.can_fetch("https://acme.example/about") is False


def test_registrable_domain_and_shared_host_isolation() -> None:
    assert registrable_domain("https://home.kuehne-nagel.com/") == "kuehne-nagel.com"
    assert registrable_domain("https://www.lr.org/en/") == "lr.org"
    assert registrable_domain("https://portal.acme.co.uk/") == "acme.co.uk"
    # Shared hosting domains MUST NEVER collapse to their parent suffix
    assert registrable_domain("https://acme.github.io/docs") == "acme.github.io"
    assert registrable_domain("https://app1.azurewebsites.net/") == "app1.azurewebsites.net"
    assert is_authorized_domain("https://www.kuehne-nagel.com/en/", ("kuehne-nagel.com",)) is True
    assert is_authorized_domain("https://evil.github.io/", ("acme.github.io",)) is False


def test_non_destructive_url_normalization() -> None:
    url = "https://acme.example/products?utm_source=google&page=2&fbclid=abc123&sort=name#section"
    assert normalize_crawl_url(url) == "https://acme.example/products?page=2&sort=name"


def test_fetcher_client_disables_ambient_proxy_trust_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:9999")
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:9999")
    cfg = EngineConfig(offline_only=False, allow_live_acquisition=True)
    fetcher = RestrictedFetcher(cfg, ("acme.example",))
    client = fetcher._build_client()
    try:
        assert client._trust_env is False
    finally:
        asyncio.run(client.aclose())


@pytest.mark.asyncio
async def test_origin_circuit_breaker_halts_403_storm() -> None:
    call_count = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal call_count
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nAllow: /\nSitemap: https://blocked.example/sitemap.xml\n")
        if request.url.path == "/sitemap.xml":
            urls = "".join(f"<url><loc>https://blocked.example/page-{i}</loc></url>" for i in range(50))
            return httpx.Response(200, text=f"<urlset>{urls}</urlset>", headers={"content-type": "application/xml"})
        call_count += 1
        return httpx.Response(403, text="Forbidden")

    cfg = EngineConfig(
        offline_only=False,
        allow_live_acquisition=True,
        budget=ResourceBudget(
            max_pages=25,
            max_concurrent_fetches=1,
            max_consecutive_origin_failures=3,
            max_request_attempts=50,
        ),
    )
    fetcher = RestrictedFetcher(
        cfg,
        ("blocked.example",),
        transport=httpx.MockTransport(handler),
        dns_resolver=lambda _host: ["93.184.216.34"],
    )
    res = await fetcher.crawl_authorized_site("https://blocked.example/")
    assert len(res.pages) == 0
    assert call_count == 3
    assert res.telemetry is not None
    assert "https://blocked.example" in res.telemetry.tripped_origins
    assert res.telemetry.failure_counts.get(FailureReason.HTTP_403_DENIED.value) == 3
    assert res.telemetry.failure_counts.get(FailureReason.ORIGIN_CIRCUIT_OPEN.value, 0) >= 1


@pytest.mark.asyncio
async def test_sibling_subdomain_redirect_and_sitemapindex_pdf_discovery() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        host = request.url.host
        path = request.url.path
        if path == "/robots.txt":
            if host == "home.kn-sim.example":
                return httpx.Response(
                    200,
                    text="User-agent: *\nAllow: /\nSitemap: https://www.kn-sim.example/sitemap-index.xml\n",
                )
            return httpx.Response(200, text="User-agent: *\nAllow: /\n")
        if host == "home.kn-sim.example" and path == "/":
            return httpx.Response(301, headers={"location": "https://www.kn-sim.example/en/home"})
        if path == "/sitemap-index.xml":
            return httpx.Response(
                200,
                text="<sitemapindex><sitemap><loc>https://www.kn-sim.example/sitemap-en.xml</loc></sitemap></sitemapindex>",
                headers={"content-type": "application/xml"},
            )
        if path == "/sitemap-en.xml":
            return httpx.Response(
                200,
                text=(
                    "<urlset>"
                    "<url><loc>https://www.kn-sim.example/about</loc></url>"
                    "<url><loc>https://www.kn-sim.example/reports/annual-2025.pdf</loc></url>"
                    "</urlset>"
                ),
                headers={"content-type": "application/xml"},
            )
        return httpx.Response(
            200,
            text="<html><body><h1>KN Sim Global Logistics</h1><p>Sea freight and air freight supply chain.</p></body></html>",
            headers={"content-type": "text/html"},
        )

    cfg = EngineConfig(
        offline_only=False,
        allow_live_acquisition=True,
        budget=ResourceBudget(max_pages=5, max_concurrent_fetches=2, max_sitemaps=5),
    )
    auth = (registrable_domain("https://home.kn-sim.example/"),)
    fetcher = RestrictedFetcher(
        cfg,
        auth,
        transport=httpx.MockTransport(handler),
        dns_resolver=lambda _host: ["93.184.216.34"],
    )
    res = await fetcher.crawl_authorized_site("https://home.kn-sim.example/")
    assert len(res.pages) == 2
    assert any(p.final_url == "https://www.kn-sim.example/en/home" for p in res.pages)
    assert "https://www.kn-sim.example/reports/annual-2025.pdf" in res.discovered_documents
    assert res.telemetry is not None
    assert res.telemetry.sitemaps_parsed == 2
    assert res.telemetry.dns_cache_hits >= 1


def test_require_postgres_fails_closed_without_pool() -> None:
    prod_cfg = EngineConfig.production("postgresql://photon_app:pw@127.0.0.1:5432/photon")
    assert prod_cfg.require_postgres is True
    with pytest.raises(RuntimeError, match="PostgreSQL DatabasePool is required"):
        BusinessUnderstandingEngine(prod_cfg, db_pool=None)


@pytest.mark.asyncio
async def test_revenue_non_overinference_and_contact_us_non_pricing() -> None:
    engine = BusinessUnderstandingEngine(EngineConfig(offline_only=True))
    inp = BusinessInput(
        tenant_id="t_prec",
        run_id="r_prec_1",
        business_name="Harbor Advisory Ltd",
        official_website="https://harbor-advisory.example/",
        authorized_documents=(
            {
                "source_url": "https://harbor-advisory.example/about",
                "origin": "official_about",
                "content_type": "text/plain",
                "content": (
                    "Harbor Advisory Ltd provides maritime consulting and inspection services for fleet operators. "
                    "Contact us to learn more about our offices. Download our brochure PDF for overview. "
                    "We are exploring AI concepts in an R&D pilot for future vessel routing. "
                    "We are certified to ISO 9001 and comply with GDPR."
                ),
            },
        ),
    )
    res = await engine.analyze(inp)
    prof = res.profile
    # Must NOT overinfer revenue_model without explicit billing/fee terms
    assert prof["revenue_models"] == ["unknown"]
    assert "professional_advisory_and_assurance" in prof["business_activities"]
    # Generic "Contact us" must NOT trigger custom_enterprise_undisclosed pricing
    assert prof["pricing_model"] == "unknown"
    # Future R&D AI must be separated from production ai_capabilities
    assert prof["existing_ai_capabilities"]["capabilities"] == []
    assert len(prof["existing_ai_capabilities"]["ai_research_or_future"]) >= 1
    # Brochure PDF must be public_document_artifact, NOT internal data_format
    assert "PDF" in prof["data_readiness"]["public_document_artifacts"]
    assert "PDF" not in prof["data_readiness"]["formats"]
    # Self-compliance must be separated into entity_compliance_posture
    assert len(prof["data_readiness"]["entity_compliance_posture"]) >= 1


@pytest.mark.asyncio
async def test_a13_followup_loop_fetches_missing_category_within_budget() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nAllow: /\n")
        if path == "/":
            return httpx.Response(
                200,
                text=(
                    "<html><body><h1>VeloTech Systems</h1>"
                    "<p>Enterprise SaaS platform for engineering workflows.</p>"
                    "<a href='/pricing'>Pricing</a>"
                    "<a href='/docs'>Documentation</a>"
                    "</body></html>"
                ),
                headers={"content-type": "text/html"},
            )
        if path == "/pricing":
            return httpx.Response(
                200,
                text="<html><body><h1>Pricing</h1><p>Growth plan: USD 199 per month billed monthly.</p></body></html>",
                headers={"content-type": "text/html"},
            )
        if path == "/docs":
            return httpx.Response(
                200,
                text="<html><body><h1>Docs</h1><p>REST API and PostgreSQL database exports in JSON format.</p></body></html>",
                headers={"content-type": "text/html"},
            )
        return httpx.Response(404, text="not found")

    # Configure fetcher with small initial crawl cap via subclass or budget check:
    # Use max_pages=3 so initial crawl gets all 3, OR test explicit follow-up when initial crawl only got 1 page
    cfg = EngineConfig(
        offline_only=False,
        allow_live_acquisition=True,
        budget=ResourceBudget(max_pages=3, max_followup_requests=2, max_concurrent_fetches=1),
    )

    class _TwoStageFetcher(RestrictedFetcher):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            self.calls = 0

        async def crawl_authorized_site(self, seed_url: str, **kwargs: Any) -> Any:
            self.calls += 1
            if self.calls == 1:
                kwargs["max_pages"] = 1
            return await super().crawl_authorized_site(seed_url, **kwargs)

    fetcher = _TwoStageFetcher(
        cfg,
        ("velotech.example",),
        transport=httpx.MockTransport(handler),
        dns_resolver=lambda _host: ["93.184.216.34"],
    )
    engine = BusinessUnderstandingEngine(cfg)
    inp = BusinessInput(
        tenant_id="t_loop",
        run_id="r_loop_1",
        business_name="VeloTech Systems",
        official_website="https://velotech.example/",
    )
    res = await engine.analyze(inp, fetcher=fetcher)
    crawl_sum = res.profile["evidence_coverage"]["crawl_summary"]
    assert fetcher.calls == 2
    assert crawl_sum["followup_passes_executed"] == 1
    assert crawl_sum["pages_fetched"] >= 2
    assert len(res.profile["pricing_structures"]) >= 1


def test_near_duplicate_syndication_collapses_independent_source_count() -> None:
    text_a = (
        "Global Marine Logistics operates container shipping routes across 45 ports "
        "with dedicated refrigerated cargo tracking and customs brokerage compliance."
    )
    # Near-duplicate syndicated wire copy with minor headline/punctuation change
    text_b = (
        "Global Marine Logistics operates container shipping routes across 45 ports "
        "with dedicated refrigerated cargo tracking and customs brokerage compliance today!"
    )
    s1 = EvidenceSection.create("t1", "r1", "s1", "d1", SourceOrigin.OFFICIAL_WEBSITE, text_a)
    s2 = EvidenceSection.create("t1", "r1", "s2", "d2", SourceOrigin.OFFICIAL_WEBSITE, text_b)
    r1 = RegisteredEvidence(s1, "Global Marine", "2026", "wire_a", "https://a.example/n1", "text", "2026-01-01T00:00:00Z")
    r2 = RegisteredEvidence(s2, "Global Marine", "2026", "wire_b", "https://b.example/n2", "text", "2026-01-01T00:00:00Z")
    c1 = build_claim(
        r1,
        subject_entity="Global Marine",
        predicate="product_offering",
        object_value="Shipping",
        start=0,
        end=len(text_a),
        agent_id="A06",
        extractor_version="v1",
        assertion_origin=AssertionOrigin.DOCUMENTED,
    )
    c2 = build_claim(
        r2,
        subject_entity="Global Marine",
        predicate="product_offering",
        object_value="Shipping",
        start=0,
        end=len(text_b),
        agent_id="A06",
        extractor_version="v1",
        assertion_origin=AssertionOrigin.DOCUMENTED,
    )
    assert count_independent_sources([c1, c2]) == 1


@pytest.mark.asyncio
async def test_cross_origin_redirect_never_deadlocks_single_slot_semaphore() -> None:
    """Regression test: cross-origin redirect fetching destination robots.txt must not deadlock semaphore."""
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nAllow: /\n")
        if request.url.host == "home.kn-deadlock.example":
            return httpx.Response(302, headers={"location": "https://www.kn-deadlock.example/en/"})
        return httpx.Response(
            200,
            text="<html><body><h1>KN Deadlock Regression</h1><p>Global logistics.</p></body></html>",
            headers={"content-type": "text/html"},
        )

    cfg = EngineConfig(
        offline_only=False,
        allow_live_acquisition=True,
        budget=ResourceBudget(max_pages=2, max_concurrent_fetches=1, request_timeout_seconds=3.0),
    )
    fetcher = RestrictedFetcher(
        cfg,
        ("kn-deadlock.example",),
        transport=httpx.MockTransport(handler),
        dns_resolver=lambda _host: ["93.184.216.34"],
    )
    res = await asyncio.wait_for(
        fetcher.crawl_authorized_site("https://home.kn-deadlock.example/"),
        timeout=3.0,
    )
    assert len(res.pages) == 1
    assert res.pages[0].final_url == "https://www.kn-deadlock.example/en/"


@pytest.mark.asyncio
async def test_a05_rejects_generic_non_billing_homographs_and_infers_b2b_model() -> None:
    """Generic words like intermodal interchange, flow metered, checkout, cookie display ads must not trigger revenue models."""
    engine = BusinessUnderstandingEngine(EngineConfig(offline_only=True))
    inp = BusinessInput(
        tenant_id="t_a05",
        run_id="r_a05_fp",
        business_name="NorthSea Industrial Services",
        official_website="https://northsea.example/",
        authorized_documents=(
            {
                "source_url": "https://northsea.example/about",
                "origin": "official_about",
                "content_type": "text/plain",
                "content": (
                    "NorthSea Industrial Services delivers testing, inspection and certification "
                    "for metered hydrocarbon pipelines and rail-to-port container interchange terminals. "
                    "Please checkout our cookie settings regarding display ads preferences."
                ),
            },
        ),
    )
    res = await engine.analyze(inp)
    prof = res.profile
    assert prof["revenue_models"] == ["unknown"]
    assert "professional_services_retainer" in prof["business_models"]
    assert "transaction_fee" not in prof["business_models"]
    assert "usage_based_api" not in prof["business_models"]
    assert "direct_ecommerce_sales" not in prof["business_models"]
    assert "advertising_supported" not in prof["business_models"]
