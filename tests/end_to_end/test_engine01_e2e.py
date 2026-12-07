"""End-to-end tests: full 14-agent DAG, permutation invariance, CLI, and live native PostgreSQL."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from tests.conftest import NativePostgresEnv

from photon.engine01.agents import EXPECTED_AGENT_IDS
from photon.engine01.cli import main as cli_main
from photon.engine01.config import EngineConfig
from photon.engine01.contracts import BusinessInput, canonical_json
from photon.engine01.engine import BusinessUnderstandingEngine
from photon.engine01.persistence.db import DatabasePool


def _sample_business_input(tenant: str = "tenant_e2e", run: str = "run_e2e_1") -> BusinessInput:
    return BusinessInput(
        tenant_id=tenant,
        run_id=run,
        business_name="Meridian PayTech Inc.",
        official_website="https://meridianpay.example",
        authorized_domains=("meridianpay.example",),
        description=(
            "Meridian PayTech Inc. is a payment processing gateway and merchant acquiring platform "
            "offering ACH transfers, PCI-DSS tokenization, and instant card settlement."
        ),
        objectives=("Expand European SEPA instant settlement coverage by Q4 2026",),
        authorized_documents=(
            {
                "source_url": "https://meridianpay.example/pricing",
                "origin": "official_pricing",
                "content_type": "text/html",
                "validity_period": "2026",
                "source_family": "meridian_official",
                "content": """
                <html><body>
                  <h1>Meridian Pricing</h1>
                  <p>Product: Meridian Gateway. Standard plan: USD 99 per month.</p>
                  <p>Transaction fee: 2.9% + $0.30 per transaction for all card acquiring volumes.</p>
                </body></html>
                """,
            },
            {
                "source_url": "https://meridianpay.example/docs",
                "origin": "official_docs",
                "content_type": "text/html",
                "validity_period": "2026",
                "source_family": "meridian_official",
                "content": """
                <html><body>
                  <h2>Technical Documentation</h2>
                  <p>Feature: Real-time fraud scoring using gradient boosted classification model on card telemetry.</p>
                  <p>Feature: Automated webhooks and rule-based routing for settlement reconciliation.</p>
                  <p>Data formats: JSON and CSV exports via REST API and PostgreSQL connectors. PCI-DSS and SOC 2 Type II compliant.</p>
                  <p>Offline access is not supported.</p>
                </body></html>
                """,
            },
            {
                "source_url": "https://meridianpay.example/customers",
                "origin": "official_customers",
                "content_type": "text/html",
                "validity_period": "2026",
                "source_family": "meridian_customers",
                "content": """
                <html><body>
                  <p>Built for e-commerce merchants and enterprise finance teams.</p>
                  <p>Case Study: Harbor Goods Co uses Meridian Gateway to automate multi-currency payouts.</p>
                  <p>Pain Point: Manual reconciliation spreadsheets caused high chargeback losses before migration.</p>
                  <p>Workflow: Automated daily settlement reconciliation into ERP ledgers.</p>
                </body></html>
                """,
            },
        ),
    )


async def test_e2e_14_agents_and_permutation_invariance() -> None:
    engine = BusinessUnderstandingEngine(EngineConfig(offline_only=True))
    biz = _sample_business_input()

    pinned_ts = "2026-12-07T00:00:00+00:00"
    res_default = await engine.analyze(biz, retrieved_at=pinned_ts)
    assert tuple(res_default.profile["agent_execution_summary"]["agents_executed"]) == EXPECTED_AGENT_IDS
    assert res_default.failed_tasks == ()
    assert res_default.profile["industry"]["primary"]["code"] == "fintech"
    assert "transaction_fee" in res_default.profile["business_models"]
    assert res_default.profile["knowledge_graph"]["integrity_valid"] is True
    assert res_default.profile["knowledge_graph"]["entity_count"] >= 5
    assert res_default.profile["knowledge_graph"]["relationship_count"] >= 5
    assert res_default.profile["verification_status"] == "not_independently_verified"

    # Re-run with reversed parallel agent priority order: profile MUST be 100% canonically identical!
    reversed_order = ["t_a11", "t_a10", "t_a09", "t_a08", "t_a07", "t_a06", "t_a05", "t_a04"]
    res_perm = await engine.analyze(biz, task_order_override=reversed_order, retrieved_at=pinned_ts)
    assert res_default.executed_order != res_perm.executed_order
    # Compare semantic profile (excluding executed_order, which isn't in profile)
    assert canonical_json(res_default.profile) == canonical_json(res_perm.profile)
    assert res_default.profile_sha256 == res_perm.profile_sha256


@pytest.mark.postgres
async def test_e2e_with_native_postgresql_persistence(native_postgres: NativePostgresEnv) -> None:
    async with DatabasePool(native_postgres.app_dsn, min_size=1, max_size=4) as pool:
        engine = BusinessUnderstandingEngine(EngineConfig(offline_only=True), db_pool=pool)
        biz = _sample_business_input(tenant="tenant_pg_e2e", run="run_pg_e2e_1")
        res = await engine.analyze(biz)
        assert res.failed_tasks == ()

        async with pool.tenant_transaction("tenant_pg_e2e") as conn:
            run_state = await conn.fetchval(
                "SELECT state FROM runtime.analysis_runs WHERE run_id = 'run_pg_e2e_1'"
            )
            assert run_state == "completed"
            succeeded_tasks = await conn.fetchval(
                "SELECT count(*) FROM runtime.agent_tasks WHERE run_id = 'run_pg_e2e_1' AND state = 'succeeded'"
            )
            assert succeeded_tasks == 14
            event_count = await conn.fetchval(
                "SELECT count(*) FROM runtime.agent_execution_events WHERE run_id = 'run_pg_e2e_1'"
            )
            assert event_count is not None and event_count >= 14 * 7  # 7 phases per agent
            claim_count = await conn.fetchval(
                "SELECT count(*) FROM intelligence.candidate_claims WHERE run_id = 'run_pg_e2e_1'"
            )
            assert claim_count == len(res.profile["claims"])
            kg_edges = await conn.fetchval(
                "SELECT count(*) FROM intelligence.kg_relationships WHERE run_id = 'run_pg_e2e_1'"
            )
            assert kg_edges == res.profile["knowledge_graph"]["relationship_count"]
            stored_sha = await conn.fetchval(
                "SELECT profile_sha256 FROM profiles.business_profiles WHERE run_id = 'run_pg_e2e_1' AND profile_version = 1"
            )
            assert stored_sha == res.profile_sha256


def test_cli_verify_compliance_and_analyze(tmp_path: Path) -> None:
    assert cli_main(["verify-compliance"]) == 0

    in_file = tmp_path / "biz.json"
    out_file = tmp_path / "profile.json"
    in_file.write_text(
        json.dumps(
            {
                "tenant_id": "t_cli",
                "run_id": "r_cli",
                "business_name": "Meridian PayTech Inc.",
                "official_website": "https://meridianpay.example",
                "description": "Payment processing gateway with ACH transfers and card settlement.",
                "objectives": ["Expand SEPA coverage in 2026"],
            }
        ),
        encoding="utf-8",
    )
    assert cli_main(["analyze", "--input", str(in_file), "--output", str(out_file)]) == 0
    profile = json.loads(out_file.read_text(encoding="utf-8"))
    assert profile["industry"]["primary"]["code"] == "fintech"
    assert profile["verification_status"] == "not_independently_verified"
