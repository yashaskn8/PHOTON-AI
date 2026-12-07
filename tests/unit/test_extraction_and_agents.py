"""Unit tests for structure-preserving extraction and specialized production agents A01-A14."""

from __future__ import annotations

from pathlib import Path

from photon.engine01.agents import EXPECTED_AGENT_IDS, create_all_agents
from photon.engine01.config import EngineConfig
from photon.engine01.contracts import BusinessInput, ClaimStatus, RegisteredEvidence, SourceOrigin
from photon.engine01.evidence.registry import EvidenceManifest
from photon.engine01.extraction.extractor import extract_html_document
from photon.engine01.runtime.base_agent import AgentContext


def test_html_extractor_preserves_tables_cards_jsonld_and_deduplicates() -> None:
    html = """
    <html>
      <head>
        <title>Northstar Cloud — Pricing</title>
        <meta name="description" content="Enterprise DevOps platform" />
        <script type="application/ld+json">
          {"@type": "SoftwareApplication", "name": "Northstar Cloud", "datePublished": "2026-03-01"}
        </script>
      </head>
      <body>
        <h1>Pricing Plans</h1>
        <table>
          <thead><tr><th>Plan</th><th>Price</th></tr></thead>
          <tbody>
            <tr><td>Starter</td><td>$49/month</td></tr>
            <tr><td>Growth</td><td>$199/month</td></tr>
          </tbody>
        </table>
        <div class="pricing-card">Enterprise tier: USD 999 per year.</div>
        <p>Repeated footer banner notice.</p>
        <p>Repeated footer banner notice.</p>
      </body>
    </html>
    """
    doc = extract_html_document("t1", "r1", "https://northstar.example/pricing", SourceOrigin.OFFICIAL_PRICING, html)
    assert doc.title == "Northstar Cloud — Pricing"
    assert doc.published_at == "2026-03-01"
    assert len(doc.json_ld) == 1
    assert doc.duplicate_sections_dropped == 1
    sec_types = {s.section_type for s in doc.sections}
    assert {"json_ld", "heading", "table_row", "card", "narrative"}.issubset(sec_types)
    assert any("Starter" in s.text and "$49/month" in s.text for s in doc.sections)


def test_all_14_agents_registered_and_handle_edge_cases() -> None:
    agents = create_all_agents(Path("resources"))
    assert tuple(sorted(agents)) == EXPECTED_AGENT_IDS

    biz = BusinessInput(
        tenant_id="t1",
        run_id="r_edge",
        business_name="LedgerSafe Inc.",
        official_website="https://ledgersafe.example",
        objectives=("Reduce manual invoice reconciliation time by 40% in 2026",),
    )
    html_docs = [
        (
            "https://ledgersafe.example/docs",
            SourceOrigin.OFFICIAL_DOCS,
            "<p>LedgerSafe Inc. does not use AI or machine learning models. We use a rule-based workflow engine and scheduled cron invoicing.</p>"
            "<p>Offline access is not supported. Data formats: JSON, CSV, PostgreSQL. Privacy: SOC 2 Type II and GDPR.</p>",
        ),
        (
            "https://ledgersafe.example/marketing",
            SourceOrigin.VENDOR_MARKETING,
            "<p>Trusted by 50,000+ companies! Next-gen AI-powered accounting magic!</p>",
        ),
        (
            "https://ledgersafe.example/pricing",
            SourceOrigin.OFFICIAL_PRICING,
            "<p>Starter plan: USD 49 per month. Offer expired.</p>"
            "<p>Standard plan: USD 79 per month.</p>",
        ),
    ]
    records: list[RegisteredEvidence] = []
    for url, origin, body in html_docs:
        doc = extract_html_document("t1", "r_edge", url, origin, body)
        for s in doc.sections:
            records.append(
                RegisteredEvidence(
                    section=s,
                    subject="LedgerSafe Inc.",
                    validity_period="2026",
                    source_family="ledgersafe",
                    source_url=url,
                    source_type="html",
                    retrieved_at="2026-12-07T00:00:00+00:00",
                )
            )

    manifest = EvidenceManifest.register("t1", "r_edge", records)
    ctx = AgentContext(
        business_input=biz,
        config=EngineConfig(),
        registered_evidence=manifest.records,
        manifest_sha256=manifest.manifest_sha256,
    )

    # A09: detects negative AI statement, deterministic automation, rejects marketing hype
    em_a09 = agents["A09"].run_lifecycle(ctx)
    preds_a09 = {c.predicate: c.object_value for c in em_a09.claims}
    assert preds_a09.get("ai_capability_stance") == "none_documented"
    assert "ai_capability" not in preds_a09
    assert em_a09.metadata["marketing_ai_hype_rejected"] >= 1

    # A06: ignores expired price ($49) and keeps active price ($79) + negative offline access
    em_a06 = agents["A06"].run_lifecycle(ctx)
    prices = [c for c in em_a06.claims if c.predicate == "advertised_price"]
    assert len(prices) == 1
    assert prices[0].object_value == "79"
    offline = [c for c in em_a06.claims if c.predicate == "documented_offline_access"]
    assert len(offline) == 1 and offline[0].object_value is False

    # A07: ignores marketing logo wall as customer stats
    em_a07 = agents["A07"].run_lifecycle(ctx)
    assert em_a07.metadata["marketing_logo_sections_ignored_as_stats"] >= 1
    assert em_a07.metadata["documented_customer_count"] == 0

    # A11: records formats & privacy while explicitly keeping unknown readiness dimensions
    em_a11 = agents["A11"].run_lifecycle(ctx)
    assert "data_volume" in em_a11.metadata["unknown_readiness_dimensions"]
    assert all(c.verification_status != ClaimStatus.VERIFIED for c in em_a11.claims)
