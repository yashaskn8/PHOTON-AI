"""Zero-hint live enterprise benchmark harness for Photon AI Engine 01.

Passes ONLY `business_name` and `official_website` to BusinessUnderstandingEngine.
Zero LLM calls, zero manual hints, zero pre-extracted answers.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import tracemalloc
from pathlib import Path
from typing import Any

from photon.engine01.config import EngineConfig, ResourceBudget
from photon.engine01.contracts import BusinessInput, canonical_json, sha256_text
from photon.engine01.engine import BusinessUnderstandingEngine
from photon.engine01.persistence.db import DatabasePool, apply_migrations

REPO_ROOT = Path(__file__).resolve().parents[2]
MIGRATIONS_DIR = REPO_ROOT / "migrations"


def _find_pg_bin() -> Path | None:
    for ver in ("18", "17", "16", "15"):
        for candidate in (Path(rf"C:\Program Files\PostgreSQL\{ver}\bin"), Path(f"/usr/lib/postgresql/{ver}/bin")):
            if (candidate / "initdb.exe").exists() or (candidate / "initdb").exists():
                return candidate
    found = shutil.which("initdb")
    return Path(found).parent if found else None


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


class _EphemeralNativePG:
    def __init__(self) -> None:
        self.pg_bin = _find_pg_bin()
        self.tmp_dir: Path | None = None
        self.data_dir: Path | None = None
        self.port = _free_port()
        self.migrator_dsn = ""
        self.app_dsn = ""

    def start(self) -> None:
        if self.pg_bin is None:
            raise RuntimeError("Native PostgreSQL binaries not found")
        ext = ".exe" if os.name == "nt" else ""
        self.tmp_dir = Path(tempfile.mkdtemp(prefix="photon_live_pg_"))
        self.data_dir = self.tmp_dir / "data"
        log_file = self.tmp_dir / "pg.log"
        subprocess.run(
            [
                str(self.pg_bin / f"initdb{ext}"),
                "-D", str(self.data_dir),
                "-U", "photon_migrator",
                "--auth=trust", "--encoding=UTF8", "--no-locale",
            ],
            check=True, capture_output=True, text=True,
        )
        popen_kwargs: dict[str, Any] = {
            "stdin": subprocess.DEVNULL,
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
        }
        if os.name == "nt":
            popen_kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
        pg_opts = f"-h 127.0.0.1 -p {self.port}"
        if os.name != "nt":
            pg_opts += f" -k {self.tmp_dir}"
        subprocess.run(
            [str(self.pg_bin / f"pg_ctl{ext}"), "-D", str(self.data_dir), "-l", str(log_file), "-o", pg_opts, "start", "-w"],
            check=True, timeout=30, **popen_kwargs,
        )
        subprocess.run(
            [str(self.pg_bin / f"createdb{ext}"), "-h", "127.0.0.1", "-p", str(self.port), "-U", "photon_migrator", "photon_live"],
            check=True, capture_output=True, text=True,
        )
        self.migrator_dsn = f"postgresql://photon_migrator@127.0.0.1:{self.port}/photon_live"
        self.app_dsn = f"postgresql://photon_app@127.0.0.1:{self.port}/photon_live"

    def stop(self) -> None:
        if self.pg_bin and self.data_dir:
            ext = ".exe" if os.name == "nt" else ""
            subprocess.run([str(self.pg_bin / f"pg_ctl{ext}"), "-D", str(self.data_dir), "stop", "-m", "immediate"], check=False, capture_output=True)
        if self.tmp_dir:
            shutil.rmtree(self.tmp_dir, ignore_errors=True)


async def run_single_live_business(
    business_name: str,
    official_website: str,
    run_id: str,
    output_path: Path,
    *,
    max_pages: int = 15,
    use_postgres: bool = True,
) -> dict[str, Any]:
    """Execute Photon BUE strictly with ONLY business_name and official_website."""
    pg: _EphemeralNativePG | None = None
    pool: DatabasePool | None = None
    pg_evidence: dict[str, Any] = {}

    if use_postgres:
        pg = _EphemeralNativePG()
        pg.start()
        await apply_migrations(pg.migrator_dsn, MIGRATIONS_DIR)
        pool = DatabasePool(pg.app_dsn, min_size=1, max_size=4)
        await pool.open()

    try:
        cfg = EngineConfig(
            offline_only=False,
            allow_live_acquisition=True,
            budget=ResourceBudget(
                max_pages=max_pages,
                max_followup_requests=12,
                request_timeout_seconds=15.0,
                max_concurrent_fetches=3,
                run_timeout_seconds=120.0,
            ),
        )
        engine = BusinessUnderstandingEngine(cfg, db_pool=pool)

        # STRICT ZERO-HINT INPUT: ONLY business_name + official_website!
        biz_input = BusinessInput(
            tenant_id="live_bench",
            run_id=run_id,
            business_name=business_name,
            official_website=official_website,
        )

        tracemalloc.start()
        t0 = time.perf_counter()
        error_info: str | None = None
        profile: dict[str, Any] = {}
        profile_sha = ""
        manifest_sha = ""
        executed_order: tuple[str, ...] = ()
        failed_tasks: tuple[str, ...] = ()
        try:
            result = await engine.analyze(biz_input)
            profile = result.profile
            profile_sha = result.profile_sha256
            manifest_sha = result.manifest_sha256
            executed_order = result.executed_order
            failed_tasks = result.failed_tasks
        except Exception as exc:
            error_info = f"{type(exc).__name__}: {exc}"
        elapsed = round(time.perf_counter() - t0, 3)
        _, peak_bytes = tracemalloc.get_traced_memory()
        tracemalloc.stop()

        if pool is not None and error_info is None:
            async with pool.tenant_transaction("live_bench") as conn:
                pg_evidence = {
                    "pg_version": await conn.fetchval("SELECT version()"),
                    "run_state": await conn.fetchval("SELECT state FROM runtime.analysis_runs WHERE run_id = $1", run_id),
                    "tasks_succeeded": await conn.fetchval("SELECT count(*) FROM runtime.agent_tasks WHERE run_id = $1 AND state = 'succeeded'", run_id),
                    "agent_events": await conn.fetchval("SELECT count(*) FROM runtime.agent_execution_events WHERE run_id = $1", run_id),
                    "sources_persisted": await conn.fetchval("SELECT count(*) FROM evidence.sources WHERE run_id = $1", run_id),
                    "sections_persisted": await conn.fetchval("SELECT count(*) FROM evidence.document_sections WHERE run_id = $1", run_id),
                    "claims_persisted": await conn.fetchval("SELECT count(*) FROM intelligence.candidate_claims WHERE run_id = $1", run_id),
                    "kg_entities_persisted": await conn.fetchval("SELECT count(*) FROM intelligence.entities WHERE run_id = $1", run_id),
                    "kg_edges_persisted": await conn.fetchval("SELECT count(*) FROM intelligence.kg_relationships WHERE run_id = $1", run_id),
                    "profiles_persisted": await conn.fetchval("SELECT count(*) FROM profiles.business_profiles WHERE run_id = $1", run_id),
                }

        report = {
            "business_name": business_name,
            "official_website": official_website,
            "run_id": run_id,
            "elapsed_seconds": elapsed,
            "peak_traced_memory_mb": round(peak_bytes / (1024 * 1024), 3),
            "error": error_info,
            "profile_sha256": profile_sha,
            "manifest_sha256": manifest_sha,
            "executed_order": list(executed_order),
            "failed_tasks": list(failed_tasks),
            "postgresql_evidence": pg_evidence,
            "profile": profile,
        }
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(json.dumps(report, indent=2, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")
        return report
    finally:
        if pool is not None:
            await pool.close()
        if pg is not None:
            pg.stop()


def main() -> int:
    name = sys.argv[1]
    url = sys.argv[2]
    run_id = sys.argv[3]
    out = Path(sys.argv[4])
    max_pages = int(sys.argv[5]) if len(sys.argv) > 5 else 15
    rep = asyncio.run(run_single_live_business(name, url, run_id, out, max_pages=max_pages))
    prof = rep.get("profile") or {}
    summary = {
        "run_id": rep["run_id"],
        "elapsed_seconds": rep["elapsed_seconds"],
        "peak_memory_mb": rep["peak_traced_memory_mb"],
        "error": rep["error"],
        "sections": (prof.get("evidence_coverage") or {}).get("registered_sections", 0),
        "claims": len(prof.get("claims", [])),
        "industry": (prof.get("industry") or {}).get("primary"),
        "subindustry": (prof.get("industry") or {}).get("subindustry"),
        "business_models": prof.get("business_models"),
        "revenue_models": prof.get("revenue_models"),
        "products_count": len([p for p in prof.get("products_and_services", []) if p != "unknown"]),
        "pricing_count": len(prof.get("pricing_structures", [])),
        "segments": prof.get("target_customer_segments"),
        "pain_points_count": len(prof.get("customer_pain_points", [])),
        "ai_caps": prof.get("existing_ai_capabilities"),
        "objectives_count": len(prof.get("business_objectives", [])),
        "data_readiness": prof.get("data_readiness"),
        "contradictions": len(prof.get("contradictions", [])),
        "missing": prof.get("missing_information"),
        "kg_entities": (prof.get("knowledge_graph") or {}).get("entity_count", 0),
        "kg_edges": (prof.get("knowledge_graph") or {}).get("relationship_count", 0),
        "pg_evidence": rep["postgresql_evidence"],
        "report_sha256": sha256_text(canonical_json(rep))[:16],
    }
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0 if rep["error"] is None else 1


if __name__ == "__main__":
    raise SystemExit(main())
