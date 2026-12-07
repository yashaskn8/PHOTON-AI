"""Reproducible Engine 01 accuracy (developer synthetic dev set) and 50-page performance benchmark."""

from __future__ import annotations

import asyncio
import json
import platform
import statistics
import sys
import time
import tracemalloc
from pathlib import Path
from typing import Any

from photon.engine01.config import EngineConfig
from photon.engine01.contracts import BusinessInput, canonical_json, sha256_text
from photon.engine01.engine import BusinessUnderstandingEngine
from photon.engine01.intelligence.models import expected_calibration_error

REPO_ROOT = Path(__file__).resolve().parents[2]
DATASET_PATH = REPO_ROOT / "benchmarks" / "datasets" / "synthetic_dev_benchmark.json"
REPORTS_DIR = REPO_ROOT / "benchmarks" / "reports"


def _f1(tp: int, fp: int, fn: int) -> tuple[float | None, float | None, float | None]:
    prec = tp / (tp + fp) if (tp + fp) > 0 else None
    rec = tp / (tp + fn) if (tp + fn) > 0 else None
    if prec is None or rec is None:
        f1 = None
    elif (prec + rec) == 0.0:
        f1 = 0.0
    else:
        f1 = 2 * prec * rec / (prec + rec)
    return (
        round(prec, 4) if prec is not None else None,
        round(rec, 4) if rec is not None else None,
        round(f1, 4) if f1 is not None else None,
    )


async def run_accuracy_benchmark(engine: BusinessUnderstandingEngine) -> dict[str, Any]:
    raw_text = DATASET_PATH.read_text(encoding="utf-8")
    dataset_sha = sha256_text(raw_text)
    cases: list[dict[str, Any]] = json.loads(raw_text)["businesses"]

    id_correct = 0
    ind_correct = 0
    ind_total = 0
    sub_tp = sub_fp = sub_fn = 0
    bm_tp = bm_fp = bm_fn = 0
    rev_tp = rev_fp = 0
    ai_tp = ai_fp = ai_fn = 0
    ctr_tp = ctr_fp = ctr_fn = 0
    unk_correct = 0
    unk_total = 0
    unsupported_verified = 0
    total_claims = 0
    kg_invalid = 0
    cal_confs: list[float] = []
    cal_hits: list[int] = []

    per_business: list[dict[str, Any]] = []

    for case in cases:
        inp = BusinessInput(
            tenant_id="bench_tenant",
            run_id=f"bench_{case['id']}",
            business_name=case["business_name"],
            official_website=case.get("official_website"),
            description=case.get("description"),
            objectives=tuple(case.get("objectives", ())),
            authorized_documents=tuple(case.get("authorized_documents", ())),
        )
        res = await engine.analyze(inp)
        prof = res.profile
        gt = case["expected"]

        # Identity
        resolved = [str(x).lower() for x in prof["business_identity"]["resolved_identities"]]
        id_ok = (
            (gt["identity"] == "unknown" and resolved == ["unknown"])
            or any(gt["identity"].lower() in r for r in resolved)
        )
        if id_ok:
            id_correct += 1

        # Primary industry & calibration
        pred_ind = prof["industry"]["primary"]
        pred_ind_code = pred_ind["code"] if isinstance(pred_ind, dict) else "unknown"
        if gt["primary_industry"] == "unknown":
            unk_total += 1
            if pred_ind_code == "unknown":
                unk_correct += 1
        else:
            ind_total += 1
            is_hit = int(pred_ind_code == gt["primary_industry"])
            ind_correct += is_hit
            conf = prof["industry"].get("calibrated_confidence")
            if conf is not None:
                cal_confs.append(float(conf))
                cal_hits.append(is_hit)

        # Subindustry
        pred_sub = prof["industry"]["subindustry"]
        pred_sub_code = pred_sub["code"] if isinstance(pred_sub, dict) else "unknown"
        exp_sub = gt.get("subindustry", "unknown")
        if exp_sub != "unknown":
            if pred_sub_code == exp_sub:
                sub_tp += 1
            elif pred_sub_code == "unknown":
                sub_fn += 1
            else:
                sub_fp += 1
                sub_fn += 1

        # Business models (multilabel)
        pred_bm = {x for x in prof["business_models"] if x != "unknown"}
        exp_bm = set(gt.get("business_models", []))
        bm_tp += len(pred_bm & exp_bm)
        bm_fp += len(pred_bm - exp_bm)
        bm_fn += len(exp_bm - pred_bm)

        # Revenue precision
        pred_rev = {x for x in prof["revenue_models"] if x != "unknown"}
        exp_rev = set(gt.get("revenue_models", []))
        if exp_rev:
            rev_tp += len(pred_rev & exp_rev)
            rev_fp += len(pred_rev - exp_rev)

        # AI capability (has documented technical AI vs none)
        pred_has_ai = len(prof["existing_ai_capabilities"]["capabilities"]) > 0
        exp_has_ai = bool(gt.get("has_documented_ai", False))
        if pred_has_ai and exp_has_ai:
            ai_tp += 1
        elif pred_has_ai and not exp_has_ai:
            ai_fp += 1
        elif not pred_has_ai and exp_has_ai:
            ai_fn += 1

        # Contradictions
        pred_ctr = len(prof["contradictions"]) > 0
        exp_ctr = bool(gt.get("has_contradiction", False))
        if pred_ctr and exp_ctr:
            ctr_tp += 1
        elif pred_ctr and not exp_ctr:
            ctr_fp += 1
        elif not pred_ctr and exp_ctr:
            ctr_fn += 1

        # Hard invariants
        claims = prof["claims"]
        total_claims += len(claims)
        unsupported_verified += sum(1 for c in claims if c["verification_status"] == "verified")
        if not prof["knowledge_graph"].get("integrity_valid", False):
            kg_invalid += 1

        per_business.append(
            {
                "id": case["id"],
                "business_name": case["business_name"],
                "expected_industry": gt["primary_industry"],
                "predicted_industry": pred_ind_code,
                "expected_bm": sorted(exp_bm),
                "predicted_bm": sorted(pred_bm),
                "contradictions": len(prof["contradictions"]),
                "claims": len(claims),
            }
        )

    bm_prec, bm_rec, bm_f1 = _f1(bm_tp, bm_fp, bm_fn)
    ai_prec, ai_rec, ai_f1 = _f1(ai_tp, ai_fp, ai_fn)
    _ctr_p, _ctr_r, ctr_f1 = _f1(ctr_tp, ctr_fp, ctr_fn)
    _sub_p, _sub_r, sub_f1 = _f1(sub_tp, sub_fp, sub_fn)
    ece = expected_calibration_error(cal_confs, cal_hits) if cal_confs else None

    return {
        "benchmark_classification": "DEVELOPER_SYNTHETIC_DEV_SET_NOT_INDEPENDENT",
        "dataset_path": str(DATASET_PATH.relative_to(REPO_ROOT)),
        "dataset_sha256": dataset_sha,
        "business_count": len(cases),
        "metrics": {
            "business_identity_accuracy": round(id_correct / len(cases), 4) if cases else None,
            "primary_industry_accuracy": round(ind_correct / ind_total, 4) if ind_total else None,
            "subindustry_f1": sub_f1,
            "business_model_precision": bm_prec,
            "business_model_recall": bm_rec,
            "business_model_f1": bm_f1,
            "revenue_model_precision": round(rev_tp / (rev_tp + rev_fp), 4) if (rev_tp + rev_fp) else None,
            "ai_capability_precision": ai_prec,
            "ai_capability_recall": ai_rec,
            "ai_capability_f1": ai_f1,
            "contradiction_f1": ctr_f1,
            "unknown_handling_accuracy": round(unk_correct / unk_total, 4) if unk_total else None,
            "unsupported_verified_claims": unsupported_verified,
            "knowledge_graph_integrity_failures": kg_invalid,
            "expected_calibration_error": ece,
            "total_claims_evaluated": total_claims,
        },
        "per_business": per_business,
    }


async def run_50_page_performance_benchmark(engine: BusinessUnderstandingEngine) -> dict[str, Any]:
    """Fixed 50-page non-browser HTML workload measuring p95 latency and peak memory."""
    docs = []
    for i in range(50):
        origin = (
            "official_pricing"
            if i == 0
            else "official_docs"
            if i % 3 == 0
            else "official_customers"
            if i % 5 == 0
            else "official_website"
        )
        docs.append(
            {
                "source_url": f"https://scalebench.example/page-{i:02d}",
                "origin": origin,
                "content_type": "text/html",
                "validity_period": "2026",
                "source_family": "scalebench",
                "content": (
                    f"<html><head><title>ScaleBench Page {i}</title></head><body>"
                    f"<h1>ScaleBench Cloud Platform Section {i}</h1>"
                    f"<p>Product: ScaleBench Module {i}. Enterprise SaaS workflow automation for engineering teams.</p>"
                    f"<p>Feature: Automated webhook triggers and PostgreSQL JSON export for section {i}.</p>"
                    f"{'<p>Growth plan: USD 149 per month.</p>' if i == 0 else ''}"
                    f"<p>Pain Point: Manual deployment checks slow down release velocity in module {i}.</p>"
                    f"</body></html>"
                ),
            }
        )

    biz = BusinessInput(
        tenant_id="perf_tenant",
        run_id="perf_50p",
        business_name="ScaleBench Systems Inc.",
        official_website="https://scalebench.example",
        description="Enterprise SaaS developer tools and CI/CD observability platform.",
        objectives=("Maintain sub-second deployment telemetry across enterprise clusters",),
        authorized_documents=tuple(docs),
    )

    latencies: list[float] = []
    tracemalloc.start()
    for run_idx in range(5):
        t0 = time.perf_counter()
        res = await engine.analyze(
            BusinessInput(
                tenant_id=biz.tenant_id,
                run_id=f"{biz.run_id}_{run_idx}",
                business_name=biz.business_name,
                official_website=biz.official_website,
                description=biz.description,
                objectives=biz.objectives,
                authorized_documents=biz.authorized_documents,
            )
        )
        latencies.append(time.perf_counter() - t0)
        assert res.failed_tasks == ()
    _, peak_bytes = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    latencies.sort()
    p95 = latencies[min(len(latencies) - 1, int(0.95 * len(latencies)))]
    peak_mb = round(peak_bytes / (1024 * 1024), 3)

    return {
        "workload": "50-page non-browser HTML business analysis",
        "iterations": len(latencies),
        "environment": {
            "python_version": sys.version.split()[0],
            "platform": platform.platform(),
            "processor": platform.processor(),
        },
        "latency_seconds": {
            "min": round(min(latencies), 4),
            "median": round(statistics.median(latencies), 4),
            "p95": round(p95, 4),
            "max": round(max(latencies), 4),
            "target_p95_max": 120.0,
            "passes_target": p95 <= 120.0,
        },
        "memory_mb": {
            "tracemalloc_peak_mb": peak_mb,
            "target_peak_max_mb": 1024.0,
            "passes_target": peak_mb <= 1024.0,
        },
    }


async def main() -> None:
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    engine = BusinessUnderstandingEngine(EngineConfig(offline_only=True))

    acc = await run_accuracy_benchmark(engine)
    perf = await run_50_page_performance_benchmark(engine)

    (REPORTS_DIR / "synthetic_accuracy_report.json").write_text(
        json.dumps(acc, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    (REPORTS_DIR / "performance_50page_report.json").write_text(
        json.dumps(perf, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )

    print("=== SYNTHETIC DEV ACCURACY SUMMARY (NOT INDEPENDENT) ===")
    print(json.dumps(acc["metrics"], indent=2))
    print("=== 50-PAGE PERFORMANCE SUMMARY ===")
    print(json.dumps({"latency_seconds": perf["latency_seconds"], "memory_mb": perf["memory_mb"]}, indent=2))
    print("Report canonical sha256:", sha256_text(canonical_json(acc))[:16])


if __name__ == "__main__":
    asyncio.run(main())
