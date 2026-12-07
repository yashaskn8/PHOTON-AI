"""Trusted manifest-bound evidence registration, anchoring, and source independence."""

from photon.engine01.evidence.registry import (
    EvidenceManifest,
    build_anchor,
    build_claim,
    compute_manifest_digest,
    count_independent_sources,
    periods_overlap,
)

__all__ = [
    "EvidenceManifest",
    "build_anchor",
    "build_claim",
    "compute_manifest_digest",
    "count_independent_sources",
    "periods_overlap",
]
