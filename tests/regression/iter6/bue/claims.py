"""Narrow fixture-level extraction and evidence anchoring. No general entailment."""
from dataclasses import dataclass, asdict
import hashlib
import json
import re


def digest(text: str) -> str:
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def canonical(obj) -> str:
    # Restricted local JSON format, not an RFC 8785 implementation.
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


@dataclass(frozen=True)
class Section:
    tenant: str
    run: str
    id: str
    origin: str
    text: str
    sha256: str

    @classmethod
    def create(cls, tenant, run, id, origin, text):
        return cls(tenant, run, id, origin, text, digest(text))

    def check(self):
        if not all(isinstance(x, str) and x.strip() for x in (self.tenant, self.run, self.id, self.origin, self.text)):
            raise ValueError('missing section field')
        if self.sha256 != digest(self.text):
            raise ValueError('snapshot digest mismatch')


@dataclass(frozen=True)
class Anchor:
    tenant: str
    run: str
    section_id: str
    section_sha256: str
    start: int
    end: int
    quote: str

    def check(self, section: Section):
        section.check()
        if (self.tenant, self.run, self.section_id, self.section_sha256) != (section.tenant, section.run, section.id, section.sha256):
            raise ValueError('anchor identity mismatch')
        if type(self.start) is not int or type(self.end) is not int or not 0 <= self.start < self.end <= len(section.text):
            raise ValueError('invalid Unicode code-point span')
        if not self.quote.strip() or section.text[self.start:self.end] != self.quote:
            raise ValueError('quote mismatch')


def anchor(section, match):
    result = Anchor(section.tenant, section.run, section.id, section.sha256, *match.span(), match.group(0))
    result.check(section)
    return result


# Narrow controlled grammar only. Does not interpret arbitrary prices or copy.
PRICE = re.compile(r'^([A-Za-z][A-Za-z0-9 -]{0,39}) plan: (USD|EUR|GBP) (0|[1-9][0-9]{0,7}) per (month|year)\.$')
OFFLINE = re.compile(r'^Offline access is (not supported|supported)\.$')


def extract(section: Section):
    section.check()
    if section.origin == 'official_pricing' and (m := PRICE.fullmatch(section.text)):
        plan, currency, amount, period = m.groups()
        return [{'predicate': 'advertised_price', 'scope': [plan, currency, period], 'value': amount, 'status': 'supported', 'anchor': asdict(anchor(section, m)), 'rule': 'pricing-v1'}]
    if section.origin == 'official_docs' and (m := OFFLINE.fullmatch(section.text)):
        return [{'predicate': 'documented_offline_access', 'scope': [], 'value': m.group(1) == 'supported', 'status': 'supported', 'anchor': asdict(anchor(section, m)), 'rule': 'offline-v1'}]
    return []


def analyze(tenant, run, sections):
    """Reject conflicting section identity; only bounded deterministic extraction."""
    index = {}
    for s in sections:
        s.check()
        if (s.tenant, s.run) != (tenant, run):
            raise ValueError('tenant/run mismatch')
        if s.id in index and s != index[s.id]:
            raise ValueError('conflicting section identity')
        index[s.id] = s
    claims = sorted((c for s in index.values() for c in extract(s)), key=canonical)
    # This is a candidate evidence ledger, not a truth-verifying final profile.
    groups = {}
    for c in claims:
        key = canonical([c['predicate'], c['scope']])
        groups.setdefault(key, set()).add(canonical(c['value']))
    for c in claims:
        if len(groups[canonical([c['predicate'], c['scope']])]) > 1:
            c['status'] = 'conflict_candidate'
    found = {c['predicate'] for c in claims}
    missing = sorted({'advertised_price', 'documented_offline_access', 'ai_capability'} - found)
    return {'claims': claims, 'unknown': missing, 'verification': 'not_independently_verified'}
