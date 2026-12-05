"""Fixture tests; no keys, socket, provider calls or database account."""
from datetime import datetime,timezone
from hashlib import sha256
import os
import unittest
from unittest.mock import patch
from psycopg.pq import TransactionStatus
from live_permit import FLAG, VERSION, PostgreSQLPermit
from live_queue import seal
BODY=b'fixture approved request'
REQ=sha256(BODY+VERSION.encode()).hexdigest()
TICKET={'job_key':'1'*64,'fence':1}

class DB:
 def __init__(self):self.info=type('I',(),{'transaction_status':TransactionStatus.IDLE})();self.reserves=0;self.lost=False;self.valid=True
 def cursor(self):return self
 def transaction(self):return Tx(self)
 def __enter__(self):return self
 def __exit__(self,*args):return False
 def execute(self,query,args=()):
    if 'typesafe_reserve_permit' in query:
        self.reserves+=1;self.row=(seal(TICKET),REQ,len(BODY),datetime.now(timezone.utc))
    if 'typesafe_check_permit' in query:self.row=(self.valid,)
 def fetchone(self):return self.row
class Tx:
 def __init__(self,db):self.db=db
 def __enter__(self):return self
 def __exit__(self,*args):
    if self.db.lost:raise TimeoutError('fixture lost commit reply')
    return False
class TestAdapter(unittest.TestCase):
 def setUp(self):
    self.db=DB()
    self.p=PostgreSQLPermit(self.db,'2'*64)
    self.calls=[]
    self.send=self.p.one_shot(lambda body:self.calls.append(body))
 def reserve(self):return self.p.reserve(TICKET,REQ,len(BODY))
 def test_off(self):
    with patch.dict(os.environ,{FLAG:''}):
        self.assertIsNone(self.reserve())
        self.assertEqual(self.db.reserves,0)
    self.assertEqual(self.calls,[])
 def test_lost_commit_cannot_recover(self):
    with patch.dict(os.environ,{FLAG:'1'}):
        self.db.lost=True
        with self.assertRaises(TimeoutError): self.reserve()
        self.db.lost=False
        self.assertIsNone(self.reserve())
        with self.assertRaisesRegex(ValueError,'no_in_memory_permit'):self.send(BODY)
    self.assertEqual(self.db.reserves,1)
    self.assertEqual(self.calls,[])
 def test_allow_exact_body_once(self):
    with patch.dict(os.environ,{FLAG:'1'}):
        self.assertEqual(self.reserve().request_sha256,REQ)
        self.send(BODY)
        with self.assertRaises(ValueError):self.send(BODY)
    self.assertEqual(self.calls,[BODY])
 def test_wrong_body_burns(self):
    with patch.dict(os.environ,{FLAG:'1'}):
        self.reserve()
        with self.assertRaisesRegex(ValueError,'wrong_request'):self.send(b'wrong')
        with self.assertRaisesRegex(ValueError,'no_in_memory_permit'):self.send(BODY)
    self.assertEqual(self.calls,[])
 def test_db_revoked_or_expired_burns(self):
    with patch.dict(os.environ,{FLAG:'1'}):
        self.reserve()
        self.db.valid=False
        with self.assertRaisesRegex(ValueError,'permit_expired_or_fenced'):self.send(BODY)
        self.db.valid=True
        with self.assertRaisesRegex(ValueError,'no_in_memory_permit'):self.send(BODY)
    self.assertEqual(self.calls,[])
if __name__=='__main__':unittest.main()
