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

export class DriveReader {
  constructor({oauth, folderId}) {
    this.oauth = typeof oauth === 'string' ? JSON.parse(oauth) : oauth;
    this.folderId = folderId;
    this.accessToken = '';
    this.expires = 0;
    this.known = new Set();
  }

  async access() {
    if (this.accessToken && Date.now() < this.expires) return this.accessToken;
    const body = new URLSearchParams({
      client_id: this.oauth.client_id,
      client_secret: this.oauth.client_secret,
      refresh_token: this.oauth.refresh_token,
      grant_type: 'refresh_token',
    });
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
    if (!response.ok) throw upstreamError('drive_token_status', response.status);
    let data;
    try {
      data = await response.json();
    } catch {
      throw upstreamError('drive_token_payload');
    }
    if (typeof data?.access_token !== 'string' || !data.access_token) {
      throw upstreamError('drive_token_payload');
    }
    this.accessToken = data.access_token;
    this.expires = Date.now() + (Number(data.expires_in || 3600) - 60) * 1000;
    return this.accessToken;
  }

  async fetchDrive(path, limit = MAX_INDEX) {
    const token = await this.access();
    let response;
    for (let attempt = 0; attempt < 2; attempt++) {
      try {
        response = await fetch(DRIVE + path, {
          headers: {Authorization: 'Bearer ' + token, 'Cache-Control': 'no-store'},
          cache: 'no-store',
          redirect: 'error',
        });
      } catch {
        if (attempt === 0) continue;
        throw upstreamError('drive_get_transport');
      }
      if (response.status >= 500 && attempt === 0) {
        await response.body?.cancel().catch(() => {});
        continue;
      }
      break;
    }
    if (response.status >= 500 || response.status === 401) {
      // A rejected upstream credential is not a browser-session failure.
      throw upstreamError('drive_get_status', response.status);
    }
    if (!response.ok) {
      throw Object.assign(new Error(response.status === 404 ? 'not_found' : 'drive_read_failed'), {status: response.status});
    }
    const length = Number(response.headers.get('Content-Length') || 0);
    if (length > limit) throw Object.assign(new Error('too_large'), {status: 413});
    let bytes;
    try {
      bytes = Buffer.from(await response.arrayBuffer());
    } catch {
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

  async named(name) {
    if (!/^[A-Za-z0-9._-]{1,120}$/.test(name)) throw Object.assign(new Error('bad_name'), {status: 400});
    const params = new URLSearchParams({
      q: `'${this.folderId}' in parents and trashed=false and name='${name}'`,
      pageSize: '2',
      fields: 'files(id,size,version,name,mimeType),nextPageToken',
    });
    const {bytes} = await this.fetchDrive('files?' + params, MAX_INDEX);
    const result = JSON.parse(bytes.toString('utf8'));
    if (result.files?.length > 1 || result.nextPageToken) {
      throw Object.assign(new Error('duplicate_index'), {status: 409});
    }
    const file = result.files?.[0] || null;
    if (file?.id) this.known.add(file.id);
    return file;
  }

  async ensureInFolder(id) {
    if (!FILE_ID.test(id)) throw Object.assign(new Error('bad_id'), {status: 400});
    if (this.known.has(id) || id === this.folderId) return;
    const {bytes} = await this.fetchDrive(`files/${id}?fields=id,parents,trashed`, 4096);
    const meta = JSON.parse(bytes.toString('utf8'));
    if (meta.trashed || !Array.isArray(meta.parents) || !meta.parents.includes(this.folderId)) {
      throw Object.assign(new Error('forbidden_file'), {status: 403});
    }
    this.known.add(id);
  }

  async media(id, limit = MAX_MEDIA) {
    await this.ensureInFolder(id);
    return this.fetchDrive(`files/${id}?alt=media`, limit);
  }

  async metadata(id, fields = 'id,name,size,version,mimeType') {
    await this.ensureInFolder(id);
    const {bytes} = await this.fetchDrive(`files/${id}?fields=${encodeURIComponent(fields)}`, 8192);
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

