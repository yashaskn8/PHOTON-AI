"""Registry of all 14 specialized non-LLM production agents (A01-A14)."""

from __future__ import annotations

from pathlib import Path

from photon.engine01.agents.assurance import (
    A12EvidenceProvenanceAgent,
    A13ProfileVerificationAgent,
    A14KnowledgeGraphAgent,
)
from photon.engine01.agents.capability import (
    A09ExistingAICapabilityAgent,
    A10BusinessObjectivesAgent,
    A11DataReadinessAgent,
)
from photon.engine01.agents.classification import (
    A04IndustryClassificationAgent,
    A05BusinessModelIntelligenceAgent,
    build_default_classification_agents,
)
from photon.engine01.agents.commercial import (
    A06ProductIntelligenceAgent,
    A07CustomerIntelligenceAgent,
    A08CustomerPainPointAgent,
)
from photon.engine01.agents.intake import (
    A01BusinessDiscoveryAgent,
    A02WebsiteIntelligenceAgent,
    A03ContentExtractionAgent,
)
from photon.engine01.runtime.base_agent import ProductionAgent

EXPECTED_AGENT_IDS: tuple[str, ...] = tuple(f"A{i:02d}" for i in range(1, 15))


def create_all_agents(resources_dir: Path) -> dict[str, ProductionAgent]:
    """Instantiate all 14 production agents keyed A01..A14."""
    a04, a05 = build_default_classification_agents(resources_dir)
    agents: list[ProductionAgent] = [
        A01BusinessDiscoveryAgent(),
        A02WebsiteIntelligenceAgent(),
        A03ContentExtractionAgent(),
        a04,
        a05,
        A06ProductIntelligenceAgent(),
        A07CustomerIntelligenceAgent(),
        A08CustomerPainPointAgent(),
        A09ExistingAICapabilityAgent(),
        A10BusinessObjectivesAgent(),
        A11DataReadinessAgent(),
        A12EvidenceProvenanceAgent(),
        A13ProfileVerificationAgent(),
        A14KnowledgeGraphAgent(),
    ]
    mapping = {a.agent_id: a for a in agents}
    if tuple(sorted(mapping)) != EXPECTED_AGENT_IDS:
        raise RuntimeError(f"agent registry mismatch: {sorted(mapping)}")
    return mapping


__all__ = [
    "EXPECTED_AGENT_IDS",
    "A01BusinessDiscoveryAgent",
    "A02WebsiteIntelligenceAgent",
    "A03ContentExtractionAgent",
    "A04IndustryClassificationAgent",
    "A05BusinessModelIntelligenceAgent",
    "A06ProductIntelligenceAgent",
    "A07CustomerIntelligenceAgent",
    "A08CustomerPainPointAgent",
    "A09ExistingAICapabilityAgent",
    "A10BusinessObjectivesAgent",
    "A11DataReadinessAgent",
    "A12EvidenceProvenanceAgent",
    "A13ProfileVerificationAgent",
    "A14KnowledgeGraphAgent",
    "create_all_agents",
]
