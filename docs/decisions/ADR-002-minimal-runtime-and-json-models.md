# ADR-002: Minimal 9-Package Runtime Closure & Pure-JSON Numerical ML Artifacts

- **Status:** Accepted
- **Date:** 2026-12-07

## Context

Engine 01 requires classical statistical NLP/ML (TF-IDF + regularized linear classification + probability calibration) while prohibiting untrusted executable deserialization (`pickle`, `joblib.load`), LLMs, generative weights, and copyleft dependencies in production runtime.

## Evidence

Auditing actual wheel license files with `pip-licenses --with-license-file` revealed that `scipy==1.18.1` (transitive dependency of `scikit-learn==1.9.1`) bundles `libgfortran`/`libgcc` runtime notices containing GPL-3.0 + GCC Runtime Library Exception text, and `scikit-learn` pulls in `cloudpickle` and `joblib`.

## Decision

1. Keep `scikit-learn==1.9.1` strictly in `[project.optional-dependencies] train` and `dev`.
2. Train classical TF-IDF + LogisticRegression + temperature-calibrated models offline with `scikit-learn` and export explicit numerical weights (`vocabulary`, `idf`, `coef`, `intercept`, `classes`, `temperature`, `sha256`) to JSON under `resources/models/`.
3. Execute inference at production runtime using pure-Python linear algebra with SHA-256 integrity verification.
4. Enforce numerical equivalence (`max_abs_diff < 1e-12`) between `scikit-learn` and pure-Python runtime inference in automated unit tests.
5. Keep production runtime closure to exactly 9 permissive packages (`asyncpg`, `httpx`, `lxml`, `anyio`, `certifi`, `h11`, `httpcore`, `idna`, `typing-extensions`) pinned by SHA-256 in `requirements.lock.txt`.

## Consequences

- Zero `pickle`/`joblib` deserialization surface; enforced via `ast-grep`.
- Zero GPL/LGPL text in any production runtime wheel.
- Minimal memory footprint and instant cold start.
