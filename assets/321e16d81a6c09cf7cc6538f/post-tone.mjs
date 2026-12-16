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

function predict(text){
  if(typeof text!=='string' || !text)return null;
  const sample=clean(text.slice(0,sampleSize).normalize('NFC').toLowerCase());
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
  return {tone:labels[prob.indexOf(best)],strong:best/(prob[0]+prob[1]+prob[2])>=0.75};
}

// Keep the high-confidence estimator used to validate the original model.
// The best class below the threshold is separately identified in summaries.
export function estimatePostTone(text){
  const prediction=predict(text);
  return prediction?.strong?prediction.tone:null;
}

// Very short captions, emoji and non-Cyrillic posts may not activate the
// model vocabulary. Score observable language only, as a preliminary result.
const positiveCue=/^(?:дяку\p{L}*|спасиб\p{L}*|вдяч\p{L}*|благодар\p{L}*|чудов\p{L}*|прекрасн\p{L}*|перемог[аиу]|врятовано|успіх|успех|радість|радость|молодці|браво|супер|ура|добре|хорошо|great|excellent|good|happy|thanks?|thank|wonderful|love|amazing|saved|success|danke|dziękuję|merci|gracias|[❤💚💙💛👍🙏👏😍😊🥰🎉])$/u;
const negativeCue=/^(?:жах\p{L}*|ужас\p{L}*|ганьба|позор|погано|плохо|трагеді\p{L}*|трагеди\p{L}*|пожеж(?:а|і|у|ею|ами|ах)?|пожар(?:ы|а|е|ов)?|заги(?:б|ну)\p{L}*|погиб\p{L}*|смерть|лихо|біда|беда|горе|співчут\p{L}*|соболезн\p{L}*|поранен\p{L}*|постраждал\p{L}*|tragedy|tragic|terrible|bad|sad|awful|horrible|hurt|loss|killed|dead|deaths?|injured|disaster|hate|angry|failed|[😭😢💔😡👎😞😱])$/u;
const readable=/[\p{L}\p{Extended_Pictographic}]/u;
const clean=value=>value.replace(/https?:\/\/\S+|www\.\S+|@[\p{L}\d_]+/giu,' ').trim();
// A status update denying casualties or reporting containment is factual.
// Require the whole caption to consist of those clauses, so that another
// sentence reporting casualties, opinion or grief cannot be cancelled.
const casualty=String.raw`(?:загиблих|постраждалих|поранених|травмованих|жертв|погибших|пострадавших|раненых)`;
const group=casualty+'(?:(?:, | (?:та|й|і|и) )'+casualty+'){0,3}';
const noLoss=new RegExp('^(?:(?:без|немає|нема|нет|не було) '+group+'|'+group+
  ' (?:немає|нема|нет|не було|відсутні|не виявлено)|(?:ніхто |никто )?не (?:загинув|загинула|загинули|постраждав|постраждала|постраждали|погиб|погибли|пострадал))$','iu');
const contained=/^(?:(?:пожежу|займання|вогонь) (?:ліквідовано|локалізовано|загасили|ліквідували|локалізували)|пожар (?:ликвидирован|локализован|потушен))$/iu;
function incidentStatus(value){
  if(value.length>250)return null;
  const line=clean(value).toLowerCase().replace(/\s+/gu,' ').replace(/[.!]+$/u,'').trim();
  if(!line || /[?]/u.test(line))return null;
  const parts=line.split(/[.;!]+\s*/u).flatMap(clause=>noLoss.test(clause)?[clause]:clause.split(/,\s*/u));
  return parts.every(part=>noLoss.test(part)||contained.test(part))?'neutral':null;
}
function shortTone(value){
  const units=value.toLowerCase().match(/\p{L}+|\p{Extended_Pictographic}/gu);
  if(!units)return null;
  let balance=0,negated=false;
  for(const unit of units){
    const delta=positiveCue.test(unit)?1:negativeCue.test(unit)?-1:0;
    balance+=negated?-delta:delta;
    negated=/^(?:не|ні|not|no|never)$/u.test(unit);
  }
  return balance>0?'positive':balance<0?'negative':'neutral';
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

const string=value=>typeof value==='string'?value:'';
export function toneForRow(row){
  const title=string(row.title).trim(),preview=string(row.text);
  const full=string(row.full_text);
  const text=full.length>preview.length && full.startsWith(preview)?full:preview;
  const content=string(row.content);
  const caption=string(row.caption).trim(),description=string(row.description).trim(),transcript=string(row.transcript).trim();
  const prior=cache.get(row);
  if(prior && prior.title===title && prior.text===text && prior.content===content && prior.caption===caption && prior.description===description && prior.transcript===transcript)return prior;
  const body=text||content||caption||description||transcript;
  const primary=title&&!body.startsWith(title)?title+' '+body:body;
  const status=incidentStatus(primary);
  const prediction=status?null:predict(primary);
  const direct=prediction?.strong?prediction.tone:null;
  let tone=status||direct||supplementalTone(primary,title,text,content);
  const supplemental=!!tone&&!direct&&!status;
  let estimated=!!status;
  if(!tone){
    // Prefer the class for the whole post over cherry-picked conflicting fragments.
    tone=prediction?.tone;
    if(!tone){
      for(const raw of new Set([primary,content,caption,description,transcript])){
        if(!raw)continue;
        const value=clean(raw);
        const start=value.search(readable);
        if(start<0)continue;
        const visible=value.slice(start,start+sampleSize);
        tone=incidentStatus(visible)??predict(visible)?.tone??shortTone(visible);
        if(tone)break;
      }
    }
    estimated=!!tone;
  }
  const result={title,text,content,caption,description,transcript,tone:tone||null,supplemental,estimated};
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
    const end=performance.now()+6, limit=Math.min(rows.length,i+1024);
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
  let supplemental=0,estimated=0;
  for(const post of posts){
    const original=originalById.get(post.id);
    // A projection deliberately omits full text. Use only its certified
    // result until the original archive replaces the initial summary.
    const result=original && (projectedRow(original)??toneForRow(original));
    const tone=result?.tone||'unclassified';
    totals[tone]++;
    // Reports only need totals. In analytics, an undated post still counts
    // in the distribution without being assigned to its discovery date.
    const day=byDay?.get(post.publicationDay);
    if(day)day[tone]++;
    if(result?.estimated)estimated++;
    else if(result?.supplemental)supplemental++;
  }
  // A subset of the three classified counts, never additional posts.
  if(supplemental)totals.supplemental=supplemental;
  if(estimated)totals.estimated=estimated;
  return totals;
}

export function analyticsPostTone(posts,originalById,postsByDay){
  const postToneByDay=postsByDay.map(({date})=>({date,...emptyTone()}));
  const byDay=new Map(postToneByDay.map(day=>[day.date,day]));
  const postTone=summarizePostTone(posts,originalById,byDay);
  return {postTone,postToneByDay};
}
