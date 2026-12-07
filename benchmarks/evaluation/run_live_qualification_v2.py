"""Live autonomous Engine 01 qualification runner (native PG 17/18): 6 regression + 20 unseen B2B enterprises."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "benchmarks" / "evaluation"))

from atomic_evaluator import evaluate_suite  # noqa: E402  # type: ignore[import-not-found]
from run_performance_suite import get_os_process_rss_mb  # noqa: E402  # type: ignore[import-not-found]

from photon.engine01.config import EngineConfig, ResourceBudget  # noqa: E402
from photon.engine01.contracts import BusinessInput  # noqa: E402
from photon.engine01.engine import BusinessUnderstandingEngine  # noqa: E402
from photon.engine01.persistence.db import DatabasePool, apply_migrations  # noqa: E402

GT_DIR = REPO_ROOT / "benchmarks" / "ground_truth"
REPORTS_DIR = REPO_ROOT / "benchmarks" / "reports"

# Strict canonical regression GT mapping for the 6 prior enterprises (without modifying original frozen files)
REGRESSION_6_STRICT_GT: list[dict[str, Any]] = [
    {
        "id": "reg01_lr",
        "business_name": "Lloyd's Register",
        "expected_aliases": ["LR", "Lloyd's Register Group"],
        "expected_legal_names": ["Lloyd's Register Group Limited"],
        "official_website": "https://www.lr.org/",
        "expected_primary_industry": "professional_services",
        "expected_secondary_industries": ["logistics", "b2b_saas"],
        "expected_subindustry": "maritime_engineering_assurance",
        "expected_business_models": ["professional_services_retainer", "b2b_subscription_saas", "enterprise_licensing"],
        "expected_pricing_model": "custom_enterprise_undisclosed",
    },
    {
        "id": "reg02_dnv",
        "business_name": "DNV",
        "expected_aliases": ["Det Norske Veritas", "DNV AS", "DNV Group"],
        "expected_legal_names": ["DNV Group AS"],
        "official_website": "https://www.dnv.com/",
        "expected_primary_industry": "professional_services",
        "expected_secondary_industries": ["logistics", "b2b_saas"],
        "expected_subindustry": "testing_inspection_certification",
        "expected_business_models": ["professional_services_retainer", "enterprise_licensing"],
        "expected_pricing_model": "custom_enterprise_undisclosed",
    },
    {
        "id": "reg03_sgs",
        "business_name": "SGS",
        "expected_aliases": ["SGS SA", "SGS Group"],
        "expected_legal_names": ["SGS SA"],
        "official_website": "https://www.sgs.com/",
        "expected_primary_industry": "professional_services",
        "expected_secondary_industries": ["manufacturing", "healthcare"],
        "expected_subindustry": "testing_inspection_certification",
        "expected_business_models": ["professional_services_retainer"],
        "expected_pricing_model": "custom_enterprise_undisclosed",
    },
    {
        "id": "reg04_bv",
        "business_name": "Bureau Veritas",
        "expected_aliases": ["BV", "Bureau Veritas SA"],
        "expected_legal_names": ["Bureau Veritas SA"],
        "official_website": "https://group.bureauveritas.com/",
        "expected_primary_industry": "professional_services",
        "expected_secondary_industries": ["logistics", "manufacturing"],
        "expected_subindustry": "testing_inspection_certification",
        "expected_business_models": ["professional_services_retainer"],
        "expected_pricing_model": "custom_enterprise_undisclosed",
    },
    {
        "id": "reg05_aveva",
        "business_name": "AVEVA",
        "expected_aliases": ["AVEVA Group", "AVEVA Group Limited"],
        "expected_legal_names": ["AVEVA Group Limited"],
        "official_website": "https://www.aveva.com/",
        "expected_primary_industry": "b2b_saas",
        "expected_secondary_industries": ["manufacturing"],
        "expected_subindustry": "industrial_engineering_software",
        "expected_business_models": ["b2b_subscription_saas", "enterprise_licensing"],
        "expected_pricing_model": "custom_enterprise_undisclosed",
    },
    {
        "id": "reg06_kn",
        "business_name": "Kuehne+Nagel",
        "expected_aliases": ["Kuehne + Nagel", "Kuehne+Nagel International", "Kuehne and Nagel"],
        "expected_legal_names": ["Kuehne + Nagel International AG"],
        "official_website": "https://home.kuehne-nagel.com/",
        "expected_primary_industry": "logistics",
        "expected_secondary_industries": ["professional_services"],
        "expected_subindustry": "freight_shipping",
        "expected_business_models": ["professional_services_retainer"],
        "expected_pricing_model": "custom_enterprise_undisclosed",
    },
]


def verify_frozen_gt_digests() -> dict[str, str]:
    verified: dict[str, str] = {}
    for sha_file in sorted(GT_DIR.glob("*.sha256")):
        line = sha_file.read_text(encoding="utf-8").strip()
        expected_hash, rel_path = line.split(None, 1)
        target = REPO_ROOT / rel_path.strip()
        actual_hash = hashlib.sha256(target.read_bytes()).hexdigest()
        if actual_hash != expected_hash.lower():
            raise RuntimeError(f"Frozen GT digest mismatch for {rel_path}: {actual_hash} != {expected_hash}")
        verified[rel_path.strip()] = actual_hash
    return verified


def _find_pg_bin() -> Path:
    if shutil.which("initdb") and shutil.which("pg_ctl"):
        return Path(shutil.which("initdb") or "").parent
    for ver in ("18", "17", "16"):
        cand = Path(f"C:/Program Files/PostgreSQL/{ver}/bin")
        if (cand / "initdb.exe").exists():
            return cand
    raise RuntimeError("Native PostgreSQL binaries (initdb/pg_ctl) not found")


async def _run_batch(
    engine: BusinessUnderstandingEngine,
    cases: list[dict[str, Any]],
    *,
    tenant_id: str,
    save_profiles_dir: Path | None = None,
) -> list[tuple[dict[str, Any], dict[str, Any], float]]:
    if save_profiles_dir is not None:
        save_profiles_dir.mkdir(parents=True, exist_ok=True)
    outputs: list[tuple[dict[str, Any], dict[str, Any], float]] = []
    for idx, gt in enumerate(cases, start=1):
        # STRICT AUTONOMY: Supply ONLY business_name and official_website
        inp = BusinessInput(
            tenant_id=tenant_id,
            run_id=f"{gt['id']}_v2",
            business_name=gt["business_name"],
            official_website=gt["official_website"],
        )
        t0 = time.perf_counter()
        res = await engine.analyze(inp)
        elapsed = round(time.perf_counter() - t0, 2)
        prof = res.profile
        crawl = prof["evidence_coverage"]["crawl_summary"]
        pages = crawl.get("pages_fetched", 0)
        tel = crawl.get("telemetry", {})
        prim = prof["industry"]["primary"]
        prim_code = prim.get("code") if isinstance(prim, dict) else "unknown"
        sub = prof["industry"]["subindustry"]
        sub_code = sub.get("code") if isinstance(sub, dict) else "unknown"
        print(
            f"[{idx:02d}/{len(cases):02d}] {gt['business_name']:20s} | "
            f"pages={pages:2d} | req={tel.get('requests_attempted', 0):2d} | "
            f"elapsed={elapsed:5.2f}s | prim={prim_code:21s} (exp={gt['expected_primary_industry']}) | "
            f"sub={sub_code} | status={prof['analytical_status']}",
            flush=True,
        )
        if save_profiles_dir is not None:
            (save_profiles_dir / f"{gt['id']}.json").write_text(
                json.dumps(prof, indent=2, sort_keys=True) + "\n", encoding="utf-8"
            )
        outputs.append((prof, gt, elapsed))
    return outputs


async def main() -> None:
    gt_digests = verify_frozen_gt_digests()
    print("Verified frozen GT SHA-256 digests:", json.dumps(gt_digests, indent=2), flush=True)

    unseen_20_data = json.loads((GT_DIR / "unseen_20_b2b_gt.json").read_text(encoding="utf-8"))
    unseen_20_cases: list[dict[str, Any]] = unseen_20_data["enterprises"]

    pg_bin = _find_pg_bin()
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        port = int(s.getsockname()[1])

    tmpdir = Path(tempfile.mkdtemp(prefix="photon_live_v2_"))
    data_dir = tmpdir / "pgdata"
    log_file = tmpdir / "pg.log"
    creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    initdb = str(pg_bin / ("initdb.exe" if os.name == "nt" else "initdb"))
    pg_ctl = str(pg_bin / ("pg_ctl.exe" if os.name == "nt" else "pg_ctl"))
    psql = str(pg_bin / ("psql.exe" if os.name == "nt" else "psql"))

    try:
        subprocess.run(
            [initdb, "-D", str(data_dir), "-U", "postgres", "-A", "trust", "-E", "UTF8", "--no-locale"],
            check=True,
            capture_output=True,
            creationflags=creationflags,
        )
        subprocess.run(
            [pg_ctl, "-D", str(data_dir), "-l", str(log_file), "-o", f"-p {port} -h 127.0.0.1", "-w", "start"],
            check=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=creationflags,
        )
        subprocess.run(
            [psql, "-h", "127.0.0.1", "-p", str(port), "-U", "postgres", "-d", "postgres", "-c", "CREATE DATABASE photon_live_v2;"],
            check=True,
            capture_output=True,
            creationflags=creationflags,
        )

        migrator_dsn = f"postgresql://postgres@127.0.0.1:{port}/photon_live_v2"
        app_dsn = f"postgresql://photon_app:photon_app_dev@127.0.0.1:{port}/photon_live_v2"
        await apply_migrations(migrator_dsn, REPO_ROOT / "migrations")

        pool = DatabasePool(app_dsn, min_size=1, max_size=4)
        await pool.open()
        try:
            budget = ResourceBudget(
                max_pages=15,
                max_followup_requests=3,
                request_timeout_seconds=8.0,
                acquisition_timeout_seconds=28.0,
                max_concurrent_fetches=4,
                max_request_attempts=30,
                max_consecutive_origin_failures=3,
                max_sitemaps=4,
            )
            cfg = EngineConfig.production(
                app_dsn,
                allow_live_acquisition=True,
                budget=budget,
            )
            engine = BusinessUnderstandingEngine(cfg, db_pool=pool)
            cfg_meta = {
                "max_pages": budget.max_pages,
                "max_followup_requests": budget.max_followup_requests,
                "request_timeout_seconds": budget.request_timeout_seconds,
                "acquisition_timeout_seconds": budget.acquisition_timeout_seconds,
                "max_consecutive_origin_failures": budget.max_consecutive_origin_failures,
                "max_request_attempts": budget.max_request_attempts,
                "require_postgres": True,
            }

            reg_only = "--track-regression6" in sys.argv
            out_reg_name = "regression_6_v3.json" if reg_only else "regression_6_v2.json"

            print("\n=== TRACK A: 6-ENTERPRISE REGRESSION SUITE (POST-HARDENING) ===", flush=True)
            reg_raw = await _run_batch(
                engine,
                REGRESSION_6_STRICT_GT,
                tenant_id="live_regression_6_v2",
                save_profiles_dir=REPORTS_DIR / "regression_6_v2_profiles",
            )
            reg_report = evaluate_suite(
                [(p, g) for p, g, _ in reg_raw],
                classification="DEVELOPER_REGRESSION_6_LIVE_POST_HARDENING_NOT_INDEPENDENT",
                gt_sha256=gt_digests["benchmarks/ground_truth/unseen_5_b2b_gt.json"],
                config_metadata=cfg_meta,
                min_calibration_samples=10,
            )
            for row, (_, _, elapsed) in zip(reg_report["per_business"], reg_raw, strict=True):
                row["wall_clock_seconds"] = elapsed
            reg_report["os_process_memory_after_track"] = get_os_process_rss_mb()
            (REPORTS_DIR / out_reg_name).write_text(
                json.dumps(reg_report, indent=2, sort_keys=True) + "\n", encoding="utf-8"
            )
            if reg_only:
                print("\n=== SUMMARY: REGRESSION 6 V3 (ALL BUSINESSES END-TO-END) ===", flush=True)
                print(json.dumps(reg_report["summary_all_businesses_end_to_end"], indent=2), flush=True)
                return

            print("\n=== TRACK B: 20 GENUINELY UNSEEN DIFFICULT B2B ENTERPRISES ===", flush=True)
            u20_raw = await _run_batch(
                engine,
                unseen_20_cases,
                tenant_id="live_unseen_20_v2",
                save_profiles_dir=REPORTS_DIR / "unseen_20_profiles",
            )
            u20_report = evaluate_suite(
                [(p, g) for p, g, _ in u20_raw],
                classification="DEVELOPER_FROZEN_UNSEEN_20_B2B_LIVE_NOT_INDEPENDENT_THIRD_PARTY",
                gt_sha256=gt_digests["benchmarks/ground_truth/unseen_20_b2b_gt.json"],
                config_metadata=cfg_meta,
                min_calibration_samples=10,
            )
            for row, (_, _, elapsed) in zip(u20_report["per_business"], u20_raw, strict=True):
                row["wall_clock_seconds"] = elapsed
            u20_report["os_process_memory_after_track"] = get_os_process_rss_mb()
            (REPORTS_DIR / "unseen_20_generalization_report.json").write_text(
                json.dumps(u20_report, indent=2, sort_keys=True) + "\n", encoding="utf-8"
            )

            print("\n=== SUMMARY: REGRESSION 6 (ALL BUSINESSES END-TO-END) ===", flush=True)
            print(json.dumps(reg_report["summary_all_businesses_end_to_end"], indent=2), flush=True)
            print("\n=== SUMMARY: UNSEEN 20 (ALL BUSINESSES END-TO-END) ===", flush=True)
            print(json.dumps(u20_report["summary_all_businesses_end_to_end"], indent=2), flush=True)
            print("\n=== SUMMARY: UNSEEN 20 (CONDITIONAL ON REACHABLE) ===", flush=True)
            print(json.dumps(u20_report["summary_conditional_on_reachable"], indent=2), flush=True)
            print("Peak OS RSS MiB:", get_os_process_rss_mb(), flush=True)
        finally:
            await pool.close()
    finally:
        subprocess.run(
            [pg_ctl, "-D", str(data_dir), "-m", "immediate", "stop"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=creationflags,
            check=False,
        )
        shutil.rmtree(tmpdir, ignore_errors=True)


if __name__ == "__main__":
    asyncio.run(main())
