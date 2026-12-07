"""Manifest-bound trusted evidence registry, exact Unicode anchoring, and temporal overlap."""

from __future__ import annotations

import re
from dataclasses import dataclass
from hmac import compare_digest
from typing import Any

from photon.engine01.contracts import (
    SOURCE_ORIGIN_RELIABILITY,
    AssertionOrigin,
    ClaimScope,
    ClaimStatus,
    EvidenceAnchor,
    EvidenceClaim,
    EvidenceSection,
    RegisteredEvidence,
    canonical_json,
    sha256_text,
    stable_id,
)

_YEAR_RANGE_RE = re.compile(r"^(\d{4})(?:-(\d{4}))?$")
_YEAR_QUARTER_RE = re.compile(r"^(\d{4})-Q([1-4])$")
_YEAR_MONTH_RE = re.compile(r"^(\d{4})-(\d{2})$")


def compute_manifest_digest(records: tuple[RegisteredEvidence, ...] | list[RegisteredEvidence]) -> str:
    """Compute canonical SHA-256 digest over sorted manifest-bound evidence records."""
    payloads = sorted((r.canonical_payload() for r in records), key=canonical_json)
    return sha256_text(canonical_json(payloads))


@dataclass(frozen=True)
class EvidenceManifest:
    """Controller-verified immutable evidence manifest for a single (tenant_id, run_id)."""

    tenant_id: str
    run_id: str
    records: tuple[RegisteredEvidence, ...]
    manifest_sha256: str
    by_section_id: dict[str, RegisteredEvidence]

    @classmethod
    def register(
        cls,
        tenant_id: str,
        run_id: str,
        records: list[RegisteredEvidence] | tuple[RegisteredEvidence, ...],
        expected_digest: str | None = None,
    ) -> EvidenceManifest:
        """Validate tenant/run binding, uniqueness, digests, and optional controller trust root."""
        rec_tuple = tuple(records)
        actual_digest = compute_manifest_digest(rec_tuple)
        if expected_digest is not None and (
            not isinstance(expected_digest, str) or not compare_digest(actual_digest, expected_digest)
        ):
            raise ValueError("manifest does not match trusted controller digest")

        registry: dict[str, RegisteredEvidence] = {}
        for rec in rec_tuple:
            rec.check()
            s = rec.section
            if (s.tenant_id, s.run_id) != (tenant_id, run_id):
                raise ValueError("registered tenant/run mismatch")
            if s.section_id in registry and rec != registry[s.section_id]:
                raise ValueError(f"conflicting registered identity: {s.section_id}")
            registry[s.section_id] = rec

        ordered = tuple(registry[k] for k in sorted(registry))
        return cls(
            tenant_id=tenant_id,
            run_id=run_id,
            records=ordered,
            manifest_sha256=actual_digest,
            by_section_id=registry,
        )

    def verify_replay(self, sections: list[EvidenceSection] | tuple[EvidenceSection, ...]) -> None:
        """Verify an exact complete replay with zero missing, extra, or altered sections."""
        seen: dict[str, EvidenceSection] = {}
        for s in sections:
            s.check()
            reg = self.by_section_id.get(s.section_id)
            if reg is None or s != reg.section:
                raise ValueError(f"unregistered or altered section: {s.section_id}")
            seen[s.section_id] = s
        if set(seen) != set(self.by_section_id):
            raise ValueError("incomplete manifest replay")


def build_anchor(section: EvidenceSection, start: int, end: int) -> EvidenceAnchor:
    """Create and validate a Unicode code-point anchor on an immutable section."""
    quote = section.text[start:end]
    anchor = EvidenceAnchor(
        tenant_id=section.tenant_id,
        run_id=section.run_id,
        section_id=section.section_id,
        document_id=section.document_id,
        section_sha256=section.sha256,
        start_offset=start,
        end_offset=end,
        quote=quote,
    )
    anchor.check(section)
    return anchor


def build_claim(
    rec: RegisteredEvidence,
    *,
    subject_entity: str,
    predicate: str,
    object_value: Any,
    start: int,
    end: int,
    agent_id: str,
    extractor_version: str,
    assertion_origin: AssertionOrigin,
    scope: ClaimScope | None = None,
    units: str | None = None,
    currency: str | None = None,
    calibrated_confidence: float | None = None,
    verification_status: ClaimStatus = ClaimStatus.SUPPORTED,
    inference_rule_id: str | None = None,
    functional_verified: bool = False,
) -> EvidenceClaim:
    """Construct a fully provenance-bound claim; never permits VERIFIED from vendor marketing."""
    anchor = build_anchor(rec.section, start, end)
    reliability = SOURCE_ORIGIN_RELIABILITY[rec.section.origin]

    # Hard provenance rule: vendor advertising/marketing can NEVER establish VERIFIED status
    status = verification_status
    if status == ClaimStatus.VERIFIED:
        status = ClaimStatus.SUPPORTED

    lineage = (
        (rec.lineage_parent_id, rec.section.section_id)
        if rec.lineage_parent_id
        else (rec.section.section_id,)
    )
    claim_scope = scope or ClaimScope()
    claim_id = stable_id(
        "clm",
        rec.section.tenant_id,
        rec.section.run_id,
        subject_entity.lower().strip(),
        predicate,
        object_value,
        claim_scope.to_dict(),
        rec.validity_period,
        rec.section.section_id,
        start,
        end,
    )
    return EvidenceClaim(
        claim_id=claim_id,
        subject_entity=subject_entity,
        predicate=predicate,
        object_value=object_value,
        scope=claim_scope,
        units=units,
        currency=currency,
        validity_period=rec.validity_period,
        assertion_origin=assertion_origin,
        source_url=rec.source_url,
        supporting_quote=anchor.quote,
        snapshot_id=stable_id("snap", rec.section.document_id, rec.section.sha256),
        document_hash=rec.section.sha256,
        anchor=anchor,
        source_type=rec.source_type,
        source_family=rec.source_family,
        source_lineage=lineage,
        discovered_at=rec.retrieved_at,
        published_at=rec.published_at,
        source_reliability=reliability,
        calibrated_confidence=calibrated_confidence,
        verification_status=status,
        extractor_version=extractor_version,
        supporting_evidence_ids=(rec.section.section_id,),
        inference_rule_id=inference_rule_id,
        agent_id=agent_id,
        functional_verified=functional_verified,
    )


def _word_shingles(text: str, k: int = 4) -> frozenset[str]:
    tokens = re.findall(r"[a-z0-9]+", text.lower())
    if len(tokens) < k:
        return frozenset({" ".join(tokens)}) if tokens else frozenset()
    return frozenset(" ".join(tokens[i : i + k]) for i in range(len(tokens) - k + 1))


def _jaccard(a: frozenset[str], b: frozenset[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def count_independent_sources(claims: list[EvidenceClaim] | tuple[EvidenceClaim, ...]) -> int:
    """Count truly independent source families, collapsing exact & near-duplicate syndicated quotes."""
    independent_keys: set[tuple[str, str]] = set()
    seen_quote_hashes: set[str] = set()
    seen_shingles: list[frozenset[str]] = []

    for c in claims:
        norm_quote = re.sub(r"\s+", " ", c.supporting_quote.lower()).strip()
        quote_sig = sha256_text(norm_quote)
        if quote_sig in seen_quote_hashes:
            continue
        shingles = _word_shingles(norm_quote)
        if shingles and any(_jaccard(shingles, prev) >= 0.75 for prev in seen_shingles):
            continue
        seen_quote_hashes.add(quote_sig)
        if shingles:
            seen_shingles.append(shingles)
        root_lineage = c.source_lineage[0] if c.source_lineage else c.source_family
        independent_keys.add((c.source_family.lower().strip(), root_lineage))
    return len(independent_keys)


def _period_interval(period: str) -> tuple[tuple[int, int], tuple[int, int]] | None:
    """Convert YYYY, YYYY-YYYY, YYYY-Qn, or YYYY-MM into inclusive (year, month) interval."""
    p = period.strip()
    if m := _YEAR_RANGE_RE.fullmatch(p):
        y1 = int(m.group(1))
        y2 = int(m.group(2)) if m.group(2) else y1
        return ((y1, 1), (y2, 12))
    if m := _YEAR_QUARTER_RE.fullmatch(p):
        y, q = int(m.group(1)), int(m.group(2))
        return ((y, (q - 1) * 3 + 1), (y, q * 3))
    if m := _YEAR_MONTH_RE.fullmatch(p):
        y, mo = int(m.group(1)), int(m.group(2))
        if 1 <= mo <= 12:
            return ((y, mo), (y, mo))
    return None


def periods_overlap(p1: str, p2: str) -> bool:
    """Return True iff two temporal validity periods represent overlapping time intervals."""
    if p1.strip().lower() == p2.strip().lower():
        return True
    i1 = _period_interval(p1)
    i2 = _period_interval(p2)
    if i1 is None or i2 is None:
        return p1.strip().lower() == p2.strip().lower()
    return i1[0] <= i2[1] and i2[0] <= i1[1]
