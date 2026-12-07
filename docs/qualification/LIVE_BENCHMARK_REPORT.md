# Photon AI Engine 01 — Live Enterprise & Unseen Generalization Benchmark Report

**Date:** 2026-12-08  
**Execution Mode:** Strictly autonomous, zero hints (ONLY `business_name` + `official_website` passed to `BusinessUnderstandingEngine`), zero LLMs, native PostgreSQL 17.11, zero Docker.  
**Independent Qualification Status:** `BLOCKED` (ground truth authored within this session from public sources; no external third-party annotation team or fresh-context verifier).  
**Production Verdict:** **`NO-GO`**

---

## 1. Development & Regression Case: Lloyd's Register (`https://www.lr.org/`)

- **Frozen Ground Truth:** `benchmarks/ground_truth/lloyds_register_gt.json`
- **SHA-256:** `6a12bcad47c4878972b9edcd198ba8d86e275d2238f469b38cbcf1b8a6f977ae`

### Baseline (`b1c7eba`) vs Post-Correction (`lr_post_fix_v2`)

| Dimension / Metric | Unmodified Baseline (`lr_baseline_v1`) | Post-Correction (`lr_post_fix_v2`) | Root Cause & General-Purpose Fix |
| --- | --- | --- | --- |
| Live pages fetched | `1` (homepage only) | `14` unique evergreen pages (`robots.txt` + `sitemap.xml` + priority BFS) | Added `RestrictedFetcher.crawl_authorized_site` with robots/sitemap/dedup/archive deprioritization |
| Extracted sections | `59` | `482` | Added JSON-LD `@graph` unwrapping, `<main>` preference, nav/footer filtering, temporal URL/date inference |
| Total anchored claims | `7` | `52` | Generalized enterprise extractors across A01, A04–A11 without synthetic colon-label dependency |
| Primary industry | `professional_services` (conf `0.282`) | `professional_services` (NAICS `541611`) | Expanded general TIC & industrial assurance corpus + retrained pure-JSON TF-IDF weights |
| Subindustry | `management_consulting` (WRONG) | `maritime_engineering_assurance` (CORRECT) | Added `testing_inspection_certification` & `maritime_engineering_assurance` NAICS-aligned subindustries |
| Business models | `["unknown"]` (FN) | `["professional_services_retainer", "enterprise_licensing"]` | Added general B2B advisory/certification & enterprise software licensing rules |
| Revenue models | `["unknown"]` (FN) | `["project_or_hourly_fee", "enterprise_annual_license"]` | Added general B2B fee & annual software license signals |
| Products / services extracted | `0` (FN) | `6` (`Classification and certification`, `marine classification`, `Statutory compliance`, `technical advisory`, `energy transition advisory`, `Digital Twin`) | Added general B2B offering extraction |
| Customer segments | `["logistics_shippers"]` | `["developers_engineering", "logistics_shippers", "maritime_shipowners_operators", "industrial_manufacturers"]` | Expanded B2B industrial/maritime/energy/regulator segments |
| Customer pain points | `0` (FN) | `4` (`operational_safety_risk`, `compliance_risk`, `supply_chain_disruption`, etc., cleanly marked `inferred`) | Added general B2B risk/compliance/decarbonisation pain-point taxonomy |
| Business objectives | `0` (FN) | `2` (`engineer a safer world`, digital transformation commitment) | Added natural-language strategic mission/purpose/commitment rules |
| Regulatory & safety constraints | `0` (FN) | `11` (`IMO`, `EU ETS`, `FuelEU Maritime`, `MARPOL`, `SOLAS`, `classification rules`, `ISO 9001`, `ISO 14001`, `ISO 45001`, `ISPS Code`, `ISM Code`) | Added general regulatory/safety-critical standard extraction in A11 |
| AI capability precision | `0` claims (FN) | `0` false positives (eliminated 15 v1 false positives on third-party `"Digital Twin Ready AiP"` awards; abstained cleanly when AI assurance page fell outside top-14 crawl) | Separated third-party AI certification/AiP from internal AI in A09 |
| False `founded_year` bug | None | Fixed v1 false attribution (`2012` belonged to Foundation, not LR 1760) via parent-entity window guard | General entity-attribution window check in A01 |
| Knowledge graph | `6` entities / `5` edges | `48` entities / `47` edges (`integrity_valid: true`) | Added `OWNED_BY`, `HAS_SUBSIDIARY`, `DIVESTED_ENTITY`, `SUBJECT_TO_REGULATION`, `OFFERS_AI_ASSURANCE_SERVICE` |
| Unsupported verified claims | `0` | `0` | Hard zero invariant maintained |
| Native PG 17.11 tasks / events | `14` tasks / `98` events | `14` tasks / `98` events | Persisted across all 6 schemas under restricted `photon_app` role |
| Latency / Peak traced RAM | `3.73s` / `9.26 MB` | `11.47s` / `7.91 MB` | Well within `<= 120s` and `<= 1024 MB` targets |

### Remaining Lloyd's Register Misses (Honest Disclosure)
- **Parent ownership (`Lloyd's Register Foundation`) & 2021 `LRQA` divestment**: Not captured within the 15-page crawl budget because governance/ownership details on `lr.org` use phrasing/pages outside the top-14 sitemap selection; requires deeper corporate-governance page discovery or public registry integration (e.g., Companies House API).
- **Pricing model (`undisclosed_custom_enterprise`)**: Missed on `lr_post_fix_v2` because `"Contact us"` on `lr.org` lived in `<nav>`/`<footer>` chrome stripped by the extractor (captured on 3/4 crawlable unseen enterprises where CTA copy appeared in `<main>`).
- **Third-party AI Assurance (`Marine AI Register`, `AI Assurance Framework`)**: Pages were beyond the 15-page crawl cap (`365` links discovered).

---

## 2. Unseen Generalization Challenge (5 Held-Out B2B Enterprises)

- **Frozen Ground Truth:** `benchmarks/ground_truth/unseen_5_b2b_gt.json`
- **SHA-256:** `77996bc0fbf290453269bd8c36ce18594ab5857408705803e5fef25575ce8372`
- **Raw Report:** `benchmarks/reports/unseen_5_generalization_report.json`

| Unseen Enterprise | Pages | Sections | Claims | Industry (Hit?) | Subindustry | Business Model (Prec) | Pricing Model | Coverage | KG (E/R) | Latency / RAM | Notes / Failures Exposed |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| **DNV** (`dnv.com`) | `10` | `305` | `16` | `professional_services` (**HIT**) | `maritime_engineering_assurance` | `professional_services_retainer` (`1.00`) | `undisclosed_custom_enterprise` | `72.7%` | `15 / 14` | `10.38s` / `7.66 MB` | Missed parent foundation & Synergi/Veracity software within 10-page cap |
| **SGS** (`sgs.com`) | `10` | `143` | `11` | `professional_services` (**HIT**) | `testing_inspection_certification` | `professional_services_retainer` (`1.00`) | `undisclosed_custom_enterprise` | `72.7%` | `10 / 9` | `5.09s` / `5.04 MB` | Shallow top-10 crawl yielded 0 product & 0 regulatory claims |
| **Bureau Veritas** (`group.bureauveritas.com`) | `10` | `143` | `13` | `professional_services` (**HIT**) | `management_consulting` | `professional_services_retainer` (`1.00`) | `undisclosed_custom_enterprise` | `72.7%` | `12 / 11` | `4.60s` / `3.03 MB` | Group corporate site lacked deep service catalog & ISO/AI pages in top 10 |
| **AVEVA** (`aveva.com`) | `10` | `134` | `16` | `b2b_saas` (**HIT**) | `developer_tools` | `enterprise_licensing` (`1.00`) | `unknown` | `72.7%` | `15 / 14` | `7.66s` / `5.55 MB` | Detected 2 AI capabilities; missed parent `Schneider Electric` & `PI System` in top 10 |
| **Kuehne+Nagel** (`home.kuehne-nagel.com`) | `0` | `0` | `0` | `unknown` (**MISS — WAF/timeout**) | `null` | `[]` | `unknown` | `0.0%` | `0 / 0` | `31.82s` / `0.83 MB` | **Exposed real PG bug:** `overall_status = "None"` violated `CHECK` constraint -> **fixed & regression-tested!** |

### Unseen Generalization Aggregate Metrics
- **Live crawl reachability (non-browser HTTPX):** `4 / 5` (`80.0%` — below the `>= 95%` live-crawl threshold due to WAF/timeout on `home.kuehne-nagel.com`).
- **On crawlable unseen enterprises (`4/4`):**
  - Business identity accuracy: **`100.0%` (4/4)**
  - Primary industry accuracy: **`100.0%` (4/4)**
  - Business model precision: **`100.0%` (4/4)**
  - Zero hallucinated unit prices on undisclosed enterprise pricing: **`100.0%` (4/4)** (`3/4` explicitly classified `undisclosed_custom_enterprise`, `1/4` `unknown`)
  - Mean dimension coverage: **`72.73%`**
  - Unsupported verified claims: **`0`** (hard zero)
  - Knowledge graph integrity failures: **`0`** (hard zero)
  - Native PostgreSQL 17.11 persistence: **`14/14` tasks succeeded** on all 4 crawlable runs (and cleanly persists `insufficient_evidence` after fixing the `0`-evidence bug exposed by Kuehne+Nagel!)

---

## 3. Production Bug Discovered Live & Fixed

- **Bug:** When an authorized website was completely unreachable/WAF-blocked (`0` pages fetched -> `0` registered sections), `A13` abstained with empty `metadata={}`. `engine.py` evaluated `str(a13.metadata.get("overall_status"))` -> `"None"`, crashing PostgreSQL persistence with `CheckViolationError` on `verification.verification_results`.
- **Fix:** `str((a13.metadata.get("overall_status") if a13 else None) or "insufficient_evidence")` in `src/photon/engine01/engine.py`.
- **Regression Test:** `tests/security/test_adversarial_enterprise.py::test_zero_evidence_unavailable_site_persists_insufficient_evidence` (runs on native PostgreSQL).

---

## 4. Remaining Limitations & Verdict

1. **Non-browser crawl reachability (`80%` on unseen 5):** Enterprise sites behind aggressive WAFs or JS-only SPA shells return 0 HTML sections to `httpx` without an isolated, qualified browser worker (and Engine 01 strictly refuses to bypass anti-bot/CAPTCHA challenges).
2. **Corporate ownership & deep product catalog recall:** Ownership chains (e.g., `Lloyd's Register Foundation`, `Stiftelsen Det Norske Veritas`, `Schneider Electric -> AVEVA`) and deep software sub-brands frequently reside on investor-relations PDFs, separate subsidiary domains, or public corporate registries rather than the top 10–15 marketing HTML pages.
3. **Independent Qualification (`BLOCKED`):** All ground truth and evaluations were authored in-session; production verdict remains **`NO-GO`** until an independent third-party 600-business real-world benchmark and fresh-context external audit are completed.

---

## 6. Post-Hardening Live Qualification (v2/v3 — Atomic Evaluator, 6 Regression + 20 Unseen Difficult B2B Enterprises)

All historical v1/v2 baseline files (`lr_baseline_v1.json`, `lr_post_fix_v2.json`, `unseen_5_generalization_report.json`) remain untouched. All new evaluations ran autonomously against **native PostgreSQL 17.11** (`photon_app` `NOBYPASSRLS`, `require_postgres=True`), supplying **ONLY** `(business_name, official_website)`, and were graded with `benchmarks/evaluation/atomic_evaluator.py` (`evaluator_version = "atomic-v2"`).

### 6.1 Forensic Root Cause of Prior `Kuehne+Nagel` Failure & Concurrency Deadlock Caught Live

1. **Original v1 failure (`0` pages, `201` failed attempts, `19.83s`):** Forensic reproduction proved `home.kuehne-nagel.com` was **NOT** WAF-blocked — it issued a `301/302` redirect to sibling subdomain `www.kuehne-nagel.com`, which was rejected by `normalize_domain` allowlisting. Fixing `registrable_domain()` (while keeping shared hosts like `github.io`/`azurewebsites.net` strictly isolated) resolved the redirect authorization.
2. **Real concurrency deadlock caught during live v2 run:** On the first v2 run of `Kuehne+Nagel`, cross-origin redirect handling called `_ensure_robots_for_origin()` -> `fetch_url()` while holding `self._semaphore`, creating a re-entrant `asyncio.Semaphore` deadlock. Fixed with non-reentrant `_holds_semaphore` handling, post-stream redirect execution, and hard `asyncio.wait_for` bounds, verified by `test_cross_origin_redirect_never_deadlocks_single_slot_semaphore`.
3. **Post-fix `Kuehne+Nagel` result:** **`15` pages fetched in `5.90s`** (`19` requests), strict identity exact match, primary industry = `logistics`, subindustry = `freight_shipping`, `analytical_status = "complete"`.

### 6.2 Track A — 6-Enterprise Live Regression Before vs After (`regression_6_v2.json` & `regression_6_v3.json`)

| Metric (Strict `atomic-v2`, All 6 Enterprises End-to-End) | Pre-Hardening (`unseen_5` + LR v2) | Post-Hardening `v2` (Pre-A05 BM Fix) | Post-Hardening `v3` (Post-A05 BM Fix) |
| --- | ---: | ---: | ---: |
| Reachability (`pages_fetched > 0`) | 5 / 6 (`83.3%`, KN=0 pages/201 fail) | **6 / 6 (`100.0%`)** | **6 / 6 (`100.0%`)** |
| Strict Exact Identity Accuracy (no first-word shortcut) | N/A (first-word heuristic) | **6 / 6 (`100.0%`)** | **6 / 6 (`100.0%`)** |
| Strict Single Primary Industry Accuracy / Macro-F1 | N/A (3-label acceptable set) | **6 / 6 (`100.0%`) / `1.000`** | **6 / 6 (`100.0%`) / `1.000`** |
| Hierarchical Subindustry Accuracy / Macro-F1 | Unscored | **5 / 6 (`83.3%`) / `0.714`** | **5 / 6 (`83.3%`) / `0.714`** |
| Business Model Micro-F1 (P / R) | Precision-only | `0.000` (`0.000` / `0.000`) | **`0.909`** (`0.833` / `1.000`) |
| Revenue-Model False Positives | Overinferred from activities | `2` (homographs) | **`0`** |
| Pricing Honesty / Hallucinated Prices | `0` hallucinations | **100% / `0`** | **100% / `0`** |
| Atomic Claim Attribution (ALL Statuses) | Verified-only checked | **182 / 182 (`100.0%`)** | **191 / 191 (`100.0%`)** |
| Knowledge Graph Integrity | 100% | **6 / 6 (`100.0%`)** | **6 / 6 (`100.0%`)** |
| Correct Answerable-Field Coverage | Unmeasured | `0.7667` | **`0.9000`** |

### 6.3 Track B — 20 Genuinely Unseen Difficult B2B Enterprises (Zero-Shot, Frozen GT `ac5785dc`)

Saved untouched at `benchmarks/reports/unseen_20_generalization_report.json` (plus all 20 full JSON profiles in `benchmarks/reports/unseen_20_profiles/`).

| Metric | All 20 End-to-End (Zero Survivorship Bias) | Conditional on Reachable (`17 / 20 = 85.0%`) |
| --- | ---: | ---: |
| Website Reachability | **17 / 20 (`85.0%`)** | 17 / 17 (`100.0%`) |
| Strict Exact Identity Accuracy | **16 / 20 (`80.0%`)** | **16 / 17 (`94.12%`)** |
| Strict Single Primary Industry Accuracy | **15 / 20 (`75.0%`)** | **15 / 17 (`88.24%`)** |
| Hierarchical Subindustry Accuracy | **12 / 20 (`60.0%`)** | **12 / 17 (`70.59%`)** |
| Business Model Micro-F1 *(zero-shot pre-A05 fix)* | `0.000` *(surfaced A05 gap)* | `0.000` *(surfaced A05 gap)* |
| Pricing Honesty / Hallucinated Unit Prices | **100.0% / `0`** | **100.0% / `0`** |
| Atomic Claim Attribution (ALL 559 Claims, ALL Statuses) | **559 / 559 (`100.0%`)** | **559 / 559 (`100.0%`)** |
| Unauthorized `VERIFIED` Claims | **`0`** | **`0`** |
| Knowledge Graph Integrity | **20 / 20 (`100.0%`)** | **17 / 17 (`100.0%`)** |
| Calibration ECE / Brier Score (`N = 17 >= 10`) | `0.2830` / `0.1542` *(under-confident)* | `0.2830` / `0.1542` *(under-confident)* |

**Inaccessible Sites (3/20 — all halted cleanly with 0 hallucinations and 1 request each):**
- `Bentley Systems` (`www.bentley.com`): `http_403_denied` (1 req, `0.73s`)
- `ERM` (`www.erm.com`): `http_403_denied` (1 req, `0.61s`)
- `C.H. Robinson` (`www.chrobinson.com`): `robots_disallowed` (1 req, `0.67s`, RFC 9309 honored)

**Honest Primary Industry Misses on Reachable Subset (2/17):**
- `Expeditors`: predicted `professional_services` (customs/compliance emphasis) vs expected `logistics`.
- `SLB`: predicted `b2b_saas` (digital energy software emphasis) vs expected `manufacturing`.

### 6.4 Track C — Multi-Track Performance, Optimization Speedups & Complete OS Process RSS (`performance_profile_v2.json`)

| Track / Optimization | Measured Result | Target / Baseline Delta |
| --- | --- | --- |
| HTTP Pooling (24 pages, local HTTP server) | `0.7735s` -> **`0.2085s`** | **`3.71x` speedup (`73.05%` latency reduction)** |
| Pure-JSON Model Caching (25 loads) | `746.44 ms` -> **`9.45 ms`** | **`79.0x` speedup** |
| Offline 50-Page Scaling (20 reps) | p50 `0.4121s`, p95 **`0.4365s`**, `121.3 pages/s` | Target p95 `<= 120s` (PASS) |
| Native PostgreSQL 17.11 50-Page Batched (`executemany`) | p50 `0.6565s`, p95 **`0.6793s`** | Target p95 `<= 120s` (PASS) |
| Complete OS Peak Process RSS (Windows `psapi.GetProcessMemoryInfo`) | **`62.51 MiB`** (perf suite) / **`98.51 MiB`** (26 live firms) | Target `<= 1024 MiB` (PASS) |

