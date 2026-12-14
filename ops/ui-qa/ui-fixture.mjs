// Integration fixture loaded only by test_ui_isolated.cjs. No live adapters.
import {createControlCenter} from './control-center.mjs';
import {defaults} from './preferences.mjs';
import {createWorkspaceData} from './workspace-data.mjs';
import {createKeywords} from './keywords.mjs';
import {createComments} from './comments.mjs';
import {createPostReader} from './post-reader.mjs';
import {createMaps} from './maps.mjs';
import {createTelevision} from './television.mjs';
import {createRagChat} from './rag-chat.mjs';
import {mountAccountForm} from './account-form.mjs';
import {startRuntimePerf} from './runtime-perf.mjs';

const root = document.getElementById('app-root');
const login = document.getElementById('cloud-login');
const flags = new URL(location.href).searchParams;
const qa = window.qa = {
  saved:JSON.parse(localStorage.getItem('test-settings')||'null') || {value:{...defaults(),pageSize:50},version:null},
  words:[{id:'w1',word:'Тренування'},{id:'w2',word:'Вітер'}],
  account:[], player:[], released:[], ready:false,
  failed:flags.get('error'), slow:flags.has('slow')
};
const platforms=['rss','threads','instagram','x','facebook','telegram','vk','tiktok','youtube','ok','max','yandex','rutube'];
const sources=Array.from({length:74},(_,i)=>({
  id:'s'+i, name:'Навчальна редакція '+(i+1),platform:platforms[i%platforms.length],
  url:'https://example.invalid/source/'+i, origin:i<48?'general':'dsns',
  enabled:i%6!==5, region:i%2?'Одеська область':'Київ'
}));
const stamp='2026-12-14T09:00:00Z';
const items=Array.from({length:150},(_,i)=>{
  const s=sources[i%74], published=new Date(Date.parse(stamp)-i*1_800_000).toISOString();
  return {id:'p'+i,source_id:s.id,source_name:s.name,origin:s.origin,platform:s.platform,
    published_at:published,discovered_at:published,url:'https://example.invalid/news/'+i,
    text:(i===1?'Працівник ДСНС пояснив правила. ':i%3?'Вітер. ':'Тренування. ')+
      'Синтетичний допис '+i+'. '+(i===0?'Навчання '.repeat(550)+'Кінець документа.':'Тестове повідомлення.'),
    files:i?[]:[{name:'pixel.png',size:67,sha256:'a'.repeat(64)},{name:'video.mp4',size:128,sha256:'b'.repeat(64)}]
  };
});
const snapshot={items,updated_at:stamp};
const comments=['Дякую за пояснення','Голова ДСНС','Новина','Дякую ДСНС','Інше повідомлення'].map((text,i)=>{
  const post=items[[1,1,2,2,3][i]];
  return {id:'c'+i,text,author:'Читач '+i,post_id:post.id,post_text:post.text,
    source_id:post.source_id,source_name:post.source_name,platform:post.platform,
    published_at:stamp,collected_at:stamp,likes:i,sentiment:i%2?'neutral':'positive',parent_id:i===1?'c0':undefined};
});
const catalog={
  metrics:{comments:comments.length},sources:Object.fromEntries(comments.map(row=>[row.source_id,row.source_name])),
  pages:[{sha256:'c'.repeat(64),first:stamp,last:stamp,count:comments.length,
    posts:comments.map(row=>row.post_id),sources:comments.map(row=>row.source_id),platforms:comments.map(row=>row.platform)}]
};
async function latency(){if(qa.slow)await new Promise(ok=>setTimeout(ok,800));}
const drive={
  readIdentity:async()=>({permissionId:'test',displayName:'Налагодження',emailAddress:'test@example.invalid',role:'reader',provider:'password'}),
  readPreferences:async()=>structuredClone(qa.saved),
  async savePreferences(value,version){
    if(qa.failed==='save')throw new Error('Тест мережі');
    if(version!==qa.saved.version)throw new Error('Тест конфлікту');
    qa.saved={value:structuredClone(value),version:String(Number(version)+1)};
    localStorage.setItem('test-settings',JSON.stringify(qa.saved));
    return structuredClone(qa.saved);
  },
  async readCommentsCatalog(){
    await latency();
    if(qa.failed==='catalog')throw new Error('Тест мережі');
    return structuredClone(catalog);
  },
  async readCommentsPage(){
    if(qa.failed==='page')throw new Error('Тест мережі');
    return structuredClone(comments);
  },
  async attachment(file){
    if(qa.failed==='media')throw new Error('Тест мережі');
    if(file.name.endsWith('.png')){
      const canvas=document.createElement('canvas');
      canvas.width=canvas.height=16;
      const blob=await new Promise(ok=>canvas.toBlob(ok));
      return {type:'image/png',url:URL.createObjectURL(blob)};
    }
    if(qa.video){
      const bytes=Uint8Array.from(atob(qa.video),c=>c.charCodeAt(0));
      const clip=new Blob([bytes],{type:'video/mp4'});
      return {type:clip.type,url:URL.createObjectURL(clip)};
    }
    const canvas=document.createElement('canvas');
    canvas.width=canvas.height=64;
    const stream=canvas.captureStream(10);
    const recorder=new MediaRecorder(stream,{mimeType:'video/mp4'});
    const blob=await new Promise((ok,fail)=>{
      recorder.ondataavailable=e=>ok(e.data);
      recorder.onerror=e=>fail(e.error);
      recorder.start();
      canvas.getContext('2d').fillRect(0,0,32,32);
      setTimeout(()=>recorder.stop(),180);
    });
    stream.getTracks().forEach(track=>track.stop());
    return {type:'video/mp4',url:URL.createObjectURL(blob)};
  },
  release(url){URL.revokeObjectURL(url);qa.released.push(url);},
  readMonitor:async()=>({runtime:{at:stamp}}),
  readTvHealth:async()=>null,
  saveTvPreferences:async value=>qa.tv=structuredClone(value),
  loadTvPreferences:async()=>structuredClone(qa.tv)
};
class Player {
  constructor({channel}){this.sources=channel.sources;}
  retry(){qa.player.push('retry');}
  selectSource(id){qa.player.push(id);}
  quality(){}
  setAudio(muted,volume){qa.audio={muted,volume};}
  destroy(){qa.player.push('destroy');}
}
async function chat(path,opts) {
  if(qa.failed==='chat')throw new Error('Тест мережі');
  if(path.endsWith('/status'))return Response.json({providers:{configured:true}});
  if(path.endsWith('/conversations'))return Response.json({conversations:[{title:'Минула розмова',id:'c'}]});
  if(path.includes('?id='))return Response.json({messages:[{role:'user',content:'Попередній запит'}]});
  if(!path.endsWith('/chat'))throw new Error('Unexpected query');
  qa.chat=JSON.parse(opts.body);
  if(qa.slow)return new Promise((ok,fail)=>opts.signal.addEventListener('abort',()=>fail(opts.signal.reason),{once:true}));
  const events=qa.failed==='rate'?[{type:'error',code:'rate_limit'}]:[
    {type:'delta',text:'Відповідь'},
    {type:'done',content:'**Тестова відповідь**',sources:[{number:1,post_id:'p1',quote:'Цитата',url:'https://example.invalid/article'}]}
  ];
  return new Response(events.map(event=>'data: '+JSON.stringify(event)+'\n\n').join(''),{headers:{'Content-Type':'text/event-stream'}});
}
if(flags.has('login')){
  mountAccountForm(document,async (purpose,action)=>{await latency();qa.account.push({purpose,action});});
}else{
  login.hidden=true;
  root.hidden=false;
  document.getElementById('cloud-toolbar').hidden=false;
  document.body.classList.add('cloud-authenticated');
  const keywords=createKeywords(), replies=createComments(drive);
  const control=createControlCenter(drive,{getSnapshot:()=>snapshot});
  const tv=createTelevision(drive,{Player,storageKey:'test-tv'}), maps=createMaps(), ai=createRagChat(chat);
  const reader=createPostReader(root,{drive,control,demandHistory(){},onClose(){},state:()=>({authenticated:true,snapshot})});
  ai.update(snapshot);
  await control.load();
  await keywords.refresh();
  window.ArgusCloud={
    authenticated:true, control, keywords, response:createWorkspaceData(snapshot,null,sources),
    archiveSnapshot:()=>({snapshot,phase:'ready',error:''}),
    mountComments:main=>replies.mount(main),
    mountTelevision:main=>tv.mount(main),unmountTelevision:()=>tv.clear(),
    mountMaps:main=>maps.mount(main),unmountMaps:()=>maps.clear(),
    mountAi:main=>ai.mount(main),unmountAi:()=>ai.unmount(),
    logout(){this.authenticated=false;reader.close();control.clear();root.replaceChildren();login.hidden=false;},
    addSource(name,url,region,origin,submit,message,overlay){qa.added={name,url,region,origin};overlay.remove();}
  };
  await window.ArgusModule();
  control.apply();
  startRuntimePerf();
}
qa.ready=true;
