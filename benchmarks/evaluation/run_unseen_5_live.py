"""Run live zero-hint unseen generalization benchmark across 5 held-out B2B enterprises + evaluate."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import Any

# Allow direct script execution (`python benchmarks/evaluation/run_unseen_5_live.py`)
sys.path.insert(0, str(Path(__file__).resolve().parent))
from run_live_enterprise import run_single_live_business

from photon.engine01.contracts import canonical_json, sha256_text

REPO_ROOT = Path(__file__).resolve().parents[2]
GT_PATH = REPO_ROOT / "benchmarks" / "ground_truth" / "unseen_5_b2b_gt.json"
REPORTS_DIR = REPO_ROOT / "benchmarks" / "reports" / "unseen_live"


def _evaluate_enterprise(gt_item: dict[str, Any], report: dict[str, Any]) -> dict[str, Any]:
    prof = report.get("profile") or {}
    exp = gt_item["expected"]
    crawl = (prof.get("evidence_coverage") or {}).get("crawl_summary") or {}
    pages = int(crawl.get("pages_fetched", 0))
    claims = prof.get("claims") or []

    # Identity
    resolved = [str(x).lower() for x in (prof.get("business_identity") or {}).get("resolved_identities", [])]
    identity_hit = any(gt_item["business_name"].lower().split()[0] in r for r in resolved)

    # Industry
    prim = (prof.get("industry") or {}).get("primary")
    pred_ind = prim["code"] if isinstance(prim, dict) else "unknown"
    ind_hit = pred_ind in exp["acceptable_primary_industries"]

    # Business model overlap
    pred_bm = {m for m in prof.get("business_models", []) if m != "unknown"}
    exp_bm = set(exp["acceptable_business_models"])
    bm_tp = len(pred_bm & exp_bm)
    bm_fp = len(pred_bm - exp_bm)
    bm_prec = round(bm_tp / (bm_tp + bm_fp), 4) if (bm_tp + bm_fp) else None

    # Pricing model (must NOT hallucinate fake unit prices when enterprise pricing is undisclosed)
    unit_prices = prof.get("pricing_structures") or []
    pricing_model = prof.get("pricing_model", "unknown")
    pricing_ok = (len(unit_prices) == 0) and (pricing_model in ("undisclosed_custom_enterprise", "unknown"))

    # Hard invariants
    unsupported_verified = sum(1 for c in claims if c.get("verification_status") == "verified")
    kg_valid = bool((prof.get("knowledge_graph") or {}).get("integrity_valid", False))

    return {
        "id": gt_item["id"],
        "business_name": gt_item["business_name"],
        "website": gt_item["official_website"],
        "error": report.get("error"),
        "elapsed_seconds": report.get("elapsed_seconds"),
        "peak_memory_mb": report.get("peak_traced_memory_mb"),
        "pages_fetched": pages,
        "skipped_or_failed_urls": crawl.get("skipped_or_failed_count", 0),
        "robots_loaded": crawl.get("robots_loaded", False),
        "sections_extracted": (prof.get("evidence_coverage") or {}).get("registered_sections", 0),
        "total_claims": len(claims),
        "dimension_coverage_ratio": (prof.get("evidence_coverage") or {}).get("dimension_coverage_ratio", 0.0),
        "identity_hit": identity_hit,
        "predicted_industry": pred_ind,
        "predicted_subindustry": (prof.get("industry") or {}).get("subindustry"),
        "industry_hit": ind_hit,
        "predicted_business_models": sorted(pred_bm),
        "bm_precision": bm_prec,
        "pricing_model": pricing_model,
        "no_hallucinated_unit_prices": pricing_ok,
        "products_extracted": len([x for x in prof.get("products_and_services", []) if x != "unknown"]),
        "regulatory_constraints": (prof.get("data_readiness") or {}).get("regulatory_constraints", []),
        "corporate_structure": (prof.get("business_identity") or {}).get("corporate_structure", {}),
        "ai_capabilities_count": len((prof.get("existing_ai_capabilities") or {}).get("capabilities", [])),
        "third_party_ai_assurance_count": len(
            (prof.get("existing_ai_capabilities") or {}).get("third_party_ai_assurance_services", [])
        ),
        "unsupported_verified_claims": unsupported_verified,
        "kg_entities": (prof.get("knowledge_graph") or {}).get("entity_count", 0),
        "kg_edges": (prof.get("knowledge_graph") or {}).get("relationship_count", 0),
        "kg_integrity_valid": kg_valid,
        "pg_tasks_succeeded": (report.get("postgresql_evidence") or {}).get("tasks_succeeded", 0),
    }


async def main() -> None:
    raw_gt = GT_PATH.read_text(encoding="utf-8")
    gt_sha = sha256_text(raw_gt)
    enterprises = json.loads(raw_gt)["enterprises"]

    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    evals: list[dict[str, Any]] = []

    for item in enterprises:
        out_file = REPORTS_DIR / f"{item['id']}.json"
        print(f"Running autonomous live analysis: {item['business_name']} ({item['official_website']}) ...", flush=True)
        rep = await run_single_live_business(
            item["business_name"],
            item["official_website"],
            f"unseen_{item['id']}",
            out_file,
            max_pages=10,
            use_postgres=True,
        )
        ev = _evaluate_enterprise(item, rep)
        evals.append(ev)
        print(
            f"  -> pages={ev['pages_fetched']} sections={ev['sections_extracted']} claims={ev['total_claims']} "
            f"ind={ev['predicted_industry']} (hit={ev['industry_hit']}) bm={ev['predicted_business_models']} "
            f"cov={ev['dimension_coverage_ratio']} err={ev['error']} time={ev['elapsed_seconds']}s",
            flush=True,
        )

    crawlable = [e for e in evals if e["pages_fetched"] > 0]
    summary = {
        "ground_truth_sha256": gt_sha,
        "total_unseen_enterprises": len(evals),
        "enterprises_with_live_pages_fetched": len(crawlable),
        "identity_accuracy_on_fetched": round(
            sum(1 for e in crawlable if e["identity_hit"]) / max(len(crawlable), 1), 4
        ),
        "primary_industry_accuracy_on_fetched": round(
            sum(1 for e in crawlable if e["industry_hit"]) / max(len(crawlable), 1), 4
        ),
        "mean_dimension_coverage_on_fetched": round(
            sum(e["dimension_coverage_ratio"] for e in crawlable) / max(len(crawlable), 1), 4
        ),
        "total_unsupported_verified_claims": sum(e["unsupported_verified_claims"] for e in evals),
        "kg_integrity_failures": sum(1 for e in evals if not e["kg_integrity_valid"] and e["error"] is None),
        "max_latency_seconds": max(e["elapsed_seconds"] or 0.0 for e in evals),
        "max_peak_memory_mb": max(e["peak_memory_mb"] or 0.0 for e in evals),
        "results": evals,
    }
    summary_path = REPO_ROOT / "benchmarks" / "reports" / "unseen_5_generalization_report.json"
    summary_path.write_text(json.dumps(summary, indent=2, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")
    print("\n=== UNSEEN 5-ENTERPRISE GENERALIZATION SUMMARY ===")
    print(json.dumps({k: v for k, v in summary.items() if k != "results"}, indent=2))
    print("Summary canonical sha256:", sha256_text(canonical_json(summary))[:16])


if __name__ == "__main__":
    asyncio.run(main())
