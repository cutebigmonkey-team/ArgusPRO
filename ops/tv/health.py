"""Bounded YouTube Data API monitor. No media proxy, recorder, or browser scraping.
One optional search per run, <=80/day in the persistent state. Cached video IDs
are checked in batches first. Never retain a completed video as the live source.
"""
import datetime,json,os,urllib.request,urllib.parse,urllib.error
from zoneinfo import ZoneInfo

def utcnow():return datetime.datetime.now(datetime.timezone.utc)
def youtube_status(item,channel_id):
 if not item:return ('OFFLINE','LIVE-сесію не знайдено')
 if item.get('snippet',{}).get('channelId')!=channel_id:return ('UNKNOWN','Невідповідність офіційного каналу')
 details=item.get('liveStreamingDetails',{})
 if details.get('actualEndTime') or item.get('snippet',{}).get('liveBroadcastContent')!='live' or not details.get('actualStartTime'):
  return ('OFFLINE','Ефір завершено або ще не почався')
 if item.get('status',{}).get('embeddable') is not True:return ('RESTRICTED','Мовник заборонив вбудовування')
 return ('LIVE','YouTube Data API підтверджує активний ефір; доступність у вашому регіоні перевіряє плеєр')

class YouTubeAPI:
 def __init__(self,key):self.key=key
 def __call__(self,method,**params):
  query=urllib.parse.urlencode({**params,'key':self.key})
  with urllib.request.urlopen('https://www.googleapis.com/youtube/v3/'+method+'?'+query,timeout=15) as r:
   data=r.read(2_000_001)
   if len(data)>2_000_000:raise ValueError('YouTube response too large')
   return json.loads(data)

def monitor(catalog,state,api=None,now=None,reserve=None):
 now=now or utcnow();stamp=now.isoformat()
 # YouTube resets quota at Pacific midnight, not UTC.
 day=now.astimezone(ZoneInfo('America/Los_Angeles')).date().isoformat()
 state=dict(state or {})
 if state.get('quotaDay')!=day:state.update(quotaDay=day,searches=0,units=0)
 cached=dict(state.get('videos',{}));rows=[];sources=[]
 for c in catalog['channels']:
  s=next((s for s in c['sources'] if s['type']=='youtube'),None)
  if s:sources.append((c,s))
  else:rows.append(dict(id=c['id'],status='UNKNOWN',reason='Вбудоване джерело не підтверджено',checkedAt=stamp))
 if not api:
  for c,s in sources:rows.append(dict(id=c['id'],channelId=s['channelId'],status='UNKNOWN',reason='YOUTUBE_API_KEY не налаштовано; LIVE перевіряється в браузері',checkedAt=stamp))
  return {'format':'argus-tv-health-v1','checkedAt':stamp,'channels':rows},state
 def charge(cost):
  if state['units']+cost>9000:raise RuntimeError('Local daily API budget exhausted')
  state['units']+=cost
  # Reserve quota durably BEFORE a request, including failed requests.
  if reserve:reserve(state)
 items={}
 ids=list(dict.fromkeys(cached.get(c['id'],'') for c,s in sources));ids=[i for i in ids if i]
 for offset in range(0,len(ids),50):
  charge(1)
  for item in api('videos',part='snippet,status,liveStreamingDetails',id=','.join(ids[offset:offset+50])).get('items',[]):items[item['id']]=item
 missing=[(c,s) for c,s in sources if youtube_status(items.get(cached.get(c['id'])),s['channelId'])[0]!='LIVE']
 last_search=state.setdefault('lastSearch',{})
 if missing and state['searches']<80:
  c,s=min(missing,key=lambda pair:last_search.get(pair[0]['id'],''))
  state['searches']+=1;last_search[c['id']]=stamp;charge(100)
  found=api('search',part='snippet',channelId=s['channelId'],eventType='live',type='video',videoEmbeddable='true',maxResults=5).get('items',[])
  candidate_ids=[x['id']['videoId'] for x in found if x.get('id',{}).get('videoId')]
  if candidate_ids:
   charge(1)
   for item in api('videos',part='snippet,status,liveStreamingDetails',id=','.join(candidate_ids)).get('items',[]):
    if youtube_status(item,s['channelId'])[0]=='LIVE':cached[c['id']]=item['id'];items[item['id']]=item;break
 for c,s in sources:
  video_id=cached.get(c['id']);item=items.get(video_id);status,reason=youtube_status(item,s['channelId'])
  # A channel not yet searched is unknown, never proven offline.
  if not video_id and c['id'] not in last_search:status,reason='UNKNOWN','Очікує перевірки в межах квоти YouTube'
  row=dict(id=c['id'],channelId=s['channelId'],status=status,reason=reason,checkedAt=stamp)
  if status=='LIVE':row.update(videoId=video_id,lastSuccess=stamp)
  else:cached.pop(c['id'],None)
  rows.append(row)
 state['videos']=cached
 state['history']=(state.get('history',[])+[dict(id=r['id'],status=r['status'],checkedAt=stamp) for r in rows])[-2000:]
 return {'format':'argus-tv-health-v1','checkedAt':stamp,'channels':rows},state

class DriveStore:
 """Reuse ARGUS's existing OAuth secret and folder, touching TV files only."""
 def __init__(self,info,folder):
  if not all(info.get(k) for k in ('client_id','client_secret','refresh_token')):raise ValueError('Configure existing ARGUS_DRIVE_OAUTH')
  if not folder or not all(c.isalnum() or c in '_-' for c in folder):raise ValueError('Invalid Drive folder')
  self.folder=folder
  data=urllib.parse.urlencode({k:info[k] for k in ('client_id','client_secret','refresh_token')}|{'grant_type':'refresh_token'}).encode()
  with urllib.request.urlopen(urllib.request.Request('https://oauth2.googleapis.com/token',data=data),timeout=20) as r:self.token=json.load(r)['access_token']
 def request(self,path,method='GET',data=None,upload=False):
  base='https://www.googleapis.com/'+('upload/drive/v3/' if upload else 'drive/v3/')
  request=urllib.request.Request(base+path,data=json.dumps(data,ensure_ascii=False).encode() if data is not None else None,method=method,
   headers={'Authorization':'Bearer '+self.token,'Content-Type':'application/json'})
  with urllib.request.urlopen(request,timeout=30) as r:
   raw=r.read(3_000_001)
   if len(raw)>3_000_000:raise ValueError('TV metadata limit exceeded')
   return json.loads(raw) if raw else None
 def find(self,name):
  if name not in ('tv-catalog.json','tv-health.json','tv-monitor-state.json','tv-intelligence.json'):raise ValueError('TV filename not permitted')
  q=urllib.parse.urlencode({'q':f"'{self.folder}' in parents and trashed=false and name='{name}'",'fields':'files(id),nextPageToken','pageSize':2})
  files=self.request('files?'+q)
  if len(files.get('files',[]))>1 or files.get('nextPageToken'):raise ValueError('Duplicate TV file')
  return next(iter(files.get('files',[])),{}).get('id')
 def read(self,name):
  id=self.find(name);return self.request('files/'+id+'?alt=media') if id else None
 def write(self,name,value):
  id=self.find(name)
  if not id:id=self.request('files?fields=id','POST',{'name':name,'mimeType':'application/json','parents':[self.folder]})['id']
  self.request('files/'+id+'?uploadType=media','PATCH',value,upload=True)
  if self.request('files/'+id+'?alt=media')!=value:raise RuntimeError('TV write readback mismatch')

def main():
 from pathlib import Path
 root=Path(__file__).resolve().parents[2]
 catalog=json.loads((root/'frontend/cloud/tv-catalog.json').read_text(encoding='utf-8'))
 import argparse
 parser=argparse.ArgumentParser();parser.add_argument('--publish',action='store_true');args=parser.parse_args()
 store=DriveStore(json.loads(os.environ.get('ARGUS_DRIVE_OAUTH','{}')),os.environ.get('ARGUS_DRIVE_FOLDER_ID')) if args.publish else None
 state=store.read('tv-monitor-state.json') if store else {}
 key=os.environ.get('YOUTUBE_API_KEY')
 # An ad-hoc local check never consumes search quota without durable accounting.
 result,state=monitor(catalog,state,YouTubeAPI(key) if key and store else None,reserve=(lambda s:store.write('tv-monitor-state.json',s)) if store else None)
 if store:
  store.write('tv-monitor-state.json',state);store.write('tv-catalog.json',catalog);store.write('tv-health.json',result)
 else:(root/'docs/tv-health-dry-run.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
 print(json.dumps({'channels':len(result['channels']),'published':bool(store),'apiConfigured':bool(key),'statuses':{s:sum(r['status']==s for r in result['channels']) for s in ('LIVE','OFFLINE','RESTRICTED','UNKNOWN')}}))
if __name__=='__main__':
 try:main()
 except Exception as e:
  # urllib errors may contain URLs with API keys: never print exception text.
  print('TV health failed: '+type(e).__name__);raise SystemExit(1)
