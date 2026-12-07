"""Manifest-bound candidate evaluation. The expected digest must be supplied by a trusted controller.
No source authenticity, arbitrary entailment, or independently verified facts are established here.
"""
from dataclasses import dataclass, asdict
from hmac import compare_digest
from bue.claims import Section, canonical, digest, extract

@dataclass(frozen=True)
class Record:
    section: Section
    subject: str
    period: str
    source_family: str
    source_url: str

    def check(self):
        self.section.check()
        for v in (self.subject,self.period,self.source_family,self.source_url):
            if not isinstance(v,str) or not v.strip():
                raise ValueError('missing registered metadata')

def manifest_digest(records):
    return digest(canonical(sorted((asdict(r) for r in records),key=canonical)))

def evaluate(tenant,run,sections,records,expected):
    records=tuple(records)
    if not isinstance(expected,str) or not compare_digest(manifest_digest(records),expected):
        raise ValueError('manifest does not match trusted digest')
    registry={}
    for rec in records:
        rec.check()
        s=rec.section
        if (s.tenant,s.run)!=(tenant,run):
            raise ValueError('registered tenant/run mismatch')
        if s.id in registry and rec!=registry[s.id]:
            raise ValueError('conflicting registered identity')
        registry[s.id]=rec
    index={}
    for s in sections:
        s.check()
        if s.id not in registry or s!=registry[s.id].section:
            raise ValueError('unregistered or altered section')
        index[s.id]=s
    if set(index)!=set(registry):
        raise ValueError('incomplete manifest replay')
    claims=[]
    groups={}
    for key,s in index.items():
        rec=registry[key]
        for c in extract(s):
            c.update(subject=rec.subject,period=rec.period,source_family=rec.source_family,source_url=rec.source_url)
            group=canonical([c['subject'],c['period'],c['predicate'],c['scope']])
            groups.setdefault(group,set()).add(canonical(c['value']))
            claims.append((group,c))
    for group,c in claims:
        if len(groups[group])>1:
            c['status']='conflict_candidate'
    return {'claims':sorted((c for _,c in claims),key=canonical),'manifest_sha256':expected,'verification':'not_independently_verified'}
