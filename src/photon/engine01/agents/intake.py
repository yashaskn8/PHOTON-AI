"""Production agents A01 (Business Discovery), A02 (Website Intelligence), A03 (Content Extraction)."""

from __future__ import annotations

import re
from urllib.parse import urlparse

from photon.engine01.acquisition.fetcher import classify_page_origin, page_priority
from photon.engine01.contracts import (
    AgentActionType,
    AssertionOrigin,
    EvidenceClaim,
    FollowupRequest,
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
from photon.engine01.security.url_guard import (
    is_authorized_domain,
    normalize_domain,
    registrable_domain,
)

_LEGAL_ENTITY_RE = re.compile(
    r"\b([A-Z][A-Za-z0-9&'.\- ]{1,48}\s+(?:Inc\.|LLC|Ltd\.|Limited|Corp\.|Corporation|GmbH|PLC|S\.A\.|AG|B\.V\.|Group\s+Limited))\b"
)
_PARENT_ORG_RE = re.compile(
    r"\b(?:(?:wholly\s+)?owned\s+by|(?:is\s+)?a\s+subsidiary\s+of|sole\s+shareholder\s+(?:is\s+)?|"
    r"parent\s+(?:company|organization|organisation|charity|group),?\s+|parentOrganization:\s*)"
    r"(?:the\s+)?([A-Z][A-Za-z0-9&'.\- ]{2,55}?)(?:,|\.|;|\s+a\s+|\s+an\s+|\s+which\b|\s+that\b|\s+and\s+|$)"
)
_SUBSIDIARY_RE = re.compile(
    r"\b(?:acquired|acquisition\s+of|subOrganization:\s*|subsidiaries?\s+include)\s+"
    r"(?:the\s+)?([A-Z][A-Za-z0-9&'.\- ]{2,45}?)(?:,|\.|;|\s+in\s+20\d{2}|\s+to\s+|\s+which\b|\s+a\s+|$)"
)
_FORMER_SUBSIDIARY_RE = re.compile(
    r"\b(?:former\s+subsidiary|formerly\s+(?:a\s+subsidiary|part)\s+of)\s+"
    r"(?:the\s+)?([A-Z][A-Za-z0-9&'.\- ]{2,50}?)(?:,|\.|;|\s+until\b|\s+before\b|\s+which\b|$)"
)
_JOINT_VENTURE_RE = re.compile(
    r"\bjoint\s+venture\s+(?:with|between)\s+"
    r"(?:the\s+)?([A-Z][A-Za-z0-9&'.\- ]{2,50}?)(?:,|\.|;|\s+to\b|\s+for\b|\s+in\b|$)"
)
_PARTNER_ORG_RE = re.compile(
    r"\b(?:strategic\s+partner(?:ship)?\s+with|in\s+partnership\s+with|partnered\s+with)\s+"
    r"(?:the\s+)?([A-Z][A-Za-z0-9&'.\- ]{2,45}?)(?:,|\.|;|\s+to\b|\s+for\b|\s+on\b|$)"
)
_DIVESTMENT_RE = re.compile(
    r"\b(?:divested|divestment\s+of|sale\s+of|sold\s+(?:its\s+)?(?:100%\s+of\s+)?|spun\s+off)\s+"
    r"([A-Z][A-Za-z0-9&'.\- ]{2,55}?)\s+(?:to|as|into|division)\b"
)
_FOUNDED_RE = re.compile(r"\b(?:founded|established)\s+in\s+(1[6-9]\d{2}|20[0-2]\d)\b", re.IGNORECASE)


class A01BusinessDiscoveryAgent(ProductionAgent):
    """A01: Resolve business identity, official domains, authorized sources, and identity ambiguity."""

    agent_id = "A01"
    agent_name = "Business Discovery Agent"
    default_priority = 10

    def observe(self, ctx: AgentContext) -> AgentObservation:
        relevant = tuple(r.section.section_id for r in ctx.registered_evidence)
        domains: set[str] = set()
        if ctx.business_input.official_website:
            d = normalize_domain(ctx.business_input.official_website)
            if d:
                domains.add(d)
        for d in ctx.business_input.authorized_domains:
            nd = normalize_domain(d)
            if nd:
                domains.add(nd)
        for rec in ctx.registered_evidence:
            parsed = urlparse(rec.source_url)
            if parsed.hostname and parsed.scheme in ("http", "https"):
                domains.add(normalize_domain(parsed.hostname))

        return AgentObservation(
            relevant_evidence_ids=relevant,
            signals={
                "domains": sorted(domains),
                "github_repos": list(ctx.business_input.github_repos),
                "doc_count": len(ctx.registered_evidence),
            },
        )

    def assess(self, ctx: AgentContext, obs: AgentObservation) -> AgentAssessment:
        missing: list[str] = []
        origins = {r.section.origin for r in ctx.registered_evidence}
        if not ctx.business_input.official_website and not obs.signals["domains"]:
            missing.append("official_website")
        if SourceOrigin.OFFICIAL_PRICING not in origins:
            missing.append("official_pricing")
        if SourceOrigin.OFFICIAL_DOCS not in origins:
            missing.append("official_docs")
        if SourceOrigin.PUBLIC_REGISTRY not in origins:
            missing.append("public_registry")
        return AgentAssessment(
            has_sufficient_evidence=bool(ctx.registered_evidence),
            missing_evidence_kinds=tuple(missing),
            notes=f"discovered {len(obs.signals['domains'])} domains across {len(ctx.registered_evidence)} sections",
        )

    def decide(
        self, ctx: AgentContext, obs: AgentObservation, assessment: AgentAssessment
    ) -> AgentDecision:
        if not ctx.registered_evidence:
            return AgentDecision(
                AgentActionType.ABSTAIN,
                "no registered evidence available to verify business identity",
            )
        return AgentDecision(
            AgentActionType.EMIT_CLAIMS,
            "resolve business identity, official domains, and detect legal-entity ambiguities",
        )

    def execute(
        self, ctx: AgentContext, obs: AgentObservation, decision: AgentDecision
    ) -> AgentEmission:
        if decision.action_type == AgentActionType.ABSTAIN:
            return AgentEmission(
                agent_id=self.agent_id,
                abstentions=("business_identity",),
                metadata={
                    "coverage_limitations": ["no_registered_evidence"],
                    "ambiguous_identity": True,
                },
            )

        claims: list[EvidenceClaim] = []
        legal_names: set[str] = set()
        seen_parents: set[str] = set()
        seen_subs: set[str] = set()
        seen_former_subs: set[str] = set()
        seen_jvs: set[str] = set()
        seen_partners: set[str] = set()
        seen_divested: set[str] = set()
        expected_lower = ctx.business_input.business_name.lower().strip()
        identity_anchored = False
        evidence_corroborated_identity = False

        for rec in ctx.registered_evidence:
            text = rec.section.text
            is_external_or_site = rec.source_family != "authorized_input"
            idx = text.lower().find(expected_lower)
            if idx != -1:
                if is_external_or_site:
                    evidence_corroborated_identity = True
                if not identity_anchored:
                    claims.append(
                        build_claim(
                            rec,
                            subject_entity=ctx.business_input.business_name,
                            predicate="business_identity",
                            object_value=ctx.business_input.business_name,
                            start=idx,
                            end=idx + len(ctx.business_input.business_name),
                            agent_id=self.agent_id,
                            extractor_version=ctx.config.extractor_version,
                            assertion_origin=AssertionOrigin.DOCUMENTED
                            if rec.section.origin != SourceOrigin.VENDOR_MARKETING
                            else AssertionOrigin.ADVERTISED,
                            calibrated_confidence=0.96,
                            inference_rule_id="a01-identity-exact-v1",
                        )
                    )
                    identity_anchored = True

            for m in _LEGAL_ENTITY_RE.finditer(text):
                cand = m.group(1).strip()
                legal_names.add(cand)
                if not identity_anchored and expected_lower.split()[0] in cand.lower():
                    claims.append(
                        build_claim(
                            rec,
                            subject_entity=ctx.business_input.business_name,
                            predicate="business_identity",
                            object_value=cand,
                            start=m.start(1),
                            end=m.end(1),
                            agent_id=self.agent_id,
                            extractor_version=ctx.config.extractor_version,
                            assertion_origin=AssertionOrigin.DOCUMENTED,
                            calibrated_confidence=0.92,
                            inference_rule_id="a01-legal-entity-v1",
                        )
                    )
                    identity_anchored = True

            # Corporate ownership / parent organization
            for m in _PARENT_ORG_RE.finditer(text):
                parent = m.group(1).strip(" ,.;:")
                if (
                    len(parent) >= 3
                    and parent.lower() != expected_lower
                    and parent.lower() not in seen_parents
                ):
                    seen_parents.add(parent.lower())
                    claims.append(
                        build_claim(
                            rec,
                            subject_entity=ctx.business_input.business_name,
                            predicate="parent_organization",
                            object_value=parent,
                            start=m.start(),
                            end=m.end(),
                            agent_id=self.agent_id,
                            extractor_version=ctx.config.extractor_version,
                            assertion_origin=AssertionOrigin.DOCUMENTED,
                            calibrated_confidence=0.90,
                            inference_rule_id="a01-parent-org-v1",
                        )
                    )

            # Subsidiaries and acquisitions
            for m in _SUBSIDIARY_RE.finditer(text):
                sub = m.group(1).strip(" ,.;:")
                if (
                    len(sub) >= 3
                    and sub.lower() != expected_lower
                    and sub.lower() not in seen_subs
                    and sub.lower() not in seen_divested
                ):
                    seen_subs.add(sub.lower())
                    claims.append(
                        build_claim(
                            rec,
                            subject_entity=ctx.business_input.business_name,
                            predicate="subsidiary_or_acquisition",
                            object_value=sub,
                            start=m.start(),
                            end=m.end(),
                            agent_id=self.agent_id,
                            extractor_version=ctx.config.extractor_version,
                            assertion_origin=AssertionOrigin.DOCUMENTED,
                            calibrated_confidence=0.88,
                            inference_rule_id="a01-subsidiary-v1",
                        )
                    )

            # Historical divestments (explicitly separated from active subsidiaries)
            for m in _DIVESTMENT_RE.finditer(text):
                div = m.group(1).strip(" ,.;:")
                if len(div) >= 3 and div.lower() not in seen_divested:
                    seen_divested.add(div.lower())
                    claims.append(
                        build_claim(
                            rec,
                            subject_entity=ctx.business_input.business_name,
                            predicate="divested_entity",
                            object_value=div,
                            start=m.start(),
                            end=m.end(),
                            agent_id=self.agent_id,
                            extractor_version=ctx.config.extractor_version,
                            assertion_origin=AssertionOrigin.DOCUMENTED,
                            calibrated_confidence=0.90,
                            inference_rule_id="a01-divestment-v1",
                        )
                    )

            # Former subsidiaries, joint ventures, and strategic partners (distinct from owned subsidiaries)
            for m in _FORMER_SUBSIDIARY_RE.finditer(text):
                fsub = m.group(1).strip(" ,.;:")
                if len(fsub) >= 3 and fsub.lower() not in seen_former_subs:
                    seen_former_subs.add(fsub.lower())
                    claims.append(
                        build_claim(
                            rec,
                            subject_entity=ctx.business_input.business_name,
                            predicate="former_subsidiary",
                            object_value=fsub,
                            start=m.start(),
                            end=m.end(),
                            agent_id=self.agent_id,
                            extractor_version=ctx.config.extractor_version,
                            assertion_origin=AssertionOrigin.DOCUMENTED,
                            calibrated_confidence=0.88,
                            inference_rule_id="a01-former-subsidiary-v1",
                        )
                    )

            for m in _JOINT_VENTURE_RE.finditer(text):
                jv = m.group(1).strip(" ,.;:")
                if len(jv) >= 3 and jv.lower() != expected_lower and jv.lower() not in seen_jvs:
                    seen_jvs.add(jv.lower())
                    claims.append(
                        build_claim(
                            rec,
                            subject_entity=ctx.business_input.business_name,
                            predicate="joint_venture",
                            object_value=jv,
                            start=m.start(),
                            end=m.end(),
                            agent_id=self.agent_id,
                            extractor_version=ctx.config.extractor_version,
                            assertion_origin=AssertionOrigin.DOCUMENTED,
                            calibrated_confidence=0.86,
                            inference_rule_id="a01-joint-venture-v1",
                        )
                    )

            for m in _PARTNER_ORG_RE.finditer(text):
                partner = m.group(1).strip(" ,.;:")
                if (
                    len(partner) >= 3
                    and partner.lower() != expected_lower
                    and partner.lower() not in seen_partners
                ):
                    seen_partners.add(partner.lower())
                    claims.append(
                        build_claim(
                            rec,
                            subject_entity=ctx.business_input.business_name,
                            predicate="partner_organization",
                            object_value=partner,
                            start=m.start(),
                            end=m.end(),
                            agent_id=self.agent_id,
                            extractor_version=ctx.config.extractor_version,
                            assertion_origin=AssertionOrigin.DOCUMENTED,
                            calibrated_confidence=0.82,
                            inference_rule_id="a01-partner-org-v1",
                        )
                    )

            # Founding year — only attribute to target business if not referring to a separate parent/foundation/subsidiary
            if (fm := _FOUNDED_RE.search(text)) and not any(c.predicate == "founded_year" for c in claims):
                prefix_window = text[max(0, fm.start() - 60) : fm.start()].lower()
                other_entity_hint = any(
                    tok in prefix_window for tok in ("foundation", "subsidiary", "charity", "acquired")
                )
                if not other_entity_hint:
                    claims.append(
                        build_claim(
                            rec,
                            subject_entity=ctx.business_input.business_name,
                            predicate="founded_year",
                            object_value=fm.group(1),
                            start=fm.start(),
                            end=fm.end(),
                            agent_id=self.agent_id,
                            extractor_version=ctx.config.extractor_version,
                            assertion_origin=AssertionOrigin.DOCUMENTED,
                            calibrated_confidence=0.95,
                            inference_rule_id="a01-founded-year-v1",
                        )
                    )

        # Detect ambiguous identity if distinct legal entities appear with no name overlap
        base_token = expected_lower.split()[0] if expected_lower else ""
        unrelated_legal = sorted(n for n in legal_names if base_token and base_token not in n.lower())
        ambiguous = bool(unrelated_legal and not identity_anchored)

        # Anchor official domain if present in a registered source URL (supports sibling subdomains)
        if ctx.business_input.official_website:
            official_dom = normalize_domain(ctx.business_input.official_website)
            official_reg = registrable_domain(ctx.business_input.official_website)
            for rec in ctx.registered_evidence:
                src_dom = normalize_domain(rec.source_url)
                src_reg = registrable_domain(rec.source_url)
                if src_dom == official_dom or (official_reg and src_reg == official_reg):
                    end_pos = min(len(rec.section.text), 120)
                    claims.append(
                        build_claim(
                            rec,
                            subject_entity=ctx.business_input.business_name,
                            predicate="official_domain",
                            object_value=src_dom or official_dom,
                            start=0,
                            end=end_pos,
                            agent_id=self.agent_id,
                            extractor_version=ctx.config.extractor_version,
                            assertion_origin=AssertionOrigin.OBSERVED,
                            calibrated_confidence=0.98,
                            inference_rule_id="a01-domain-match-v1",
                        )
                    )
                    break

        abstentions = ("business_identity",) if not identity_anchored else ()
        return AgentEmission(
            agent_id=self.agent_id,
            claims=tuple(claims),
            abstentions=abstentions,
            metadata={
                "official_domains": obs.signals["domains"],
                "legal_entities_observed": sorted(legal_names),
                "ambiguous_identity": ambiguous,
                "evidence_corroborated_identity": evidence_corroborated_identity,
                "unrelated_legal_mentions": unrelated_legal,
                "coverage_limitations": [
                    k
                    for k in ("official_pricing", "official_docs", "public_registry")
                    if k not in {r.section.origin.value for r in ctx.registered_evidence}
                ],
            },
        )


class A02WebsiteIntelligenceAgent(ProductionAgent):
    """A02: Prioritize permitted pages and emit bounded follow-up acquisition tasks."""

    agent_id = "A02"
    agent_name = "Website Intelligence Agent"
    default_priority = 15

    def observe(self, ctx: AgentContext) -> AgentObservation:
        discovered_links: list[str] = list(ctx.prior_metadata.get("discovered_links", ()))
        fetched_urls = {r.source_url for r in ctx.registered_evidence}
        return AgentObservation(
            relevant_evidence_ids=tuple(r.section.section_id for r in ctx.registered_evidence),
            signals={"discovered_links": discovered_links, "fetched_urls": sorted(fetched_urls)},
        )

    def assess(self, ctx: AgentContext, obs: AgentObservation) -> AgentAssessment:
        authorized = list(ctx.business_input.authorized_domains) + list(
            ctx.business_input.authorized_subsidiary_domains
        )
        if ctx.business_input.official_website:
            authorized.append(registrable_domain(ctx.business_input.official_website))
        fetched = set(obs.signals["fetched_urls"])
        permitted_unfetched = [
            u
            for u in obs.signals["discovered_links"]
            if u not in fetched and is_authorized_domain(u, authorized)
        ]
        return AgentAssessment(
            has_sufficient_evidence=len(fetched) > 0,
            missing_evidence_kinds=tuple(
                sorted({classify_page_origin(u).value for u in permitted_unfetched})
            ),
            notes=f"{len(permitted_unfetched)} permitted unfetched links discovered",
        )

    def decide(
        self, ctx: AgentContext, obs: AgentObservation, assessment: AgentAssessment
    ) -> AgentDecision:
        if assessment.missing_evidence_kinds and ctx.remaining_followup_budget > 0:
            return AgentDecision(
                AgentActionType.REQUEST_EVIDENCE,
                "prioritize high-value unfetched business pages within budget",
            )
        return AgentDecision(
            AgentActionType.COMPLETE,
            "classify existing pages and record crawl prioritization metadata",
        )

    def execute(
        self, ctx: AgentContext, obs: AgentObservation, decision: AgentDecision
    ) -> AgentEmission:
        authorized = list(ctx.business_input.authorized_domains) + list(
            ctx.business_input.authorized_subsidiary_domains
        )
        if ctx.business_input.official_website:
            authorized.append(registrable_domain(ctx.business_input.official_website))
        fetched = set(obs.signals["fetched_urls"])

        ranked_urls = sorted(
            (
                (page_priority(u), classify_page_origin(u).value, u)
                for u in obs.signals["discovered_links"]
                if u not in fetched and is_authorized_domain(u, authorized)
            ),
            key=lambda item: (item[0], item[2]),
        )

        followups: list[FollowupRequest] = []
        if decision.action_type == AgentActionType.REQUEST_EVIDENCE:
            for prio, origin_name, url in ranked_urls[: ctx.remaining_followup_budget]:
                if ("A02", origin_name) not in ctx.already_requested:
                    followups.append(
                        FollowupRequest(
                            requesting_agent=self.agent_id,
                            target_agent="A02",
                            evidence_kind=origin_name,
                            reason=f"high-relevance permitted page: {url}",
                            priority=prio,
                            target_url=url,
                        )
                    )

        page_classification = {
            u: classify_page_origin(u).value for u in sorted(fetched)
        }
        return AgentEmission(
            agent_id=self.agent_id,
            followup_requests=tuple(followups),
            metadata={
                "page_classification": page_classification,
                "prioritized_unfetched_count": len(ranked_urls),
            },
        )


class A03ContentExtractionAgent(ProductionAgent):
    """A03: Audit extracted structure preservation, section types, and duplicate/incomplete content."""

    agent_id = "A03"
    agent_name = "Content Extraction Agent"
    default_priority = 20

    def observe(self, ctx: AgentContext) -> AgentObservation:
        type_counts: dict[str, int] = {}
        doc_ids: set[str] = set()
        short_sections = 0
        for rec in ctx.registered_evidence:
            st = rec.section.section_type
            type_counts[st] = type_counts.get(st, 0) + 1
            doc_ids.add(rec.section.document_id)
            if len(rec.section.text.strip()) < 15:
                short_sections += 1
        return AgentObservation(
            relevant_evidence_ids=tuple(r.section.section_id for r in ctx.registered_evidence),
            signals={
                "section_types": type_counts,
                "document_count": len(doc_ids),
                "short_sections": short_sections,
            },
        )

    def assess(self, ctx: AgentContext, obs: AgentObservation) -> AgentAssessment:
        has_docs = obs.signals["document_count"] > 0
        return AgentAssessment(
            has_sufficient_evidence=has_docs,
            missing_evidence_kinds=() if has_docs else ("extracted_sections",),
            notes=f"{len(ctx.registered_evidence)} sections across {obs.signals['document_count']} documents",
        )

    def decide(
        self, ctx: AgentContext, obs: AgentObservation, assessment: AgentAssessment
    ) -> AgentDecision:
        if not assessment.has_sufficient_evidence:
            return AgentDecision(AgentActionType.ABSTAIN, "no extracted document sections present")
        return AgentDecision(AgentActionType.COMPLETE, "validate structural preservation and hashes")

    def execute(
        self, ctx: AgentContext, obs: AgentObservation, decision: AgentDecision
    ) -> AgentEmission:
        verified_hashes = 0
        for rec in ctx.registered_evidence:
            rec.section.check()
            verified_hashes += 1
        return AgentEmission(
            agent_id=self.agent_id,
            abstentions=("content_extraction",) if verified_hashes == 0 else (),
            metadata={
                "verified_section_hashes": verified_hashes,
                "section_types": obs.signals["section_types"],
                "document_count": obs.signals["document_count"],
                "incomplete_short_sections": obs.signals["short_sections"],
            },
        )
