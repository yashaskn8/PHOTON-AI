"""Engine 01 immutable configuration and resource budgets."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class ResourceBudget:
    """Hard deterministic execution bounds for an analysis run."""

    max_pages: int = 50
    max_followup_requests: int = 12
    max_task_retries: int = 2
    max_total_tasks: int = 64
    max_page_bytes: int = 2 * 1024 * 1024
    max_redirects: int = 5
    request_timeout_seconds: float = 10.0
    max_concurrent_fetches: int = 4
    lease_seconds: int = 30
    run_timeout_seconds: float = 120.0

    def validate(self) -> None:
        if self.max_pages < 0 or self.max_followup_requests < 0:
            raise ValueError("negative page or follow-up budget")
        if self.max_task_retries < 0 or self.max_total_tasks < 14:
            raise ValueError("invalid task retry or total task budget")
        if self.max_page_bytes < 1024 or self.max_redirects < 0:
            raise ValueError("invalid HTTP size or redirect budget")
        if self.request_timeout_seconds <= 0 or self.lease_seconds <= 0:
            raise ValueError("timeouts and leases must be positive")
        if self.max_concurrent_fetches < 1 or self.run_timeout_seconds <= 0:
            raise ValueError("invalid concurrency or run timeout")


@dataclass(frozen=True)
class EngineConfig:
    """Top-level configuration for Engine 01."""

    database_dsn: str | None = None
    app_role_dsn: str | None = None
    offline_only: bool = True
    allow_live_acquisition: bool = False
    user_agent: str = "PhotonBUE/0.1 (+authorized-business-analysis)"
    budget: ResourceBudget = field(default_factory=ResourceBudget)
    resources_dir: Path = field(
        default_factory=lambda: Path(__file__).resolve().parents[3] / "resources"
    )
    extractor_version: str = "photon-bue-0.1.0"

    def validate(self) -> None:
        self.budget.validate()
        if self.offline_only and self.allow_live_acquisition:
            raise ValueError("offline_only and allow_live_acquisition are mutually exclusive")
