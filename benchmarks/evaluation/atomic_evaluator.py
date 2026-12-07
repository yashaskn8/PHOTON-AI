"""Strict, non-inflating, zero-survivorship-bias atomic evaluator for Photon Engine 01."""

from __future__ import annotations

import platform
import re
import shutil
import subprocess
import sys
from typing import Any

from photon.engine01.contracts import canonical_json, sha256_text
from photon.engine01.intelligence.models import (
    brier_score,
    expected_calibration_error,
    reliability_bins,
)
from photon.engine01.security.url_guard import normalize_domain, registrable_domain

EVALUATOR_VERSION = "atomic-v2"
_LEGAL_SUFFIX_RE = re.compile(
    r"\b(?:inc|incorporated|llc|ltd|limited|corp|corporation|gmbh|plc|sa|s\.a|ag|bv|b\.v|group|holdings|co|company|nv|n\.v|se|asa|ab|oyj)\.?\b",
    re.IGNORECASE,
)
_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")


def normalize_name(name: str) -> str:
    """Canonical normalized business name for strict exact/alias matching (NO first-word shortcuts)."""
    cleaned = _NON_ALNUM_RE.sub(" ", name.lower()).strip()
    return cleaned


def strip_legal_suffixes(name: str) -> str:
    stripped = _LEGAL_SUFFIX_RE.sub(" ", name)
    return _NON_ALNUM_RE.sub(" ", stripped.lower()).strip() or normalize_name(name)


def safe_div(num: int | float, den: int | float) -> float | None:
    """Return rounded ratio or None when denominator is zero (NEVER inflate to 1.0)."""
    if den <= 0:
        return None
    return round(float(num) / float(den), 4)


def safe_prf(tp: int, fp: int, fn: int) -> dict[str, float | int | None]:
    prec = safe_div(tp, tp + fp)
    rec = safe_div(tp, tp + fn)
    f1: float | None
    if prec is None or rec is None:
        f1 = None
    elif (prec + rec) == 0.0:
        f1 = 0.0
    else:
        f1 = round(2.0 * prec * rec / (prec + rec), 4)
    return {
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "precision": prec,
        "recall": rec,
        "f1": f1,
    }


def _macro_f1(per_label_counts: dict[str, list[int]]) -> float | None:
    scores: list[float] = []
    for _lbl, (tp, fp, fn) in sorted(per_label_counts.items()):
        if tp + fp + fn == 0:
            continue
        p = tp / (tp + fp) if (tp + fp) > 0 else 0.0
        r = tp / (tp + fn) if (tp + fn) > 0 else 0.0
        scores.append((2.0 * p * r / (p + r)) if (p + r) > 0 else 0.0)
    if not scores:
        return None
    return round(sum(scores) / len(scores), 4)


def check_strict_identity(
    resolved_identities: list[str],
    official_domains: list[str],
    *,
    expected_name: str,
    expected_aliases: list[str] | tuple[str, ...] = (),
    expected_legal_names: list[str] | tuple[str, ...] = (),
    expected_domain: str | None = None,
) -> dict[str, Any]:
    """Strict exact normalized name + alias + legal name + domain check (rejects first-word spoofing)."""
    acceptable_exact = {
        normalize_name(x)
        for x in (expected_name, *expected_aliases, *expected_legal_names)
        if x and x.strip()
    }
    acceptable_stripped = {
        strip_legal_suffixes(x)
        for x in (expected_name, *expected_aliases, *expected_legal_names)
        if x and x.strip()
    }

    non_unknown = [str(r).strip() for r in resolved_identities if str(r).strip().lower() != "unknown"]
    name_matched = False
    matched_by = "none"
    for cand in non_unknown:
        cn = normalize_name(cand)
        cs = strip_legal_suffixes(cand)
        if cn in acceptable_exact:
            name_matched = True
            matched_by = "exact_normalized"
            break
        if cs and cs in acceptable_stripped:
            name_matched = True
            matched_by = "legal_suffix_normalized"
            break

    domain_matched: bool | None = None
    if expected_domain:
        exp_dom = normalize_domain(expected_domain)
        exp_reg = registrable_domain(expected_domain)
        obs_doms = {normalize_domain(d) for d in official_domains if d}
        obs_regs = {registrable_domain(d) for d in official_domains if d}
        domain_matched = (exp_dom in obs_doms) or (bool(exp_reg) and exp_reg in obs_regs)

    if expected_name.lower() == "unknown":
        overall = len(non_unknown) == 0
    else:
        overall = name_matched and (domain_matched if domain_matched is not None else True)

    return {
        "exact_match": overall,
        "name_matched": name_matched,
        "matched_by": matched_by,
        "domain_matched": domain_matched,
        "observed_identities": non_unknown,
    }


def audit_claims_all_statuses(claims: list[dict[str, Any]]) -> dict[str, Any]:
    """Audit atomic evidence attribution across ALL claim statuses (supported/inferred/contradicted/verified)."""
    by_status: dict[str, int] = {}
    unsupported_all = 0
    unsupported_by_status: dict[str, int] = {}
    invalid_verified = 0

    for c in claims:
        status = str(c.get("verification_status", "unknown")).lower()
        by_status[status] = by_status.get(status, 0) + 1
        if status == "verified":
            invalid_verified += 1

        quote = str(c.get("supporting_quote") or "").strip()
        doc_hash = str(c.get("document_hash") or "").strip()
        source_url = str(c.get("source_url") or "").strip()
        anchor = c.get("anchor")
        anchor_ok = (
            isinstance(anchor, dict)
            and bool(anchor.get("section_id"))
            and bool(anchor.get("section_sha256"))
            and isinstance(anchor.get("start_offset"), int)
            and isinstance(anchor.get("end_offset"), int)
            and anchor["end_offset"] > anchor["start_offset"]
        )
        if not (quote and doc_hash and source_url and anchor_ok):
            unsupported_all += 1
            unsupported_by_status[status] = unsupported_by_status.get(status, 0) + 1

    total = len(claims)
    return {
        "total_claims": total,
        "by_status": dict(sorted(by_status.items())),
        "unsupported_claims_all_statuses": unsupported_all,
        "unsupported_by_status": dict(sorted(unsupported_by_status.items())),
        "unsupported_claim_rate_all_statuses": safe_div(unsupported_all, total),
        "evidence_attribution_accuracy_all_statuses": safe_div(total - unsupported_all, total),
        "unauthorized_verified_claims": invalid_verified,
    }


def evaluate_business_profile(
    profile: dict[str, Any],
    gt_case: dict[str, Any],
) -> dict[str, Any]:
    """Evaluate a single Engine 01 profile strictly against frozen ground truth."""
    crawl = profile.get("evidence_coverage", {}).get("crawl_summary", {})
    telemetry = crawl.get("telemetry", {}) if isinstance(crawl, dict) else {}
    pages_fetched = int(crawl.get("pages_fetched", 0)) if isinstance(crawl, dict) else 0
    registered_sections = int(profile.get("evidence_coverage", {}).get("registered_sections", 0))
    # Distinguish website reachability (at least 1 HTTP 200 HTML page or offline registered evidence)
    reachable = pages_fetched > 0 or (registered_sections > 0 and not crawl)

    # 1. Strict identity
    id_block = profile.get("business_identity", {})
    id_eval = check_strict_identity(
        list(id_block.get("resolved_identities", [])),
        list(id_block.get("official_domains", [])),
        expected_name=str(gt_case.get("expected_identity") or gt_case["business_name"]),
        expected_aliases=gt_case.get("expected_aliases", ()),
        expected_legal_names=gt_case.get("expected_legal_names", ()),
        expected_domain=gt_case.get("official_website"),
    )

    # 2. Strict single primary industry + separate secondary industry + hierarchical subindustry
    ind_block = profile.get("industry", {})
    pred_prim_obj = ind_block.get("primary")
    pred_primary = pred_prim_obj.get("code") if isinstance(pred_prim_obj, dict) else "unknown"
    pred_secondaries = {
        s.get("code") for s in ind_block.get("secondary", []) if isinstance(s, dict) and s.get("code")
    }
    pred_sub_obj = ind_block.get("subindustry")
    pred_sub = pred_sub_obj.get("code") if isinstance(pred_sub_obj, dict) else "unknown"

    exp_primary = str(gt_case.get("expected_primary_industry", "unknown"))
    exp_secondaries = set(gt_case.get("expected_secondary_industries", []))
    exp_sub = str(gt_case.get("expected_subindustry", "unknown"))

    primary_is_unknown_gt = exp_primary == "unknown"
    primary_hit = (pred_primary == "unknown") if primary_is_unknown_gt else (pred_primary == exp_primary)
    primary_conf = ind_block.get("calibrated_confidence")

    sec_tp = len(pred_secondaries & exp_secondaries)
    sec_fp = len(pred_secondaries - exp_secondaries)
    sec_fn = len(exp_secondaries - pred_secondaries)

    sub_hit: bool | None = None
    if exp_sub != "unknown":
        sub_hit = pred_sub == exp_sub

    # 3. Business models (multilabel + exact match)
    pred_bm = {str(x) for x in profile.get("business_models", []) if str(x) != "unknown"}
    exp_bm = {str(x) for x in gt_case.get("expected_business_models", []) if str(x) != "unknown"}
    bm_tp = len(pred_bm & exp_bm)
    bm_fp = len(pred_bm - exp_bm)
    bm_fn = len(exp_bm - pred_bm)
    bm_exact = (pred_bm == exp_bm) if exp_bm else None

    # 4. Revenue models (strict — no overinference)
    pred_rev = {str(x) for x in profile.get("revenue_models", []) if str(x) != "unknown"}
    exp_rev = {str(x) for x in gt_case.get("expected_revenue_models", []) if str(x) != "unknown"}
    rev_tp = len(pred_rev & exp_rev)
    rev_fp = len(pred_rev - exp_rev)
    rev_fn = len(exp_rev - pred_rev)

    # 5. Pricing honesty (custom/undisclosed vs hallucinated prices)
    exp_pricing = gt_case.get("expected_pricing_model")
    pred_pricing = str(profile.get("pricing_model", "unknown"))
    advertised_prices = list(profile.get("pricing_structures", []))
    pricing_hallucinated = bool(
        exp_pricing in ("custom_enterprise_undisclosed", "unknown") and len(advertised_prices) > 0
    )
    pricing_correct: bool | None = None
    if exp_pricing:
        if exp_pricing == "custom_enterprise_undisclosed":
            pricing_correct = (not pricing_hallucinated) and pred_pricing in (
                "custom_enterprise_undisclosed",
                "unknown",
            )
        else:
            pricing_correct = pred_pricing == exp_pricing

    # 6. AI capability accuracy (if expected_has_documented_ai specified)
    exp_ai = gt_case.get("expected_has_documented_ai")
    pred_ai = len(profile.get("existing_ai_capabilities", {}).get("capabilities", [])) > 0
    ai_match: bool | None = (pred_ai == bool(exp_ai)) if exp_ai is not None else None

    # 7. Contradiction detection (if expected_has_contradiction specified)
    exp_ctr = gt_case.get("expected_has_contradiction")
    pred_ctr = len(profile.get("contradictions", [])) > 0
    ctr_match: bool | None = (pred_ctr == bool(exp_ctr)) if exp_ctr is not None else None

    # 8. Atomic claim attribution across ALL statuses
    claims = list(profile.get("claims", []))
    claim_audit = audit_claims_all_statuses(claims)

    # 9. Separated coverage (attempted vs evidence-backed vs inferred vs contradicted vs correct)
    cov_block = profile.get("evidence_coverage", {})
    attempted_cov = float(cov_block.get("dimension_coverage_ratio", 0.0))
    ev_backed_cov = float(cov_block.get("evidence_backed_coverage", 0.0))
    inferred_cov = float(cov_block.get("inferred_coverage", 0.0))
    contradicted_cov = float(cov_block.get("contradicted_coverage", 0.0))

    # Correctness-weighted core-field coverage on answerable GT fields
    answerable_checks: list[bool] = [id_eval["exact_match"]]
    if not primary_is_unknown_gt:
        answerable_checks.append(primary_hit)
    if exp_sub != "unknown" and sub_hit is not None:
        answerable_checks.append(sub_hit)
    if exp_bm:
        answerable_checks.append(bm_tp > 0 and bm_fp == 0)
    if pricing_correct is not None:
        answerable_checks.append(pricing_correct)
    if ai_match is not None:
        answerable_checks.append(ai_match)
    correct_coverage = safe_div(sum(1 for x in answerable_checks if x), len(answerable_checks))

    # 10. Knowledge Graph structural + semantic entity/relationship evaluation
    kg = profile.get("knowledge_graph", {})
    kg_valid = bool(kg.get("integrity_valid", False))
    kg_entities = {
        strip_legal_suffixes(str(e.get("canonical_name", "")))
        for e in kg.get("entities", [])
        if e.get("canonical_name")
    }
    kg_rels = {
        str(r.get("relation_type", ""))
        for r in kg.get("relationships", [])
        if r.get("relation_type")
    }
    exp_kg_entities = {
        strip_legal_suffixes(str(x))
        for x in gt_case.get("expected_kg_entities", [])
        if x
    }
    exp_kg_rel_types = set(gt_case.get("expected_kg_relation_types", []))
    kg_ent_tp = len(kg_entities & exp_kg_entities)
    kg_ent_fn = len(exp_kg_entities - kg_entities)
    kg_rel_tp = len(kg_rels & exp_kg_rel_types)
    kg_rel_fn = len(exp_kg_rel_types - kg_rels)

    # 11. Unknown-field handling accuracy
    unknown_checks: list[bool] = []
    if primary_is_unknown_gt:
        unknown_checks.append(pred_primary == "unknown")
    if exp_pricing == "unknown":
        unknown_checks.append(pred_pricing == "unknown" and not advertised_prices)
    for unk_field in gt_case.get("expected_unknown_fields", []):
        unknown_checks.append(unk_field in profile.get("missing_information", []))

    return {
        "id": gt_case.get("id", gt_case["business_name"]),
        "business_name": gt_case["business_name"],
        "official_website": gt_case.get("official_website"),
        "reachable": reachable,
        "pages_fetched": pages_fetched,
        "registered_sections": registered_sections,
        "analytical_status": profile.get("analytical_status", "unknown"),
        "verification_status": profile.get("verification_status", "unknown"),
        "identity": id_eval,
        "primary_industry": {
            "expected": exp_primary,
            "predicted": pred_primary,
            "hit": primary_hit,
            "calibrated_confidence": primary_conf,
            "is_unknown_gt": primary_is_unknown_gt,
        },
        "secondary_industry": {
            "expected": sorted(exp_secondaries),
            "predicted": sorted(pred_secondaries),
            **safe_prf(sec_tp, sec_fp, sec_fn),
        },
        "subindustry": {
            "expected": exp_sub,
            "predicted": pred_sub,
            "hit": sub_hit,
        },
        "business_models": {
            "expected": sorted(exp_bm),
            "predicted": sorted(pred_bm),
            "exact_match": bm_exact,
            **safe_prf(bm_tp, bm_fp, bm_fn),
        },
        "revenue_models": {
            "expected": sorted(exp_rev),
            "predicted": sorted(pred_rev),
            **safe_prf(rev_tp, rev_fp, rev_fn),
        },
        "pricing": {
            "expected": exp_pricing,
            "predicted": pred_pricing,
            "hallucinated_unit_prices": pricing_hallucinated,
            "correct": pricing_correct,
        },
        "ai_capability": {
            "expected_has_ai": exp_ai,
            "predicted_has_ai": pred_ai,
            "match": ai_match,
        },
        "contradictions": {
            "expected_has_contradiction": exp_ctr,
            "predicted_has_contradiction": pred_ctr,
            "count": len(profile.get("contradictions", [])),
            "match": ctr_match,
        },
        "claims": claim_audit,
        "coverage": {
            "attempted": round(attempted_cov, 4),
            "evidence_backed": round(ev_backed_cov, 4),
            "inferred": round(inferred_cov, 4),
            "contradicted": round(contradicted_cov, 4),
            "correct_answerable_fields": correct_coverage,
        },
        "unknown_handling": {
            "checks": len(unknown_checks),
            "correct": sum(1 for x in unknown_checks if x),
            "accuracy": safe_div(sum(1 for x in unknown_checks if x), len(unknown_checks)),
        },
        "knowledge_graph": {
            "integrity_valid": kg_valid,
            "entity_count": int(kg.get("entity_count", 0)),
            "relationship_count": int(kg.get("relationship_count", 0)),
            "expected_entities_recall": safe_div(kg_ent_tp, kg_ent_tp + kg_ent_fn),
            "expected_relation_types_recall": safe_div(kg_rel_tp, kg_rel_tp + kg_rel_fn),
        },
        "crawl_telemetry": telemetry,
    }


def _aggregate_subset(
    rows: list[dict[str, Any]],
    *,
    min_calibration_samples: int = 10,
) -> dict[str, Any]:
    n = len(rows)
    if n == 0:
        return {"business_count": 0, "metrics": None}

    id_hits = sum(1 for r in rows if r["identity"]["exact_match"])
    prim_rows = [r for r in rows if not r["primary_industry"]["is_unknown_gt"]]
    prim_hits = sum(1 for r in prim_rows if r["primary_industry"]["hit"])

    # Per-industry & per-subindustry macro-F1 counters
    prim_lbl: dict[str, list[int]] = {}
    for r in prim_rows:
        exp = r["primary_industry"]["expected"]
        pred = r["primary_industry"]["predicted"]
        prim_lbl.setdefault(exp, [0, 0, 0])
        if pred == exp:
            prim_lbl[exp][0] += 1
        else:
            prim_lbl[exp][2] += 1
            if pred != "unknown":
                prim_lbl.setdefault(pred, [0, 0, 0])[1] += 1

    sub_rows = [r for r in rows if r["subindustry"]["hit"] is not None]
    sub_hits = sum(1 for r in sub_rows if r["subindustry"]["hit"])
    sub_lbl: dict[str, list[int]] = {}
    for r in sub_rows:
        exp = r["subindustry"]["expected"]
        pred = r["subindustry"]["predicted"]
        sub_lbl.setdefault(exp, [0, 0, 0])
        if pred == exp:
            sub_lbl[exp][0] += 1
        else:
            sub_lbl[exp][2] += 1
            if pred != "unknown":
                sub_lbl.setdefault(pred, [0, 0, 0])[1] += 1

    # Secondary industry micro PRF
    sec_tp = sum(int(r["secondary_industry"]["tp"]) for r in rows)
    sec_fp = sum(int(r["secondary_industry"]["fp"]) for r in rows)
    sec_fn = sum(int(r["secondary_industry"]["fn"]) for r in rows)

    # Business model micro + macro F1 + exact match
    bm_tp = sum(int(r["business_models"]["tp"]) for r in rows)
    bm_fp = sum(int(r["business_models"]["fp"]) for r in rows)
    bm_fn = sum(int(r["business_models"]["fn"]) for r in rows)
    bm_exact_rows = [r for r in rows if r["business_models"]["exact_match"] is not None]
    bm_exact_hits = sum(1 for r in bm_exact_rows if r["business_models"]["exact_match"])
    bm_lbl: dict[str, list[int]] = {}
    for r in rows:
        exp_set = set(r["business_models"]["expected"])
        pred_set = set(r["business_models"]["predicted"])
        for lbl in exp_set | pred_set:
            c = bm_lbl.setdefault(lbl, [0, 0, 0])
            if lbl in exp_set and lbl in pred_set:
                c[0] += 1
            elif lbl in pred_set:
                c[1] += 1
            else:
                c[2] += 1

    # Revenue model micro PRF
    rev_tp = sum(int(r["revenue_models"]["tp"]) for r in rows)
    rev_fp = sum(int(r["revenue_models"]["fp"]) for r in rows)
    rev_fn = sum(int(r["revenue_models"]["fn"]) for r in rows)

    # Pricing
    pricing_rows = [r for r in rows if r["pricing"]["correct"] is not None]
    pricing_hits = sum(1 for r in pricing_rows if r["pricing"]["correct"])
    pricing_hallucinations = sum(1 for r in rows if r["pricing"]["hallucinated_unit_prices"])

    # AI capability
    ai_rows = [r for r in rows if r["ai_capability"]["match"] is not None]
    ai_tp = sum(1 for r in ai_rows if r["ai_capability"]["expected_has_ai"] and r["ai_capability"]["predicted_has_ai"])
    ai_fp = sum(1 for r in ai_rows if not r["ai_capability"]["expected_has_ai"] and r["ai_capability"]["predicted_has_ai"])
    ai_fn = sum(1 for r in ai_rows if r["ai_capability"]["expected_has_ai"] and not r["ai_capability"]["predicted_has_ai"])

    # Contradictions
    ctr_rows = [r for r in rows if r["contradictions"]["match"] is not None]
    ctr_tp = sum(1 for r in ctr_rows if r["contradictions"]["expected_has_contradiction"] and r["contradictions"]["predicted_has_contradiction"])
    ctr_fp = sum(1 for r in ctr_rows if not r["contradictions"]["expected_has_contradiction"] and r["contradictions"]["predicted_has_contradiction"])
    ctr_fn = sum(1 for r in ctr_rows if r["contradictions"]["expected_has_contradiction"] and not r["contradictions"]["predicted_has_contradiction"])

    # Claims across ALL statuses
    total_claims = sum(int(r["claims"]["total_claims"]) for r in rows)
    unsupported_all = sum(int(r["claims"]["unsupported_claims_all_statuses"]) for r in rows)
    unauth_verified = sum(int(r["claims"]["unauthorized_verified_claims"]) for r in rows)

    # Unknown handling
    unk_total = sum(int(r["unknown_handling"]["checks"]) for r in rows)
    unk_correct = sum(int(r["unknown_handling"]["correct"]) for r in rows)

    # KG integrity
    kg_valid_count = sum(1 for r in rows if r["knowledge_graph"]["integrity_valid"])

    # Coverage averages
    avg_attempted = round(sum(float(r["coverage"]["attempted"]) for r in rows) / n, 4)
    avg_ev_backed = round(sum(float(r["coverage"]["evidence_backed"]) for r in rows) / n, 4)
    avg_inferred = round(sum(float(r["coverage"]["inferred"]) for r in rows) / n, 4)
    avg_contradicted = round(sum(float(r["coverage"]["contradicted"]) for r in rows) / n, 4)
    corr_vals = [
        float(r["coverage"]["correct_answerable_fields"])
        for r in rows
        if r["coverage"]["correct_answerable_fields"] is not None
    ]
    avg_correct_cov = round(sum(corr_vals) / len(corr_vals), 4) if corr_vals else None

    # Calibration (ECE + Brier + 10-bin reliability diagram; explicit null when N < min_calibration_samples)
    cal_confs: list[float] = []
    cal_hits: list[int] = []
    for r in prim_rows:
        conf = r["primary_industry"]["calibrated_confidence"]
        if conf is not None:
            cal_confs.append(float(conf))
            cal_hits.append(1 if r["primary_industry"]["hit"] else 0)
    cal_sufficient = len(cal_confs) >= min_calibration_samples
    calibration_block: dict[str, Any] = {
        "scored_predictions": len(cal_confs),
        "min_required_samples": min_calibration_samples,
        "statistically_sufficient": cal_sufficient,
        "ece": expected_calibration_error(cal_confs, cal_hits) if cal_sufficient else None,
        "brier_score": brier_score(cal_confs, cal_hits) if cal_sufficient else None,
        "reliability_bins": reliability_bins(cal_confs, cal_hits, n_bins=10) if cal_confs else [],
        "raw_ece_small_sample": expected_calibration_error(cal_confs, cal_hits) if cal_confs else None,
        "raw_brier_small_sample": brier_score(cal_confs, cal_hits) if cal_confs else None,
    }

    return {
        "business_count": n,
        "reachable_count": sum(1 for r in rows if r["reachable"]),
        "reachability_rate": safe_div(sum(1 for r in rows if r["reachable"]), n),
        "metrics": {
            "identity_exact_accuracy": safe_div(id_hits, n),
            "primary_industry_accuracy": safe_div(prim_hits, len(prim_rows)),
            "primary_industry_macro_f1": _macro_f1(prim_lbl),
            "secondary_industry": safe_prf(sec_tp, sec_fp, sec_fn),
            "subindustry_accuracy": safe_div(sub_hits, len(sub_rows)),
            "subindustry_macro_f1": _macro_f1(sub_lbl),
            "business_model_micro": safe_prf(bm_tp, bm_fp, bm_fn),
            "business_model_macro_f1": _macro_f1(bm_lbl),
            "business_model_exact_match": safe_div(bm_exact_hits, len(bm_exact_rows)),
            "revenue_model_micro": safe_prf(rev_tp, rev_fp, rev_fn),
            "pricing_honesty_accuracy": safe_div(pricing_hits, len(pricing_rows)),
            "pricing_hallucination_count": pricing_hallucinations,
            "ai_capability": safe_prf(ai_tp, ai_fp, ai_fn),
            "contradiction": safe_prf(ctr_tp, ctr_fp, ctr_fn),
            "unknown_handling_accuracy": safe_div(unk_correct, unk_total),
            "total_claims_all_statuses": total_claims,
            "unsupported_claims_all_statuses": unsupported_all,
            "unsupported_claim_rate_all_statuses": safe_div(unsupported_all, total_claims),
            "evidence_attribution_accuracy_all_statuses": safe_div(
                total_claims - unsupported_all, total_claims
            ),
            "unauthorized_verified_claims": unauth_verified,
            "kg_integrity_rate": safe_div(kg_valid_count, n),
            "coverage_attempted_mean": avg_attempted,
            "coverage_evidence_backed_mean": avg_ev_backed,
            "coverage_inferred_mean": avg_inferred,
            "coverage_contradicted_mean": avg_contradicted,
            "coverage_correct_answerable_mean": avg_correct_cov,
            "calibration": calibration_block,
        },
    }


def _git_head_sha() -> str:
    git_exe = shutil.which("git")
    if not git_exe:
        return "unknown"
    try:
        res = subprocess.run(
            [git_exe, "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        return res.stdout.strip() or "unknown"
    except Exception:
        return "unknown"


def evaluate_suite(
    profiles_and_gt: list[tuple[dict[str, Any], dict[str, Any]]],
    *,
    classification: str,
    gt_sha256: str,
    config_metadata: dict[str, Any] | None = None,
    min_calibration_samples: int = 10,
) -> dict[str, Any]:
    """Produce dual all-business + conditional-on-reachable report with full provenance envelope."""
    per_business = [
        evaluate_business_profile(profile, gt) for profile, gt in profiles_and_gt
    ]
    reachable_rows = [r for r in per_business if r["reachable"]]
    unreachable_ids = [r["id"] for r in per_business if not r["reachable"]]

    return {
        "evaluator_version": EVALUATOR_VERSION,
        "benchmark_classification": classification,
        "provenance": {
            "commit_sha": _git_head_sha(),
            "gt_sha256": gt_sha256,
            "config_digest": sha256_text(canonical_json(config_metadata or {})),
            "config": config_metadata or {},
            "python_version": sys.version.split()[0],
            "os_platform": platform.platform(),
        },
        "summary_all_businesses_end_to_end": _aggregate_subset(
            per_business, min_calibration_samples=min_calibration_samples
        ),
        "summary_conditional_on_reachable": _aggregate_subset(
            reachable_rows, min_calibration_samples=min_calibration_samples
        ),
        "unreachable_businesses": unreachable_ids,
        "per_business": per_business,
    }
