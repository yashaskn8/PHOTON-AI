"""Production agents A12 (Evidence & Provenance), A13 (Verification), A14 (Knowledge Graph)."""

from __future__ import annotations

from photon.engine01.contracts import AgentActionType, EvidenceClaim
from photon.engine01.evidence.registry import EvidenceManifest, count_independent_sources
from photon.engine01.knowledge_graph.builder import build_knowledge_graph
from photon.engine01.runtime.base_agent import (
    AgentAssessment,
    AgentContext,
    AgentDecision,
    AgentEmission,
    AgentObservation,
    ProductionAgent,
)
from photon.engine01.verification.verifier import verify_and_aggregate_claims


class A12EvidenceProvenanceAgent(ProductionAgent):
    """A12: Validate registered manifest, exact anchors, snapshot hashes, and source independence."""

    agent_id = "A12"
    agent_name = "Evidence and Provenance Agent"
    default_priority = 70

    def observe(self, ctx: AgentContext) -> AgentObservation:
        return AgentObservation(
            relevant_evidence_ids=tuple(r.section.section_id for r in ctx.registered_evidence),
            signals={"prior_claim_count": len(ctx.prior_claims)},
        )

    def assess(self, ctx: AgentContext, obs: AgentObservation) -> AgentAssessment:
        return AgentAssessment(
            has_sufficient_evidence=bool(ctx.registered_evidence),
            missing_evidence_kinds=() if ctx.registered_evidence else ("registered_manifest",),
            notes=f"validating {len(ctx.prior_claims)} claims against {len(ctx.registered_evidence)} registered sections",
        )

    def decide(
        self, ctx: AgentContext, obs: AgentObservation, assessment: AgentAssessment
    ) -> AgentDecision:
        if not assessment.has_sufficient_evidence:
            return AgentDecision(AgentActionType.ABSTAIN, "empty evidence manifest")
        return AgentDecision(
            AgentActionType.REQUEST_VERIFICATION,
            "verify manifest digest, claim anchors, and independent source counts",
        )

    def execute(
        self, ctx: AgentContext, obs: AgentObservation, decision: AgentDecision
    ) -> AgentEmission:
        if decision.action_type == AgentActionType.ABSTAIN:
            return AgentEmission(agent_id=self.agent_id, abstentions=("evidence_provenance",))

        manifest = EvidenceManifest.register(
            ctx.business_input.tenant_id,
            ctx.business_input.run_id,
            ctx.registered_evidence,
            expected_digest=ctx.manifest_sha256 or None,
        )
        valid_claims: list[EvidenceClaim] = []
        rejected = 0
        for c in ctx.prior_claims:
            reg = manifest.by_section_id.get(c.anchor.section_id)
            if reg is None:
                rejected += 1
                continue
            try:
                c.anchor.check(reg.section)
                valid_claims.append(c)
            except ValueError:
                rejected += 1

        independent_sources = count_independent_sources(valid_claims)
        return AgentEmission(
            agent_id=self.agent_id,
            claims=tuple(valid_claims),
            metadata={
                "manifest_sha256": manifest.manifest_sha256,
                "registered_sections": len(manifest.records),
                "validated_claims": len(valid_claims),
                "rejected_unanchored_claims": rejected,
                "independent_source_families": independent_sources,
            },
        )


class A13ProfileVerificationAgent(ProductionAgent):
    """A13: Scope- and temporal-aware contradiction detection, claim downgrading, and bounded follow-ups."""

    agent_id = "A13"
    agent_name = "Business Profile Verification Agent"
    default_priority = 80

    def observe(self, ctx: AgentContext) -> AgentObservation:
        return AgentObservation(
            relevant_evidence_ids=tuple(r.section.section_id for r in ctx.registered_evidence),
            signals={"candidate_claims": len(ctx.prior_claims)},
        )

    def assess(self, ctx: AgentContext, obs: AgentObservation) -> AgentAssessment:
        return AgentAssessment(
            has_sufficient_evidence=bool(ctx.registered_evidence),
            notes=f"verifying {len(ctx.prior_claims)} candidate claims",
        )

    def decide(
        self, ctx: AgentContext, obs: AgentObservation, assessment: AgentAssessment
    ) -> AgentDecision:
        if not assessment.has_sufficient_evidence:
            return AgentDecision(AgentActionType.ABSTAIN, "no registered evidence to verify")
        return AgentDecision(
            AgentActionType.REQUEST_VERIFICATION,
            "run canonical aggregation, contradiction detection, and downgrade checks",
        )

    def execute(
        self, ctx: AgentContext, obs: AgentObservation, decision: AgentDecision
    ) -> AgentEmission:
        if decision.action_type == AgentActionType.ABSTAIN:
            return AgentEmission(agent_id=self.agent_id, abstentions=("profile_verification",))

        manifest = EvidenceManifest.register(
            ctx.business_input.tenant_id,
            ctx.business_input.run_id,
            ctx.registered_evidence,
            expected_digest=ctx.manifest_sha256 or None,
        )
        outcome = verify_and_aggregate_claims(
            manifest,
            ctx.prior_claims,
            remaining_followup_budget=ctx.remaining_followup_budget,
            already_requested=ctx.already_requested,
        )
        return AgentEmission(
            agent_id=self.agent_id,
            claims=outcome.claims,
            contradictions=outcome.contradictions,
            followup_requests=outcome.followup_requests,
            abstentions=outcome.unknown_dimensions,
            metadata={
                "overall_status": outcome.overall_status.value,
                "downgraded_count": outcome.downgraded_count,
                "evidence_coverage": outcome.evidence_coverage,
                "evidence_backed_coverage": outcome.evidence_backed_coverage,
                "inferred_coverage": outcome.inferred_coverage,
                "contradicted_coverage": outcome.contradicted_coverage,
                "independent_source_counts": outcome.independent_source_counts,
            },
        )


class A14KnowledgeGraphAgent(ProductionAgent):
    """A14: Construct entity-resolved, alias-preserving, evidence-backed Business Knowledge Graph."""

    agent_id = "A14"
    agent_name = "Business Knowledge Graph Agent"
    default_priority = 90

    def observe(self, ctx: AgentContext) -> AgentObservation:
        return AgentObservation(
            relevant_evidence_ids=tuple(r.section.section_id for r in ctx.registered_evidence),
            signals={"verified_claims": len(ctx.prior_claims)},
        )

    def assess(self, ctx: AgentContext, obs: AgentObservation) -> AgentAssessment:
        return AgentAssessment(
            has_sufficient_evidence=True,
            notes=f"building KG from {len(ctx.prior_claims)} verified claims",
        )

    def decide(
        self, ctx: AgentContext, obs: AgentObservation, assessment: AgentAssessment
    ) -> AgentDecision:
        return AgentDecision(
            AgentActionType.COMPLETE,
            "construct and validate typed evidence-backed knowledge graph",
        )

    def execute(
        self, ctx: AgentContext, obs: AgentObservation, decision: AgentDecision
    ) -> AgentEmission:
        aliases = tuple(ctx.prior_metadata.get("legal_entities_observed", ()))
        kg = build_knowledge_graph(
            ctx.business_input.business_name,
            ctx.prior_claims,
            aliases=aliases,
        )
        return AgentEmission(
            agent_id=self.agent_id,
            entities=kg.entities,
            relationships=kg.relationships,
            metadata=kg.to_dict(),
        )
