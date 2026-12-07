"""Bounded 7-phase autonomous agent contract: Observe->Assess->Decide->Execute->Evaluate->Emit->Terminate."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

from photon.engine01.config import EngineConfig
from photon.engine01.contracts import (
    AgentAction,
    AgentActionType,
    BusinessInput,
    Contradiction,
    EvidenceClaim,
    FollowupRequest,
    KGEntity,
    KGRelationship,
    RegisteredEvidence,
)


@dataclass
class AgentContext:
    """Read-only snapshot + shared immutable inputs supplied to an agent execution."""

    business_input: BusinessInput
    config: EngineConfig
    registered_evidence: tuple[RegisteredEvidence, ...] = ()
    manifest_sha256: str = ""
    prior_claims: tuple[EvidenceClaim, ...] = ()
    prior_contradictions: tuple[Contradiction, ...] = ()
    prior_metadata: dict[str, Any] = field(default_factory=dict)
    remaining_followup_budget: int = 0
    already_requested: frozenset[tuple[str, str]] = frozenset()
    task_payload: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class AgentObservation:
    relevant_evidence_ids: tuple[str, ...]
    signals: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class AgentAssessment:
    has_sufficient_evidence: bool
    missing_evidence_kinds: tuple[str, ...] = ()
    notes: str = ""


@dataclass(frozen=True)
class AgentDecision:
    action_type: AgentActionType
    reason: str
    parameters: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class AgentEmission:
    agent_id: str
    claims: tuple[EvidenceClaim, ...] = ()
    contradictions: tuple[Contradiction, ...] = ()
    followup_requests: tuple[FollowupRequest, ...] = ()
    entities: tuple[KGEntity, ...] = ()
    relationships: tuple[KGRelationship, ...] = ()
    abstentions: tuple[str, ...] = ()
    metadata: dict[str, Any] = field(default_factory=dict)
    audit_events: tuple[tuple[str, AgentAction], ...] = ()


@dataclass(frozen=True)
class AgentEvaluation:
    valid: bool
    reason: str
    emission: AgentEmission


class ProductionAgent(ABC):
    """Base contract for Photon BUE's 14 specialized non-LLM production agents."""

    agent_id: str
    agent_name: str
    default_priority: int = 50
    allowed_actions: frozenset[AgentActionType] = frozenset(
        {
            AgentActionType.EMIT_CLAIMS,
            AgentActionType.REQUEST_EVIDENCE,
            AgentActionType.REEVALUATE_EVIDENCE,
            AgentActionType.EMIT_CONTRADICTIONS,
            AgentActionType.REQUEST_VERIFICATION,
            AgentActionType.ABSTAIN,
            AgentActionType.COMPLETE,
        }
    )

    def run_lifecycle(self, ctx: AgentContext) -> AgentEmission:
        """Execute strict Observe->Assess->Decide->Execute->Evaluate->Emit->Terminate sequence."""
        events: list[tuple[str, AgentAction]] = []

        obs = self.observe(ctx)
        events.append(
            (
                "observe",
                AgentAction(
                    self.agent_id,
                    AgentActionType.REEVALUATE_EVIDENCE,
                    f"observed {len(obs.relevant_evidence_ids)} relevant sections",
                    {"relevant_count": len(obs.relevant_evidence_ids)},
                ),
            )
        )

        assessment = self.assess(ctx, obs)
        events.append(
            (
                "assess",
                AgentAction(
                    self.agent_id,
                    AgentActionType.REEVALUATE_EVIDENCE,
                    assessment.notes or "assessed evidence sufficiency",
                    {
                        "sufficient": assessment.has_sufficient_evidence,
                        "missing": list(assessment.missing_evidence_kinds),
                    },
                ),
            )
        )

        decision = self.decide(ctx, obs, assessment)
        if decision.action_type not in self.allowed_actions:
            raise PermissionError(
                f"{self.agent_id} attempted unauthorized action {decision.action_type}"
            )
        events.append(
            (
                "decide",
                AgentAction(self.agent_id, decision.action_type, decision.reason, decision.parameters),
            )
        )

        raw_emission = self.execute(ctx, obs, decision)
        events.append(
            (
                "execute",
                AgentAction(
                    self.agent_id,
                    decision.action_type,
                    f"produced {len(raw_emission.claims)} claims, {len(raw_emission.abstentions)} abstentions",
                ),
            )
        )

        evaluation = self.evaluate(ctx, raw_emission)
        events.append(
            (
                "evaluate",
                AgentAction(
                    self.agent_id,
                    AgentActionType.REQUEST_VERIFICATION
                    if not evaluation.valid
                    else AgentActionType.COMPLETE,
                    evaluation.reason,
                    {"valid": evaluation.valid},
                ),
            )
        )

        final_emission = self.emit(ctx, evaluation)
        events.append(
            (
                "emit",
                AgentAction(
                    self.agent_id,
                    AgentActionType.EMIT_CLAIMS
                    if final_emission.claims
                    else AgentActionType.ABSTAIN,
                    f"emitted {len(final_emission.claims)} claims, {len(final_emission.followup_requests)} followups",
                ),
            )
        )

        events.append(
            (
                "terminate",
                AgentAction(self.agent_id, AgentActionType.COMPLETE, f"{self.agent_id} terminated"),
            )
        )

        return AgentEmission(
            agent_id=final_emission.agent_id,
            claims=final_emission.claims,
            contradictions=final_emission.contradictions,
            followup_requests=final_emission.followup_requests,
            entities=final_emission.entities,
            relationships=final_emission.relationships,
            abstentions=final_emission.abstentions,
            metadata=final_emission.metadata,
            audit_events=tuple(events),
        )

    @abstractmethod
    def observe(self, ctx: AgentContext) -> AgentObservation: ...

    @abstractmethod
    def assess(self, ctx: AgentContext, obs: AgentObservation) -> AgentAssessment: ...

    @abstractmethod
    def decide(
        self, ctx: AgentContext, obs: AgentObservation, assessment: AgentAssessment
    ) -> AgentDecision: ...

    @abstractmethod
    def execute(
        self, ctx: AgentContext, obs: AgentObservation, decision: AgentDecision
    ) -> AgentEmission: ...

    def evaluate(self, ctx: AgentContext, emission: AgentEmission) -> AgentEvaluation:
        """Verify every emitted claim has an anchor bound to a registered section."""
        valid_ids = {r.section.section_id: r.section for r in ctx.registered_evidence}
        for claim in emission.claims:
            sec = valid_ids.get(claim.anchor.section_id)
            if sec is None:
                return AgentEvaluation(
                    valid=False,
                    reason=f"claim {claim.claim_id} references unregistered section {claim.anchor.section_id}",
                    emission=AgentEmission(
                        agent_id=self.agent_id,
                        abstentions=emission.abstentions,
                        followup_requests=emission.followup_requests,
                        metadata=emission.metadata,
                    ),
                )
            claim.anchor.check(sec)
        return AgentEvaluation(valid=True, reason="all emitted claims anchored", emission=emission)

    def emit(self, ctx: AgentContext, evaluation: AgentEvaluation) -> AgentEmission:
        return evaluation.emission
