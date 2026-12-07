# ADR-003: Manifest-Bound Evidence Integrity & Defense-in-Depth PostgreSQL Isolation

- **Status:** Accepted
- **Date:** 2026-12-07

## Context

Iteration 06 demonstrated that hashing document body text alone allows source-origin promotion (`vendor_marketing` -> `official_pricing`) and cross-product/cross-period conflation. Similarly, PostgreSQL RLS alone is bypassed by table owners and vulnerable to pooled-connection session variable bleed.

## Decision

1. Bind every registered evidence section's `(tenant_id, run_id, section_id, origin, subject, validity_period, source_family, source_url, retrieved_at, body_sha256)` into a canonical manifest digest verified via constant-time `hmac.compare_digest` against a controller-supplied trust root.
2. Enforce six logical PostgreSQL schemas (`runtime`, `evidence`, `intelligence`, `verification`, `profiles`, `audit`) with composite `(tenant_id, run_id)` foreign keys, `ENABLE ROW LEVEL SECURITY` + `FORCE ROW LEVEL SECURITY`, dedicated `photon_migrator` (DDL owner) vs `photon_app` (`NOSUPERUSER NOBYPASSRLS`) roles, transaction-local `SET LOCAL photon.tenant_id`, and `asyncpg` pool `reset` clearing session GUCs.
3. Never promote vendor advertising to `verified`; separate `integrity`, `authenticity`, `attribution`, `entailment`, `source_reliability`, `independent_corroboration`, and `functional_verification`.

## Consequences

- Tampered snapshots, promoted origins, cross-tenant rows, and stale pooled sessions are deterministically rejected at both Python and PostgreSQL layers.
