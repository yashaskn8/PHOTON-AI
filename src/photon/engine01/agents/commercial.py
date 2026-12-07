"""Production agents A06 (Product Intelligence), A07 (Customer Intelligence), A08 (Pain Points)."""

from __future__ import annotations

import re

from photon.engine01.contracts import (
    AgentActionType,
    AssertionOrigin,
    ClaimScope,
    ClaimStatus,
    EvidenceClaim,
    SourceOrigin,
)
from photon.engine01.evidence.registry import build_claim
from photon.engine01.runtime.base_agent import (
    AgentAssessment,
    AgentContext,
    AgentDecision,
    AgentEmission,
    AgentObservation,
    ProductionAgent,
)

# Pricing patterns (preserves Iteration 06 controlled grammar + rich real-world pricing tables/cards)
_CONTROLLED_PRICE_RE = re.compile(
    r"([A-Za-z][A-Za-z0-9 -]{0,39}) plan:\s*(USD|EUR|GBP)\s*(0|[1-9][0-9]{0,7})\s*per\s*(month|year)\."
)
_FLEX_PRICE_RE = re.compile(
    r"\b([A-Z][A-Za-z0-9 ]{1,24}?)\s*(?:plan|tier|edition)?\s*(?::|-|—|\|)\s*"
    r"(?:(USD|EUR|GBP|\$|€|£)\s*(0|[1-9][0-9,]*(?:\.[0-9]{1,2})?))\s*"
    r"(?:/|per)\s*(month|year|mo|yr|seat/month|user/month)\b",
    re.IGNORECASE,
)
_EXPIRED_HINT_RE = re.compile(r"\b(?:offer\s+expired|deprecated|legacy\s+pricing|no\s+longer\s+offered)\b", re.I)
_OFFLINE_RE = re.compile(r"\bOffline access is (not supported|supported)\.", re.I)
_PRODUCT_RE = re.compile(
    r"\b(?:Product|Platform|Service|Module|Suite)\s*:\s*([A-Z][A-Za-z0-9 .\-+/]{2,48})(?:[.,;|\n]|$)"
)
_FEATURE_RE = re.compile(
    r"\b(?:Feature|Includes|Supports|Capabilities?)\s*:\s*([^.;|\n]{8,140})"
)
_LIMITATION_RE = re.compile(
    r"\b(?:does\s+not\s+support|not\s+supported|limited\s+to|maximum\s+of|requires\s+enterprise)\s+([^.;|\n]{4,100})",
    re.I,
)
_VALUE_PROP_RE = re.compile(
    r"\b(?:helps?\s+[a-z0-9 ,\-]{3,60}\s+(?:reduce|automate|accelerate|eliminate|streamline|save|improve)\s+[^.;|\n]{6,110})",
    re.I,
)

_CURRENCY_MAP = {"$": "USD", "€": "EUR", "£": "GBP", "USD": "USD", "EUR": "EUR", "GBP": "GBP"}
_PERIOD_MAP = {
    "mo": "month",
    "month": "month",
    "yr": "year",
    "year": "year",
    "seat/month": "seat_month",
    "user/month": "user_month",
}

_SEGMENT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("enterprise", re.compile(r"\b(?:enterprise(?:s|\s+teams|\s+organizations|\s+clients)?|fortune\s+500)\b", re.I)),
    ("smb", re.compile(r"\b(?:small\s+and\s+medium\s+business(?:es)?|smbs?|small\s+business(?:es)?|mid[- ]market)\b", re.I)),
    ("developers_engineering", re.compile(r"\b(?:software\s+engineers?|engineering\s+teams?|developers?|devops\s+teams?)\b", re.I)),
    ("healthcare_providers", re.compile(r"\b(?:hospitals?|clinics?|outpatient\s+practices?|physicians?|healthcare\s+providers?)\b", re.I)),
    ("financial_institutions", re.compile(r"\b(?:banks?|credit\s+unions?|merchants?|finance\s+teams?|cfo(?:s)?)\b", re.I)),
    ("ecommerce_merchants", re.compile(r"\b(?:online\s+retailers?|e[- ]commerce\s+(?:brands?|merchants?)|dtc\s+brands?)\b", re.I)),
    ("education_institutions", re.compile(r"\b(?:universities|school\s+districts?|educators?|k[- ]12\s+schools?)\b", re.I)),
    ("logistics_shippers", re.compile(r"\b(?:shippers?|carriers?|3pl\s+operators?|fleet\s+managers?|supply\s+chain\s+teams?)\b", re.I)),
    ("industrial_manufacturers", re.compile(r"\b(?:oem(?:s)?|plant\s+operators?|manufacturers?|factory\s+engineers?)\b", re.I)),
    ("consumers_individuals", re.compile(r"\b(?:homeowners?|individual\s+consumers?|home\s+cooks?|runners?|travelers?|shoppers?)\b", re.I)),
)
_DOC_CUSTOMER_RE = re.compile(
    r"\b(?:Case\s+Study|Customer)\s*:\s*([A-Z][A-Za-z0-9& .\-]{2,45})(?:\s+uses|\s+deployed|\s+reduced|\s*\||[.,;\n]|$)"
)
_LOGO_WALL_RE = re.compile(r"\b(?:trusted\s+by|featured\s+logos?|as\s+seen\s+in|join\s+\d[\d,+]*\s+(?:teams|companies))\b", re.I)
_WORKFLOW_RE = re.compile(
    r"\b(?:workflow|use\s+case)\s*:\s*([^.;|\n]{8,140})",
    re.I,
)

_PAIN_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("manual_processes", re.compile(r"\b(?:manual\s+(?:data\s+entry|reconciliation|spreadsheets?|workflows?|triage|processing)[^.;|\n]{0,80})", re.I)),
    ("data_silos", re.compile(r"\b(?:data\s+silos?|fragmented\s+(?:systems?|tools?|data)|disconnected\s+(?:spreadsheets?|databases?)[^.;|\n]{0,60})", re.I)),
    ("compliance_risk", re.compile(r"\b(?:audit\s+failures?|compliance\s+(?:risk|gaps?|burden)|regulatory\s+penalties?[^.;|\n]{0,60})", re.I)),
    ("latency_scalability", re.compile(r"\b(?:slow\s+(?:turnaround|settlement|onboarding|response)|bottlenecks?|downtime[^.;|\n]{0,60})", re.I)),
    ("cost_overhead", re.compile(r"\b(?:high\s+(?:operational\s+costs?|error\s+rates?|chargeback\s+losses?|overhead)[^.;|\n]{0,60})", re.I)),
    ("visibility_gaps", re.compile(r"\b(?:lack\s+of\s+(?:visibility|real[- ]time\s+tracking)|blind\s+spots?[^.;|\n]{0,60})", re.I)),
)
_EXPLICIT_PAIN_RE = re.compile(
    r"\b(?:Pain\s+Point|Customer\s+Problem|Reported\s+Issue|Challenge)\s*:\s*([^.;|\n]{8,140})",
    re.I,
)


class A06ProductIntelligenceAgent(ProductionAgent):
    """A06: Extract products, features, pricing structures, limitations, and value propositions."""

    agent_id = "A06"
    agent_name = "Product Intelligence Agent"
    default_priority = 35

    def observe(self, ctx: AgentContext) -> AgentObservation:
        relevant = tuple(
            r.section.section_id
            for r in ctx.registered_evidence
            if r.section.origin
            in (
                SourceOrigin.OFFICIAL_PRICING,
                SourceOrigin.OFFICIAL_DOCS,
                SourceOrigin.OFFICIAL_WEBSITE,
                SourceOrigin.AUTHORIZED_DOCUMENT,
                SourceOrigin.AUTHORIZED_GITHUB,
            )
        )
        return AgentObservation(relevant_evidence_ids=relevant)

    def assess(self, ctx: AgentContext, obs: AgentObservation) -> AgentAssessment:
        return AgentAssessment(
            has_sufficient_evidence=bool(obs.relevant_evidence_ids),
            missing_evidence_kinds=() if obs.relevant_evidence_ids else ("official_pricing", "official_docs"),
        )

    def decide(
        self, ctx: AgentContext, obs: AgentObservation, assessment: AgentAssessment
    ) -> AgentDecision:
        if not assessment.has_sufficient_evidence:
            return AgentDecision(AgentActionType.ABSTAIN, "no product or pricing evidence registered")
        return AgentDecision(AgentActionType.EMIT_CLAIMS, "extract pricing, products, features, and limitations")

    def execute(
        self, ctx: AgentContext, obs: AgentObservation, decision: AgentDecision
    ) -> AgentEmission:
        if decision.action_type == AgentActionType.ABSTAIN:
            return AgentEmission(
                agent_id=self.agent_id,
                abstentions=("products_and_services", "pricing_structure"),
            )

        claims: list[EvidenceClaim] = []
        allowed_ids = set(obs.relevant_evidence_ids)
        seen_products: set[str] = set()
        has_pricing = False

        for rec in ctx.registered_evidence:
            if rec.section.section_id not in allowed_ids:
                continue
            text = rec.section.text
            is_expired = bool(_EXPIRED_HINT_RE.search(text))

            # 1. Pricing structures (only from official pricing/docs/authorized docs, never expired)
            if rec.section.origin in (SourceOrigin.OFFICIAL_PRICING, SourceOrigin.AUTHORIZED_DOCUMENT) and not is_expired:
                matched_controlled = False
                for m in _CONTROLLED_PRICE_RE.finditer(text):
                    matched_controlled = True
                    plan, currency, amount, period = m.groups()
                    has_pricing = True
                    claims.append(
                        build_claim(
                            rec,
                            subject_entity=rec.subject,
                            predicate="advertised_price",
                            object_value=amount,
                            start=m.start(),
                            end=m.end(),
                            agent_id=self.agent_id,
                            extractor_version=ctx.config.extractor_version,
                            assertion_origin=AssertionOrigin.DOCUMENTED,
                            scope=ClaimScope(
                                product=rec.subject,
                                plan=plan.strip(),
                                currency=currency.upper(),
                                billing_period=period.lower(),
                            ),
                            units=f"{currency.upper()}/{period.lower()}",
                            currency=currency.upper(),
                            calibrated_confidence=0.97,
                            inference_rule_id="a06-pricing-controlled-v1",
                        )
                    )
                if not matched_controlled:
                    for m in _FLEX_PRICE_RE.finditer(text):
                        plan, raw_cur, raw_amt, raw_period = m.groups()
                        currency = _CURRENCY_MAP.get(raw_cur.upper(), raw_cur.upper())
                        period = _PERIOD_MAP.get(raw_period.lower(), raw_period.lower())
                        amount = raw_amt.replace(",", "")
                        has_pricing = True
                        claims.append(
                            build_claim(
                                rec,
                                subject_entity=rec.subject,
                                predicate="advertised_price",
                                object_value=amount,
                                start=m.start(),
                                end=m.end(),
                                agent_id=self.agent_id,
                                extractor_version=ctx.config.extractor_version,
                                assertion_origin=AssertionOrigin.DOCUMENTED,
                                scope=ClaimScope(
                                    product=rec.subject,
                                    plan=plan.strip(),
                                    currency=currency,
                                    billing_period=period,
                                ),
                                units=f"{currency}/{period}",
                                currency=currency,
                                calibrated_confidence=0.94,
                                inference_rule_id="a06-pricing-flex-v1",
                            )
                        )

            # 2. Offline access / explicit product limitations
            if rec.section.origin in (SourceOrigin.OFFICIAL_DOCS, SourceOrigin.AUTHORIZED_DOCUMENT):
                for m in _OFFLINE_RE.finditer(text):
                    claims.append(
                        build_claim(
                            rec,
                            subject_entity=rec.subject,
                            predicate="documented_offline_access",
                            object_value=m.group(1).lower() == "supported",
                            start=m.start(),
                            end=m.end(),
                            agent_id=self.agent_id,
                            extractor_version=ctx.config.extractor_version,
                            assertion_origin=AssertionOrigin.DOCUMENTED,
                            scope=ClaimScope(product=rec.subject),
                            calibrated_confidence=0.97,
                            inference_rule_id="a06-offline-v1",
                        )
                    )
                for m in _LIMITATION_RE.finditer(text):
                    claims.append(
                        build_claim(
                            rec,
                            subject_entity=rec.subject,
                            predicate="product_limitation",
                            object_value=m.group(0).strip(),
                            start=m.start(),
                            end=m.end(),
                            agent_id=self.agent_id,
                            extractor_version=ctx.config.extractor_version,
                            assertion_origin=AssertionOrigin.DOCUMENTED,
                            scope=ClaimScope(product=rec.subject),
                            calibrated_confidence=0.90,
                            inference_rule_id="a06-limitation-v1",
                        )
                    )

            # 3. Named products/services
            for m in _PRODUCT_RE.finditer(text):
                prod = m.group(1).strip()
                if prod.lower() not in seen_products:
                    seen_products.add(prod.lower())
                    claims.append(
                        build_claim(
                            rec,
                            subject_entity=ctx.business_input.business_name,
                            predicate="product_offering",
                            object_value=prod,
                            start=m.start(),
                            end=m.end(),
                            agent_id=self.agent_id,
                            extractor_version=ctx.config.extractor_version,
                            assertion_origin=AssertionOrigin.DOCUMENTED,
                            scope=ClaimScope(product=prod),
                            calibrated_confidence=0.94,
                            inference_rule_id="a06-product-label-v1",
                        )
                    )

            # 4. Product features
            for m in _FEATURE_RE.finditer(text):
                claims.append(
                    build_claim(
                        rec,
                        subject_entity=rec.subject,
                        predicate="product_feature",
                        object_value=m.group(1).strip(),
                        start=m.start(),
                        end=m.end(),
                        agent_id=self.agent_id,
                        extractor_version=ctx.config.extractor_version,
                        assertion_origin=AssertionOrigin.DOCUMENTED,
                        scope=ClaimScope(product=rec.subject),
                        calibrated_confidence=0.90,
                        inference_rule_id="a06-feature-v1",
                    )
                )

            # 5. Value propositions
            for m in _VALUE_PROP_RE.finditer(text):
                claims.append(
                    build_claim(
                        rec,
                        subject_entity=ctx.business_input.business_name,
                        predicate="value_proposition",
                        object_value=m.group(0).strip(),
                        start=m.start(),
                        end=m.end(),
                        agent_id=self.agent_id,
                        extractor_version=ctx.config.extractor_version,
                        assertion_origin=AssertionOrigin.ADVERTISED
                        if rec.section.origin == SourceOrigin.VENDOR_MARKETING
                        else AssertionOrigin.DOCUMENTED,
                        calibrated_confidence=0.86,
                        inference_rule_id="a06-value-prop-v1",
                    )
                )

        abstentions: list[str] = []
        if not seen_products and not any(c.predicate == "product_feature" for c in claims):
            abstentions.append("products_and_services")
        if not has_pricing:
            abstentions.append("pricing_structure")

        return AgentEmission(
            agent_id=self.agent_id,
            claims=tuple(claims),
            abstentions=tuple(abstentions),
        )


class A07CustomerIntelligenceAgent(ProductionAgent):
    """A07: Extract target segments, documented customers, workflows; never treat logos as usage stats."""

    agent_id = "A07"
    agent_name = "Customer Intelligence Agent"
    default_priority = 36

    def observe(self, ctx: AgentContext) -> AgentObservation:
        return AgentObservation(
            relevant_evidence_ids=tuple(r.section.section_id for r in ctx.registered_evidence)
        )

    def assess(self, ctx: AgentContext, obs: AgentObservation) -> AgentAssessment:
        return AgentAssessment(
            has_sufficient_evidence=bool(obs.relevant_evidence_ids),
            missing_evidence_kinds=() if obs.relevant_evidence_ids else ("official_customers",),
        )

    def decide(
        self, ctx: AgentContext, obs: AgentObservation, assessment: AgentAssessment
    ) -> AgentDecision:
        if not assessment.has_sufficient_evidence:
            return AgentDecision(AgentActionType.ABSTAIN, "no customer evidence available")
        return AgentDecision(AgentActionType.EMIT_CLAIMS, "extract target segments, documented customers, and workflows")

    def execute(
        self, ctx: AgentContext, obs: AgentObservation, decision: AgentDecision
    ) -> AgentEmission:
        if decision.action_type == AgentActionType.ABSTAIN:
            return AgentEmission(agent_id=self.agent_id, abstentions=("target_customer_segments",))

        claims: list[EvidenceClaim] = []
        seen_segments: set[str] = set()
        seen_customers: set[str] = set()
        marketing_logo_mentions = 0

        for rec in ctx.registered_evidence:
            text = rec.section.text
            if _LOGO_WALL_RE.search(text):
                marketing_logo_mentions += 1
                # Explicitly do NOT convert marketing logo walls into verified customer usage stats!

            for seg_name, pattern in _SEGMENT_PATTERNS:
                if seg_name in seen_segments:
                    continue
                m = pattern.search(text)
                if m:
                    seen_segments.add(seg_name)
                    claims.append(
                        build_claim(
                            rec,
                            subject_entity=ctx.business_input.business_name,
                            predicate="target_customer_segment",
                            object_value=seg_name,
                            start=m.start(),
                            end=m.end(),
                            agent_id=self.agent_id,
                            extractor_version=ctx.config.extractor_version,
                            assertion_origin=AssertionOrigin.DOCUMENTED,
                            scope=ClaimScope(segment=seg_name),
                            calibrated_confidence=0.91,
                            inference_rule_id="a07-segment-v1",
                        )
                    )

            # Actual documented customers (not bare logo walls)
            if rec.section.origin != SourceOrigin.VENDOR_MARKETING:
                for m in _DOC_CUSTOMER_RE.finditer(text):
                    cust = m.group(1).strip()
                    if cust.lower() not in seen_customers:
                        seen_customers.add(cust.lower())
                        claims.append(
                            build_claim(
                                rec,
                                subject_entity=ctx.business_input.business_name,
                                predicate="documented_customer",
                                object_value=cust,
                                start=m.start(),
                                end=m.end(),
                                agent_id=self.agent_id,
                                extractor_version=ctx.config.extractor_version,
                                assertion_origin=AssertionOrigin.DOCUMENTED,
                                calibrated_confidence=0.92,
                                inference_rule_id="a07-documented-customer-v1",
                            )
                        )

            for m in _WORKFLOW_RE.finditer(text):
                claims.append(
                    build_claim(
                        rec,
                        subject_entity=ctx.business_input.business_name,
                        predicate="customer_workflow",
                        object_value=m.group(1).strip(),
                        start=m.start(),
                        end=m.end(),
                        agent_id=self.agent_id,
                        extractor_version=ctx.config.extractor_version,
                        assertion_origin=AssertionOrigin.DOCUMENTED,
                        calibrated_confidence=0.88,
                        inference_rule_id="a07-workflow-v1",
                    )
                )

        abstentions = ("target_customer_segments",) if not seen_segments else ()
        return AgentEmission(
            agent_id=self.agent_id,
            claims=tuple(claims),
            abstentions=abstentions,
            metadata={
                "marketing_logo_sections_ignored_as_stats": marketing_logo_mentions,
                "documented_customer_count": len(seen_customers),
            },
        )


class A08CustomerPainPointAgent(ProductionAgent):
    """A08: Extract documented vs inferred customer pain points with strict attribution."""

    agent_id = "A08"
    agent_name = "Customer Pain Point Agent"
    default_priority = 38

    def observe(self, ctx: AgentContext) -> AgentObservation:
        return AgentObservation(
            relevant_evidence_ids=tuple(r.section.section_id for r in ctx.registered_evidence)
        )

    def assess(self, ctx: AgentContext, obs: AgentObservation) -> AgentAssessment:
        return AgentAssessment(
            has_sufficient_evidence=bool(obs.relevant_evidence_ids),
            missing_evidence_kinds=() if obs.relevant_evidence_ids else ("customer_feedback",),
        )

    def decide(
        self, ctx: AgentContext, obs: AgentObservation, assessment: AgentAssessment
    ) -> AgentDecision:
        if not assessment.has_sufficient_evidence:
            return AgentDecision(AgentActionType.ABSTAIN, "no evidence to extract customer pain points")
        return AgentDecision(AgentActionType.EMIT_CLAIMS, "extract attributed documented and inferred pain points")

    def execute(
        self, ctx: AgentContext, obs: AgentObservation, decision: AgentDecision
    ) -> AgentEmission:
        if decision.action_type == AgentActionType.ABSTAIN:
            return AgentEmission(agent_id=self.agent_id, abstentions=("customer_pain_points",))

        claims: list[EvidenceClaim] = []
        seen_categories: set[str] = set()

        for rec in ctx.registered_evidence:
            text = rec.section.text
            is_firsthand = rec.section.origin in (
                SourceOrigin.CUSTOMER_FEEDBACK,
                SourceOrigin.THIRD_PARTY_REVIEW,
                SourceOrigin.OFFICIAL_CUSTOMERS,
                SourceOrigin.AUTHORIZED_DOCUMENT,
            )
            origin = AssertionOrigin.DOCUMENTED if is_firsthand else AssertionOrigin.INFERRED
            status = ClaimStatus.SUPPORTED if is_firsthand else ClaimStatus.INFERRED

            for m in _EXPLICIT_PAIN_RE.finditer(text):
                claims.append(
                    build_claim(
                        rec,
                        subject_entity=ctx.business_input.business_name,
                        predicate="customer_pain_point",
                        object_value={"category": "explicitly_reported", "summary": m.group(1).strip()},
                        start=m.start(),
                        end=m.end(),
                        agent_id=self.agent_id,
                        extractor_version=ctx.config.extractor_version,
                        assertion_origin=origin,
                        verification_status=status,
                        calibrated_confidence=0.92 if is_firsthand else 0.78,
                        inference_rule_id="a08-explicit-pain-v1",
                    )
                )

            for category, pattern in _PAIN_PATTERNS:
                if category in seen_categories:
                    continue
                m = pattern.search(text)
                if m:
                    seen_categories.add(category)
                    claims.append(
                        build_claim(
                            rec,
                            subject_entity=ctx.business_input.business_name,
                            predicate="customer_pain_point",
                            object_value={"category": category, "summary": m.group(0).strip()},
                            start=m.start(),
                            end=m.end(),
                            agent_id=self.agent_id,
                            extractor_version=ctx.config.extractor_version,
                            assertion_origin=origin,
                            verification_status=status,
                            calibrated_confidence=0.88 if is_firsthand else 0.75,
                            inference_rule_id="a08-pain-category-v1",
                        )
                    )

        abstentions = ("customer_pain_points",) if not claims else ()
        return AgentEmission(
            agent_id=self.agent_id,
            claims=tuple(claims),
            abstentions=abstentions,
        )
