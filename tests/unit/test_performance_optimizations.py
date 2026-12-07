"""Regression tests verifying HTTP pooling speedup, model cache, and OS process RSS measurement."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "benchmarks" / "evaluation"))

from run_performance_suite import (  # noqa: E402  # type: ignore[import-not-found]
    benchmark_http_pooling,
    benchmark_model_cache,
    get_os_process_rss_mb,
)


def test_os_process_rss_measurement_returns_positive_bounds() -> None:
    rss = get_os_process_rss_mb()
    assert rss["peak_rss_mb"] > 10.0
    assert rss["peak_rss_mb"] < 1024.0


def test_model_cache_provides_large_speedup() -> None:
    res = benchmark_model_cache()
    assert res["speedup_factor"] >= 10.0


@pytest.mark.asyncio
async def test_shared_pooled_fetcher_outperforms_per_request_client() -> None:
    res = await benchmark_http_pooling(n_pages=16)
    assert res["pages"] == 16
    assert res["optimized_pooled_fetcher_seconds"] < res["baseline_per_request_client_seconds"]
    assert res["speedup_factor"] >= 1.5
