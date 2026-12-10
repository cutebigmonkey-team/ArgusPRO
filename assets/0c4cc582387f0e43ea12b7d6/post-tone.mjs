// General tone of the post, separate from TypeSafe's DSNS-specific question.
// The model and evaluation are documented in ops/post-tone.md.
import {params,packed} from './post-tone-weights.mjs';

const labels=['negative','neutral','positive'];
const cache=new WeakMap();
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
  const sample=text.slice(0,1024).normalize('NFC').toLowerCase()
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

function toneForRow(row){
  const title=typeof row.title==='string'?row.title.trim():'';
  const body=typeof row.text==='string' && row.text?row.text:typeof row.content==='string'?row.content:'';
  const prior=cache.get(row);
  if(prior && prior.title===title && prior.body===body)return prior.tone;
  const text=title && !body.startsWith(title)?title+' '+body:body;
  const tone=estimatePostTone(text);
  cache.set(row,{title,body,tone});
  return tone;
}

export function summarizePostTone(posts,originalById){
  const totals={positive:0,neutral:0,negative:0,unclassified:0};
  for(const post of posts){
    const original=originalById.get(post.id);
    const tone=original && toneForRow(original);
    totals[tone||'unclassified']++;
  }
  return totals;
}
