"""Restricted, robots-compliant, SSRF-defended web acquisition."""

from photon.engine01.acquisition.fetcher import (
    CrawlResult,
    FetchedPage,
    OfflinePolicyViolationError,
    RestrictedFetcher,
    classify_page_origin,
    page_priority,
)
from photon.engine01.acquisition.robots import RobotsPolicy

__all__ = [
    "CrawlResult",
    "FetchedPage",
    "OfflinePolicyViolationError",
    "RestrictedFetcher",
    "RobotsPolicy",
    "classify_page_origin",
    "page_priority",
]
