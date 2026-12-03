"""Read-only official-site audit. Does not treat HTTP 200 as playing LIVE.
No video segments, credentials, challenge bypasses or IPTV lists are used.
"""
import concurrent.futures, datetime, html, json, re, urllib.request, urllib.error, urllib.parse, urllib.robotparser
from pathlib import Path
ROOT=Path(__file__).resolve().parents[2]
UA='ARGUS-TV-source-audit/1.0'
def get(url):
 req=urllib.request.Request(url,headers={'User-Agent':UA})
 with urllib.request.urlopen(req,timeout=18) as r:
  return r.status,r.geturl(),r.read(2_000_000).decode('utf-8','replace')
def probe(row):
 url=row['officialUrl']; result={'id':row['id'],'url':url,'checkedAt':datetime.datetime.now(datetime.timezone.utc).isoformat()}
 try:
  robot_url=urllib.parse.urljoin(url,'/robots.txt')
  try:
   _,_,robots=get(robot_url); rp=urllib.robotparser.RobotFileParser(); rp.parse(robots.splitlines())
   if not rp.can_fetch(UA,url): return {**result,'result':'ROBOTS_DENIED'}
  except urllib.error.HTTPError as e:
   if e.code not in (404,410): return {**result,'result':'ROBOTS_UNAVAILABLE','http':e.code}
  status,final,body=get(url)
  text=html.unescape(body).replace('\\/','/')
  result.update(result='PAGE_OK',http=status,finalUrl=final,
   youtube=sorted(set(re.findall(r'https?://(?:www\.)?(?:youtube\.com|youtu\.be)/[^\s<>"\x27\\]+',text)))[:40],
   channelIds=sorted(set(re.findall(r'UC[\w-]{22}',text)))[:20],
   manifests=sorted(set(re.findall(r'https?://[^\s<>"\x27\\]+\.(?:m3u8|mpd)(?:\?[^\s<>"\x27\\]*)?',text)))[:12])
 except urllib.error.HTTPError as e: result.update(result='HTTP_ERROR',http=e.code)
 except Exception as e: result.update(result='CHECK_FAILED',error=type(e).__name__)
 return result
if __name__=='__main__':
 rows=json.loads((ROOT/'frontend/cloud/tv-catalog.json').read_text(encoding='utf-8'))['channels']
 with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool: results=list(pool.map(probe,rows))
 target=ROOT/'docs/tv-source-audit.json';target.parent.mkdir(exist_ok=True)
 target.write_text(json.dumps(results,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
 print(json.dumps({'channels':len(results),'results':{s:sum(r['result']==s for r in results) for s in set(r['result'] for r in results)}},ensure_ascii=False))
