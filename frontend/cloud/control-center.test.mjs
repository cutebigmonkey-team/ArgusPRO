import assert from 'node:assert/strict';
import test from 'node:test';
import {createControlCenter} from './control-center.mjs';
import {defaults} from './preferences.mjs';

// Small DOM contract fixture: exercise the actual renderer, routing and submit
// handler without live credentials, Drive writes or device-notification prompts.
class Element {
  constructor(tag){this.tagName=tag;this.children=[];this.dataset={};this.attrs={};this.value='';this.textContent='';this.classes=new Set();this.classList={
    add:k=>this.classes.add(k),contains:k=>this.classes.has(k),toggle:(k,on)=>on?this.classes.add(k):this.classes.delete(k)};
    this.style={setProperty(){}};
  }
  append(...elements){elements.forEach(e=>{e.parentElement=this;this.children.push(e);});}
  prepend(element){element.parentElement=this;this.children.unshift(element);}
  add(option){this.append(option);}
  remove(){this.parentElement.children=this.parentElement.children.filter(e=>e!==this);}
  replaceChildren(){this.children=[];}
  setAttribute(k,v){this.attrs[k]=v;}
  getAttribute(k){return this.attrs[k];}
  removeAttribute(k){delete this.attrs[k];}
  focus(){}
  querySelectorAll(selector){return this.children.flatMap(e=>[...(e.className?.split(' ').includes(selector.slice(1))?[e]:[]),...e.querySelectorAll(selector)]);}
}
const all=e=>[e,...e.children.flatMap(all)];
const mountFixture=async(testContext,extra={},section='settings')=>{
  const root=new Element('div');
  let control;testContext.after(()=>control?.clear());
  const globals={
    document:{documentElement:new Element('html'),createElement:tag=>new Element(tag),
      querySelector:()=>null,querySelectorAll:()=>[],getElementById:()=>root,addEventListener(){}},
    matchMedia:()=>({matches:false,addEventListener(){}}),
    localStorage:{getItem:()=>null},
    Option:class extends Element {constructor(text,value){super('option');this.textContent=text;this.value=value;}},
    MutationObserver:class {observe(){}disconnect(){}},
  };
  for(const [name,value] of Object.entries(globals)){
    const original=Object.getOwnPropertyDescriptor(globalThis,name);
    Object.defineProperty(globalThis,name,{configurable:true,writable:true,value});
    testContext.after(()=>{if(original)Object.defineProperty(globalThis,name,original);else delete globalThis[name];});
  }
  const saved=[];
  control=createControlCenter({
    readIdentity:async()=>({displayName:'Franchuk',provider:'password',role:'reader'}),
    readPreferences:async()=>({value:defaults(),version:null}),
    savePreferences:async(value,version)=>{saved.push({value,version});return {value,version:'updated'};},
    ...extra,
  });
  await control.load();
  const main=new Element('main');control.mount(main,section);
  return {main,saved,control,by:p=>all(main).find(p)};
};

test('settings desktop sections and mobile picker stay in sync and retain all eight sections',async t=>{
  let adminReads=0;
  const {main,by}=await mountFixture(t,{readControlState:async()=>{adminReads++;}});
  const nav=by(e=>e.className==='control-settings-nav'),picker=by(e=>e.getAttribute('aria-label')==='Розділ налаштувань');
  const title=by(e=>e.id==='control-settings-section-title'),content=by(e=>e.id==='control-settings-section-content');
  assert.deepEqual(nav.children.map(e=>e.dataset.section),['general','profile','notifications','monitoring','collectors','archive','system','ai']);
  assert.deepEqual(picker.children.map(e=>e.value),nav.children.map(e=>e.dataset.section));
  assert.equal(all(main).filter(e=>e.tagName==='nav').length,1);
  assert.equal(title.textContent,'Загальні');
  nav.children[2].onclick();
  assert.equal(picker.value,'notifications');
  assert.equal(title.textContent,'Сповіщення');
  picker.value='monitoring';picker.onchange();
  assert.equal(title.textContent,'Моніторинг');
  assert.equal(nav.children[2].getAttribute('aria-pressed'),'false');
  assert.equal(nav.children[3].getAttribute('aria-pressed'),'true');
  assert.match(content.children[0].textContent,/лише власнику/);
  assert.equal(adminReads,0);
});

test('collectors show fresh worker windows, measured zero, incomplete windows and absent platforms separately',async t=>{
  const runtime={at:'2026-12-12T18:00:00Z',
    platform_queues:{facebook:{registered:12,active:10,overdue_5m:3},x:{registered:0,active:0,overdue_5m:0}},
    windows:{
      '5m':{complete_window:true,platforms:{facebook:{observed:{distinct_completed_sources:7}},x:{observed:{distinct_completed_sources:0}}}},
      '1h':{complete_window:false,platforms:{facebook:{unique_durable_insertions_observed:41},x:{unique_durable_insertions_observed:0}}}
    }};
  const {by}=await mountFixture(t,{readMonitor:async()=>({
    runtime:{at:'2026-12-12T17:30:00Z'},live:{runtime},
    coverage:{platforms:{facebook:{registered:1,new_posts_1h:89,successful_sources_5m:1}}}
  })});
  const rows=()=>Object.fromEntries(by(e=>e.tagName==='table').children.slice(1)
    .map(row=>[row.children[0].textContent,row.children.slice(1).map(td=>td.textContent)]));
  by(e=>e.dataset.section==='collectors').onclick();
  await new Promise(setImmediate);
  const first=rows();
  assert.equal(first.Facebook[0],'12');
  assert.match(first.Facebook[1],/Активних: 10 .*за 5 хв: 7 .*або більше: 3 .*годину: —/);
  assert.deepEqual(first.Instagram,['—','Немає даних у звіті']);
  assert.deepEqual(first['Mail.ru'],['—','Немає даних у звіті']);
  assert.equal(first.X[0],'0');
  assert.match(first.X[1],/за 5 хв: 0 .*годину: —/);
  runtime.windows['1h'].complete_window=true;
  by(e=>e.textContent==='Оновити звіт').onclick();
  await new Promise(setImmediate);
  const refreshed=rows();
  assert.match(refreshed.Facebook[1],/годину: 41/);
  assert.match(refreshed.X[1],/годину: 0/);
});

test('collectors retain older reports without inventing counts for missing fields',async t=>{
  const {by}=await mountFixture(t,{readMonitor:async()=>({
    coverage:{platforms:{instagram:{registered:4,new_posts_1h:0}}},sources:{record:{platform:'facebook',status:'timeout'}}
  })});
  by(e=>e.dataset.section==='collectors').onclick();
  await new Promise(setImmediate);
  const cells=name=>by(e=>e.tagName==='tr'&&e.children[0].textContent===name).children.map(td=>td.textContent);
  assert.match(cells('Instagram')[2],/за 5 хв: — .*годину: 0/);
  assert.deepEqual(cells('Facebook'),['Facebook','1','timeout']);
  assert.deepEqual(cells('X'),['X','—','Немає даних у звіті']);
});

test('a native settings form preserves preferences and applies theme',async t=>{
  const {by,saved,control}=await mountFixture(t);
  const theme=by(e=>e.getAttribute('aria-label')==='Тема');
  const images=by(e=>e.getAttribute('aria-label')==='Зображення');
  const form=by(e=>e.tagName==='form');
  assert.ok(all(form).some(e=>e.tagName==='button'&&e.type==='submit'));
  assert.ok(all(form).some(e=>e.tagName==='details'&&e.className==='control-tab-order'));
  theme.value='dark';images.checked=false;
  await form.onsubmit({preventDefault(){}});
  assert.equal(saved[0].version,null);
  assert.equal(saved[0].value.theme,'dark');
  assert.equal(saved[0].value.images,false);
  assert.equal(saved[0].value.pageSize,defaults().pageSize);
  assert.equal(control.preferences().theme,'dark');
  assert.equal(document.documentElement.classList.contains('dark'),true);
});

test('archive distinguishes lack of a report from a successful read and retry stays in place',async t=>{
  let checks=0;
  const {by}=await mountFixture(t,{readMonitor:async()=>{if(!checks++)throw new Error('Тимчасова помилка');return null;}});
  by(e=>e.dataset.section==='archive').onclick();
  await new Promise(setImmediate);
  const error=by(e=>e.textContent==='Тимчасова помилка');
  assert.equal(error.role,'alert');
  by(e=>e.textContent==='Повторити').onclick();
  await new Promise(setImmediate);
  assert.equal(by(e=>e.id==='control-settings-section-title').textContent,'Архів');
  assert.ok(by(e=>e.textContent==='Актуального звіту зі сховища немає.'));
  assert.equal(checks,2);
});

test('standalone Notifications route renders existing settings and does not auto-subscribe',async t=>{
  let subscriptions=0;
  const {main,by}=await mountFixture(t,{devicePushRequest:async()=>{subscriptions++;return {enabled:false};}},'notifications');
  assert.ok(main.classList.contains('control-center--notifications'));
  assert.equal(by(e=>e.tagName==='h1').textContent,'Сповіщення');
  assert.equal(by(e=>e.tagName==='nav'),undefined,'do not restore a secondary nav above the notifications page');
  assert.ok(by(e=>e.getAttribute('aria-label')==='Нові публікації'));
  assert.ok(by(e=>e.getAttribute('aria-label')==='Звуковий сигнал'));
  assert.equal(subscriptions,0,'merely opening the tab must not subscribe or request permission');
});

test('password profile shows a single full email label instead of the legacy name',async t=>{
  const email='mailbox.example@dsns.gov.ua';
  const {control,main}=await mountFixture(t,{readIdentity:async()=>({
    provider:'password',displayName:'Franchuk',emailAddress:email,role:'reader',
  })},'profile');
  const name=new Element('div'),role=new Element('div');
  document.querySelector=selector=>({'.sidebar__user-name':name,'.sidebar__user-role':role})[selector]||null;
  control.apply();
  assert.equal(name.textContent,email);
  assert.equal(name.title,email);
  assert.equal(role.textContent,'');
  assert.ok(name.classList.contains('sidebar__user-name--mailbox'));
  const summary=all(main).find(node=>node.tagName==='p'&&node.textContent.includes(email));
  assert.equal(summary.textContent.split(email).length,2);
  assert.doesNotMatch(summary.textContent,/Franchuk/);
});
