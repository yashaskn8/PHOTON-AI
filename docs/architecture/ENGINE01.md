# Photon AI — Engine 01: Business Understanding Engine Architecture

## Pipeline Flow

```text
BusinessInput (Authorized Request)
  -> Prohibited-Import & Config Validation
  -> Restricted Acquisition (optional live mode; SSRF/DNS/redirect/robots/byte guards)
  -> Structure-Preserving Extraction (lxml HTML/JSON-LD/tables/cards + deduplication)
  -> Trusted Manifest-Bound Evidence Registration (SHA-256 canonical manifest root)
  -> Deterministic Lease-Fenced Coordinator (PostgreSQL SKIP LOCKED + generation fencing)
      Layer 1: A01 Discovery -> A02 Website Intelligence -> A03 Extraction Audit
      Layer 2 (parallel, order-invariant): A04..A11 Specialized Business Intelligence Agents
      Layer 3: A12 Evidence & Provenance Validation
      Layer 4: A13 Scope/Temporal Contradiction & Profile Verification
      Layer 5: A14 Business Knowledge Graph Construction & Integrity Check
  -> Versioned Machine-Readable Business Profile + Relational KG persisted across 6 PG Schemas
```

## 14 Production Agents (`src/photon/engine01/agents/`)

| Agent | Module | Responsibility |
| --- | --- | --- |
| `A01` | `agents/intake.py` | Business identity resolution, official domains, legal-entity ambiguity & coverage gaps |
| `A02` | `agents/intake.py` | Permitted page classification, crawl prioritization, bounded follow-up acquisition tasks |
| `A03` | `agents/intake.py` | Structure-preservation audit, hash integrity check, incomplete/duplicate content report |
| `A04` | `agents/classification.py` | NAICS-aligned hierarchical industry & subindustry classification (pure-JSON calibrated TF-IDF linear model + abstention) |
| `A05` | `agents/classification.py` | Multilabel business model & revenue model reasoning (pure-JSON OVR model + anchored rules) |
| `A06` | `agents/commercial.py` | Products, features, pricing plans (amount/currency/period), expired-price filtering, limitations, value propositions |
| `A07` | `agents/commercial.py` | Target segments, documented customers, workflows (logo walls explicitly rejected as usage stats) |
| `A08` | `agents/commercial.py` | Attributed customer pain points separating documented vs inferred problems |
| `A09` | `agents/capability.py` | Documented technical AI vs advertised AI hype vs deterministic automation vs explicit negative AI statements |
| `A10` | `agents/capability.py` | Declared vs documented business objectives & strategic priorities with temporal applicability |
| `A11` | `agents/capability.py` | Documented data sources, formats, quality constraints, privacy rules & explicit unknown readiness gaps |
| `A12` | `agents/assurance.py` | Manifest digest check, Unicode anchor verification, independent source family counting |
| `A13` | `agents/assurance.py` | Scope- & temporal-interval contradiction detection, claim downgrading, zero-verified invariant, bounded follow-ups |
| `A14` | `agents/assurance.py` | Entity resolution, alias preservation, typed evidence-backed KG edges, integrity verification |

## Native PostgreSQL 6-Schema Model (`migrations/001_init.sql`, `migrations/002_roles_and_grants.sql`)

- `runtime`: `businesses`, `analysis_runs`, `agent_tasks`, `task_attempts`, `agent_execution_events` + `claim_task`/`finish_task`/`fail_task`/`cancel_run`
- `evidence`: `sources`, `documents`, `evidence_snapshots`, `document_sections` (GIN `tsvector` FTS), `evidence_manifests`, `evidence_anchors`
- `intelligence`: `entities`, `entity_aliases`, `candidate_claims`, `claim_evidence_links`, `kg_relationships`
- `verification`: `contradictions`, `verification_results`, `confidence_records`
- `profiles`: `business_profiles` (versioned JSON + `profile_sha256` + `manifest_sha256`)
- `audit`: `schema_migrations`, `audit_events`, `retention_policies`, `purge_tenant_run`

Every tenant-scoped table enforces composite `(tenant_id, run_id)` foreign keys plus `ENABLE/FORCE ROW LEVEL SECURITY` scoped to transaction-local `photon.tenant_id`, accessed exclusively by the non-owner `photon_app` (`NOSUPERUSER NOBYPASSRLS`) role with `asyncpg` pool `RESET photon.tenant_id`.

## Strict Layer Boundaries (`.importlinter`)

Verified via `lint-imports`:
`cli -> engine -> agents -> {knowledge_graph | verification | intelligence | extraction | acquisition} -> runtime -> {persistence | evidence} -> security -> config -> contracts`.
Business intelligence agents (`A04`–`A14`) are strictly forbidden from importing `httpx` or `urllib`.
