/** Single-account auth store. Passwords are stored only as salted scrypt hashes. */
import {mkdir, readFile, writeFile, rename, chmod} from 'node:fs/promises';
import path from 'node:path';
import {hashPassword, normalizeUsername, validatePassword, TEMP_SECONDS} from './crypto.mjs';

const ACCOUNT = 'franchuk';

export class AuthStore {
  constructor(filePath) {
    this.filePath = path.resolve(filePath);
    this.data = {users: {}, sessions: {}};
  }

  async load() {
    await mkdir(path.dirname(this.filePath), {recursive: true, mode: 0o700});
    try {
      this.data = JSON.parse(await readFile(this.filePath, 'utf8'));
    } catch (error) {
      if (error.code !== 'ENOENT') throw error;
      this.data = {users: {}, sessions: {}};
    }
    if (!this.data.users[ACCOUNT]) {
      this.data.users[ACCOUNT] = {
        username: ACCOUNT,
        display: 'Franchuk',
        enabled: true,
        version: 1,
        role: 'reader',
        salt: null,
        hash: null,
        must_change: false,
        temp_expires: null,
        created_at: Math.floor(Date.now() / 1000),
      };
      await this.save();
    }
    return this;
  }

  async save() {
    const tmp = this.filePath + '.tmp';
    await writeFile(tmp, JSON.stringify(this.data), {encoding: 'utf8', mode: 0o600});
    await rename(tmp, this.filePath);
    try { await chmod(this.filePath, 0o600); } catch { /* best effort on platforms without chmod */ }
  }

  user(name) {
    try { return this.data.users[normalizeUsername(name)] || null; }
    catch { return null; }
  }

  async userAsync(name) {
    return this.user(name);
  }

  async isBootstrapConsumed() {
    return !!this.data.bootstrap_consumed_at;
  }

  async consumeBootstrap() {
    this.data.bootstrap_consumed_at = Math.floor(Date.now() / 1000);
    await this.save();
  }

  async activeAsync(identity) {
    return this.active(identity);
  }

  async putSessionAsync(id, record) {
    this.putSession(id, record);
  }

  async getSessionAsync(id) {
    return this.getSession(id);
  }

  async deleteSessionAsync(id) {
    this.deleteSession(id);
  }

  async setTempPassword(name, password) {
    const username = normalizeUsername(name);
    if (username !== ACCOUNT) throw new Error('only_franchuk');
    validatePassword(password);
    const {salt, hash} = await hashPassword(password);
    const row = this.data.users[username];
    row.salt = salt.toString('base64');
    row.hash = hash.toString('base64');
    row.must_change = true;
    row.temp_expires = Math.floor(Date.now() / 1000) + TEMP_SECONDS;
    row.version = (row.version || 1) + 1;
    row.enabled = true;
    this.revokeUserSessions(username);
    await this.save();
    return {username, temp_expires: row.temp_expires, must_change: true};
  }

  async changePassword(name, currentPassword, nextPassword) {
    const row = await this.authenticate(name, currentPassword);
    if (!row) throw new Error('auth_failed');
    validatePassword(nextPassword);
    if (currentPassword === nextPassword) throw new Error('password_reuse');
    const {salt, hash} = await hashPassword(nextPassword);
    const user = this.data.users[row.username];
    user.salt = salt.toString('base64');
    user.hash = hash.toString('base64');
    user.must_change = false;
    user.temp_expires = null;
    user.version = (user.version || 1) + 1;
    this.revokeUserSessions(user.username);
    await this.save();
    return {username: user.username, version: user.version, must_change: false};
  }

  async authenticate(name, password) {
    let username = '';
    try { username = normalizeUsername(name); } catch { username = ''; }
    const row = this.data.users[username];
    const salt = row?.salt ? Buffer.from(row.salt, 'base64') : Buffer.alloc(16);
    const expected = row?.hash ? Buffer.from(row.hash, 'base64') : Buffer.alloc(32);
    const {verifyPassword} = await import('./crypto.mjs');
    const ok = await verifyPassword(typeof password === 'string' ? password : '', salt, expected);
    if (!ok || !row || !row.enabled || !row.hash) return null;
    if (row.must_change && row.temp_expires && row.temp_expires < Math.floor(Date.now() / 1000)) return null;
    return {
      username: row.username,
      display: row.display || row.username,
      version: row.version,
      role: row.role || 'reader',
      must_change: !!row.must_change,
    };
  }

  active(identity) {
    const row = this.data.users[identity.username];
    return !!(row && row.enabled && row.version === identity.version);
  }

  putSession(id, record) {
    this.data.sessions[id] = record;
  }

  getSession(id) {
    return this.data.sessions[id] || null;
  }

  deleteSession(id) {
    delete this.data.sessions[id];
  }

  revokeUserSessions(username) {
    for (const [id, session] of Object.entries(this.data.sessions)) {
      if (session.username === username) delete this.data.sessions[id];
    }
  }

  async persistSessions() {
    await this.save();
  }
}
