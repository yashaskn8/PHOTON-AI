"""Deterministic lease-fenced multi-agent task coordinator (PostgreSQL & in-memory parity)."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any

from photon.engine01.config import ResourceBudget
from photon.engine01.contracts import (
    AgentAction,
    AgentActionType,
    BusinessInput,
    TaskState,
    canonical_json,
)
from photon.engine01.persistence.store import ClaimedTask, PostgresStore
from photon.engine01.runtime.base_agent import AgentContext, AgentEmission, ProductionAgent


@dataclass(frozen=True)
class TaskSpec:
    task_id: str
    agent_id: str
    priority: int = 50
    depends_on: tuple[str, ...] = ()
    payload: dict[str, Any] = field(default_factory=dict)


@dataclass
class _MemTask:
    tenant_id: str
    run_id: str
    task_id: str
    agent_id: str
    priority: int
    depends_on: tuple[str, ...]
    state: TaskState
    generation: int = 0
    attempt_count: int = 0
    max_retries: int = 2
    worker_id: str | None = None
    lease_until: float | None = None
    payload: dict[str, Any] = field(default_factory=dict)
    result: dict[str, Any] | None = None
    last_error: str | None = None


class InMemoryTaskStore:
    """In-memory deterministic task store with identical fencing semantics to PostgreSQL."""

    def __init__(self) -> None:
        self._tasks: dict[tuple[str, str, str], _MemTask] = {}
        self._cancelled_runs: set[tuple[str, str]] = set()
        self.events: list[tuple[str, str, str, str, AgentAction]] = []

    async def enqueue_task(
        self,
        tenant_id: str,
        run_id: str,
        task_id: str,
        agent_id: str,
        *,
        priority: int = 50,
        depends_on: tuple[str, ...] = (),
        max_retries: int = 2,
        payload: dict[str, Any] | None = None,
    ) -> bool:
        key = (tenant_id, run_id, task_id)
        if key in self._tasks:
            return False
        self._tasks[key] = _MemTask(
            tenant_id=tenant_id,
            run_id=run_id,
            task_id=task_id,
            agent_id=agent_id,
            priority=priority,
            depends_on=tuple(depends_on),
            state=TaskState.PENDING if depends_on else TaskState.READY,
            max_retries=max_retries,
            payload=dict(payload or {}),
        )
        return True

    def _promote_ready(self, tenant_id: str, run_id: str) -> None:
        for t in self._tasks.values():
            if (
                t.tenant_id == tenant_id
                and t.run_id == run_id
                and t.state == TaskState.PENDING
                and all(
                    (dep_t := self._tasks.get((tenant_id, run_id, dep))) is not None
                    and dep_t.state == TaskState.SUCCEEDED
                    for dep in t.depends_on
                )
            ):
                t.state = TaskState.READY

    def _expire_leases(self, tenant_id: str, run_id: str, now: float) -> None:
        for t in self._tasks.values():
            if (
                t.tenant_id == tenant_id
                and t.run_id == run_id
                and t.state == TaskState.RUNNING
                and t.lease_until is not None
                and t.lease_until <= now
            ):
                t.lease_until = None
                t.worker_id = None
                if t.attempt_count > t.max_retries:
                    t.state = TaskState.FAILED
                    t.last_error = "lease_expired_retries_exhausted"
                else:
                    t.state = TaskState.READY
                    t.last_error = "lease_expired"

    async def claim_task(
        self,
        tenant_id: str,
        run_id: str,
        worker_id: str,
        lease_seconds: int = 30,
    ) -> ClaimedTask | None:
        if (tenant_id, run_id) in self._cancelled_runs:
            return None
        now = time.monotonic()
        self._promote_ready(tenant_id, run_id)
        self._expire_leases(tenant_id, run_id, now)

        ready = [
            t
            for t in self._tasks.values()
            if t.tenant_id == tenant_id and t.run_id == run_id and t.state == TaskState.READY
        ]
        if not ready:
            return None
        ready.sort(key=lambda t: (t.priority, t.task_id))
        chosen = ready[0]
        chosen.state = TaskState.RUNNING
        chosen.generation += 1
        chosen.attempt_count += 1
        chosen.worker_id = worker_id
        chosen.lease_until = now + lease_seconds
        return ClaimedTask(
            tenant_id=chosen.tenant_id,
            run_id=chosen.run_id,
            task_id=chosen.task_id,
            agent_id=chosen.agent_id,
            priority=chosen.priority,
            generation=chosen.generation,
            attempt_count=chosen.attempt_count,
            max_retries=chosen.max_retries,
            payload=dict(chosen.payload),
        )

    async def finish_task(
        self,
        tenant_id: str,
        run_id: str,
        task_id: str,
        generation: int,
        result: dict[str, Any],
    ) -> bool:
        t = self._tasks.get((tenant_id, run_id, task_id))
        now = time.monotonic()
        if (
            t is None
            or t.state != TaskState.RUNNING
            or t.generation != generation
            or t.lease_until is None
            or t.lease_until <= now
        ):
            return False
        t.state = TaskState.SUCCEEDED
        t.lease_until = None
        t.result = dict(result)
        self._promote_ready(tenant_id, run_id)
        return True

    async def fail_task(
        self,
        tenant_id: str,
        run_id: str,
        task_id: str,
        generation: int,
        error: str,
    ) -> bool:
        t = self._tasks.get((tenant_id, run_id, task_id))
        now = time.monotonic()
        if (
            t is None
            or t.state != TaskState.RUNNING
            or t.generation != generation
            or t.lease_until is None
            or t.lease_until <= now
        ):
            return False
        t.lease_until = None
        t.worker_id = None
        t.last_error = error
        t.state = TaskState.READY if t.attempt_count <= t.max_retries else TaskState.FAILED
        return True

    async def cancel_run(self, tenant_id: str, run_id: str, reason: str) -> int:
        self._cancelled_runs.add((tenant_id, run_id))
        cancelled = 0
        for t in self._tasks.values():
            if t.tenant_id == tenant_id and t.run_id == run_id and t.state in (
                TaskState.PENDING,
                TaskState.READY,
                TaskState.RUNNING,
            ):
                t.state = TaskState.CANCELLED
                t.lease_until = None
                t.last_error = reason
                cancelled += 1
        return cancelled

    async def record_agent_event(
        self,
        tenant_id: str,
        run_id: str,
        task_id: str,
        phase: str,
        action: AgentAction,
    ) -> None:
        self.events.append((tenant_id, run_id, task_id, phase, action))


@dataclass
class CoordinatorResult:
    emissions: dict[str, AgentEmission]
    executed_order: tuple[str, ...]
    failed_tasks: tuple[str, ...]
    audit_events: tuple[dict[str, Any], ...]
    total_tasks_scheduled: int


class DeterministicCoordinator:
    """Bounded, lease-fenced, order-invariant multi-agent task coordinator."""

    def __init__(
        self,
        agents: dict[str, ProductionAgent],
        store: PostgresStore | InMemoryTaskStore,
        budget: ResourceBudget,
        *,
        worker_id: str = "coordinator-primary",
    ) -> None:
        budget.validate()
        self._agents = dict(agents)
        self._store = store
        self._budget = budget
        self._worker_id = worker_id

    async def execute_dag(
        self,
        business_input: BusinessInput,
        tasks: list[TaskSpec],
        context_builder: Any,
        *,
        task_order_override: list[str] | None = None,
    ) -> CoordinatorResult:
        """Schedule and execute a DAG of agent tasks with bounded retries and fencing.

        `task_order_override` is strictly for permutation-invariance qualification tests:
        it permutes priority among tasks with identical dependency layers so tests can prove
        final semantic aggregation is independent of permitted execution order.
        """
        if len(tasks) > self._budget.max_total_tasks:
            raise ValueError(
                f"task count {len(tasks)} exceeds max_total_tasks={self._budget.max_total_tasks}"
            )

        override_rank = {tid: idx for idx, tid in enumerate(task_order_override or [])}
        scheduled = 0
        for spec in tasks:
            if spec.agent_id not in self._agents:
                raise ValueError(f"unauthorized or unknown agent: {spec.agent_id}")
            prio = override_rank.get(spec.task_id, spec.priority)
            added = await self._store.enqueue_task(
                business_input.tenant_id,
                business_input.run_id,
                spec.task_id,
                spec.agent_id,
                priority=prio,
                depends_on=spec.depends_on,
                max_retries=self._budget.max_task_retries,
                payload=spec.payload,
            )
            if added:
                scheduled += 1

        emissions: dict[str, AgentEmission] = {}
        executed_order: list[str] = []
        failed_tasks: list[str] = []
        audit_events: list[dict[str, Any]] = []
        steps_guard = 0
        max_steps = self._budget.max_total_tasks * (self._budget.max_task_retries + 2)

        while steps_guard < max_steps:
            steps_guard += 1
            claimed = await self._store.claim_task(
                business_input.tenant_id,
                business_input.run_id,
                self._worker_id,
                lease_seconds=self._budget.lease_seconds,
            )
            if claimed is None:
                break

            agent = self._agents[claimed.agent_id]
            try:
                ctx: AgentContext = context_builder(claimed, emissions)
                emission = agent.run_lifecycle(ctx)
                for phase, action in emission.audit_events:
                    await self._store.record_agent_event(
                        claimed.tenant_id, claimed.run_id, claimed.task_id, phase, action
                    )
                    audit_events.append(
                        {
                            "task_id": claimed.task_id,
                            "agent_id": claimed.agent_id,
                            "phase": phase,
                            **action.to_dict(),
                        }
                    )
                finished = await self._store.finish_task(
                    claimed.tenant_id,
                    claimed.run_id,
                    claimed.task_id,
                    claimed.generation,
                    {
                        "agent_id": emission.agent_id,
                        "claim_count": len(emission.claims),
                        "abstention_count": len(emission.abstentions),
                        "followup_count": len(emission.followup_requests),
                    },
                )
                if not finished:
                    raise RuntimeError(
                        f"lease fencing rejected completion for {claimed.task_id} gen={claimed.generation}"
                    )
                emissions[claimed.task_id] = emission
                executed_order.append(claimed.task_id)
            except Exception as exc:
                await self._store.fail_task(
                    claimed.tenant_id,
                    claimed.run_id,
                    claimed.task_id,
                    claimed.generation,
                    f"{type(exc).__name__}: {exc}",
                )
                fail_action = AgentAction(
                    claimed.agent_id,
                    AgentActionType.ABSTAIN,
                    f"task failure: {type(exc).__name__}: {exc}",
                )
                await self._store.record_agent_event(
                    claimed.tenant_id, claimed.run_id, claimed.task_id, "terminate", fail_action
                )
                audit_events.append(
                    {
                        "task_id": claimed.task_id,
                        "agent_id": claimed.agent_id,
                        "phase": "terminate",
                        **fail_action.to_dict(),
                    }
                )
                if claimed.attempt_count > claimed.max_retries:
                    failed_tasks.append(claimed.task_id)

        # Canonical ordering of emissions by task_id ensures deterministic downstream processing
        ordered_emissions = {k: emissions[k] for k in sorted(emissions)}
        return CoordinatorResult(
            emissions=ordered_emissions,
            executed_order=tuple(executed_order),
            failed_tasks=tuple(sorted(failed_tasks)),
            audit_events=tuple(audit_events),
            total_tasks_scheduled=scheduled,
        )


def canonical_emissions_digest(emissions: dict[str, AgentEmission]) -> str:
    """Order-invariant canonical representation of claims across all agent emissions."""
    all_claims = sorted(
        (c.to_dict() for e in emissions.values() for c in e.claims),
        key=canonical_json,
    )
    return canonical_json(all_claims)
