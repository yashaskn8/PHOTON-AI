# Engine 01 Qualification Status

**Date:** 2026-12-08  
**Audit Reference Baseline:** `250ddec367071fb71cc484a176bf30ae2944ab39` (CI Run `47895308640`)  
**Production Verdict:** **NO-GO** (`Independent Qualification: BLOCKED`)

## Blocker Resolution & Verification Matrix

| Milestone / Subsystem | Status | Reproducible Local Evidence |
| --- | --- | --- |
| M00 — Iteration 06 Regression Preservation | `LOCALLY TESTED` | 24/24 Iteration 06 tests pass; frozen SHA-256 contract hashes intact (`tests/regression/iter6/`) |
| M01 — Dependency & License Closure | `LOCALLY TESTED` | Zero new runtime dependencies: 9-package permissive `requirements.lock.txt`, 0 CVEs (`pip-audit --strict`), 0 GPL/LGPL, CycloneDX SBOM |
| M02 — Native PostgreSQL 6-Schema, RLS & Batched Persistence | `LOCALLY TESTED` | `photon_app` (`NOBYPASSRLS`) + forced RLS + `require_postgres=True` enforcement + pre-acquisition durable `create_run` + `executemany` batching (50-page PG p95 `0.679s`) |
| M03 — Deterministic Autonomous Runtime (`A01`–`A14`) | `LOCALLY TESTED` | Lease-generation fencing, 5-worker claim race, crash recovery, permutation invariance, bounded A13->fetcher feedback loop |
| M04 — Acquisition Hardening, RFC 9309, Pooling & Deadlock Fix | `LOCALLY TESTED` | Shared bounded `AsyncClient` (`3.71x` speedup / `73.05%` latency cut), `trust_env=False`, `CachedAsyncDnsResolver`, `registrable_domain` (isolates `github.io`), RFC 9309 2xx/4xx/5xx/unreachable robots, per-origin circuit breaker (halts 403/timeout storms in <=3 req), recursive `<sitemapindex>`, non-destructive pagination URL normalization, non-reentrant redirect semaphore fix |
| M05 — Extraction, Provenance & Near-Duplicate Deflation | `LOCALLY TESTED` | `raw_document_sha256` + `transform_version="extract-v2"` on every `EvidenceSection`; 4-gram Jaccard (`>= 0.75`) near-duplicate syndication collapsing |
| M06 — NAICS Subindustry Expansion, A05 Precision & Nuance | `LOCALLY TESTED` | 6 new B2B subindustries (`industrial_engineering_software`, `clinical_research_cro`, `semiconductor_manufacturing`, `contract_manufacturing_ems`, `energy_services`, `infrastructure_environmental_engineering`), pure-JSON model cache (`79.0x` speedup), zero entity leakage across all 26 GT firms, `revenue_model` non-overinference, generic `"Contact us"` non-pricing, `ai_research_or_future`, `entity_compliance_posture`, `public_document_artifact` |
| M07 — Strict Atomic Evaluator (`atomic-v2`) | `LOCALLY TESTED` | Dual reporting (all-business E2E + conditional reachable), exact normalized identity (rejects first-word spoofing), strict single primary + subindustry macro-F1, multilabel BM micro/macro-F1, ALL-status claim auditing, separated coverage, `null` empty denominators, Brier + 10-bin reliability + provenance envelope |
| M08 — Live 6-Enterprise Regression (`regression_6_v3.json`) | `LOCALLY TESTED` | **6/6 (100%) reachable** (`Kuehne+Nagel`: 0->15 pages, 5.90s), **100%** exact identity, **100%** single primary industry, **83.3%** subindustry, **0.909** BM micro-F1 (`0` revenue FP), **100%** pricing honesty, **0/191** unsupported claims, **100%** KG integrity |
| M09 — Live 20 Unseen Difficult B2B Enterprises (`unseen_20_generalization_report.json`) | `LOCALLY TESTED` | Zero-shot unseen baseline: **17/20 (85%)** reachable (3 external 403/robots stopped in 0.61–0.73s with 1 req each), **94.1% reachable / 80.0% E2E** exact identity, **88.2% reachable / 75.0% E2E** primary industry, **70.6% reachable** subindustry, **100%** pricing honesty, **0/559** unsupported claims, **100%** KG integrity; exposed A05 0.0% BM recall (fixed post-run and verified on `regression_6_v3.json`) & live ECE under-confidence (`0.283`) |
| M10 — Multi-Track Performance & Complete OS Peak Process RSS | `LOCALLY TESTED` | 50-page offline p95 `0.437s` (`121.3 pages/s`), 50-page native PG p95 `0.679s`, complete OS peak RSS `62.51 MiB` (perf suite) / `98.51 MiB` (26 live enterprises) vs `1024 MiB` target |
| M11 — Static Quality, Security & Workflow Gates | `LOCALLY TESTED` | `ruff` 0, `pyright` 0, `bandit` 0, `ast-grep` 0, `lint-imports` 2/2 kept, `vulture`, `radon`, `actionlint` 0, `zizmor` 0, `gitleaks` 0, `sha256sum -c` on all frozen GT files |
| M12 — Independent 600-Business Third-Party Qualification | `BLOCKED` | Handoff design published (`docs/qualification/INDEPENDENT_600_BENCHMARK_DESIGN.md`); requires external annotators & fresh-context verifier |

## Why Production Verdict Remains `NO-GO`

1. **Independent Qualification (`BLOCKED`):** All synthetic, regression-6, and unseen-20 ground truth sets were authored and run in-session; production `GO` requires external blind 600-business execution (`docs/qualification/INDEPENDENT_600_BENCHMARK_DESIGN.md`) and fresh-context independent review.
2. **Live Probability Calibration (`OPEN`):** On the 17 reachable unseen B2B enterprises, TF-IDF linear softmax probabilities are systematically under-confident (`ECE = 0.283`, `Brier = 0.154`, e.g., mean confidence ~`0.66` at `100%` accuracy), exceeding the `ECE <= 0.08` production target until calibrated on a held-out real corporate corpus.
3. **Post-A05 Fix Unseen Verification (`OPEN`):** The A05 business-model recall fix (`0.000 -> 0.909` on `regression_6_v3.json`) must be validated on a fresh unseen enterprise cohort rather than retroactively overclaiming on `unseen_20`.
4. **Repository Visibility (`OPEN`):** `https://github.com/yashaskn8/PHOTON-AI` remains `isPrivate: false` (requires owner toggle in GitHub Settings).
