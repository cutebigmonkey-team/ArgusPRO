"""Persistent WSGI/SSE service. Run on an existing HTTPS app/service, never Actions.

The collector worker has no public HTTP ingress. This process requires a verified
HTTP service deployment; it does not alter collector schedules or archive files.
"""
from pathlib import Path
import hashlib
import json
import os
import re
import sys
import threading
import time
from urllib.parse import parse_qs

OPS=Path(__file__).resolve().parents[1]
for name in ('rag','ai','drive','collect','local-storage'): sys.path.insert(0,str(OPS/name))
from index import Database,Index,encode
from core import Chat
from providers import ProviderError
from auth import DriveAuth

def connect():
    import psycopg
    from psycopg.rows import dict_row
    from psycopg import sql
    folder=os.environ['ARGUS_DRIVE_FOLDER_ID']
    connection=psycopg.connect(os.environ['DATABASE_URL'],autocommit=True,connect_timeout=15,
        sslmode='verify-full',sslrootcert='system',row_factory=dict_row,prepare_threshold=None)
    schema='argus_rag_'+hashlib.sha256(folder.encode()).hexdigest()[:24]
    connection.execute(sql.SQL('SET search_path TO {}, pg_catalog').format(sql.Identifier(schema)))
    connection.execute("SET statement_timeout = '30s'")
    return Database(connection)

def initialize():
    import psycopg
    from psycopg import sql
    schema='argus_rag_'+hashlib.sha256(os.environ['ARGUS_DRIVE_FOLDER_ID'].encode()).hexdigest()[:24]
    with psycopg.connect(os.environ['DATABASE_URL'],autocommit=True,connect_timeout=15,sslmode='verify-full',sslrootcert='system') as db:
        db.execute(sql.SQL('CREATE SCHEMA IF NOT EXISTS {}').format(sql.Identifier(schema)))
    db=connect()
    try: Index(db)
    finally: db.connection.close()

def sync_once(index,store):
    from publish import load_snapshot
    from feed_journal import replay
    # Store only hashes/status in logs; never archive text or provider errors.
    snapshot=load_snapshot(store)
    from readmodels import enrich
    snapshot=enrich(store,snapshot)
    index.reconcile(snapshot)
    while index.drain(100): pass
    return index.health()

def sync_forever():
    from drive_store import from_environment
    while True:
        db=None
        try:
            db=connect();index=Index(db)
            lock=int.from_bytes(hashlib.sha256(('rag:'+os.environ['ARGUS_DRIVE_FOLDER_ID']).encode()).digest()[:8],'big',signed=True)
            if not db.execute('SELECT pg_try_advisory_lock(?) AS ok',(lock,)).fetchone()['ok']:
                raise RuntimeError('index_writer_exists')
            store=from_environment();store.assert_private(); last=None;checked=0
            while True:
                pointer=(store.read_json('catalog.json'),store.read_json('live-feed.json'),store.read_json('comments-catalog.json'),store.read_json('typesafe-catalog.json'))
                if pointer!=last or time.monotonic()-checked>300:
                    sync_once(index,store);last=pointer;checked=time.monotonic()
                    print(encode({'event':'rag_index_checked',**index.health()}),flush=True)
                else: index.drain(100)
                index.set_state('sync_heartbeat',time.time())
                time.sleep(15)
        except Exception as error:
            print(encode({'event':'rag_sync_failed','category':type(error).__name__}),flush=True)
        finally:
            if db: db.connection.close()
        time.sleep(30)

class Application:
    def __init__(self,db_factory=connect,auth=None,chat_factory=Chat):
        self.db_factory,self.chat_factory=db_factory,chat_factory
        self.auth=auth or DriveAuth(os.environ['ARGUS_DRIVE_FOLDER_ID'],json.loads(os.getenv('RAG_USER_ROLES','{}')))
        self.origins=set(os.getenv('RAG_ALLOWED_ORIGINS','https://argusnews.online').split(','))
        self.slots=threading.BoundedSemaphore(max(1,min(4,int(os.getenv('RAG_HTTP_CONCURRENCY','1')))))

    def __call__(self,environ,start_response):
        origin=environ.get('HTTP_ORIGIN','');path=environ.get('PATH_INFO','');method=environ.get('REQUEST_METHOD','GET')
        headers=[('Cache-Control','no-store'),('X-Content-Type-Options','nosniff')]
        if origin:
            if origin not in self.origins:
                start_response('403 Forbidden',headers);return [b'{"error":"origin_denied"}']
            headers.extend([('Access-Control-Allow-Origin',origin),('Vary','Origin')])
        if method=='OPTIONS':
            start_response('204 No Content',headers+[('Access-Control-Allow-Headers','Authorization, Content-Type'),('Access-Control-Allow-Methods','GET, POST, OPTIONS')]);return []
        if path=='/healthz':
            start_response('200 OK',headers+[('Content-Type','application/json')]);return [b'{"status":"alive"}']
        db=None
        try:
            if os.getenv('RAG_ENABLED','false').lower()!='true': raise ProviderError('rag_disabled')
            if not self.slots.acquire(blocking=False): raise ProviderError('busy',10)
            acquired=True
            try:
                principal=self.auth.authenticate(environ.get('HTTP_AUTHORIZATION',''))
                db=self.db_factory();index=Index(db);chat=self.chat_factory(index)
                params=parse_qs(environ.get('QUERY_STRING',''))
                if method=='GET' and path=='/api/ai/status':
                    value={'index':index.health(),'providers':chat.providers.status()}
                elif method=='GET' and path=='/api/ai/conversations':
                    value=chat.history(principal,params.get('id',[None])[0])
                elif method=='POST' and path=='/api/ai/chat':
                    if not environ.get('CONTENT_TYPE','').startswith('application/json'): raise ValueError('json_required')
                    size=int(environ.get('CONTENT_LENGTH') or '0')
                    if not 0<size<=20000: raise ValueError('request_size')
                    data=json.loads(environ['wsgi.input'].read(size))
                    if not isinstance(data,dict): raise ValueError('invalid_body')
                    filters=data.get('filters',{})
                    if not isinstance(filters,dict): raise ValueError('invalid_filters')
                    allowed={'origins','platforms','source_id','author','from','to','sentiment'}
                    if set(filters)-allowed: raise ValueError('unknown_filter')
                    # Validate before opening the stream (including empty ACL intersections).
                    index.scope(principal,filters)
                    if not isinstance(data.get('message'),str) or not 0<len(data['message'])<=4000: raise ValueError('invalid_question')
                    if data.get('conversation_id'): chat.conversation(principal['id'],data['conversation_id'])
                    events=chat.turn(principal,data['message'],filters,data.get('conversation_id'))
                    start_response('200 OK',headers+[('Content-Type','text/event-stream; charset=utf-8'),('X-Accel-Buffering','no')])
                    connection=db;db=None;acquired=False
                    return self.stream(events,connection)
                else:
                    start_response('404 Not Found',headers);return [b'{"error":"not_found"}']
                start_response('200 OK',headers+[('Content-Type','application/json; charset=utf-8')]);return [encode(value).encode()]
            finally:
                if acquired:self.slots.release()
        except PermissionError:
            start_response('403 Forbidden',headers+[('Content-Type','application/json')]);return [b'{"error":"access_denied"}']
        except (ValueError,TypeError,KeyError):
            start_response('400 Bad Request',headers+[('Content-Type','application/json')]);return [b'{"error":"invalid_request"}']
        except ProviderError as error:
            start_response('503 Service Unavailable',headers+[('Content-Type','application/json'),('Retry-After',str(error.retry_after or 30))]);return [encode({'error':error.code}).encode()]
        except Exception:
            start_response('503 Service Unavailable',headers+[('Content-Type','application/json')]);return [b'{"error":"service_unavailable"}']
        finally:
            if db:db.connection.close()

    def stream(self,events,db):
        try:
            for event in events: yield ('data: '+encode(event)+'\n\n').encode()
        except Exception as error:
            code=error.code if isinstance(error,ProviderError) else 'request_failed'
            yield ('data: '+encode({'type':'error','code':code})+'\n\n').encode()
        finally:
            events.close();db.connection.close();self.slots.release()

if __name__=='__main__':
    from waitress import serve
    initialize()
    threading.Thread(target=sync_forever,daemon=True,name='rag-indexer').start()
    serve(Application(),host='0.0.0.0',port=int(os.getenv('PORT','8080')),threads=8,
          max_request_body_size=20000,channel_timeout=120,connection_limit=100)
