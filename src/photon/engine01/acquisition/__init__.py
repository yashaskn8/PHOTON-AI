"""Restricted, robots-compliant, SSRF-defended web acquisition."""

from photon.engine01.acquisition.fetcher import (
    CrawlResult,
    CrawlTelemetry,
    FailureReason,
    FetchedPage,
    OfflinePolicyViolationError,
    RestrictedFetcher,
    classify_page_category,
    classify_page_origin,
    page_priority,
)
from photon.engine01.acquisition.robots import RobotsPolicy

__all__ = [
    "CrawlResult",
    "CrawlTelemetry",
    "FailureReason",
    "FetchedPage",
    "OfflinePolicyViolationError",
    "RestrictedFetcher",
    "RobotsPolicy",
    "classify_page_category",
    "classify_page_origin",
    "page_priority",
]
