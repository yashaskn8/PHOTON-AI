"""Multi-track Engine 01 performance profiler: OS peak RSS, pooling before/after, PG batching, page scaling."""

from __future__ import annotations

import asyncio
import ctypes
import json
import os
import platform
import shutil
import socket
import statistics
import subprocess
import sys
import tempfile
import time
import tracemalloc
from pathlib import Path
from typing import Any

import httpx

from photon.engine01.acquisition.fetcher import RestrictedFetcher
from photon.engine01.config import EngineConfig, ResourceBudget
from photon.engine01.contracts import BusinessInput, canonical_json, sha256_text
from photon.engine01.engine import BusinessUnderstandingEngine
from photon.engine01.intelligence.models import PureJsonLinearClassifier
from photon.engine01.persistence.db import DatabasePool, apply_migrations

REPO_ROOT = Path(__file__).resolve().parents[2]
REPORTS_DIR = REPO_ROOT / "benchmarks" / "reports"


def get_os_process_rss_mb() -> dict[str, float]:
    """Measure complete OS process current & peak RSS in MiB (Windows psapi / POSIX resource)."""
    if os.name == "nt":
        class _ProcessMemoryCounters(ctypes.Structure):
            _fields_ = [
                ("cb", ctypes.c_ulong),
                ("PageFaultCount", ctypes.c_ulong),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
            ]

        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        psapi = ctypes.windll.psapi  # type: ignore[attr-defined]
        kernel32.GetCurrentProcess.restype = ctypes.c_void_p
        psapi.GetProcessMemoryInfo.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_ulong]
        psapi.GetProcessMemoryInfo.restype = ctypes.c_int

        counters = _ProcessMemoryCounters()
        counters.cb = ctypes.sizeof(_ProcessMemoryCounters)
        handle = kernel32.GetCurrentProcess()
        ok = psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb)
        if ok:
            return {
                "current_rss_mb": round(counters.WorkingSetSize / (1024 * 1024), 3),
                "peak_rss_mb": round(counters.PeakWorkingSetSize / (1024 * 1024), 3),
                "method": "windows_psapi_GetProcessMemoryInfo",  # type: ignore[dict-item]
            }
        return {"current_rss_mb": 0.0, "peak_rss_mb": 0.0, "method": "unavailable"}  # type: ignore[dict-item]

    import resource

    usage = resource.getrusage(resource.RUSAGE_SELF)
    # macOS reports ru_maxrss in bytes, Linux reports KiB
    divisor = (1024 * 1024) if sys.platform == "darwin" else 1024
    peak_mb = round(usage.ru_maxrss / divisor, 3)
    return {"current_rss_mb": peak_mb, "peak_rss_mb": peak_mb, "method": "posix_rusage"}  # type: ignore[dict-item]


def _synthetic_pages(n_pages: int) -> tuple[dict[str, Any], ...]:
    docs: list[dict[str, Any]] = []
    for i in range(n_pages):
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
                    f"{'<p>Growth plan: USD 149 per month billed monthly.</p>' if i == 0 else ''}"
                    f"<p>Pain Point: Manual deployment checks slow down release velocity in module {i}.</p>"
                    f"</body></html>"
                ),
            }
        )
    return tuple(docs)


def _percentiles(samples: list[float]) -> dict[str, float]:
    ordered = sorted(samples)
    n = len(ordered)
    p50 = statistics.median(ordered)
    p95 = ordered[min(n - 1, int(0.95 * (n - 1)))]
    p99 = ordered[min(n - 1, int(0.99 * (n - 1)))]
    return {
        "min": round(ordered[0], 4),
        "p50": round(p50, 4),
        "p95": round(p95, 4),
        "p99": round(p99, 4),
        "max": round(ordered[-1], 4),
        "mean": round(statistics.mean(ordered), 4),
    }


async def benchmark_http_pooling(n_pages: int = 24) -> dict[str, Any]:
    """Compare legacy per-request AsyncClient vs shared pooled RestrictedFetcher on local HTTP server."""
    async def _handle_client(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            while True:
                req_line = await reader.readline()
                if not req_line:
                    break
                parts = req_line.decode("ascii", errors="ignore").split()
                path = parts[1] if len(parts) > 1 else "/"
                while True:
                    hdr = await reader.readline()
                    if hdr in (b"\r\n", b"\n", b""):
                        break
                if path == "/robots.txt":
                    body = b"User-agent: *\nAllow: /\n"
                    ctype = b"text/plain"
                elif path == "/":
                    links = "".join(f"<a href='/page-{i}'>P{i}</a>" for i in range(1, n_pages))
                    body = f"<html><body><h1>PoolBench</h1>{links}</body></html>".encode()
                    ctype = b"text/html"
                else:
                    body = f"<html><body><h1>{path}</h1><p>Enterprise software platform content.</p></body></html>".encode()
                    ctype = b"text/html"
                resp = (
                    b"HTTP/1.1 200 OK\r\n"
                    + b"Content-Type: " + ctype + b"\r\n"
                    + f"Content-Length: {len(body)}\r\n".encode()
                    + b"Connection: keep-alive\r\n\r\n"
                    + body
                )
                writer.write(resp)
                await writer.drain()
        except (ConnectionError, OSError):
            return
        finally:
            writer.close()

    server = await asyncio.start_server(_handle_client, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    urls = [f"{base}/"] + [f"{base}/page-{i}" for i in range(1, n_pages)]

    try:
        # Baseline (BEFORE): creating a fresh AsyncClient per page request sequentially (no pool reuse)
        t0 = time.perf_counter()
        for u in urls:
            async with httpx.AsyncClient(trust_env=False, timeout=5.0) as client:
                r = await client.get(u)
                assert r.status_code == 200
        baseline_sec = time.perf_counter() - t0

        # Optimized (AFTER): shared pooled RestrictedFetcher with concurrency + DNS cache
        cfg = EngineConfig(
            offline_only=False,
            allow_live_acquisition=True,
            budget=ResourceBudget(max_pages=n_pages, max_concurrent_fetches=4, max_request_attempts=n_pages + 10),
        )
        fetcher = RestrictedFetcher(
            cfg,
            ("127.0.0.1",),
            allow_loopback_for_tests=True,
            dns_resolver=lambda _h: ["127.0.0.1"],
        )
        t1 = time.perf_counter()
        crawl = await fetcher.crawl_authorized_site(f"{base}/", max_pages=n_pages)
        pooled_sec = time.perf_counter() - t1

        speedup = round(baseline_sec / max(pooled_sec, 1e-6), 2)
        reduction_pct = round((1.0 - pooled_sec / max(baseline_sec, 1e-6)) * 100.0, 2)
        return {
            "pages": len(crawl.pages),
            "baseline_per_request_client_seconds": round(baseline_sec, 4),
            "optimized_pooled_fetcher_seconds": round(pooled_sec, 4),
            "speedup_factor": speedup,
            "latency_reduction_pct": reduction_pct,
            "dns_cache_hits": crawl.telemetry.dns_cache_hits if crawl.telemetry else 0,
        }
    finally:
        server.close()
        await server.wait_closed()


def benchmark_model_cache() -> dict[str, Any]:
    """Compare uncached JSON model deserialization vs process-level cached load."""
    model_path = REPO_ROOT / "resources" / "models" / "industry_primary_v1.json"
    t0 = time.perf_counter()
    for _ in range(25):
        PureJsonLinearClassifier.load(model_path)
    uncached_ms = (time.perf_counter() - t0) * 1000.0

    # Warm once, then time 25 cached fetches
    PureJsonLinearClassifier.load_cached(model_path)
    t1 = time.perf_counter()
    for _ in range(25):
        PureJsonLinearClassifier.load_cached(model_path)
    cached_ms = (time.perf_counter() - t1) * 1000.0
    return {
        "iterations": 25,
        "uncached_total_ms": round(uncached_ms, 3),
        "cached_total_ms": round(cached_ms, 3),
        "speedup_factor": round(uncached_ms / max(cached_ms, 1e-6), 1),
    }


def _find_pg_bin() -> Path | None:
    if shutil.which("initdb") and shutil.which("pg_ctl"):
        return Path(shutil.which("initdb") or "").parent
    for ver in ("18", "17", "16"):
        cand = Path(f"C:/Program Files/PostgreSQL/{ver}/bin")
        if (cand / "initdb.exe").exists():
            return cand
    return None


async def benchmark_native_postgres_50p(iterations: int = 5) -> dict[str, Any]:
    """Benchmark 50-page full Engine 01 execution persisted to native PostgreSQL with batched executemany."""
    env_app_dsn = os.environ.get("PHOTON_PG_APP_DSN")
    env_mig_dsn = os.environ.get("PHOTON_PG_MIGRATOR_DSN")
    if env_app_dsn and env_mig_dsn:
        await apply_migrations(env_mig_dsn, REPO_ROOT / "migrations")
        pool = DatabasePool(env_app_dsn, min_size=1, max_size=4)
        await pool.open()
        try:
            engine = BusinessUnderstandingEngine(
                EngineConfig(
                    app_role_dsn=env_app_dsn,
                    require_postgres=True,
                    offline_only=True,
                    allow_live_acquisition=False,
                ),
                db_pool=pool,
            )
            docs = _synthetic_pages(50)
            latencies: list[float] = []
            for idx in range(iterations):
                t0 = time.perf_counter()
                res = await engine.analyze(
                    BusinessInput(
                        tenant_id="perf_pg_ci_tenant",
                        run_id=f"perf_pg_50p_{idx}",
                        business_name="ScaleBench Systems Inc.",
                        official_website="https://scalebench.example",
                        description="Enterprise SaaS developer tools and CI/CD observability platform.",
                        objectives=("Maintain sub-second deployment telemetry across enterprise clusters",),
                        authorized_documents=docs,
                    )
                )
                latencies.append(time.perf_counter() - t0)
                assert res.failed_tasks == ()
            return {
                "skipped": False,
                "pages": 50,
                "iterations": iterations,
                "latency_seconds": _percentiles(latencies),
                "passes_120s_p95_target": _percentiles(latencies)["p95"] <= 120.0,
            }
        finally:
            await pool.close()

    pg_bin = _find_pg_bin()
    if pg_bin is None:
        return {"skipped": True, "reason": "native PostgreSQL binaries not found"}

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        port = int(s.getsockname()[1])

    tmpdir = Path(tempfile.mkdtemp(prefix="photon_perf_pg_"))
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
            [psql, "-h", "127.0.0.1", "-p", str(port), "-U", "postgres", "-d", "postgres", "-c", "CREATE DATABASE photon_perf;"],
            check=True,
            capture_output=True,
            creationflags=creationflags,
        )
        migrator_dsn = f"postgresql://postgres@127.0.0.1:{port}/photon_perf"
        app_dsn = f"postgresql://photon_app:photon_app_dev@127.0.0.1:{port}/photon_perf"
        await apply_migrations(migrator_dsn, REPO_ROOT / "migrations")
        pool = DatabasePool(app_dsn, min_size=1, max_size=4)
        await pool.open()
        try:
            engine = BusinessUnderstandingEngine(
                EngineConfig(
                    app_role_dsn=app_dsn,
                    require_postgres=True,
                    offline_only=True,
                    allow_live_acquisition=False,
                ),
                db_pool=pool,
            )
            docs = _synthetic_pages(50)
            latencies: list[float] = []
            for idx in range(iterations):
                t0 = time.perf_counter()
                res = await engine.analyze(
                    BusinessInput(
                        tenant_id="perf_pg_tenant",
                        run_id=f"perf_pg_50p_{idx}",
                        business_name="ScaleBench Systems Inc.",
                        official_website="https://scalebench.example",
                        description="Enterprise SaaS developer tools and CI/CD observability platform.",
                        objectives=("Maintain sub-second deployment telemetry across enterprise clusters",),
                        authorized_documents=docs,
                    )
                )
                latencies.append(time.perf_counter() - t0)
                assert res.failed_tasks == ()
            return {
                "skipped": False,
                "pages": 50,
                "iterations": iterations,
                "latency_seconds": _percentiles(latencies),
                "passes_120s_p95_target": _percentiles(latencies)["p95"] <= 120.0,
            }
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


async def run_performance_suite() -> dict[str, Any]:
    engine = BusinessUnderstandingEngine(EngineConfig(offline_only=True))

    # 1. Page-count scaling sensitivity (10, 15, 25, 50 pages)
    scaling: dict[str, Any] = {}
    for n_pages in (10, 15, 25, 50):
        docs = _synthetic_pages(n_pages)
        reps = 20 if n_pages == 50 else 5
        samples: list[float] = []
        tracemalloc.start()
        for r in range(reps):
            t0 = time.perf_counter()
            res = await engine.analyze(
                BusinessInput(
                    tenant_id="perf_scale",
                    run_id=f"scale_{n_pages}_{r}",
                    business_name="ScaleBench Systems Inc.",
                    official_website="https://scalebench.example",
                    description="Enterprise SaaS developer tools and CI/CD observability platform.",
                    objectives=("Maintain sub-second deployment telemetry",),
                    authorized_documents=docs,
                )
            )
            samples.append(time.perf_counter() - t0)
            assert res.failed_tasks == ()
        _, peak_traced = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        pcts = _percentiles(samples)
        scaling[f"{n_pages}_pages"] = {
            "iterations": reps,
            "latency_seconds": pcts,
            "throughput_pages_per_sec": round(n_pages / max(pcts["p50"], 1e-6), 2),
            "tracemalloc_peak_mb": round(peak_traced / (1024 * 1024), 3),
        }

    # 2. HTTP pooling before/after benchmark
    pooling = await benchmark_http_pooling(n_pages=24)

    # 3. Model cache before/after benchmark
    model_cache = benchmark_model_cache()

    # 4. Native PostgreSQL 50-page batched persistence benchmark
    pg_bench = await benchmark_native_postgres_50p(iterations=5)

    # 5. Complete OS process RSS
    os_rss = get_os_process_rss_mb()

    report = {
        "suite": "engine01_multi_track_performance_v2",
        "environment": {
            "python_version": sys.version.split()[0],
            "platform": platform.platform(),
            "processor": platform.processor(),
        },
        "offline_page_scaling": scaling,
        "http_pooling_before_vs_after": pooling,
        "model_cache_before_vs_after": model_cache,
        "native_postgres_50page_batched": pg_bench,
        "os_process_memory": {
            **os_rss,
            "target_peak_rss_max_mb": 1024.0,
            "passes_rss_target": float(os_rss["peak_rss_mb"]) <= 1024.0,
        },
    }
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    out_path = REPORTS_DIR / "performance_profile_v2.json"
    out_path.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))
    print("Performance report sha256:", sha256_text(canonical_json(report))[:16])
    return report


if __name__ == "__main__":
    asyncio.run(run_performance_suite())
