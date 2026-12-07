"""Relational persistence operations for Engine 01 across all 6 schemas."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from photon.engine01.contracts import (
    AgentAction,
    BusinessInput,
    Contradiction,
    EvidenceClaim,
    KGEntity,
    KGRelationship,
    RegisteredEvidence,
    canonical_json,
    sha256_text,
    stable_id,
)
from photon.engine01.persistence.db import DatabasePool


@dataclass(frozen=True)
class ClaimedTask:
    tenant_id: str
    run_id: str
    task_id: str
    agent_id: str
    priority: int
    generation: int
    attempt_count: int
    max_retries: int
    payload: dict[str, Any]


class PostgresStore:
    """Tenant-isolated PostgreSQL repository for Engine 01 state."""

    def __init__(self, pool: DatabasePool) -> None:
        self._pool = pool

    async def create_run(
        self,
        business_input: BusinessInput,
        budget: dict[str, Any],
    ) -> str:
        business_input.validate()
        business_id = stable_id("biz", business_input.tenant_id, business_input.business_name.lower())
        input_digest = sha256_text(
            canonical_json(
                {
                    "business_name": business_input.business_name,
                    "official_website": business_input.official_website,
                    "description": business_input.description,
                    "objectives": list(business_input.objectives),
                    "authorized_domains": list(business_input.authorized_domains),
                    "authorized_subsidiary_domains": list(
                        business_input.authorized_subsidiary_domains
                    ),
                }
            )
        )
        all_auth_domains = sorted(
            set(business_input.authorized_domains)
            | set(business_input.authorized_subsidiary_domains)
        )
        async with self._pool.tenant_transaction(business_input.tenant_id) as conn:
            await conn.execute(
                """
                INSERT INTO runtime.businesses
                    (tenant_id, business_id, business_name, official_website, authorized_domains)
                VALUES ($1, $2, $3, $4, $5)
                ON CONFLICT (tenant_id, business_id) DO UPDATE
                SET official_website = COALESCE(
                    EXCLUDED.official_website, runtime.businesses.official_website
                )
                """,
                business_input.tenant_id,
                business_id,
                business_input.business_name,
                business_input.official_website,
                all_auth_domains,
            )
            await conn.execute(
                """
                INSERT INTO runtime.analysis_runs (tenant_id, run_id, business_id, state, budget, input_digest)
                VALUES ($1, $2, $3, 'running', $4::jsonb, $5)
                ON CONFLICT (tenant_id, run_id) DO NOTHING
                """,
                business_input.tenant_id,
                business_input.run_id,
                business_id,
                canonical_json(budget),
                input_digest,
            )
        return business_id

    async def enqueue_task(
        self,
        tenant_id: str,
        run_id: str,
        task_id: str,
        agent_id: str,
        *,
        priority: int = 50,
        depends_on: tuple[str, ...] = (),
        max_retries: int = 2,
        payload: dict[str, Any] | None = None,
    ) -> bool:
        initial_state = "pending" if depends_on else "ready"
        async with self._pool.tenant_transaction(tenant_id) as conn:
            status = await conn.execute(
                """
                INSERT INTO runtime.agent_tasks
                    (tenant_id, run_id, task_id, agent_id, priority, depends_on, state, max_retries, payload)
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9::jsonb)
                ON CONFLICT (tenant_id, run_id, task_id) DO NOTHING
                """,
                tenant_id,
                run_id,
                task_id,
                agent_id,
                priority,
                list(depends_on),
                initial_state,
                max_retries,
                canonical_json(payload or {}),
            )
            return status.endswith("1")

    async def claim_task(
        self,
        tenant_id: str,
        run_id: str,
        worker_id: str,
        lease_seconds: int = 30,
    ) -> ClaimedTask | None:
        async with self._pool.tenant_transaction(tenant_id) as conn:
            row = await conn.fetchrow(
                "SELECT * FROM runtime.claim_task($1, $2, $3, $4)",
                tenant_id,
                run_id,
                worker_id,
                lease_seconds,
            )
            if row is None:
                return None
            raw_payload = row["payload"]
            payload = json.loads(raw_payload) if isinstance(raw_payload, str) else dict(raw_payload)
            return ClaimedTask(
                tenant_id=row["tenant_id"],
                run_id=row["run_id"],
                task_id=row["task_id"],
                agent_id=row["agent_id"],
                priority=row["priority"],
                generation=row["generation"],
                attempt_count=row["attempt_count"],
                max_retries=row["max_retries"],
                payload=payload,
            )

    async def finish_task(
        self,
        tenant_id: str,
        run_id: str,
        task_id: str,
        generation: int,
        result: dict[str, Any],
    ) -> bool:
        async with self._pool.tenant_transaction(tenant_id) as conn:
            ok = await conn.fetchval(
                "SELECT runtime.finish_task($1, $2, $3, $4, $5::jsonb)",
                tenant_id,
                run_id,
                task_id,
                generation,
                canonical_json(result),
            )
            return bool(ok)

    async def fail_task(
        self,
        tenant_id: str,
        run_id: str,
        task_id: str,
        generation: int,
        error: str,
    ) -> bool:
        async with self._pool.tenant_transaction(tenant_id) as conn:
            ok = await conn.fetchval(
                "SELECT runtime.fail_task($1, $2, $3, $4, $5)",
                tenant_id,
                run_id,
                task_id,
                generation,
                error,
            )
            return bool(ok)

    async def cancel_run(self, tenant_id: str, run_id: str, reason: str) -> int:
        async with self._pool.tenant_transaction(tenant_id) as conn:
            count = await conn.fetchval(
                "SELECT runtime.cancel_run($1, $2, $3)",
                tenant_id,
                run_id,
                reason,
            )
            return int(count or 0)

    async def record_agent_event(
        self,
        tenant_id: str,
        run_id: str,
        task_id: str,
        phase: str,
        action: AgentAction,
    ) -> None:
        async with self._pool.tenant_transaction(tenant_id) as conn:
            await conn.execute(
                """
                INSERT INTO runtime.agent_execution_events
                    (tenant_id, run_id, task_id, agent_id, phase, action_type, reason, payload)
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8::jsonb)
                """,
                tenant_id,
                run_id,
                task_id,
                action.agent_id,
                phase,
                action.action_type.value,
                action.reason,
                canonical_json(action.payload),
            )

    async def persist_registered_evidence(
        self,
        tenant_id: str,
        run_id: str,
        records: list[RegisteredEvidence],
        manifest_sha256: str,
        registered_by: str,
    ) -> None:
        source_rows: list[tuple[Any, ...]] = []
        doc_rows: list[tuple[Any, ...]] = []
        snap_rows: list[tuple[Any, ...]] = []
        sec_rows: list[tuple[Any, ...]] = []
        for rec in records:
            rec.check()
            s = rec.section
            source_id = stable_id("src", rec.source_url, rec.source_family)
            snapshot_id = stable_id("snap", s.document_id, s.sha256)
            source_rows.append(
                (
                    tenant_id,
                    run_id,
                    source_id,
                    rec.source_url,
                    rec.source_type,
                    rec.source_family,
                    s.origin.value,
                    "high" if s.origin.value.startswith("official_") else "medium",
                )
            )
            doc_rows.append((tenant_id, run_id, s.document_id, source_id))
            snap_rows.append(
                (
                    tenant_id,
                    run_id,
                    snapshot_id,
                    s.document_id,
                    s.raw_document_sha256 or s.sha256,
                    len(s.text.encode("utf-8")),
                    s.text,
                )
            )
            sec_rows.append(
                (
                    tenant_id,
                    run_id,
                    s.section_id,
                    s.document_id,
                    s.origin.value,
                    s.section_type,
                    list(s.heading_path),
                    s.text,
                    s.sha256,
                    rec.subject,
                    rec.validity_period,
                    rec.source_family,
                    rec.source_url,
                )
            )

        async with self._pool.tenant_transaction(tenant_id) as conn:
            if source_rows:
                await conn.executemany(
                    """
                    INSERT INTO evidence.sources
                        (tenant_id, run_id, source_id, source_url, source_type, source_family, origin, reliability)
                    VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
                    ON CONFLICT (tenant_id, run_id, source_id) DO NOTHING
                    """,
                    source_rows,
                )
                await conn.executemany(
                    """
                    INSERT INTO evidence.documents
                        (tenant_id, run_id, document_id, source_id, content_type)
                    VALUES ($1, $2, $3, $4, 'text/plain')
                    ON CONFLICT (tenant_id, run_id, document_id) DO NOTHING
                    """,
                    doc_rows,
                )
                await conn.executemany(
                    """
                    INSERT INTO evidence.evidence_snapshots
                        (tenant_id, run_id, snapshot_id, document_id, raw_sha256, byte_length, raw_content)
                    VALUES ($1, $2, $3, $4, $5, $6, $7)
                    ON CONFLICT (tenant_id, run_id, snapshot_id) DO NOTHING
                    """,
                    snap_rows,
                )
                await conn.executemany(
                    """
                    INSERT INTO evidence.document_sections
                        (tenant_id, run_id, section_id, document_id, origin, section_type,
                         heading_path, body, sha256, subject, validity_period, source_family, source_url)
                    VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13)
                    ON CONFLICT (tenant_id, run_id, section_id) DO NOTHING
                    """,
                    sec_rows,
                )

            await conn.execute(
                """
                INSERT INTO evidence.evidence_manifests
                    (tenant_id, run_id, manifest_sha256, section_count, registered_by)
                VALUES ($1, $2, $3, $4, $5)
                ON CONFLICT (tenant_id, run_id, manifest_sha256) DO NOTHING
                """,
                tenant_id,
                run_id,
                manifest_sha256,
                len(records),
                registered_by,
            )

    async def persist_results(
        self,
        tenant_id: str,
        run_id: str,
        business_id: str,
        manifest_sha256: str,
        claims: list[EvidenceClaim],
        contradictions: list[Contradiction],
        entities: list[KGEntity],
        relationships: list[KGRelationship],
        profile: dict[str, Any],
        overall_verification: str,
        unknown_fields: list[str],
        downgraded_count: int,
    ) -> str:
        profile_json = canonical_json(profile)
        profile_sha = sha256_text(profile_json)
        anchor_rows: list[tuple[Any, ...]] = []
        claim_rows: list[tuple[Any, ...]] = []
        link_rows: list[tuple[Any, ...]] = []
        for c in claims:
            anchor_id = stable_id(
                "anc", c.anchor.section_id, c.anchor.start_offset, c.anchor.end_offset
            )
            anchor_rows.append(
                (
                    tenant_id,
                    run_id,
                    anchor_id,
                    c.anchor.section_id,
                    c.anchor.section_sha256,
                    c.anchor.start_offset,
                    c.anchor.end_offset,
                    c.anchor.quote,
                )
            )
            claim_rows.append(
                (
                    tenant_id,
                    run_id,
                    c.claim_id,
                    c.subject_entity,
                    c.predicate,
                    canonical_json(c.object_value),
                    canonical_json(c.scope.to_dict()),
                    c.units,
                    c.currency,
                    c.validity_period,
                    c.assertion_origin.value,
                    c.source_url,
                    c.supporting_quote,
                    c.snapshot_id,
                    c.document_hash,
                    c.source_type,
                    c.source_family,
                    c.source_reliability.value,
                    c.calibrated_confidence,
                    c.verification_status.value,
                    c.extractor_version,
                    c.inference_rule_id,
                    c.agent_id or "A12",
                    c.functional_verified,
                )
            )
            link_rows.append((tenant_id, run_id, c.claim_id, anchor_id))

        entity_rows = [
            (tenant_id, run_id, e.entity_id, e.entity_type, e.canonical_name, canonical_json(e.attributes))
            for e in entities
        ]
        alias_rows = [
            (tenant_id, run_id, e.entity_id, alias)
            for e in entities
            for alias in e.aliases
        ]
        rel_rows = [
            (
                tenant_id,
                run_id,
                rel.relationship_id,
                rel.source_entity_id,
                rel.relation_type,
                rel.target_entity_id,
                list(rel.evidence_claim_ids),
                rel.validity_period,
                rel.conflicting,
            )
            for rel in relationships
        ]
        ctr_rows = [
            (
                tenant_id,
                run_id,
                ctr.contradiction_id,
                ctr.subject_entity,
                ctr.predicate,
                canonical_json(ctr.scope),
                ctr.validity_period,
                list(ctr.claim_ids),
                ctr.reason,
            )
            for ctr in contradictions
        ]

        async with self._pool.tenant_transaction(tenant_id) as conn:
            if anchor_rows:
                await conn.executemany(
                    """
                    INSERT INTO evidence.evidence_anchors
                        (tenant_id, run_id, anchor_id, section_id, section_sha256, start_offset, end_offset, quote)
                    VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
                    ON CONFLICT (tenant_id, run_id, anchor_id) DO NOTHING
                    """,
                    anchor_rows,
                )
                await conn.executemany(
                    """
                    INSERT INTO intelligence.candidate_claims
                        (tenant_id, run_id, claim_id, subject_entity, predicate, object_value, scope,
                         units, currency, validity_period, assertion_origin, source_url, supporting_quote,
                         snapshot_id, document_hash, source_type, source_family, source_reliability,
                         calibrated_confidence, verification_status, extractor_version, inference_rule_id,
                         agent_id, functional_verified)
                    VALUES (
                        $1,$2,$3,$4,$5,$6::jsonb,$7::jsonb,$8,$9,$10,$11,$12,
                        $13,$14,$15,$16,$17,$18,$19,$20,$21,$22,$23,$24
                    )
                    ON CONFLICT (tenant_id, run_id, claim_id) DO UPDATE
                    SET verification_status = EXCLUDED.verification_status,
                        calibrated_confidence = EXCLUDED.calibrated_confidence
                    """,
                    claim_rows,
                )
                await conn.executemany(
                    """
                    INSERT INTO intelligence.claim_evidence_links
                        (tenant_id, run_id, claim_id, anchor_id, stance)
                    VALUES ($1, $2, $3, $4, 'supporting')
                    ON CONFLICT DO NOTHING
                    """,
                    link_rows,
                )

            if entity_rows:
                await conn.executemany(
                    """
                    INSERT INTO intelligence.entities
                    (tenant_id, run_id, entity_id, entity_type, canonical_name, attributes)
                    VALUES ($1, $2, $3, $4, $5, $6::jsonb)
                    ON CONFLICT (tenant_id, run_id, entity_id) DO NOTHING
                    """,
                    entity_rows,
                )
            if alias_rows:
                await conn.executemany(
                    """
                    INSERT INTO intelligence.entity_aliases (tenant_id, run_id, entity_id, alias)
                    VALUES ($1, $2, $3, $4)
                    ON CONFLICT DO NOTHING
                    """,
                    alias_rows,
                )
            if rel_rows:
                await conn.executemany(
                    """
                    INSERT INTO intelligence.kg_relationships
                        (tenant_id, run_id, relationship_id, source_entity_id, relation_type,
                         target_entity_id, evidence_claim_ids, validity_period, conflicting)
                    VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)
                    ON CONFLICT (tenant_id, run_id, relationship_id) DO NOTHING
                    """,
                    rel_rows,
                )
            if ctr_rows:
                await conn.executemany(
                    """
                    INSERT INTO verification.contradictions
                        (tenant_id, run_id, contradiction_id, subject_entity, predicate,
                         scope, validity_period, claim_ids, reason)
                    VALUES ($1, $2, $3, $4, $5, $6::jsonb, $7, $8, $9)
                    ON CONFLICT (tenant_id, run_id, contradiction_id) DO NOTHING
                    """,
                    ctr_rows,
                )

            ver_id = stable_id("ver", tenant_id, run_id, profile_sha)
            supported_count = sum(1 for c in claims if c.verification_status.value == "supported")
            contradicted_count = sum(
                1 for c in claims if c.verification_status.value == "contradicted"
            )
            await conn.execute(
                """
                INSERT INTO verification.verification_results
                    (tenant_id, run_id, verification_id, overall_status, total_claims,
                     supported_claims, contradicted_claims, downgraded_claims, unknown_fields)
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9)
                ON CONFLICT (tenant_id, run_id, verification_id) DO NOTHING
                """,
                tenant_id,
                run_id,
                ver_id,
                overall_verification,
                len(claims),
                supported_count,
                contradicted_count,
                downgraded_count,
                unknown_fields,
            )

            next_ver = await conn.fetchval(
                """
                SELECT COALESCE(MAX(profile_version), 0) + 1
                FROM profiles.business_profiles
                WHERE tenant_id = $1 AND run_id = $2
                """,
                tenant_id,
                run_id,
            )
            await conn.execute(
                """
                INSERT INTO profiles.business_profiles
                    (tenant_id, run_id, profile_version, business_id, manifest_sha256,
                     profile_sha256, verification_status, profile_json)
                VALUES ($1, $2, $3, $4, $5, $6, $7, $8::jsonb)
                """,
                tenant_id,
                run_id,
                int(next_ver or 1),
                business_id,
                manifest_sha256,
                profile_sha,
                overall_verification,
                profile_json,
            )
            await conn.execute(
                """
                UPDATE runtime.analysis_runs
                SET state = 'completed', finished_at = clock_timestamp()
                WHERE tenant_id = $1 AND run_id = $2
                """,
                tenant_id,
                run_id,
            )
        return profile_sha

    async def purge_run(self, tenant_id: str, run_id: str, actor: str) -> bool:
        async with self._pool.tenant_transaction(tenant_id) as conn:
            ok = await conn.fetchval(
                "SELECT audit.purge_tenant_run($1, $2, $3)",
                tenant_id,
                run_id,
                actor,
            )
            return bool(ok)
