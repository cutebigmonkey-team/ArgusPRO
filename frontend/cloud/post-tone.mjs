import {projectedRow} from './analytics-view.mjs';
// General tone of the post, separate from TypeSafe's DSNS-specific question.
// The model and evaluation are documented in ops/post-tone.md.
import {params,packed} from './post-tone-weights.mjs';

const labels=['negative','neutral','positive'];
const cache=new WeakMap();
const sampleSize=1024;
let weights,offsets;

function loadWeights(){
  const bytes=Uint8Array.from(atob(packed),ch=>ch.charCodeAt(0));
  weights=new DataView(bytes.buffer);
  offsets=new Map();
  for(let i=0;i<bytes.length;i+=8)offsets.set(weights.getUint32(i,true),i+4);
}

function key(token){
  let h=2166136261;
  for(let i=0;i<token.length;i++)h=Math.imul(h^token.charCodeAt(i),16777619);
  return h>>>0;
}

export function estimatePostTone(text){
  if(typeof text!=='string' || !text)return null;
  const sample=text.slice(0,sampleSize).normalize('NFC').toLowerCase()
    .replace(/https?:\/\/\S+|www\.\S+|@[\w]+/g,' ');
  const tokens=sample.match(/[а-яіїєґё]+|[!?]{1,3}/g);
  if(!tokens || tokens.length<3)return null;
  if(!weights)loadWeights();
  const seen=new Set(), scores=[0,0,0];
  let norm=0,words=0;
  function add(token){
    const i=offsets.get(key(token));
    if(i===undefined || seen.has(i))return;
    seen.add(i);
    const idf=weights.getUint8(i);
    norm+=idf*idf;
    for(let j=0;j<3;j++)scores[j]+=idf*weights.getInt8(i+1+j);
  }
  for(const word of tokens){
    if(word[0]!=='?' && word[0]!=='!')words++;
    add('='+word);
    if(word.length>4)add('#'+word.slice(0,4));
    if(word.length>6)add('#'+word.slice(0,6));
    if(word.length>=4)add('$'+word.slice(-3));
  }
  if(words<3 || seen.size<3)return null;
  const scale=params.scale/Math.sqrt(norm);
  const prob=scores.map((n,i)=>Math.exp(n*scale+params.bias[i]));
  const best=Math.max(...prob);
  return best/(prob[0]+prob[1]+prob[2])>=0.75?labels[prob.indexOf(best)]:null;
}

// Only retry rejected documents, on the publisher's own text. Don't let
// channel prompts, links or a truncated copy of the body stand in for a post.
const prompt=/^[^\p{L}]*?(?:детальніше|подробнее|читайте|підписуй(?:те)?с[ья]|підпишіться|подпишитесь|подписывайтесь|надіслати новину|дякуємо за увагу|спасибо за внимание)/iu;
const clipped=/(?:…|\.{3})$/u;
function excerpt(value){
  return value.replace(/https?:\/\/\S+|www\.\S+/gi,' ')
    .split(/\n+|(?<=[!?]|\p{L}{3}\.)\s+(?=[«“\p{Lu}\d])/u)
    .map(s=>s.trim()).filter(s=>s&&!clipped.test(s)&&!prompt.test(s));
}

// Discard partial tokens at window starts, including URL fragments.
function windowText(value,start){
  const sample=value.slice(start-1,start+sampleSize).replace(/^\S*\s*/u,'');
  return excerpt(sample).join(' ');
}

// At most five samples per field. Check both ends for conflicting signals.
function* fragments(value){
  const parts=excerpt(value.slice(0,sampleSize*2));
  yield parts.join(' ');
  if(parts.length>1)yield parts[0];
  if(value.length>sampleSize){
    if(parts.length>1)yield parts.slice(1).join(' ');
    if(value.length>2*sampleSize)yield windowText(value,sampleSize);
    yield windowText(value,value.length-sampleSize);
  }else if(parts.length>1){
    if(parts.length>2){
      yield parts.slice(1,-1).join(' ');
      yield parts.slice(0,-1).join(' ');
    }
    yield parts.at(-1);
  }
}

function* candidates(title,text,content){
  if(!text&&!content){
    if(title)yield* fragments(title);
    return;
  }
  if(title&&!clipped.test(title))yield excerpt(title.slice(0,sampleSize)).join(' ');
  for(const value of new Set([text,content])){
    if(!value)continue;
    // Some feeds repeat the headline in the body without punctuation.
    const repeated=title&&value!==title&&value.startsWith(title)&&/\s/u.test(value[title.length]);
    yield* fragments(repeated?value.slice(title.length):value);
  }
}

function supplementalTone(primary,title,text,content){
  const seen=new Set([primary.slice(0,sampleSize).trim()]);
  let tone=null;
  for(const part of candidates(title,text,content)){
    const sample=part.slice(0,sampleSize).trim();
    if(!sample||seen.has(sample))continue;
    seen.add(sample);
    const next=estimatePostTone(sample);
    if(next&&tone&&tone!==next)return null;
    tone=next||tone;
  }
  return tone;
}

export function toneForRow(row){
  const title=typeof row.title==='string'?row.title.trim():'';
  const text=typeof row.text==='string'?row.text:'';
  const content=typeof row.content==='string'?row.content:'';
  const prior=cache.get(row);
  if(prior && prior.title===title && prior.text===text && prior.content===content)return prior;
  const body=text||content;
  const primary=title&&!body.startsWith(title)?title+' '+body:body;
  const direct=estimatePostTone(primary);
  const tone=direct||supplementalTone(primary,title,text,content);
  const result={title,text,content,tone,supplemental:!!tone&&!direct};
  cache.set(row,result);
  return result;
}

// Precompute both feeds without blocking the first paint. An interrupted run
// leaves only ordinary per-row cache entries, never a partial aggregate.
const warming=new WeakMap();
async function warmRows(rows,active){
  let i=0;
  while(i<rows.length && active()){
    const idle=await new Promise(resolve=>{
      if(typeof requestIdleCallback==='function')requestIdleCallback(resolve,{timeout:250});
      else setTimeout(resolve,0);
    });
    if(!active())return;
    const end=performance.now()+6, limit=Math.min(rows.length,i+128);
    // Always make progress even on a timed-out callback with no idle budget.
    do {
      const row=rows[i++];
      if(row && !row.sample)toneForRow(row);
    } while(i<limit && performance.now()<end && (!idle || idle.didTimeout || idle.timeRemaining()>1));
  }
}
export function warmPostTone(rows,{active=()=>true}={}){
  if(!rows?.length || !active())return Promise.resolve();
  const prior=warming.get(rows);
  if(prior?.active())return prior.pending;
  const job={active};
  warming.set(rows,job);
  job.pending=warmRows(rows,()=>warming.get(rows)===job && active()).finally(()=>{
    if(warming.get(rows)===job)warming.delete(rows);
  });
  return job.pending;
}

const emptyTone=()=>({positive:0,neutral:0,negative:0,unclassified:0});

export function summarizePostTone(posts,originalById,byDay){
  const totals=emptyTone();
  let supplemental=0;
  for(const post of posts){
    const original=originalById.get(post.id);
    const result=original && (projectedRow(original)??toneForRow(original));
    const tone=result?.tone||'unclassified';
    totals[tone]++;
    // Reports only need totals. In analytics, an undated post still counts
    // in the distribution without being assigned to its discovery date.
    const day=byDay?.get(post.publicationDay);
    if(day)day[tone]++;
    if(result?.supplemental)supplemental++;
  }
  // A subset of the three classified counts, never additional posts.
  if(supplemental)totals.supplemental=supplemental;
  return totals;
}

export function analyticsPostTone(posts,originalById,postsByDay){
  const postToneByDay=postsByDay.map(({date})=>({date,...emptyTone()}));
  const byDay=new Map(postToneByDay.map(day=>[day.date,day]));
  const postTone=summarizePostTone(posts,originalById,byDay);
  return {postTone,postToneByDay};
}
