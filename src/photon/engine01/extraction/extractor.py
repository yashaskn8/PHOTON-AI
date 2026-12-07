"""Structure-preserving HTML, JSON-LD, table, card, and plain-text extractor."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urljoin

from lxml import html as lxml_html

from photon.engine01.contracts import EvidenceSection, SourceOrigin, sha256_text, stable_id
from photon.engine01.security.sanitizer import sanitize_external_text

_WS_RE = re.compile(r"\s+")
_SKIP_TAGS = frozenset({"script", "style", "noscript", "svg", "template", "iframe"})
_CARD_HINTS = ("pricing", "plan", "tier", "card", "product", "feature", "testimonial", "customer")


@dataclass(frozen=True)
class ExtractedDocument:
    document_id: str
    source_url: str
    origin: SourceOrigin
    raw_sha256: str
    title: str | None
    published_at: str | None
    metadata: dict[str, Any]
    json_ld: tuple[dict[str, Any], ...]
    discovered_links: tuple[str, ...]
    sections: tuple[EvidenceSection, ...]
    duplicate_sections_dropped: int = 0
    warnings: tuple[str, ...] = field(default_factory=tuple)


def _norm_text(raw: str) -> str:
    return _WS_RE.sub(" ", sanitize_external_text(raw)).strip()


def _safe_parse_html(raw_html: str) -> lxml_html.HtmlElement:
    parser = lxml_html.HTMLParser(
        no_network=True,
        huge_tree=False,
        remove_comments=True,
        recover=True,
    )
    return lxml_html.fromstring(raw_html, parser=parser)


def extract_html_document(
    tenant_id: str,
    run_id: str,
    source_url: str,
    origin: SourceOrigin,
    raw_html: str,
    *,
    document_id: str | None = None,
) -> ExtractedDocument:
    """Parse HTML safely preserving headings, tables, lists, cards, JSON-LD, and source offsets."""
    cleaned_html = sanitize_external_text(raw_html)
    raw_sha = sha256_text(cleaned_html)
    doc_id = document_id or stable_id("doc", source_url, raw_sha)
    warnings: list[str] = []

    if not cleaned_html.strip():
        return ExtractedDocument(
            document_id=doc_id,
            source_url=source_url,
            origin=origin,
            raw_sha256=raw_sha,
            title=None,
            published_at=None,
            metadata={},
            json_ld=(),
            discovered_links=(),
            sections=(),
            warnings=("empty_document",),
        )

    tree = _safe_parse_html(cleaned_html)

    # Title & meta tags
    title_el = tree.find(".//title")
    title = _norm_text(title_el.text_content()) if title_el is not None else None
    meta: dict[str, Any] = {}
    published_at: str | None = None
    for m in tree.xpath("//meta"):
        key = (m.get("name") or m.get("property") or "").strip().lower()
        content = _norm_text(m.get("content") or "")
        if key and content:
            meta[key] = content
            if key in ("article:published_time", "datepublished", "publish_date", "date"):
                published_at = published_at or content

    # JSON-LD structured data (stdlib json only)
    json_ld_items: list[dict[str, Any]] = []
    for script in tree.xpath("//script[@type='application/ld+json']"):
        payload = (script.text or "").strip()
        if not payload:
            continue
        try:
            parsed = json.loads(payload)
            if isinstance(parsed, dict):
                json_ld_items.append(parsed)
                if not published_at and isinstance(parsed.get("datePublished"), str):
                    published_at = parsed["datePublished"]
            elif isinstance(parsed, list):
                json_ld_items.extend(x for x in parsed if isinstance(x, dict))
        except json.JSONDecodeError:
            warnings.append("malformed_json_ld")

    # Discover internal/external links before stripping chrome
    links: list[str] = []
    seen_links: set[str] = set()
    for a in tree.xpath("//a[@href]"):
        href = (a.get("href") or "").strip()
        if not href or href.startswith(("#", "mailto:", "tel:", "javascript:")):
            continue
        resolved = urljoin(source_url, href)
        if resolved not in seen_links:
            seen_links.add(resolved)
            links.append(resolved)

    sections: list[EvidenceSection] = []
    seen_hashes: set[str] = set()
    dup_count = 0
    heading_stack: list[tuple[int, str]] = []
    sec_index = 0

    def _add_section(text: str, sec_type: str, extra_meta: dict[str, Any] | None = None) -> None:
        nonlocal dup_count, sec_index
        normed = _norm_text(text)
        if len(normed) < 4:
            return
        dedup_key = sha256_text(normed.lower())
        if dedup_key in seen_hashes:
            dup_count += 1
            return
        seen_hashes.add(dedup_key)
        sec_index += 1
        sid = f"{doc_id}_s{sec_index:04d}"
        sections.append(
            EvidenceSection.create(
                tenant_id=tenant_id,
                run_id=run_id,
                section_id=sid,
                document_id=doc_id,
                origin=origin,
                text=normed,
                section_type=sec_type,
                heading_path=tuple(h for _, h in heading_stack),
                metadata=extra_meta,
            )
        )

    # Emit JSON-LD summary section if present
    for item in json_ld_items:
        _ld_keys = ("@type", "name", "description", "url", "industry", "price", "priceCurrency")
        summary_parts = [
            f"{k}: {v}"
            for k, v in sorted(item.items())
            if isinstance(v, (str, int, float)) and k in _ld_keys
        ]
        if summary_parts:
            _add_section(" | ".join(summary_parts), "json_ld", {"json_ld": item})

    if meta.get("description"):
        _add_section(f"Meta description: {meta['description']}", "metadata")

    # Walk body preserving headings, tables, cards, lists, paragraphs
    body = tree.find(".//body")
    root = body if body is not None else tree

    def _walk(node: lxml_html.HtmlElement) -> None:
        tag = node.tag.lower() if isinstance(node.tag, str) else ""
        if tag in _SKIP_TAGS:
            return

        if tag in ("h1", "h2", "h3", "h4"):
            level = int(tag[1])
            heading_text = _norm_text(node.text_content())
            if heading_text:
                while heading_stack and heading_stack[-1][0] >= level:
                    heading_stack.pop()
                heading_stack.append((level, heading_text))
                _add_section(heading_text, "heading")
            return

        if tag == "table":
            headers = [_norm_text(th.text_content()) for th in node.xpath(".//thead//th | .//tr[1]/th")]
            rows = node.xpath(".//tbody//tr | ./tr")
            for row in rows:
                cells = [_norm_text(td.text_content()) for td in row.xpath("./td | ./th")]
                if not cells or cells == headers:
                    continue
                if headers and len(headers) == len(cells):
                    row_text = " | ".join(f"{h}: {c}" for h, c in zip(headers, cells, strict=False))
                else:
                    row_text = " | ".join(c for c in cells if c)
                _add_section(row_text, "table_row", {"headers": headers, "cells": cells})
            return

        cls_attr = (node.get("class") or "").lower()
        if tag in ("article", "section", "div") and any(h in cls_attr for h in _CARD_HINTS):
            # Only treat leaf-ish cards as a single structured card section
            nested_cards = node.xpath(".//article | .//table")
            if not nested_cards:
                card_text = _norm_text(node.text_content())
                if 12 <= len(card_text) <= 800:
                    _add_section(card_text, "card", {"class": cls_attr})
                    return

        if tag in ("ul", "ol"):
            for li in node.xpath("./li"):
                _add_section(li.text_content(), "list_item")
            return

        if tag in ("p", "blockquote", "dd"):
            _add_section(node.text_content(), "narrative")
            return

        for child in node:
            _walk(child)

    _walk(root)

    return ExtractedDocument(
        document_id=doc_id,
        source_url=source_url,
        origin=origin,
        raw_sha256=raw_sha,
        title=title,
        published_at=published_at,
        metadata=meta,
        json_ld=tuple(json_ld_items),
        discovered_links=tuple(links),
        sections=tuple(sections),
        duplicate_sections_dropped=dup_count,
        warnings=tuple(warnings),
    )


def extract_plain_document(
    tenant_id: str,
    run_id: str,
    source_url: str,
    origin: SourceOrigin,
    raw_text: str,
    *,
    document_id: str | None = None,
    title: str | None = None,
    published_at: str | None = None,
) -> ExtractedDocument:
    """Extract paragraph/line sections from an authorized plain-text or Markdown document."""
    cleaned = sanitize_external_text(raw_text)
    raw_sha = sha256_text(cleaned)
    doc_id = document_id or stable_id("doc", source_url, raw_sha)
    sections: list[EvidenceSection] = []
    seen_hashes: set[str] = set()
    dup_count = 0
    heading_path: list[str] = []
    idx = 0

    for block in re.split(r"\n\s*\n+", cleaned):
        text = block.strip()
        if not text:
            continue
        if text.startswith("#"):
            heading = text.lstrip("#").strip()
            if heading:
                heading_path = [heading]
            continue
        normed = _norm_text(text)
        if len(normed) < 4:
            continue
        h = sha256_text(normed.lower())
        if h in seen_hashes:
            dup_count += 1
            continue
        seen_hashes.add(h)
        idx += 1
        sections.append(
            EvidenceSection.create(
                tenant_id=tenant_id,
                run_id=run_id,
                section_id=f"{doc_id}_s{idx:04d}",
                document_id=doc_id,
                origin=origin,
                text=normed,
                section_type="narrative",
                heading_path=tuple(heading_path),
            )
        )

    return ExtractedDocument(
        document_id=doc_id,
        source_url=source_url,
        origin=origin,
        raw_sha256=raw_sha,
        title=title,
        published_at=published_at,
        metadata={},
        json_ld=(),
        discovered_links=(),
        sections=tuple(sections),
        duplicate_sections_dropped=dup_count,
    )
