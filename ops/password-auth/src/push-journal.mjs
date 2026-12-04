import {validPushPostId} from './push-store.mjs';

const PAGE_MAX=4*1024*1024, REPLAY_MAX=32, BYTES_MAX=24*1024*1024;
const FILE=/^[A-Za-z0-9_-]{10,200}$/, SHA=/^[a-f0-9]{64}$/;
const fail=code=>{throw new Error(code);};
const descriptor=p=>p===null||(
  p&&typeof p.id==='string'&&FILE.test(p.id)&&typeof p.sha==='string'&&SHA.test(p.sha)&&
  Number.isSafeInteger(p.first)&&p.first>0&&Number.isSafeInteger(p.last)&&p.last>=p.first
);
export function journalCursor(d) {
  if(!descriptor(d))fail('push_journal_descriptor');
  return d===null?'':JSON.stringify([d.id,d.sha,d.first,d.last]);
}
const digest=async bytes=>Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',bytes)),x=>x.toString(16).padStart(2,'0')).join('');

function asTime(value) {
  if(typeof value!=='string'||!/T.*(?:Z|[+-]\d\d:\d\d)$/.test(value))return NaN;
  return Math.floor(Date.parse(value)/1000);
}

// readHead and readPage come from a private archive binding. The receipt
// resolver must use independent, durable writer evidence tied to this
// package and page SHA, not first-insert IDs or browser data as provenance.
// Unknown provenance stops replay; known legacy/history is explicitly ignored.
export async function stageArchivePush({readHead,readPage,readReceipt,store,clock=()=>Math.floor(Date.now()/1000)}) {
  const current=await store.cursor();
  const head=await readHead();
  const headKey=journalCursor(head);
  if(current===null){
    if(head){
      const raw=await readPage(head.id,PAGE_MAX,head);
      if(!(raw instanceof Uint8Array)||raw.length>PAGE_MAX||await digest(raw)!==head.sha)fail('push_journal_checksum');
    }
    await store.baseline(headKey);
    return {status:'baselined',pages:0};
  }
  if(current===headKey)return {status:'unchanged',pages:0};
  const pages=[];
  const now=clock();
  let size=0, cursor=head;
  while(journalCursor(cursor)!==current){
    if(!cursor||pages.length>=REPLAY_MAX)fail('push_journal_checkpoint_gap');
    const raw=await readPage(cursor.id,PAGE_MAX,cursor);
    if(!(raw instanceof Uint8Array)||raw.length>PAGE_MAX||(size+=raw.length)>BYTES_MAX||
      await digest(raw)!==cursor.sha)fail('push_journal_checksum');
    const page=JSON.parse(new TextDecoder('utf-8',{fatal:true}).decode(raw));
    if(!descriptor(page?.previous)||(page.previous?.last??0)!==cursor.first-1||
       !Array.isArray(page.items)||page.items.length!==cursor.last-cursor.first+1||
       !Array.isArray(page.new_keys)||page.new_keys.length>100000||
       typeof page.package_id!=='string'||!page.package_id||page.package_id.length>300||
       page.items.some(row=>typeof row?.id!=='string'||!row.id||row.id.length>512))
      fail('push_journal_page');
    const receipt=await readReceipt({packageId:page.package_id,sha:cursor.sha,page});
    if(!receipt||receipt.packageId!==page.package_id||receipt.sha!==cursor.sha||
       !['live','history','sample','pre_activation'].includes(receipt.kind))fail('push_journal_provenance');
    const events=[];
    if(receipt.kind==='live'){
      const verifiedAt=receipt.verifiedAt;
      if(!Number.isSafeInteger(verifiedAt)||verifiedAt>now||verifiedAt<0)fail('push_journal_provenance');
      if(!Array.isArray(receipt.liveIds)||receipt.liveIds.length>page.items.length||
          receipt.liveIds.some(id=>!validPushPostId(id)))fail('push_journal_provenance');
      const first=new Set(page.new_keys), live=new Set(receipt.liveIds);
      if(verifiedAt>=now-600){
        for(const row of page.items){
          if(row.sample!==false||!validPushPostId(row.id)||!first.has(row.id)||!live.has(row.id))continue;
          const published=asTime(row.published_at);
          // Exact, recent source publication time only. Never turn old
          // imports or discovery/verification timestamps into fresh posts.
          if(!(published>=verifiedAt-600&&published<=verifiedAt))continue;
          events.push({id:row.id,verifiedAt});
        }
      }
    }
    pages.push({before:journalCursor(page.previous),after:journalCursor(cursor),events});
    cursor=page.previous;
  }
  // Validate the entire bounded path before persisting the first page.
  for(const page of pages.reverse()){
    if(!await store.stagePage(page,now))return {status:'concurrent',pages:0};
  }
  return {status:'staged',pages:pages.length};
}
