"""Integrated Engine 01 — Business Understanding Engine (14 agents + deterministic runtime + PG)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from photon.engine01.acquisition.fetcher import (
    CrawlResult,
    RestrictedFetcher,
    classify_page_category,
    page_priority,
)
from photon.engine01.agents import create_all_agents
from photon.engine01.config import EngineConfig
from photon.engine01.contracts import (
    BusinessInput,
    ClaimStatus,
    Contradiction,
    EvidenceClaim,
    EvidenceSection,
    RegisteredEvidence,
    SourceOrigin,
    canonical_json,
    sha256_text,
    stable_id,
    utc_now_iso,
)
from photon.engine01.evidence.registry import EvidenceManifest
from photon.engine01.extraction.extractor import extract_html_document, extract_plain_document
from photon.engine01.persistence.db import DatabasePool
from photon.engine01.persistence.store import ClaimedTask, PostgresStore
from photon.engine01.runtime.base_agent import AgentContext, AgentEmission
from photon.engine01.runtime.coordinator import (
    DeterministicCoordinator,
    InMemoryTaskStore,
    TaskSpec,
)
from photon.engine01.security.prohibited import assert_no_prohibited_imports
from photon.engine01.security.url_guard import (
    is_authorized_domain,
    normalize_domain,
    registrable_domain,
)

_FOLLOWUP_KIND_TO_CATEGORY: dict[str, tuple[str, ...]] = {
    "business_identity": ("about",),
    "industry": ("industries", "about"),
    "business_models": ("products", "about"),
    "products_and_services": ("products", "docs"),
    "pricing_structures": ("pricing", "products"),
    "official_pricing": ("pricing",),
    "official_docs": ("docs",),
    "customer_workflows": ("customers", "products"),
    "existing_ai_capabilities": ("ai_tech", "docs"),
    "business_objectives": ("about", "investors"),
    "data_readiness": ("docs", "compliance", "ai_tech"),
}


@dataclass(frozen=True)
class AnalysisResult:
    profile: dict[str, Any]
    profile_sha256: str
    manifest_sha256: str
    executed_order: tuple[str, ...]
    failed_tasks: tuple[str, ...]


def _build_default_dag(task_prefix: str = "") -> list[TaskSpec]:
    """Build deterministic 14-agent DAG: A01..A03 -> {A04..A11} -> A12 -> A13 -> A14."""
    p = task_prefix
    parallel_bi = (
        f"{p}t_a04",
        f"{p}t_a05",
        f"{p}t_a06",
        f"{p}t_a07",
        f"{p}t_a08",
        f"{p}t_a09",
        f"{p}t_a10",
        f"{p}t_a11",
    )
    return [
        TaskSpec(f"{p}t_a01", "A01", priority=10),
        TaskSpec(f"{p}t_a02", "A02", priority=15, depends_on=(f"{p}t_a01",)),
        TaskSpec(f"{p}t_a03", "A03", priority=20, depends_on=(f"{p}t_a02",)),
        TaskSpec(f"{p}t_a04", "A04", priority=30, depends_on=(f"{p}t_a03",)),
        TaskSpec(f"{p}t_a05", "A05", priority=32, depends_on=(f"{p}t_a03",)),
        TaskSpec(f"{p}t_a06", "A06", priority=35, depends_on=(f"{p}t_a03",)),
        TaskSpec(f"{p}t_a07", "A07", priority=36, depends_on=(f"{p}t_a03",)),
        TaskSpec(f"{p}t_a08", "A08", priority=38, depends_on=(f"{p}t_a03",)),
        TaskSpec(f"{p}t_a09", "A09", priority=40, depends_on=(f"{p}t_a03",)),
        TaskSpec(f"{p}t_a10", "A10", priority=42, depends_on=(f"{p}t_a03",)),
        TaskSpec(f"{p}t_a11", "A11", priority=44, depends_on=(f"{p}t_a03",)),
        TaskSpec(f"{p}t_a12", "A12", priority=70, depends_on=parallel_bi),
        TaskSpec(f"{p}t_a13", "A13", priority=80, depends_on=(f"{p}t_a12",)),
        TaskSpec(f"{p}t_a14", "A14", priority=90, depends_on=(f"{p}t_a13",)),
    ]


class BusinessUnderstandingEngine:
    """Engine 01: Autonomous, deterministic, non-LLM Business Understanding Engine."""

    def __init__(
        self,
        config: EngineConfig | None = None,
        *,
        db_pool: DatabasePool | None = None,
    ) -> None:
        assert_no_prohibited_imports()
        self._config = config or EngineConfig()
        self._config.validate()
        if self._config.require_postgres and db_pool is None:
            raise RuntimeError(
                "PostgreSQL DatabasePool is required when config.require_postgres=True"
            )
        self._db_pool = db_pool
        self._agents = create_all_agents(self._config.resources_dir)

    def _collect_input_evidence(
        self,
        business_input: BusinessInput,
        *,
        validity_period: str = "2026",
        retrieved_at: str | None = None,
    ) -> tuple[list[RegisteredEvidence], list[str]]:
        """Convert authorized BusinessInput fields and documents into RegisteredEvidence records."""
        ts = retrieved_at or utc_now_iso()
        records: list[RegisteredEvidence] = []
        discovered_links: list[str] = []
        base_url = business_input.official_website or f"urn:photon:input:{business_input.run_id}"

        if business_input.description and business_input.description.strip():
            sec = EvidenceSection.create(
                business_input.tenant_id,
                business_input.run_id,
                f"in_desc_{stable_id('s', business_input.description)}",
                "doc_input_desc",
                SourceOrigin.AUTHORIZED_DOCUMENT,
                business_input.description.strip(),
                section_type="authorized_description",
            )
            records.append(
                RegisteredEvidence(
                    section=sec,
                    subject=business_input.business_name,
                    validity_period=validity_period,
                    source_family="authorized_input",
                    source_url=base_url,
                    source_type="authorized_input_declaration",
                    retrieved_at=ts,
                )
            )

        for idx, obj in enumerate(business_input.objectives):
            if not obj or not obj.strip():
                continue
            text = f"Declared objective: {obj.strip()}"
            sec = EvidenceSection.create(
                business_input.tenant_id,
                business_input.run_id,
                f"in_obj_{idx:03d}",
                "doc_input_objectives",
                SourceOrigin.AUTHORIZED_DOCUMENT,
                text,
                section_type="declared_objective",
            )
            records.append(
                RegisteredEvidence(
                    section=sec,
                    subject=business_input.business_name,
                    validity_period=validity_period,
                    source_family="authorized_input",
                    source_url=base_url,
                    source_type="authorized_input_declaration",
                    retrieved_at=ts,
                )
            )

        # Structured product / customer / operational info dicts supplied by authorized caller
        for kind, items in (
            ("product", business_input.product_info),
            ("customer", business_input.customer_info),
            ("operational", business_input.operational_info),
        ):
            for idx, item in enumerate(items):
                text = item.get("text") or " | ".join(
                    f"{k}: {v}" for k, v in sorted(item.items()) if v is not None
                )
                if not text or len(text.strip()) < 4:
                    continue
                sec = EvidenceSection.create(
                    business_input.tenant_id,
                    business_input.run_id,
                    f"in_{kind}_{idx:03d}",
                    f"doc_input_{kind}",
                    SourceOrigin.AUTHORIZED_DOCUMENT,
                    text.strip(),
                    section_type=f"authorized_{kind}",
                )
                records.append(
                    RegisteredEvidence(
                        section=sec,
                        subject=str(item.get("subject") or business_input.business_name),
                        validity_period=str(item.get("validity_period") or validity_period),
                        source_family=str(item.get("source_family") or "authorized_input"),
                        source_url=str(item.get("source_url") or base_url),
                        source_type="authorized_structured_input",
                        retrieved_at=str(item.get("retrieved_at") or ts),
                        published_at=item.get("published_at"),
                    )
                )

        # Authorized HTML or plain-text documents
        for idx, doc in enumerate(business_input.authorized_documents):
            src_url = str(doc.get("source_url") or f"{base_url}/doc/{idx}")
            origin_raw = doc.get("origin") or SourceOrigin.AUTHORIZED_DOCUMENT.value
            origin = SourceOrigin(origin_raw)
            content_type = str(doc.get("content_type") or "text/plain").lower()
            subject = str(doc.get("subject") or business_input.business_name)
            period = str(doc.get("validity_period") or validity_period)
            source_family = str(doc.get("source_family") or "authorized_document")
            doc_ts = str(doc.get("retrieved_at") or ts)
            pub_at = doc.get("published_at")
            raw_content = str(doc.get("content") or "")

            if "html" in content_type:
                extracted = extract_html_document(
                    business_input.tenant_id,
                    business_input.run_id,
                    src_url,
                    origin,
                    raw_content,
                    document_id=doc.get("document_id"),
                )
                discovered_links.extend(extracted.discovered_links)
            else:
                extracted = extract_plain_document(
                    business_input.tenant_id,
                    business_input.run_id,
                    src_url,
                    origin,
                    raw_content,
                    document_id=doc.get("document_id"),
                    title=doc.get("title"),
                    published_at=pub_at,
                )

            for sec in extracted.sections:
                records.append(
                    RegisteredEvidence(
                        section=sec,
                        subject=subject,
                        validity_period=period,
                        source_family=source_family,
                        source_url=src_url,
                        source_type="html" if "html" in content_type else "text",
                        retrieved_at=doc_ts,
                        published_at=extracted.published_at or pub_at,
                    )
                )

        return records, sorted(set(discovered_links))

    def _extract_crawl_pages(
        self,
        business_input: BusinessInput,
        crawl: CrawlResult,
        records: list[RegisteredEvidence],
        seen_section_ids: set[str],
        discovered_links: list[str],
        validity_period: str,
    ) -> list[str]:
        all_links = set(discovered_links) | set(crawl.discovered_links)
        for page in crawl.pages:
            extracted = extract_html_document(
                business_input.tenant_id,
                business_input.run_id,
                page.final_url,
                page.origin,
                page.body,
            )
            all_links.update(extracted.discovered_links)
            page_period = extracted.inferred_validity_period or validity_period
            for sec in extracted.sections:
                if sec.section_id in seen_section_ids:
                    continue
                seen_section_ids.add(sec.section_id)
                records.append(
                    RegisteredEvidence(
                        section=sec,
                        subject=business_input.business_name,
                        validity_period=page_period,
                        source_family=normalize_domain(page.final_url) or "official_website",
                        source_url=page.final_url,
                        source_type=page.content_type,
                        retrieved_at=page.retrieved_at,
                        published_at=extracted.published_at,
                    )
                )
        return sorted(all_links)

    async def analyze(
        self,
        business_input: BusinessInput,
        *,
        pre_registered_evidence: list[RegisteredEvidence] | tuple[RegisteredEvidence, ...] | None = None,
        expected_manifest_digest: str | None = None,
        fetcher: RestrictedFetcher | None = None,
        task_order_override: list[str] | None = None,
        validity_period: str = "2026",
        retrieved_at: str | None = None,
    ) -> AnalysisResult:
        """Execute full 14-agent Engine 01 analysis and return versioned machine-readable profile."""
        assert_no_prohibited_imports()
        business_input.validate()
        if self._config.require_postgres and self._db_pool is None:
            raise RuntimeError(
                "PostgreSQL DatabasePool is required when config.require_postgres=True"
            )

        # Register durable PostgreSQL run BEFORE acquisition begins so interrupted runs remain auditable
        pg_store: PostgresStore | None = None
        business_id: str | None = None
        if self._db_pool is not None:
            pg_store = PostgresStore(self._db_pool)
            business_id = await pg_store.create_run(
                business_input,
                {
                    "max_pages": self._config.budget.max_pages,
                    "max_followup_requests": self._config.budget.max_followup_requests,
                    "max_total_tasks": self._config.budget.max_total_tasks,
                    "max_request_attempts": self._config.budget.max_request_attempts,
                    "acquisition_timeout_seconds": self._config.budget.acquisition_timeout_seconds,
                },
            )
            task_store: PostgresStore | InMemoryTaskStore = pg_store
        else:
            task_store = InMemoryTaskStore()

        discovered_links: list[str] = []
        crawl_summary: dict[str, Any] = {}
        active_fetcher: RestrictedFetcher | None = None
        auth_domains: tuple[str, ...] = ()
        fetched_urls: list[str] = []
        seen_section_ids: set[str] = set()
        followup_passes_executed = 0

        if pre_registered_evidence is not None:
            records = list(pre_registered_evidence)
            seen_section_ids = {r.section.section_id for r in records}
        else:
            records, discovered_links = self._collect_input_evidence(
                business_input, validity_period=validity_period, retrieved_at=retrieved_at
            )
            seen_section_ids = {r.section.section_id for r in records}
            # Autonomous multi-page acquisition ONLY when explicitly authorized and configured
            if (
                not self._config.offline_only
                and self._config.allow_live_acquisition
                and business_input.official_website
            ):
                domain_candidates = [
                    registrable_domain(business_input.official_website),
                    normalize_domain(business_input.official_website),
                    *(normalize_domain(d) for d in business_input.authorized_domains if d),
                    *(
                        normalize_domain(d)
                        for d in business_input.authorized_subsidiary_domains
                        if d
                    ),
                ]
                auth_domains = tuple(sorted({d for d in domain_candidates if d}))
                active_fetcher = fetcher or RestrictedFetcher(self._config, auth_domains)
                crawl = await active_fetcher.crawl_authorized_site(
                    business_input.official_website,
                    max_pages=self._config.budget.max_pages,
                )
                fetched_urls = [p.final_url for p in crawl.pages]
                crawl_summary = {
                    "pages_fetched": len(crawl.pages),
                    "robots_loaded": crawl.robots_loaded,
                    "sitemap_urls_discovered": crawl.sitemap_urls_discovered,
                    "discovered_links_count": len(crawl.discovered_links),
                    "discovered_documents": list(crawl.discovered_documents),
                    "skipped_or_failed_count": len(crawl.skipped_or_failed),
                    "fetched_urls": list(fetched_urls),
                    "telemetry": crawl.telemetry.to_dict() if crawl.telemetry else {},
                    "followup_passes_executed": 0,
                }
                discovered_links = self._extract_crawl_pages(
                    business_input,
                    crawl,
                    records,
                    seen_section_ids,
                    discovered_links,
                    validity_period,
                )

        # Register immutable manifest (fails closed on digest/tenant/identity mismatch)
        manifest = EvidenceManifest.register(
            business_input.tenant_id,
            business_input.run_id,
            records,
            expected_digest=expected_manifest_digest,
        )

        if pg_store is not None:
            await pg_store.persist_registered_evidence(
                business_input.tenant_id,
                business_input.run_id,
                list(manifest.records),
                manifest.manifest_sha256,
                "engine01_controller",
            )

        coordinator = DeterministicCoordinator(
            self._agents,
            task_store,
            self._config.budget,
        )

        def _make_ctx_builder(
            current_manifest: EvidenceManifest,
            current_links: list[str],
            task_prefix: str = "",
        ) -> Any:
            def _build_ctx(
                claimed: ClaimedTask, emissions: dict[str, AgentEmission]
            ) -> AgentContext:
                prior_claims: tuple[EvidenceClaim, ...] = ()
                prior_meta: dict[str, Any] = {"discovered_links": current_links}
                t12 = f"{task_prefix}t_a12"
                t13 = f"{task_prefix}t_a13"
                t01 = f"{task_prefix}t_a01"

                if claimed.agent_id == "A12":
                    collected = [
                        c
                        for tid in sorted(emissions)
                        if tid.startswith(task_prefix) and tid != t12
                        for c in emissions[tid].claims
                    ]
                    prior_claims = tuple(collected)
                elif claimed.agent_id == "A13":
                    prior_claims = emissions[t12].claims if t12 in emissions else ()
                elif claimed.agent_id == "A14":
                    prior_claims = emissions[t13].claims if t13 in emissions else ()
                    if t01 in emissions:
                        prior_meta["legal_entities_observed"] = emissions[t01].metadata.get(
                            "legal_entities_observed", []
                        )

                return AgentContext(
                    business_input=business_input,
                    config=self._config,
                    registered_evidence=current_manifest.records,
                    manifest_sha256=current_manifest.manifest_sha256,
                    prior_claims=prior_claims,
                    prior_metadata=prior_meta,
                    remaining_followup_budget=self._config.budget.max_followup_requests,
                    task_payload=claimed.payload,
                )

            return _build_ctx

        coord_result = await coordinator.execute_dag(
            business_input,
            _build_default_dag(),
            _make_ctx_builder(manifest, discovered_links, ""),
            task_order_override=task_order_override,
        )
        active_prefix = ""

        # Bounded A13 acquisition feedback loop (at most 1 targeted follow-up pass within page & request budgets)
        a13_pass1 = coord_result.emissions.get("t_a13")
        remaining_pages = self._config.budget.max_pages - len(fetched_urls)
        if (
            pre_registered_evidence is None
            and active_fetcher is not None
            and business_input.official_website
            and a13_pass1 is not None
            and a13_pass1.followup_requests
            and remaining_pages > 0
            and self._config.budget.max_followup_requests > 0
            and task_order_override is None
        ):
            requested_cats: list[str] = []
            for req in a13_pass1.followup_requests:
                requested_cats.extend(_FOLLOWUP_KIND_TO_CATEGORY.get(req.evidence_kind, ()))
            priority_cats = tuple(dict.fromkeys(requested_cats))
            fetched_set = set(fetched_urls)
            candidate_urls = [
                u
                for u in discovered_links
                if u not in fetched_set and is_authorized_domain(u, auth_domains)
            ]
            # Prefer links matching missing categories
            candidate_urls.sort(
                key=lambda u: (
                    0 if classify_page_category(u) in priority_cats else 1,
                    page_priority(u),
                    u,
                )
            )
            followup_limit = min(remaining_pages, self._config.budget.max_followup_requests)
            selected_seeds = tuple(candidate_urls[: followup_limit * 2])
            if selected_seeds:
                followup_crawl = await active_fetcher.crawl_authorized_site(
                    business_input.official_website,
                    max_pages=followup_limit,
                    extra_seed_urls=selected_seeds,
                    priority_categories=priority_cats,
                    already_visited=frozenset(fetched_urls),
                )
                followup_passes_executed = 1
                if followup_crawl.pages:
                    fetched_urls.extend(p.final_url for p in followup_crawl.pages)
                    discovered_links = self._extract_crawl_pages(
                        business_input,
                        followup_crawl,
                        records,
                        seen_section_ids,
                        discovered_links,
                        validity_period,
                    )
                    crawl_summary["pages_fetched"] = len(fetched_urls)
                    crawl_summary["fetched_urls"] = list(fetched_urls)
                    crawl_summary["followup_passes_executed"] = followup_passes_executed
                    crawl_summary["followup_pages_fetched"] = len(followup_crawl.pages)
                    crawl_summary["followup_telemetry"] = (
                        followup_crawl.telemetry.to_dict() if followup_crawl.telemetry else {}
                    )
                    manifest = EvidenceManifest.register(
                        business_input.tenant_id,
                        business_input.run_id,
                        records,
                        expected_digest=None,
                    )
                    if pg_store is not None:
                        await pg_store.persist_registered_evidence(
                            business_input.tenant_id,
                            business_input.run_id,
                            list(manifest.records),
                            manifest.manifest_sha256,
                            "engine01_followup_controller",
                        )
                    active_prefix = "p2_"
                    coord_result = await coordinator.execute_dag(
                        business_input,
                        _build_default_dag(active_prefix),
                        _make_ctx_builder(manifest, discovered_links, active_prefix),
                    )
                else:
                    crawl_summary["followup_passes_executed"] = followup_passes_executed
                    crawl_summary["followup_pages_fetched"] = 0

        # Normalize emission keys back to t_a01..t_a14 for profile assembly
        normalized_emissions = {
            (k[len(active_prefix) :] if active_prefix and k.startswith(active_prefix) else k): v
            for k, v in coord_result.emissions.items()
        }

        profile = self._assemble_profile(
            business_input=business_input,
            manifest=manifest,
            emissions=normalized_emissions,
            audit_events=coord_result.audit_events,
            crawl_summary=crawl_summary,
        )
        profile_sha = sha256_text(canonical_json(profile))

        if pg_store is not None and business_id is not None:
            a13 = normalized_emissions.get("t_a13")
            a14 = normalized_emissions.get("t_a14")
            await pg_store.persist_results(
                business_input.tenant_id,
                business_input.run_id,
                business_id,
                manifest.manifest_sha256,
                list(a13.claims if a13 else ()),
                list(a13.contradictions if a13 else ()),
                list(a14.entities if a14 else ()),
                list(a14.relationships if a14 else ()),
                profile,
                str((a13.metadata.get("overall_status") if a13 else None) or "insufficient_evidence"),
                list(a13.abstentions if a13 else ()),
                int(a13.metadata.get("downgraded_count", 0) if a13 else 0),
            )

        return AnalysisResult(
            profile=profile,
            profile_sha256=profile_sha,
            manifest_sha256=manifest.manifest_sha256,
            executed_order=coord_result.executed_order,
            failed_tasks=coord_result.failed_tasks,
        )

    def _assemble_profile(
        self,
        *,
        business_input: BusinessInput,
        manifest: EvidenceManifest,
        emissions: dict[str, AgentEmission],
        audit_events: tuple[dict[str, Any], ...],
        crawl_summary: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        a01 = emissions.get("t_a01")
        a04 = emissions.get("t_a04")
        a07 = emissions.get("t_a07")
        a09 = emissions.get("t_a09")
        a11 = emissions.get("t_a11")
        a12 = emissions.get("t_a12")
        a13 = emissions.get("t_a13")
        a14 = emissions.get("t_a14")

        claims: tuple[EvidenceClaim, ...] = a13.claims if a13 else ()
        contradictions: tuple[Contradiction, ...] = a13.contradictions if a13 else ()

        def _claims_for(pred: str) -> list[EvidenceClaim]:
            return [c for c in claims if c.predicate == pred]

        # Primary, secondary & subindustry
        ind_claims = _claims_for("primary_industry")
        sec_ind_claims = _claims_for("secondary_industry")
        sub_claims = _claims_for("subindustry")
        industry_block: dict[str, Any] = {
            "primary": ind_claims[0].object_value if ind_claims else "unknown",
            "secondary": [c.object_value for c in sec_ind_claims],
            "subindustry": sub_claims[0].object_value if sub_claims else "unknown",
            "calibrated_confidence": ind_claims[0].calibrated_confidence if ind_claims else None,
            "abstained": not bool(ind_claims),
            "model_metadata": a04.metadata if a04 else {},
        }

        # Calibrated confidence summary (only from real calibrated/rule-grounded claims)
        confs = [c.calibrated_confidence for c in claims if c.calibrated_confidence is not None]
        mean_conf = round(sum(confs) / len(confs), 4) if confs else None

        # Zero unsupported verified claims invariant check
        verified_claims = [c for c in claims if c.verification_status == ClaimStatus.VERIFIED]
        if verified_claims:
            raise RuntimeError("invariant violation: claim marked VERIFIED without independent verification")

        # Operational vs analytical completion status
        if len(manifest.records) == 0:
            analytical_status = "no_evidence_inaccessible"
        elif float(a13.metadata.get("evidence_backed_coverage", 0.0) if a13 else 0.0) >= 0.5:
            analytical_status = "complete"
        else:
            analytical_status = "partial_evidence"

        return {
            "schema_version": "photon.engine01.profile.v1",
            "tenant_id": business_input.tenant_id,
            "run_id": business_input.run_id,
            "manifest_sha256": manifest.manifest_sha256,
            "analytical_status": analytical_status,
            "business_identity": {
                "requested_name": business_input.business_name,
                "resolved_identities": [c.object_value for c in _claims_for("business_identity")]
                or ["unknown"],
                "official_domains": (a01.metadata.get("official_domains", []) if a01 else []),
                "founded_year": (
                    _claims_for("founded_year")[0].object_value if _claims_for("founded_year") else None
                ),
                "corporate_structure": {
                    "parent_organizations": [c.object_value for c in _claims_for("parent_organization")],
                    "subsidiaries_and_acquisitions": [
                        c.object_value for c in _claims_for("subsidiary_or_acquisition")
                    ],
                    "former_subsidiaries": [c.object_value for c in _claims_for("former_subsidiary")],
                    "divested_entities": [c.object_value for c in _claims_for("divested_entity")],
                    "joint_ventures": [c.object_value for c in _claims_for("joint_venture")],
                    "partner_organizations": [c.object_value for c in _claims_for("partner_organization")],
                },
                "ambiguous": bool(a01.metadata.get("ambiguous_identity", False) if a01 else True),
                "evidence_corroborated_identity": bool(
                    a01.metadata.get("evidence_corroborated_identity", False) if a01 else False
                ),
                "coverage_limitations": (a01.metadata.get("coverage_limitations", []) if a01 else []),
            },
            "industry": industry_block,
            "business_models": [c.object_value for c in _claims_for("business_model")] or ["unknown"],
            "business_activities": [c.object_value for c in _claims_for("business_activity")],
            "revenue_models": [c.object_value for c in _claims_for("revenue_model")] or ["unknown"],
            "products_and_services": [c.object_value for c in _claims_for("product_offering")]
            or ["unknown"],
            "product_features": [c.object_value for c in _claims_for("product_feature")],
            "pricing_structures": [
                {
                    "subject": c.subject_entity,
                    "plan": c.scope.plan,
                    "amount": c.object_value,
                    "currency": c.currency,
                    "billing_period": c.scope.billing_period,
                    "validity_period": c.validity_period,
                    "status": c.verification_status.value,
                }
                for c in _claims_for("advertised_price")
            ],
            "pricing_model": (
                _claims_for("pricing_model")[0].object_value
                if _claims_for("pricing_model")
                else ("published_unit_pricing" if _claims_for("advertised_price") else "unknown")
            ),
            "product_limitations": [c.object_value for c in _claims_for("product_limitation")]
            + [
                f"offline_access={c.object_value}"
                for c in _claims_for("documented_offline_access")
            ],
            "value_propositions": [c.object_value for c in _claims_for("value_proposition")],
            "target_customer_segments": [
                c.object_value for c in _claims_for("target_customer_segment")
            ]
            or ["unknown"],
            "documented_customers": [c.object_value for c in _claims_for("documented_customer")],
            "customer_workflows": [c.object_value for c in _claims_for("customer_workflow")],
            "customer_pain_points": [
                {
                    **(c.object_value if isinstance(c.object_value, dict) else {"summary": c.object_value}),
                    "assertion_origin": c.assertion_origin.value,
                    "status": c.verification_status.value,
                }
                for c in _claims_for("customer_pain_point")
            ],
            "existing_ai_capabilities": {
                "stance": [c.object_value for c in _claims_for("ai_capability_stance")],
                "capabilities": [
                    {
                        **(c.object_value if isinstance(c.object_value, dict) else {"capability": c.object_value}),
                        "assertion_origin": c.assertion_origin.value,
                        "status": c.verification_status.value,
                        "functional_verified": c.functional_verified,
                    }
                    for c in _claims_for("ai_capability")
                ],
                "third_party_ai_assurance_services": [
                    c.object_value for c in _claims_for("third_party_ai_assurance")
                ],
                "ai_research_or_future": [
                    c.object_value for c in _claims_for("ai_research_or_future")
                ],
                "deterministic_automation": [
                    c.object_value for c in _claims_for("deterministic_automation")
                ],
                "marketing_hype_rejected": int(
                    a09.metadata.get("marketing_ai_hype_rejected", 0) if a09 else 0
                ),
            },
            "business_objectives": [
                {
                    **(c.object_value if isinstance(c.object_value, dict) else {"objective": c.object_value}),
                    "assertion_origin": c.assertion_origin.value,
                    "validity_period": c.validity_period,
                }
                for c in _claims_for("business_objective")
            ],
            "strategic_priorities": [
                {
                    **(c.object_value if isinstance(c.object_value, dict) else {"objective": c.object_value}),
                    "assertion_origin": c.assertion_origin.value,
                    "validity_period": c.validity_period,
                }
                for c in _claims_for("strategic_priority")
            ],
            "data_readiness": {
                "sources": [c.object_value for c in _claims_for("data_source")],
                "formats": [c.object_value for c in _claims_for("data_format")],
                "public_document_artifacts": [
                    c.object_value for c in _claims_for("public_document_artifact")
                ],
                "constraints": [c.object_value for c in _claims_for("data_constraint")],
                "privacy_restrictions": [c.object_value for c in _claims_for("privacy_restriction")],
                "regulatory_constraints": [c.object_value for c in _claims_for("regulatory_constraint")],
                "entity_compliance_posture": [
                    c.object_value for c in _claims_for("entity_compliance_posture")
                ],
                "unknown_dimensions": (
                    a11.metadata.get("unknown_readiness_dimensions", []) if a11 else []
                ),
            },
            "evidence_coverage": {
                "dimension_coverage_ratio": float(
                    a13.metadata.get("evidence_coverage", 0.0) if a13 else 0.0
                ),
                "evidence_backed_coverage": float(
                    a13.metadata.get("evidence_backed_coverage", 0.0) if a13 else 0.0
                ),
                "inferred_coverage": float(
                    a13.metadata.get("inferred_coverage", 0.0) if a13 else 0.0
                ),
                "contradicted_coverage": float(
                    a13.metadata.get("contradicted_coverage", 0.0) if a13 else 0.0
                ),
                "registered_sections": len(manifest.records),
                "independent_source_counts": (
                    a13.metadata.get("independent_source_counts", {}) if a13 else {}
                ),
                "provenance_audit": a12.metadata if a12 else {},
                "crawl_summary": crawl_summary or {},
                "marketing_logo_sections_ignored_as_stats": int(
                    a07.metadata.get("marketing_logo_sections_ignored_as_stats", 0) if a07 else 0
                ),
            },
            "contradictions": [ctr.to_dict() for ctr in contradictions],
            "missing_information": list(a13.abstentions if a13 else ()),
            "followup_requests": [f.to_dict() for f in (a13.followup_requests if a13 else ())],
            "calibrated_confidence": {
                "mean_claim_confidence": mean_conf,
                "scored_claim_count": len(confs),
            },
            "verification_status": str(
                a13.metadata.get("overall_status", "insufficient_evidence")
                if a13
                else "insufficient_evidence"
            ),
            "knowledge_graph": a14.metadata if a14 else {},
            "claims": [c.to_dict() for c in claims],
            "agent_execution_summary": {
                "agents_executed": sorted(e.agent_id for e in emissions.values()),
                "audit_event_count": len(audit_events),
            },
        }
