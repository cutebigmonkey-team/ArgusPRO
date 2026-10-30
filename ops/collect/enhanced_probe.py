"""Measure 20 catalog websites; artifacts only, no archive write or credentials."""
import asyncio
import collections
import importlib.metadata
import json
import os
from pathlib import Path
import time
from enhanced import collect,config
from run import error_code


async def main():
    if os.environ.get('GITHUB_ACTIONS')!='true' or os.environ.get('RUNNER_ENVIRONMENT')!='github-hosted':
        raise RuntimeError('Probe requires GitHub-hosted Actions')
    root=Path('collection/enhanced-probe');root.mkdir(parents=True,exist_ok=True)
    sources=json.loads(Path(__file__).with_name('sources.json').read_text(encoding='utf-8'))['sources']
    selected=[s for s in sources if s['platform']=='rss' and s.get('enabled',True)][:20]
    if len(selected)!=20:raise ValueError('expected_twenty_catalog_sources')
    settings=config();results=[];posts={};gate=asyncio.Semaphore(2);started=time.monotonic()
    async def one(source):
        async with gate:
            start=time.monotonic()
            engine=settings['source_engines'].get(source['id'],settings['default_engine'])
            try:items,diagnostic=await collect(source,5,settings)
            except Exception as error:items=[];diagnostic={'tool':engine,'status':error_code(error),'posts':0}
            results.append({'source_id':source['id'],'url':source['url'],**diagnostic,
                'seconds':round(time.monotonic()-start,2),'text_characters':sum(len(p['text']) for p in items),
                'markdown_posts':sum(bool(p.get('markdown')) for p in items)})
            for item in items:posts[item['canonical_key']]=item
            print(json.dumps(results[-1]),flush=True)
    await asyncio.gather(*(one(s) for s in selected))
    from rsshub_adapter import channel,collect as rsshub_collect
    gateway_source=next((s for s in sources if s.get('enabled',True) and channel(s)),None)
    gateway={'status':'no_supported_catalog_channel'}
    if gateway_source:
        try:
            gateway_posts=await asyncio.wait_for(asyncio.to_thread(rsshub_collect,gateway_source,5,settings['rsshub_base']),timeout=20)
            gateway={'status':'ok' if gateway_posts else 'no_verified_posts','posts':len(gateway_posts)}
        except Exception as error:gateway={'status':error_code(error),'posts':0}
        gateway['source_id']=gateway_source['id']
    report={'schema':'argus-enhanced-probe-v1','sources':results,'unique_posts':len(posts),
        'rsshub_probe':gateway,
        'seconds':round(time.monotonic()-started,2),'statuses':dict(collections.Counter(r['status'] for r in results)),
        'versions':{p:importlib.metadata.version(p) for p in ('trafilatura','crawlee','crawl4ai','Scrapy')}}
    (root/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    (root/'posts.jsonl').write_text(''.join(json.dumps(p,ensure_ascii=False)+'\n' for p in posts.values()),encoding='utf-8')
    if any(r['status'] in ('crawler_worker_failed','collection_failed','crawler_handler_failed')
           or 'crawler_handler_failed' in r.get('errors',[]) for r in results):
        raise RuntimeError('Crawler integration failure; inspect report')


if __name__=='__main__':asyncio.run(main())
