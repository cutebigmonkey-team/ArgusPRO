"""Resolve only broadcaster-linked YouTube identities; no invented video IDs."""
import concurrent.futures,datetime,json,re,urllib.parse,urllib.request
from pathlib import Path
from probe_sources import get,ROOT
def resolve(pair):
 row,audit=pair
 candidates=[]
 for url in audit.get('youtube',[]):
  path=urllib.parse.urlsplit(url).path.rstrip('/')
  if any(path=='/'+s or path.startswith('/'+s+'/') for s in ('watch','embed','playlist','live','s')):continue
  if path:candidates.append(url)
 # Avoid accidentally selecting an unrelated sister channel linked in the footer.
 if row['id']=='bbc':candidates=[]
 if row['id']=='cnbc':candidates=[]
 if row['id']=='nbc':candidates=[u for u in candidates if u.lower().endswith('/nbcnews')]
 preferred=[u for u in candidates if row['candidateHandle'] and row['candidateHandle'].lower() in u.lower()]
 url=next(iter(preferred or candidates),'')
 result={'id':row['id'],'linkedUrl':url,'evidenceUrl':row['officialUrl'],'checkedAt':datetime.datetime.now(datetime.timezone.utc).isoformat()}
 if not url:return {**result,'result':'NO_LINKED_CHANNEL'}
 try:
  _,final,text=get(url)
  patterns=[r'"externalId"\s*:\s*"(UC[\w-]{22})"',r'<meta[^>]+itemprop="channelId"[^>]+content="(UC[\w-]{22})"',r'"channelMetadataRenderer"\s*:\s*\{[^}]*?"externalId"\s*:\s*"(UC[\w-]{22})"',r'<link[^>]+rel="canonical"[^>]+href="https://www.youtube.com/channel/(UC[\w-]{22})"']
  channel=next((m.group(1) for pattern in patterns if (m:=re.search(pattern,text))),'')
  if not channel:
   match=re.fullmatch(r'/channel/(UC[\w-]{22})',urllib.parse.urlsplit(url).path)
   if match:channel=match.group(1)
  result.update(result='IDENTITY_VERIFIED' if channel else 'IDENTITY_UNRESOLVED',channelId=channel,finalUrl=final)
 except Exception as e:result.update(result='CHECK_FAILED',error=type(e).__name__)
 return result
if __name__=='__main__':
 catalog=json.loads((ROOT/'frontend/cloud/tv-catalog.json').read_text(encoding='utf-8'))
 audits={r['id']:r for r in json.loads((ROOT/'docs/tv-source-audit.json').read_text(encoding='utf-8'))}
 with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:results=list(pool.map(resolve,[(r,audits[r['id']]) for r in catalog['channels']]))
 (ROOT/'docs/tv-youtube-audit.json').write_text(json.dumps(results,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
 for row in catalog['channels']:
  record=next(r for r in results if r['id']==row['id']);row['checkedAt']=record['checkedAt']
  if record.get('channelId'):
   row['sources']=[dict(id=row['id']+'-youtube',type='youtube',channelId=record['channelId'],permission='official-embed',evidenceUrl=row['officialUrl'],identityUrl=record['linkedUrl'])]
   row['reason']='Офіційний YouTube-канал підтверджено; LIVE перевіряється під час відтворення'
  else:row['reason']='Дозволений вбудований LIVE не підтверджено; доступна офіційна сторінка'
 (ROOT/'frontend/cloud/tv-catalog.json').write_text(json.dumps(catalog,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
 print(json.dumps({'verified_identities':sum(bool(r.get('channelId')) for r in results),'total':len(results)}))
