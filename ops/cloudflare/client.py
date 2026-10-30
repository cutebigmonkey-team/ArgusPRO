"""Bounded, authenticated prototype importer. Never executes feed HTML or follows redirects."""
import argparse
import collections
import datetime as dt
import json
import os
from pathlib import Path
import re
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

HERE = Path(__file__).resolve().parent
ATOM = '{http://www.w3.org/2005/Atom}'
YT = '{http://www.youtube.com/xml/schemas/2015}'
MEDIA = '{http://search.yahoo.com/mrss/}'
ID = re.compile(r'^\d{8}-\d{2}-sheet-[a-f0-9]{24}$')

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args): return None

def request(path, data=None):
    base = os.environ.get('ARGUS_CF_URL', '').rstrip('/')
    parsed = urllib.parse.urlsplit(base)
    if parsed.scheme != 'https' or parsed.username or parsed.password or parsed.query or parsed.fragment or parsed.path:
        raise ValueError('ARGUS_CF_URL must be an HTTPS origin')
    token = os.environ.get('ARGUS_CF_TOKEN', '')
    if len(token) < 32: raise ValueError('ARGUS_CF_TOKEN missing or too short')
    req = urllib.request.Request(base+path, data=json.dumps(data).encode() if data is not None else None,
        headers={'Authorization':'Bearer '+token, 'Content-Type':'application/json', 'User-Agent':'ArgusPRO-prototype-importer'})
    with urllib.request.build_opener(NoRedirect()).open(req, timeout=60) as response:
        raw=response.read(4*1024*1024+1)
    if len(raw)>4*1024*1024: raise ValueError('Oversized response')
    return json.loads(raw)

def configured_sources():
    raw=(HERE/'src/sources.mjs').read_text(encoding='utf-8')
    return {s['id']:s for s in json.loads(raw.split('export const SOURCES = ',1)[1].rstrip().removesuffix(';'))}

def posts_from_row(row, source):
    if row['status'] != 'fetched': return []
    body=row.get('body')
    if not isinstance(body,str) or len(body.encode())>128*1024: raise ValueError('Invalid feed body')
    if re.search(r'<!\s*(DOCTYPE|ENTITY)',body,re.I): raise ValueError('XML entities are forbidden')
    root=ET.fromstring(body)
    if root.tag != ATOM+'feed': raise ValueError('Expected Atom feed')
    expected=urllib.parse.parse_qs(urllib.parse.urlsplit(source['feed_url']).query)['channel_id'][0]
    # YouTube Atom currently omits the UC prefix in yt:channelId; accept both
    # representations, while still requiring the exact configured channel.
    if root.findtext(YT+'channelId') not in (expected, expected[2:]): raise ValueError('Feed channel does not match catalog source')
    posts=[]
    for entry in root.findall(ATOM+'entry')[:5]:
        video=entry.findtext(YT+'videoId','')
        if not re.fullmatch(r'[A-Za-z0-9_-]{11}',video): continue
        title=entry.findtext(ATOM+'title','')
        description=entry.findtext(MEDIA+'group/'+MEDIA+'description','')
        posts.append({'canonical_key':'youtube:'+video,'platform':'youtube',
            'post_url':'https://www.youtube.com/watch?v='+video,'text':(title+'\n\n'+description).strip()[:100000],
            'published_at':entry.findtext(ATOM+'published'),'observed_at':row['observed_at'],
            'source_id':source['id'],'source_name':source['name'],'source_url':source['url'],
            'media':[], 'tool':'cloudflare-workflows-atom', 'capture_mode':'public_feed_metadata',
            'text_may_be_truncated':True})
    return posts

def process(payload):
    if payload.get('schema')!='argus-cloudflare-probe-v1': raise ValueError('Invalid response schema')
    sources=configured_sources(); rows=payload.get('results')
    if not isinstance(rows,list) or len(rows)>20: raise ValueError('Invalid batch size')
    records=[]; posts=[]; ids=[]
    for row in rows:
        if not ID.fullmatch(row.get('id','')) or row.get('source_id') not in sources: raise ValueError('Unknown run/source')
        hour=dt.datetime.fromisoformat(row['hour'].replace('Z','+00:00'))
        expected=hour.strftime('%Y%m%d-%H')+'-'+row['source_id']
        if expected != row['id'] or row['id'] in ids: raise ValueError('Mismatched/duplicate run')
        ids.append(row['id'])
        record={k:row.get(k) for k in ('id','source_id','hour','status','http_status','wall_ms','bytes','observed_at')}
        record['parse_status']='not_applicable'
        if row['status']=='fetched':
            try:
                found=posts_from_row(row,sources[row['source_id']]);posts.extend(found)
                record['parse_status']='parsed' if found else 'empty_feed';record['posts']=len(found)
            except (ValueError,ET.ParseError): record['parse_status']='invalid_feed';record['posts']=0
        records.append(record)
    return records,posts,ids

def collect(directory):
    directory.mkdir(parents=True,exist_ok=True)
    records=[];posts=[];ids=[];cursor='';raw_feeds=[]
    for _ in range(24):
        payload=request('/results'+('?after='+urllib.parse.quote(cursor) if cursor else ''))
        batch_records,batch_posts,batch_ids=process(payload)
        raw_feeds.extend({'id':row['id'],'source_id':row['source_id'],'body':row['body']} for row in payload['results'] if row.get('body'))
        if any(identity in ids for identity in batch_ids): raise ValueError('Repeated pagination results')
        records.extend(batch_records);posts.extend(batch_posts);ids.extend(batch_ids)
        if len(batch_ids)<20:break
        cursor=batch_ids[-1]
    (directory/'report.json').write_text(json.dumps({'sources':records,'statuses':dict(collections.Counter(r['status'] for r in records)),
        'parse_statuses':dict(collections.Counter(r['parse_status'] for r in records)), 'posts':len(posts)},ensure_ascii=False,indent=2),encoding='utf-8')
    (directory/'posts.jsonl').write_text(''.join(json.dumps(p,ensure_ascii=False)+'\n' for p in posts),encoding='utf-8')
    (directory/'raw-feeds.jsonl').write_text(''.join(json.dumps(p,ensure_ascii=False)+'\n' for p in raw_feeds),encoding='utf-8')
    (directory/'ack.json').write_text(json.dumps({'ids':ids}),encoding='utf-8')
    (directory/'metrics.json').write_text(json.dumps(request('/metrics'),indent=2),encoding='utf-8')
    print(json.dumps({'received_runs':len(records),'parsed_posts':len(posts),'statuses':dict(collections.Counter(r['status'] for r in records))}))
    summary=os.environ.get('GITHUB_STEP_SUMMARY')
    if summary:
        with open(summary,'a',encoding='utf-8') as f:
            f.write(f'### Cloudflare prototype\n\nReceived runs: {len(records)}. Parsed feed entries: {len(posts)}.\n\n')
            f.write('CPU and billed step usage are reported separately from fetch wall time. See artifact metrics and analytics.\n')

def main():
    parser=argparse.ArgumentParser();parser.add_argument('action',choices=('collect','ack','run','health'));parser.add_argument('--output',default='collection/cloudflare-prototype');args=parser.parse_args()
    directory=Path(args.output)
    if args.action=='collect':collect(directory)
    elif args.action=='ack':
        payload=json.loads((directory/'ack.json').read_text())
        for offset in range(0,len(payload['ids']),20):
            print(json.dumps(request('/ack',{'ids':payload['ids'][offset:offset+20]})))
    elif args.action=='run':print(json.dumps(request('/run',{})))
    else:print(json.dumps(request('/health')))

if __name__=='__main__':main()
