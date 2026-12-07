# Photon AI — Engine 01: Business Understanding Engine (BUE)

> **Qualification Status:** Locally implemented, tested against native PostgreSQL 17.11, statically audited, and benchmarked on a developer-authored synthetic set. **Independent qualification: `BLOCKED`** (single-agent execution override; no third-party independently annotated 600-business ground truth or fresh-context external verifier). **Production Verdict: `NO-GO`** until independent qualification completes.

## Overview

Engine 01 autonomously analyzes an authorized business and emits a versioned, evidence-backed, machine-readable Business Profile and relational Business Knowledge Graph.

### Non-Negotiable Constraints Enforced
- **Zero external LLMs, zero local LLMs, zero LLM callbacks, zero generative weights** (enforced at runtime via `photon.engine01.security.prohibited` and statically via `ast-grep`).
- **Zero Docker anywhere** (native Python 3.12+ and native PostgreSQL 17/18).
- **Minimal 9-package permissive production runtime** (`asyncpg`, `httpx`, `lxml`, and 6 permissive transitive dependencies; zero GPL/LGPL, zero `pickle`/`joblib` deserialization).
- **14 specialized non-LLM production agents (`A01`–`A14`)** executing `Observe -> Assess -> Decide -> Execute -> Evaluate -> Emit -> Terminate` under a deterministic, lease-fenced PostgreSQL coordinator.
- **Native PostgreSQL 6-schema persistence** (`runtime`, `evidence`, `intelligence`, `verification`, `profiles`, `audit`) with composite `(tenant_id, run_id)` foreign keys, `FORCE ROW LEVEL SECURITY`, and separated `photon_migrator` vs `photon_app` (`NOBYPASSRLS`) roles.

## Native Installation (Zero Docker)

```bash
# 1. Create Python 3.12+ virtual environment
python3.12 -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate

# 2. Hash-pinned runtime installation (9 packages, zero copyleft)
pip install --require-hashes -r requirements.lock.txt
pip install --no-deps -e .

# Optional: dev + offline classical ML training dependencies
pip install --require-hashes -r requirements-dev.lock.txt
```

## CLI Usage (`photon-bue`)

```bash
# Verify zero prohibited imports and SHA-256 pure-JSON model integrity
photon-bue verify-compliance

# Apply versioned PostgreSQL migrations (native PostgreSQL 17/18)
photon-bue migrate --dsn "postgresql://photon_migrator@127.0.0.1:5432/photon_bue"

# Analyze an authorized business input (offline-first by default)
photon-bue analyze --input business.json --output profile.json

# Analyze with durable native PostgreSQL persistence (restricted photon_app role)
photon-bue analyze --input business.json --dsn "postgresql://photon_app@127.0.0.1:5432/photon_bue"
```

## Programmatic Interface

```python
import asyncio
from photon.engine01 import BusinessInput, BusinessUnderstandingEngine, EngineConfig

async def run() -> None:
    engine = BusinessUnderstandingEngine(EngineConfig(offline_only=True))
    result = await engine.analyze(
        BusinessInput(
            tenant_id="tenant_01",
            run_id="run_001",
            business_name="Meridian PayTech Inc.",
            official_website="https://meridianpay.example",
            description="Payment processing gateway with ACH transfers and card settlement.",
            objectives=("Expand European SEPA settlement coverage in 2026",),
        )
    )
    print(result.profile_sha256, result.profile["industry"]["primary"])

asyncio.run(run())
```

## Verification & Documentation

- Architecture: [ENGINE01.md](docs/architecture/ENGINE01.md)
- ADRs: [docs/decisions/](docs/decisions/)
- Research Evidence: [source-register.tsv](docs/research/source-register.tsv), [evidence-ledger.tsv](docs/research/evidence-ledger.tsv)
- Qualification Status & Blockers: [STATUS.md](docs/qualification/STATUS.md), [KNOWN_GAPS.md](docs/qualification/KNOWN_GAPS.md), [ACCEPTANCE_CRITERIA.md](docs/qualification/ACCEPTANCE_CRITERIA.md), [TOOL_REGISTER.md](docs/qualification/TOOL_REGISTER.md)
- Supply Chain & Licensing: [sbom.cdx.json](docs/qualification/sbom.cdx.json), [LICENSE_INVENTORY.md](docs/qualification/LICENSE_INVENTORY.md), [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)
