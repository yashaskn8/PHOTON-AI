"""Unit and Hypothesis property-based tests for evidence manifests, anchors, and temporal logic."""

from __future__ import annotations

from dataclasses import replace

import pytest
from hypothesis import given
from hypothesis import strategies as st

from photon.engine01.contracts import (
    AssertionOrigin,
    ClaimScope,
    ClaimStatus,
    EvidenceSection,
    RegisteredEvidence,
    SourceOrigin,
    canonical_json,
)
from photon.engine01.evidence.registry import (
    EvidenceManifest,
    build_anchor,
    build_claim,
    compute_manifest_digest,
    count_independent_sources,
    periods_overlap,
)
from photon.engine01.verification.verifier import verify_and_aggregate_claims


def _make_record(
    sec_id: str,
    text: str,
    *,
    origin: SourceOrigin = SourceOrigin.OFFICIAL_PRICING,
    subject: str = "ProductA",
    period: str = "2026",
    source_family: str = "vendor",
    source_url: str = "https://acme.example/pricing",
    tenant: str = "t1",
    run: str = "r1",
) -> RegisteredEvidence:
    sec = EvidenceSection.create(tenant, run, sec_id, f"doc_{sec_id}", origin, text)
    return RegisteredEvidence(
        section=sec,
        subject=subject,
        validity_period=period,
        source_family=source_family,
        source_url=source_url,
        source_type="html",
        retrieved_at="2026-12-07T00:00:00+00:00",
    )


def test_manifest_rejects_tamper_origin_promotion_and_wrong_root() -> None:
    r1 = _make_record("s1", "Basic plan: USD 20 per month.")
    r2 = _make_record("s2", "Basic plan: USD 99 per month.", origin=SourceOrigin.VENDOR_MARKETING)
    digest = compute_manifest_digest([r1, r2])

    manifest = EvidenceManifest.register("t1", "r1", [r1, r2], expected_digest=digest)
    assert manifest.manifest_sha256 == digest
    manifest.verify_replay([r2.section, r1.section])

    # Origin promotion must fail manifest digest verification
    promoted = replace(r2, section=replace(r2.section, origin=SourceOrigin.OFFICIAL_PRICING))
    with pytest.raises(ValueError, match="trusted controller digest"):
        EvidenceManifest.register("t1", "r1", [r1, promoted], expected_digest=digest)

    # Wrong controller trust root must fail
    with pytest.raises(ValueError, match="trusted controller digest"):
        EvidenceManifest.register("t1", "r1", [r1, r2], expected_digest="0" * 64)

    # Altered section replay must fail
    with pytest.raises(ValueError, match="unregistered or altered"):
        manifest.verify_replay([r1.section, replace(r2.section, origin=SourceOrigin.OFFICIAL_PRICING)])


def test_temporal_overlap_and_scope_separation() -> None:
    assert periods_overlap("2026", "2026-Q2") is True
    assert periods_overlap("2026-01", "2026-Q1") is True
    assert periods_overlap("2025", "2026") is False
    assert periods_overlap("2026-Q1", "2026-Q3") is False
    assert periods_overlap("2024-2025", "2025-Q4") is True

    # Same product, different years -> NOT a contradiction
    r2025 = _make_record("s25", "Basic plan: USD 20 per month.", period="2025")
    r2026 = _make_record("s26", "Basic plan: USD 30 per month.", period="2026")
    manifest = EvidenceManifest.register("t1", "r1", [r2025, r2026])
    c1 = build_claim(
        r2025,
        subject_entity="ProductA",
        predicate="advertised_price",
        object_value="20",
        start=0,
        end=len(r2025.section.text),
        agent_id="A06",
        extractor_version="v1",
        assertion_origin=AssertionOrigin.DOCUMENTED,
        scope=ClaimScope(product="ProductA", plan="Basic", currency="USD", billing_period="month"),
    )
    c2 = build_claim(
        r2026,
        subject_entity="ProductA",
        predicate="advertised_price",
        object_value="30",
        start=0,
        end=len(r2026.section.text),
        agent_id="A06",
        extractor_version="v1",
        assertion_origin=AssertionOrigin.DOCUMENTED,
        scope=ClaimScope(product="ProductA", plan="Basic", currency="USD", billing_period="month"),
    )
    out = verify_and_aggregate_claims(manifest, [c1, c2])
    assert len(out.contradictions) == 0

    # Overlapping period (2026 vs 2026-Q2) with differing price -> CONTRADICTION!
    rq2 = _make_record("sq2", "Basic plan: USD 45 per month.", period="2026-Q2")
    manifest2 = EvidenceManifest.register("t1", "r1", [r2026, rq2])
    c3 = build_claim(
        rq2,
        subject_entity="ProductA",
        predicate="advertised_price",
        object_value="45",
        start=0,
        end=len(rq2.section.text),
        agent_id="A06",
        extractor_version="v1",
        assertion_origin=AssertionOrigin.DOCUMENTED,
        scope=ClaimScope(product="ProductA", plan="Basic", currency="USD", billing_period="month"),
    )
    out2 = verify_and_aggregate_claims(manifest2, [c2, c3])
    assert len(out2.contradictions) == 1
    assert all(c.verification_status == ClaimStatus.CONTRADICTED for c in out2.claims)


def test_duplicate_press_release_does_not_inflate_source_independence() -> None:
    quote = "Acme Corp launched CloudSync in 2026."
    r1 = _make_record("s1", quote, source_family="press_wire_a", source_url="https://wire-a.example/1")
    r2 = _make_record("s2", quote, source_family="press_wire_b", source_url="https://wire-b.example/2")
    c1 = build_claim(
        r1,
        subject_entity="Acme Corp",
        predicate="product_offering",
        object_value="CloudSync",
        start=0,
        end=len(quote),
        agent_id="A06",
        extractor_version="v1",
        assertion_origin=AssertionOrigin.DOCUMENTED,
    )
    c2 = build_claim(
        r2,
        subject_entity="Acme Corp",
        predicate="product_offering",
        object_value="CloudSync",
        start=0,
        end=len(quote),
        agent_id="A06",
        extractor_version="v1",
        assertion_origin=AssertionOrigin.DOCUMENTED,
    )
    assert count_independent_sources([c1, c2]) == 1


@given(
    text=st.text(
        alphabet=st.characters(blacklist_categories=("Cc", "Cs")),
        min_size=5,
        max_size=80,
    ).filter(lambda s: s.strip() != ""),
)
def test_property_unicode_anchor_roundtrip(text: str) -> None:
    sec = EvidenceSection.create("t", "r", "s1", "d1", SourceOrigin.AUTHORIZED_DOCUMENT, text)
    # Find non-whitespace slice
    stripped = text.strip()
    start = text.index(stripped)
    end = start + len(stripped)
    anc = build_anchor(sec, start, end)
    anc.check(sec)
    assert anc.quote == stripped


@given(
    y1=st.integers(min_value=2000, max_value=2030),
    y2=st.integers(min_value=2000, max_value=2030),
)
def test_property_temporal_overlap_symmetry(y1: int, y2: int) -> None:
    p1, p2 = str(y1), str(y2)
    assert periods_overlap(p1, p2) == periods_overlap(p2, p1)
    assert periods_overlap(p1, p2) == (y1 == y2)


@given(keys=st.dictionaries(st.text(min_size=1, max_size=10), st.integers(), max_size=10))
def test_property_canonical_json_order_invariance(keys: dict[str, int]) -> None:
    rev = dict(reversed(list(keys.items())))
    assert canonical_json(keys) == canonical_json(rev)
