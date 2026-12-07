"""Order-invariant canonical evidence aggregation, contradiction detection, and claim verification."""

from __future__ import annotations

from dataclasses import dataclass, replace

from photon.engine01.contracts import (
    AssertionOrigin,
    ClaimStatus,
    Contradiction,
    EvidenceClaim,
    FollowupRequest,
    SourceReliability,
    VerificationLevel,
    canonical_json,
    stable_id,
)
from photon.engine01.evidence.registry import EvidenceManifest, count_independent_sources, periods_overlap

REQUIRED_PROFILE_DIMENSIONS: tuple[str, ...] = (
    "business_identity",
    "primary_industry",
    "business_model",
    "revenue_model",
    "products_and_services",
    "pricing_structure",
    "target_customer_segments",
    "customer_pain_points",
    "existing_ai_capabilities",
    "business_objectives",
    "data_readiness",
)

# Predicates that are single-valued within an identical (subject, scope, overlapping period)
SINGLE_VALUED_PREDICATES: frozenset[str] = frozenset(
    {
        "advertised_price",
        "primary_industry",
        "documented_offline_access",
        "ai_capability_stance",
        "data_readiness_status",
        "hq_location",
    }
)

_DIMENSION_BY_PREDICATE: dict[str, str] = {
    "business_identity": "business_identity",
    "official_domain": "business_identity",
    "parent_organization": "business_identity",
    "subsidiary_or_acquisition": "business_identity",
    "divested_entity": "business_identity",
    "founded_year": "business_identity",
    "primary_industry": "primary_industry",
    "secondary_industry": "primary_industry",
    "subindustry": "primary_industry",
    "business_model": "business_model",
    "business_activity": "business_model",
    "revenue_model": "revenue_model",
    "product_offering": "products_and_services",
    "product_feature": "products_and_services",
    "value_proposition": "products_and_services",
    "advertised_price": "pricing_structure",
    "pricing_model": "pricing_structure",
    "target_customer_segment": "target_customer_segments",
    "documented_customer": "target_customer_segments",
    "customer_workflow": "target_customer_segments",
    "customer_pain_point": "customer_pain_points",
    "ai_capability": "existing_ai_capabilities",
    "ai_capability_stance": "existing_ai_capabilities",
    "third_party_ai_assurance": "existing_ai_capabilities",
    "ai_research_or_future": "existing_ai_capabilities",
    "deterministic_automation": "existing_ai_capabilities",
    "business_objective": "business_objectives",
    "strategic_priority": "business_objectives",
    "data_source": "data_readiness",
    "data_format": "data_readiness",
    "data_constraint": "data_readiness",
    "privacy_restriction": "data_readiness",
    "regulatory_constraint": "data_readiness",
    "entity_compliance_posture": "data_readiness",
    "data_readiness_status": "data_readiness",
}

_FOLLOWUP_POLICY: dict[str, tuple[str, str, int]] = {
    "pricing_structure": ("A06", "official_pricing", 15),
    "products_and_services": ("A06", "official_docs", 20),
    "existing_ai_capabilities": ("A09", "official_docs", 25),
    "target_customer_segments": ("A07", "official_customers", 30),
    "data_readiness": ("A11", "official_security", 35),
    "business_objectives": ("A10", "official_about", 40),
}


@dataclass(frozen=True)
class VerificationOutcome:
    claims: tuple[EvidenceClaim, ...]
    contradictions: tuple[Contradiction, ...]
    unknown_dimensions: tuple[str, ...]
    followup_requests: tuple[FollowupRequest, ...]
    overall_status: VerificationLevel
    downgraded_count: int
    independent_source_counts: dict[str, int]
    evidence_coverage: float
    evidence_backed_coverage: float = 0.0
    inferred_coverage: float = 0.0
    contradicted_coverage: float = 0.0


def _base_scope_key(claim: EvidenceClaim) -> str:
    return canonical_json(
        [
            claim.subject_entity.lower().strip(),
            claim.predicate,
            claim.scope.to_dict(),
        ]
    )


def verify_and_aggregate_claims(
    manifest: EvidenceManifest,
    candidate_claims: list[EvidenceClaim] | tuple[EvidenceClaim, ...],
    *,
    remaining_followup_budget: int = 0,
    already_requested: frozenset[tuple[str, str]] = frozenset(),
) -> VerificationOutcome:
    """Validate anchors, aggregate canonically, detect same-scope overlapping-period contradictions."""
    if remaining_followup_budget < 0:
        raise ValueError("remaining_followup_budget cannot be negative")

    # 1. Deduplicate identical claim_ids & validate every anchor against the immutable manifest
    by_id: dict[str, EvidenceClaim] = {}
    downgraded_count = 0

    for raw in candidate_claims:
        reg = manifest.by_section_id.get(raw.anchor.section_id)
        if reg is None:
            # Drop unanchored / unregistered claim (never allow unsupported claim through)
            downgraded_count += 1
            continue
        try:
            raw.anchor.check(reg.section)
        except ValueError:
            downgraded_count += 1
            continue

        claim = raw
        # Hard rule: ZERO unsupported claims marked verified; vendor marketing/advertised cannot be VERIFIED
        if claim.verification_status == ClaimStatus.VERIFIED:
            claim = replace(claim, verification_status=ClaimStatus.SUPPORTED)
            downgraded_count += 1

        # Downgrade low-reliability single-source marketing/inferred claims to INFERRED
        if (
            claim.source_reliability == SourceReliability.LOW
            and claim.assertion_origin == AssertionOrigin.ADVERTISED
            and claim.predicate in ("ai_capability", "customer_pain_point", "data_readiness_status")
            and claim.verification_status == ClaimStatus.SUPPORTED
        ):
            claim = replace(claim, verification_status=ClaimStatus.INFERRED)
            downgraded_count += 1

        by_id[claim.claim_id] = claim

    # Canonical sort ensures complete permutation invariance
    claims = sorted(by_id.values(), key=lambda c: canonical_json(c.to_dict()))

    # 2. Scope- & temporal-aware contradiction detection
    grouped: dict[str, list[EvidenceClaim]] = {}
    for c in claims:
        if c.predicate in SINGLE_VALUED_PREDICATES:
            grouped.setdefault(_base_scope_key(c), []).append(c)

    contradicted_ids: set[str] = set()
    refuting_map: dict[str, set[str]] = {}
    contradictions: list[Contradiction] = []

    for _, group_claims in sorted(grouped.items()):
        if len(group_claims) < 2:
            continue
        # Compare all pairs for overlapping temporal periods AND differing canonical values
        conflict_cluster: dict[str, list[EvidenceClaim]] = {}
        for i in range(len(group_claims)):
            for j in range(i + 1, len(group_claims)):
                c1, c2 = group_claims[i], group_claims[j]
                if not periods_overlap(c1.validity_period, c2.validity_period):
                    continue
                if canonical_json(c1.object_value) == canonical_json(c2.object_value):
                    continue
                contradicted_ids.add(c1.claim_id)
                contradicted_ids.add(c2.claim_id)
                refuting_map.setdefault(c1.claim_id, set()).update(c2.supporting_evidence_ids)
                refuting_map.setdefault(c2.claim_id, set()).update(c1.supporting_evidence_ids)
                pair_period = (
                    c1.validity_period
                    if c1.validity_period == c2.validity_period
                    else f"{min(c1.validity_period, c2.validity_period)}/{max(c1.validity_period, c2.validity_period)}"
                )
                conflict_cluster.setdefault(pair_period, []).extend([c1, c2])

        for period_label, cluster_items in sorted(conflict_cluster.items()):
            uniq = {c.claim_id: c for c in cluster_items}
            ordered = [uniq[k] for k in sorted(uniq)]
            vals = tuple(
                sorted(
                    {canonical_json(c.object_value): c.object_value for c in ordered}.values(),
                    key=canonical_json,
                )
            )
            rep = ordered[0]
            cid = stable_id(
                "ctr",
                rep.subject_entity.lower(),
                rep.predicate,
                rep.scope.to_dict(),
                period_label,
                [c.claim_id for c in ordered],
            )
            contradictions.append(
                Contradiction(
                    contradiction_id=cid,
                    subject_entity=rep.subject_entity,
                    predicate=rep.predicate,
                    scope=rep.scope.to_dict(),
                    validity_period=period_label,
                    claim_ids=tuple(c.claim_id for c in ordered),
                    values=vals,
                    reason=(
                        f"conflicting values for {rep.predicate} on {rep.subject_entity} "
                        f"within overlapping scope and validity period {period_label}"
                    ),
                )
            )

    # Apply contradiction statuses & source-independence counts
    final_claims: list[EvidenceClaim] = []
    for c in claims:
        if c.claim_id in contradicted_ids:
            final_claims.append(
                replace(
                    c,
                    verification_status=ClaimStatus.CONTRADICTED,
                    refuting_evidence_ids=tuple(sorted(refuting_map.get(c.claim_id, set()))),
                )
            )
        else:
            final_claims.append(c)

    # Source independence per predicate (collapsing duplicate marketing echoes)
    by_predicate: dict[str, list[EvidenceClaim]] = {}
    for c in final_claims:
        by_predicate.setdefault(c.predicate, []).append(c)
    independent_counts = {
        pred: count_independent_sources(clist) for pred, clist in sorted(by_predicate.items())
    }

    # Honest separated coverage metrics (never conflate CONTRADICTED/INFERRED with SUPPORTED!)
    n_req = len(REQUIRED_PROFILE_DIMENSIONS)
    supported_dims = {
        _DIMENSION_BY_PREDICATE[c.predicate]
        for c in final_claims
        if c.predicate in _DIMENSION_BY_PREDICATE and c.verification_status == ClaimStatus.SUPPORTED
    }
    inferred_dims = {
        _DIMENSION_BY_PREDICATE[c.predicate]
        for c in final_claims
        if c.predicate in _DIMENSION_BY_PREDICATE and c.verification_status == ClaimStatus.INFERRED
    }
    contradicted_dims = {
        _DIMENSION_BY_PREDICATE[c.predicate]
        for c in final_claims
        if c.predicate in _DIMENSION_BY_PREDICATE and c.verification_status == ClaimStatus.CONTRADICTED
    }
    attempted_dims = supported_dims | inferred_dims | contradicted_dims
    unknown_dims = tuple(d for d in REQUIRED_PROFILE_DIMENSIONS if d not in attempted_dims)
    attempted_cov = round(len(attempted_dims) / n_req, 4)
    backed_cov = round(len(supported_dims - contradicted_dims) / n_req, 4)
    inferred_cov = round(len(inferred_dims - supported_dims - contradicted_dims) / n_req, 4)
    contradicted_cov = round(len(contradicted_dims) / n_req, 4)

    # Bounded deterministic follow-up requests for missing evidence dimensions
    followups: list[FollowupRequest] = []
    if remaining_followup_budget > 0:
        candidates: list[FollowupRequest] = []
        for dim in unknown_dims:
            if dim in _FOLLOWUP_POLICY:
                target_agent, ev_kind, prio = _FOLLOWUP_POLICY[dim]
                if (target_agent, ev_kind) not in already_requested:
                    candidates.append(
                        FollowupRequest(
                            requesting_agent="A13",
                            target_agent=target_agent,
                            evidence_kind=ev_kind,
                            reason=f"missing evidence for required dimension: {dim}",
                            priority=prio,
                        )
                    )
        candidates.sort(key=lambda r: (r.priority, r.target_agent, r.evidence_kind))
        followups = candidates[:remaining_followup_budget]

    # Always preserve honest non-independent runtime status
    if contradictions:
        overall = VerificationLevel.CONFLICTS_DETECTED
    elif not final_claims:
        overall = VerificationLevel.INSUFFICIENT_EVIDENCE
    else:
        overall = VerificationLevel.NOT_INDEPENDENTLY_VERIFIED

    return VerificationOutcome(
        claims=tuple(final_claims),
        contradictions=tuple(sorted(contradictions, key=lambda x: x.contradiction_id)),
        unknown_dimensions=unknown_dims,
        followup_requests=tuple(followups),
        overall_status=overall,
        downgraded_count=downgraded_count,
        independent_source_counts=independent_counts,
        evidence_coverage=attempted_cov,
        evidence_backed_coverage=backed_cov,
        inferred_coverage=inferred_cov,
        contradicted_coverage=contradicted_cov,
    )
