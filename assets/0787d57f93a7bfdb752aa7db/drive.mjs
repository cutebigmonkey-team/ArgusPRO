import {projectedRow,validateViewPointer,decodeAnalyticsView,decodeAnalyticsParts} from './analytics-view.mjs';
import {parseJson} from './json-parse.mjs';
import {createJournal,readRecentJournalPreview,readLiveFeedWindow,hasPlatformFeed} from './journal.mjs';
import {validatePreferences,defaults,passwordPreferenceKey,readDevicePreferences,writeDevicePreferences} from './preferences.mjs';
import {fileId,isYandexNewsroom,validateCatalog,readSnapshot,validateSnapshot} from './catalog.mjs';
import {analysisForArchive,rowChecksum} from './analysis.mjs';
const MAX_INDEX=20*1024*1024, MAX_MEDIA=100*1024*1024;
const ASSESSMENT_METRICS=new Set(['engagement','likes','views','comments_count','shares',
  'observed_at','collected_at','imported_at','updated_at']);
const assessmentContent=row=>Object.fromEntries(Object.entries(row).filter(([key])=>!ASSESSMENT_METRICS.has(key)));
export const AUTH_TIMEOUT_MS=12000;
export const DRIVE_TIMEOUT_MS=20000;
const CHAT_TIMEOUT_MS=50000;
export const GSI_TIMEOUT_MS=8000;
const scope='https://www.googleapis.com/auth/drive.readonly';
const writeScope='https://www.googleapis.com/auth/drive.file';
const submissionName='argus-site-source-v1.json';
const api='https://www.googleapis.com/drive/v3/';
let token='', expires=0, generation=0, oauth, cached=null, archiveFlight=null, baseFlight=null;
let journal=createJournal();
// Keep only the current catalog's immutable parts while a failed read resumes.
// Catalog validation bounds this session-only cache to 16 parts / 128 MiB.
const baseParts=new Map();
// Session-only and size-bounded; never persist private archive pages.
const liveReplay=new Map();
let liveReplayBytes=0;
const clearLiveReplay=()=>{liveReplay.clear();liveReplayBytes=0;};
const MAX_LIVE_REPLAY_BYTES=64*1024*1024;
const MAX_LIVE_REPLAY_PAGES=1024;
let registryCache=null, writeToken='', writeExpires=0;
let analysisCache=null, scoreCache=new Map(), scoreReads=new Map(), combinedScores=null;
let descriptiveCache=null;
let authMode='google', sessionToken='', mustChangePassword=false, passwordIdentity=null;
const controllers=new Set(), urls=new Set();
let passwordResume=null;
const config=window.ARGUS_CLOUD_CONFIG || {};
function authBase() {
  try {
    const base=new URL(config.authBaseUrl);
    if(base.protocol!=='https:' && !(base.protocol==='http:' && ['localhost','127.0.0.1'].includes(base.hostname))) throw new Error();
    if(base.username||base.password||base.search||base.hash||base.pathname!=='/') throw new Error();
    return base;
  } catch { return null; }
}
function abortError(kind='drive') {
  if(kind==='chat')return Object.assign(new Error('Час очікування відповіді вичерпано.'),{status:408,timeout:true});
  const message=kind==='auth'
    ? 'Сервер входу не відповів вчасно. Перевірте мережу або спробуйте знову.'
    : 'Читання архіву перевищило ліміт очікування. Інтерфейс уже доступний — оновіть стрічку пізніше.';
  return Object.assign(new Error(message),{status:408, timeout:true});
}
function networkError(kind='drive', error) {
  if(error?.name==='AbortError' || error?.timeout) return abortError(kind);
  const raw=String(error?.message || error || '');
  if(kind==='auth' && /Failed to fetch|NetworkError|DNS|NXDOMAIN|ERR_NAME|getaddrinfo|Load failed/i.test(raw)) {
    return Object.assign(new Error('Не вдалося з’єднатися із сервером входу. Перевірте мережу та спробуйте ще раз.'),{status:503, network:true});
  }
  if(kind==='drive' && /Failed to fetch|NetworkError|Load failed/i.test(raw)) {
    return Object.assign(new Error('Немає відповіді від Google Drive. Інтерфейс доступний — повторіть оновлення пізніше.'),{status:503, network:true});
  }
  return error instanceof Error ? error : new Error(raw || 'Невідома помилка мережі.');
}
function withTimeout(ms, kind='drive') {
  const controller=new AbortController();
  controllers.add(controller);
  const timer=setTimeout(()=>controller.abort(),ms);
  return {
    signal:controller.signal,
    done(){clearTimeout(timer);controllers.delete(controller);},
    failed(error){ throw networkError(kind, error); },
  };
}
export function emptyArchive() {
  return {items:[],packages:[],updated_at:null,snapshot_sha256:null};
}
export const passwordAuthReady=!!authBase();
export function supportsHostedClaude() { return authMode==='password' && !!sessionToken; }
export function askHaiku(messages,signal) {
  if (!supportsHostedClaude()) throw new Error('Увійдіть у ARGUS.');
  return authFetch('/api/ai/haiku',{method:'POST',payload:{messages},signal});
}
export function requiresPasswordChange() { return mustChangePassword; }
export async function aiRequest(path,options={}) {
  if(authMode==='password') throw new Error('AI через логін/пароль ще не підключено.');
  if(!token || Date.now()>=expires)throw new Error('Увійдіть у ARGUS повторно.');
  let base;
  try {base=new URL(config.aiBaseUrl);if(base.protocol!=='https:'||base.username||base.password||base.search||base.hash||base.pathname!=='/')throw new Error();}
  catch {throw new Error('AI-сервер ще не підключено. Надсилання повідомлень стане доступним після його запуску.');}
  if(!/^\/api\/ai\/(?:status|conversations(?:\?id=[a-f0-9]{32})?|chat)$/.test(path))throw new Error('Неприпустимий AI-запит.');
  const response=await fetch(new URL(path,base),{...options,credentials:'omit',redirect:'error',cache:'no-store',
    headers:{Authorization:'Bearer '+token,'Content-Type':'application/json'}});
  if(!response.ok)throw new Error(response.status===403?'Немає доступу до архіву чи діалогу. Увійдіть повторно.':response.status===429?'Ліміт запитів вичерпано. Спробуйте пізніше.':'AI-сервер тимчасово недоступний.');
  return response;
}
export const ready = /^[\w-]+\.apps\.googleusercontent\.com$/.test(config.clientId || '') && fileId(config.folderId);
export const secure = window.isSecureContext && (location.protocol==='https:' || ['localhost','127.0.0.1'].includes(location.hostname));
export function prepareSignIn() {
  if(!secure) return Promise.reject(new Error('Для входу потрібне HTTPS-з’єднання. Власник завершує налаштування сертифіката сайту.'));
  if(!ready) return Promise.reject(new Error('Власник ще не підключив сховище Argus.'));
  if(window.google?.accounts?.oauth2) return Promise.resolve();
  if(prepareSignIn.pending) return prepareSignIn.pending;
  prepareSignIn.pending=new Promise((resolve,reject)=>{
    const script=document.createElement('script');script.src='https://accounts.google.com/gsi/client';script.async=true;
    const timeout=setTimeout(()=>reject(new Error('Google-вхід не завантажився за '+Math.round(GSI_TIMEOUT_MS/1000)+' с. Оновіть сторінку.')),GSI_TIMEOUT_MS);
    script.onload=()=>{clearTimeout(timeout);resolve();};
    script.onerror=()=>{clearTimeout(timeout);reject(new Error('Не вдалося завантажити Google-вхід. Оновіть сторінку.'));};
    document.head.append(script);
  }).finally(()=>{prepareSignIn.pending=null;});
  return prepareSignIn.pending;
}
export function cancelPasswordResume() {
  const pending=passwordResume;
  passwordResume=null;
  pending?.controller.abort();
}
export function clearSession({revoke=false}={}) {
  const mayHaveCookie=Boolean(token || passwordResume);
  cancelPasswordResume();
  archiveFlight=null; baseFlight=null; baseParts.clear();
  hotFeedMemo=null;
  platformFeedMemo.clear();
  analysisCache=null; scoreCache=new Map(); scoreReads=new Map(); combinedScores=null;
  descriptiveCache=null;
  const previous=sessionToken;
  token=''; expires=0; authMode='google'; sessionToken=''; mustChangePassword=false; passwordIdentity=null;
  generation++; journal=createJournal(); clearLiveReplay(); cached=null; registryCache=null; writeToken=''; writeExpires=0;
  for (const c of controllers) c.abort(); controllers.clear();
  for (const url of urls) URL.revokeObjectURL(url); urls.clear();
  if(revoke && mayHaveCookie && authBase()) {
    void fetch(new URL('/api/auth/logout', authBase()), {
      method:'POST', credentials:'include', cache:'no-store', redirect:'error', keepalive:true,
      headers:{'Content-Type':'application/json',...(previous?{Authorization:'Bearer '+previous}:{})},
      body:'{}',
    }).catch(()=>{});
  }
}
export function signIn() {
  cancelPasswordResume();
  if (!secure) return Promise.reject(new Error('Вхід дозволений лише через HTTPS.'));
  if (!ready) return Promise.reject(new Error('Власник ще не підключив сховище Argus.'));
  if (!window.google?.accounts?.oauth2) return Promise.reject(new Error('Вхід Google ще не завантажився. Спробуйте знову.'));
  const current=generation;
  return new Promise((resolve,reject)=>{
    oauth=google.accounts.oauth2.initTokenClient({client_id:config.clientId,scope,
      include_granted_scopes:false,
      callback:result=>{
        if (current!==generation) return reject(new Error('Вхід скасовано.'));
        if (result.error || !result.access_token || !google.accounts.oauth2.hasGrantedAllScopes(result,scope)) return reject(new Error('Не надано доступ для читання Google Drive.'));
        authMode='google';
        token=result.access_token;
        expires=Date.now()+Number(result.expires_in || 3600)*1000-30000;
        resolve({must_change_password:false});
      },error_callback:()=>reject(new Error('Вхід Google скасовано або вікно заблоковано.'))});
    oauth.requestAccessToken({prompt:'select_account'});
  });
}
export async function accountEmailRequest(purpose, action, body) {
  const base=authBase();
  if (!secure || !base) throw new Error('Захищений сервер входу недоступний.');
  const timed=withTimeout(AUTH_TIMEOUT_MS,'auth');
  try {
    const response=await fetch(new URL('/api/auth/'+purpose+'/'+action,base), {
      method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body),
      credentials:'omit', redirect:'error', cache:'no-store', signal:timed.signal,
    });
    const result=await response.json().catch(()=>({}));
    if (!response.ok || result.ok!==true) throw new Error(
      response.status===404 ? 'Сервер облікових записів ще оновлюється. Спробуйте пізніше.' :
        result.error || 'Не вдалося виконати запит. Спробуйте ще раз.');
    return result;
  } catch(error) {timed.failed(error);} finally {timed.done();}
}
export async function passwordSignIn(username, password) {
  cancelPasswordResume();
  if (!secure) throw new Error('Вхід дозволений лише через HTTPS або localhost.');
  const base=authBase();
  if (!base) throw new Error('Сервер входу ще не підключено власником.');
  const current=generation;
  const timed=withTimeout(AUTH_TIMEOUT_MS,'auth');
  try {
    const response=await fetch(new URL('/api/auth/login', base), {
      method:'POST', credentials:'include', cache:'no-store', redirect:'error',
      headers:{'Content-Type':'application/json'},
      body:JSON.stringify({username, password}),
      signal:timed.signal,
    });
    const data=await response.json().catch(()=>({}));
    if (!response.ok || !data.session_token) {
      throw Object.assign(new Error(data.error || 'Неправильна електронна адреса або пароль.'),{status:response.status});
    }
    if (current!==generation) throw new Error('Вхід скасовано.');
    passwordIdentity=verifiedPasswordIdentity(data);
    authMode='password';
    sessionToken=data.session_token;
    mustChangePassword=!!data.must_change_password;
    token='password-session';
    expires=Date.now()+Number(data.expires_in || 3600)*1000-30000;
    return data;
  } catch(error) {
    timed.failed(error);
  } finally {
    timed.done();
  }
}
export function resumePasswordSession() {
  const base=authBase();
  if (!secure || !base || token) return Promise.resolve(null);
  if (passwordResume) return passwordResume.promise;
  const current=generation, started=Date.now(), controller=new AbortController();
  const pending={controller,promise:null};
  passwordResume=pending;
  const timeout=setTimeout(()=>controller.abort(),Math.min(AUTH_TIMEOUT_MS,4000));
  pending.promise=(async()=>{
    try {
      const response=await fetch(new URL('/api/auth/resume',base),{
        method:'POST', credentials:'include', cache:'no-store', redirect:'error',
        headers:{'Content-Type':'application/json'}, body:'{}', signal:controller.signal,
      });
      if (!response.ok) return null;
      const data=await response.json();
      if (passwordResume!==pending || controller.signal.aborted || current!==generation || token) return null;
      if (typeof data?.session_token!=='string' || !/^[A-Za-z0-9_-]{43}$/.test(data.session_token) ||
          typeof data.account_id!=='string' || !/^[a-z0-9][a-z0-9_.-]{2,63}$/.test(data.account_id) ||
          !Number.isSafeInteger(data.expires_in) || data.expires_in<=0 || data.expires_in>3600 ||
          started+data.expires_in*1000<=Date.now()) return null;
      passwordIdentity=verifiedPasswordIdentity(data);
      authMode='password';
      sessionToken=data.session_token;
      mustChangePassword=!!data.must_change_password;
      token='password-session';
      expires=started+data.expires_in*1000;
      return {account_id:data.account_id,must_change_password:mustChangePassword};
    } catch {
      return null;
    } finally {
      clearTimeout(timeout);
      if(passwordResume===pending)passwordResume=null;
    }
  })();
  return pending.promise;
}
export async function changePassword(currentPassword, newPassword) {
  const base=authBase();
  if (authMode!=='password' || !sessionToken || !base) throw new Error('Сеанс логіна відсутній.');
  const timed=withTimeout(AUTH_TIMEOUT_MS,'auth');
  try {
    const response=await fetch(new URL('/api/auth/change-password', base), {
      method:'POST', credentials:'include', cache:'no-store', redirect:'error',
      headers:{'Content-Type':'application/json', Authorization:'Bearer '+sessionToken},
      body:JSON.stringify({current_password:currentPassword, new_password:newPassword}),
      signal:timed.signal,
    });
    const data=await response.json().catch(()=>({}));
    if (!response.ok || !data.session_token) {
      throw Object.assign(new Error(data.error || 'Не вдалося змінити пароль.'),{status:response.status});
    }
    sessionToken=data.session_token;
    mustChangePassword=false;
    expires=Date.now()+Number(data.expires_in || 3600)*1000-30000;
    return data;
  } catch(error) {
    timed.failed(error);
  } finally {
    timed.done();
  }
}
// Calls only the fixed authenticated push routes. No arbitrary remote URLs.
export function devicePushRequest(action, data) {
  if(authMode!=='password') return Promise.reject(Object.assign(new Error('Not supported for this sign-in method.'),{status:501}));
  const routes={config:['GET','config'],status:['POST','status'],subscribe:['POST','subscribe'],unsubscribe:['POST','unsubscribe']};
  if(!Object.hasOwn(routes,action))return Promise.reject(new Error('Invalid Web Push action.'));
  const [method,path]=routes[action];
  return authFetch('/api/push/'+path,{method,payload:method==='GET'?undefined:data,limit:8*1024});
}
async function authFetch(path, {raw=false, limit=MAX_INDEX, method='GET', payload, signal}={}) {
  const base=authBase();
  if (!base || !sessionToken) { clearSession(); throw Object.assign(new Error('Сеанс завершено. Увійдіть знову.'),{status:401}); }
  if (mustChangePassword && !path.startsWith('/api/auth/')) {
    throw Object.assign(new Error('Спочатку змініть тимчасовий пароль.'),{status:403, must_change_password:true});
  }
  const current=generation;
  const auth=path.startsWith('/api/auth/');
  const timed=path==='/api/ai/haiku' ? withTimeout(CHAT_TIMEOUT_MS,'chat')
    : withTimeout(auth?AUTH_TIMEOUT_MS:DRIVE_TIMEOUT_MS,auth?'auth':'drive');
  try {
    const response=await fetch(new URL(path, base), {
      method, credentials:'include', cache:'no-store', redirect:'error', referrerPolicy:'no-referrer',
      headers:{Authorization:'Bearer '+sessionToken,...(payload===undefined?{}:{'Content-Type':'application/json'})},
      ...(payload===undefined?{}:{body:JSON.stringify(payload)}),signal:signal?AbortSignal.any([timed.signal,signal]):timed.signal,
    });
    if (!response.ok) {
      if (response.status===401) clearSession();
      const data=await response.json().catch(()=>({}));
      throw Object.assign(new Error(data.error || 'Не вдалося прочитати архів.'),{status:response.status, must_change_password:data.must_change_password});
    }
    if (Number(response.headers.get('Content-Length') || 0)>limit) throw new Error('Файл перевищує ліміт перегляду.');
    if (!raw) {
      const data=await response.json();
      if (current!==generation) throw new Error('Сеанс завершено.');
      return data;
    }
    const reader=response.body.getReader(), chunks=[]; let total=0;
    while (true) {
      const {done,value}=await reader.read(); if(done) break;
      total+=value.length;
      if(total>limit) { await reader.cancel(); throw new Error('Файл перевищує ліміт перегляду.'); }
      chunks.push(value);
    }
    if (current!==generation) throw new Error('Сеанс завершено.');
    const bytes=new Uint8Array(total); let offset=0;
    for(const chunk of chunks) { bytes.set(chunk,offset); offset+=chunk.length; }
    return bytes;
  } catch(error) {
    timed.failed(error);
  } finally {
    timed.done();
  }
}
async function fetchBytes(path,limit,auth=token,metadata=null,method=metadata?'POST':'GET') {
  if (authMode==='password') {
    if (metadata || method!=='GET') throw Object.assign(new Error('Запис у Drive для входу за логіном недоступний.'),{status:403});
    const media=path.match(/^files\/([A-Za-z0-9_-]{10,200})\?alt=media$/);
    if (media) return authFetch('/api/drive/file/'+media[1]+'/media?limit='+limit,{raw:true,limit});
    const meta=path.match(/^files\/([A-Za-z0-9_-]{10,200})\?(.*)$/);
    if (meta) {
      const data=await authFetch('/api/drive/file/'+meta[1]+'?'+meta[2]);
      return new TextEncoder().encode(JSON.stringify(data));
    }
    throw Object.assign(new Error('Непідтримуваний запит архіву.'),{status:400});
  }
  if (!token || Date.now()>=expires) { clearSession(); throw Object.assign(new Error('Сеанс завершено. Увійдіть знову.'),{status:401}); }
  const current=generation;
  const timed=withTimeout(DRIVE_TIMEOUT_MS,'drive');
  try {
    const response=await fetch(api+path,{method,body:metadata?JSON.stringify(metadata):undefined,
      headers:{Authorization:'Bearer '+auth,...(metadata?{'Content-Type':'application/json'}:{})},cache:'no-store',
      credentials:'omit',redirect:'error',referrerPolicy:'no-referrer',signal:timed.signal});
    if (!response.ok) {
      if (response.status===401) clearSession();
      throw Object.assign(new Error([403,404].includes(response.status)
        ? 'Цей Google-акаунт не має доступу до архіву або файла.' : response.status===429
        ? 'Ліміт Google Drive. Спробуйте пізніше.' : 'Не вдалося прочитати Google Drive.'),{status:response.status});
    }
    if (Number(response.headers.get('Content-Length') || 0)>limit) throw new Error('Файл перевищує ліміт перегляду.');
    const reader=response.body.getReader(), chunks=[]; let total=0;
    while (true) {
      const {done,value}=await reader.read(); if(done) break;
      total+=value.length;
      if(total>limit) { await reader.cancel(); throw new Error('Файл перевищує ліміт перегляду.'); }
      chunks.push(value);
    }
    if (current!==generation) throw new Error('Сеанс завершено.');
    const bytes=new Uint8Array(total); let offset=0;
    for(const chunk of chunks) { bytes.set(chunk,offset); offset+=chunk.length; }
    return bytes;
  } catch(error) {
    timed.failed(error);
  } finally {
    timed.done();
  }
}
const json=async path=>parseJson(new TextDecoder().decode(await fetchBytes(path,MAX_INDEX)));
async function named(name) {
  if (authMode==='password') {
    const result=await authFetch('/api/drive/named/'+encodeURIComponent(name));
    return result.file || null;
  }
  // Folder and fixed object names only. Do not enumerate the user's other files.
  const params=new URLSearchParams({q:`'${config.folderId}' in parents and trashed=false and name='${name}'`,
    pageSize:'2',fields:'files(id,size,version),nextPageToken'});
  const result=await json('files?'+params);
  if (result.files?.length>1 || result.nextPageToken) throw new Error('У сховищі дубльований індекс. Зверніться до власника.');
  return result.files?.[0] || null;
}
async function checkFolder() {
  if (authMode==='password') {
    await authFetch('/api/drive/folder');
    return;
  }
  const root=await json('files/'+config.folderId+'?fields=id,mimeType,trashed');
  if(root.trashed || root.mimeType!=='application/vnd.google-apps.folder') throw new Error('Папка архіву недоступна.');
}
async function loadBaseArchive() {
  const current=generation;
  await checkFolder();
  const catalogFile=await named('catalog.json');
  if(current!==generation) throw new Error('Сеанс завершено.');
  if(!catalogFile) {cached=null;baseParts.clear();return {items:[],packages:[],updated_at:null};}
  if(catalogFile.version && cached?.id===catalogFile.id && cached.version===catalogFile.version) {
    baseParts.clear();return cached.value;
  }
  const catalog=validateCatalog(await json('files/'+catalogFile.id+'?alt=media'));
  if(current!==generation) throw new Error('Сеанс завершено.');
  if(cached?.sha===catalog.snapshot_sha256 && cached.id===catalogFile.id) {baseParts.clear();return cached.value;}
  const parts=new Map((catalog.format==='argus-drive-catalog-v2'?catalog.snapshot_parts:[]).map(part=>[part.id,part]));
  const partKey=part=>part.id+':'+part.sha256+':'+part.size;
  const currentParts=new Set([...parts.values()].map(partKey));
  for(const key of baseParts.keys())if(!currentParts.has(key))baseParts.delete(key);
  const value=await readSnapshot(catalog,(id,limit)=>{
    if(current!==generation) throw new Error('Сеанс завершено.');
    const part=parts.get(id);
    if(!part)return fetchBytes('files/'+id+'?alt=media',limit);
    const key=partKey(part);
    let task=baseParts.get(key);
    if(!task){
      task=(async()=>{
        const bytes=await fetchBytes('files/'+id+'?alt=media',limit);
        if(bytes.byteLength!==part.size || await checksum(bytes)!==part.sha256)
          throw new Error('Не збігається контрольна сума частини архіву.');
        if(current!==generation)throw new Error('Сеанс завершено.');
        return bytes;
      })().catch(error=>{if(baseParts.get(key)===task)baseParts.delete(key);throw error;});
      baseParts.set(key,task);
    }
    return task;
  },checksum);
  if(current!==generation) throw new Error('Сеанс завершено.');
  value.snapshot_sha256=catalog.snapshot_sha256;
  cached={sha:catalog.snapshot_sha256,id:catalogFile.id,version:catalogFile.version,value};
  baseParts.clear();
  return value;
}
function readBaseArchive() {
  if(baseFlight)return baseFlight;
  const run=loadBaseArchive().finally(()=>{if(baseFlight===run)baseFlight=null;});
  baseFlight=run;
  return run;
}
export function readVerifiedBase() {
  return readBaseArchive();
}
const MAX_RECENT_FEED=2*1024*1024;
// Producer keeps 150 rows where they fit, degrading to 100/50 as needed.
const MAX_RECENT_PER_ORIGIN=150;
const precisePostTime=value=>typeof value==='string'&&
  /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$/.test(value)?Date.parse(value):NaN;
async function verifyStartupEnvelope(envelope,now,maxBytes) {
  const generated=Date.parse(envelope?.generated_at);
  if(envelope?.schema!==1||typeof envelope.payload!=='string'||
    !/^[a-f0-9]{64}$/.test(envelope.sha256||'')||!Number.isFinite(generated)||generated>now+60000)
    throw new Error('Невірний покажчик свіжих публікацій.');
  const head=envelope.head;
  if(head!==null && (!fileId(head?.id)||!(/^[a-f0-9]{64}$/).test(head?.sha||'')||
    !Number.isSafeInteger(head?.first)||!Number.isSafeInteger(head?.last)||head.first<1||head.first>head.last))
    throw new Error('Невірний покажчик журналу.');
  if(envelope.payload.length>maxBytes)throw new Error('Завеликий покажчик публікацій.');
  const bytes=new TextEncoder().encode(envelope.payload);
  if(bytes.length>maxBytes||await checksum(bytes)!==envelope.sha256)
    throw new Error('Не збігається контрольна сума свіжих публікацій.');
  return {payload:JSON.parse(envelope.payload),head,generatedAt:generated,sha:envelope.sha256};
}
async function includeFeedSupplements(envelope, feed, now, platform=null) {
  for(const key of ['undated','unclassified']){
    if(envelope[key]!==undefined)feed=await verifySupplement(key,envelope,feed,now,platform);
  }
  return feed;
}
async function verifySupplement(key,envelope,feed,now,platform) {
  const extra=envelope[key];
  const unknown=key==='unclassified';
  const invalid=()=>new Error('Невірні додаткові публікації стрічки.');
  if(!extra||typeof extra.payload!=='string'||!/^([0-9a-f]{64})$/.test(extra.sha256||'')||
     extra.payload.length>MAX_PLATFORM_FEED)throw invalid();
  const bytes=new TextEncoder().encode(extra.payload);
  if(bytes.length>MAX_PLATFORM_FEED||await checksum(bytes)!==extra.sha256)throw invalid();
  const group=JSON.parse(extra.payload);
  if(!group||group.base!==envelope.sha256||!Array.isArray(group.items)||group.items.length>(unknown?50:100)||
     (group.head===null)!==(feed.head===null)||
     (feed.head&&(!group.head||['id','first','last','sha'].some(key=>group.head[key]!==feed.head[key]))))throw invalid();
  validateSnapshot({items:group.items,packages:[]});
  const ids=new Set(feed.items.map(post=>post.id));
  const counts={general:0,dsns:0};
  for(const post of group.items){
    const discovered=precisePostTime(post.discovered_at);
    let original;
    try{original=new URL(post.url);}catch{throw invalid();}
    const published=precisePostTime(post.published_at);
    const validTime=post.published_at===null
      ?Number.isFinite(discovered)&&discovered<=now
      :unknown&&Number.isFinite(published)&&published<=now&&[null,'source','exact'].includes(post.published_at_precision??null);
    const validOrigin=unknown?post.origin==='unknown':
      ['general','dsns'].includes(post.origin)&&++counts[post.origin]<=50;
    if(!post.id||ids.has(post.id)||post.sample||post.published_at_is_estimated||!validTime||!validOrigin||
       (platform&&post.platform!==platform)||!['http:','https:'].includes(original.protocol)||
       original.username||original.password)throw invalid();
    ids.add(post.id);
  }
  return {...feed,items:[...feed.items,...group.items],
    sha:await checksum(new TextEncoder().encode(feed.sha+extra.sha256))};
}
export async function verifyRecentFeed(envelope,now=Date.now()) {
  const {payload,...meta}=await verifyStartupEnvelope(envelope,now,MAX_RECENT_FEED);
  const rows=[],ids=new Set();
  for(const origin of ['general','dsns']){
    const list=payload?.[origin];
    if(!Array.isArray(list)||list.length>MAX_RECENT_PER_ORIGIN)throw new Error('Невірна сторінка свіжих публікацій.');
    validateSnapshot({items:list,packages:[]});
    let prior=Infinity;
    for(const post of list){
      const date=precisePostTime(post.published_at);
      if(post.origin!==origin||!post.id||ids.has(post.id)||post.sample||post.published_at_is_estimated||
        ![null,'source','exact'].includes(post.published_at_precision??null)||!Number.isFinite(date)||date>now+60000||date>prior)
        throw new Error('Невірний запис свіжої публікації.');
      prior=date;ids.add(post.id);
      // The verified index is the full publication-ranked prefix, not a 24-hour sample.
      if(date<=now)rows.push(post);
    }
  }
  // This optional, checksummed group is separate from the exact chronological
  // prefix. Old envelopes still work, and a preview never completes history.
  if(payload.priority!==undefined){
    const extra=payload.priority,counts=new Map();
    if(!Array.isArray(extra)||extra.length>20)throw new Error('Невірний перелік пріоритетних дописів.');
    validateSnapshot({items:extra,packages:[]});
    for(const post of extra){
      const handle=/^https:\/\/(?:t\.me|telegram\.me)\/(?:s\/)?(lachentyt|ssternenko)\/\d+\/?$/i.exec(post.url)?.[1].toLowerCase();
      const date=precisePostTime(post.published_at);
      const count=(counts.get(handle)||0)+1;
      if(!handle||count>10||!post.id||ids.has(post.id)||post.origin!=='general'||post.platform!=='telegram'||
         post.sample||post.published_at_is_estimated||post.source_match==='search_query_only'||post.capture_mode==='search_preview'||
         ![null,'source','exact'].includes(post.published_at_precision??null)||!Number.isFinite(date)||date>now+60000)
        throw new Error('Невірний запис пріоритетного каналу.');
      counts.set(handle,count);ids.add(post.id);
      if(date<=now)rows.push({...post,priorityPreview:true});
    }
  }
  return includeFeedSupplements(envelope,{items:rows,...meta},now);
}
const MAX_HOT_FEED=4*1024*1024;
export {hasPlatformFeed};
export async function verifyHotFeed(envelope,now=Date.now()) {
  const {payload,...meta}=await verifyStartupEnvelope(envelope,now,MAX_HOT_FEED);
  if(!payload?.byPlatform||Array.isArray(payload.byPlatform)||typeof payload.byPlatform!=='object' ||
     Object.keys(payload.byPlatform).some(platform=>!hasPlatformFeed(platform)))
    throw new Error('Невірні платформи покажчика.');
  const ids=new Set();
  function validSlice(list,origin,platform,maxRows) {
    if(!Array.isArray(list)||list.length>maxRows)throw new Error('Невірна сторінка свіжих публікацій.');
    validateSnapshot({items:list,packages:[]});
    let prior=Infinity;
    const accepted=[];
    for(const post of list){
      const date=precisePostTime(post.published_at);
      if(post.origin!==origin||platform&&post.platform!==platform||!post.id||ids.has(post.id)||
         post.sample||post.published_at_is_estimated||![null,'source','exact'].includes(post.published_at_precision??null)||
         !Number.isFinite(date)||date>now+60000||date>prior)
        throw new Error('Невірний запис свіжої публікації.');
      prior=date;ids.add(post.id);
      if(date<=now)accepted.push(post);
    }
    return accepted;
  }
  const items=[...validSlice(payload.general,'general',null,630),...validSlice(payload.dsns,'dsns',null,100)];
  const byPlatform=new Map();
  for(const [platform,slices] of Object.entries(payload.byPlatform)){
    if(!slices||Array.isArray(slices)||typeof slices!=='object')throw new Error('Невірні платформи покажчика.');
    // Absent origin means this platform had no supplemental rows for that origin.
    byPlatform.set(platform,[
      ...validSlice(slices.general??[],'general',platform,15),
      ...validSlice(slices.dsns??[],'dsns',platform,15)
    ]);
  }
  return includeFeedSupplements(envelope,{items,byPlatform,...meta},now);
}
let hotFeedMemo=null;
export async function readHotFeed() {
  const current=generation;
  const mode=authMode, credential=mode==='password'?sessionToken:token;
  const allowed=()=>current===generation&&mode===authMode&&
    credential===(mode==='password'?sessionToken:token);
  const record=await named('hot-feed.json');
  if(!allowed())throw new Error('Сеанс завершено.');
  if(!record)return null;
  if(!fileId(record.id)||Number(record.size||0)>MAX_HOT_FEED)throw new Error('Завеликий або невірний покажчик публікацій.');
  // Never re-download or parse a verified Drive version on later refreshes in
  // the same authenticated session. Missing version never grants cache reuse.
  const version=record.version?record.id+':'+record.version:null;
  if(version&&hotFeedMemo?.version===version&&hotFeedMemo.credential===credential&&hotFeedMemo.mode===mode)return hotFeedMemo.result;
  const bytes=await fetchBytes('files/'+record.id+'?alt=media',MAX_HOT_FEED);
  const result=await verifyHotFeed(await parseJson(new TextDecoder().decode(bytes)));
  if(!allowed())throw new Error('Сеанс завершено.');
  if(version)hotFeedMemo={version,result,credential,mode};
  return result;
}
const MAX_PLATFORM_FEED=1024*1024;
const platformFeedMemo=new Map();
export async function verifyPlatformFeed(platform,envelope,now=Date.now()) {
  if(!hasPlatformFeed(platform))throw new Error('Невідома платформа покажчика.');
  const {payload,...meta}=await verifyStartupEnvelope(envelope,now,MAX_PLATFORM_FEED);
  if(!payload||Object.keys(payload).length!==2)throw new Error('Невірна сторінка платформи.');
  const ids=new Set(),items=[];
  for(const origin of ['general','dsns']){
    const list=payload[origin];
    if(!Array.isArray(list)||list.length>150)throw new Error('Невірна сторінка платформи.');
    validateSnapshot({items:list,packages:[]});
    let prior=Infinity, priorId='';
    for(const post of list){
      const date=precisePostTime(post.published_at);
      const fraction=typeof post.published_at==='string'
        ?post.published_at.match(/\.(\d+)(?:Z|[+-]\d{2}:\d{2})$/)?.[1]||'':'';
      const micros=date*1000+Number(fraction.slice(3,6).padEnd(3,'0'));
      const id=typeof post.id==='string'?post.id:'';
      // Python/SQLite use lexicographic UTF-8 byte order on timestamp ties.
      const follows=id&&priorId&&micros===prior&&utf8IdOrder(id,priorId)>=0;
      if(post.platform!==platform||post.origin!==origin||!id||ids.has(id)||
         post.sample||post.published_at_is_estimated||![null,'source','exact'].includes(post.published_at_precision??null)||
         !Number.isSafeInteger(micros)||date>now||micros>prior||follows)
        throw new Error('Невірний запис свіжої публікації платформи.');
      ids.add(id);items.push(post);prior=micros;priorId=id;
    }
  }
  // Validate the entire payload before filtering. A newsroom-only index
  // must still request the archive through the existing empty-feed path.
  const feed=await includeFeedSupplements(envelope,{items,...meta},now,platform);
  return platform==='yandex'?{...feed,items:feed.items.filter(row=>!isYandexNewsroom(row))}:feed;
}
function utf8IdOrder(left,right) {
  if(!/[\uD800-\uDFFF]/.test(left+right))return left<right?-1:left>right?1:0;
  const a=[...left],b=[...right];
  for(let i=0;i<Math.min(a.length,b.length);i++){
    const cmp=a[i].codePointAt(0)-b[i].codePointAt(0);
    if(cmp)return cmp;
  }
  return a.length-b.length;
}
export async function readPlatformFeed(platform) {
  if(!hasPlatformFeed(platform))return null;
  const current=generation, mode=authMode, credential=mode==='password'?sessionToken:token;
  const check=()=>{
    if(current!==generation||mode!==authMode||credential!==(mode==='password'?sessionToken:token))
      throw new Error('Сеанс завершено.');
  };
  const record=await named('platform-feed-'+platform+'.json');
  check();
  if(!record)return null;
  if(!fileId(record.id)||Number(record.size||0)>MAX_PLATFORM_FEED)
    throw new Error('Завеликий або невірний покажчик платформи.');
  const version=record.version?record.id+':'+record.version:null;
  const memo=platformFeedMemo.get(platform);
  if(version&&memo?.version===version&&memo.credential===credential&&memo.mode===mode)return memo.result;
  const bytes=await fetchBytes('files/'+record.id+'?alt=media',MAX_PLATFORM_FEED);
  const result=await verifyPlatformFeed(platform,await parseJson(new TextDecoder().decode(bytes)));
  check();
  if(version)platformFeedMemo.set(platform,{version,result,credential,mode});
  return result;
}
export async function readRecentFeed() {
  const current=generation;
  let bytes;
  if(authMode==='password'){
    try {bytes=await authFetch('/api/drive/recent-feed',{raw:true,limit:MAX_RECENT_FEED});}
    catch(error){if(error?.status!==404)throw error;}
  }
  if(current!==generation)throw new Error('Сеанс завершено.');
  if(!bytes){
    const record=await named('recent-feed.json');
    if(!record)return null;
    bytes=await fetchBytes('files/'+record.id+'?alt=media',MAX_RECENT_FEED);
  }
  const envelope=await parseJson(new TextDecoder().decode(bytes));
  const result=await verifyRecentFeed(envelope);
  if(current!==generation)throw new Error('Сеанс завершено.');
  return {...result,envelope};
}
async function loadArchive(basePromise,onProgress,onRecent,previewWindow) {
  const read=journal, current=generation;
  const assertSession=()=>{if(current!==generation)throw new Error('Сеанс завершено.');};
  const pendingPages=new Map();
  let step='head_lookup';
  const headPromise=(async()=>{
    const file=await named('live-feed.json');assertSession();
    step='head_read';
    return file?await json('files/'+file.id+'?alt=media'):null;
  })();
  // The compact archive and its current LIVE head start loading together.
  // A failed head is handled below, not by an unhandled promise while the
  // compact archive is still downloading.
  void headPromise.catch(()=>{});
  async function readPage(cursor,limit=MAX_INDEX) {
    assertSession();
    const key=cursor.id+':'+cursor.sha;
    let bytes=liveReplay.get(key);
    if(!bytes){
      let task=pendingPages.get(key);
      if(task && task.limit<limit){
        // A preview intentionally uses a lower budget than full replay.
        // Share it if possible; retry by full replay only when that cap fails.
        try{bytes=await task.promise;}catch(error){
          assertSession();
          if((error?.status && error.status!==413) || error?.code==='live_checksum')throw error;
        }
        task=pendingPages.get(key);
      }
      if(!bytes){
        if(!task){
          const promise=(async()=>{
            const data=await fetchBytes('files/'+cursor.id+'?alt=media',limit);
            if(await checksum(data)!==cursor.sha)throw Object.assign(new Error('Помилка контрольної суми LIVE.'),{code:'live_checksum'});
            assertSession();
            if(liveReplay.size<MAX_LIVE_REPLAY_PAGES&&liveReplayBytes+data.length<=MAX_LIVE_REPLAY_BYTES){
              liveReplay.set(key,data);liveReplayBytes+=data.length;
            }
            return data;
          })().finally(()=>pendingPages.delete(key));
          task={promise,limit};pendingPages.set(key,task);
        }
        bytes=await task.promise;
      }
    }
    assertSession();
    return parseJson(new TextDecoder().decode(bytes));
  }
  if(previewWindow!==undefined){
    const result=await readLiveFeedWindow(await headPromise,readPage,previewWindow);
    assertSession();
    return result;
  }
  const preview=onRecent?headPromise.then(head=>readRecentJournalPreview(head,r=>readPage(r,2*1024*1024),{
    onReady:(items,platforms)=>{if(current===generation&&items.length)onRecent(items,head,platforms);},
  })):null;
  void preview?.catch(()=>{});
  const base=await basePromise;
  try {
    const head=await headPromise;
    assertSession();
    if(!head&&onRecent&&base.items.length)return read.fallback(base,'missing_head');
    step='sequence';
    const snapshot=await read(base,head,async cursor=>{
      step='page_read';
      // Retry just this immutable page once. Never retry access failures,
      // rate limits or bad checksums here. Retain the same session guard.
      const value=await readPage(cursor).catch(async error=>{
        if([502,503,504].includes(error?.status)){
          await new Promise(resolve=>setTimeout(resolve,1000));
        }else if(error?.status!==408)throw error;
        assertSession();
        return readPage(cursor);
      });
      step='page_invalid';
      return value;
    },(progress,lookup,preview)=>{if(current===generation)onProgress?.(progress,lookup,preview);});
    assertSession();
    if(!snapshot.live_degraded)clearLiveReplay();
    return snapshot;
  } catch(error) {
    if(current!==generation || error?.status===401 || error?.message==='Сеанс завершено.') throw error;
    const code=error?.status;
    const reason=error?.code==='live_checksum'?'checksum':
      Number.isInteger(code)&&code>=400&&code<=599?step+'_http_'+code:step+'_unavailable';
    const fallback=read.fallback(base,reason);
    if(Array.isArray(fallback.items) && fallback.items.length) return fallback;
    throw error;
  }
}
export function readRecentTail(previous=null) {
  return loadArchive(null,null,null,previous);
}
export function readArchive(basePromise,onProgress,onRecent) {
  if (archiveFlight) return archiveFlight;
  const run=loadArchive(basePromise??readBaseArchive(),onProgress,onRecent)
    .finally(()=>{if(archiveFlight===run)archiveFlight=null;});
  archiveFlight=run;
  return run;
}
export async function readCommentsCatalog() {
  const file=await named('comments-catalog.json');
  if(!file)return null;
  const value=await json('files/'+file.id+'?alt=media');
  if(value.format!=='argus-comments-catalog-v1' || !Array.isArray(value.pages) || value.pages.length>100000)
    throw new Error('Непідтримуваний індекс коментарів.');
  for(const p of value.pages) if(!fileId(p.id) || !/^[a-f0-9]{64}$/.test(p.sha256) ||
    !Number.isInteger(p.size) || p.size<1 || p.size>4*1024*1024 || !Array.isArray(p.platforms) ||
    !Array.isArray(p.sources) || !Array.isArray(p.posts)) throw new Error('Пошкоджений індекс коментарів.');
  return value;
}
export async function readCommentsPage(page) {
  if(!fileId(page.id) || !/^[a-f0-9]{64}$/.test(page.sha256) || !Number.isInteger(page.size) || page.size>4*1024*1024)
    throw new Error('Пошкоджене посилання на коментарі.');
  const bytes=await fetchBytes('files/'+page.id+'?alt=media',page.size);
  if(bytes.length!==page.size || await checksum(bytes)!==page.sha256)throw new Error('Контрольна сума коментарів не збігається.');
  const value=await parseJson(new TextDecoder().decode(bytes));
  if(value.format!=='argus-comments-page-v1' || !Array.isArray(value.items) || value.items.length!==page.count)
    throw new Error('Пошкоджена сторінка коментарів.');
  return value.items;
}
const MAX_RESERVED_HANDLES=new Set(['join','chat','share','login','auth','bot','download','profile','settings',
  'help','account','channels','messages','search','invite','start','channel','web']);
const DZEN_RESERVED=new Set(['news','video','shorts','search','feed','profile','login','id','settings','help','media','authors']);
function yandexAddress(u,host) {
  const path=u.pathname.replace(/\/$/,'').toLowerCase();
  const dzen=host==='dzen.ru'||host==='zen.yandex.ru';
  const allowed=dzen && (
    (/^\/[a-z0-9_][a-z0-9_.-]{1,79}$/.test(path)&&!DZEN_RESERVED.has(path.slice(1)))||
      /^\/news\/rubric\/[a-z0-9_-]{2,50}$/.test(path)||/^\/id\/[a-f0-9]{24}$/.test(path)
  );
  if(!allowed||u.protocol!=='https:'||u.hash||
      [...u.searchParams.keys()].some(k=>!/^(utm_|fbclid$|gclid$|yclid$)/i.test(k)))
    throw new Error('Вкажіть адресу відкритого каналу або рубрики новин Дзена без параметрів доступу.');
  const key='dzen.ru'+path;
  return {platform:'yandex',url:'https://'+key,key};
}
export function sourceAddress(value) {
  let u;
  try {u=new URL(value);} catch {throw new Error('Вкажіть повну публічну адресу джерела.');}
  if(!['https:','http:'].includes(u.protocol) || u.username || u.password || u.port ||
      value.length>2048 || /\s/.test(value) || !/^(?:[a-z0-9-]+\.)+[a-z]{2,63}$/i.test(u.hostname) ||
      /\.(?:local|localhost|internal|test|invalid)$/.test(u.hostname)) throw new Error('Потрібна публічна адреса сайту або каналу.');
  const h=u.hostname.replace(/^www\./,''), p=u.pathname;
  if([...u.searchParams.keys()].some(k=>/token|secret|password|auth|session|email|api.?key/i.test(k))) throw new Error('Введіть публічне посилання без ключів або даних входу.');
  const hosts={'t.me':'telegram','telegram.me':'telegram','web.telegram.org':'telegram','facebook.com':'facebook',
    'm.facebook.com':'facebook','mbasic.facebook.com':'facebook','youtube.com':'youtube','m.youtube.com':'youtube',
    'youtu.be':'youtube','instagram.com':'instagram','x.com':'x','twitter.com':'x','threads.net':'threads',
    'threads.com':'threads','vk.com':'vk','vk.ru':'vk','ok.ru':'ok','tiktok.com':'tiktok','vm.tiktok.com':'tiktok',
    'vt.tiktok.com':'tiktok','reddit.com':'reddit','rutube.ru':'rutube'};
  if(h==='yandex.ru'||/(^|\.)(?:dzen\.ru|zen\.yandex\.ru)$/.test(h))return yandexAddress(u,h);
  if(/(^|\.)max\.ru$/.test(h)) {
    const handle=p.match(/^\/([a-zA-Z0-9_][a-zA-Z0-9_-]{2,63})\/?$/)?.[1];
    if(h!=='max.ru'||!handle||u.hash||MAX_RESERVED_HANDLES.has(handle.toLowerCase())||/_bot$/i.test(handle)||
       [...u.searchParams.keys()].some(k=>!/^(utm_|fbclid$|gclid$|yclid$)/i.test(k)))
      throw new Error('Вкажіть відкритий канал MAX у форматі https://max.ru/назва_каналу.');
    return {platform:'max',url:'https://max.ru/'+handle,key:'max.ru/'+handle.toLowerCase()};
  }
  if(/(^|\.)whatsapp\.(?:net|com)$/.test(h)) throw new Error('Для цієї платформи збір через форму поки недоступний.');
  const platform=hosts[h] || (/(^|\.)mail\.ru$/.test(h)?'mailru':'rss');
  if(platform==='telegram') {
    const handle=h==='web.telegram.org'?u.hash.match(/^#@(\w{3,64})$/):p.match(/^\/(?:s\/)?(\w{3,64})\/?$/);
    if(!handle) throw new Error('Вкажіть публічний канал у форматі https://t.me/назва_каналу.');
    u=new URL('https://t.me/'+handle[1].toLowerCase());
  }
  if(platform==='youtube' && p==='/feeds/videos.xml' && !/^UC[\w-]{22}$/.test(u.searchParams.get('channel_id')||'')) throw new Error('Вкажіть посилання на канал YouTube.');
  u.hash='';
  for(const k of [...u.searchParams.keys()]) if(/^(utm_|fbclid$|gclid$|yclid$)/i.test(k)) u.searchParams.delete(k);
  const host=u.hostname.replace(/^www\./,'').replace(/^m\.facebook\.com$/,'facebook.com').replace(/^twitter\.com$/,'x.com').replace(/^threads\.net$/,'threads.com');
  const key=host+u.pathname.replace(/\/$/,'')+u.search;
  return {platform,url:u.href,key};
}
function uniqueSources(rows) {
  const seen=new Set();
  return rows.filter(row=>{
    let key;
    try {key=sourceAddress(row.url).key;} catch {key=row.url;}
    if(seen.has(key)) return false;
    seen.add(key); return true;
  });
}
export async function readSources() {
  const current=generation;
  const file=await named('sources.json');
  let registered=[];
  if(file) {
    if(registryCache?.id===file.id && registryCache.version===file.version) registered=registryCache.rows;
    else {
      registered=(await json('files/'+file.id+'?alt=media')).sources;
      if(!Array.isArray(registered)) throw new Error('Не вдалося прочитати реєстр джерел.');
      if(current===generation) registryCache={id:file.id,version:file.version,rows:registered};
    }
  }
  const pending=[];
  let pageToken='';
  do {
    const page=authMode==='password'
      ? await authFetch('/api/drive/list?name='+encodeURIComponent(submissionName)+(pageToken?'&pageToken='+encodeURIComponent(pageToken):''))
      : await json('files?'+new URLSearchParams({q:`'${config.folderId}' in parents and trashed=false and name='${submissionName}' and mimeType='application/json'`,
        orderBy:'createdTime',pageSize:'1000',fields:'nextPageToken,files(id,description,createdTime)',...(pageToken?{pageToken}:{})}));
    for(const f of page.files||[]) {
      try {
        const r=JSON.parse(f.description), address=sourceAddress(r.url);
        if(typeof r.name==='string' && r.name.trim() && r.name.length<=200 && typeof r.region==='string' && r.region.length<=120 && ['dsns','general'].includes(r.origin))
          pending.push({...address,name:r.name,region:r.region,origin:r.origin,id:'web-'+f.id,enabled:true,createdTime:f.createdTime});
      } catch { /* Ignore malformed submissions. */ }
    }
    pageToken=page.nextPageToken||'';
  } while(pageToken);
  if(current!==generation) throw new Error('Сеанс завершено.');
  return uniqueSources([...registered,...pending.sort((a,b)=>a.createdTime.localeCompare(b.createdTime)||a.id.localeCompare(b.id))]);
}
function authorizeWrite() {
  if(authMode==='password') return Promise.reject(Object.assign(new Error('Запис у Drive доступний лише через Google-акаунт редактора.'),{status:403}));
  if(writeToken && Date.now()<writeExpires) return Promise.resolve(writeToken);
  const current=generation;
  return new Promise((resolve,reject)=>{
    google.accounts.oauth2.initTokenClient({client_id:config.clientId,scope:scope+' '+writeScope,include_granted_scopes:false,
      callback:async result=>{
        try {
          if(current!==generation || !result.access_token || !google.accounts.oauth2.hasGrantedAllScopes(result,scope,writeScope))
            throw new Error('Для збереження змін потрібен дозвіл Google на запис файлів ARGUS.');
          const path='about?fields=user(permissionId)';
          const [reader,writer]=await Promise.all([json(path),fetchBytes(path,4096,result.access_token).then(b=>JSON.parse(new TextDecoder().decode(b)))]);
          if(!reader.user?.permissionId || reader.user.permissionId!==writer.user?.permissionId || current!==generation) throw new Error('Виберіть той Google-акаунт, з яким увійшли до ARGUS.');
          writeToken=result.access_token; writeExpires=Date.now()+(Number(result.expires_in||3600)-30)*1000;
          resolve(writeToken);
        } catch(e) {reject(e);}
      },error_callback:()=>reject(new Error('Вікно дозволу Google закрито або заблоковано.'))}).requestAccessToken({prompt:''});
  });
}
export async function submitSource(name,url,region,origin,rows) {
  const address=sourceAddress(url.trim());
  name=name.trim();
  if(!name || name.length>200 || region.length>120) throw new Error('Вкажіть назву до 200 символів і регіон до 120 символів.');
  if(uniqueSources([...rows,address]).length===uniqueSources(rows).length) throw new Error('Ця адреса вже є у ваших джерелах.');
  const auth=await authorizeWrite();
  const data={name,url:address.url,region,origin};
  const bytes=await fetchBytes('files?fields=id,description,parents',8192,auth,
    {name:submissionName,mimeType:'application/json',parents:[config.folderId],description:JSON.stringify(data)});
  const f=JSON.parse(new TextDecoder().decode(bytes));
  if(!fileId(f.id) || !f.parents?.includes(config.folderId) || f.description!==JSON.stringify(data)) throw new Error('Не вдалося підтвердити запис. Оновіть список джерел.');
  return {...data,platform:address.platform,id:'web-'+f.id,enabled:true};
}
const keywordFile = 'argus-keyword-v1.json';
export async function readKeywords() {
  const rows = [];
  let pageToken='';
  do {
    const page = authMode==='password'
      ? await authFetch('/api/drive/list?name='+encodeURIComponent(keywordFile)+(pageToken?'&pageToken='+encodeURIComponent(pageToken):''))
      : await json('files?'+new URLSearchParams({q:`'${config.folderId}' in parents and trashed=false and name='${keywordFile}' and mimeType='application/json'`,
        fields:'nextPageToken,files(id,description)', pageSize:'1000',...(pageToken?{pageToken}:{})}));
    for (const {id,description} of page.files||[]) {
      if (fileId(id) && typeof description === 'string' && description.trim() && description.length <= 120)
        rows.push({id,word:description});
    }
    pageToken=page.nextPageToken||'';
  } while (pageToken);
  return rows;
}
// A separate Drive file per word lets unrelated edits proceed independently.
export async function writeKeyword(id, word) {
  if (id && !fileId(id)) throw new Error('Невідоме ключове слово.');
  if ((!id || word !== null) && (!word?.trim() || word.length > 120))
    throw new Error('Введіть слово або фразу до 120 символів.');
  const auth = await authorizeWrite();
  const metadata = word === null ? {trashed:true} : {description:word};
  if (!id) Object.assign(metadata,{name:keywordFile,mimeType:'application/json',parents:[config.folderId]});
  const path = (id ? 'files/'+id : 'files')+'?fields=id,description,trashed';
  const bytes = await fetchBytes(path,8192,auth,metadata,id?'PATCH':'POST');
  const saved = JSON.parse(new TextDecoder().decode(bytes));
  if (!fileId(saved.id) || (id && saved.id !== id) ||
      (word === null ? !saved.trashed : saved.description !== word || saved.trashed))
    throw new Error('Не вдалося підтвердити зміну. Оновіть список слів.');
  return {id:saved.id,word};
}
export async function readMonitor() {
  await checkFolder();
  const [file,liveFile]=await Promise.all([named('monitor.json'),named('live-health.json')]);
  const live=liveFile?await json('files/'+liveFile.id+'?alt=media'):null;
  if(!file) return live?{stages:[],live,updated_at:live.updated_at}:null;
  const report=await json('files/'+file.id+'?alt=media');
  if(report.format!=='argus-monitor-v1' || !Array.isArray(report.stages)) throw new Error('Невірний звіт моніторингу.');
  return {...report,live};
}
// TV metadata stays in the existing private archive. Media never passes through Drive.
export async function readTvHealth() {
  const file=await named('tv-health.json');
  return file?JSON.parse(new TextDecoder().decode(await fetchBytes('files/'+file.id+'?alt=media',1024*1024))):null;
}
export async function readTvIntelligence() {
  const file=await named('tv-intelligence.json');if(!file)return [];
  const data=JSON.parse(new TextDecoder().decode(await fetchBytes('files/'+file.id+'?alt=media',2*1024*1024)));
  if(data.format!=='argus-tv-intelligence-v1'||!Array.isArray(data.items))throw new Error('Невірний індекс TV Intelligence');
  return data.items.slice(0,500).filter(r=>typeof r.text==='string'&&r.text.length<=4000&&typeof r.channelId==='string'&&Number.isFinite(Date.parse(r.timestamp)));
}
async function tvPreferenceFile(auth) {
  // Per-user root file: never put personal walls in the shared archive folder.
  const params=new URLSearchParams({q:"trashed=false and 'me' in owners and appProperties has { key='argusTV' and value='v1' }",
    pageSize:'2',fields:'files(id,description),nextPageToken'});
  const page=JSON.parse(new TextDecoder().decode(await fetchBytes('files?'+params,32768,auth)));
  if(page.nextPageToken||page.files?.length>1)throw new Error('У Drive є дублікати налаштувань TV; узгодьте їх перед збереженням.');
  return page.files?.[0]||null;
}
export async function loadTvPreferences() {
  const auth=await authorizeWrite(),file=await tvPreferenceFile(auth);
  return file?.description?JSON.parse(file.description):null;
}
export async function saveTvPreferences(preferences) {
  const description=JSON.stringify(preferences);if(description.length>12000)throw new Error('Забагато збережених конфігурацій TV.');
  const auth=await authorizeWrite(),file=await tvPreferenceFile(auth);
  const metadata=file?{description}:{name:'ARGUS TV settings.json',mimeType:'application/json',description,appProperties:{argusTV:'v1'}};
  const path=(file?'files/'+file.id:'files')+'?fields=id,description';
  const result=JSON.parse(new TextDecoder().decode(await fetchBytes(path,32768,auth,metadata,file?'PATCH':'POST')));
  if(!fileId(result.id)||result.description!==description)throw new Error('Не вдалося підтвердити збереження TV.');
  return preferences;
}

// Personal documents live in the signed-in user's My Drive, never the shared archive.
const personalName='argus-user-settings-v1.json';
function verifiedPasswordIdentity(session) {
  if(session.authenticated!==true || typeof session.username!=='string' || !session.username.trim())
    throw Object.assign(new Error('Не вдалося підтвердити обліковий запис.'),{status:401});
  const identity={provider:'password',displayName:session.username.trim(),role:'reader'};
  if(typeof session.email==='string' && session.email.endsWith('@dsns.gov.ua')) identity.emailAddress=session.email;
  return identity;
}
export async function readIdentity() {
  if(authMode==='password') {
    if(!sessionToken || !passwordIdentity || Date.now()>=expires)
      throw Object.assign(new Error('Сеанс завершено. Увійдіть знову.'),{status:401});
    return {...passwordIdentity};
  }
  const [about,folder]=await Promise.all([json('about?fields=user(permissionId,displayName,emailAddress,photoLink)'),
    json('files/'+config.folderId+'?fields=owners(permissionId),capabilities(canAddChildren),trashed')]);
  if(!about.user?.permissionId||folder.trashed)throw new Error('Не вдалося підтвердити обліковий запис.');
  return {...about.user,provider:'google',role:folder.owners?.some(o=>o.permissionId===about.user.permissionId)?'owner':folder.capabilities?.canAddChildren?'editor':'reader'};
}
async function personalFile() {
  const q=new URLSearchParams({q:`'me' in owners and trashed=false and name='${personalName}'`,
    fields:'files(id,description,ownedByMe,shared,version),nextPageToken',pageSize:'2'});
  const r=await json('files?'+q);
  if(r.nextPageToken||r.files?.length>1)throw new Error('Знайдено дублікати особистих налаштувань у Drive.');
  const f=r.files?.[0];
  if(f&&(!f.ownedByMe||f.shared))throw new Error('Особистий файл має бути приватним і належати вам.');
  return f;
}
export async function readPreferences() {
  if(authMode==='password') {
    const key=passwordPreferenceKey((await readIdentity()).displayName);
    try {return readDevicePreferences(window.localStorage,key);}
    catch {return {value:defaults(),version:null};}
  }
  const f=await personalFile();
  return {value:f?validatePreferences(JSON.parse(f.description)):defaults(),version:f?.version||null};
}
export async function savePreferences(value,version) {
  value=validatePreferences(value);
  if(authMode==='password') {
    if(mustChangePassword)throw new Error('Спочатку змініть тимчасовий пароль.');
    const current=generation,key=passwordPreferenceKey((await readIdentity()).displayName);
    if(current!==generation)throw new Error('Сеанс завершено. Увійдіть знову.');
    let storage;
    try {storage=window.localStorage;} catch {throw new Error('Браузер не дозволив зберегти налаштування на цьому пристрої.');}
    return writeDevicePreferences(storage,key,value,version,crypto.randomUUID());
  }
  const auth=await authorizeWrite();
  const f=await personalFile();
  if((f?.version||null)!==version)throw new Error('Налаштування змінені в іншій вкладці. Оновіть сторінку.');
  const description=JSON.stringify(value);
  const result=JSON.parse(new TextDecoder().decode(await fetchBytes('files'+(f?'/'+f.id:'')+'?fields=id,version',4096,auth,
    f?{description}:{name:personalName,mimeType:'application/json',description},f?'PATCH':'POST')));
  const saved=await personalFile();
  if(saved?.id!==result.id||saved.description!==description)throw new Error('Запис не підтверджено. Оновіть налаштування.');
  return {value,version:saved.version};
}
export async function readControlState() {
  const identity=await readIdentity();
  if(identity.role!=='owner')throw Object.assign(new Error('Потрібні права власника архіву.'),{status:403});
  const file=await named('control-locator.json');
  if(!file)return null;
  const locator=await json('files/'+file.id+'?alt=media');
  if(locator.format!=='argus-control-locator-v1'||!fileId(locator.id))throw new Error('Непідтримуваний покажчик керування.');
  const metadata=await json('files/'+locator.id+'?fields=ownedByMe,shared,trashed');
  if(!metadata.ownedByMe||metadata.shared||metadata.trashed)throw new Error('Стан керування має бути приватним файлом власника.');
  const value=await json('files/'+locator.id+'?alt=media');
  if(value.format!=='argus-control-state-v1')throw new Error('Непідтримуваний стан керування.');
  return value;
}
export async function submitControl(command) {
  const identity=await readIdentity();
  if(identity.role!=='owner')throw Object.assign(new Error('Лише власник архіву може змінювати системні параметри.'),{status:403});
  const auth=await authorizeWrite();
  const description=JSON.stringify({format:'argus-control-command-v1',...command});
  if(description.length>16000)throw new Error('Команда завелика.');
  const bytes=await fetchBytes('files?fields=id,description',20000,auth,{name:'argus-control-command-v1.json',
    mimeType:'application/json',parents:[config.folderId],description});
  const result=JSON.parse(new TextDecoder().decode(bytes));
  if(!fileId(result.id)||result.description!==description)throw new Error('Передавання команди не підтверджено.');
  // Receipt is NOT application: the UI must wait for the worker's durable result.
  return result.id;
}
async function readLegacyAnalysis(snapshot) {
  const current=generation;
  if(!snapshot) return null;
  const pointerFile = await named('typesafe-catalog.json');
  if (!pointerFile) return null;
  const pointer = await json('files/'+pointerFile.id+'?alt=media');
  const {readAnalysisArtifact,validateAnalysisPointer}=await import('./typesafe-artifact.mjs');
  if(current!==generation) throw new Error('Сеанс завершено.');
  validateAnalysisPointer(pointer);
  let result=analysisCache?.digest===pointer.sha256?analysisCache.raw:null;
  if(!result) result=await readAnalysisArtifact(pointer,(id,limit)=>{
    if(current!==generation) throw new Error('Сеанс завершено.');
    return fetchBytes('files/'+id+'?alt=media',limit);
  },checksum);
  if(result.snapshot_sha256!==pointer.snapshot_sha256) throw new Error('Індекс аналітики посилається на іншу версію архіву.');
  if(analysisCache?.digest===pointer.sha256 && analysisCache.snapshot===snapshot) return analysisCache.value;
  const analysis=await analysisForArchive(result,snapshot,checksum);
  if(current!==generation) throw new Error('Сеанс завершено.');
  analysisCache={digest:pointer.sha256,raw:result,snapshot,value:analysis};
  return analysis;
}
export async function readAnalysis(snapshot=cached?.value,{signal,onVerified}={}) {
  if (!snapshot) return null;
  const current=generation;
  // An access denial must stop the other reader before it publishes scores
  // or adds evidence to a partial snapshot.
  const stop=new AbortController();
  signal=signal?AbortSignal.any([signal,stop.signal]):stop.signal;
  signal.throwIfAborted();
  let base=null, live=null, readError;
  const failed=error=>{
    signal.throwIfAborted();
    // A 401 clears the session synchronously. Its sibling may observe the
    // generation change before the original request finishes reading its error.
    if(current!==generation && !token && !sessionToken && ![401,403].includes(error?.status))
      error=Object.assign(new Error('Сеанс завершено.'),{status:401});
    if(current!==generation || [401,403].includes(error?.status) || error?.name==='AbortError'){
      stop.abort(error);
      throw error;
    }
    readError??=error;
  };
  const combined=()=>{
    if(!base)return live;
    if(!live)return base;
    const assessments=Object.assign(Object.create(null),base.assessments);
    for(const [id,row] of Object.entries(live.assessments))
      if(!(Date.parse(assessments[id]?.updated_at)>Date.parse(row.updated_at)))assessments[id]=row;
    return {...base,...live,assessments,reports:[],updated_at:
      Date.parse(base.updated_at)>Date.parse(live.updated_at)?base.updated_at:live.updated_at};
  };
  const publish=()=>{
    signal.throwIfAborted();
    if(current!==generation)throw new Error('Сеанс завершено.');
    if(!onVerified)return;
    const value=combined();if(value)onVerified(readError?{...value,incomplete:true}:value);
  };
  // Small receipt-verified scores must not wait for a large historical catalog.
  await Promise.all([
    readLegacyAnalysis(snapshot).then(value=>{base=value;publish();},failed),
    readVerifiedScores(snapshot,null,current,signal,value=>{live=value;publish();})
      .then(value=>{live=value;publish();},failed),
  ]);
  signal.throwIfAborted();
  if(current!==generation)throw new Error('Сеанс завершено.');
  const value=combined();
  if(readError){
    if(!value)throw readError;
    return {...value,incomplete:true};
  }
  return value;
}
async function readVerifiedScores(snapshot,base,current,signal,onVerified) {
  if(current!==generation)throw new Error('Сеанс завершено.');
  const files=[], seen=new Set(), cache=scoreCache, pending=scoreReads;
  let token='';
  do {
    signal?.throwIfAborted();
    if(seen.has(token)) throw new Error('Повтор сторінки оцінок TypeSafe.');
    seen.add(token);
    const next=token?{pageToken:token}:{};
    const page=authMode==='password'
      ? await authFetch('/api/drive/score-page?'+new URLSearchParams(next)).catch(error=>{
        // During a rolling upgrade the existing auth service still serves the legacy catalog.
        if(error.status===404 && !token)return {files:[]};
        throw error;
      })
      : await json('files?'+new URLSearchParams({
        q:`'${config.folderId}' in parents and trashed=false and name contains 'typesafe-score-'`,
        fields:'nextPageToken,incompleteSearch,files(id,name,createdTime,owners(permissionId),lastModifyingUser(permissionId),sha256Checksum)',
        pageSize:'200',...next}));
    if(!Array.isArray(page.files)||page.incompleteSearch)throw new Error('Неповний перелік оцінок TypeSafe.');
    files.push(...page.files);token=page.nextPageToken;
  } while(token);
  if(current!==generation)throw new Error('Сеанс завершено.');
  if(!files.some(f=>f.name?.startsWith('typesafe-score-')))return base;
  const root=await json('files/'+config.folderId+'?fields=owners(permissionId)');
  const owners=new Set(root.owners?.map(owner=>owner.permissionId).filter(Boolean));
  const trusted=files.filter(file=>fileId(file.id) && /^[a-f0-9]{64}$/.test(file.sha256Checksum) &&
    /^typesafe-score-[a-f0-9]{64}-[a-f0-9]{64}\.json$/.test(file.name) &&
    file.name.endsWith('-'+file.sha256Checksum+'.json') &&
    file.owners?.some(o=>owners.has(o.permissionId)) && owners.has(file.lastModifyingUser?.permissionId))
    // Start with recent receipts when Drive supplies a creation timestamp.
    // This is a scheduling hint only. Each score still needs its own digest,
    // exact post revision and authenticated score timestamp.
    .sort((a,b)=>(Date.parse(b.createdTime)||0)-(Date.parse(a.createdTime)||0)||a.name.localeCompare(b.name));
  if(!trusted.length)return base;
  const key=trusted.map(f=>f.name).join('/');
  if(current===generation && combinedScores?.key===key && combinedScores.snapshot===snapshot && combinedScores.base===base)
    return combinedScores.value;
  const byId=new Map(snapshot.items.map(p=>[p.id,p]));
  const recovered=new Map();
  const assessments=Object.assign(Object.create(null),base?.assessments);
  let updated=base?.updated_at||'', applied=false, fileError;
  const partial={...base,format:'argus-typesafe-v1',snapshot_sha256:snapshot.snapshot_sha256,assessments,reports:[],updated_at:updated};
  const assertActive=()=>{
    signal?.throwIfAborted();
    if(current!==generation)throw new Error('Сеанс завершено.');
  };
  // A workspace refresh and the report preview can request the same file at
  // the same time. Share only its read within this session. Each caller owns
  // its cancellation, archive checks, and publication of the result.
  function fetchScore(f){
    if(cache.has(f.name))return cache.get(f.name);
    const id=f.id+'/'+f.name;
    if(!pending.has(id)){
      const reading=fetchBytes('files/'+f.id+'?alt=media',1024*1024).then(async bytes=>{
        if(current!==generation)throw new Error('Сеанс завершено.');
        if(await checksum(bytes)!==f.sha256Checksum)throw new Error('Змінилися дані оцінки TypeSafe.');
        const score=JSON.parse(new TextDecoder('utf-8',{fatal:true}).decode(bytes));
        if(!score || typeof score!=='object' || Array.isArray(score))throw new Error('Невірний формат оцінки TypeSafe.');
        return score;
      }).finally(()=>pending.delete(id));
      pending.set(id,reading);
    }
    return pending.get(id);
  }
  // Overlap bounded Drive reads, never their effects on recovered posts.
  // A slow response must not decide the winner of a revision tie.
  async function* verifiedFiles(){
    const width=4;
    for(let i=0;i<trusted.length;i+=width){
      assertActive();
      const batch=trusted.slice(i,i+width);
      const results=await Promise.allSettled(batch.map(fetchScore));
      const denied=results.find(r=>r.status==='rejected' && ([401,403].includes(r.reason?.status) || r.reason?.name==='AbortError'));
      if(denied)throw denied.reason;
      assertActive();
      for(const [j,result] of results.entries()){
        assertActive();
        if(result.status==='rejected'){
          // Receipts are independently authenticated. Retry this file on the
          // next read without suppressing valid scores later in the list.
          fileError??=result.reason;
          partial.incomplete=true;
          continue;
        }
        cache.set(batch[j].name,result.value);
        yield result.value;
      }
    }
  }
  for await(const score of verifiedFiles()){
    assertActive();
    const scoreTime=Date.parse(score.updated_at);
    if(score.version!=='argus-dsns-v1' || !score.assessments || !Number.isFinite(scoreTime))continue;
    let post=byId.get(score.post_id), original=null;
    if(score.archive_row){
      const row=score.archive_row;
      try{validateSnapshot({items:[row],packages:[]});}catch{continue;}
      if(row.id!==score.post_id || row.sample || await rowChecksum(row,checksum)!==score.content_sha256)continue;
      original=row;
      const prior=recovered.get(row.id);
      if(prior && scoreTime<prior.time)continue;
      if(prior && scoreTime===prior.time && (prior.ambiguous || prior.sha!==score.content_sha256)){
        // Equal-time different revisions provide no ordering proof. Withdraw
        // this read's recovered row and score until a strictly newer receipt.
        signal?.throwIfAborted();
        if(current!==generation)throw new Error('Сеанс завершено.');
        if(!prior.ambiguous){
          const at=snapshot.items.indexOf(prior.row);if(at>=0)snapshot.items.splice(at,1);
          byId.delete(row.id);delete assessments[row.id];
          recovered.set(row.id,{...prior,ambiguous:true});
          onVerified?.(partial);applied=true;
        }
        continue;
      }
      // A partial preview may omit today's assessed post. Keep the exact owner-
      // published row; only a newer receipt may replace a row recovered here.
      // Rows present before this read remain authoritative and unchanged.
      if((!post || (prior && scoreTime>prior.time)) && snapshot.partial===true){
        const ids=p=>[p.id,...(Array.isArray(p.identity_aliases)?p.identity_aliases:[])].filter(id=>typeof id==='string' && id.trim());
        const identities=new Set(ids(row));
        if(snapshot.items.some(item=>item!==prior?.row && item.platform===row.platform && ids(item).some(id=>identities.has(id))))continue;
        signal?.throwIfAborted();
        if(current!==generation)throw new Error('Сеанс завершено.');
        const at=prior?snapshot.items.indexOf(prior.row):-1;
        if(at>=0)snapshot.items[at]=row;else snapshot.items.push(row);
        byId.set(row.id,row);post=row;
        recovered.set(row.id,{row,time:scoreTime,sha:score.content_sha256,ambiguous:false});
      }
    }
    if(!post)continue;
    const projected=projectedRow(post);
    if((projected?.full??await rowChecksum(post,checksum))!==score.content_sha256 &&
      (!original || (projected?.stable??await rowChecksum(assessmentContent(post),checksum))!==await rowChecksum(assessmentContent(original),checksum)))continue;
    if(!Number.isFinite(scoreTime) || Date.parse(assessments[post.id]?.updated_at)>scoreTime)continue;
    if(Date.parse(assessments[post.id]?.updated_at)===scoreTime && assessments[post.id].archive_row && !score.archive_row)continue;
    signal?.throwIfAborted();
    if(current!==generation)throw new Error('Сеанс завершено.');
    assessments[post.id]={...score,status:'completed'};
    if(!updated || scoreTime>Date.parse(updated))updated=score.updated_at;
    partial.updated_at=updated;
    onVerified?.(partial);
    applied=true;
  }
  assertActive();
  const value=applied?{...base,format:'argus-typesafe-v1',snapshot_sha256:snapshot.snapshot_sha256,
    assessments,reports:[],updated_at:updated}:base;
  if(fileError){
    if(!value)throw fileError;
    return {...value,incomplete:true};
  }
  combinedScores={key,base,snapshot,value};
  return value;
}
// A compact view supplies revision digests for TypeSafe. Require the
// folder owner's publication and SHA, in addition to the usual session check.
const analyticsSessions=new WeakMap();
export async function readAnalyticsView(previous=null,onPointer=null,wantRows=()=>true){
  const current=generation;
  const active=()=>{if(current!==generation)throw new Error('Сеанс завершено.');};
  if(analyticsSessions.get(previous?.items)!==current)previous=null;
  const file=await named('analytics-view.json');
  active();
  if(!file)return null;
  if(!fileId(file.id))throw new Error('Некоректний індекс аналітики.');
  const [folder,metadata,bytes]=await Promise.all([
    json('files/'+config.folderId+'?fields=owners(permissionId)'),
    json('files/'+file.id+'?fields=owners(permissionId),lastModifyingUser(permissionId),sha256Checksum'),
    fetchBytes('files/'+file.id+'?alt=media',32768),
  ]);
  active();
  const owners=new Set(folder.owners?.map(v=>v.permissionId).filter(Boolean));
  if(!owners.has(metadata.lastModifyingUser?.permissionId)||!metadata.owners?.some(v=>owners.has(v.permissionId))||
    await checksum(bytes)!==metadata.sha256Checksum)throw new Error('Не підтверджено публікацію аналітики.');
  const p=JSON.parse(new TextDecoder('utf-8',{fatal:true}).decode(bytes));
  validateViewPointer(p);
  active();
  const viewDigest=metadata.sha256Checksum;
  if(previous){
    if(p.live_sequence<previous.liveSequence || (p.live_sequence===previous.liveSequence&&p.live_sha256!==previous.live_sha256) ||
       Date.parse(p.generated_at)<Date.parse(previous.updated_at))throw new Error('Застаріла версія аналітики.');
    if(previous.viewDigest===viewDigest)return previous;
  }
  const readPart=async(id,limit)=>{
    active();
    const data=await fetchBytes('files/'+id+'?alt=media',limit);
    active();
    return data;
  };
  const fetchOverview=async ref=>{
    active();
    if(!p.overview||ref?.id!==p.overview.id||ref.sha256!==p.overview.sha256)
      throw new Error('Невідомий файл огляду аналітики.');
    const data=await readPart(p.overview.id,1024*1024);
    if(await checksum(data)!==p.overview.sha256)throw new Error('Не вдалося перевірити огляд аналітики.');
    active();
    const value=await parseJson(new TextDecoder('utf-8',{fatal:true}).decode(data));
    active();
    return value;
  };
  await onPointer?.(structuredClone(p),current,fetchOverview);
  active();
  // Feed prefetch is limited to the small, verified overview.
  if(!wantRows())return undefined;
  const snapshot=p.format==='argus-analytics-view-v2'
    ? await decodeAnalyticsParts(p,readPart,checksum,previous,active)
    : await decodeAnalyticsView(p,await readPart(p.id,MAX_INDEX),checksum);
  active();
  analyticsSessions.set(snapshot.items,current);
  return {...snapshot,viewDigest};
}

export async function readPublishedAnalytics(snapshot) {
  const current=generation;
  const file=await named('analytics-catalog.json');
  if(!file)return null;
  const pointer=await json('files/'+file.id+'?alt=media');
  if(pointer.format!=='argus-analytics-catalog-v1' || !fileId(pointer.id) || !/^[a-f0-9]{64}$/.test(pointer.sha256))
    throw new Error('Пошкоджений snapshot статистики.');
  if(pointer.base_sha256!==snapshot.snapshot_sha256 || pointer.live_sequence!==(snapshot.liveSequence||snapshot.live_checkpoint?.last||0) ||
     pointer.live_sha256!==(snapshot.live_sha256||snapshot.live_checkpoint?.sha||null))return null;
  if(descriptiveCache?.digest===pointer.sha256)return descriptiveCache.value;
  const bytes=await fetchBytes('files/'+pointer.id+'?alt=media',MAX_INDEX);
  if(await checksum(bytes)!==pointer.sha256)throw new Error('Не збігається контрольна сума статистики.');
  const value=JSON.parse(new TextDecoder().decode(bytes));
  if(value.format!=='argus-analytics-v1' || !value.summaries || value.base_sha256!==pointer.base_sha256 || value.live_sequence!==pointer.live_sequence || value.live_sha256!==pointer.live_sha256)
    throw new Error('Неповний snapshot статистики.');
  if(current!==generation)throw new Error('Сеанс завершено.');
  descriptiveCache={digest:pointer.sha256,value};return value;
}
export async function checksum(bytes) {
  return Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',bytes)),b=>b.toString(16).padStart(2,'0')).join('');
}
export async function attachment(file,preview=false) {
  if(!fileId(file.drive_id) || file.size>MAX_MEDIA) throw new Error('Для файла понад 100 МіБ скористайтеся Google Drive.');
  const current=generation;
  const bytes=await fetchBytes('files/'+file.drive_id+'?alt=media',Math.min(MAX_MEDIA,file.size));
  if(bytes.length!==file.size || await checksum(bytes)!==file.sha256) throw new Error('Не збігається контрольна сума вкладення.');
  if(current!==generation) throw new Error('Сеанс завершено.');
  let type='application/octet-stream';
  if(preview) {
    if(bytes[0]===137 && bytes[1]===80 && bytes[2]===78 && bytes[3]===71) type='image/png';
    else if(bytes[0]===255 && bytes[1]===216 && bytes[2]===255) type='image/jpeg';
    else if(new TextDecoder().decode(bytes.slice(4,8))==='ftyp') type='video/mp4';
    else if(new TextDecoder().decode(bytes.slice(0,6))==='WEBVTT') type='text/vtt';
  }
  const url=URL.createObjectURL(new Blob([bytes],{type})); urls.add(url);
  return {url,type};
}
export function release(url) {if(urls.delete(url)) URL.revokeObjectURL(url);}
