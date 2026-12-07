import unittest, itertools
from dataclasses import replace
from bue.claims import Section, canonical
from bue.trusted import Record, manifest_digest, evaluate

A=Section.create('t','r','a','official_pricing','Basic plan: USD 20 per month.')
B=Section.create('t','r','b','official_pricing','Basic plan: USD 30 per month.')
C=Section.create('t','r','c','official_pricing','Basic plan: USD 40 per month.')
D=Section.create('t','r','d','vendor_marketing','Basic plan: USD 99 per month.')
RECS=(Record(A,'product1','2026','vendor','https://example.com/a'),Record(B,'product2','2026','vendor','https://example.com/b'),Record(C,'product1','2025','vendor','https://example.com/c'),Record(D,'product1','2026','vendor','https://example.com/d'))
S=(A,B,C,D)
H=manifest_digest(RECS)
class TrustedManifestTests(unittest.TestCase):
 def run_eval(self,sections=S,records=RECS,expected=H):
  return evaluate('t','r',sections,records,expected)
 def test_scope_and_attribution(self):
  p=self.run_eval(); self.assertEqual(len(p['claims']),3)
  self.assertEqual({(c['subject'],c['period'],c['value']) for c in p['claims']},{('product1','2026','20'),('product2','2026','30'),('product1','2025','40')})
  self.assertTrue(all(c['status']=='supported' and c['source_family']=='vendor' and c['source_url'].startswith('https://example.com/') for c in p['claims']))
 def test_origin_promotion(self):
  with self.assertRaises(ValueError): self.run_eval(S[:3]+(replace(D,origin='official_pricing'),))
 def test_rehashed_content(self):
  with self.assertRaises(ValueError): self.run_eval((Section.create('t','r','a','official_pricing','Basic plan: USD 999 per month.'),)+S[1:])
 def test_manifest_subject_change(self):
  with self.assertRaises(ValueError): self.run_eval(records=(replace(RECS[0],subject='other'),)+RECS[1:])
 def test_manifest_lineage_change(self):
  with self.assertRaises(ValueError): self.run_eval(records=(replace(RECS[0],source_family='other'),)+RECS[1:])
 def test_missing_or_extra(self):
  with self.assertRaises(ValueError): self.run_eval(S[:-1])
  with self.assertRaises(ValueError): self.run_eval(S+(replace(A,id='extra'),))
 def test_conflicting_records(self):
  recs=RECS+(replace(RECS[0],subject='other'),)
  with self.assertRaises(ValueError): self.run_eval(records=recs,expected=manifest_digest(recs))
 def test_replay(self):
  self.assertEqual(len({canonical(self.run_eval(p,tuple(reversed(RECS)))) for p in itertools.permutations(S)}),1)
 def test_same_scope_conflict(self):
  recs=(RECS[0],replace(RECS[1],subject='product1'))+RECS[2:]
  result=self.run_eval(records=recs,expected=manifest_digest(recs))
  self.assertEqual(sum(c['status']=='conflict_candidate' for c in result['claims']),2)
 def test_wrong_tenant(self):
  recs=(replace(RECS[0],section=replace(A,tenant='other')),)+RECS[1:]
  with self.assertRaises(ValueError): self.run_eval((replace(A,tenant='other'),)+S[1:],recs,manifest_digest(recs))
 def test_no_verified_claims(self):
  self.assertEqual(self.run_eval()['verification'],'not_independently_verified')
  self.assertFalse(any(c['status']=='verified' for c in self.run_eval()['claims']))
 def test_untrusted_root(self):
  with self.assertRaises(ValueError): self.run_eval(expected='0'*64)
