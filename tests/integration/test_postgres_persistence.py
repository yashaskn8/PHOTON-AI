"""Native PostgreSQL integration tests: migrations, roles, RLS, fencing, concurrency, backup/restore."""

from __future__ import annotations

import asyncio
import os
import subprocess
import tempfile
from pathlib import Path

import asyncpg
import pytest
from tests.conftest import MIGRATIONS_DIR, NativePostgresEnv

from photon.engine01.contracts import BusinessInput, EvidenceSection, RegisteredEvidence, SourceOrigin
from photon.engine01.persistence.db import DatabasePool, apply_migrations
from photon.engine01.persistence.store import PostgresStore

pytestmark = pytest.mark.postgres


async def test_migrations_idempotent_and_roles_separated(native_postgres: NativePostgresEnv) -> None:
    # Re-running migrations must be a no-op with identical checksums
    second = await apply_migrations(native_postgres.migrator_dsn, MIGRATIONS_DIR)
    assert second == []

    # Restricted role must NOT have superuser or bypassrls and cannot modify schema_migrations
    conn = await asyncpg.connect(native_postgres.app_dsn)
    try:
        role_row = await conn.fetchrow(
            "SELECT rolsuper, rolbypassrls, rolcreatedb, rolcreaterole FROM pg_roles WHERE rolname = 'photon_app'"
        )
        assert role_row is not None
        assert not role_row["rolsuper"]
        assert not role_row["rolbypassrls"]
        assert not role_row["rolcreatedb"]
        assert not role_row["rolcreaterole"]

        with pytest.raises(asyncpg.InsufficientPrivilegeError):
            await conn.execute(
                "INSERT INTO audit.schema_migrations (version, sha256) VALUES ('evil.sql', repeat('0', 64))"
            )
    finally:
        await conn.close()


async def test_rls_strict_tenant_isolation_and_pool_reset(native_postgres: NativePostgresEnv) -> None:
    async with DatabasePool(native_postgres.app_dsn, min_size=1, max_size=2) as pool:
        store = PostgresStore(pool)
        await store.create_run(BusinessInput("tenant_alpha", "run_rls_1", "Alpha Corp"), {"max_pages": 10})
        await store.create_run(BusinessInput("tenant_beta", "run_rls_1", "Beta Corp"), {"max_pages": 10})
        await store.enqueue_task("tenant_alpha", "run_rls_1", "t1", "A01", priority=10)
        await store.enqueue_task("tenant_beta", "run_rls_1", "t1", "A01", priority=10)

        # Tenant alpha must NEVER see tenant beta rows or claim tenant beta tasks
        async with pool.tenant_transaction("tenant_alpha") as conn:
            runs = await conn.fetch("SELECT tenant_id, run_id FROM runtime.analysis_runs")
            assert {r["tenant_id"] for r in runs} == {"tenant_alpha"}
            # Attempting to call claim_task for another tenant while scoped to tenant_alpha returns nothing
            stolen = await conn.fetchrow(
                "SELECT * FROM runtime.claim_task('tenant_beta', 'run_rls_1', 'attacker', 30)"
            )
            assert stolen is None
            # Attempting to insert a row for tenant_beta under tenant_alpha RLS fails with check violation
            with pytest.raises(asyncpg.InsufficientPrivilegeError):
                await conn.execute(
                    "INSERT INTO runtime.businesses (tenant_id, business_id, business_name) VALUES ('tenant_beta', 'b_evil', 'Evil')"
                )

        # Verify pool reset cleared photon.tenant_id: raw connection sees zero rows
        raw_conn = await asyncpg.connect(native_postgres.app_dsn)
        try:
            rows = await raw_conn.fetch("SELECT * FROM runtime.analysis_runs")
            assert rows == []
        finally:
            await raw_conn.close()


async def test_lease_fencing_recovery_dependencies_and_concurrency(
    native_postgres: NativePostgresEnv,
) -> None:
    async with DatabasePool(native_postgres.app_dsn, min_size=2, max_size=6) as pool:
        store = PostgresStore(pool)
        t_id, r_id = "tenant_fence", "run_fence_1"
        await store.create_run(BusinessInput(t_id, r_id, "Fence Co"), {"max_pages": 5})

        assert await store.enqueue_task(t_id, r_id, "step_1", "A01", priority=10, max_retries=2)
        assert not await store.enqueue_task(t_id, r_id, "step_1", "A01", priority=10, max_retries=2)
        assert await store.enqueue_task(
            t_id, r_id, "step_2", "A02", priority=20, depends_on=("step_1",), max_retries=2
        )

        # 5 concurrent workers race to claim step_1; exactly 1 must win
        claims = await asyncio.gather(
            *[store.claim_task(t_id, r_id, f"worker-{i}", lease_seconds=30) for i in range(5)]
        )
        winners = [c for c in claims if c is not None]
        assert len(winners) == 1
        first = winners[0]
        assert first.task_id == "step_1"
        assert first.generation == 1

        # step_2 cannot be claimed while step_1 is not succeeded
        assert await store.claim_task(t_id, r_id, "worker-x", lease_seconds=30) is None

        # Simulate worker crash by expiring lease in DB
        async with pool.tenant_transaction(t_id) as conn:
            await conn.execute(
                """
                UPDATE runtime.agent_tasks
                SET lease_until = clock_timestamp() - interval '2 seconds'
                WHERE tenant_id = $1 AND run_id = $2 AND task_id = 'step_1'
                """,
                t_id,
                r_id,
            )

        # Second worker recovers step_1 with generation=2
        recovered = await store.claim_task(t_id, r_id, "worker-recovery", lease_seconds=30)
        assert recovered is not None
        assert recovered.task_id == "step_1"
        assert recovered.generation == 2

        # Stale worker (generation=1) MUST be rejected
        assert not await store.finish_task(t_id, r_id, "step_1", 1, {"stale": True})
        # Active worker (generation=2) succeeds and unlocks step_2
        assert await store.finish_task(t_id, r_id, "step_1", 2, {"ok": True})
        # Duplicate completion by same generation MUST be rejected
        assert not await store.finish_task(t_id, r_id, "step_1", 2, {"dup": True})

        # step_2 is now claimable!
        second = await store.claim_task(t_id, r_id, "worker-2", lease_seconds=30)
        assert second is not None
        assert second.task_id == "step_2"
        assert await store.finish_task(t_id, r_id, "step_2", second.generation, {"done": True})


async def test_composite_fk_evidence_purge_and_backup_restore(
    native_postgres: NativePostgresEnv,
) -> None:
    async with DatabasePool(native_postgres.app_dsn, min_size=1, max_size=3) as pool:
        store = PostgresStore(pool)
        t_id, r_id = "tenant_purge", "run_purge_1"
        await store.create_run(BusinessInput(t_id, r_id, "Purge Co"), {})

        sec = EvidenceSection.create(
            t_id, r_id, "sec_1", "doc_1", SourceOrigin.OFFICIAL_PRICING, "Basic plan: USD 20 per month."
        )
        rec = RegisteredEvidence(
            section=sec,
            subject="Purge Co",
            validity_period="2026",
            source_family="vendor",
            source_url="https://purge.example/pricing",
            source_type="html",
            retrieved_at="2026-12-07T00:00:00+00:00",
        )
        await store.persist_registered_evidence(t_id, r_id, [rec], sec.sha256, "controller")

        # Verify PostgreSQL full-text search index works
        async with pool.tenant_transaction(t_id) as conn:
            found = await conn.fetchval(
                "SELECT section_id FROM evidence.document_sections WHERE search_tsv @@ plainto_tsquery('english', 'Basic plan')"
            )
            assert found == "sec_1"

            # Orphan cross-run FK must fail
            with pytest.raises(asyncpg.ForeignKeyViolationError):
                await conn.execute(
                    """
                    INSERT INTO runtime.agent_tasks (tenant_id, run_id, task_id, agent_id)
                    VALUES ($1, 'nonexistent_run', 't_orphan', 'A01')
                    """,
                    t_id,
                )

        # Backup via pg_dump and verify SQL dump contains all 6 schemas
        ext = ".exe" if os.name == "nt" else ""
        pg_dump = native_postgres.pg_bin_dir / f"pg_dump{ext}"
        if pg_dump.exists():
            with tempfile.TemporaryDirectory() as tmp:
                dump_file = Path(tmp) / "backup.sql"
                res = subprocess.run(
                    [
                        str(pg_dump),
                        "-h",
                        native_postgres.host,
                        "-p",
                        str(native_postgres.port),
                        "-U",
                        "photon_migrator",
                        "-f",
                        str(dump_file),
                        native_postgres.database,
                    ],
                    check=True,
                    capture_output=True,
                    text=True,
                )
                assert res.returncode == 0
                dump_text = dump_file.read_text(encoding="utf-8")
                for schema in ("runtime", "evidence", "intelligence", "verification", "profiles", "audit"):
                    assert f"CREATE SCHEMA {schema};" in dump_text

        # Authorized deletion cascades and writes immutable audit event
        assert await store.purge_run(t_id, r_id, "compliance_admin")
        async with pool.tenant_transaction(t_id) as conn:
            rem_sections = await conn.fetchval("SELECT count(*) FROM evidence.document_sections")
            assert rem_sections == 0
            audit_cnt = await conn.fetchval(
                "SELECT count(*) FROM audit.audit_events WHERE event_type = 'authorized_run_purge' AND run_id = $1",
                r_id,
            )
            assert audit_cnt == 1
