# ADR-001: PostgreSQL Driver (`asyncpg`) and Proprietary Deterministic Scheduler

- **Status:** Accepted
- **Date:** 2026-12-07

## Context

Engine 01 requires a native PostgreSQL persistence layer and a bounded, durable multi-agent task coordinator supporting lease-generation fencing, deterministic tie-breaking, composite `(tenant_id, run_id)` isolation, and crash recovery under zero-Docker, zero-copyleft runtime constraints.

## Alternatives Evaluated

1. **Proprietary PostgreSQL scheduler on `asyncpg==0.32.0`**
   - Transitive runtime packages: **1** (`asyncpg`).
   - License: **Apache-2.0**.
   - Supports native composite `(tenant_id, run_id, task_id)` PKs, `FOR UPDATE SKIP LOCKED`, `generation` fencing tokens, `FORCE ROW LEVEL SECURITY` with `SET LOCAL photon.tenant_id`, and `asyncpg.create_pool(..., reset=...)`.
2. **`procrastinate==3.12.0`**
   - Transitive runtime packages: **10** (includes `psycopg==3.3.9` under **LGPL-3.0-only**).
   - Manages its own `procrastinate_jobs` schema without composite tenant/run foreign keys or custom `Observe->Assess->Decide->Execute->Evaluate->Emit->Terminate` budget fencing.
3. **`dbos==3.7.0`**
   - Transitive runtime packages: **11** (includes `psycopg==3.3.9`, `psycopg-binary` under **LGPL-3.0-only**, plus `sqlalchemy`, `greenlet`, `pyyaml`).
   - Introduces ORM overhead and LGPL copyleft into the proprietary runtime.

## Decision

Adopt `asyncpg==0.32.0` and a proprietary PostgreSQL-backed deterministic scheduler in `migrations/001_init.sql` and `src/photon/engine01/runtime/coordinator.py`.

## Consequences

- Zero LGPL/GPL dependencies in production runtime.
- Full SQL-level enforcement of tenant isolation, lease expiration recovery, stale-worker rejection, and deterministic priority/tie-break ordering.
- Comparative runtime metrics are recorded in `benchmarks/reports/scheduler_comparison.json`.
