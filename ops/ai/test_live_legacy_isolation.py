"""Synthetic legacy-ledger hold tests. No DB, remote Drive or model calls."""
import hashlib
import json
from types import SimpleNamespace
import unittest

from live_legacy_isolation import canonical
import live_legacy_isolation as q

NOW=1800000000
def synthetic():
    states=['completed']*2143+['uncertain','inflight']
    jobs={hashlib.sha256(f'fixture:{n}'.encode()).hexdigest():{'status':state,'updated_at':NOW-20,
           'reserved_tokens':100,'result':{'private_fixture_marker':'do-not-export'}}
          for n,state in enumerate(states)}
    return {'format':'argus-typesafe-ledger-v1','jobs':jobs,'days':{}}

class Archive:
    def __init__(self,lit):
        self.lit=lit;self.reads=[];self.private=False
    def assert_private(self):self.private=True
    def read_bytes(self,name,limit):
        assert self.private
        assert name=='typesafe-ledger-v1.json'
        self.reads.append(name)
        return self.lit

class DB:
    autocommit=True
    info=SimpleNamespace(transaction_status=0)
    def __init__(self):
        self.calls=[]
        self.lost=False
    def execute(self,sql,params):
        self.calls.append((sql,params))
        if self.lost:raise TimeoutError('fixture lost acknowledgment')
        return SimpleNamespace(fetchone=lambda:(True,))

class Tests(unittest.TestCase):
    def setUp(self):self.raw=canonical(synthetic())
    def build(self,**kw):
        d=dict(first=self.raw,second=self.raw,first_read_at=NOW-2,second_read_at=NOW-1,drained_at=NOW-10,now=NOW)
        d.update(kw)
        return q.build_isolation(**d)
    def test_all_old_hashes_without_any_raw_ledger_or_active_state(self):
        out=self.build()
        obj=json.loads(out['sealed_isolation'])
        self.assertEqual(len(obj['blocked_request_sha']),2145)
        self.assertEqual(sorted(synthetic()['jobs']),obj['blocked_request_sha'])
        self.assertEqual((out['completed'],out['unknown']),(2143,2))
        self.assertNotIn(b'private_fixture_marker',out['sealed_isolation'])
        for k in ('head','checkpoint','meter','active','model','budget'):
            self.assertNotIn(k,obj)
    def test_cannot_replace_missing_old_hashes_with_counts_or_changes(self):
        smaller=synthetic();smaller['jobs'].pop(next(iter(smaller['jobs'])))
        raw=canonical(smaller)
        with self.assertRaisesRegex(ValueError,'below_verified_evidence'):
            self.build(first=raw,second=raw)
        with self.assertRaisesRegex(ValueError,'legacy_exports_changed'):
            self.build(second=raw)
    def test_operational_path_only_one_bound_call_no_scope_updates(self):
        a,d=Archive(self.raw),DB()
        t=iter((NOW-2,NOW-1))
        out=q.capture_and_hold(a,d,drained_at=NOW-10,now=lambda:next(t),sleep=lambda _:None)
        self.assertEqual(out,{'status':'isolated','completed':2143,'unknown':2,'entries':2145})
        self.assertEqual(a.reads,[q.LEDGER,q.LEDGER])
        self.assertEqual(len(d.calls),1)
        self.assertEqual(d.calls[0][0],'SELECT argus_typesafe_private.typesafe_hold_legacy_isolation_v1(%s,%s)')
        self.assertNotIn('private_fixture_marker',str(d.calls[0][1]))
    def test_ambiguous_or_nested_transaction_never_retries(self):
        a,d=Archive(self.raw),DB()
        t=iter((NOW-2,NOW-1))
        d.lost=True
        with self.assertRaises(TimeoutError):
            q.capture_and_hold(a,d,drained_at=NOW-10,now=lambda:next(t),sleep=lambda _:None)
        self.assertEqual(len(d.calls),1)
        d.info=SimpleNamespace(transaction_status=2)
        with self.assertRaisesRegex(ValueError,'requires_autocommit'):
            q.capture_and_hold(a,d,drained_at=NOW-10,now=lambda:next(t),sleep=lambda _:None)
        self.assertEqual(len(d.calls),1)


if __name__=='__main__':unittest.main()
