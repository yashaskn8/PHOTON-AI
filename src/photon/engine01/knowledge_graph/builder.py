"""Deterministic entity resolution, typed relationships, and KG integrity validation."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from photon.engine01.contracts import (
    ClaimStatus,
    EvidenceClaim,
    KGEntity,
    KGRelationship,
    stable_id,
)

_NORM_RE = re.compile(r"[^a-z0-9]+")
_LEGAL_SUFFIX_RE = re.compile(
    r"\b(?:inc|incorporated|llc|ltd|limited|corp|corporation|gmbh|plc|co|company)\.?\b",
    re.IGNORECASE,
)

_PREDICATE_EDGE_SPEC: dict[str, tuple[str, str]] = {
    "parent_organization": ("OWNED_BY", "organization"),
    "subsidiary_or_acquisition": ("HAS_SUBSIDIARY", "organization"),
    "former_subsidiary": ("FORMER_SUBSIDIARY", "former_organization"),
    "divested_entity": ("DIVESTED_ENTITY", "divested_organization"),
    "joint_venture": ("HAS_JOINT_VENTURE", "joint_venture"),
    "partner_organization": ("PARTNERS_WITH", "partner_organization"),
    "primary_industry": ("OPERATES_IN_INDUSTRY", "industry"),
    "secondary_industry": ("OPERATES_IN_SECONDARY_INDUSTRY", "industry"),
    "subindustry": ("OPERATES_IN_SUBINDUSTRY", "subindustry"),
    "business_model": ("USES_BUSINESS_MODEL", "business_model"),
    "business_activity": ("PERFORMS_ACTIVITY", "business_activity"),
    "revenue_model": ("USES_REVENUE_MODEL", "revenue_model"),
    "product_offering": ("OFFERS_PRODUCT", "product"),
    "product_feature": ("PROVIDES_FEATURE", "feature"),
    "advertised_price": ("HAS_PRICING_PLAN", "pricing_plan"),
    "pricing_model": ("HAS_PRICING_MODEL", "pricing_model"),
    "value_proposition": ("CLAIMS_VALUE_PROPOSITION", "value_proposition"),
    "target_customer_segment": ("TARGETS_SEGMENT", "customer_segment"),
    "documented_customer": ("SERVES_CUSTOMER", "customer"),
    "customer_workflow": ("SUPPORTS_WORKFLOW", "workflow"),
    "customer_pain_point": ("ADDRESSES_PAIN_POINT", "pain_point"),
    "ai_capability": ("HAS_AI_CAPABILITY", "ai_capability"),
    "ai_research_or_future": ("EXPLORES_FUTURE_AI", "ai_research"),
    "third_party_ai_assurance": ("OFFERS_AI_ASSURANCE_SERVICE", "ai_assurance_service"),
    "deterministic_automation": ("USES_AUTOMATION", "automation"),
    "business_objective": ("PURSUES_OBJECTIVE", "objective"),
    "strategic_priority": ("PRIORITIZES", "strategic_priority"),
    "data_source": ("USES_DATA_SOURCE", "data_source"),
    "data_format": ("SUPPORTS_DATA_FORMAT", "data_format"),
    "public_document_artifact": ("PUBLISHES_DOCUMENT_FORMAT", "document_artifact"),
    "data_constraint": ("HAS_DATA_CONSTRAINT", "data_constraint"),
    "privacy_restriction": ("SUBJECT_TO_PRIVACY_RULE", "privacy_restriction"),
    "regulatory_constraint": ("SUBJECT_TO_REGULATION", "regulatory_standard"),
    "entity_compliance_posture": ("COMPLIES_WITH", "compliance_standard"),
}


def normalize_entity_key(name: str) -> str:
    stripped = _LEGAL_SUFFIX_RE.sub("", name)
    cleaned = _NORM_RE.sub(" ", stripped.lower()).strip()
    return cleaned or _NORM_RE.sub(" ", name.lower()).strip()


@dataclass(frozen=True)
class KnowledgeGraph:
    graph_version: str
    entities: tuple[KGEntity, ...]
    relationships: tuple[KGRelationship, ...]
    integrity_errors: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "graph_version": self.graph_version,
            "entity_count": len(self.entities),
            "relationship_count": len(self.relationships),
            "integrity_valid": len(self.integrity_errors) == 0,
            "integrity_errors": list(self.integrity_errors),
            "entities": [e.to_dict() for e in self.entities],
            "relationships": [r.to_dict() for r in self.relationships],
        }


def _value_to_label(value: Any) -> str:
    if isinstance(value, dict):
        for key in ("name", "plan", "label", "category", "capability", "summary"):
            if key in value and isinstance(value[key], str) and value[key].strip():
                return value[key].strip()
        return ", ".join(f"{k}={v}" for k, v in sorted(value.items()))
    return str(value).strip()


def build_knowledge_graph(
    business_name: str,
    claims: tuple[EvidenceClaim, ...] | list[EvidenceClaim],
    *,
    aliases: tuple[str, ...] = (),
) -> KnowledgeGraph:
    """Resolve entities, attach aliases, build typed evidence-backed edges, and validate integrity."""
    entities_by_key: dict[tuple[str, str], dict[str, Any]] = {}

    def _upsert_entity(entity_type: str, raw_name: str, extra_aliases: tuple[str, ...] = ()) -> str:
        norm_key = normalize_entity_key(raw_name)
        key = (entity_type, norm_key)
        eid = stable_id("ent", entity_type, norm_key)
        if key not in entities_by_key:
            entities_by_key[key] = {
                "entity_id": eid,
                "entity_type": entity_type,
                "canonical_name": raw_name.strip(),
                "aliases": set(extra_aliases),
                "attributes": {},
            }
        else:
            if raw_name.strip() != entities_by_key[key]["canonical_name"]:
                entities_by_key[key]["aliases"].add(raw_name.strip())
            entities_by_key[key]["aliases"].update(extra_aliases)
        return eid

    org_id = _upsert_entity("organization", business_name, aliases)

    # Track edges keyed by (src, rel_type, dst, validity_period) -> (claim_ids, conflicting)
    edge_acc: dict[tuple[str, str, str, str], dict[str, Any]] = {}
    valid_claim_ids = {c.claim_id for c in claims}

    for c in claims:
        if c.predicate == "business_identity":
            _upsert_entity("organization", _value_to_label(c.object_value))
            continue
        if c.predicate not in _PREDICATE_EDGE_SPEC:
            continue
        rel_type, target_type = _PREDICATE_EDGE_SPEC[c.predicate]

        # Attach subject to organization or product entity
        if normalize_entity_key(c.subject_entity) == normalize_entity_key(business_name):
            src_id = org_id
        elif c.scope.product:
            src_id = _upsert_entity("product", c.scope.product)
            # Ensure org -> product edge exists via same evidence claim
            op_key = (org_id, "OFFERS_PRODUCT", src_id, c.validity_period)
            op = edge_acc.setdefault(op_key, {"claims": set(), "conflicting": False})
            op["claims"].add(c.claim_id)
        else:
            src_id = _upsert_entity("organization", c.subject_entity)

        target_label = _value_to_label(c.object_value)
        if not target_label:
            continue
        dst_id = _upsert_entity(target_type, target_label)

        ekey = (src_id, rel_type, dst_id, c.validity_period)
        entry = edge_acc.setdefault(ekey, {"claims": set(), "conflicting": False})
        entry["claims"].add(c.claim_id)
        if c.verification_status == ClaimStatus.CONTRADICTED:
            entry["conflicting"] = True

    entities = tuple(
        KGEntity(
            entity_id=info["entity_id"],
            entity_type=info["entity_type"],
            canonical_name=info["canonical_name"],
            aliases=tuple(sorted(a for a in info["aliases"] if a and a != info["canonical_name"])),
            attributes=info["attributes"],
        )
        for _, info in sorted(entities_by_key.items(), key=lambda kv: kv[1]["entity_id"])
    )

    relationships = tuple(
        KGRelationship(
            relationship_id=stable_id("rel", src, rel_type, dst, period),
            source_entity_id=src,
            relation_type=rel_type,
            target_entity_id=dst,
            evidence_claim_ids=tuple(sorted(info["claims"])),
            validity_period=period,
            conflicting=bool(info["conflicting"]),
        )
        for (src, rel_type, dst, period), info in sorted(edge_acc.items())
    )

    # Validate graph integrity (zero dangling endpoints, zero unanchored relationships)
    entity_ids = {e.entity_id for e in entities}
    errors: list[str] = []
    for rel in relationships:
        if rel.source_entity_id not in entity_ids:
            errors.append(f"dangling source entity {rel.source_entity_id} in {rel.relationship_id}")
        if rel.target_entity_id not in entity_ids:
            errors.append(f"dangling target entity {rel.target_entity_id} in {rel.relationship_id}")
        if not rel.evidence_claim_ids:
            errors.append(f"unanchored relationship {rel.relationship_id}")
        missing_claims = [cid for cid in rel.evidence_claim_ids if cid not in valid_claim_ids]
        if missing_claims:
            errors.append(f"relationship {rel.relationship_id} references unknown claims {missing_claims}")

    return KnowledgeGraph(
        graph_version="kg-v1",
        entities=entities,
        relationships=relationships,
        integrity_errors=tuple(errors),
    )
