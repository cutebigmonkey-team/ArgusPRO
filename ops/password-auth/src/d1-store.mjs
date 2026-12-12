/** Durable auth store for Cloudflare D1. Passwords are hash+salt only. */
import {hashPassword, normalizeUsername, validatePassword, TEMP_SECONDS} from './crypto.mjs';
import {createMailboxDirectory} from './account-email.mjs';

export const ACCOUNT = 'franchuk';

function mapUser(row) {
  if (!row) return null;
  return {
    username: row.username,
    display: row.display,
    enabled: !!row.enabled,
    version: row.version,
    role: row.role,
    salt: row.salt,
    hash: row.hash,
    must_change: !!row.must_change,
    temp_expires: row.temp_expires == null ? null : Number(row.temp_expires),
    created_at: Number(row.created_at),
  };
}

export class D1AuthStore {
  constructor(db, {ownerEmail, ownerDigest} = {}) {
    this.db = db;
    this.directory = createMailboxDirectory({db, ownerEmail, ownerDigest});
  }

  async load() {
    const existing = await this.db.prepare('select username from auth_users where username = ?').bind(ACCOUNT).first();
    if (!existing) {
      await this.db.prepare(
        `insert or ignore into auth_users (username, display, enabled, version, role, salt, hash, must_change, temp_expires, created_at)
         values (?, ?, 1, 1, 'reader', null, null, 0, null, ?)`,
      ).bind(ACCOUNT, 'Franchuk', Math.floor(Date.now() / 1000)).run();
    }
    return this;
  }

  async userAsync(name) {
    try {
      const username = normalizeUsername(name);
      const row = await this.db.prepare('select * from auth_users where username = ?').bind(username).first();
      return mapUser(row);
    } catch {
      return null;
    }
  }

  async setTempPassword(name, password) {
    const username = normalizeUsername(name);
    if (username !== ACCOUNT) throw new Error('only_franchuk');
    validatePassword(password);
    const {salt, hash} = await hashPassword(password);
    const tempExpires = Math.floor(Date.now() / 1000) + TEMP_SECONDS;
    const result = await this.db.prepare(
      `update auth_users
       set salt = ?, hash = ?, must_change = 1, temp_expires = ?,
           version = version + 1, enabled = 1
       where username = ?
       returning username, temp_expires, must_change`,
    ).bind(salt.toString('base64'), hash.toString('base64'), tempExpires, username).first();
    if (!result) throw new Error('missing_user');
    await this.revokeUserSessions(username);
    return {username: result.username, temp_expires: Number(result.temp_expires), must_change: true};
  }

  async changePassword(name, currentPassword, nextPassword) {
    const row = await this.authenticate(name, currentPassword);
    if (!row) throw new Error('auth_failed');
    validatePassword(nextPassword);
    if (currentPassword === nextPassword) throw new Error('password_reuse');
    const {salt, hash} = await hashPassword(nextPassword);
    const updated = await this.db.prepare(
      `update auth_users
       set salt = ?, hash = ?, must_change = 0, temp_expires = null, version = version + 1
       where username = ? and version = ? and enabled = 1
       returning username, version, must_change`,
    ).bind(salt.toString('base64'), hash.toString('base64'), row.username, row.version).first();
    if (!updated) throw new Error('auth_failed');
    await this.revokeUserSessions(row.username);
    return {username: updated.username, version: updated.version, must_change: false};
  }

  async authenticate(name, password) {
    let row;
    if (typeof name === 'string' && name.includes('@')) {
      row = await this.directory.find(name);
    } else {
      // Preserve existing aliases and the canonical IDs used by active sessions.
      let username = '';
      try { username = normalizeUsername(name); } catch { username = ''; }
      row = await this.db.prepare('select * from auth_users where username = ?').bind(username).first();
    }
    const salt = row?.salt ? Buffer.from(row.salt, 'base64') : Buffer.alloc(16);
    const expected = row?.hash ? Buffer.from(row.hash, 'base64') : Buffer.alloc(32);
    const {verifyPassword} = await import('./crypto.mjs');
    const ok = await verifyPassword(typeof password === 'string' ? password : '', salt, expected);
    if (!ok || !row || !row.enabled || !row.hash) return null;
    if (row.must_change && row.temp_expires && Number(row.temp_expires) < Math.floor(Date.now() / 1000)) return null;
    return {
      username: row.username,
      display: row.display || row.username,
      email: row.verified_email || (name.includes('@') ? name.trim().toLowerCase() : undefined),
      version: row.version,
      role: row.role || 'reader',
      must_change: !!row.must_change,
    };
  }

  async activeAsync(identity) {
    const row = await this.db.prepare('select enabled, version from auth_users where username = ?').bind(identity.username).first();
    return !!(row && row.enabled && row.version === identity.version);
  }

  async putSessionAsync(id, record) {
    await this.db.prepare(
      `insert into auth_sessions (id, username, display, version, role, must_change, expires)
       values (?, ?, ?, ?, ?, ?, ?)
       on conflict(id) do update set
         username = excluded.username,
         display = excluded.display,
         version = excluded.version,
         role = excluded.role,
         must_change = excluded.must_change,
         expires = excluded.expires`,
    ).bind(
      id,
      record.username,
      record.email || record.display,
      record.version,
      record.role,
      record.must_change ? 1 : 0,
      record.expires,
    ).run();
  }

  async getSessionAsync(id) {
    // The session label can carry the reserved address before the first password reset.
    // Keep the existing profile name stable for account-scoped preferences.
    const row = await this.db.prepare(`select s.*, u.verified_email, u.display as profile_display
      from auth_sessions s join auth_users u on u.username=s.username where s.id = ?`).bind(id).first();
    if (!row) return null;
    return {
      username: row.username,
      display: row.profile_display || row.display,
      email: row.verified_email || (row.display?.includes('@') ? row.display : undefined),
      version: row.version,
      role: row.role,
      must_change: !!row.must_change,
      expires: Number(row.expires),
    };
  }

  async deleteSessionAsync(id) {
    await this.db.prepare('delete from auth_sessions where id = ?').bind(id).run();
  }

  async revokeUserSessions(username) {
    await this.db.prepare('delete from auth_sessions where username = ?').bind(username).run();
  }

  async persistSessions() {}

  async isBootstrapConsumed() {
    const row = await this.db.prepare('select value from auth_meta where key = ?').bind('bootstrap_consumed_at').first();
    return !!row;
  }

  async consumeBootstrap() {
    await this.db.prepare(
      `insert into auth_meta (key, value) values (?, ?)
       on conflict(key) do update set value = excluded.value`,
    ).bind('bootstrap_consumed_at', String(Math.floor(Date.now() / 1000))).run();
  }
}
