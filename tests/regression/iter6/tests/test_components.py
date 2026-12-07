import unittest
import json
import itertools
from dataclasses import replace
from pathlib import Path
from bue.claims import Section, Anchor, analyze, extract, canonical
from bue.planning import next_requests, Request

F = json.loads((Path(__file__).parent / 'contract.json').read_text())['fixture']
T, R = F['tenant'], F['run']
S = [Section.create(T, R, *s) for s in F['sections']]

class Components(unittest.TestCase):
    def test_fixture(self):
        p = analyze(T,R,S)
        self.assertEqual(len(p['claims']),2)
        self.assertEqual(p['unknown'],['ai_capability'])
        self.assertEqual(p['verification'],'not_independently_verified')
        self.assertTrue(all(c['status']=='supported' for c in p['claims']))
    def test_negation(self):
        self.assertIs(extract(S[1])[0]['value'],False)
    def test_no_ai_marketing_upgrade(self):
        self.assertEqual(extract(S[2]),[])
    def test_snapshot_tamper(self):
        with self.assertRaises(ValueError): analyze(T,R,[replace(S[0],text='changed')])
    def test_anchor_tamper(self):
        a=Anchor(**extract(S[0])[0]['anchor'])
        a.check(S[0])
        for b in [replace(a,quote='fake'),replace(a,end=999),replace(a,start=-1),replace(a,start=True),replace(a,section_sha256='x')]:
            with self.assertRaises(ValueError): b.check(S[0])
    def test_tenant_and_run(self):
        for s in [replace(S[0],tenant='b'),replace(S[0],run='other')]:
            with self.assertRaises(ValueError): analyze(T,R,[s])
    def test_duplicate(self):
        self.assertEqual(analyze(T,R,S),analyze(T,R,S+S))
        with self.assertRaises(ValueError): analyze(T,R,S+[Section.create(T,R,'pricing','official_pricing','Basic plan: USD 99 per month.')])
    def test_replay(self):
        self.assertEqual(len({canonical(analyze(T,R,p)) for p in itertools.permutations(S)}),1)
    def test_conflict_candidate(self):
        s=Section.create(T,R,'price2','official_pricing','Basic plan: USD 30 per month.')
        c=[c for c in analyze(T,R,S+[s])['claims'] if c['predicate']=='advertised_price']
        self.assertEqual([x['status'] for x in c],['conflict_candidate']*2)
    def test_followup(self):
        p=analyze(T,R,S); q=Request('A09','technical_ai_docs')
        self.assertEqual(next_requests(p,[],1),(q,))
        self.assertEqual(next_requests(p,[q],1),())
        self.assertEqual(next_requests(p,[],0),())
    def test_unicode_anchor(self):
        s=Section.create(T,R,'unicode','owner_document','é😀text')
        Anchor(T,R,'unicode',s.sha256,1,2,'😀').check(s)
    def test_unmatched_price(self):
        s=Section.create(T,R,'other','official_pricing','Basic plan: USD 20 per month. Offer expired.')
        self.assertEqual(extract(s),[])
if __name__=='__main__': unittest.main()
