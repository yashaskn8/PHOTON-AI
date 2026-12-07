"""Aggressive adversarial & regression tests covering Section 4 enterprise failure modes."""

from __future__ import annotations

import httpx
import pytest
from tests.conftest import NativePostgresEnv

from photon.engine01.acquisition.fetcher import RestrictedFetcher
from photon.engine01.config import EngineConfig, ResourceBudget
from photon.engine01.contracts import BusinessInput, ClaimStatus, SourceOrigin
from photon.engine01.engine import BusinessUnderstandingEngine
from photon.engine01.extraction.extractor import extract_html_document
from photon.engine01.persistence.db import DatabasePool
from photon.engine01.persistence.store import PostgresStore

pytestmark = pytest.mark.security


async def test_corporate_ownership_divestment_and_third_party_ai_assurance() -> None:
    """Verify parent ownership, subsidiaries, divestments, and third-party AI assurance separation."""
    engine = BusinessUnderstandingEngine(EngineConfig(offline_only=True))
    biz = BusinessInput(
        tenant_id="adv_t1",
        run_id="adv_corp_1",
        business_name="Nordic Veritas Group",
        official_website="https://nordicveritas.example",
        authorized_documents=(
            {
                "source_url": "https://nordicveritas.example/about",
                "origin": "official_about",
                "content_type": "text/html",
                "content": """
                <html>
                  <head>
                    <script type="application/ld+json">
                      {"@context":"https://schema.org","@graph":[
                        {"@type":"Organization","name":"Nordic Veritas Group","parentOrganization":{"@type":"Organization","name":"Nordic Safety Foundation"}}
                      ]}
                    </script>
                  </head>
                  <body>
                    <main>
                      <h1>About Nordic Veritas Group</h1>
                      <p>Founded in 1864, Nordic Veritas Group is wholly owned by Nordic Safety Foundation.</p>
                      <p>In 2022 the group acquired SeaRoute Analytics to strengthen fleet management software.</p>
                      <p>In 2021 the group divested Legacy Inspection Corp to Private Equity Partners.</p>
                      <p>Contact our team for custom enterprise pricing and tailored proposals.</p>
                    </main>
                  </body>
                </html>
                """,
            },
            {
                "source_url": "https://nordicveritas.example/services/ai-assurance",
                "origin": "official_docs",
                "content_type": "text/html",
                "content": """
                <html><body><main>
                  <h2>AI Assurance Framework</h2>
                  <p>We deliver independent AI assurance and ISO/IEC 42001 certification for safety-critical maritime systems under IMO and IACS classification rules.</p>
                  <p>Our electronic certificates portal uses rule-based workflow automation.</p>
                  <p>Next-gen AI-powered marketing slogan with zero technical details.</p>
                </main></body></html>
                """,
            },
        ),
    )

    res = await engine.analyze(biz, retrieved_at="2026-12-08T00:00:00+00:00")
    prof = res.profile
    corp = prof["business_identity"]["corporate_structure"]
    assert "Nordic Safety Foundation" in corp["parent_organizations"]
    assert "SeaRoute Analytics" in corp["subsidiaries_and_acquisitions"]
    assert "Legacy Inspection Corp" in corp["divested_entities"]
    assert "Legacy Inspection Corp" not in corp["subsidiaries_and_acquisitions"]
    assert prof["business_identity"]["founded_year"] == "1864"
    assert prof["pricing_model"] == "undisclosed_custom_enterprise"
    assert len(prof["existing_ai_capabilities"]["third_party_ai_assurance_services"]) >= 1
    assert prof["existing_ai_capabilities"]["marketing_hype_rejected"] >= 1
    assert "IMO" in prof["data_readiness"]["regulatory_constraints"]
    assert "IACS" in prof["data_readiness"]["regulatory_constraints"]
    assert prof["knowledge_graph"]["integrity_valid"] is True
    assert all(c["verification_status"] != ClaimStatus.VERIFIED.value for c in prof["claims"])


def test_malformed_jsonld_historical_url_scope_and_dynamic_empty_shell() -> None:
    """Malformed JSON-LD must warn without crashing; dated news URLs inherit historical year."""
    hist_html = """
    <html><head>
      <script type="application/ld+json">{broken json</script>
      <time datetime="2021-06-15">June 15, 2021</time>
    </head><body><main><p>Announcement of 2021 reorganization.</p></main></body></html>
    """
    doc = extract_html_document(
        "t", "r", "https://corp.example/news/2021/reorg", SourceOrigin.OFFICIAL_WEBSITE, hist_html
    )
    assert "malformed_json_ld" in doc.warnings
    assert doc.inferred_validity_period == "2021"
    assert len(doc.sections) == 1

    # Dynamic JS-only SPA shell produces zero hallucinated sections
    spa_shell = "<html><body><div id='root'></div><script>window.__APP__=1;</script></body></html>"
    spa_doc = extract_html_document("t", "r", "https://spa.example/", SourceOrigin.OFFICIAL_WEBSITE, spa_shell)
    assert spa_doc.sections == ()


async def test_autonomous_multipage_crawl_respects_robots_budget_and_failures() -> None:
    """Crawl must honor robots.txt, max_pages cap, ignore locales/403/500, and block SSRF redirects."""
    pages_map = {
        "/robots.txt": (200, "text/plain", "User-agent: *\nDisallow: /secret\nSitemap: https://ent.example/sitemap.xml\n"),
        "/sitemap.xml": (
            200,
            "application/xml",
            "<urlset><url><loc>https://ent.example/about</loc></url><url><loc>https://ent.example/services</loc></url><url><loc>https://ent.example/fr/about</loc></url></urlset>",
        ),
        "/": (
            200,
            "text/html",
            "<html><body><main><h1>Enterprise</h1><a href='/secret/data'>Secret</a><a href='/broken'>Broken</a><a href='/ssrf'>SSRF</a><a href='/docs'>Docs</a></main></body></html>",
        ),
        "/about": (200, "text/html", "<html><body><main><p>Founded in 1900. Owned by Parent Trust.</p></main></body></html>"),
        "/services": (200, "text/html", "<html><body><main><p>Inspection and certification services.</p></main></body></html>"),
        "/docs": (200, "text/html", "<html><body><main><p>ISO 9001 technical rules.</p></main></body></html>"),
        "/broken": (500, "text/html", "Internal Server Error"),
        "/ssrf": (302, "text/html", ""),
    }

    def _handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == "/ssrf":
            return httpx.Response(302, headers={"Location": "http://169.254.169.254/latest/meta-data/"})
        status, ct, body = pages_map.get(req.url.path, (404, "text/html", "Not Found"))
        return httpx.Response(status, text=body, headers={"content-type": ct})

    cfg = EngineConfig(
        offline_only=False,
        allow_live_acquisition=True,
        budget=ResourceBudget(max_pages=3, max_concurrent_fetches=2),
    )
    fetcher = RestrictedFetcher(
        cfg,
        ("ent.example",),
        transport=httpx.MockTransport(_handler),
        dns_resolver=lambda _: ["93.184.216.34"],
    )
    crawl = await fetcher.crawl_authorized_site("https://ent.example/", max_pages=3)
    assert crawl.robots_loaded is True
    assert crawl.sitemap_urls_discovered == 2  # /fr/about filtered out as non-EN duplicate
    assert len(crawl.pages) == 3  # Strictly bounded by max_pages=3 (zero runaway!)
    fetched = {p.final_url for p in crawl.pages}
    assert "https://ent.example/secret/data" not in fetched
    assert "https://ent.example/fr/about" not in fetched


@pytest.mark.postgres
async def test_postgres_transaction_rollback_and_interrupted_run_recovery(
    native_postgres: NativePostgresEnv,
) -> None:
    """Verify rolled-back DB transactions leave zero partial state and cancelled runs halt cleanly."""
    async with DatabasePool(native_postgres.app_dsn, min_size=1, max_size=3) as pool:
        store = PostgresStore(pool)
        t_id, r_id = "adv_pg_t", "adv_pg_rollback"
        await store.create_run(BusinessInput(t_id, r_id, "Rollback Co"), {})
        await store.enqueue_task(t_id, r_id, "t1", "A01", priority=10)
        await store.enqueue_task(t_id, r_id, "t2", "A02", priority=20, depends_on=("t1",))

        # Force transaction rollback mid-flight
        with pytest.raises(RuntimeError, match="injected_failure"):
            async with pool.tenant_transaction(t_id) as conn:
                await conn.execute(
                    "INSERT INTO runtime.agent_tasks (tenant_id, run_id, task_id, agent_id) VALUES ($1, $2, 't_ghost', 'A03')",
                    t_id,
                    r_id,
                )
                raise RuntimeError("injected_failure")

        # Rolled-back task must NOT exist
        async with pool.tenant_transaction(t_id) as conn:
            ghost = await conn.fetchval(
                "SELECT count(*) FROM runtime.agent_tasks WHERE run_id = $1 AND task_id = 't_ghost'",
                r_id,
            )
            assert ghost == 0

        # Cancel interrupted run -> no further tasks can be claimed
        cancelled = await store.cancel_run(t_id, r_id, "operator_interrupt")
        assert cancelled == 2
        assert await store.claim_task(t_id, r_id, "worker-after-cancel", lease_seconds=30) is None


@pytest.mark.postgres
async def test_zero_evidence_unavailable_site_persists_insufficient_evidence(
    native_postgres: NativePostgresEnv,
) -> None:
    """Regression test (caught live on Kuehne+Nagel timeout): 0-section runs must persist cleanly."""
    async with DatabasePool(native_postgres.app_dsn, min_size=1, max_size=2) as pool:
        engine = BusinessUnderstandingEngine(EngineConfig(offline_only=True), db_pool=pool)
        biz = BusinessInput(
            tenant_id="adv_pg_zero",
            run_id="adv_zero_evidence_1",
            business_name="Unreachable Logistics Corp",
            official_website="https://unreachable.example/",
        )
        res = await engine.analyze(biz)
        assert res.failed_tasks == ()
        assert res.profile["verification_status"] == "insufficient_evidence"
        async with pool.tenant_transaction("adv_pg_zero") as conn:
            status = await conn.fetchval(
                "SELECT overall_status FROM verification.verification_results WHERE run_id = 'adv_zero_evidence_1'"
            )
            assert status == "insufficient_evidence"
