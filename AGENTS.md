# Photon AI — Engine 01: Business Understanding Engine (AGENTS.md)

## Scope

This repository implements **Engine 01 — Business Understanding Engine (BUE)** of Photon AI.
Engine 02, subsequent engines, and the master Photon orchestrator are strictly out of scope.

## Non-Negotiable Runtime Constraints

- Python 3.12+ backend (`src/photon/engine01/`).
- Native PostgreSQL (17/18) as the sole mandatory persistent store.
- Zero Docker anywhere (development, testing, CI, production).
- Zero external LLMs, zero local LLMs, zero LLM callbacks, zero generative model weights.
- Zero mandatory external API keys, paid APIs, or mandatory cloud dependencies.
- Classical ML (`scikit-learn` trained weights exported to signed pure-JSON numerical artifacts — no `pickle`/`joblib.load` in runtime), statistical NLP, deterministic rules, and PostgreSQL relational graphs.
- 14 logical non-LLM production agents (`A01`–`A14`) orchestrated by a deterministic, lease-fenced, budget-bounded PostgreSQL-backed coordinator.

## Architecture Layers & Import Boundaries

1. `photon.engine01.contracts` / `photon.engine01.config` — Core immutable types, canonical JSON, digests, budgets, taxonomy enums. Zero imports from persistence, acquisition, or agents.
2. `photon.engine01.security` — URL/SSRF validation, content sanitization, privacy redaction, prohibited-import verification.
3. `photon.engine01.evidence` — Manifest-bound trusted evidence registration, Unicode code-point anchors, lineage & source independence tracking.
4. `photon.engine01.persistence` — Native PostgreSQL (`asyncpg`) schema migrations, tenant-scoped RLS session management, durable task store, evidence/claim/graph/profile persistence.
5. `photon.engine01.runtime` — Deterministic autonomous coordinator (`Observe -> Assess -> Decide -> Execute -> Evaluate -> Emit -> Terminate`), lease-generation fencing, bounded retries, deterministic tie-breaking.
6. `photon.engine01.acquisition` — Restricted authorized HTTP acquisition with SSRF defense, redirect validation, robots.txt compliance, size/timeout/budget limits.
7. `photon.engine01.extraction` — Structure-preserving HTML/JSON-LD/table/card/document extraction with exact source offsets and duplicate detection.
8. `photon.engine01.intelligence` — Proprietary business ontology, NAICS-aligned hierarchical taxonomy, classical TF-IDF + calibrated linear models (pure JSON weights), domain extractors.
9. `photon.engine01.verification` — Scope-aware aggregation, temporal interval comparison, contradiction detection, evidence sufficiency & downgrade rules, calibration & abstention.
10. `photon.engine01.knowledge_graph` — Entity resolution, alias preservation, typed evidence-backed relationships, graph integrity & conflict validation.
11. `photon.engine01.agents` — Production agents `A01` through `A14`, each adhering to the bounded autonomous agent contract.
12. `photon.engine01.engine` / `photon.engine01.cli` — Integrated Engine 01 API and `photon-bue` CLI.

## Verification & Qualification Discipline

- Never claim `QUALIFIED` or `INDEPENDENTLY VERIFIED` without frozen, independently authored ground truth and fresh-context independent review.
- Preserve all prior regression contracts (`tests/regression/iter6/`).
- Run `ruff`, `pyright`, `bandit`, `ast-grep`, `lint-imports`, `pytest`, `pip-audit`, `pip-licenses`, `gitleaks`, `actionlint`, `zizmor`, and native PostgreSQL tests before committing.
- Update `graphify` (`graphify update .`) and `codegraph` after code changes.
