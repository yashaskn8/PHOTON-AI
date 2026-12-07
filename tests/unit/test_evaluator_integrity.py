"""Adversarial evaluator integrity tests and automated zero-entity-leakage audit."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

from photon.engine01.security.url_guard import registrable_domain

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "benchmarks" / "evaluation"))

from atomic_evaluator import (  # noqa: E402  # type: ignore[import-not-found]
    audit_claims_all_statuses,
    check_strict_identity,
    evaluate_business_profile,
    evaluate_suite,
    safe_div,
    safe_prf,
)


def _sample_gt() -> dict[str, Any]:
    return {
        "id": "lr_test",
        "business_name": "Lloyd's Register",
        "expected_aliases": ["LR", "Lloyd's Register Group"],
        "expected_legal_names": ["Lloyd's Register Group Limited"],
        "official_website": "https://www.lr.org/",
        "expected_primary_industry": "professional_services",
        "expected_secondary_industries": ["transportation_logistics", "software_saas"],
        "expected_subindustry": "maritime_classification_assurance",
        "expected_business_models": ["B2B", "enterprise", "consulting", "SaaS"],
        "expected_pricing_model": "custom_enterprise_undisclosed",
        "expected_has_documented_ai": False,
    }


def _empty_profile() -> dict[str, Any]:
    return {
        "business_identity": {"resolved_identities": ["unknown"], "official_domains": []},
        "industry": {"primary": "unknown", "secondary": [], "subindustry": "unknown", "calibrated_confidence": None},
        "business_models": ["unknown"],
        "revenue_models": ["unknown"],
        "pricing_model": "unknown",
        "pricing_structures": [],
        "existing_ai_capabilities": {"capabilities": []},
        "contradictions": [],
        "claims": [],
        "missing_information": ["business_identity", "industry"],
        "evidence_coverage": {
            "dimension_coverage_ratio": 0.0,
            "evidence_backed_coverage": 0.0,
            "inferred_coverage": 0.0,
            "contradicted_coverage": 0.0,
            "registered_sections": 0,
            "crawl_summary": {"pages_fetched": 0},
        },
        "knowledge_graph": {"integrity_valid": True, "entity_count": 0, "relationship_count": 0},
    }


def test_empty_denominator_returns_none_never_one() -> None:
    assert safe_div(0, 0) is None
    prf = safe_prf(0, 0, 0)
    assert prf["precision"] is None
    assert prf["recall"] is None
    assert prf["f1"] is None


def test_first_word_spoofed_identity_rejected() -> None:
    res = check_strict_identity(
        ["Lloyd's Banking Group"],
        ["www.lr.org"],
        expected_name="Lloyd's Register",
        expected_aliases=["LR"],
        expected_legal_names=["Lloyd's Register Group Limited"],
        expected_domain="https://www.lr.org/",
    )
    assert res["name_matched"] is False
    assert res["exact_match"] is False


def test_exact_and_legal_suffix_identity_accepted() -> None:
    res = check_strict_identity(
        ["Lloyd's Register Group Limited"],
        ["www.lr.org"],
        expected_name="Lloyd's Register",
        expected_aliases=["LR"],
        expected_legal_names=["Lloyd's Register Group Limited"],
        expected_domain="https://www.lr.org/",
    )
    assert res["exact_match"] is True
    assert res["domain_matched"] is True


def test_empty_profile_cannot_achieve_inflated_scores() -> None:
    gt = _sample_gt()
    ev = evaluate_business_profile(_empty_profile(), gt)
    assert ev["reachable"] is False
    assert ev["identity"]["exact_match"] is False
    assert ev["primary_industry"]["hit"] is False
    assert ev["business_models"]["recall"] == 0.0
    assert ev["business_models"]["precision"] is None
    assert ev["coverage"]["evidence_backed"] == 0.0
    assert ev["coverage"]["attempted"] == 0.0


def test_all_hallucinated_profile_penalized_across_all_statuses() -> None:
    gt = _sample_gt()
    hallucinated = _empty_profile()
    hallucinated["evidence_coverage"]["registered_sections"] = 5
    hallucinated["evidence_coverage"]["crawl_summary"] = {"pages_fetched": 3}
    hallucinated["business_identity"] = {
        "resolved_identities": ["Lloyd's Fake Bank"],
        "official_domains": ["fake.example"],
    }
    hallucinated["industry"] = {
        "primary": {"code": "healthcare"},
        "secondary": [],
        "subindustry": {"code": "biotech"},
        "calibrated_confidence": 0.99,
    }
    hallucinated["business_models"] = ["B2C", "marketplace"]
    hallucinated["pricing_structures"] = [{"plan": "Pro", "amount": 99.0}]
    hallucinated["claims"] = [
        # Missing quote and anchor — INFERRED claim must still be audited as unsupported!
        {
            "verification_status": "inferred",
            "supporting_quote": "",
            "document_hash": "",
            "source_url": "",
            "anchor": {},
        },
        # Unauthorized VERIFIED claim
        {
            "verification_status": "verified",
            "supporting_quote": "abc",
            "document_hash": "h",
            "source_url": "https://fake.example",
            "anchor": {"section_id": "s1", "section_sha256": "x", "start_offset": 0, "end_offset": 3},
        },
    ]
    ev = evaluate_business_profile(hallucinated, gt)
    assert ev["identity"]["exact_match"] is False
    assert ev["primary_industry"]["hit"] is False
    assert ev["business_models"]["precision"] == 0.0
    assert ev["business_models"]["recall"] == 0.0
    assert ev["pricing"]["hallucinated_unit_prices"] is True
    assert ev["pricing"]["correct"] is False
    assert ev["claims"]["unsupported_claims_all_statuses"] == 1
    assert ev["claims"]["unauthorized_verified_claims"] == 1
    assert ev["claims"]["unsupported_claim_rate_all_statuses"] == 0.5


def test_all_contradicted_profile_cannot_inflate_evidence_backed_coverage() -> None:
    gt = _sample_gt()
    prof = _empty_profile()
    prof["evidence_coverage"] = {
        "dimension_coverage_ratio": 0.85,
        "evidence_backed_coverage": 0.0,
        "inferred_coverage": 0.0,
        "contradicted_coverage": 0.85,
        "registered_sections": 10,
        "crawl_summary": {"pages_fetched": 2},
    }
    ev = evaluate_business_profile(prof, gt)
    assert ev["coverage"]["attempted"] == 0.85
    assert ev["coverage"]["evidence_backed"] == 0.0
    assert ev["coverage"]["contradicted"] == 0.85


def test_dual_reporting_prevents_survivorship_bias() -> None:
    gt1 = _sample_gt()
    gt2 = {**_sample_gt(), "id": "unreachable_case", "business_name": "Unreachable Corp", "official_website": "https://unreachable.example/"}
    good_prof = _empty_profile()
    good_prof["evidence_coverage"]["registered_sections"] = 10
    good_prof["evidence_coverage"]["crawl_summary"] = {"pages_fetched": 5}
    good_prof["business_identity"] = {"resolved_identities": ["Lloyd's Register"], "official_domains": ["www.lr.org"]}
    good_prof["industry"]["primary"] = {"code": "professional_services"}
    good_prof["industry"]["subindustry"] = {"code": "maritime_classification_assurance"}
    good_prof["industry"]["calibrated_confidence"] = 0.88
    good_prof["business_models"] = ["B2B", "enterprise", "consulting", "SaaS"]

    report = evaluate_suite(
        [(good_prof, gt1), (_empty_profile(), gt2)],
        classification="TEST_SUITE",
        gt_sha256="abc123",
        min_calibration_samples=10,
    )
    all_m = report["summary_all_businesses_end_to_end"]["metrics"]
    reach_m = report["summary_conditional_on_reachable"]["metrics"]
    # All-business accuracy MUST drop to 0.5 when 1 of 2 is unreachable (no survivorship bias!)
    assert all_m["identity_exact_accuracy"] == 0.5
    assert all_m["primary_industry_accuracy"] == 0.5
    # Conditional on reachable reports 1.0 separately and explicitly lists unreachable IDs
    assert reach_m["identity_exact_accuracy"] == 1.0
    assert report["unreachable_businesses"] == ["unreachable_case"]
    # Calibration ECE must be null when N < 10
    assert all_m["calibration"]["statistically_sufficient"] is False
    assert all_m["calibration"]["ece"] is None
    assert all_m["calibration"]["brier_score"] is None


def test_audit_claims_catches_invalid_offsets() -> None:
    audit = audit_claims_all_statuses(
        [
            {
                "verification_status": "supported",
                "supporting_quote": "Valid quote",
                "document_hash": "abc",
                "source_url": "https://a.example",
                "anchor": {"section_id": "s1", "section_sha256": "h1", "start_offset": 10, "end_offset": 10},
            }
        ]
    )
    assert audit["unsupported_claims_all_statuses"] == 1
    assert audit["unsupported_claim_rate_all_statuses"] == 1.0


def test_zero_entity_leakage_between_ground_truth_and_runtime_code() -> None:
    """Automated guard ensuring zero benchmark business names/domains leak into training corpus or agents."""
    gt_dir = REPO_ROOT / "benchmarks" / "ground_truth"
    forbidden_terms: set[str] = set()
    for gt_file in sorted(gt_dir.glob("*.json")):
        data = json.loads(gt_file.read_text(encoding="utf-8"))
        cases = list(data.get("businesses", [])) + list(data.get("enterprises", []))
        if "business" in data and isinstance(data["business"], dict):
            cases.append(data["business"])
        if "business_name" in data:
            cases.append(data)
        for c in cases:
            bname = str(c.get("business_name") or c.get("canonical_name") or "").strip().lower()
            if len(bname) >= 4:
                forbidden_terms.add(bname)
            site = str(c.get("official_website") or "").strip()
            dom = registrable_domain(site) if site else ""
            if dom and "." in dom:
                forbidden_terms.add(dom)

    assert forbidden_terms, "expected frozen ground truth files to extract entity guard terms"

    code_paths = [
        REPO_ROOT / "src" / "photon" / "engine01" / "intelligence" / "training_corpus.py",
        *(REPO_ROOT / "src" / "photon" / "engine01" / "agents").glob("*.py"),
        REPO_ROOT / "resources" / "taxonomies" / "naics_photon.json",
    ]
    leaks: list[str] = []
    for path in code_paths:
        text = path.read_text(encoding="utf-8").lower()
        for term in sorted(forbidden_terms):
            if re.search(rf"\b{re.escape(term)}\b", text):
                leaks.append(f"{path.name}: leaked '{term}'")

    assert leaks == [], f"Benchmark entity leakage detected into runtime/training code: {leaks}"
