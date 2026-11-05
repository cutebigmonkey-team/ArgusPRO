"""Read-only ARGUS tools. Callers cannot supply SQL, credentials or admin actions."""
from datetime import datetime,timedelta,timezone
import re
from zoneinfo import ZoneInfo
from index import query_terms

NAMES=('searchPosts','searchComments','getPostById','getSourceHistory','getStatistics',
       'getTrendingTopics','comparePlatforms','findOriginalSource','getRecentPosts','getCollectorFreshness','getRelatedPosts',
       'search_library','read_article','show_article')

def infer_filters(question,filters=None,now=None):
    result=dict(filters or {}); now=now or datetime.now(timezone.utc); q=question.casefold()
    if 'негатив' in q and not result.get('sentiment'): result['sentiment']='negative'
    for label,platform in (('telegram','telegram'),('телеграм','telegram'),('facebook','facebook'),('фейсбук','facebook'),
                           ('instagram','instagram'),('youtube','youtube'),('tiktok','tiktok'),('reddit','reddit'),('threads','threads'),('gdelt','gdelt')):
        if label in q and not result.get('platforms'): result['platforms']=[platform]
    if not result.get('from'):
        hours=re.search(r'(?:останні|останніх|за)\s+(\d{1,3})\s*год',q)
        local=now.astimezone(ZoneInfo('Europe/Kyiv')); start=None; end=now
        if hours: start=now-timedelta(hours=min(744,int(hours[1])))
        elif 'минул' in q and 'доб' in q or '24 год' in q: start=now-timedelta(days=1)
        elif 'сьогодні' in q: start=local.replace(hour=0,minute=0,second=0,microsecond=0)
        elif 'вчора' in q:
            end=local.replace(hour=0,minute=0,second=0,microsecond=0);start=end-timedelta(days=1)
        elif 'тиж' in q: start=now-timedelta(days=7)
        elif 'місяц' in q: start=now-timedelta(days=30)
        if start: result.update({'from':start.isoformat(),'to':end.isoformat()})
    return result

class Tools:
    def __init__(self,index,principal): self.index,self.principal=index,principal;self.seen=set()
    def call(self,name,args=None):
        args=args or {}; index=self.index;p=self.principal;f=args.get('filters') or {};q=str(args.get('query') or '')[:2000]
        if name not in NAMES: raise ValueError('unknown_tool')
        if name in ('searchPosts','searchComments','search_library','getRecentPosts'):
            result=index.search(q if name!='getRecentPosts' else '',p,f,'comment' if name=='searchComments' else 'post',min(40,max(1,int(args.get('limit',12)))))
            self.seen.update(r['id'] for r in result['results']);return result
        if name in ('read_article','show_article','getPostById'):
            identifier=str(args.get('id',''))
            if name in ('read_article','show_article') and identifier not in self.seen: return {'status':'unseen_id'}
            value=index.read(identifier,p,f)
            if value: self.seen.add(identifier)
            return {'status':'found','record':value} if value else {'status':'not_found'}
        if name in ('getStatistics','comparePlatforms'): return index.statistics(p,f,q)
        if name=='getSourceHistory':
            if not args.get('sourceId'): return {'status':'source_required'}
            f={**f,'source_id':str(args['sourceId'])}
            posts=index.search(q,p,f,limit=40);self.seen.update(r['id'] for r in posts['results'])
            return {'statistics':index.statistics(p,f,q),'posts':posts,
                    'history_scope':'stored_publications; historical package versions are not indexed'}
        if name=='getCollectorFreshness':
            where,values=index.scope(p,kind='post')
            rows=index.db.execute('SELECT d.source,d.meta FROM rag_documents d WHERE '+where,values)
            from index import timestamp
            import json,time
            sources={}
            for r in rows:
                meta=json.loads(r['meta']);at=timestamp(meta.get('observed_at'))
                if at: sources[r['source']]=max(sources.get(r['source'],0),at)
            return {'sources':[{'source_id':s,'last_observed_at':datetime.fromtimestamp(t,timezone.utc).isoformat(),'age_seconds':max(0,time.time()-t)} for s,t in sorted(sources.items())],
                    'meaning':'last archived observation, not proof of a successful empty collector poll','index':index.health()}
        if name=='getTrendingTopics':
            where,values=index.scope(p,f,'post')
            rows=index.db.execute('''SELECT t.term,COUNT(DISTINCT t.doc_id) AS mentions FROM rag_terms t
                JOIN rag_documents d ON d.id=t.doc_id WHERE '''+where+' GROUP BY t.term ORDER BY mentions DESC,t.term LIMIT 30',values)
            return {'topics':[dict(r) for r in rows],'method':'term_document_frequency','scope':'entire_matching_index'}
        item=index.read(str(args.get('postId','')),p)
        if not item: return {'status':'not_found'}
        if name=='findOriginalSource':
            where,values=index.scope(p,f,kind='post')
            rows=index.db.execute('SELECT d.* FROM rag_documents d WHERE '+where+' AND d.content_hash=? ORDER BY published ASC,id',(*values,item['content_hash']))
            records=[index.result(r) for r in rows]
            dated=[r for r in records if r.get('published_at')]
            return {'status':'found' if dated else 'insufficient_data','earliest_in_argus':dated[0] if dated else None,
                    'reposts':records,'is_verified_original':False,'explanation':'Найраніша збережена публікація з однаковим текстом не доводить авторство.'}
        result=index.search(' '.join(query_terms(item['text'])[:12]),p,f,limit=20)
        self.seen.update(r['id'] for r in result['results']);return result
