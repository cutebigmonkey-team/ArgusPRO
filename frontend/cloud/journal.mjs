import {fileId,validateSnapshot} from './catalog.mjs';
const valid = ref => ref && fileId(ref.id) && /^[a-f0-9]{64}$/.test(ref.sha) &&
  Number.isSafeInteger(ref.first) && Number.isSafeInteger(ref.last) && ref.first>0 && ref.last>=ref.first;
const same = (left,right) => (left?.sha??null)===(right?.sha??null) && (left?.last??0)===(right?.last??0);

// Advance only after complete verification; compacted checkpoints release overlays.
export function createJournal() {
  let last=0,digest=null,overlay=new Map(),previousBase,result,latestUpdated;
  return async function read(base,head,load) {
    const checkpoint=base.live_checkpoint;
    if(checkpoint && !valid(checkpoint)) throw new Error('Невірний checkpoint LIVE.');
    let floor=last,floorDigest=digest,nextOverlay=overlay;
    if(checkpoint && checkpoint.last>=last) {
      if(checkpoint.last===last && digest && checkpoint.sha!==digest) throw new Error('Checkpoint LIVE змінився.');
      floor=checkpoint.last;floorDigest=checkpoint.sha;
      if(checkpoint.last>last || overlay.size) nextOverlay=new Map();
    }
    if(head && !valid(head)) throw new Error('Невірний журнал LIVE.');
    if(!head && floor) throw new Error('Відсутній журнал LIVE.');
    if(head && (head.last<floor || (head.last===floor && head.sha!==floorDigest))) throw new Error('Розрив журналу LIVE.');
    let updated=latestUpdated||base.updated_at;
    if(head && head.last>floor) {
      let cursor=head,expected=head.last,count=0,bytes=0;
      const incoming=new Map();
      while(expected>floor) {
        if(++count>512 || !valid(cursor) || cursor.last!==expected || cursor.first<=floor) throw new Error('Неповний журнал LIVE.');
        const page=await load(cursor);
        validateSnapshot({items:page.items,packages:[]},false);
        if(page.items.length!==cursor.last-cursor.first+1 || page.items.some(p=>typeof p.id!=='string'||!p.id)) throw new Error('Неповна сторінка LIVE.');
        bytes+=JSON.stringify(page.items).length;
        if(bytes>32*1024*1024) throw new Error('Забагато змін LIVE. Оновіть сторінку після ущільнення архіву.');
        if(count===1) updated=page.updated_at||base.updated_at;
        for(const row of page.items) if(!incoming.has(row.id)) incoming.set(row.id,row);
        expected=cursor.first-1;cursor=page.previous;
      }
      if(!same(cursor,{sha:floorDigest,last:floor})) throw new Error('Журнал LIVE змінився.');
      nextOverlay=new Map(nextOverlay);
      for(const [id,row] of incoming) nextOverlay.set(id,row);
    }
    const changed=base!==previousBase || nextOverlay!==overlay || (head?.last??0)!==last;
    if(!changed && result) return result;
    if(!nextOverlay.size) {
      last=head?.last??0;digest=head?.sha??null;overlay=nextOverlay;previousBase=base;
      latestUpdated=base.updated_at;result=base;return base;
    }
    const items=new Map(base.items.map(p=>[p.id,p])),aliases=new Map();
    for(const p of base.items) for(const k of [p.id,...(p.identity_aliases||[])]) aliases.set(k,p.id);
    for(const row of nextOverlay.values()) {
      const keys=[row.id,...(row.identity_aliases||[])];
      const id=keys.map(k=>aliases.get(k)).find(Boolean)||row.id,old=items.get(id);
      const merged=!old || Date.parse(row.observed_at)>=Date.parse(old.observed_at)?{...old,...row,id}:{...row,...old,id};
      if(old?.files?.length) merged.files=old.files;
      if(old?.discovered_at && Date.parse(old.discovered_at)<Date.parse(merged.discovered_at)) merged.discovered_at=old.discovered_at;
      if(old?.text && (!merged.text || (old.text_may_be_truncated===false && row.text_may_be_truncated===true))) merged.text=old.text;
      items.set(id,merged);for(const k of keys) aliases.set(k,id);
    }
    last=head?.last??0;digest=head?.sha??null;overlay=nextOverlay;previousBase=base;latestUpdated=updated;
    result=overlay.size?{...base,items:[...items.values()],liveSequence:last,live_sha256:digest,updated_at:updated}:base;
    return result;
  };
}
