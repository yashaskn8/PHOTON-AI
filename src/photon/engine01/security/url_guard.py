"""Strict URL validation, domain authorization, cached async DNS, and SSRF protection."""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from collections.abc import Callable
from urllib.parse import urlparse


class SSRFBlockedError(ValueError):
    """Raised when a URL violates scheme, IP safety, or domain authorization boundaries."""


_BLOCKED_HOSTNAMES = frozenset(
    {
        "localhost",
        "localhost.localdomain",
        "metadata.google.internal",
        "metadata",
        "instance-data",
    }
)

_MULTI_PART_PUBLIC_SUFFIXES = frozenset(
    {
        "co.uk", "org.uk", "ac.uk", "gov.uk", "ltd.uk", "plc.uk",
        "com.au", "org.au", "net.au", "edu.au", "gov.au",
        "co.jp", "or.jp", "ne.jp", "go.jp",
        "com.br", "org.br", "gov.br",
        "co.in", "org.in", "gov.in", "ac.in",
        "com.sg", "org.sg", "com.cn", "com.hk", "com.tw", "co.kr",
        "co.nz", "co.za", "com.mx", "com.tr", "com.ar",
    }
)

_SHARED_HOSTING_SUFFIXES = frozenset(
    {
        "github.io", "gitlab.io", "pages.dev", "vercel.app", "netlify.app",
        "herokuapp.com", "azurewebsites.net", "cloudfront.net", "amazonaws.com",
        "storage.googleapis.com", "firebaseapp.com", "web.app", "appspot.com",
        "wordpress.com", "blogspot.com", "wixsite.com", "squarespace.com",
    }
)


def registrable_domain(domain_or_url: str) -> str:
    """Return safe registrable root domain for sibling-subdomain authorization (never collapses shared hosts)."""
    host = normalize_domain(domain_or_url)
    if not host or "." not in host:
        return host
    try:
        ipaddress.ip_address(host)
        return host
    except ValueError:
        pass
    parts = host.split(".")
    if len(parts) <= 2:
        return host
    tail2 = ".".join(parts[-2:])
    if tail2 in _SHARED_HOSTING_SUFFIXES:
        return host  # Never authorize sibling tenants on shared hosting!
    if tail2 in _MULTI_PART_PUBLIC_SUFFIXES:
        return ".".join(parts[-3:]) if len(parts) >= 3 else host
    return tail2


def normalize_domain(domain_or_url: str) -> str:
    raw = domain_or_url.strip().lower()
    if "://" in raw:
        parsed = urlparse(raw)
        host = parsed.hostname or ""
    else:
        host = raw.split("/")[0].split(":")[0]
    host = host.rstrip(".")
    if host.startswith("www."):
        host = host[4:]
    return host


def is_authorized_domain(url: str, authorized_domains: tuple[str, ...] | list[str]) -> bool:
    """Return True iff URL hostname exactly matches or is a strict subdomain of an authorized domain."""
    if not authorized_domains:
        return False
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower().rstrip(".")
    if not host:
        return False
    if host.startswith("www."):
        host = host[4:]
    for allowed in authorized_domains:
        base = normalize_domain(allowed)
        if not base:
            continue
        if host == base or host.endswith(f".{base}"):
            return True
    return False


def _is_forbidden_ip(ip_str: str) -> bool:
    ip = ipaddress.ip_address(ip_str)
    return (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def _default_dns_resolver(host: str) -> list[str]:
    infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    return sorted({str(info[4][0]) for info in infos})


class CachedAsyncDnsResolver:
    """Per-session async DNS resolver cache preventing event-loop stalls & repeated queries."""

    def __init__(self, sync_override: Callable[[str], list[str]] | None = None) -> None:
        self._cache: dict[str, list[str]] = {}
        self._sync_override = sync_override
        self.lookups_performed: int = 0
        self.cache_hits: int = 0

    async def resolve(self, host: str) -> list[str]:
        key = host.lower().rstrip(".")
        if key in self._cache:
            self.cache_hits += 1
            return self._cache[key]
        self.lookups_performed += 1
        if self._sync_override is not None:
            ips = list(self._sync_override(key))
        else:
            loop = asyncio.get_running_loop()
            infos = await loop.getaddrinfo(key, None, type=socket.SOCK_STREAM)
            ips = sorted({str(info[4][0]) for info in infos})
        self._cache[key] = ips
        return ips


def _precheck_url(
    url: str,
    *,
    authorized_domains: tuple[str, ...] | list[str] | None,
    allow_loopback_for_tests: bool,
) -> tuple[str, str, bool]:
    if not isinstance(url, str) or not url.strip():
        raise SSRFBlockedError("empty URL")
    cleaned = url.strip()
    if any(ord(ch) < 32 for ch in cleaned):
        raise SSRFBlockedError("control characters in URL")

    parsed = urlparse(cleaned)
    if parsed.scheme not in ("http", "https"):
        raise SSRFBlockedError(f"disallowed URL scheme: {parsed.scheme!r}")
    if parsed.username or parsed.password:
        raise SSRFBlockedError("embedded credentials in URL are prohibited")
    host = (parsed.hostname or "").lower().rstrip(".")
    if not host:
        raise SSRFBlockedError("missing hostname")
    if not allow_loopback_for_tests and host in _BLOCKED_HOSTNAMES:
        raise SSRFBlockedError(f"blocked hostname: {host}")

    is_ip_literal = False
    try:
        ip = ipaddress.ip_address(host)
        is_ip_literal = True
        if not allow_loopback_for_tests and _is_forbidden_ip(str(ip)):
            raise SSRFBlockedError(f"blocked IP literal: {host}")
    except ValueError:
        is_ip_literal = False

    if authorized_domains is not None and not is_authorized_domain(cleaned, authorized_domains):
        raise SSRFBlockedError(f"domain {host} is outside authorized domain allowlist")

    return cleaned, host, is_ip_literal


def validate_url(
    url: str,
    *,
    authorized_domains: tuple[str, ...] | list[str] | None = None,
    allow_loopback_for_tests: bool = False,
    dns_resolver: Callable[[str], list[str]] | None = None,
) -> str:
    """Synchronously validate URL scheme, credentials, host, IP range, and authorized domain list."""
    cleaned, host, is_ip_literal = _precheck_url(
        url,
        authorized_domains=authorized_domains,
        allow_loopback_for_tests=allow_loopback_for_tests,
    )
    if not is_ip_literal and not allow_loopback_for_tests:
        resolver = dns_resolver or _default_dns_resolver
        try:
            resolved_ips = resolver(host)
        except OSError as exc:
            raise SSRFBlockedError(f"DNS resolution failed for {host}: {exc}") from exc
        if not resolved_ips:
            raise SSRFBlockedError(f"no DNS records for {host}") from None
        for ip_str in resolved_ips:
            if _is_forbidden_ip(ip_str):
                raise SSRFBlockedError(f"host {host} resolved to blocked IP {ip_str}") from None
    return cleaned


async def validate_url_async(
    url: str,
    *,
    authorized_domains: tuple[str, ...] | list[str] | None = None,
    allow_loopback_for_tests: bool = False,
    async_resolver: CachedAsyncDnsResolver | None = None,
) -> str:
    """Asynchronously validate URL with per-session cached DNS resolution & SSRF IP checks."""
    cleaned, host, is_ip_literal = _precheck_url(
        url,
        authorized_domains=authorized_domains,
        allow_loopback_for_tests=allow_loopback_for_tests,
    )
    if not is_ip_literal and not allow_loopback_for_tests:
        resolver = async_resolver or CachedAsyncDnsResolver()
        try:
            resolved_ips = await resolver.resolve(host)
        except OSError as exc:
            raise SSRFBlockedError(f"DNS resolution failed for {host}: {exc}") from exc
        if not resolved_ips:
            raise SSRFBlockedError(f"no DNS records for {host}") from None
        for ip_str in resolved_ips:
            if _is_forbidden_ip(ip_str):
                raise SSRFBlockedError(f"host {host} resolved to blocked IP {ip_str}") from None
    return cleaned
