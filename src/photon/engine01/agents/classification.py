"""Production agents A04 (Industry Classification) and A05 (Business Model Intelligence)."""

from __future__ import annotations

import re
from typing import Any

from photon.engine01.contracts import (
    AgentActionType,
    AssertionOrigin,
    ClaimScope,
    EvidenceClaim,
    RegisteredEvidence,
)
from photon.engine01.evidence.registry import build_claim
from photon.engine01.intelligence.models import PureJsonLinearClassifier, load_taxonomy, tokenize_ngrams
from photon.engine01.runtime.base_agent import (
    AgentAssessment,
    AgentContext,
    AgentDecision,
    AgentEmission,
    AgentObservation,
    ProductionAgent,
)

# Subindustry keyword signatures anchored strictly to NAICS-Photon taxonomy
_SUBINDUSTRY_TERMS: dict[str, dict[str, tuple[str, ...]]] = {
    "b2b_saas": {
        "developer_tools": ("sdk", "ci/cd", "observability", "tracing", "feature flag", "devops", "deployment"),
        "workflow_automation": ("workflow", "ticketing", "service desk", "orchestration", "incident", "collaboration", "workspace"),
        "crm_sales": ("crm", "pipeline", "deal tracking", "revenue operations", "sales", "lead"),
        "analytics_bi": ("analytics", "business intelligence", "sql", "dashboard", "warehouse", "reporting"),
        "cybersecurity": ("cybersecurity", "zero-trust", "sso", "mfa", "identity", "siem", "vulnerability", "scim"),
        "hr_payroll": ("hris", "payroll", "onboarding", "benefits", "recruiting", "workforce"),
        "industrial_engineering_software": ("industrial software", "digital twin", "scada", "pi system", "cad", "plm", "bim", "process simulation", "asset performance", "plant engineering", "engineering design", "3dexperience", "industrial operations"),
    },
    "fintech": {
        "payments_processing": ("payment", "merchant", "acquiring", "card", "ach", "settlement", "interchange", "checkout", "billing"),
        "banking_treasury": ("treasury", "checking", "wire transfer", "corporate card", "multi-currency", "deposit"),
        "lending_credit": ("lending", "underwriting", "credit", "loan", "kyc", "aml", "repayment"),
        "wealth_insurtech": ("insurance", "insurtech", "policy", "claims", "brokerage", "wealth", "portfolio", "custody"),
    },
    "ecommerce": {
        "dtc_retail": ("direct-to-consumer", "storefront", "apparel", "shipping", "returns", "cart", "shop", "skincare", "furniture", "coffee"),
        "b2b_wholesale": ("wholesale", "bulk", "pallet", "distributor", "procurement", "b2b ordering"),
        "commerce_enabler": ("fulfillment", "store builder", "merchant storefront", "headless commerce"),
    },
    "healthcare": {
        "telehealth": ("telehealth", "virtual care", "telemedicine", "physicians", "patients", "therapy"),
        "clinical_ehr": ("ehr", "electronic health record", "hl7", "fhir", "icd-10", "clinical", "outpatient", "dental", "radiographs"),
        "biotech_pharma": ("biotech", "genomics", "sequencing", "pharmacy", "pathology", "biomarker"),
        "clinical_research_cro": ("clinical trials", "contract research", "cro", "pharmacovigilance", "biostatistics", "real-world evidence", "clinical development", "drug development", "phase iii", "clinical research"),
    },
    "education": {
        "lms_courses": ("lms", "learning management", "courses", "gradebook", "bootcamp", "cohort", "tutoring"),
        "k12_higher_ed": ("k-12", "school district", "university", "higher education", "ferpa", "curriculum", "student"),
        "workforce_training": ("workforce training", "scorm", "compliance e-learning", "upskilling", "certification"),
    },
    "manufacturing": {
        "industrial_equipment": ("machinery", "robotics", "plc", "hvac", "packaging", "hydraulic", "tractors", "factory"),
        "electronics_hardware": ("pcb", "surface-mount", "sensors", "iot hardware", "electronics"),
        "semiconductor_manufacturing": ("semiconductor", "osat", "wafer bumping", "flip-chip", "chip packaging", "ic assembly", "system-in-package", "foundry", "semiconductor test"),
        "contract_manufacturing_ems": ("contract manufacturing", "electronics manufacturing services", "ems", "supply chain manufacturing", "precision manufacturing", "design and manufacturing"),
        "energy_services": ("oilfield", "subsea", "drilling", "reservoir", "turbomachinery", "energy technology", "well construction", "upstream", "lng", "carbon capture"),
        "custom_fabrication": ("cnc", "machining", "sheet metal", "injection molding", "3d printing", "fabrication", "iso-9001"),
    },
    "logistics": {
        "freight_shipping": ("freight", "ftl", "ltl", "trucking", "carrier", "ocean", "air cargo", "customs", "brokerage"),
        "warehousing_3pl": ("3pl", "warehouse", "warehousing", "pick-and-pack", "last-mile", "courier", "delivery"),
        "supply_chain_visibility": ("telematics", "eld", "gps visibility", "yard management", "wms", "drayage", "container"),
    },
    "professional_services": {
        "management_consulting": ("management consulting", "due diligence", "post-merger", "executive advisory"),
        "legal_accounting": ("law practice", "cpa", "tax advisory", "audit", "litigation", "patents", "regulatory counsel", "accounting", "assurance and tax"),
        "agency_engineering": ("consultancy", "design agency", "brand strategy", "penetration testing", "custom software", "recruiting agency"),
        "testing_inspection_certification": ("testing", "inspection", "certification", "classification", "statutory", "iso 9001", "assurance", "conformity", "verification", "safety science", "laboratory testing", "tic"),
        "maritime_engineering_assurance": ("maritime", "marine", "classification society", "vessels", "shipbuilding", "offshore", "imo", "iacs", "solas", "marpol", "fleet"),
        "infrastructure_environmental_engineering": ("infrastructure", "civil engineering", "environmental consulting", "transportation", "water systems", "urban planning", "remediation", "sustainability consulting", "buildings"),
    },
    "marketplace": {
        "talent_services_marketplace": ("freelance", "contractors", "home services", "plumbers", "booking commission", "escrow"),
        "goods_rental_marketplace": ("vacation home", "rental", "hosts", "resale", "ticket", "car sharing", "auction", "artisan", "peer-to-peer"),
    },
    "consumer_apps": {
        "social_media_content": ("streaming", "podcast", "music", "social", "video sharing", "photo editing", "audiobook"),
        "personal_productivity": ("fitness", "budgeting", "meditation", "sleep", "recipe", "habit tracker", "workout"),
        "gaming_entertainment": ("multiplayer", "puzzle", "casual", "games", "in-app purchases"),
    },
}

_REVENUE_RULES: tuple[tuple[str, str, re.Pattern[str]], ...] = (
    ("per_seat_subscription", "b2b_subscription_saas", re.compile(r"\b(?:per\s+(?:seat|user|member|agent)\s*(?:/|per)?\s*(?:month|year|mo|yr))\b", re.I)),
    ("recurring_subscription", "b2b_subscription_saas", re.compile(r"\b(?:(?:USD|EUR|GBP|\$|€|£)\s*\d[\d,]*(?:\.\d+)?\s*(?:/|per)\s*(?:month|year|mo|yr)|monthly\s+subscription|annual\s+subscription|billed\s+(?:monthly|annually))\b", re.I)),
    ("usage_metered", "usage_based_api", re.compile(r"\b(?:pay[- ]as[- ]you[- ]go|usage[- ]based\s+(?:pricing|billing)|metered\s+(?:billing|usage|api|pricing)|per\s+1,?000\s+(?:api\s+)?(?:calls|requests|tokens|events)|per\s+(?:gb|tb|api\s+call|compute\s+credit))\b", re.I)),
    ("transaction_take_rate", "transaction_fee", re.compile(r"\b(?:\d+(?:\.\d+)?%\s*(?:\+\s*(?:\$|USD|EUR|GBP)?\s*\d+(?:\.\d+)?)?\s*per\s+(?:transaction|card|payment|transfer)|interchange\s+fee|card\s+interchange|transaction\s+fee|take\s+rate)\b", re.I)),
    ("commission_split", "marketplace_commission", re.compile(r"\b(?:\d+(?:\.\d+)?%\s*(?:seller|host|platform|booking|marketplace)\s*(?:commission|fee)|marketplace\s+(?:commission|service\s+fee)|escrow\s+milestone)\b", re.I)),
    ("enterprise_annual_license", "enterprise_licensing", re.compile(r"\b(?:enterprise\s+(?:annual\s+)?licens(?:e|ing)|perpetual\s+license|on[- ]premise\s+license|node[- ]based\s+license|annual\s+software\s+license)\b", re.I)),
    ("one_time_product_sale", "direct_ecommerce_sales", re.compile(r"\b(?:add\s+to\s+cart|free\s+shipping|direct[- ]to[- ]consumer|online\s+storefront|ecommerce\s+checkout|online\s+checkout|30[- ]day\s+returns|wholesale\s+pallet)\b", re.I)),
    ("project_or_hourly_fee", "professional_services_retainer", re.compile(r"\b(?:monthly\s+retainer|hourly\s+(?:rate|fee)|fixed[- ]scope\s+(?:engagement|delivery)|advisory\s+retainer|billable\s+hours|retainer\s+fee)\b", re.I)),
    ("advertising", "advertising_supported", re.compile(r"\b(?:ad[- ]supported\s+(?:tier|plan|model|streaming|version)|monetized\s+(?:by|via)\s+(?:display\s+)?ads|rewarded\s+video\s+ads|audio\s+advertising)\b", re.I)),
)

# Separate business-activity patterns (infers business_model delivery mode, NEVER fabricates disclosed revenue_model!)
_ACTIVITY_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "professional_advisory_and_assurance",
        re.compile(
            r"\b(?:technical\s+advisory|advisory\s+services|classification\s+and\s+certification|"
            r"inspection\s+and\s+certification|consulting\s+and\s+inspection|statutory\s+compliance|"
            r"certification\s+services|assurance\s+services|engineering\s+consulting|clinical\s+research|"
            r"clinical\s+trials?|audit\s+and\s+assurance|tax\s+and\s+advisory|management\s+consulting|"
            r"testing,?\s+inspection\s+and\s+certification|environmental\s+consulting)\b",
            re.I,
        ),
    ),
    (
        "enterprise_software_delivery",
        re.compile(
            r"\b(?:fleet\s+management\s+software|enterprise\s+software\s+platform|digital\s+solutions?\s+platform|"
            r"industrial\s+software|cloud\s+platform|digital\s+twin\s+platform|engineering\s+software|"
            r"cad\s+software|simulation\s+software|plm\s+software|saas\s+platform)\b",
            re.I,
        ),
    ),
    (
        "contract_manufacturing_delivery",
        re.compile(
            r"\b(?:contract\s+manufacturing|electronics\s+manufacturing\s+services|electronics\s+manufacturing|"
            r"semiconductor\s+(?:assembly|packaging)\s+and\s+test|osat\s+services|"
            r"oilfield\s+services|energy\s+technology\s+solutions)\b",
            re.I,
        ),
    ),
    (
        "global_logistics_execution",
        re.compile(
            r"\b(?:freight\s+forwarding|contract\s+logistics|customs\s+brokerage|"
            r"ocean\s+freight|air\s+freight|supply\s+chain\s+logistics|sea\s+logistics)\b",
            re.I,
        ),
    ),
)

_ACTIVITY_TO_BUSINESS_MODELS: dict[str, tuple[str, ...]] = {
    "professional_advisory_and_assurance": ("professional_services_retainer",),
    "enterprise_software_delivery": ("b2b_subscription_saas", "enterprise_licensing"),
    "contract_manufacturing_delivery": ("enterprise_licensing",),
    "global_logistics_execution": ("professional_services_retainer",),
}


def _best_anchor_section(
    records: tuple[RegisteredEvidence, ...],
    terms: tuple[str, ...] | list[str],
) -> tuple[RegisteredEvidence, int, int] | None:
    best: tuple[int, RegisteredEvidence, int, int] | None = None
    for rec in records:
        low = rec.section.text.lower()
        hits = [t for t in terms if t in low]
        if not hits:
            continue
        first_pos = min(low.find(h) for h in hits)
        end_pos = min(len(rec.section.text), max(first_pos + 120, first_pos + len(hits[0])))
        score = len(hits)
        if best is None or score > best[0]:
            best = (score, rec, first_pos, end_pos)
    if best is None:
        return None
    return best[1], best[2], best[3]


class A04IndustryClassificationAgent(ProductionAgent):
    """A04: Hierarchical NAICS-aligned primary industry & subindustry classification with abstention."""

    agent_id = "A04"
    agent_name = "Industry Classification Agent"
    default_priority = 30

    def __init__(self, classifier: PureJsonLinearClassifier, taxonomy: dict[str, Any]) -> None:
        self._classifier = classifier
        self._taxonomy = taxonomy

    def observe(self, ctx: AgentContext) -> AgentObservation:
        combined = " ".join(r.section.text for r in ctx.registered_evidence)
        if ctx.business_input.description:
            combined = f"{ctx.business_input.description} {combined}".strip()
        return AgentObservation(
            relevant_evidence_ids=tuple(r.section.section_id for r in ctx.registered_evidence),
            signals={"combined_text": combined, "token_count": len(tokenize_ngrams(combined, (1, 1)))},
        )

    def assess(self, ctx: AgentContext, obs: AgentObservation) -> AgentAssessment:
        has_text = bool(ctx.registered_evidence) and obs.signals["token_count"] >= 4
        return AgentAssessment(
            has_sufficient_evidence=has_text,
            missing_evidence_kinds=() if has_text else ("business_description_or_website",),
            notes=f"{obs.signals['token_count']} lexical tokens available for industry classification",
        )

    def decide(
        self, ctx: AgentContext, obs: AgentObservation, assessment: AgentAssessment
    ) -> AgentDecision:
        if not assessment.has_sufficient_evidence:
            return AgentDecision(AgentActionType.ABSTAIN, "insufficient textual evidence for industry classification")
        pred = self._classifier.predict(obs.signals["combined_text"])
        if pred.abstained:
            return AgentDecision(
                AgentActionType.ABSTAIN,
                f"low calibrated confidence ({pred.probability:.3f}) or narrow margin ({pred.margin:.3f})",
                {"top_prob": pred.probability, "margin": pred.margin},
            )
        return AgentDecision(
            AgentActionType.EMIT_CLAIMS,
            f"classified primary industry={pred.label} (p={pred.probability:.3f}, margin={pred.margin:.3f})",
            {"predicted_industry": pred.label},
        )

    def execute(
        self, ctx: AgentContext, obs: AgentObservation, decision: AgentDecision
    ) -> AgentEmission:
        pred = self._classifier.predict(obs.signals["combined_text"])
        if decision.action_type == AgentActionType.ABSTAIN or pred.abstained:
            return AgentEmission(
                agent_id=self.agent_id,
                abstentions=("primary_industry", "subindustry"),
                metadata={
                    "model_name": self._classifier.model_name,
                    "probabilities": pred.probabilities,
                    "abstained": True,
                    "margin": pred.margin,
                },
            )

        industry = pred.label
        naics_info = self._taxonomy["industries"].get(industry, {})
        anchor_hit = _best_anchor_section(ctx.registered_evidence, pred.matched_terms)
        if anchor_hit is None:
            rec = ctx.registered_evidence[0]
            anchor_hit = (rec, 0, min(len(rec.section.text), 120))

        rec, start, end = anchor_hit
        claims: list[EvidenceClaim] = [
            build_claim(
                rec,
                subject_entity=ctx.business_input.business_name,
                predicate="primary_industry",
                object_value={
                    "code": industry,
                    "naics_code": naics_info.get("naics_code", "unknown"),
                    "label": naics_info.get("label", industry),
                },
                start=start,
                end=end,
                agent_id=self.agent_id,
                extractor_version=ctx.config.extractor_version,
                assertion_origin=AssertionOrigin.INFERRED,
                calibrated_confidence=pred.probability,
                inference_rule_id=f"{self._classifier.model_name}@{self._classifier.artifact_sha256[:8]}",
            )
        ]

        # Hierarchical subindustry resolution within predicted primary industry
        sub_candidates = _SUBINDUSTRY_TERMS.get(industry, {})
        low_all = obs.signals["combined_text"].lower()
        scored_subs: list[tuple[int, str, list[str]]] = []
        for sub_code, terms in sub_candidates.items():
            matched = [t for t in terms if t in low_all]
            if matched:
                scored_subs.append((len(matched), sub_code, matched))
        scored_subs.sort(key=lambda x: (-x[0], x[1]))

        abstentions: list[str] = []
        if scored_subs:
            best_cnt, sub_code, sub_terms = scored_subs[0]
            sub_anchor = _best_anchor_section(ctx.registered_evidence, sub_terms) or anchor_hit
            s_rec, s_start, s_end = sub_anchor
            sub_conf = round(min(0.95, pred.probability * (0.75 + 0.08 * min(best_cnt, 3))), 4)
            claims.append(
                build_claim(
                    s_rec,
                    subject_entity=ctx.business_input.business_name,
                    predicate="subindustry",
                    object_value={
                        "code": sub_code,
                        "parent_industry": industry,
                        "label": naics_info.get("subindustries", {}).get(sub_code, sub_code),
                    },
                    start=s_start,
                    end=s_end,
                    agent_id=self.agent_id,
                    extractor_version=ctx.config.extractor_version,
                    assertion_origin=AssertionOrigin.INFERRED,
                    calibrated_confidence=sub_conf,
                    inference_rule_id="a04-subindustry-hierarchy-v1",
                )
            )
        else:
            abstentions.append("subindustry")

        # Overlapping secondary industries (for multi-sector B2B enterprises)
        ranked_ind = sorted(pred.probabilities.items(), key=lambda kv: (-kv[1], kv[0]))
        for sec_code, sec_prob in ranked_ind[1:3]:
            if sec_prob >= 0.14:
                sec_info = self._taxonomy["industries"].get(sec_code, {})
                sec_sub_terms = [
                    t for terms in _SUBINDUSTRY_TERMS.get(sec_code, {}).values() for t in terms
                ]
                sec_anchor = _best_anchor_section(ctx.registered_evidence, sec_sub_terms) or anchor_hit
                sr, ss, se = sec_anchor
                claims.append(
                    build_claim(
                        sr,
                        subject_entity=ctx.business_input.business_name,
                        predicate="secondary_industry",
                        object_value={
                            "code": sec_code,
                            "naics_code": sec_info.get("naics_code", "unknown"),
                            "label": sec_info.get("label", sec_code),
                        },
                        start=ss,
                        end=se,
                        agent_id=self.agent_id,
                        extractor_version=ctx.config.extractor_version,
                        assertion_origin=AssertionOrigin.INFERRED,
                        calibrated_confidence=round(sec_prob, 4),
                        inference_rule_id=f"{self._classifier.model_name}-secondary",
                    )
                )

        return AgentEmission(
            agent_id=self.agent_id,
            claims=tuple(claims),
            abstentions=tuple(abstentions),
            metadata={
                "model_name": self._classifier.model_name,
                "probabilities": pred.probabilities,
                "matched_terms": list(pred.matched_terms),
                "margin": pred.margin,
            },
        )


class A05BusinessModelIntelligenceAgent(ProductionAgent):
    """A05: Multilabel business model & revenue model reasoning with explicit evidence anchoring."""

    agent_id = "A05"
    agent_name = "Business Model Intelligence Agent"
    default_priority = 32

    def __init__(self, classifier: PureJsonLinearClassifier) -> None:
        self._classifier = classifier

    def observe(self, ctx: AgentContext) -> AgentObservation:
        combined = " ".join(r.section.text for r in ctx.registered_evidence)
        rule_hits: list[tuple[str, str, RegisteredEvidence, int, int]] = []
        activity_hits: list[tuple[str, RegisteredEvidence, int, int]] = []
        for rec in ctx.registered_evidence:
            for rev_model, bm_label, pattern in _REVENUE_RULES:
                m = pattern.search(rec.section.text)
                if m:
                    rule_hits.append((rev_model, bm_label, rec, m.start(), m.end()))
            for act_label, apat in _ACTIVITY_RULES:
                am = apat.search(rec.section.text)
                if am:
                    activity_hits.append((act_label, rec, am.start(), am.end()))
        return AgentObservation(
            relevant_evidence_ids=tuple(r.section.section_id for r in ctx.registered_evidence),
            signals={"combined_text": combined, "rule_hits": rule_hits, "activity_hits": activity_hits},
        )

    def assess(self, ctx: AgentContext, obs: AgentObservation) -> AgentAssessment:
        ml_hits = self._classifier.predict_multilabel(obs.signals["combined_text"])
        has_signal = bool(obs.signals["rule_hits"] or obs.signals["activity_hits"] or ml_hits)
        return AgentAssessment(
            has_sufficient_evidence=has_signal,
            missing_evidence_kinds=() if has_signal else ("official_pricing",),
            notes=(
                f"{len(obs.signals['rule_hits'])} billing rules, "
                f"{len(obs.signals['activity_hits'])} activity signals, {len(ml_hits)} multilabel ML hits"
            ),
        )

    def decide(
        self, ctx: AgentContext, obs: AgentObservation, assessment: AgentAssessment
    ) -> AgentDecision:
        if not assessment.has_sufficient_evidence:
            return AgentDecision(AgentActionType.ABSTAIN, "no business or revenue model evidence found")
        return AgentDecision(
            AgentActionType.EMIT_CLAIMS,
            "emit evidence-backed multilabel business models and revenue models",
        )

    def execute(
        self, ctx: AgentContext, obs: AgentObservation, decision: AgentDecision
    ) -> AgentEmission:
        if decision.action_type == AgentActionType.ABSTAIN:
            return AgentEmission(
                agent_id=self.agent_id,
                abstentions=("business_model", "revenue_model"),
            )

        claims: list[EvidenceClaim] = []
        emitted_bm: set[str] = set()
        emitted_rev: set[str] = set()

        # 1. Explicit evidence-anchored revenue & business model rules (highest precision)
        for rev_model, bm_label, rec, start, end in obs.signals["rule_hits"]:
            if rev_model not in emitted_rev:
                emitted_rev.add(rev_model)
                claims.append(
                    build_claim(
                        rec,
                        subject_entity=ctx.business_input.business_name,
                        predicate="revenue_model",
                        object_value=rev_model,
                        start=start,
                        end=end,
                        agent_id=self.agent_id,
                        extractor_version=ctx.config.extractor_version,
                        assertion_origin=AssertionOrigin.DOCUMENTED,
                        scope=ClaimScope(billing_period=rev_model),
                        calibrated_confidence=0.94,
                        inference_rule_id="a05-revenue-pattern-v1",
                    )
                )
            if bm_label not in emitted_bm:
                emitted_bm.add(bm_label)
                claims.append(
                    build_claim(
                        rec,
                        subject_entity=ctx.business_input.business_name,
                        predicate="business_model",
                        object_value=bm_label,
                        start=start,
                        end=end,
                        agent_id=self.agent_id,
                        extractor_version=ctx.config.extractor_version,
                        assertion_origin=AssertionOrigin.DOCUMENTED,
                        calibrated_confidence=0.90,
                        inference_rule_id="a05-bm-from-revenue-v1",
                    )
                )

        emitted_activities: set[str] = set()
        for act_label, rec, start, end in obs.signals["activity_hits"]:
            if act_label not in emitted_activities:
                emitted_activities.add(act_label)
                claims.append(
                    build_claim(
                        rec,
                        subject_entity=ctx.business_input.business_name,
                        predicate="business_activity",
                        object_value=act_label,
                        start=start,
                        end=end,
                        agent_id=self.agent_id,
                        extractor_version=ctx.config.extractor_version,
                        assertion_origin=AssertionOrigin.DOCUMENTED,
                        calibrated_confidence=0.90,
                        inference_rule_id="a05-business-activity-v1",
                    )
                )
            for bm_from_act in _ACTIVITY_TO_BUSINESS_MODELS.get(act_label, ()):
                if bm_from_act not in emitted_bm:
                    emitted_bm.add(bm_from_act)
                    claims.append(
                        build_claim(
                            rec,
                            subject_entity=ctx.business_input.business_name,
                            predicate="business_model",
                            object_value=bm_from_act,
                            start=start,
                            end=end,
                            agent_id=self.agent_id,
                            extractor_version=ctx.config.extractor_version,
                            assertion_origin=AssertionOrigin.INFERRED,
                            calibrated_confidence=0.80,
                            inference_rule_id="a05-bm-from-activity-v1",
                        )
                    )

        # 2. Classical multilabel TF-IDF classifier for simultaneous models (marked INFERRED unless rule-backed)
        ml_hits = self._classifier.predict_multilabel(obs.signals["combined_text"])
        for bm_label, prob, matched in ml_hits:
            if bm_label in emitted_bm:
                continue
            hit = _best_anchor_section(ctx.registered_evidence, matched)
            if hit is None:
                continue
            rec, start, end = hit
            emitted_bm.add(bm_label)
            claims.append(
                build_claim(
                    rec,
                    subject_entity=ctx.business_input.business_name,
                    predicate="business_model",
                    object_value=bm_label,
                    start=start,
                    end=end,
                    agent_id=self.agent_id,
                    extractor_version=ctx.config.extractor_version,
                    assertion_origin=AssertionOrigin.INFERRED,
                    calibrated_confidence=prob,
                    inference_rule_id=f"{self._classifier.model_name}@{self._classifier.artifact_sha256[:8]}",
                )
            )

        abstentions = tuple(
            dim
            for dim, ok in (("business_model", bool(emitted_bm)), ("revenue_model", bool(emitted_rev)))
            if not ok
        )
        return AgentEmission(
            agent_id=self.agent_id,
            claims=tuple(claims),
            abstentions=abstentions,
            metadata={"business_models": sorted(emitted_bm), "revenue_models": sorted(emitted_rev)},
        )


def build_default_classification_agents(
    resources_dir: Any,
) -> tuple[A04IndustryClassificationAgent, A05BusinessModelIntelligenceAgent]:
    from pathlib import Path

    rdir = Path(resources_dir)
    taxonomy = load_taxonomy(rdir)
    ind_clf = PureJsonLinearClassifier.load_cached(rdir / "models" / "industry_primary_v1.json")
    bm_clf = PureJsonLinearClassifier.load_cached(rdir / "models" / "business_model_v1.json")
    return A04IndustryClassificationAgent(ind_clf, taxonomy), A05BusinessModelIntelligenceAgent(bm_clf)
