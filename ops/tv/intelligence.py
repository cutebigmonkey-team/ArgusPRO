"""Rights-gated, bounded transcript processing. No full-stream recording.

Embed permission is NOT processing permission. A grant must explicitly name the
channel, modality, expiration and rights evidence. Supply authorized short text
segments or <=30 second audio clips from the publisher's permitted integration.
"""
import datetime,hashlib,json,re,unicodedata
from pathlib import Path

DEFAULT_TOPICS=('Україн','ДСНС','надзвичайн','пожеж','рятуваль','міжнародн','Ukraine','emergency','rescue')
def normalize(text):return ' '.join(re.findall(r'\w+',unicodedata.normalize('NFKC',text).casefold()))
def authorize(channel,grant,mode,now=None):
 now=now or datetime.datetime.now(datetime.timezone.utc)
 if not grant or grant.get('channelId')!=channel['id'] or mode not in grant.get('modes',[]):raise PermissionError('No processing grant')
 if not grant.get('evidenceUrl','').startswith('https://'):raise PermissionError('No rights evidence')
 expires=datetime.datetime.fromisoformat(grant['expiresAt'].replace('Z','+00:00'))
 if expires.tzinfo is None or expires<=now:raise PermissionError('Processing grant expired')
 if channel.get('processingAllowed') is not True:raise PermissionError('Channel processing disabled')

def transcript(channel,grant,text,timestamp,*,offset=0,language='uk',translator=None,topics=DEFAULT_TOPICS):
 authorize(channel,grant,'captions')
 if not isinstance(text,str) or not 1<=len(text)<=4000:raise ValueError('Text segment must be 1..4000 characters')
 instant=datetime.datetime.fromisoformat(timestamp.replace('Z','+00:00'))
 if instant.tzinfo is None or not 0<=offset<=86400:raise ValueError('Timestamp or offset invalid')
 translated=translator(text,language,'uk') if language!='uk' and translator else None
 if translated is not None and (not isinstance(translated,str) or len(translated)>8000):raise ValueError('Invalid translation')
 content=translated or text
 matches=[topic for topic in topics if normalize(topic) in normalize(content)]
 normalized=normalize(content)
 # Five-minute clusters merge exact normalized coverage across channels, retaining attribution.
 bucket=int(instant.timestamp())//300
 cluster=hashlib.sha256(f'{bucket}:{normalized}'.encode()).hexdigest()
 id=hashlib.sha256(f'{channel["id"]}:{timestamp}:{offset}:{text}'.encode()).hexdigest()
 return dict(id=id,clusterId=cluster,channelId=channel['id'],sourceUrl=channel['officialUrl'],timestamp=timestamp,
   offsetSeconds=offset,text=text,translationUk=translated,language=language,topics=matches,
   rightsEvidence=grant['evidenceUrl'],translationStatus='translated' if translated else 'original')

def merge_segments(previous,segments,limit=500):
 by_id={r['id']:r for r in previous}
 for row in segments:by_id[row['id']]=row
 groups={}
 for row in sorted(by_id.values(),key=lambda r:r['timestamp'],reverse=True):
  key=row['clusterId']
  if key not in groups:groups[key]={**row,'attributions':list(row.get('attributions',[]))}
  attribution={'channelId':row['channelId'],'sourceUrl':row['sourceUrl'],'timestamp':row['timestamp']}
  if attribution not in groups[key]['attributions']:groups[key]['attributions'].append(attribution)
 return list(groups.values())[:limit]

def transcribe_clip(channel,grant,audio_path,duration_seconds,model):
 authorize(channel,grant,'audio')
 if not 0<duration_seconds<=30:raise ValueError('Only authorized clips up to 30 seconds')
 path=Path(audio_path)
 if path.stat().st_size>10*1024*1024:raise ValueError('Audio clip exceeds 10 MiB')
 # A Whisper-compatible model is injected by the cloud worker. No full feed is
 # opened here; no audio is copied to Drive or attached to analytical records.
 segments,info=model.transcribe(str(path),vad_filter=True)
 if getattr(info,'duration',duration_seconds)>30:raise ValueError('Actual audio duration exceeds grant window')
 result=[]
 for segment in segments:
  if segment.end>30:raise ValueError('Audio segment exceeds 30-second window')
  result.append({'start':segment.start,'end':segment.end,'text':segment.text,'language':info.language})
 return result

def analytics_records(rows):
 """Existing ARGUS post-shaped records; idempotent IDs and real source links."""
 return [dict(id='tv-'+r['id'],source_id='tv-'+r['channelId'],platform='tv',origin='general',
   text=r.get('translationUk') or r['text'],published_at=r['timestamp'],url=r['sourceUrl'],
   tv_cluster_id=r['clusterId'],tv_attributions=r.get('attributions',[]),tv_topics=r['topics']) for r in rows if r['topics']]

def process_batch(catalog,grants,batch,previous=(),translator=None):
 channels={c['id']:c for c in catalog['channels']};rows=[]
 if len(batch)>100:raise ValueError('Batch exceeds 100 permitted segments')
 for segment in batch:
  channel=channels[segment['channelId']]
  rows.append(transcript(channel,grants.get(channel['id']),segment['text'],segment['timestamp'],
    offset=segment.get('offsetSeconds',0),language=segment.get('language','uk'),translator=translator))
 merged=merge_segments(previous,rows)
 return {'format':'argus-tv-intelligence-v1','items':merged},analytics_records(merged)
