/** Server-held Google Drive read access for password sessions. Token never leaves the server. */
import {Buffer} from 'node:buffer';

const TOKEN_URL = 'https://oauth2.googleapis.com/token';
const DRIVE = 'https://www.googleapis.com/drive/v3/';
const MAX_INDEX = 20 * 1024 * 1024;
const MAX_MEDIA = 100 * 1024 * 1024;
const FILE_ID = /^[A-Za-z0-9_-]{10,200}$/;

// Do not log response bodies, access tokens, file IDs, or upstream exception text.
function upstreamError(stage, status) {
  console.warn('argus_drive_upstream_error', stage, status || 'transport');
  return Object.assign(new Error(stage), {status: 502});
}


// Only the OAuth credential changes lifetime; folder authorization is request-local.
// Keep one cache slot per isolate. Configuration rotation replaces the slot; an
// older in-flight refresh can complete only in its old, detached entry.
let oauthSlot;
function credentialCache(oauth) {
  const config = [oauth.client_id, oauth.client_secret, oauth.refresh_token];
  if (!oauthSlot || config.some((value,index)=>value!==oauthSlot.config[index])) {
    oauthSlot = {config, credential:null, pending:null};
  }
  return oauthSlot;
}

async function requestCredential(entry) {
  const [client_id,client_secret,refresh_token]=entry.config;
  const body = new URLSearchParams({client_id,client_secret,refresh_token,grant_type:'refresh_token'});
  let response;
  try {
    response = await fetch(TOKEN_URL, {
      method: 'POST',
      headers: {'Content-Type': 'application/x-www-form-urlencoded'},
      body: body.toString(),
      redirect: 'error',
      signal: AbortSignal.timeout(6000),
    });
  } catch {
    throw upstreamError('drive_token_transport');
  }
  if (!response.ok) {
    await response.body?.cancel().catch(()=>{});
    throw upstreamError('drive_token_status', response.status);
  }
  let data;
  try {
    data = await response.json();
  } catch {
    throw upstreamError('drive_token_payload');
  }
  const ttl = Number(data?.expires_in) * 1000;
  if (typeof data?.access_token !== 'string' || !/^[^\s]+$/.test(data.access_token) ||
      !Number.isSafeInteger(ttl) || ttl <= 0) throw upstreamError('drive_token_payload');
  const expires = Date.now() + ttl - Math.min(60000, Math.floor(ttl/10));
  return {token:data.access_token,expires};
}

export class DriveReader {
  constructor({oauth, folderId}) {
    this.oauth = credentialCache(typeof oauth === 'string' ? JSON.parse(oauth) : oauth);
    this.folderId = folderId;
    this.known = new Set();
  }

  async credential() {
    const entry=this.oauth;
    if (entry.credential && Date.now() < entry.credential.expires) return entry.credential;
    if (!entry.pending) entry.pending=requestCredential(entry).then(credential=>{
      entry.credential=credential;
      return credential;
    }).finally(()=>{entry.pending=null;});
    return entry.pending;
  }

  async access() {
    return (await this.credential()).token;
  }

  async fetchDrive(path, limit = MAX_INDEX, signal = AbortSignal.timeout(14000), bounded = false) {
    const credential = await this.credential();
    let response;
    for (let attempt = 0; attempt < 2; attempt++) {
      try {
        response = await fetch(DRIVE + path, {
          headers: {Authorization: 'Bearer ' + credential.token, 'Cache-Control': 'no-store'},
          cache: 'no-store',
          redirect: 'error',
          signal,
        });
      } catch {
        if (attempt === 0 && !signal.aborted) continue;
        throw upstreamError('drive_get_transport');
      }
      if (response.status >= 500 && attempt === 0 && !signal.aborted) {
        await response.body?.cancel().catch(() => {});
        continue;
      }
      break;
    }
    if (response.status >= 500 || response.status === 401) {
      if (response.status === 401 && this.oauth.credential === credential) this.oauth.credential = null;
      await response.body?.cancel().catch(()=>{});
      // A rejected upstream credential is not a browser-session failure.
      throw upstreamError('drive_get_status', response.status);
    }
    if (!response.ok) {
      throw Object.assign(new Error(response.status === 404 ? 'not_found' : 'drive_read_failed'), {status: response.status});
    }
    const length = Number(response.headers.get('Content-Length') || 0);
    if (length > limit) {
      await response.body?.cancel().catch(()=>{});
      throw Object.assign(new Error('too_large'), {status: 413});
    }
    let bytes;
    try {
      if (bounded && response.body) {
        const reader=response.body.getReader();
        const chunks=[];
        let total=0;
        try {
          while(true){
            const {done,value}=await reader.read();
            if(done)break;
            total+=value.byteLength;
            if(total>limit){
              await reader.cancel().catch(()=>{});
              throw Object.assign(new Error('too_large'),{status:413});
            }
            chunks.push(value);
          }
          bytes=Buffer.concat(chunks,total);
        } finally {reader.releaseLock();}
      } else bytes = Buffer.from(await response.arrayBuffer());
    } catch (error) {
      if(error?.status===413)throw error;
      throw upstreamError('drive_read_transport');
    }
    if (bytes.length > limit) throw Object.assign(new Error('too_large'), {status: 413});
    return {bytes, contentType: response.headers.get('Content-Type') || 'application/octet-stream'};
  }

  async assertFolder() {
    const {bytes} = await this.fetchDrive(`files/${this.folderId}?fields=id,mimeType,trashed`, 4096);
    const root = JSON.parse(bytes.toString('utf8'));
    if (root.trashed || root.mimeType !== 'application/vnd.google-apps.folder') {
      throw Object.assign(new Error('folder_unavailable'), {status: 404});
    }
    this.known.add(this.folderId);
  }

  async named(name, limit=MAX_INDEX) {
    if (!/^[A-Za-z0-9._-]{1,120}$/.test(name)) throw Object.assign(new Error('bad_name'), {status: 400});
    const params = new URLSearchParams({
      q: `'${this.folderId}' in parents and trashed=false and name='${name}'`,
      pageSize: '2',
      fields: 'files(id,size,version,name,mimeType),nextPageToken',
    });
    const {bytes} = await this.fetchDrive('files?' + params, limit, undefined, limit<MAX_INDEX);
    const result = JSON.parse(bytes.toString('utf8'));
    if (result.files?.length > 1 || result.nextPageToken) {
      throw Object.assign(new Error('duplicate_index'), {status: 409});
    }
    const file = result.files?.[0] || null;
    if (file?.id) this.known.add(file.id);
    return file;
  }

  async ensureInFolder(id, signal) {
    if (!FILE_ID.test(id)) throw Object.assign(new Error('bad_id'), {status: 400});
    if (this.known.has(id) || id === this.folderId) return;
    const {bytes} = await this.fetchDrive(`files/${id}?fields=id,parents,trashed`, 4096, signal);
    const meta = JSON.parse(bytes.toString('utf8'));
    if (meta.trashed || !Array.isArray(meta.parents) || !meta.parents.includes(this.folderId)) {
      throw Object.assign(new Error('forbidden_file'), {status: 403});
    }
    this.known.add(id);
  }

  async media(id, limit=MAX_MEDIA, {bounded=false}={}) {
    // The parent lookup, body fetch, and its retry share the same wall time.
    const signal = AbortSignal.timeout(14000);
    await this.ensureInFolder(id, signal);
    return this.fetchDrive(`files/${id}?alt=media`, limit, signal, bounded);
  }

  async metadata(id, fields = 'id,name,size,version,mimeType') {
    const signal = AbortSignal.timeout(14000);
    await this.ensureInFolder(id, signal);
    const {bytes} = await this.fetchDrive(`files/${id}?fields=${encodeURIComponent(fields)}`, 8192, signal);
    return JSON.parse(bytes.toString('utf8'));
  }

  async scorePage(token) {
    const params = new URLSearchParams({
      q: `'${this.folderId}' in parents and trashed=false and name contains 'typesafe-score-'`,
      pageSize:'200', fields:'nextPageToken,incompleteSearch,files(id,name,owners(permissionId),lastModifyingUser(permissionId),sha256Checksum)',
      ...(token ? {pageToken:token} : {})
    });
    const {bytes} = await this.fetchDrive('files?'+params, 512*1024);
    return JSON.parse(bytes.toString('utf8'));
  }

  async listByName(name, pageToken = '') {
    if (!/^[A-Za-z0-9._-]{1,120}$/.test(name)) throw Object.assign(new Error('bad_name'), {status: 400});
    const params = new URLSearchParams({
      q: `'${this.folderId}' in parents and trashed=false and name='${name}' and mimeType='application/json'`,
      orderBy: 'createdTime',
      pageSize: '1000',
      fields: 'nextPageToken,files(id,description,createdTime,name)',
    });
    if (pageToken) params.set('pageToken', pageToken);
    const {bytes} = await this.fetchDrive('files?' + params, MAX_INDEX);
    const page = JSON.parse(bytes.toString('utf8'));
    for (const file of page.files || []) if (file.id) this.known.add(file.id);
    return page;
  }
}

/** Fixture reader used when ARGUS_DRIVE_OAUTH is unset (local verification only). */
export class FixtureDriveReader {
  constructor(root, folderId = 'fixture-folder') {
    this.root = root;
    this.folderId = folderId;
    this.files = new Map();
  }

  async load() {
    const {readdir, readFile} = await import('node:fs/promises');
    const {join} = await import('node:path');
    this.byName = new Map();
    this.byId = new Map();
    for (const name of await readdir(this.root)) {
      const bytes = await readFile(join(this.root, name));
      let id = 'id' + name.replace(/[^A-Za-z0-9_-]/g, '').padEnd(10, '0').slice(0, 40);
      if (name.startsWith('snapshot-') && name.endsWith('.json')) {
        id = name.slice('snapshot-'.length, -'.json'.length);
      }
      const row = {id, name, bytes};
      this.byName.set(name, row);
      this.byId.set(id, row);
    }
    return this;
  }

  async assertFolder() { return; }
  async named(name) {
    const file = this.byName.get(name);
    return file ? {id: file.id, size: file.bytes.length, version: '1', name} : null;
  }
  async media(id) {
    const file = this.byId.get(id);
    if (!file) throw Object.assign(new Error('not_found'), {status: 404});
    return {bytes: file.bytes, contentType: 'application/json'};
  }
  async metadata(id) {
    const file = this.byId.get(id);
    if (!file) throw Object.assign(new Error('not_found'), {status: 404});
    return {id, name: file.name, size: file.bytes.length, version: '1'};
  }
  async listByName(name) {
    const file = this.byName.get(name);
    return {files: file ? [{id: file.id, description: '', createdTime: new Date().toISOString(), name}] : []};
  }
}

