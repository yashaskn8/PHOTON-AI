"""Production agents A09 (AI Capability Detection), A10 (Business Objectives), A11 (Data Readiness)."""

from __future__ import annotations

import re

from photon.engine01.contracts import (
    AgentActionType,
    AssertionOrigin,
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

# A09: Explicit negative AI statements take precedence over hype
_NEGATIVE_AI_RE = re.compile(
    r"\b(?:do(?:es)?\s+not\s+use\s+(?:ai|artificial\s+intelligence|machine\s+learning|llms?)|"
    r"no\s+(?:ai|artificial\s+intelligence|machine\s+learning|generative\s+ai)\s+(?:models?|features?|capabilities?|used)|"
    r"zero\s+(?:ai|llms?|machine\s+learning)|"
    r"100%\s+(?:deterministic|rule[- ]based|human[- ]reviewed))\b",
    re.I,
)
_DETERMINISTIC_AUTO_RE = re.compile(
    r"\b(?:rule[- ]based\s+(?:workflow|engine|routing|alerts?)|deterministic\s+(?:automation|rules?|pipeline)|"
    r"scheduled\s+(?:cron|batch|reports?|sync|inspections?)|automated\s+(?:webhooks?|email\s+reminders?|invoicing|triggers?|compliance\s+checks?|reporting)|"
    r"electronic\s+certificates?|digital\s+register|workflow\s+automation|if/then\s+(?:rules?|triggers?))\b",
    re.I,
)
_THIRD_PARTY_AI_ASSURANCE_RE = re.compile(
    r"\b(?:ai\s+assurance(?:\s+framework)?|ai\s+(?:certification|auditing|verification\s+and\s+validation|governance\s+audit)|"
    r"iso(?:/iec)?\s*42001|trustworthy\s+ai\s+(?:assessment|certification)|"
    r"autonomous\s+(?:ship(?:ping)?|system|vessel)\s+assurance|marine\s+ai\s+register|"
    r"digital\s+twin\s+ready\s+(?:certification|aip|approval\s+in\s+principle)|"
    r"assurance\s+of\s+digital\s+(?:twins?|systems?))\b",
    re.I,
)
_THIRD_PARTY_CERT_CONTEXT_RE = re.compile(
    r"\b(?:certification\s+awarded\s+to|approval\s+in\s+principle|\baip\b|certified\s+for|independent\s+assurance|third[- ]party\s+verification)\b",
    re.I,
)
_HYPOTHETICAL_OR_FUTURE_AI_RE = re.compile(
    r"\b(?:exploring\s+(?:the\s+use\s+of\s+)?ai|future\s+(?:ai\s+)?roadmap|plans?\s+to\s+(?:adopt|use|launch)\s+ai|"
    r"research(?:ing)?\s+(?:into\s+)?ai|evaluating\s+ai|ai\s+partnership\s+with|joint\s+ai\s+research)\b",
    re.I,
)
_SELF_COMPLIANCE_RE = re.compile(
    r"\b(?:we\s+are\s+|is\s+|certified\s+to\s+|compliant\s+with\s+|maintains?\s+)"
    r"(?:HIPAA|GDPR|CCPA|SOC\s*2(?:\s+Type\s+(?:I|II))?|PCI[- ]DSS|FERPA|ISO\s*27001|ISO\s*9001|ISO\s*14001|ISO\s*45001)\b",
    re.I,
)
_TECHNICAL_AI_RE = re.compile(
    r"\b(?:(?:anomaly\s+detection|fraud\s+scoring|demand\s+forecasting|predictive\s+(?:maintenance|analytics)|"
    r"computer\s+vision|optical\s+character\s+recognition|ocr|natural\s+language\s+processing|"
    r"recommendation\s+engine|gradient\s+boosted|random\s+forest|logistic\s+regression|neural\s+networks?|"
    r"time[- ]series\s+forecasting|speech[- ]to[- ]text|named\s+entity\s+recognition|digital\s+twins?|"
    r"classification\s+model|machine\s+learning(?:\s+(?:models?|algorithms?|optimis(?:ation|ation)|optimization))?)\b[^.;|\n]{0,80})",
    re.I,
)
_MARKETING_AI_RE = re.compile(
    r"\b(?:ai[- ]powered|next[- ]gen\s+ai|ai[- ]driven|intelligent\s+ai|powered\s+by\s+ai)\b",
    re.I,
)

# A10: Objectives
_OBJECTIVE_RE = re.compile(
    r"\b(?:Objective|Goal|Strategic\s+Priority|Operational\s+Objective|Mission|Purpose|Vision|Target)\s*:\s*([^.;|\n]{8,150})",
    re.I,
)
_GOAL_VERB_RE = re.compile(
    r"\b(?:(?:our\s+(?:goal|mission|purpose|vision|priority|objective|strategy)|we\s+are\s+committed)\s+(?:is\s+)?to\s+[^.;|\n]{8,140}|"
    r"working\s+together\s+for\s+a\s+safer[^.;|\n]{4,100}|"
    r"engineer\s+a\s+safer\s+world|"
    r"enabling\s+(?:the\s+)?(?:energy\s+transition|decarbonis(?:ation|ation)|net[- ]zero)[^.;|\n]{0,80}|"
    r"targeting\s+[^.;|\n]{6,100}\s+by\s+(?:Q[1-4]\s+)?20\d{2})\b",
    re.I,
)

# A11: Data readiness & safety-critical/regulatory operational constraints
_DATA_SOURCE_RE = re.compile(
    r"\b(PostgreSQL|MySQL|Snowflake|BigQuery|Redshift|MongoDB|ERP|CRM|EHR|EMR|SCADA|"
    r"REST\s+API|GraphQL\s+API|webhooks?|S3|data\s+warehouse|IoT\s+(?:telemetry|sensors?)|"
    r"vessel\s+telemetry|AIS\s+data|digital\s+twin|regulatory\s+database|SCORM)\b",
    re.I,
)
_DATA_FORMAT_RE = re.compile(
    r"\b(JSON|CSV|Parquet|HL7\s*FHIR|FHIR|HL7|XML|SQL|EDI|PDF|YAML|Avro|CSV/Excel)\b",
    re.I,
)
_DATA_CONSTRAINT_RE = re.compile(
    r"\b(?:manual\s+export\s+only|no\s+public\s+api|batch[- ]only|data\s+is\s+siloed|"
    r"incomplete\s+(?:records?|historical\s+data)|legacy\s+on[- ]premise\s+database|"
    r"rate[- ]limited\s+api|no\s+data\s+export|intermittent\s+connectivity|offshore\s+connectivity|"
    r"ot/it\s+security|safety[- ]critical\s+(?:environment|operations?|systems?)|human[- ]element\s+safety)\b",
    re.I,
)
_PRIVACY_RE = re.compile(
    r"\b(HIPAA|GDPR|CCPA|SOC\s*2(?:\s+Type\s+(?:I|II))?|PCI[- ]DSS|FERPA|ISO\s*27001|ISO(?:/IEC)?\s*42001|"
    r"data\s+residency|on[- ]premise\s+only|PII\s+redaction)\b",
    re.I,
)
_REGULATORY_RE = re.compile(
    r"\b(IMO|IACS|SOLAS|MARPOL|ISM\s+Code|ISPS\s+Code|MASS\s+Code|IGF\s+Code|IGC\s+Code|"
    r"EU\s+ETS|FuelEU\s+Maritime|CSRD|NIS2|ISO\s*9001|ISO\s*14001|ISO\s*45001|ISO\s*50001|"
    r"AS9100|IEC\s*62443|ASME|FDA|FAA|flag\s+state\s+requirements?|statutory\s+certification|classification\s+rules?)\b",
    re.I,
)


class A09ExistingAICapabilityAgent(ProductionAgent):
    """A09: Separate documented AI, advertised AI marketing, deterministic automation, and negative statements."""

    agent_id = "A09"
    agent_name = "Existing AI Capability Detection Agent"
    default_priority = 40

    def observe(self, ctx: AgentContext) -> AgentObservation:
        return AgentObservation(
            relevant_evidence_ids=tuple(r.section.section_id for r in ctx.registered_evidence)
        )

    def assess(self, ctx: AgentContext, obs: AgentObservation) -> AgentAssessment:
        return AgentAssessment(
            has_sufficient_evidence=bool(obs.relevant_evidence_ids),
            missing_evidence_kinds=() if obs.relevant_evidence_ids else ("official_docs",),
        )

    def decide(
        self, ctx: AgentContext, obs: AgentObservation, assessment: AgentAssessment
    ) -> AgentDecision:
        if not assessment.has_sufficient_evidence:
            return AgentDecision(AgentActionType.ABSTAIN, "no evidence to evaluate AI capabilities")
        return AgentDecision(
            AgentActionType.EMIT_CLAIMS,
            "classify documented AI, deterministic automation, and negative AI statements",
        )

    def execute(
        self, ctx: AgentContext, obs: AgentObservation, decision: AgentDecision
    ) -> AgentEmission:
        if decision.action_type == AgentActionType.ABSTAIN:
            return AgentEmission(agent_id=self.agent_id, abstentions=("existing_ai_capabilities",))

        claims: list[EvidenceClaim] = []
        marketing_hype_rejected = 0
        seen_caps: set[str] = set()

        for rec in ctx.registered_evidence:
            text = rec.section.text

            # 1. Explicit negative capability statements
            neg = _NEGATIVE_AI_RE.search(text)
            if neg:
                claims.append(
                    build_claim(
                        rec,
                        subject_entity=ctx.business_input.business_name,
                        predicate="ai_capability_stance",
                        object_value="none_documented",
                        start=neg.start(),
                        end=neg.end(),
                        agent_id=self.agent_id,
                        extractor_version=ctx.config.extractor_version,
                        assertion_origin=AssertionOrigin.DOCUMENTED,
                        calibrated_confidence=0.96,
                        inference_rule_id="a09-negative-ai-v1",
                    )
                )
                continue

            # 2. Deterministic automation (explicitly NOT AI)
            for m in _DETERMINISTIC_AUTO_RE.finditer(text):
                val = m.group(0).strip()
                if val.lower() not in seen_caps:
                    seen_caps.add(val.lower())
                    claims.append(
                        build_claim(
                            rec,
                            subject_entity=ctx.business_input.business_name,
                            predicate="deterministic_automation",
                            object_value=val,
                            start=m.start(),
                            end=m.end(),
                            agent_id=self.agent_id,
                            extractor_version=ctx.config.extractor_version,
                            assertion_origin=AssertionOrigin.DOCUMENTED,
                            calibrated_confidence=0.92,
                            inference_rule_id="a09-deterministic-auto-v1",
                        )
                    )

            # 2b. Third-party AI assurance/certification services (distinct from internal AI!)
            for m in _THIRD_PARTY_AI_ASSURANCE_RE.finditer(text):
                val = m.group(0).strip()
                if f"assurance:{val.lower()}" not in seen_caps:
                    seen_caps.add(f"assurance:{val.lower()}")
                    claims.append(
                        build_claim(
                            rec,
                            subject_entity=ctx.business_input.business_name,
                            predicate="third_party_ai_assurance",
                            object_value={
                                "service": val,
                                "distinction": "third_party_ai_certification_or_assurance_service",
                            },
                            start=m.start(),
                            end=m.end(),
                            agent_id=self.agent_id,
                            extractor_version=ctx.config.extractor_version,
                            assertion_origin=AssertionOrigin.DOCUMENTED,
                            calibrated_confidence=0.92,
                            inference_rule_id="a09-third-party-ai-assurance-v1",
                        )
                    )

            # 2c. Hypothetical / future / R&D AI statements (never promoted to implemented AI!)
            hyp = _HYPOTHETICAL_OR_FUTURE_AI_RE.search(text)
            if hyp:
                val = hyp.group(0).strip()
                if f"future:{val.lower()}" not in seen_caps:
                    seen_caps.add(f"future:{val.lower()}")
                    claims.append(
                        build_claim(
                            rec,
                            subject_entity=ctx.business_input.business_name,
                            predicate="ai_research_or_future",
                            object_value={"statement": val, "implemented": False},
                            start=hyp.start(),
                            end=hyp.end(),
                            agent_id=self.agent_id,
                            extractor_version=ctx.config.extractor_version,
                            assertion_origin=AssertionOrigin.DOCUMENTED,
                            verification_status=ClaimStatus.INFERRED,
                            calibrated_confidence=0.85,
                            inference_rule_id="a09-hypothetical-ai-v1",
                        )
                    )
                continue

            # 3. Documented technical AI capabilities (skip third-party certification/AiP awards; deduplicate by family)
            has_technical = False
            if not _THIRD_PARTY_CERT_CONTEXT_RE.search(text):
                for m in _TECHNICAL_AI_RE.finditer(text):
                    has_technical = True
                    val = m.group(0).strip()
                    # Normalize capability family key (first 2 words) to avoid 15 redundant variants
                    fam_key = " ".join(val.lower().split()[:2])
                    if fam_key in seen_caps:
                        continue
                    seen_caps.add(fam_key)
                    is_technical_source = rec.section.origin in (
                        SourceOrigin.OFFICIAL_DOCS,
                        SourceOrigin.AUTHORIZED_DOCUMENT,
                        SourceOrigin.AUTHORIZED_GITHUB,
                        SourceOrigin.OFFICIAL_SECURITY,
                    )
                    claims.append(
                        build_claim(
                            rec,
                            subject_entity=ctx.business_input.business_name,
                            predicate="ai_capability",
                            object_value={
                                "capability": val,
                                "classification": "documented_technical"
                                if is_technical_source
                                else "advertised_with_detail",
                            },
                            start=m.start(),
                            end=m.end(),
                            agent_id=self.agent_id,
                            extractor_version=ctx.config.extractor_version,
                            assertion_origin=AssertionOrigin.DOCUMENTED
                            if is_technical_source
                            else AssertionOrigin.ADVERTISED,
                            verification_status=ClaimStatus.SUPPORTED
                            if is_technical_source
                            else ClaimStatus.INFERRED,
                            calibrated_confidence=0.93 if is_technical_source else 0.72,
                            inference_rule_id="a09-technical-ai-v1",
                            functional_verified=False,
                        )
                    )

            # 4. Bare marketing hype ("AI-powered") without technical detail is NOT promoted to AI capability
            if not has_technical and _MARKETING_AI_RE.search(text):
                marketing_hype_rejected += 1

        abstentions = ("existing_ai_capabilities",) if not claims else ()
        return AgentEmission(
            agent_id=self.agent_id,
            claims=tuple(claims),
            abstentions=abstentions,
            metadata={"marketing_ai_hype_rejected": marketing_hype_rejected},
        )


class A10BusinessObjectivesAgent(ProductionAgent):
    """A10: Extract declared vs documented business objectives and strategic priorities."""

    agent_id = "A10"
    agent_name = "Business Objectives Agent"
    default_priority = 42

    def observe(self, ctx: AgentContext) -> AgentObservation:
        return AgentObservation(
            relevant_evidence_ids=tuple(r.section.section_id for r in ctx.registered_evidence),
            signals={"declared_count": len(ctx.business_input.objectives)},
        )

    def assess(self, ctx: AgentContext, obs: AgentObservation) -> AgentAssessment:
        has_any = bool(obs.relevant_evidence_ids)
        return AgentAssessment(
            has_sufficient_evidence=has_any,
            missing_evidence_kinds=() if has_any else ("official_about",),
        )

    def decide(
        self, ctx: AgentContext, obs: AgentObservation, assessment: AgentAssessment
    ) -> AgentDecision:
        if not assessment.has_sufficient_evidence:
            return AgentDecision(AgentActionType.ABSTAIN, "no evidence for business objectives")
        return AgentDecision(AgentActionType.EMIT_CLAIMS, "extract declared and documented objectives")

    def execute(
        self, ctx: AgentContext, obs: AgentObservation, decision: AgentDecision
    ) -> AgentEmission:
        if decision.action_type == AgentActionType.ABSTAIN:
            return AgentEmission(agent_id=self.agent_id, abstentions=("business_objectives",))

        claims: list[EvidenceClaim] = []
        seen: set[str] = set()

        for rec in ctx.registered_evidence:
            text = rec.section.text
            is_declared_input = rec.source_type == "authorized_input_declaration"

            # Direct declared objectives registered from BusinessInput.objectives
            if is_declared_input and text.startswith("Declared objective: "):
                val = text[len("Declared objective: ") :].strip()
                if val.lower() not in seen:
                    seen.add(val.lower())
                    claims.append(
                        build_claim(
                            rec,
                            subject_entity=ctx.business_input.business_name,
                            predicate="business_objective",
                            object_value={"objective": val, "declared_by_organization": True},
                            start=0,
                            end=len(text),
                            agent_id=self.agent_id,
                            extractor_version=ctx.config.extractor_version,
                            assertion_origin=AssertionOrigin.DECLARED,
                            calibrated_confidence=0.98,
                            inference_rule_id="a10-declared-input-v1",
                        )
                    )
                continue

            for m in _OBJECTIVE_RE.finditer(text):
                val = m.group(1).strip()
                if val.lower() not in seen:
                    seen.add(val.lower())
                    pred = "strategic_priority" if "priority" in m.group(0).lower() else "business_objective"
                    claims.append(
                        build_claim(
                            rec,
                            subject_entity=ctx.business_input.business_name,
                            predicate=pred,
                            object_value={"objective": val, "declared_by_organization": False},
                            start=m.start(),
                            end=m.end(),
                            agent_id=self.agent_id,
                            extractor_version=ctx.config.extractor_version,
                            assertion_origin=AssertionOrigin.DOCUMENTED,
                            calibrated_confidence=0.90,
                            inference_rule_id="a10-documented-objective-v1",
                        )
                    )

            for m in _GOAL_VERB_RE.finditer(text):
                val = m.group(0).strip()
                if val.lower() not in seen:
                    seen.add(val.lower())
                    claims.append(
                        build_claim(
                            rec,
                            subject_entity=ctx.business_input.business_name,
                            predicate="business_objective",
                            object_value={"objective": val, "declared_by_organization": False},
                            start=m.start(),
                            end=m.end(),
                            agent_id=self.agent_id,
                            extractor_version=ctx.config.extractor_version,
                            assertion_origin=AssertionOrigin.DOCUMENTED,
                            calibrated_confidence=0.86,
                            inference_rule_id="a10-goal-phrase-v1",
                        )
                    )

        abstentions = ("business_objectives",) if not claims else ()
        return AgentEmission(
            agent_id=self.agent_id,
            claims=tuple(claims),
            abstentions=abstentions,
        )


class A11DataReadinessAgent(ProductionAgent):
    """A11: Extract data sources, formats, constraints, privacy rules; never assume AI readiness."""

    agent_id = "A11"
    agent_name = "Data Readiness Agent"
    default_priority = 44

    def observe(self, ctx: AgentContext) -> AgentObservation:
        return AgentObservation(
            relevant_evidence_ids=tuple(r.section.section_id for r in ctx.registered_evidence)
        )

    def assess(self, ctx: AgentContext, obs: AgentObservation) -> AgentAssessment:
        return AgentAssessment(
            has_sufficient_evidence=bool(obs.relevant_evidence_ids),
            missing_evidence_kinds=() if obs.relevant_evidence_ids else ("official_security", "official_docs"),
        )

    def decide(
        self, ctx: AgentContext, obs: AgentObservation, assessment: AgentAssessment
    ) -> AgentDecision:
        if not assessment.has_sufficient_evidence:
            return AgentDecision(AgentActionType.ABSTAIN, "no evidence to evaluate data readiness")
        return AgentDecision(
            AgentActionType.EMIT_CLAIMS,
            "extract documented data sources, formats, constraints, and unknown readiness gaps",
        )

    def execute(
        self, ctx: AgentContext, obs: AgentObservation, decision: AgentDecision
    ) -> AgentEmission:
        if decision.action_type == AgentActionType.ABSTAIN:
            return AgentEmission(
                agent_id=self.agent_id,
                abstentions=("data_readiness",),
                metadata={
                    "unknown_readiness_dimensions": [
                        "data_sources",
                        "data_formats",
                        "data_quality",
                        "data_volume",
                        "access_governance",
                    ]
                },
            )

        claims: list[EvidenceClaim] = []
        seen: set[tuple[str, str]] = set()

        for rec in ctx.registered_evidence:
            text = rec.section.text
            for pred, pattern, conf, rule_id in (
                ("data_source", _DATA_SOURCE_RE, 0.93, "a11-data-source-v1"),
                ("data_format", _DATA_FORMAT_RE, 0.95, "a11-data-format-v1"),
                ("data_constraint", _DATA_CONSTRAINT_RE, 0.92, "a11-data-constraint-v1"),
                ("privacy_restriction", _PRIVACY_RE, 0.96, "a11-privacy-rule-v1"),
                ("regulatory_constraint", _REGULATORY_RE, 0.95, "a11-regulatory-constraint-v1"),
            ):
                for m in pattern.finditer(text):
                    val = m.group(0).strip()
                    # Distinguish public brochure PDFs from internal structured operational data formats
                    effective_pred = pred
                    if pred == "data_format" and val.upper() == "PDF" and rec.section.origin not in (
                        SourceOrigin.OFFICIAL_DOCS,
                        SourceOrigin.AUTHORIZED_DOCUMENT,
                    ):
                        effective_pred = "public_document_artifact"
                    # Distinguish self-compliance vs referenced client regulatory standards
                    if pred == "regulatory_constraint" and _SELF_COMPLIANCE_RE.search(text):
                        effective_pred = "entity_compliance_posture"
                    key = (effective_pred, val.lower())
                    if key in seen:
                        continue
                    seen.add(key)
                    claims.append(
                        build_claim(
                            rec,
                            subject_entity=ctx.business_input.business_name,
                            predicate=effective_pred,
                            object_value=val,
                            start=m.start(),
                            end=m.end(),
                            agent_id=self.agent_id,
                            extractor_version=ctx.config.extractor_version,
                            assertion_origin=AssertionOrigin.DOCUMENTED,
                            calibrated_confidence=conf,
                            inference_rule_id=rule_id,
                        )
                    )

        # Explicitly record unknown readiness dimensions (never assume AI-ready from website presence!)
        unknown_dims = ["data_volume", "labeling_availability"]
        if not any(c.predicate == "data_source" for c in claims):
            unknown_dims.append("data_sources")
        if not any(c.predicate == "data_format" for c in claims):
            unknown_dims.append("data_formats")
        if not any(c.predicate == "data_constraint" for c in claims):
            unknown_dims.append("data_quality_constraints")
        if not any(c.predicate == "privacy_restriction" for c in claims):
            unknown_dims.append("privacy_governance")

        abstentions = ("data_readiness",) if not claims else ()
        return AgentEmission(
            agent_id=self.agent_id,
            claims=tuple(claims),
            abstentions=abstentions,
            metadata={"unknown_readiness_dimensions": sorted(unknown_dims)},
        )
