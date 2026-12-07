"""Untrusted text sanitization and privacy PII redaction."""

from __future__ import annotations

import re

_CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_SSN_RE = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
_CARD_RE = re.compile(r"\b(?:\d[ -]*?){13,16}\b")
_SECRET_RE = re.compile(r"\b(?:sk-[A-Za-z0-9]{20,}|ghp_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16})\b")


def sanitize_external_text(text: str) -> str:
    """Strip non-printable control chars while preserving Unicode content for evidence anchoring."""
    return _CTRL_RE.sub("", text)


def redact_pii(text: str) -> str:
    """Redact personal emails, SSNs, payment card numbers, and leaked API tokens."""
    out = _SECRET_RE.sub("[REDACTED_TOKEN]", text)
    out = _SSN_RE.sub("[REDACTED_SSN]", out)
    out = _EMAIL_RE.sub("[REDACTED_EMAIL]", out)
    out = _CARD_RE.sub("[REDACTED_CARD]", out)
    return out
