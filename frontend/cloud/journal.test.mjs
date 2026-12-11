import assert from 'node:assert/strict';
import test from 'node:test';
import {createJournal,readRecentJournalPreview,createRecentFeedRetry,mergeLiveFeedRows,
  readLiveFeedWindow,retainText,startupPlatformRows,officialSocialRows} from './journal.mjs';
import {createWorkspaceData} from './workspace-data.mjs';

test('verified compaction skips old pages and resumes deltas without duplicate rows',async()=>{
  const ref=n=>({first:n,last:n,id:'file000000'+n,sha:String(n).padStart(64,'0')});
  const post=id=>({id,text:id,platform:'rss',files:[],origin:'general',published_at:'2026-11-05T10:00:00Z',observed_at:'2026-11-05T10:00:00Z'});
  const read=createJournal(),base={items:[post('a'),post('b')],packages:[],live_checkpoint:ref(2)};
  assert.equal(await read(base,ref(2),()=>assert.fail('old page fetched')),base);
  const result=await read(base,ref(3),async r=>{assert.equal(r.last,3);return {previous:ref(2),items:[post('c')],updated_at:'2026-11-05T11:00:00Z'};});
  assert.equal(result.items.length,3);
  assert.equal(result.updated_at,'2026-11-05T11:00:00Z');
  const compacted={...result,live_checkpoint:ref(3)};
  assert.equal((await createJournal()(compacted,ref(3),()=>assert.fail())).items.length,3);
});

test('a broken LIVE tail still returns the verified base instead of failing closed',async()=>{
  const ref=n=>({first:n,last:n,id:'file000000'+n,sha:String(n).padStart(64,'a')});
  const post=id=>({id,text:id,platform:'rss',files:[],origin:'general',published_at:'2026-11-05T10:00:00Z',observed_at:'2026-11-05T10:00:00Z'});
  const base={items:[post('a'),post('b')],packages:[],updated_at:'2026-11-05T10:00:00Z',live_checkpoint:ref(2)};
  const read=createJournal();
  const missing=await read(base,null,()=>assert.fail('tail must not be fetched'));
  assert.equal(missing.live_degraded,'missing_head');
  assert.deepEqual(missing.items.map(p=>p.id),['a','b']);
  const gap=await read(base,{...ref(2),sha:String(9).padStart(64,'b')},()=>assert.fail('gap must not be fetched'));
  assert.equal(gap.live_degraded,'gap');
  assert.equal(gap.items.length,2);
  const incomplete=await read(base,ref(4),async()=>({previous:null,items:[post('c')]}));
  assert.equal(incomplete.live_degraded,'incomplete');
  assert.deepEqual(incomplete.items.map(p=>p.id),['a','b']);
});

test('one progress lookup exposes the newest validated row before replay finishes',async()=>{
  const ref=n=>({first:n,last:n,id:'journalpage'+n,sha:String(n).padStart(64,'0')});
  const row=(id,text)=>({id,text,platform:'max',files:[]});
  const full=row('max:channel/one','а'.repeat(1000)+' завершення');
  const base={items:[],packages:[]}, read=createJournal();
  let lookup,partial;
  const progress=[];
  const result=await read(base,ref(3),r=>{
    if(r.last===3)return {items:[full],previous:ref(2)};
    assert.equal(lookup(full.id),full);
    assert.equal(lookup('missing'),undefined);
    assert.deepEqual(read.fallback(base,'pending').items,[]);
    if(r.last===2)return {items:[row(full.id,'older')],previous:ref(1)};
    return {items:[row('invalid','one'),row('extra','two')],previous:null};
  },(status,peek,preview)=>{
    partial??=preview;
    assert.equal(preview,partial);
    assert.equal(preview.last,3);
    assert.equal(preview.sha,ref(3).sha);
    assert.deepEqual([...preview.rows()],status.pages?[full]:[]);
    lookup??=peek;
    assert.equal(peek,lookup);
    progress.push([status.pages,peek(full.id)?.text]);
  });
  assert.deepEqual(progress,[[0,undefined],[1,full.text],[2,full.text]]);
  assert.equal(lookup('invalid'),undefined);
  assert.deepEqual([...partial.rows()],[full]);
  assert.equal(result.live_degraded,'incomplete_page');
  assert.deepEqual(result.items,[]);
});

test('archive and live merges retain the completeness flag of the selected text',async()=>{
  const head={first:1,last:1,id:'journalpage1',sha:'a'.repeat(64)};
  const full={id:'max:channel/one',platform:'max',files:[],text:'а'.repeat(1000)+' завершення',
    observed_at:'2026-12-11T09:00:00Z',text_may_be_truncated:false};
  for(const [text,truncated] of [[full.text.slice(0,1000),true],['',true],['edited',false]]){
    const row={...full,text,text_may_be_truncated:truncated,observed_at:'2026-12-11T10:00:00Z'};
    const result=await createJournal()({items:[full],packages:[]},head,()=>({items:[row],previous:null}));
    const live=mergeLiveFeedRows([full],null,{head,entries:[{row,sequence:1}]});
    for(const [merged] of [result.items,live]){
      assert.equal(merged.text,truncated?full.text:text);
      assert.equal(merged.text_may_be_truncated,false);
      assert.equal(merged.observed_at,row.observed_at);
    }
  }
});

test('a newer excerpt keeps its counters and finds the matching full text on an older verified page',async()=>{
  const now=Date.parse('2026-12-11T11:00:00Z');
  const ref=n=>n?Object.freeze({first:n,last:n,id:'journalpage'+n,sha:String(n).padStart(64,'0')}):null;
  const prefix='а'.repeat(1000);
  for(const flag of [false,null,undefined]){
    const full=Object.freeze({id:'channel/1',platform:'max',origin:'dsns',files:[],views:1,
      published_at:'2026-12-11T09:00:00Z',observed_at:'2026-12-11T09:30:00Z',
      text:prefix+'\nКінець допису',text_may_be_truncated:flag});
    const card=Object.freeze({...full,text:prefix+'…',text_may_be_truncated:true,views:42,observed_at:'2026-12-11T10:00:00Z'});
    const load=r=>({items:[r.last===1?full:card],previous:ref(r.last-1)});
    const base={items:[],packages:[]};
    const updates=[];
    const snapshot=await createJournal()(base,ref(2),load,(status,peek)=>updates.push(peek(card.id)));
    assert.equal(updates[1],card);
    const preview=await readRecentJournalPreview(ref(2),load,{now});
    const tail=await readLiveFeedWindow(ref(2),load);
    const oldTail=await readLiveFeedWindow(ref(1),load);
    Object.freeze(oldTail.entries[0]);
    const advanced=await readLiveFeedWindow(ref(2),load,oldTail);
    assert.equal(advanced.entries[0].sequence,2);
    assert.equal(advanced.entries.length,1);
    const lane=post=>new Map([['max',[post]]]);
    const read=createJournal();
    await read(base,ref(1),load);
    const refreshed=await read(base,ref(2),load);
    for(const result of [updates[2],snapshot.items[0],preview[0],tail.entries[0].row,advanced.entries[0].row,
      refreshed.items[0],mergeLiveFeedRows([card],ref(1),oldTail)[0],mergeLiveFeedRows([full],ref(1),tail)[0],
      startupPlatformRows([card],[full],'max')[0],officialSocialRows(lane(full),lane(card))[0]]){
      assert.deepEqual(result,{...card,text:full.text,text_may_be_truncated:flag});
    }
  }
});

test('a linked replay continuation supplies full text without re-reading the skipped page',async()=>{
  const ref=n=>n?{first:n,last:n,id:'journalpage'+n,sha:String(n).padStart(64,'0')}:null;
  const full={id:'one',platform:'telegram',files:[],text:'Перша частина і продовження',views:1};
  const card={...full,text:'Перша частина',text_may_be_truncated:true,views:7};
  const base={items:[],packages:[]},read=createJournal();
  await assert.rejects(read(base,ref(2),r=>{
    if(r.last===1)throw Object.assign(Error('offline'),{status:408});
    return {items:[full],previous:ref(1)};
  }),/offline/);
  let duringSkip;
  const result=await read(base,ref(3),r=>{
    assert.notEqual(r.last,2);
    return {items:[r.last===3?card:{...full,id:'other'}],previous:ref(r.last-1)};
  },(status,peek)=>{if(status.skipped)duringSkip=peek(card.id);});
  assert.equal(duringSkip.text,full.text);
  assert.equal(duringSkip.views,7);
  assert.equal(result.items.find(p=>p.id===card.id).text,full.text);
});

test('a partial body cannot recover text across unrelated records or from unverified captures',()=>{
  const full={id:'same',platform:'max',text:'Початок\nКінець',text_may_be_truncated:false};
  const card={...full,text:'Початок...',text_may_be_truncated:true};
  for(const change of [{id:'alias',identity_aliases:['same']},{platform:'x'},{sample:true},
    {capture_mode:'search_preview'},{processing_status:'metadata_only'},{text:'Змінений текст'}]){
    assert.equal(retainText(card,{...full,...change}),card);
    const changed={...card,...change};
    assert.equal(retainText(changed,full),changed);
  }
  assert.equal(retainText(card,{...full,text_may_be_truncated:true}),card);
  const shortened={...card,text:'Початок',text_may_be_truncated:false};
  assert.equal(retainText(shortened,full),shortened);
  const cleared={...shortened,text:''};
  assert.equal(retainText(cleared,full),cleared);
  const original={...full,text:'Початок',text_may_be_truncated:null};
  assert.equal(retainText(card,original),card);
  const head={first:1,last:1,id:'journalpage1',sha:'a'.repeat(64)};
  const noFlag={id:'same',platform:'max',text:'Оновлений повний допис'};
  const [fresh]=mergeLiveFeedRows([{...card,capture_mode:'search_preview',processing_status:'metadata_only'}],null,
    {head,entries:[{sequence:1,row:noFlag}]});
  assert.deepEqual(fresh,noFlag);
});

test('disconnect midway through catch-up, retry, duplicate and late publication',async()=>{
  const journal=createJournal(), pages=new Map();
  const ref=n=>({first:n,last:n,id:'file000000'+n,sha:String(n).padStart(64,'0')});
  const post=(id,date,origin)=>({id,text:id,platform:'rss',files:[],origin,published_at:date,observed_at:date});
  const one=post('a','2026-11-03T10:00:00Z','general'), two=post('b','2026-11-03T09:00:00Z','general'), three=post('c','2026-11-03T11:00:00Z','dsns');
  for(const [i,row] of [one,two,three].entries()) pages.set(i+1,{previous:i?ref(i):null,items:[row]});
  const base={items:[one],packages:[]}, load=async r=>pages.get(r.last);
  assert.equal((await journal(base,ref(1),load)).items.length,1);
  await assert.rejects(journal(base,ref(3),async r=>{if(r.last===2) throw Error('offline');return load(r);}));
  const snap=await journal(base,ref(3),load);
  assert.equal(snap.items.length,3);
  const api=createWorkspaceData(snap);
  assert.deepEqual(JSON.parse(api('/api/posts?origin=general')).body.posts.map(p=>p.id),['a','b']);
  assert.deepEqual(JSON.parse(api('/api/posts?origin=dsns')).body.posts.map(p=>p.id),['c']);
  assert.equal(await journal(base,ref(3),()=>assert.fail()),snap);
});

test('transient page errors resume only a verified suffix for the same base and head',async()=>{
  const ref=n=>({first:n,last:n,id:'journalpage'+n,sha:String(n).padStart(64,'0')});
  const row=(id,text)=>({id,text,platform:'rss',files:[]});
  const base={items:[row('base','old')],packages:[],live_checkpoint:ref(1)};
  const load=r=>({previous:ref(r.last-1),items:[row('repeated',String(r.last))],updated_at:'time'+r.last});
  for(const failure of [{status:408},{status:429},{status:503},{network:true}]){
    const read=createJournal();
    await assert.rejects(read(base,ref(4),r=>{
      if(r.last===2)throw Object.assign(Error('offline'),failure);
      return load(r);
    }),/offline/);
    assert.deepEqual(read.fallback(base,'interrupted').items,base.items);
    const requests=[],progress=[];
    const result=await read(base,ref(4),r=>{requests.push(r.last);return load(r);},p=>progress.push(p));
    assert.deepEqual(requests,[2]);
    assert.deepEqual(progress,[{verified:2,total:3,pages:2},{verified:3,total:3,pages:3}]);
    assert.equal(result.updated_at,'time4');
    assert.equal(result.items[1].text,'4');
    assert.equal(result.liveSequence,4);
  }
  for(const change of ['base','id','sha','first','last','checksum','denied','bad-link']){
    const read=createJournal(),head=ref(4);
    await assert.rejects(read(base,head,r=>{
      if(r.last===2)throw Object.assign(Error('read failed'),change==='checksum'?{code:'live_checksum'}:{status:change==='denied'?403:408});
      return load(r);
    }),/read failed/);
    if(change==='bad-link'){
      const bad=await read(base,head,r=>({...load(r),previous:{...ref(1),sha:'e'.repeat(64)}}));
      assert.equal(bad.live_degraded,'changed');
      assert.deepEqual(bad.items,base.items);
    }
    Object.assign(head,({id:{id:'newjournalpage4'},sha:{sha:'f'.repeat(64)},first:{first:3},last:{last:5}})[change]);
    const requests=[];
    await read(change==='base'?{...base}:base,head,r=>{requests.push(r.last);return load(r);});
    assert.equal(requests[0],head.last,change);
  }
});

test('both cold feeds exclude November imports and sort by actual publication time',async()=>{
  const now=Date.parse('2026-12-04T10:00:00Z');
  const ref=(first,last)=>({first,last,id:'drivefile000'+last,sha:String(last).padStart(64,'0')});
  const post=(id,date,origin='general',extra={})=>({id,origin,text:id,platform:'rss',files:[],published_at:date,observed_at:'2026-12-04T10:00:00Z',...extra});
  const r1=ref(1,2),r2=ref(3,6),r3=ref(7,10);
  const chain=new Map([
    [10,{items:[post('history','2026-11-05T12:00:00Z'),post('live-general','2026-12-04T09:30:00Z'),post('estimate','2026-12-04T09:55:00Z','dsns',{published_at_is_estimated:true}),post('sample','2026-12-04T09:58:00Z','general',{sample:true})],previous:r2}],
    [6,{items:[post('dsns-live','2026-12-04T09:42:00Z','dsns'),post('history-dsns','2026-11-20T07:00:00Z','dsns'),post('live-general','2026-12-04T09:45:00Z'),post('older','2026-12-04T09:01:00Z')],previous:r1}],
    [2,{items:[post('extra','2026-12-04T09:50:00Z'),post('future','2026-12-04T10:30:00Z')],previous:null}]
  ]);
  const seen=[];
  const preview=await readRecentJournalPreview(r3,async r=>{seen.push(r.last);return chain.get(r.last);},{now,maxPages:2});
  assert.deepEqual(seen,[10,6]);
  assert.deepEqual(preview.map(p=>p.id),['dsns-live','live-general','older']);
  const route=createWorkspaceData({items:preview,packages:[]});
  assert.deepEqual(JSON.parse(route('/api/posts?origin=general')).body.posts.map(p=>p.id),['live-general','older']);
  assert.deepEqual(JSON.parse(route('/api/posts?origin=dsns')).body.posts.map(p=>p.id),['dsns-live']);
});

test('recent preview cannot cross an invalid head, gap or unverified page',async()=>{
  const now=Date.parse('2026-12-04T10:00:00Z');
  const ref=n=>({first:n,last:n,id:'drivefile000'+n,sha:String(n).padStart(64,'0')});
  const post={id:'fresh',origin:'general',text:'fresh',platform:'rss',files:[],published_at:'2026-12-04T09:30:00Z'};
  assert.deepEqual(await readRecentJournalPreview({...ref(3),sha:'invalid'},()=>assert.fail('untrusted head'),{now}),[]);
  assert.deepEqual(await readRecentJournalPreview(ref(3),()=>{throw new Error('checksum failed');},{now}),[]);
  await assert.rejects(readRecentJournalPreview(ref(3),()=>{throw Object.assign(new Error('unauthorized'),{status:401});},{now}),{status:401});
  const seen=[];
  const result=await readRecentJournalPreview(ref(3),r=>{seen.push(r.last);return {items:[post],previous:ref(1)};},{now});
  assert.deepEqual(seen,[3]);
  assert.deepEqual(result,[post]);
});

test('fresh preview emits the first verified page before a slow second page', async()=>{
  const {readRecentJournalPreview}=await import('./journal.mjs');
  const now=Date.UTC(2026,11,4,12);
  const row={id:'fresh',origin:'general',platform:'rss',text:'fixture',files:[],published_at:new Date(now-1000).toISOString()};
  const first={id:'fixtureOlder1',first:1,last:1,sha:'a'.repeat(64)};
  const head={id:'fixtureLatest2',first:2,last:2,sha:'b'.repeat(64)};
  let release;
  const slow=new Promise(r=>release=r), updates=[];
  let firstReady;const emitted=new Promise(r=>firstReady=r);
  const replay=readRecentJournalPreview(head,async descriptor=>descriptor===head
    ? {items:[row],previous:first} : slow,
  {now,onReady:items=>{updates.push(items.map(p=>p.id));firstReady();}});
  await emitted;
  assert.deepEqual(updates,[['fresh']]);
  release({items:[{...row,id:'old',published_at:new Date(now-86400001).toISOString()}],previous:null});
  assert.deepEqual((await replay).map(p=>p.id),['fresh']);
});

test('missing compact index recovers during an outstanding archive replay',async()=>{
  let time=100,calls=0,finish;
  const compact={sha:'digest',items:[{id:'fresh'}]};
  const retry=createRecentFeedRetry(()=>{calls++;return calls===1?new Promise(r=>{finish=r;}):compact;},{now:()=>time,retryMs:12000,successMs:30000});
  const first=retry.tryRead();
  assert.equal(await retry.tryRead(),null);
  finish(null);
  assert.equal(await first,null);
  time+=11999;
  assert.equal(await retry.tryRead(),null);
  time++;
  assert.equal(await retry.tryRead(),compact);
  time+=30000;
  assert.equal(await retry.tryRead(),null,'unchanged data does not redraw the feed');
  assert.equal(calls,3);
});

test('stale compact request cannot leak data or interfere after a session change',async()=>{
  let finish,calls=0;
  const retry=createRecentFeedRetry(()=>++calls===1?new Promise(r=>{finish=r;}):{sha:'new',items:[{id:'new-session'}]});
  const old=retry.tryRead();
  retry.reset();
  assert.equal((await retry.tryRead()).items[0].id,'new-session');
  finish({sha:'old',items:[{id:'old-session'}]});
  assert.equal(await old,null);
  assert.equal(await retry.tryRead(),null);
});

test('saved journal originals reach both All posts and a lagging platform without refreshing the index', async()=>{
  const ref=n=>({id:'archivepage'+n,first:n,last:n,sha:String(n).padStart(64,'0')});
  const row=(id,platform,origin,time)=>({id,platform,origin,text:id,files:[],url:'https://example.org/'+id,published_at:time});
  const old=row('old','instagram','general','2025-01-01T00:00:00Z');
  const official=row('official','rss','dsns','2026-12-05T11:02:00Z');
  const newPost=row('new','instagram','unknown','2026-12-05T11:01:00Z');
  const undated={...row('undated','tiktok','general',null),discovered_at:'2026-12-05T11:00:00Z'};
  const edit={...newPost,text:'updated caption'};
  const events=[old,newPost,undated,official,edit];
  const calls=[];
  const load=async cursor=>{
    calls.push(cursor.last);
    return {items:[events[cursor.last-1]],previous:cursor.last>1?ref(cursor.last-1):null};
  };
  const initial=await readLiveFeedWindow(ref(1),load);
  const updated=await readLiveFeedWindow(ref(5),load,initial);
  assert.deepEqual(calls,[1,5,4,3,2]);
  assert.equal(await readLiveFeedWindow(ref(5),()=>assert.fail('unchanged journal re-read'),updated),updated);
  const body=(items,path)=>JSON.parse(createWorkspaceData({items,packages:[]})(path)).body;
  const rows=mergeLiveFeedRows([old],ref(1),updated);
  const all='/api/posts?pagination=cursor&origin=all&limit=50';
  assert.deepEqual(body(rows,all).posts.map(p=>p.id),['official','new','undated','old']);
  assert.deepEqual(body(rows,all+'&platform=instagram').posts.map(p=>p.id),['new','old']);
  assert.deepEqual(body(rows,all.replace('origin=all','origin=dsns')).posts.map(p=>p.id),['official']);
  assert.equal(body(rows,all).posts[1].text,'updated caption');
  assert.equal(body(rows,all).posts[2].publishedAt,'');
  const seed=[{...edit,text:'later index'}];
  assert.equal(mergeLiveFeedRows(seed,ref(6),updated),seed);
  const first=body(rows,all.replace('limit=50','limit=2'));
  assert.deepEqual(body(rows,all+'&cursor='+encodeURIComponent(first.nextCursor)).posts.map(p=>p.id),['undated','old']);
  await assert.rejects(readLiveFeedWindow(ref(6),()=>({items:[old],previous:ref(2)}),updated),/журналу/);
  await assert.rejects(readLiveFeedWindow(ref(6),()=>{throw Object.assign(new Error('denied'),{status:403});},updated),{status:403});
  const fixed=await readLiveFeedWindow(ref(6),()=>({items:[old],previous:ref(5)}),updated);
  assert.equal(fixed.head.last,6);
});

test('backward replay keeps the newest payload and original order for shared aliases',async()=>{
  const ref=(first,last)=>({first,last,id:'journalpage'+last,sha:String(last).padStart(64,'0')});
  const stamp='2026-12-09T08:00:00Z';
  const row=(id,text,aliases=[])=>({id,text,identity_aliases:aliases,platform:'rss',files:[],observed_at:stamp});
  const early=ref(1,2),late=ref(3,5);
  const pages=new Map([[early,{items:[row('first','v1',['shared']),row('other','v1')],previous:null}],
    [late,{items:[row('first','v2',['shared']),row('last','merged',['shared']),row('other','v2')],previous:early}]]);
  const result=await createJournal()({items:[],packages:[]},late,r=>pages.get(r));
  assert.deepEqual(result.items.map(p=>[p.id,p.text]),[['first','merged'],['other','v2']]);
});

test('an advancing head reuses only a cryptographically linked interrupted suffix',async()=>{
  const ref=n=>n?{first:n,last:n,id:'testjournal'+n,sha:String(n).padStart(64,'0')}:null;
  const base={items:[],packages:[]};
  const page=n=>({previous:ref(n-1),updated_at:'time'+n,
    items:[{id:[2,5,7].includes(n)?'duplicate':'row'+n,platform:'rss',text:String(n),files:[]}]});
  for(const scenario of ['same','new-base','fork','changed-id','broken','another-outage']){
    const read=createJournal();
    const offline=()=>{throw Object.assign(Error('unavailable'),{status:503});};
    await assert.rejects(read(base,ref(5),r=>r.last===2?offline():page(r.last)),/unavailable/);
    if(scenario==='another-outage')await assert.rejects(read(base,ref(6),offline),/unavailable/);
    const calls=[],progress=[];
    const load=r=>{
      calls.push(r.last);
      const p=page(r.last);
      if(r.last===6 && scenario==='fork')p.previous.sha='f'.repeat(64);
      if(r.last===6 && scenario==='changed-id')p.previous.id='differentpage';
      if(r.last===2 && scenario==='broken')p.previous=null;
      return p;
    };
    let lookup;
    const result=await read(scenario==='new-base'?{...base}:base,ref(7),load,(p,peek)=>{
      lookup??=peek;
      assert.equal(peek,lookup);
      if(p.skipped){
        assert.equal(lookup('row4').text,'4');
        assert.equal(lookup('duplicate').text,'7');
      }
      progress.push(p);
    });
    if(scenario==='broken'){
      assert.equal(result.live_degraded,'incomplete');
      assert.deepEqual(result.items,[]);
      continue;
    }
    if(scenario==='same'||scenario==='another-outage'){
      assert.deepEqual(calls,[7,6,2,1]);
      assert.deepEqual(progress.map(p=>p.verified),[0,1,2,5,6,7]);
      assert.equal(progress[3].skipped,3);
    }else assert.deepEqual(calls,[7,6,5,4,3,2,1]);
    const cold=await createJournal()(base,ref(7),r=>page(r.last));
    assert.deepEqual(result,cold);
    assert.equal(result.items[1].text,'7');
    assert.equal(result.updated_at,'time7');
  }
});
