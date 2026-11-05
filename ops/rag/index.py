"""Incremental, retryable search projection in the EXISTING PostgreSQL instance.

Survival-LLM adaptation: passage retrieval, read/show allowlists, content-change
reconciliation. No second authoritative news store, downloaded library or model.
SQLite is only the deterministic test backend; production uses PostgreSQL.
"""
from collections import Counter
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import math
import re
import time
from urllib.parse import urlsplit
from survival import passage

STOP = set('а і й та у в на за до із з що це про як чи які яка який всі усі мені знайди покажи публікації публікацій новини новин сьогодні вчора останні годин години добу тиждень місяць пишуть сталося головні будь ласка the a and of to is'.split())
SYNONYMS = {'дснс': ('рятуваль', 'державн'), 'пожеж': ('вогн', 'займан'), 'обстріл': ('атак', 'удар'), 'повін': ('підтоп', 'павод')}
SENSITIVE = re.compile(r'для\s+службового\s+користування|конфіденційно|цілком\s+таємно|не\s+для\s+(?:поширення|оприлюднення)|(?:api[_ -]?key|password|bearer)\s*[:=]', re.I)

def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)

def digest(value):
    return hashlib.sha256(encode(value).encode()).hexdigest()

def timestamp(value):
    if not value: return None
    try:
        parsed = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        if parsed.tzinfo is None: return None
        return parsed.timestamp()
    except (ValueError, TypeError): return None

def safe_url(value):
    try:
        u = urlsplit(value or '')
        return value if u.scheme in ('https', 'http') and u.hostname and not u.username and not u.password else ''
    except ValueError: return ''

def words(text):
    return [s for s in re.findall(r"[^\W_]+(?:['’][^\W_]+)?", text.casefold()) if len(s)>1 and s not in STOP]

def query_terms(text):
    result = words(text)[:24]
    result=[re.sub(r'(?:ями|ами|ого|ому|ові|ою|ею|ий|ій|а|я|у|ю|и|і|е|о)$','',word) if len(word)>4 and re.fullmatch('[а-яіїєґ]+',word) else word for word in result]
    for word in tuple(result):
        for prefix, synonyms in SYNONYMS.items():
            if word.startswith(prefix): result.extend((prefix,*synonyms))
    return list(dict.fromkeys(result))[:40]

def projection(item):
    """Keep only retrievable fields. Unknown access labels fail closed."""
    if not isinstance(item, dict) or not isinstance(item.get('id'), str): raise ValueError('invalid_record')
    access = item.get('visibility', 'public')
    if item.get('internal') or item.get('confidential') or SENSITIVE.search(str(item.get('text',''))): access='restricted'
    if access not in ('public', 'internal', 'restricted'): access='restricted'
    if item.get('sample'): return []
    meta = {k:item.get(k) for k in ('id','source_id','source_name','source_url','platform','origin','url','published_at','observed_at','collected_at','imported_at','author','comments_count','comment_count','text_may_be_truncated','tool','capture_mode','external_ai_allowed')}
    meta['url']=safe_url(meta['url']); meta['visibility']=access
    meta['sentiment']=item.get('_rag_sentiment','unknown')
    meta['comments_count']=next((obj[key] for obj in (item,item.get('engagement') or {}) for key in ('comments_count','comment_count','comments','reply_count') if type(obj.get(key)) is int and obj[key]>=0),None)
    text = str(item.get('text') or '')
    # Existing privacy policy verifies anonymous capture and source/permalink linkage.
    from privacy import verified_public_archive_text
    meta['external_allowed'] = access=='public' and item.get('external_ai_allowed') is not False and (verified_public_archive_text(item) or item.get('external_ai_allowed') is True) and not SENSITIVE.search(text)
    def record(identifier, kind, body, details):
        if len(body)>1000000: raise ValueError('record_size_limit')
        return {'id':identifier,'post_id':item['id'],'kind':kind,'text':body,'meta':details,
                'platform':str(item.get('platform') or 'unknown'), 'origin':str(item.get('origin') or 'unknown'),
                'source':str(item.get('source_id') or ''),'author':str(details.get('author') or ''),
                'published':timestamp(details.get('published_at')), 'access':details['visibility']}
    result=[record(item['id'],'post',text,meta)]
    seen=set()
    for field in ('public_comments','instagram_comments','comments','_rag_comments'):
        comments=item.get(field)
        if not isinstance(comments,list): continue
        for c in comments:
            if not isinstance(c,dict) or not isinstance(c.get('text'),str): continue
            cid=str(c.get('id') or digest(c)); identity=item['id']+'#comment:'+cid
            if identity in seen: continue
            seen.add(identity)
            cm={**meta,'comment_id':cid,'url':safe_url(c.get('url')) or meta['url'],
                'author':str(c.get('author') or ''),'published_at':c.get('published_at'),
                'external_allowed':meta['external_allowed'] and c.get('external_ai_allowed') is True}
            if c.get('internal') or c.get('confidential') or c.get('visibility','public')!='public' or SENSITIVE.search(c['text']):
                cm.update(visibility='restricted',external_allowed=False)
            result.append(record(identity,'comment',c['text'],cm))
    return result

class Database:
    def __init__(self, connection, sqlite=False): self.connection,self.sqlite=connection,sqlite
    def execute(self, sql, args=()): return self.connection.execute(sql if self.sqlite else sql.replace('?', '%s'), args)
    def many(self,sql,rows):
        with_cursor=self.connection.cursor()
        try:with_cursor.executemany(sql if self.sqlite else sql.replace('?', '%s'),rows)
        finally:with_cursor.close()
    @contextmanager
    def transaction(self):
        if self.sqlite:
            with self.connection: yield
        else:
            with self.connection.transaction(): yield

class Index:
    def __init__(self, db):
        self.db=db
        statements=[
            '''CREATE TABLE IF NOT EXISTS rag_documents (id TEXT PRIMARY KEY, post_id TEXT NOT NULL, kind TEXT NOT NULL,
            text TEXT NOT NULL, meta TEXT NOT NULL, platform TEXT NOT NULL, origin TEXT NOT NULL, source TEXT NOT NULL,
            author TEXT NOT NULL, published DOUBLE PRECISION, access TEXT NOT NULL, digest TEXT NOT NULL,
            content_hash TEXT NOT NULL, length INTEGER NOT NULL, indexed_at DOUBLE PRECISION NOT NULL, comments_count INTEGER)''',
            '''CREATE TABLE IF NOT EXISTS rag_terms (term TEXT NOT NULL, doc_id TEXT NOT NULL,
            frequency INTEGER NOT NULL, PRIMARY KEY(term,doc_id))''',
            'CREATE INDEX IF NOT EXISTS rag_terms_document ON rag_terms(doc_id)',
            'CREATE INDEX IF NOT EXISTS rag_documents_filters ON rag_documents(access,origin,platform,published)',
            '''CREATE TABLE IF NOT EXISTS rag_queue (id TEXT PRIMARY KEY, payload TEXT NOT NULL, digest TEXT NOT NULL,
            queued_at DOUBLE PRECISION NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, retry_at DOUBLE PRECISION NOT NULL DEFAULT 0,
            error TEXT)''',
            'CREATE TABLE IF NOT EXISTS rag_state (key TEXT PRIMARY KEY,value TEXT NOT NULL)',
            '''CREATE TABLE IF NOT EXISTS rag_conversations (id TEXT PRIMARY KEY, owner TEXT NOT NULL,
            title TEXT NOT NULL, updated DOUBLE PRECISION NOT NULL, messages TEXT NOT NULL, busy_until DOUBLE PRECISION NOT NULL DEFAULT 0)''',
            'CREATE INDEX IF NOT EXISTS rag_conversation_owner ON rag_conversations(owner,updated)',
            '''CREATE TABLE IF NOT EXISTS rag_limits (key TEXT PRIMARY KEY, count INTEGER NOT NULL, reset_at DOUBLE PRECISION NOT NULL)''']
        with db.transaction():
            for sql in statements: db.execute(sql)
            if not db.sqlite:db.execute('CREATE INDEX IF NOT EXISTS rag_terms_prefix ON rag_terms(term text_pattern_ops)')
        columns={c[0] for c in db.execute('SELECT * FROM rag_documents LIMIT 0').description}
        for name,definition in (('comments_count','INTEGER'),('sentiment',"TEXT NOT NULL DEFAULT 'unknown'")):
            if name not in columns:
                with db.transaction(): db.execute('ALTER TABLE rag_documents ADD COLUMN '+name+' '+definition)

    def state(self,key,default=None):
        row=self.db.execute('SELECT value FROM rag_state WHERE key=?',(key,)).fetchone()
        return json.loads(row['value']) if row else default

    def set_state(self,key,value):
        self.db.execute('INSERT INTO rag_state VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',(key,encode(value)))

    def reconcile(self,snapshot):
        """Verified archive is authoritative. Edits/revocations hide old rows immediately.

        The queue stores the bounded search projection, never credentials/media.
        A periodic complete reconciliation repairs missed commits and deleted rows.
        """
        known={r['id']:r['digest'] for r in self.db.execute('SELECT id,digest FROM rag_documents')}
        pending={r['id']:r['digest'] for r in self.db.execute('SELECT id,digest FROM rag_queue')}
        seen=set(); queued=0
        for item in snapshot['items']:
            for record in projection(item):
                identifier=record['id']
                if identifier in seen: raise ValueError('duplicate_archive_identity')
                seen.add(identifier); sha=digest(record)
                if known.get(identifier)==sha and identifier not in pending: continue
                if pending.get(identifier)==sha: continue
                with self.db.transaction():
                    self.drop(identifier)
                    self.db.execute('''INSERT INTO rag_queue(id,payload,digest,queued_at) VALUES(?,?,?,?)
                        ON CONFLICT(id) DO UPDATE SET payload=excluded.payload,digest=excluded.digest,
                        queued_at=excluded.queued_at,attempts=0,retry_at=0,error=NULL''',(identifier,encode(record),sha,time.time()))
                queued+=1
        with self.db.transaction():
            for identifier in (known.keys()|pending.keys())-seen:
                self.drop(identifier);self.db.execute('DELETE FROM rag_queue WHERE id=?',(identifier,))
            self.set_state('archive',{'updated_at':snapshot.get('updated_at'),'expected_documents':len(seen),
                                    'reconciled_at':time.time(),'checkpoint':snapshot.get('live_checkpoint')})
        return queued

    def drop(self,identifier):
        self.db.execute('DELETE FROM rag_terms WHERE doc_id=?',(identifier,))
        self.db.execute('DELETE FROM rag_documents WHERE id=?',(identifier,))

    def index_record(self,job):
        record=json.loads(job['payload']); text=record['text']
        tokens=Counter(words(text+' '+str(record['meta'].get('source_name') or '')))
        vals=[record[k] for k in ('id','post_id','kind','text')]+[encode(record['meta'])]+[record[k] for k in ('platform','origin','source','author','published','access')]
        self.drop(record['id'])
        self.db.execute('INSERT INTO rag_documents VALUES('+','.join('?' for _ in range(17))+')',
                        (*vals,job['digest'],digest(' '.join(text.casefold().split())),sum(tokens.values()),time.time(),record['meta'].get('comments_count'),record['meta'].get('sentiment','unknown')))
        self.db.many('INSERT INTO rag_terms VALUES(?,?,?)',[(term,record['id'],count) for term,count in tokens.items()])

    def drain(self,limit=100):
        jobs=list(self.db.execute('SELECT * FROM rag_queue WHERE retry_at<=? ORDER BY queued_at LIMIT ?',(time.time(),limit)))
        done=0
        for job in jobs:
            try:
                with self.db.transaction():
                    self.index_record(job);self.db.execute('DELETE FROM rag_queue WHERE id=? AND digest=?',(job['id'],job['digest']))
                done+=1
            except Exception:
                with self.db.transaction():
                    self.db.execute('UPDATE rag_queue SET attempts=attempts+1,retry_at=?,error=? WHERE id=?',
                                    (time.time()+min(3600,2**min(job['attempts']+1,12)),'index_failed',job['id']))
        return done

    def health(self):
        row=self.db.execute('SELECT COUNT(*) AS pending,MIN(queued_at) AS oldest,MAX(attempts) AS attempts FROM rag_queue').fetchone()
        count=self.db.execute('SELECT COUNT(*) AS n FROM rag_documents').fetchone()['n']
        archive=self.state('archive',{})
        return {**archive,'indexed_documents':count,'pending':row['pending'],'retry_attempts':row['attempts'] or 0,
                'index_lag_seconds':max(0,time.time()-row['oldest']) if row['oldest'] else 0,
                'consistent':bool(archive) and count==archive.get('expected_documents') and row['pending']==0,
                'semantic_search':False}

    def scope(self,principal,filters=None,kind=None):
        f=filters or {}; clauses=['d.access IN ('+','.join('?' for _ in principal['access'])+')']; args=list(principal['access'])
        origins=set(f.get('origins') or principal['origins']) & set(principal['origins'])
        if not origins: return '1=0',[]
        clauses.append('d.origin IN ('+','.join('?' for _ in origins)+')');args.extend(sorted(origins))
        if kind: clauses.append('d.kind=?');args.append(kind)
        for key,column in (('platforms','platform'),):
            values=f.get(key)
            if values:
                if not isinstance(values,list) or len(values)>30: raise ValueError('invalid_filter')
                clauses.append('d.'+column+' IN ('+','.join('?' for _ in values)+')');args.extend(values)
        for key,column in (('source_id','source'),('author','author'),('sentiment','sentiment')):
            if f.get(key): clauses.append('d.'+column+'=?');args.append(str(f[key]))
        for key,op in (('from','>='),('to','<')):
            if f.get(key):
                value=timestamp(f[key])
                if value is None: raise ValueError('invalid_date')
                clauses.append('d.published'+op+'?');args.append(value)
        return ' AND '.join(clauses),args

    def matching(self,principal,query='',filters=None,kind='post'):
        where,args=self.scope(principal,filters,kind)
        terms=query_terms(query)
        if terms:
            # Prefix expansion is bounded by query size, not by corpus/candidate count.
            matches=' OR '.join('t.term LIKE ?' for _ in terms)
            where+=' AND d.id IN (SELECT t.doc_id FROM rag_terms t WHERE '+matches+')'
            args.extend(term+'%' for term in terms)
        elif query.strip(): where+=' AND 1=0'
        return where,args,terms

    @staticmethod
    def result(row,query=''):
        meta=json.loads(row['meta']); body=row['text']; terms=query_terms(query)
        snippet,start=passage(body,terms)
        return {**meta,'id':row['id'],'post_id':row['post_id'],'kind':row['kind'],'text':body,
                'snippet':snippet,'passage_start':start,'content_hash':row['content_hash']}

    def read(self,identifier,principal,filters=None):
        where,args=self.scope(principal,filters)
        row=self.db.execute('SELECT d.* FROM rag_documents d WHERE '+where+' AND d.id=?',(*args,identifier)).fetchone()
        return self.result(row) if row else None

    def search(self,query,principal,filters=None,kind='post',limit=12):
        where,args,terms=self.matching(principal,query,filters,kind)
        count=self.db.execute('SELECT COUNT(*) AS n FROM rag_documents d WHERE '+where,args).fetchone()['n']
        scope,scope_args=self.scope(principal,filters,kind)
        stats=self.db.execute('SELECT COUNT(*) AS n,AVG(length) AS avg FROM rag_documents d WHERE '+scope,scope_args).fetchone()
        scores={}
        for term in terms:
            rows=list(self.db.execute('''SELECT t.doc_id,t.frequency,d.length FROM rag_terms t
                JOIN rag_documents d ON d.id=t.doc_id WHERE '''+scope+' AND t.term LIKE ?',(*scope_args,term+'%')))
            df=len({r['doc_id'] for r in rows}); idf=math.log(1+(stats['n']-df+.5)/(df+.5))
            frequencies={}
            for r in rows:
                entry=frequencies.setdefault(r['doc_id'],[0,r['length']]);entry[0]+=r['frequency']
            for identifier,(tf,length) in frequencies.items():
                scores[identifier]=scores.get(identifier,0)+idf*tf*2.2/(tf+1.2*(.25+.75*length/max(1,stats['avg'] or 1)))
        # Stream candidates and retain only the best group representatives.
        import heapq
        best=[]; serial=0
        for row in self.db.execute('SELECT d.id,d.published,d.content_hash FROM rag_documents d WHERE '+where,args):
            age=max(0,time.time()-(row['published'] or 0))/86400
            score=scores.get(row['id'],0)+.15/(1+age)
            serial+=1
            entry=(score,serial,dict(row))
            if len(best)<min(500,limit*8): heapq.heappush(best,entry)
            elif entry[:2]>best[0][:2]: heapq.heapreplace(best,entry)
        grouped={}; results=[]
        for score,_,row in sorted(best,reverse=True):
            key=row['content_hash']
            if key in grouped:
                grouped[key]['reposts'].append({'id':row['id']});continue
            if len(results)>=limit: continue
            current=self.db.execute('SELECT d.* FROM rag_documents d WHERE '+where+' AND d.id=?',(*args,row['id'])).fetchone()
            if current is None:continue
            value=self.result(current,query);value.update(score=round(score,5),reposts=[])
            grouped[key]=value;results.append(value)
        return {'results':results,'matched_count':count,'returned_count':len(results),'ranking':'BM25 + recency + explicit synonyms',
                'repost_groups_complete':False}

    def statistics(self,principal,filters=None,query=''):
        where,args,_=self.matching(principal,query,filters)
        groups=list(self.db.execute('SELECT platform,origin,COUNT(*) AS count,MIN(published) AS first,MAX(published) AS last,COUNT(comments_count) AS comments_coverage,SUM(comments_count) AS reported_comments FROM rag_documents d WHERE '+where+' GROUP BY platform,origin',args))
        return {'total':sum(g['count'] for g in groups),'groups':[dict(g) for g in groups], 'scope':'entire_matching_index','index':self.health()}

    def most_commented(self,principal,filters=None,limit=12):
        where,args=self.scope(principal,filters,'post')
        rows=self.db.execute('SELECT d.* FROM rag_documents d WHERE '+where+' AND comments_count IS NOT NULL ORDER BY comments_count DESC,published DESC LIMIT ?',(*args,limit))
        return {'results':[self.result(r) for r in rows],'matched_count':self.statistics(principal,filters)['total'],
                'ranking':'observed_comment_count','note':'Only publications with an observed publisher counter are ranked.'}

    def reserve(self,key,limit,seconds):
        now=time.time()
        with self.db.transaction():
            self.db.execute('INSERT INTO rag_limits VALUES(?,0,?) ON CONFLICT(key) DO NOTHING',(key,now+seconds))
            self.db.execute('UPDATE rag_limits SET count=0,reset_at=? WHERE key=? AND reset_at<=?',(now+seconds,key,now))
            cursor=self.db.execute('UPDATE rag_limits SET count=count+1 WHERE key=? AND count<?',(key,limit))
            return cursor.rowcount==1
