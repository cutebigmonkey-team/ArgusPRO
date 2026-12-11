// Authenticated, read-only projection. Never promote excerpts to the archive.
// Trust the two row digests only on objects decoded from the publisher's file.
import {fileId} from './catalog.mjs';
import {parseJson} from './json-parse.mjs';
const format='argus-analytics-view-v1';
const known=new WeakMap();
export const projectedRow=row=>known.get(row);
const sha=v=>typeof v==='string'&&/^[a-f0-9]{64}$/.test(v);
const stamp=v=>typeof v==='string'&&Number.isFinite(Date.parse(v));
const valid=(ok)=>{if(!ok)throw new Error('Не вдалося перевірити зведені дані аналітики.');};

export function validateViewPointer(p){
  valid(p?.format===format && [0,1].includes(p.slot) && fileId(p.id) && sha(p.sha256) &&
    Number.isSafeInteger(p.rows)&&p.rows>0&&p.rows<=500000 && sha(p.base_sha256) &&
    Number.isSafeInteger(p.live_sequence)&&p.live_sequence>=0 &&
    (p.live_sequence===0?p.live_sha256===null:sha(p.live_sha256)) &&
    stamp(p.generated_at)&&Date.parse(p.generated_at)<=Date.now()+300000);
}

export async function decodeAnalyticsView(p,bytes,checksum){
  validateViewPointer(p);
  valid(bytes.byteLength<=20*1024*1024 && await checksum(bytes)===p.sha256);
  const reader=new Blob([bytes]).stream().pipeThrough(new DecompressionStream('gzip')).getReader();
  const decoder=new TextDecoder('utf-8',{fatal:true});
  let total=0, text='';
  try {
    while(true){
      const {value,done}=await reader.read();
      if(done)break;
      total+=value.byteLength;
      valid(total<=96*1024*1024);
      text+=decoder.decode(value,{stream:true});
    }
    text+=decoder.decode();
  }finally{await reader.cancel().catch(()=>{});}
  const data=await parseJson(text);
  valid(['format','base_sha256','live_sequence','live_sha256','generated_at'].every(k=>p[k]===data?.[k]) &&
    Array.isArray(data.rows)&&data.rows.length===p.rows);
  const ids=new Set(), items=[];
  for(const r of data.rows){
    valid(Array.isArray(r)&&r.length===20);
    const [id,platform,origin,source_id,source_name,source_url,region,category,published_at,observed_at,
      identity_aliases,views,likes,comments,url,text,full,stable,tone,supplemental]=r;
    valid([id,platform,origin,source_id,source_name,source_url,region,category,published_at,observed_at,url,text]
      .every(s=>typeof s==='string')&&id.trim()&&platform.trim()&&!ids.has(id)&&
      Array.isArray(identity_aliases)&&identity_aliases.every(s=>typeof s==='string')&&
      [views,likes,comments].every(n=>n===null||Number.isSafeInteger(n)&&n>=0)&&sha(full)&&sha(stable)&&
      [null,'neutral','negative','positive'].includes(tone)&&typeof supplemental==='boolean'&&(!supplemental||tone));
    ids.add(id);
    const row=Object.freeze({id,platform,origin,source_id,source_name,source_url,region,category,published_at,observed_at,
      identity_aliases:Object.freeze(identity_aliases),views,likes,comments,url,text,files:[]});
    known.set(row,{full,stable,tone,supplemental});
    items.push(row);
  }
  return {items,packages:[],projection:true,snapshot_sha256:p.base_sha256,liveSequence:p.live_sequence,
    live_sha256:p.live_sha256,updated_at:p.generated_at};
}
