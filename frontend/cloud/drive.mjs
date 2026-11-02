import {fileId,validateCatalog,readSnapshot} from './catalog.mjs';
import {validateAnalysis} from './analysis.mjs';
const MAX_INDEX=20*1024*1024, MAX_MEDIA=100*1024*1024;
const scope='https://www.googleapis.com/auth/drive.readonly';
const api='https://www.googleapis.com/drive/v3/';
let token='', expires=0, generation=0, oauth, cached=null;
const controllers=new Set(), urls=new Set();
const config=window.ARGUS_CLOUD_CONFIG || {};
export const ready = /^[\w-]+\.apps\.googleusercontent\.com$/.test(config.clientId || '') && fileId(config.folderId);
export const secure = window.isSecureContext && (location.protocol==='https:' || ['localhost','127.0.0.1'].includes(location.hostname));
export function prepareSignIn() {
  if(!secure) return Promise.reject(new Error('Для входу потрібне HTTPS-з’єднання. Власник завершує налаштування сертифіката сайту.'));
  if(!ready) return Promise.reject(new Error('Власник ще не підключив сховище Argus.'));
  if(window.google?.accounts?.oauth2) return Promise.resolve();
  return new Promise((resolve,reject)=>{
    const script=document.createElement('script');script.src='https://accounts.google.com/gsi/client';script.async=true;
    const timeout=setTimeout(()=>reject(new Error('Google-вхід не завантажився. Оновіть сторінку.')),15000);
    script.onload=()=>{clearTimeout(timeout);resolve();};
    script.onerror=()=>{clearTimeout(timeout);reject(new Error('Не вдалося завантажити Google-вхід. Оновіть сторінку.'));};
    document.head.append(script);
  });
}
export function clearSession() {
  token=''; expires=0; generation++; cached=null;
  for (const c of controllers) c.abort(); controllers.clear();
  for (const url of urls) URL.revokeObjectURL(url); urls.clear();
}
export function signIn() {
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
        token=result.access_token;
        expires=Date.now()+Number(result.expires_in || 3600)*1000-30000;
        resolve();
      },error_callback:()=>reject(new Error('Вхід Google скасовано або вікно заблоковано.'))});
    oauth.requestAccessToken({prompt:'select_account'});
  });
}
async function fetchBytes(path,limit) {
  if (!token || Date.now()>=expires) { clearSession(); throw Object.assign(new Error('Сеанс завершено. Увійдіть знову.'),{status:401}); }
  const controller=new AbortController(), current=generation;
  controllers.add(controller);
  const timeout=setTimeout(()=>controller.abort(),90000);
  try {
    const response=await fetch(api+path,{headers:{Authorization:'Bearer '+token},cache:'no-store',
      credentials:'omit',redirect:'error',referrerPolicy:'no-referrer',signal:controller.signal});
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
  } finally { clearTimeout(timeout); controllers.delete(controller); }
}
const json=async path=>JSON.parse(new TextDecoder().decode(await fetchBytes(path,MAX_INDEX)));
async function named(name) {
  // Folder and fixed object names only. Do not enumerate the user's other files.
  const params=new URLSearchParams({q:`'${config.folderId}' in parents and trashed=false and name='${name}'`,
    pageSize:'2',fields:'files(id,size,version),nextPageToken'});
  const result=await json('files?'+params);
  if (result.files?.length>1 || result.nextPageToken) throw new Error('У сховищі дубльований індекс. Зверніться до власника.');
  return result.files?.[0] || null;
}
async function checkFolder() {
  const root=await json('files/'+config.folderId+'?fields=id,mimeType,trashed');
  if(root.trashed || root.mimeType!=='application/vnd.google-apps.folder') throw new Error('Папка архіву недоступна.');
}
export async function readArchive() {
  const current=generation;
  await checkFolder();
  const catalogFile=await named('catalog.json');
  if(!catalogFile) return {items:[],packages:[],updated_at:null};
  if(current===generation && catalogFile.version && cached?.id===catalogFile.id && cached.version===catalogFile.version)
    return cached.value;
  const catalog=validateCatalog(await json('files/'+catalogFile.id+'?alt=media'));
  if(current!==generation) throw new Error('Сеанс завершено.');
  if(cached?.sha===catalog.snapshot_sha256 && cached.id===catalogFile.id) return cached.value;
  const value=await readSnapshot(catalog,(id,limit)=>{
    if(current!==generation) throw new Error('Сеанс завершено.');
    return fetchBytes('files/'+id+'?alt=media',limit);
  },checksum);
  if(current!==generation) throw new Error('Сеанс завершено.');
  cached={sha:catalog.snapshot_sha256,id:catalogFile.id,version:catalogFile.version,value};
  return value;
}
export async function readMonitor() {
  await checkFolder();
  const file=await named('monitor.json');
  if(!file) return null;
  const report=await json('files/'+file.id+'?alt=media');
  if(report.format!=='argus-monitor-v1' || !Array.isArray(report.stages)) throw new Error('Невірний звіт моніторингу.');
  return report;
}
export async function readAnalysis() {
  const pointerFile = await named('typesafe-catalog.json');
  if (!pointerFile) return null;
  const pointer = await json('files/'+pointerFile.id+'?alt=media');
  if (pointer.format !== 'argus-typesafe-catalog-v1' || !fileId(pointer.id) || !/^[a-f0-9]{64}$/.test(pointer.sha256))
    throw new Error('Пошкоджений індекс аналітики.');
  // Never attach stale assessments to a newly collected/edited publication.
  if (!cached || pointer.snapshot_sha256 !== cached.sha) return null;
  const bytes = await fetchBytes('files/'+pointer.id+'?alt=media',MAX_INDEX);
  if (await checksum(bytes) !== pointer.sha256) throw new Error('Не збігається контрольна сума аналітики.');
  const result = validateAnalysis(JSON.parse(new TextDecoder().decode(bytes)));
  if (result.snapshot_sha256 !== cached.sha) return null;
  return result;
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
