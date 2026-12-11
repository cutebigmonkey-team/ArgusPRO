// Authenticated, read-only projection. Never promote excerpts to the archive.
// Trust the two row digests only on objects decoded from the publisher's file.
import {fileId} from './catalog.mjs';
import {parseJson} from './json-parse.mjs';
const format='argus-analytics-view-v1', multi='argus-analytics-view-v2';
const MiB=1024*1024, partLimit=10*MiB;
const known=new WeakMap(), verifiedParts=new WeakMap(), empty=Object.freeze([]);
const estimates=Object.freeze({p:'positive',n:'negative',z:'neutral'});
export const projectedRow=row=>known.get(row);
const sha=v=>typeof v==='string'&&/^[a-f0-9]{64}$/.test(v);
const stamp=v=>typeof v==='string'&&Number.isFinite(Date.parse(v));
const valid=ok=>{if(!ok)throw new Error('Не вдалося перевірити зведені дані аналітики.');};
const reference=ref=>fileId(ref?.id)&&sha(ref.sha256);

export function validateViewPointer(p){
  valid(p?.tone_revision===undefined || (p?.format===multi&&p.tone_revision===2));
  valid([format,multi].includes(p?.format) && [0,1].includes(p.slot) &&
    Number.isSafeInteger(p.rows)&&p.rows>0&&p.rows<=500000 && sha(p.base_sha256) &&
    Number.isSafeInteger(p.live_sequence)&&p.live_sequence>=0 &&
    (p.live_sequence===0?p.live_sha256===null:sha(p.live_sha256)) &&
    stamp(p.generated_at)&&Date.parse(p.generated_at)<=Date.now()+300000);
  if(p.overview!=null)valid(reference(p.overview));
  if(p.format===format){valid(reference(p));return;}
  valid(Array.isArray(p.parts)&&p.parts.length>0&&p.parts.length<=48);
  const files=new Set();
  let rows=0;
  for(const part of p.parts){
    valid(reference(part)&&[0,1].includes(part.slot)&&Number.isSafeInteger(part.rows)&&
      part.rows>0&&part.rows<=25000&&!files.has(part.id)&&part.id!==p.overview?.id);
    files.add(part.id);
    rows+=part.rows;
  }
  valid(rows===p.rows);
}

async function inflate(bytes,limit,reserve=()=>{}){
  const reader=new Blob([bytes]).stream().pipeThrough(new DecompressionStream('gzip')).getReader();
  const decoder=new TextDecoder('utf-8',{fatal:true});
  let total=0, text='';
  try {
    while(true){
      const {value,done}=await reader.read();
      if(done)break;
      total+=value.byteLength;
      valid(total<=limit);
      reserve(value.byteLength);
      text+=decoder.decode(value,{stream:true});
    }
    text+=decoder.decode();
  }finally{await reader.cancel().catch(()=>{});}
  return {data:await parseJson(text),plain:total};
}

function readRow(r,partitioned,estimate='-'){
  valid(Array.isArray(r)&&r.length===(partitioned?21:20));
  const [id,platform,origin,source_id,source_name,source_url,region,category,published_at,observed_at,
    identity_aliases,views,likes,comments,url,text,full,stable,tone,supplemental,discovered_at='']=r;
  valid([id,platform,origin,source_id,source_name,source_url,region,category,published_at,observed_at,url,text,discovered_at]
    .every(s=>typeof s==='string')&&id.trim()&&platform.trim()&&
    Array.isArray(identity_aliases)&&identity_aliases.every(s=>typeof s==='string')&&
    [views,likes,comments].every(n=>n===null||Number.isSafeInteger(n)&&n>=0)&&sha(full)&&sha(stable)&&
    [null,'neutral','negative','positive'].includes(tone)&&typeof supplemental==='boolean'&&(!supplemental||tone));
  const row=Object.freeze({id,platform,origin,source_id,source_name,source_url,region,category,published_at,observed_at,
    discovered_at,identity_aliases:identity_aliases.length?Object.freeze(identity_aliases):empty,views,likes,comments,url,text,files:empty});
  const estimated=estimate!=='-';
  valid(!estimated || (tone===null && Object.hasOwn(estimates,estimate)));
  known.set(row,Object.freeze({full,stable,tone:estimated?estimates[estimate]:tone,supplemental,estimated}));
  return row;
}

function snapshot(p,items){
  const ids=new Set();
  for(const row of items){
    valid(!ids.has(row.id));
    ids.add(row.id);
  }
  return {items,packages:[],projection:true,toneRevision:p.tone_revision,snapshot_sha256:p.base_sha256,liveSequence:p.live_sequence,
    live_sha256:p.live_sha256,updated_at:p.generated_at};
}

export async function decodeAnalyticsView(p,bytes,checksum){
  validateViewPointer(p);
  valid(p.format===format&&bytes.byteLength<=20*MiB && await checksum(bytes)===p.sha256);
  const {data}=await inflate(bytes,96*MiB);
  valid(['format','base_sha256','live_sequence','live_sha256','generated_at'].every(k=>p[k]===data?.[k]) &&
    Array.isArray(data.rows)&&data.rows.length===p.rows);
  return snapshot(p,data.rows.map(row=>readRow(row,false)));
}

// Match SQLite BINARY order, including IDs containing supplementary characters.
function descending(a,b){
  if(a===b)return 0;
  if(!/[\uD800-\uDFFF]/.test(a)&&!/[\uD800-\uDFFF]/.test(b))return a>b?-1:1;
  for(let i=0;i<Math.min(a.length,b.length);){
    const x=a.codePointAt(i),y=b.codePointAt(i);
    if(x!==y)return y-x;
    i+=x>65535?2:1;
  }
  return b.length-a.length;
}

export async function decodeAnalyticsParts(p,readPart,checksum,previous=null,active=()=>{}){
  validateViewPointer(p);
  valid(p.format===multi);
  active();
  const cache=verifiedParts.get(previous?.items), parts=new Map(), pending=[];
  let wire=0, plain=0;
  const reserveWire=n=>{wire+=n;valid(wire<=128*MiB);};
  const reservePlain=n=>{plain+=n;valid(plain<=384*MiB);};
  // Cached parts consume the same aggregate budget as freshly decoded parts.
  for(const ref of p.parts){
    const prior=cache?.get(ref.id);
    if(prior?.sha256===ref.sha256&&previous.toneRevision===p.tone_revision){
      valid(prior.items.length===ref.rows);
      reserveWire(prior.wire);
      reservePlain(prior.plain);
      parts.set(ref.id,prior);
    }else pending.push(ref);
  }
  async function load(ref){
    active();
    const bytes=await readPart(ref.id,partLimit);
    active();
    valid(bytes.byteLength>0&&bytes.byteLength<=partLimit);
    reserveWire(bytes.byteLength);
    valid(await checksum(bytes)===ref.sha256);
    active();
    const {data,plain}=await inflate(bytes,32*MiB,reservePlain);
    active();
    valid(data?.format==='argus-analytics-part-v2'&&Array.isArray(data.rows)&&data.rows.length===ref.rows);
    // One optional label per checked wire row. Interpret before sorting.
    const codes=data.estimates;
    valid(p.tone_revision===2
      ? typeof codes==='string' && codes.length===ref.rows && !/[^pzn-]/.test(codes)
      : codes===undefined);
    const items=data.rows.map((row,i)=>readRow(row,true,codes?.[i]));
    parts.set(ref.id,{sha256:ref.sha256,items,plain,wire:bytes.byteLength});
  }
  for(let i=0;i<pending.length;i+=3){
    // Finish outstanding reads on failure. A denial takes priority over a bad part.
    const results=await Promise.allSettled(pending.slice(i,i+3).map(load));
    const errors=results.filter(r=>r.status==='rejected');
    if(errors.length)throw (errors.find(r=>[401,403].includes(r.reason?.status))||errors[0]).reason;
  }
  active();
  const items=[];
  for(const ref of p.parts)for(const row of parts.get(ref.id).items)items.push(row);
  valid(items.length===p.rows);
  items.sort((a,b)=>descending(a.discovered_at,b.discovered_at)||descending(a.id,b.id));
  const result=snapshot(p,items);
  // Hold the cache only for the lifetime of this validated snapshot.
  verifiedParts.set(items,parts);
  return result;
}
