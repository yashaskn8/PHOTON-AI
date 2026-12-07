# Photon AI Engine 01 — Independent 600-Business Qualification Benchmark Design & Handoff Package

> [!IMPORTANT]
> **Current Qualification Status:** `INDEPENDENT QUALIFICATION: BLOCKED` · **Production Verdict:** `NO-GO`
>
> All benchmarks executed to date (synthetic dev set, 6-enterprise regression set, and 20-enterprise unseen live set) were authored and run by the engineering session. Production certification (`QUALIFIED` / `GO`) requires an **independent third-party verification team** with zero access to Engine 01 source-tuning loops to execute this 600-business protocol on blind, SHA-256-sealed ground truth.

---

## 1. Statistical Power & Sample-Size Design (N = 600 Businesses)

### 1.1 Why N = 600?
Using the **Wilson score 95% confidence interval** for binomial proportions, evaluating a target threshold $\hat{p} \ge 0.90$ with half-width $\le \pm 0.025$ requires:

$$n \ge \frac{z_{0.975}^2 \cdot p(1 - p)}{E^2} = \frac{1.96^2 \cdot 0.90 \cdot 0.10}{0.025^2} \approx 553.2$$

Rounding up to **N = 600** provides:
- **Overall 95% Wilson CI half-width:** $\le \pm 2.4\%$ at $p = 0.90$ and $\le \pm 1.9\%$ at $p = 0.95$.
- **Per-industry stratum statistical power:** 12 industry strata $\times$ 50 businesses/stratum gives $\approx \pm 8.3\%$ per-stratum 95% CI (sufficient to detect any industry collapse $< 0.75$).
- **Calibration statistical power:** 10 equal-width confidence bins with $\ge 30$ predictions in populated high-confidence bins, enabling statistically valid Expected Calibration Error (ECE) and Brier Score verification with bootstrapped 95% confidence intervals.

### 1.2 Stratified Sampling Frame (12 NAICS-Aligned Strata × 50 Businesses = 600)

| # | Stratum (NAICS-Aligned) | Target N | Required Complexity Mix |
|---|---|---:|---|
| 1 | Enterprise Software & B2B SaaS (`513210`) | 50 | Public SaaS, industrial CAD/PLM/OT, developer tools, cybersecurity, private startups |
| 2 | Professional, Engineering & TIC Assurance (`541611` / `541380` / `541330`) | 50 | Maritime/energy classification, TIC, civil/environmental engineering, accounting/legal |
| 3 | Manufacturing, Semiconductors & Energy Services (`332710` / `334413` / `213112`) | 50 | OSAT/foundries, EMS contract manufacturers, oilfield/energy tech, heavy equipment |
| 4 | Logistics, Freight & Supply Chain (`488510`) | 50 | Freight forwarders, 3PL warehousing, maritime carriers, customs brokers |
| 5 | Healthcare, Biotech & Clinical Research (`621111` / `541714`) | 50 | CROs, clinical software/EHR, diagnostics, telehealth, regulated medtech |
| 6 | FinTech, Payments & Financial Infrastructure (`522320`) | 50 | Payment processors, treasury/banking infra, insurtech, regulated lending |
| 7 | E-Commerce & B2B Digital Commerce (`454110`) | 50 | B2B wholesale portals, DTC storefronts, commerce fulfillment platforms |
| 8 | Education & Workforce EdTech (`611710`) | 50 | Enterprise LMS, technical certification academies, accredited institutions |
| 9 | Two-Sided & Multi-Sided Marketplaces (`459999`) | 50 | B2B industrial marketplaces, talent platforms, freight/asset exchanges |
| 10 | Consumer Apps & Digital Media (`518210`) | 50 | Subscription apps, ad-supported media, freemium productivity |
| 11 | Multi-Sector Conglomerates & Holding Groups | 50 | Parent/subsidiary hierarchies, recent M&A and divestments, dual-domain architectures |
| 12 | Adversarial, Ambiguous & Hard-Unknown Cohort | 50 | Homonymous company names, sparse/undisclosed pricing, WAF/robots-restricted sites, archived/rebranded firms, AI-hype marketing |

**Geography & Size Stratification (orthogonal quotas across all 600):**
- Region: 40% North America, 35% Europe/UK, 25% APAC/LATAM/MEA (including non-ASCII legal names and multi-locale websites).
- Enterprise size: 35% global public enterprises, 40% mid-market B2B (50–5,000 staff), 25% SMB/private firms with limited public filings.
- Pricing transparency: at least 40% undisclosed/custom enterprise pricing, 35% published unit/tiered pricing, 25% hybrid or unavailable.

---

## 2. Blind Independent Annotation Protocol

1. **Organizational Independence:** Ground-truth annotators MUST NOT be the Engine 01 engineering team and MUST NOT inspect Engine 01 outputs during label authoring.
2. **Dual-Annotator Consensus & Adjudication:**
   - Every business is independently annotated by **2 domain analysts** using primary public sources (official site, annual reports/10-K/20-F, statutory registries, archived snapshots).
   - Inter-annotator agreement (Cohen's $\kappa$ for single-label primary industry & Krippendorff's $\alpha$ for multilabel business models and atomic claims) MUST reach $\ge 0.85$ prior to adjudication.
   - Disagreements are resolved by a **3rd senior adjudicator** with written provenance citations.
3. **Immutable Cryptographic Sealing:**
   - Prior to executing Photon BUE, the independent team freezes:
     - `independent_600_gt.json` (blind ground truth labels + evidence URLs + atomic reference claims)
     - `independent_600_snapshots.tar.zst` (optional reproducible offline snapshot mirror for deterministic replay alongside live crawl)
     - `independent_600_gt.sha256` (published to a tamper-evident external log / signed git tag).
4. **Zero-Leakage Verification:**
   - The independent verifier runs `pytest tests/unit/test_evaluator_integrity.py` against the sealed `independent_600_gt.json` to confirm zero entity names or domains appear anywhere in Engine 01 source code, taxonomies, or training corpus.
   - The engineering team receives **aggregate scores and stratified error breakdowns only** on a held-out 300-business certification split (300 validation / 300 sealed blind test).

---

## 3. Execution Protocol & Mandatory Reporting Metrics

1. **Strict Input Contract:** Photon BUE receives **ONLY** `(business_name, official_website)` — zero descriptions, zero hints, zero pre-curated documents, zero LLM assistance.
2. **Runtime Mode:** `EngineConfig.production(app_role_dsn, allow_live_acquisition=True)` backed by native PostgreSQL 17/18 (`photon_app` `NOBYPASSRLS`, RLS enforced, zero Docker).
3. **Evaluator:** `benchmarks/evaluation/atomic_evaluator.py` (`evaluator_version = "atomic-v2"`), enforcing:
   - **Dual Reporting (Zero Survivorship Bias):**
     - **Track 1 — All-Business End-to-End ($N = 600$):** Unreachable/0-page businesses count as misses on answerable fields.
     - **Track 2 — Conditional on Reachable ($N_{\text{reach}}$):** Isolates classification/extraction quality from external network/WAF reachability, while explicitly reporting `reachability_rate`, `failure_counts` by `FailureReason`, and `tripped_origins`.
   - **Strict Matching:** Exact normalized identity + aliases + legal names + official domain (zero first-word shortcuts); strict single primary industry + separate secondary industry PRF + subindustry macro-F1; multilabel business-model micro/macro-F1 + exact match; revenue-model non-overinference; atomic claim attribution audited across **ALL** statuses (`supported`, `inferred`, `contradicted`, `verified`); separated coverage (`attempted`, `evidence_backed`, `inferred`, `contradicted`, `correct_answerable`); `null` for zero denominators.
   - **Calibration:** ECE, Brier score, and 10-bin reliability diagram with 95% bootstrap CIs.
   - **Performance & Resource Envelope:** Wall-clock p50/p95/p99 per business, complete OS peak process RSS (MiB), PostgreSQL query/disk metrics, and failure-mode latency bounds.

---

## 4. Production Qualification Thresholds (Must Hold on Sealed 300-Business Blind Test Split)

| Criterion | Required Threshold (All-Business / Reachable) | Disqualifier |
|---|---|---|
| Business Identity Exact Accuracy | $\ge 92\%$ reachable / $\ge 85\%$ end-to-end | Any first-word spoofing acceptance |
| Primary Industry Accuracy (Single Strict) | $\ge 88\%$ reachable / $\ge 80\%$ end-to-end | Any entity leakage into training corpus |
| Subindustry Macro-F1 | $\ge 80\%$ reachable | Unbalanced stratum collapse $< 60\%$ |
| Business Model Micro-F1 / Macro-F1 | $\ge 82\%$ / $\ge 75\%$ reachable | Revenue-model hallucination rate $> 5\%$ |
| Pricing Honesty Accuracy | $\ge 95\%$ reachable | Any hallucinated unit price on undisclosed firms $> 1\%$ |
| Unsupported Claims (ALL Statuses) | $\le 0.5\%$ | Any unauthorized `VERIFIED` claim ($> 0$) |
| Knowledge Graph Integrity | $100\%$ valid | Any dangling edge or unanchored relation |
| Calibration ECE / Brier Score | $\text{ECE} \le 0.08$, $\text{Brier} \le 0.14$ | Uncalibrated overconfidence on misses |
| 50-Page p95 Latency / Peak OS RSS | $\le 120\text{s}$ / $\le 1024\text{ MiB}$ | Any unbounded retry storm or OOM |
| Security & Runtime Constraints | Zero LLMs, zero Docker, zero SSRF/RLS bypass | Any prohibited import or ambient proxy leak |

---

## 5. External Verifier Handoff Checklist

- [ ] Provision clean native Linux/Windows host with Python 3.12+ and native PostgreSQL 17/18 (zero Docker).
- [ ] Checkout signed release commit SHA from `https://github.com/yashaskn8/PHOTON-AI` and verify `pip-audit --strict -r requirements.lock.txt` + `gitleaks` + `pytest --cov=photon.engine01`.
- [ ] Seal blind `independent_600_gt.json` + `independent_600_gt.sha256` prior to execution.
- [ ] Run zero-leakage check against sealed GT.
- [ ] Execute autonomous Engine 01 run over all 600 enterprises with raw stdout/stderr logs (`rtk bypass`) and PostgreSQL audit dump preserved.
- [ ] Grade outputs with `benchmarks/evaluation/atomic_evaluator.py` and publish signed Independent Qualification Verdict (`QUALIFIED / GO` or `NO-GO`).
