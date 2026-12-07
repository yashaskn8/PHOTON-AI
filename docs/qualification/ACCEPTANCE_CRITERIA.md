# Engine 01 — Frozen Acceptance Criteria

This document freezes all mandatory accuracy, architectural, security, performance, and dependency acceptance criteria prior to independent qualification.

## 1. Mandatory Accuracy Thresholds (Section 18)

| Metric | Threshold | Notes |
| --- | --- | --- |
| Business identity accuracy | >= 98.0% | Exact normalized legal/brand identity resolution |
| Primary industry accuracy | >= 90.0% | NAICS-aligned top-level sector |
| Hierarchical industry macro-F1 | >= 85.0% | Sector + subindustry hierarchy |
| Business model macro-F1 | >= 88.0% | Multilabel macro-F1 |
| Revenue model precision | >= 95.0% | Zero unsupported revenue guesses |
| Product extraction precision | >= 95.0% | Named products/services |
| Product extraction recall | >= 85.0% | Documented catalog coverage |
| Customer segment precision | >= 92.0% | Target segment claims |
| Customer segment recall | >= 80.0% | Documented segment coverage |
| Customer pain-point precision | >= 90.0% | Attributed problems only |
| Customer pain-point recall | >= 75.0% | Documented problem coverage |
| Existing AI capability precision | >= 95.0% | Marketing hype rejected; negative statements preserved |
| Existing AI capability recall | >= 85.0% | Documented technical AI features |
| Evidence attribution accuracy | >= 98.0% | Exact anchor quote, span, snapshot hash & source lineage |
| Contradiction detection F1 | >= 85.0% | Same-scope, overlapping-period true conflicts only |
| Unknown-information handling | >= 95.0% | Explicit `unknown` on unanswerable fields |
| Unsupported claim rate | <= 1.0% | Claims without valid registered evidence anchor |
| Unsupported claims marked `verified` | 0 | Hard zero tolerance |
| Expected Calibration Error (ECE) | <= 0.05 | 10-bin reliability diagram across calibrated predictions |
| Eligible accessible-page crawl success | >= 95.0% | Permitted non-blocked pages within budget |

### Additional Field-Specific Thresholds (Established Pre-Qualification)

| Field / Dimension | Metric | Threshold |
| --- | --- | --- |
| Pricing structures (plan, amount, currency, period) | Exact tuple precision / recall | >= 95.0% / >= 85.0% |
| Product hierarchy & feature relationships | Edge precision / recall | >= 92.0% / >= 80.0% |
| Value propositions | Attribution-backed precision | >= 90.0% |
| Business objectives (declared vs inferred separation) | Origin classification accuracy | >= 95.0% |
| Customer workflows | Precision / recall | >= 90.0% / >= 75.0% |
| Data readiness & constraints | Unknown-preservation accuracy | >= 95.0% |
| Knowledge graph integrity | Dangling edge / orphan entity / unanchored edge rate | 0.0% (hard zero) |

## 2. Architectural & Security Qualification Gates (Section 19)

- Equivalent canonical output across frozen-evidence replays: 100% (0 diffs).
- Equivalent final profiles across permitted task execution orders: 100% (0 diffs).
- Duplicate logical task effects in qualification fixtures: 0.
- Stale-worker result overwrites: 0.
- Unauthorized task executions: 0.
- Tested cross-tenant access violations (real PostgreSQL roles + RLS + composite FKs): 0.
- Conflicting registered evidence identity acceptances: 0.
- Altered benchmark / tampered manifest acceptances: 0.
- Unsupported verified claims: 0.
- Hard security violations (SSRF, redirect to private IP, HTML/prompt injection execution, pickle deserialization): 0.
- Prohibited runtime dependencies (LLMs, generative weights, GPL/LGPL copyleft, Docker, cloud SDKs): 0.
- Unauthorized network callbacks during frozen-evidence replay: 0.

## 3. Performance & Scalability Targets (Section 19)

- Workload: Fixed 50-page non-browser HTML/structured-document corpus per business analysis run.
- p95 analysis latency: <= 120.0 seconds.
- Peak RSS memory: <= 1024 MB (1 GB).
- Declared reference hardware/software environment recorded in every benchmark report.

## 4. Independent Verification Rule

- No threshold above may be marked `INDEPENDENTLY VERIFIED` or `QUALIFIED` when evaluated only on synthetic fixtures or labels authored by the implementation agent.
- Under the single-agent execution override (no independent fresh-context development subagents and no third-party independently annotated 600-business ground truth), independent qualification MUST be reported as `BLOCKED` and final production verdict MUST remain `NO-GO`.
