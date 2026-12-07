"""Bounded pure decision policy, not a durable multi-agent scheduler."""
from dataclasses import dataclass

@dataclass(frozen=True)
class Request:
    agent: str
    evidence_kind: str


def next_requests(profile, already_requested, remaining):
    if type(remaining) is not int or remaining < 0:
        raise ValueError('invalid budget')
    # Fixed priorities, explicit allowed actions; never performs external fetching.
    policy = {'advertised_price': Request('A06', 'official_pricing'),
              'documented_offline_access': Request('A06', 'official_docs'),
              'ai_capability': Request('A09', 'technical_ai_docs')}
    seen = set(already_requested)
    return tuple(policy[k] for k in sorted(set(profile['unknown']))
                 if k in policy and policy[k] not in seen)[:remaining]
