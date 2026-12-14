import test from 'node:test';
import assert from 'node:assert/strict';
import {commentTopic,matches,candidatePages,groupComments,threadOrder,sameCommentPages,createComments} from './comments.mjs';
const row={id:'1',post_id:'p1',platform:'telegram',source_id:'s',source_name:'Джерело',text:'Пожежа ліквідована',author:'Автор',published_at:'2026-11-04T23:30:00Z',sentiment:'unknown'};
test('comment filters combine Ukrainian search and Kyiv publication day',()=>{
  assert.equal(matches(row,{query:'ПОЖЕЖА',platform:'telegram',source:'s',from:'2026-11-05',to:'2026-11-05',post:'p1'}),true);
  assert.equal(matches(row,{from:'2026-11-06'}),false);
  assert.equal(matches(row,{sentiment:'positive'}),false);
  assert.equal(matches(row,{post:'other'}),false);
});

test('deep threads are iterative and invalid dates do not crash filtering',()=>{
  const rows=Array.from({length:20000},(_,i)=>({...row,id:String(i),parent_id:i?String(i-1):null}));
  assert.equal(threadOrder(rows).length,20000);
  assert.equal(matches({...row,published_at:'bad'},{from:'2026-11-05'}),false);
  assert.equal(sameCommentPages([{sha256:'a'}],[{sha256:'a'}]),true);
  assert.equal(sameCommentPages([{sha256:'a'}],[{sha256:'b'}]),false);
});

// Minimal DOM boundary: exercise the actual async controller and retained nodes.
class Element {
  constructor(tag){this.tag=tag;this.children=[];this.style={};this.dataset={};this.attrs={};this.isConnected=true;}
  append(...nodes){this.children.push(...nodes);}
  replaceChildren(...nodes){this.children=nodes;}
  setAttribute(k,v){this.attrs[k]=v;}
  add(option){this.children.push(option);}
  closest(){return null;}
  getBoundingClientRect(){return {top:0};}
  querySelectorAll(selector){return this.descendants().filter(n=>(n.className||'').split(' ').includes(selector.slice(1)));}
  descendants(){return this.children.flatMap(n=>[n,...(n.descendants?.()||[])]);}
}
function dom(t){
  const main=new Element('main');
  for(const [key,value] of Object.entries({document:{createElement:tag=>new Element(tag),getElementById:id=>main.descendants().find(n=>n.id===id)},
    location:{hash:'#/comments'},window:{scrollBy(){}},Option:class {constructor(text,value){this.text=text;this.value=value;}}})){
    const descriptor=Object.getOwnPropertyDescriptor(globalThis,key);
    Object.defineProperty(globalThis,key,{configurable:true,writable:true,value});
    t.after(()=>{if(descriptor)Object.defineProperty(globalThis,key,descriptor);else delete globalThis[key];});
  }
  return main;
}
const settle=()=>new Promise(resolve=>setImmediate(resolve));
const descriptor=id=>({id,sha256:id,platforms:['telegram'],sources:['s'],posts:['p1'],first:row.published_at,last:row.published_at});

test('live updates preserve loaded discussions, controls, and filters',async t=>{
  const main=dom(t);let catalog={revision:'1',pages:['a','b','c','d'].map(descriptor),metrics:{comments:4},sources:{}};
  const reads=[];
  const controller=createComments({readCommentsCatalog:async()=>catalog,readCommentsPage:async p=>{reads.push(p.id);return [{...row,id:p.id,text:'Comment '+p.id}];}});
  await controller.mount(main);await settle();
  const section=main.children[0];
  const more=main.descendants().find(n=>n.textContent==='Завантажити наступні коментарі');
  for(let i=0;i<3;i++)await more.onclick();
  assert.equal(main.querySelectorAll('.comment-row').length,4);
  catalog={...catalog,revision:'health-only'};
  await controller.refresh();
  assert.equal(main.children[0],section);
  assert.equal(main.querySelectorAll('.comment-row').length,4);
  assert.equal(reads.length,4);
  catalog={...catalog,revision:'new',pages:[descriptor('e'),...catalog.pages]};
  await controller.refresh();
  assert.equal(main.children[0],section);
  assert.equal(main.querySelectorAll('.comment-row').length,5);
  assert.equal(reads.length,5);
});

test('refresh is single flight and a late read cannot repopulate after logout',async t=>{
  const main=dom(t);let release;let calls=0;
  const catalog={revision:'1',pages:[],sources:{}};
  const drive={readCommentsCatalog:async()=>catalog,readCommentsPage:async()=>[]};
  const controller=createComments(drive);await controller.mount(main);await settle();
  drive.readCommentsCatalog=()=>{calls++;return new Promise(resolve=>{release=resolve;});};
  const first=controller.refresh();await controller.refresh();assert.equal(calls,1);
  controller.clear();release({...catalog,revision:'2',pages:[descriptor('new')]});await first;
  assert.equal(main.querySelectorAll('.comment-row').length,0);
});

test('new replies on unread old pages appear before unchanged backlog and drain across polls',async t=>{
  const main=dom(t);const initial=Array.from({length:20},(_,i)=>descriptor('old'+i));
  let catalog={revision:'1',pages:initial,metrics:{comments:20},sources:{}};
  const reads=[];let failOnce=true;
  const controller=createComments({readCommentsCatalog:async()=>catalog,readCommentsPage:async p=>{
    if(p.id==='new3'&&failOnce){failOnce=false;throw new Error('temporary read failure');}
    reads.push(p.id);return [{...row,id:p.id}];
  }});
  await controller.mount(main);await settle();const section=main.children[0];
  const changed=Array.from({length:4},(_,i)=>({...descriptor('new'+i),last:'2025-01-01T00:00:00Z'}));
  catalog={...catalog,revision:'2',pages:[...initial.slice(0,16),...changed]};
  await controller.refresh();
  assert.deepEqual(reads,['old0','new0','new1','new2']);
  await controller.refresh(); // Failed fourth page stays pending even without a catalog revision.
  await controller.refresh();
  assert.deepEqual(reads,['old0','new0','new1','new2','new3']);
  await controller.refresh();assert.equal(reads.length,5);
  assert.equal(main.children[0],section);
  assert.equal(main.querySelectorAll('.comment-row').length,5);
});
test('page metadata prunes platform source post and date without downloading bodies',()=>{
  const p={id:'page',platforms:['telegram'],sources:['s'],posts:['p1'],first:row.published_at,last:row.published_at};
  const catalog={pages:[p,{...p,id:'other',platforms:['youtube']}]};
  assert.equal(candidatePages(catalog,{platform:'telegram',post:'p1',from:'2026-11-05'}).length,1);
  assert.equal(candidatePages(catalog,{source:'else'}).length,0);
});
test('one discussion spans pages, deduplicates rows and orders replies under parents',()=>{
  const rows=[{...row,id:'reply',parent_id:'root'},{...row,id:'other',post_id:'p2'},
    {...row,id:'root'},{...row,id:'reply',parent_id:'root',text:'Updated'}];
  const groups=groupComments(rows);
  assert.equal(groups.length,2);assert.equal(groups[0].comments.length,2);
  assert.deepEqual(threadOrder(groups[0].comments).map(({row,depth})=>[row.id,depth]),[['root',0],['reply',1]]);
  assert.equal(groups[0].comments[0].text,'Updated');
  assert.equal(threadOrder([{...row,id:'a',parent_id:'b'},{...row,id:'b',parent_id:'a'}]).length,2);
});
test('failed remount recovers even when next valid catalog has the same revision',async t=>{
  const main=dom(t);
  let unavailable=false;
  const catalog={revision:'stable',pages:[descriptor('a')],metrics:{comments:1},sources:{}};
  const controller=createComments({
    readCommentsCatalog:async()=>{if(unavailable)throw new Error('drive temporary');return catalog;},
    readCommentsPage:async()=>[row],
  });
  await controller.mount(main);await settle();
  assert.equal(main.querySelectorAll('.comment-row').length,1);
  unavailable=true;
  await controller.mount(main);
  assert.match(main.descendants().find(n=>n.attrs?.role==='alert')?.textContent,/тимчасово недоступні/);
  unavailable=false;
  await controller.refresh();await settle();
  assert.equal(main.querySelectorAll('.comment-row').length,1);
});

const loaderOf=main=>main.querySelectorAll('.comments-sync-notice')[0];
const emptyOf=main=>main.descendants().find(n=>/Коментарі ще не надійшли|поки немає/.test(n.textContent||''));

test('the same visible loader covers the catalog and first page without showing an empty state',async t=>{
  const main=dom(t);let catalogReady,pageReady;
  const controller=createComments({
    readCommentsCatalog:()=>new Promise(resolve=>{catalogReady=resolve;}),
    readCommentsPage:()=>new Promise(resolve=>{pageReady=resolve;})
  });
  const mounting=controller.mount(main);
  assert.equal(loaderOf(main).hidden,false);
  assert.equal(loaderOf(main).descendants().find(n=>n.tag==='progress').attrs['aria-label'],'Завантаження коментарів');
  assert.equal(emptyOf(main),undefined);
  catalogReady({revision:'1',pages:[descriptor('a')],metrics:{comments:0},sources:{}});
  await mounting;
  assert.equal(loaderOf(main).hidden,false);
  assert.equal(main.querySelectorAll('.cloud-comments__list')[0].attrs['aria-busy'],'true');
  assert.equal(emptyOf(main),undefined);
  pageReady([]);await settle();
  assert.equal(loaderOf(main).hidden,true);
  assert.equal(main.querySelectorAll('.cloud-comments__list')[0].attrs['aria-busy'],'false');
  assert.ok(emptyOf(main));
});

test('pagination keeps visible comments and clears the indicator on error or retry',async t=>{
  const main=dom(t);let complete,fail;
  const controller=createComments({
    readCommentsCatalog:async()=>({revision:'1',pages:['a','b','c','d'].map(descriptor),metrics:{comments:4},sources:{}}),
    readCommentsPage:async p=>p.id==='d'?new Promise((resolve,reject)=>{complete=resolve;fail=reject;}):[{...row,id:p.id}]
  });
  await controller.mount(main);await settle();
  const more=main.descendants().find(n=>n.textContent==='Завантажити наступні коментарі');
  await more.onclick();await more.onclick();
  const first=more.onclick();
  assert.equal(loaderOf(main).hidden,true);assert.match(more.textContent,/Завантажую/);assert.equal(more.disabled,true);
  assert.equal(main.querySelectorAll('.comment-row').length,3);
  fail(new Error('temporary'));await first;
  assert.equal(loaderOf(main).hidden,true);assert.equal(more.disabled,false);
  assert.equal(more.textContent,'Спробувати ще раз');
  assert.equal(main.querySelectorAll('.comment-row').length,3);
  const retry=more.onclick();complete([{...row,id:'d'}]);await retry;
  assert.equal(loaderOf(main).hidden,true);assert.equal(main.querySelectorAll('.comment-row').length,4);
});

test('first verified content paints before pagination and sorts mixed timestamp offsets without duplicate comments',async t=>{
  const main=dom(t), reads=[];
  const early={...descriptor('older'),last:'2026-11-05T02:00:00+04:00'};
  const late={...descriptor('latest'),last:'2026-11-05T00:00:00Z'};
  const published=(id,post_id,published_at)=>({...row,id,post_id,published_at});
  const newer=published('live','new-discussion','2026-11-04T23:50:00Z');
  const older=published('past','old-discussion','2026-11-04T22:00:00Z');
  const interleaved=published('middle','middle-discussion','2026-11-04T23:30:00Z');
  let release;
  const controller=createComments({
    readCommentsCatalog:async()=>({revision:'1',pages:[early,late],sources:{}}),
    readCommentsPage:p=>{reads.push(p.id);return p===late?Promise.resolve([older,newer]):new Promise(r=>{release=r;});},
  });
  await controller.mount(main);await settle();
  const ids=()=>main.querySelectorAll('.comment-row').map(n=>n.id);
  assert.deepEqual(reads,['latest']);
  assert.deepEqual(ids(),['comment-live','comment-past']);
  assert.equal(loaderOf(main).hidden,true);
  const more=main.descendants().find(n=>n.textContent==='Завантажити наступні коментарі');
  const load=more.onclick();await more.onclick();
  assert.deepEqual(reads,['latest','older']);
  assert.deepEqual(ids(),['comment-live','comment-past']);
  release([{...older,text:'duplicate'},interleaved]);await load;
  assert.deepEqual(ids(),['comment-live','comment-middle','comment-past']);
  assert.equal(more.hidden,true);
});

test('auto pagination only enters from outside, retries stay manual, and a missing catalog cannot empty loaded rows',async t=>{
  const main=dom(t), reads=[];
  let observer, descriptorCalls=0;
  const current=Object.getOwnPropertyDescriptor(globalThis,'IntersectionObserver');
  globalThis.IntersectionObserver=class {
    constructor(notify){this.notify=notify;observer=this;}
    observe(target){this.target=target;}
    disconnect(){}
    move(isIntersecting){this.notify([{target:this.target,isIntersecting}]);}
  };
  t.after(()=>{if(current)Object.defineProperty(globalThis,'IntersectionObserver',current);else delete globalThis.IntersectionObserver;});
  let catalog={revision:'1',pages:['a','b'].map(descriptor),sources:{}};
  const controller=createComments({
    readCommentsCatalog:async()=>catalog,
    readCommentsPage:async p=>{reads.push(p.id);if(p.id==='b'&&!descriptorCalls++)throw new Error('temporary');return [{...row,id:p.id}];},
  });
  await controller.mount(main);await settle();
  observer.move(true);await settle();assert.deepEqual(reads,['a']);
  observer.move(false);observer.move(true);observer.move(true);await settle();
  assert.deepEqual(reads,['a','b']);
  assert.equal(main.querySelectorAll('.comment-row').length,1);
  observer.move(false);observer.move(true);await settle();assert.deepEqual(reads,['a','b']);
  await main.descendants().find(n=>n.textContent==='Спробувати ще раз').onclick();
  assert.deepEqual(reads,['a','b','b']);
  assert.equal(main.querySelectorAll('.comment-row').length,2);
  catalog=null;await controller.refresh();
  assert.equal(main.querySelectorAll('.comment-row').length,2);
});

test('reply topics use the reply text, never the author, source, or post alone',()=>{
  const reply=text=>({...row,text,author:'Андрій Даник',source_name:'ДСНС',post_text:'Звіт ДСНС'});
  for(const text of ['Дякую!', 'керівництво міста', 'псевдоДСНС', 'примушують', 'ДСНС РФ',
    'https://example.org/ДСНС', 'Андрій Даников', 'рятувальники'])assert.equal(commentTopic(reply(text)),0,text);
  for(const text of ['ДСНС!', 'ДСНСники', 'Д\u200bСНС', '#дснс', 'ГСЧС України',
    'державної служби України з надзвичайних ситуацій','@dsns_ukraine','https://www.threads.com/@dsns_ukraine/post/AbC',
    'Міський голова подякував ДСНС'])assert.equal(commentTopic(reply(text)),1,text);
  for(const text of ['Голова ДСНС','керівництву ГУ ДСНС', 'руководство ГСЧС','Андрію Данику','Даник Андрій',
    'Віталія Миронюка','Володимир Демчук','Олексія Мігріна','Олексій Мигрін','Романа Примуша','Andrii Danyk'])
    assert.equal(commentTopic({text}),2,text);
  assert.equal(commentTopic({text:'Даник'}),0);
  assert.equal(commentTopic(reply('А Даник?')),2);
  assert.equal(matches(reply('Дякую!'),{topic:'1'}),false);
  assert.equal(matches(reply('#ДСНС'),{topic:'2'}),false);
  assert.equal(matches(reply('Голова ДСНС'),{topic:'1',platform:'telegram'}),true);
  assert.equal(matches(reply('Голова ДСНС'),{topic:'2',platform:'threads'}),false);
});

test('rank a nested mention ahead of other branches while preserving its parent',()=>{
  const rows=[{...row,id:'else'}, {...row,id:'c',parent_id:'b',text:'Керівництво ДСНС'},
    {...row,id:'a'}, {...row,id:'b',parent_id:'a'}, {...row,id:'mention',text:'ДСНС'}];
  assert.deepEqual(threadOrder(rows).map(({row,depth})=>[row.id,depth]),
    [['a',0],['b',1],['c',2],['mention',0],['else',0]]);
  assert.equal(threadOrder([{...rows[1],parent_id:'c'}]).length,1);
});
test('an unmarked legacy catalog remains searchable alongside scoped page hints',()=>{
  const fresh=descriptor('fresh'),old={...descriptor('old'),last:'2026-05-01T10:00:00Z'};
  const hint={...old,id:'hint',platforms:['telegram','threads'],dsns_priority:{threads:2}};
  const catalog={pages:[fresh,old,hint]};
  assert.deepEqual(candidatePages(catalog,{topic:'2'}).map(p=>p.id),['hint','fresh','old']);
  assert.deepEqual(candidatePages(catalog,{platform:'telegram',topic:'2'}).map(p=>p.id),['fresh','old','hint']);
  assert.deepEqual(candidatePages(catalog,{topic:'2',from:'2026-11-01'}).map(p=>p.id),['fresh']);
});
test('real page counts fill a bounded window, highlight replies and combine filters',async t=>{
  const main=dom(t),reads=[];
  const pages=Array.from({length:11},(_,i)=>({...descriptor('p'+i),count:1}));
  Object.assign(pages[9],{platforms:['threads'],dsns_priority:{threads:1}});
  Object.assign(pages[7],{platforms:['youtube'],dsns_priority:{youtube:2}});
  const controller=createComments({readCommentsCatalog:async()=>({revision:'1',pages,sources:{}}),
    readCommentsPage:async p=>{
      reads.push(p.id);
      return [{...row,id:p.id,post_id:p.id,platform:p.platforms[0],post_text:'Звіт ДСНС',
        text:p.id==='p9'?'Дякую ДСНС!':p.id==='p7'?'Андрій Даник':'Дякую!'}];
    }});
  await controller.mount(main);await settle();
  assert.deepEqual(reads,['p0','p9','p7','p1']);
  const ids=()=>main.querySelectorAll('.comment-row').map(n=>n.id);
  assert.deepEqual(ids().slice(0,2),['comment-p9','comment-p7']);
  assert.equal(main.querySelectorAll('.comment-row--dsns').length,1);
  assert.equal(main.querySelectorAll('.comment-row--leadership').length,1);
  assert.deepEqual(main.querySelectorAll('.comment-topic-badge').map(n=>n.textContent),['Згадка ДСНС','Керівництво ДСНС']);
  const filter=value=>main.querySelectorAll('.comment-topic-filter').find(n=>n.dataset.topic===value);
  filter('2').onclick();await settle();
  assert.deepEqual(ids(),['comment-p7']);
  assert.equal(filter('2').attrs['aria-pressed'],'true');
  filter('1').onclick();await settle();
  const platforms=main.descendants().find(n=>n.attrs?.['aria-label']==='Усі платформи');
  platforms.value='threads';platforms.onchange();await settle();
  assert.deepEqual(ids(),['comment-p9']);
  assert.equal(main.querySelectorAll('.comment-row--dsns').length,1);
  controller.clear();
});

test('staff discussions include indirect replies but keep leadership and direct labels independent',()=>{
  for(const post_text of ['Речниця ГУ ДСНС пояснила причину','Інтерв’ю з рятувальником ДСНС',
    '«Повернувся», — розповів працівник ДСНС','Сотрудник ГСЧС рассказал о смене',
    'Психологиня ДСНС: «Не поспішайте»']){
    const reply={...row,post_text,text:'Дякую!',platform:'threads',parent_id:'old'};
    assert.equal(matches(reply,{topic:'staff'}),true,post_text);
    assert.equal(matches(reply,{topic:'1'}),true);
    assert.equal(matches(reply,{topic:'2'}),false);
    assert.equal(commentTopic(reply),0);
    assert.equal(matches({...reply,text:'Голова ДСНС'},{topic:'2'}),true);
  }
  for(const post_text of ['Працівники ДСНС врятували кота','Мер сказав про ДСНС',
    'Працівник поліції подякував ДСНС','Інтерв’ю зі співробітником банку. ДСНС поруч'])
    assert.equal(matches({...row,post_text},{topic:'staff'}),false,post_text);
});

test('staff filter and badge use full-post hint beyond the stored excerpt',async t=>{
  const main=dom(t);
  const controller=createComments({readCommentsCatalog:async()=>({revision:'1',pages:[descriptor('p0')],sources:{}}),
    readCommentsPage:async()=>[{...row,staff_statement:true,text:'Дякую!'}, {...row,id:'2',post_id:'other'}]});
  await controller.mount(main);await settle();
  main.querySelectorAll('.comment-topic-filter').find(n=>n.dataset.topic==='staff').onclick();await settle();
  assert.deepEqual(main.querySelectorAll('.comment-row').map(n=>n.id),['comment-1']);
  assert.equal(main.querySelectorAll('.comment-row--staff').length,1);
  controller.clear();
});

test('filter changes keep focusable controls stable and reject reversed Kyiv dates',async t=>{
  const main=dom(t);
  const catalog={revision:'1',pages:[descriptor('page')],metrics:{comments:1},sources:{}};
  const controller=createComments({readCommentsCatalog:async()=>catalog,readCommentsPage:async()=>[row]});
  await controller.mount(main);await settle();
  const byLabel=label=>main.descendants().find(n=>n.attrs?.['aria-label']===label);
  const query=byLabel('Пошук у коментарях'),from=byLabel('Від дати'),to=byLabel('До дати');
  query.value=' Пожежа ';query.onchange();await settle();
  assert.equal(byLabel('Пошук у коментарях'),query);
  from.value='2026-11-05';from.onchange();await settle();
  to.value='2026-11-04';to.onchange();await settle();
  assert.equal(to.value,'');
  assert.match(main.querySelectorAll('.comments-date-error')[0].textContent,/Дату не змінено/);
  assert.equal(main.querySelectorAll('.comment-row').length,1);
  to.value='2026-11-05';to.onchange();await settle();
  assert.equal(main.querySelectorAll('.comments-date-error')[0].textContent,'');
  const stamp=main.descendants().find(n=>n.tag==='time');
  assert.match(stamp.textContent,/05\.11\.2026.*01:30:00/);
  assert.equal(stamp.dateTime,'2026-11-04T23:30:00.000Z');
});

test('unavailable parents and invalid links do not create broken navigation',async t=>{
  const main=dom(t);
  const catalog={revision:'1',pages:[descriptor('page')],sources:{}};
  const controller=createComments({readCommentsCatalog:async()=>catalog,readCommentsPage:async()=>[
    {...row,parent_id:'other',url:'invalid',text:'<strong>Відповідь</strong>'},
    {...row,id:'other',post_id:'p2'}
  ]});
  await controller.mount(main);await settle();
  assert.equal(main.querySelectorAll('.comment-link').length,0);
  assert.ok(main.descendants().find(n=>n.textContent==='Відповідь на коментар поза вибіркою'));
  assert.ok(main.descendants().find(n=>n.textContent==='<strong>Відповідь</strong>'));
  main.descendants().find(n=>n.textContent==='Відкрити все обговорення').onclick();await settle();
  assert.equal(main.querySelectorAll('.comment-post-card').length,1);
  main.querySelectorAll('.comments-back')[0].onclick();await settle();
  assert.equal(main.querySelectorAll('.comment-post-card').length,2);
});

test('retry actions never opt into shell auto-pagination and do not print raw diagnostics',async t=>{
  const main=dom(t);
  const catalog={revision:'1',pages:[descriptor('page')],sources:{}};
  const fail=async()=>{throw new Error('internal diagnostic detail');};
  const drive={readCommentsCatalog:fail,readCommentsPage:fail};
  const controller=createComments(drive);
  const retry=()=>{
    const button=main.querySelectorAll('.comments-retry')[0];
    assert.equal(button.textContent,'Спробувати ще раз');
    assert.ok(!button.className.split(' ').includes('comments-load-more'));
    assert.ok(!main.descendants().some(n=>n.textContent?.includes('internal diagnostic detail')));
    return button.onclick();
  };
  await controller.mount(main);
  drive.readCommentsCatalog=async()=>catalog;
  await retry();await settle();
  drive.readCommentsPage=async()=>[row];
  await retry();await settle();
  assert.equal(main.querySelectorAll('.comment-row').length,1);
  assert.equal(main.querySelectorAll('.comments-retry').length,0);
});
