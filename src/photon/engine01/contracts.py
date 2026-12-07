"""Core immutable domain contracts, canonical serialization, and enumerations."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any


def sha256_text(text: str) -> str:
    """Return lowercase hexadecimal SHA-256 digest of UTF-8 text."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_bytes(data: bytes) -> str:
    """Return lowercase hexadecimal SHA-256 digest of raw bytes."""
    return hashlib.sha256(data).hexdigest()


def canonical_json(obj: Any) -> str:
    """Deterministic UTF-8 JSON with sorted keys and strict NaN/Infinity rejection."""
    return json.dumps(
        obj,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def utc_now_iso() -> str:
    """Return timezone-aware ISO-8601 UTC timestamp."""
    return datetime.now(UTC).isoformat()


def stable_id(prefix: str, *parts: Any) -> str:
    """Produce a deterministic, collision-resistant identifier."""
    digest = sha256_text(canonical_json(list(parts)))[:16]
    return f"{prefix}_{digest}"


class SourceOrigin(StrEnum):
    OFFICIAL_WEBSITE = "official_website"
    OFFICIAL_PRICING = "official_pricing"
    OFFICIAL_DOCS = "official_docs"
    OFFICIAL_ABOUT = "official_about"
    OFFICIAL_CUSTOMERS = "official_customers"
    OFFICIAL_LEGAL = "official_legal"
    OFFICIAL_SECURITY = "official_security"
    VENDOR_MARKETING = "vendor_marketing"
    AUTHORIZED_DOCUMENT = "authorized_document"
    AUTHORIZED_GITHUB = "authorized_github"
    PUBLIC_REGISTRY = "public_registry"
    CUSTOMER_FEEDBACK = "customer_feedback"
    THIRD_PARTY_REVIEW = "third_party_review"


class AssertionOrigin(StrEnum):
    DECLARED = "declared"
    DOCUMENTED = "documented"
    ADVERTISED = "advertised"
    INFERRED = "inferred"
    OBSERVED = "observed"


class ClaimStatus(StrEnum):
    VERIFIED = "verified"
    SUPPORTED = "supported"
    INFERRED = "inferred"
    CONTRADICTED = "contradicted"
    UNKNOWN = "unknown"


class VerificationLevel(StrEnum):
    NOT_INDEPENDENTLY_VERIFIED = "not_independently_verified"
    INTERNALLY_CONSISTENT = "internally_consistent"
    CONFLICTS_DETECTED = "conflicts_detected"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"


class AgentActionType(StrEnum):
    REQUEST_EVIDENCE = "request_evidence"
    REEVALUATE_EVIDENCE = "reevaluate_evidence"
    EMIT_CLAIMS = "emit_claims"
    EMIT_CONTRADICTIONS = "emit_contradictions"
    REQUEST_VERIFICATION = "request_verification"
    ABSTAIN = "abstain"
    COMPLETE = "complete"


class TaskState(StrEnum):
    PENDING = "pending"
    READY = "ready"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


class SourceReliability(StrEnum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
    UNVERIFIED = "unverified"


SOURCE_ORIGIN_RELIABILITY: dict[SourceOrigin, SourceReliability] = {
    SourceOrigin.PUBLIC_REGISTRY: SourceReliability.HIGH,
    SourceOrigin.OFFICIAL_DOCS: SourceReliability.HIGH,
    SourceOrigin.OFFICIAL_PRICING: SourceReliability.HIGH,
    SourceOrigin.OFFICIAL_LEGAL: SourceReliability.HIGH,
    SourceOrigin.OFFICIAL_SECURITY: SourceReliability.HIGH,
    SourceOrigin.AUTHORIZED_DOCUMENT: SourceReliability.HIGH,
    SourceOrigin.AUTHORIZED_GITHUB: SourceReliability.HIGH,
    SourceOrigin.OFFICIAL_WEBSITE: SourceReliability.MEDIUM,
    SourceOrigin.OFFICIAL_ABOUT: SourceReliability.MEDIUM,
    SourceOrigin.OFFICIAL_CUSTOMERS: SourceReliability.MEDIUM,
    SourceOrigin.CUSTOMER_FEEDBACK: SourceReliability.MEDIUM,
    SourceOrigin.THIRD_PARTY_REVIEW: SourceReliability.MEDIUM,
    SourceOrigin.VENDOR_MARKETING: SourceReliability.LOW,
}


@dataclass(frozen=True)
class BusinessInput:
    """Authorized analysis request for a single business."""

    tenant_id: str
    run_id: str
    business_name: str
    official_website: str | None = None
    description: str | None = None
    objectives: tuple[str, ...] = ()
    authorized_domains: tuple[str, ...] = ()
    authorized_subsidiary_domains: tuple[str, ...] = ()
    github_repos: tuple[str, ...] = ()
    authorized_documents: tuple[dict[str, Any], ...] = ()
    product_info: tuple[dict[str, Any], ...] = ()
    customer_info: tuple[dict[str, Any], ...] = ()
    operational_info: tuple[dict[str, Any], ...] = ()

    def validate(self) -> None:
        for name, val in (
            ("tenant_id", self.tenant_id),
            ("run_id", self.run_id),
            ("business_name", self.business_name),
        ):
            if not isinstance(val, str) or not val.strip():
                raise ValueError(f"missing required field: {name}")


@dataclass(frozen=True)
class EvidenceSection:
    """Immutable snapshot of a single extracted document section."""

    tenant_id: str
    run_id: str
    section_id: str
    document_id: str
    origin: SourceOrigin
    text: str
    sha256: str
    section_type: str = "narrative"
    heading_path: tuple[str, ...] = ()
    metadata: dict[str, Any] = field(default_factory=dict)
    raw_document_sha256: str | None = None
    transform_version: str = "extract-v2"

    @classmethod
    def create(
        cls,
        tenant_id: str,
        run_id: str,
        section_id: str,
        document_id: str,
        origin: SourceOrigin | str,
        text: str,
        section_type: str = "narrative",
        heading_path: tuple[str, ...] = (),
        metadata: dict[str, Any] | None = None,
        raw_document_sha256: str | None = None,
        transform_version: str = "extract-v2",
    ) -> EvidenceSection:
        parsed_origin = origin if isinstance(origin, SourceOrigin) else SourceOrigin(origin)
        return cls(
            tenant_id=tenant_id,
            run_id=run_id,
            section_id=section_id,
            document_id=document_id,
            origin=parsed_origin,
            text=text,
            sha256=sha256_text(text),
            section_type=section_type,
            heading_path=tuple(heading_path),
            metadata=dict(metadata or {}),
            raw_document_sha256=raw_document_sha256,
            transform_version=transform_version,
        )

    def check(self) -> None:
        for val in (self.tenant_id, self.run_id, self.section_id, self.document_id, self.text):
            if not isinstance(val, str) or not val.strip():
                raise ValueError("missing section field")
        if self.sha256 != sha256_text(self.text):
            raise ValueError("snapshot digest mismatch")


@dataclass(frozen=True)
class RegisteredEvidence:
    """Manifest-bound evidence record tying content digest to provenance metadata."""

    section: EvidenceSection
    subject: str
    validity_period: str
    source_family: str
    source_url: str
    source_type: str
    retrieved_at: str
    published_at: str | None = None
    lineage_parent_id: str | None = None

    def check(self) -> None:
        self.section.check()
        for val in (
            self.subject,
            self.validity_period,
            self.source_family,
            self.source_url,
            self.source_type,
            self.retrieved_at,
        ):
            if not isinstance(val, str) or not val.strip():
                raise ValueError("missing registered evidence metadata")

    def canonical_payload(self) -> dict[str, Any]:
        return {
            "section": {
                "tenant_id": self.section.tenant_id,
                "run_id": self.section.run_id,
                "section_id": self.section.section_id,
                "document_id": self.section.document_id,
                "origin": self.section.origin.value,
                "sha256": self.section.sha256,
                "section_type": self.section.section_type,
                "heading_path": list(self.section.heading_path),
            },
            "subject": self.subject,
            "validity_period": self.validity_period,
            "source_family": self.source_family,
            "source_url": self.source_url,
            "source_type": self.source_type,
            "retrieved_at": self.retrieved_at,
            "published_at": self.published_at,
            "lineage_parent_id": self.lineage_parent_id,
        }


@dataclass(frozen=True)
class EvidenceAnchor:
    """Exact Unicode code-point span anchored to an immutable section snapshot."""

    tenant_id: str
    run_id: str
    section_id: str
    document_id: str
    section_sha256: str
    start_offset: int
    end_offset: int
    quote: str

    def check(self, section: EvidenceSection) -> None:
        section.check()
        if (
            self.tenant_id,
            self.run_id,
            self.section_id,
            self.document_id,
            self.section_sha256,
        ) != (
            section.tenant_id,
            section.run_id,
            section.section_id,
            section.document_id,
            section.sha256,
        ):
            raise ValueError("anchor identity mismatch")
        if (
            type(self.start_offset) is not int
            or type(self.end_offset) is not int
            or not 0 <= self.start_offset < self.end_offset <= len(section.text)
        ):
            raise ValueError("invalid Unicode code-point span")
        if not self.quote.strip() or section.text[self.start_offset : self.end_offset] != self.quote:
            raise ValueError("quote mismatch")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class ClaimScope:
    """Explicit claim scope preventing cross-product/region/currency/period conflation."""

    product: str | None = None
    plan: str | None = None
    region: str | None = None
    currency: str | None = None
    billing_period: str | None = None
    segment: str | None = None

    def to_dict(self) -> dict[str, str]:
        return {k: v for k, v in asdict(self).items() if v is not None}


@dataclass(frozen=True)
class EvidenceClaim:
    """Atomic, evidence-backed factual claim with full Section 13 provenance."""

    claim_id: str
    subject_entity: str
    predicate: str
    object_value: Any
    scope: ClaimScope
    units: str | None
    currency: str | None
    validity_period: str
    assertion_origin: AssertionOrigin
    source_url: str
    supporting_quote: str
    snapshot_id: str
    document_hash: str
    anchor: EvidenceAnchor
    source_type: str
    source_family: str
    source_lineage: tuple[str, ...]
    discovered_at: str
    published_at: str | None
    source_reliability: SourceReliability
    calibrated_confidence: float | None
    verification_status: ClaimStatus
    extractor_version: str
    supporting_evidence_ids: tuple[str, ...]
    refuting_evidence_ids: tuple[str, ...] = ()
    inference_rule_id: str | None = None
    agent_id: str = ""
    functional_verified: bool = False

    def scope_group_key(self) -> str:
        return canonical_json(
            [
                self.subject_entity.lower().strip(),
                self.predicate,
                self.scope.to_dict(),
                self.validity_period,
            ]
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "claim_id": self.claim_id,
            "subject_entity": self.subject_entity,
            "predicate": self.predicate,
            "object_value": self.object_value,
            "scope": self.scope.to_dict(),
            "units": self.units,
            "currency": self.currency,
            "validity_period": self.validity_period,
            "assertion_origin": self.assertion_origin.value,
            "source_url": self.source_url,
            "supporting_quote": self.supporting_quote,
            "snapshot_id": self.snapshot_id,
            "document_hash": self.document_hash,
            "anchor": self.anchor.to_dict(),
            "source_type": self.source_type,
            "source_family": self.source_family,
            "source_lineage": list(self.source_lineage),
            "discovered_at": self.discovered_at,
            "published_at": self.published_at,
            "source_reliability": self.source_reliability.value,
            "calibrated_confidence": self.calibrated_confidence,
            "verification_status": self.verification_status.value,
            "extractor_version": self.extractor_version,
            "supporting_evidence_ids": list(self.supporting_evidence_ids),
            "refuting_evidence_ids": list(self.refuting_evidence_ids),
            "inference_rule_id": self.inference_rule_id,
            "agent_id": self.agent_id,
            "functional_verified": self.functional_verified,
        }


@dataclass(frozen=True)
class Contradiction:
    """Explicit record of conflicting evidence within overlapping scope and period."""

    contradiction_id: str
    subject_entity: str
    predicate: str
    scope: dict[str, str]
    validity_period: str
    claim_ids: tuple[str, ...]
    values: tuple[Any, ...]
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "contradiction_id": self.contradiction_id,
            "subject_entity": self.subject_entity,
            "predicate": self.predicate,
            "scope": self.scope,
            "validity_period": self.validity_period,
            "claim_ids": list(self.claim_ids),
            "values": list(self.values),
            "reason": self.reason,
        }


@dataclass(frozen=True)
class KGEntity:
    entity_id: str
    entity_type: str
    canonical_name: str
    aliases: tuple[str, ...] = ()
    attributes: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "entity_id": self.entity_id,
            "entity_type": self.entity_type,
            "canonical_name": self.canonical_name,
            "aliases": list(self.aliases),
            "attributes": self.attributes,
        }


@dataclass(frozen=True)
class KGRelationship:
    relationship_id: str
    source_entity_id: str
    relation_type: str
    target_entity_id: str
    evidence_claim_ids: tuple[str, ...]
    validity_period: str
    conflicting: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "relationship_id": self.relationship_id,
            "source_entity_id": self.source_entity_id,
            "relation_type": self.relation_type,
            "target_entity_id": self.target_entity_id,
            "evidence_claim_ids": list(self.evidence_claim_ids),
            "validity_period": self.validity_period,
            "conflicting": self.conflicting,
        }


@dataclass(frozen=True)
class FollowupRequest:
    """Bounded follow-up acquisition or investigation task requested by an agent."""

    requesting_agent: str
    target_agent: str
    evidence_kind: str
    reason: str
    priority: int = 50
    target_url: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class AgentAction:
    """Auditable decision emitted by a production agent."""

    agent_id: str
    action_type: AgentActionType
    reason: str
    payload: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "agent_id": self.agent_id,
            "action_type": self.action_type.value,
            "reason": self.reason,
            "payload": self.payload,
        }
