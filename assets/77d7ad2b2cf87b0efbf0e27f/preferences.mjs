// Account-scoped values only. Global collector/AI controls never enter this object.
export const tabs=['/','/dsns','/sources','/keywords','/analytics','/comments','/maps','/tv','/argus-ai','/reports','/notifications','/settings'];
const legacyTabs=tabs.filter(path=>path!=='/notifications');
const completeOrder=(order,allowed)=>{
  if(!Array.isArray(order)||order.length!==allowed.length)return false;
  const actual=new Set(order);
  return allowed.every(path=>actual.has(path));
};
export const defaults=()=>({theme:'system',accent:'#2563eb',language:'uk',fontSize:14,density:'standard',pageSize:20,
  images:true,videos:true,previews:true,refreshSeconds:7,tabOrder:[...tabs],startPage:'/',timezone:'Europe/Kyiv',dateFormat:'short',
  name:'',avatar:'',feedKeyword:'',notifications:{enabled:false,keywords:[],sources:[],errors:false,sound:false,push:false,frequency:60,priority:'all'}});
export function validatePreferences(input) {
  if(!input || typeof input!=='object' || Array.isArray(input))throw new Error('Invalid preferences');
  const d=defaults(), p={...d,...input,notifications:{...d.notifications,...input.notifications}};
  if(Object.keys(input).some(k=>!(k in d)))throw new Error('Unknown preference');
  if(typeof p.feedKeyword!=='string'||p.feedKeyword.length>200)throw new Error('Invalid feed keyword');
  for(const [key,values] of Object.entries({theme:['light','dark','system'],language:['uk','en'],density:['standard','compact'],
    dateFormat:['short','long','iso'],refreshSeconds:[7,15,30,60],pageSize:[10,20,50,100],fontSize:[12,14,16,18],startPage:tabs}))
    if(!values.includes(p[key]))throw new Error('Invalid '+key);
  if(!/^#[a-f\d]{6}$/i.test(p.accent))throw new Error('Invalid accent');
  for(const k of ['images','videos','previews'])if(typeof p[k]!=='boolean')throw new Error('Invalid '+k);
  try {new Intl.DateTimeFormat('uk',{timeZone:p.timezone}).format();}catch{throw new Error('Invalid timezone');}
  // Older, valid preferences omit the new page. Keep every previous relative order.
  if(completeOrder(p.tabOrder,legacyTabs)) {
    const beforeSettings=p.tabOrder.indexOf('/settings');
    p.tabOrder=[...p.tabOrder.slice(0,beforeSettings),'/notifications',...p.tabOrder.slice(beforeSettings)];
  }
  if(!completeOrder(p.tabOrder,tabs))throw new Error('Invalid tab order');
  if(typeof p.name!=='string'||p.name.length>100||typeof p.avatar!=='string'||p.avatar.length>12000||
    (p.avatar && !/^data:image\/(png|jpeg|webp);base64,[A-Za-z0-9+/=]+$/.test(p.avatar)))throw new Error('Invalid profile');
  const n=p.notifications;
  if(Object.keys(n).some(k=>!(k in d.notifications)))throw new Error('Unknown notification setting');
  for(const k of ['enabled','errors','sound','push'])if(typeof n[k]!=='boolean')throw new Error('Invalid notification');
  for(const k of ['keywords','sources'])if(!Array.isArray(n[k])||n[k].length>50||n[k].some(v=>typeof v!=='string'||!v.trim()||v.length>200))throw new Error('Invalid '+k);
  if(![0,30,60,300,900].includes(n.frequency)||!['all','critical'].includes(n.priority))throw new Error('Invalid notification frequency/priority');
  return structuredClone(p);
}
// A password session does not grant Drive write access. Store only validated
// presentation preferences for the verified account, never a password or token.
export function passwordPreferenceKey(username) {
  const account=String(username??'').trim().normalize('NFC').toLowerCase();
  if(!account)throw new Error('Обліковий запис не підтверджено.');
  return 'argus:password-preferences:v1:'+encodeURIComponent(account);
}
export function readDevicePreferences(storage,key) {
  try {
    const saved=JSON.parse(storage.getItem(key));
    if(typeof saved?.version==='string' && saved.version) return {value:validatePreferences(saved.value),version:saved.version};
  } catch {}
  return {value:defaults(),version:null};
}
export function writeDevicePreferences(storage,key,value,version,nextVersion) {
  const validated=validatePreferences(value);
  if(readDevicePreferences(storage,key).version!==version) throw new Error('Налаштування змінено в іншій вкладці. Відкрийте їх повторно.');
  try {
    storage.setItem(key,JSON.stringify({value:validated,version:nextVersion}));
    if(readDevicePreferences(storage,key).version!==nextVersion) throw new Error();
  } catch { throw new Error('Браузер не дозволив зберегти налаштування на цьому пристрої.'); }
  return {value:validated,version:nextVersion};
}
export function profileDisplayName(identity,preferences,fallback) {
  const email=identity?.provider==='password' ? String(identity.emailAddress??'').trim() : '';
  return String(preferences?.name??'').trim() || email || String(identity?.displayName??'').trim() ||
    String(identity?.emailAddress??'').trim() || fallback;
}
export function formatDate(value,p,dateOnly=false) {
  const date=new Date(value);if(!Number.isFinite(date.getTime()))return '—';
  return new Intl.DateTimeFormat(p.dateFormat==='iso'?'sv-SE':p.language==='en'?'en-GB':'uk-UA',{
    timeZone:p.timezone,dateStyle:p.dateFormat==='long'?'long':'short',...(!dateOnly?{timeStyle:'short'}:{})}).format(date);
}
export function matchingPosts(posts,n) {
  if(!n.enabled)return [];
  return posts.filter(p=>!p.sample && (!n.sources.length||n.sources.includes(p.source_id)) &&
    (!n.keywords.length||n.keywords.some(k=>(String(p.title||'')+' '+String(p.text||p.content||'')).toLocaleLowerCase().includes(k.toLocaleLowerCase()))) &&
    (n.priority==='all'||p.critical===true));
}
