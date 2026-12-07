"""Strict URL validation, domain authorization, and SSRF protection."""

from __future__ import annotations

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


def validate_url(
    url: str,
    *,
    authorized_domains: tuple[str, ...] | list[str] | None = None,
    allow_loopback_for_tests: bool = False,
    dns_resolver: Callable[[str], list[str]] | None = None,
) -> str:
    """Validate URL scheme, credentials, host, IP range, and optional authorized domain list."""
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

    # Direct IP literal check
    try:
        ip = ipaddress.ip_address(host)
        if not allow_loopback_for_tests and _is_forbidden_ip(str(ip)):
            raise SSRFBlockedError(f"blocked IP literal: {host}")
    except ValueError:
        # Hostname: resolve DNS if requested or in live mode
        if not allow_loopback_for_tests:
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

    if authorized_domains is not None and not is_authorized_domain(cleaned, authorized_domains):
        raise SSRFBlockedError(f"domain {host} is outside authorized domain allowlist")

    return cleaned
