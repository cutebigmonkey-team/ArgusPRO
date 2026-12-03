/** Durable auth store backed by Postgres / PGlite. Passwords are hash+salt only. */
import {hashPassword, normalizeUsername, validatePassword, TEMP_SECONDS} from './crypto.mjs';
import {sql} from './db.mjs';

const ACCOUNT = 'franchuk';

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

export class PgAuthStore {
  async load() {
    const existing = await sql('select username from auth_users where username = $1', [ACCOUNT]);
    if (!existing.length) {
      await sql(
        `insert into auth_users (username, display, enabled, version, role, salt, hash, must_change, temp_expires, created_at)
         values ($1, $2, 1, 1, 'reader', null, null, 0, null, $3)`,
        [ACCOUNT, 'Franchuk', Math.floor(Date.now() / 1000)],
      );
    }
    return this;
  }

  async userAsync(name) {
    try {
      const username = normalizeUsername(name);
      const rows = await sql('select * from auth_users where username = $1', [username]);
      return mapUser(rows[0]);
    } catch {
      return null;
    }
  }

  async activeAsync(identity) {
    return this.active(identity);
  }

  async putSessionAsync(id, record) {
    await this.putSession(id, record);
  }

  async getSessionAsync(id) {
    return this.getSession(id);
  }

  async deleteSessionAsync(id) {
    await this.deleteSession(id);
  }

  async setTempPassword(name, password) {
    const username = normalizeUsername(name);
    if (username !== ACCOUNT) throw new Error('only_franchuk');
    validatePassword(password);
    const {salt, hash} = await hashPassword(password);
    const tempExpires = Math.floor(Date.now() / 1000) + TEMP_SECONDS;
    const rows = await sql(
      `update auth_users
       set salt = $2, hash = $3, must_change = 1, temp_expires = $4,
           version = version + 1, enabled = 1
       where username = $1
       returning username, temp_expires, must_change`,
      [username, salt.toString('base64'), hash.toString('base64'), tempExpires],
    );
    if (!rows.length) throw new Error('missing_user');
    await this.revokeUserSessions(username);
    return {username: rows[0].username, temp_expires: Number(rows[0].temp_expires), must_change: true};
  }

  async changePassword(name, currentPassword, nextPassword) {
    const row = await this.authenticate(name, currentPassword);
    if (!row) throw new Error('auth_failed');
    validatePassword(nextPassword);
    if (currentPassword === nextPassword) throw new Error('password_reuse');
    const {salt, hash} = await hashPassword(nextPassword);
    const rows = await sql(
      `update auth_users
       set salt = $2, hash = $3, must_change = 0, temp_expires = null, version = version + 1
       where username = $1
       returning username, version, must_change`,
      [row.username, salt.toString('base64'), hash.toString('base64')],
    );
    await this.revokeUserSessions(row.username);
    return {username: rows[0].username, version: rows[0].version, must_change: false};
  }

  async authenticate(name, password) {
    let username = '';
    try { username = normalizeUsername(name); } catch { username = ''; }
    const rows = await sql('select * from auth_users where username = $1', [username]);
    const row = rows[0];
    const salt = row?.salt ? Buffer.from(row.salt, 'base64') : Buffer.alloc(16);
    const expected = row?.hash ? Buffer.from(row.hash, 'base64') : Buffer.alloc(32);
    const {verifyPassword} = await import('./crypto.mjs');
    const ok = await verifyPassword(typeof password === 'string' ? password : '', salt, expected);
    if (!ok || !row || !row.enabled || !row.hash) return null;
    if (row.must_change && row.temp_expires && Number(row.temp_expires) < Math.floor(Date.now() / 1000)) return null;
    return {
      username: row.username,
      display: row.display || row.username,
      version: row.version,
      role: row.role || 'reader',
      must_change: !!row.must_change,
    };
  }

  async active(identity) {
    const rows = await sql(
      'select enabled, version from auth_users where username = $1',
      [identity.username],
    );
    const row = rows[0];
    return !!(row && row.enabled && row.version === identity.version);
  }

  async putSession(id, record) {
    await sql(
      `insert into auth_sessions (id, username, display, version, role, must_change, expires)
       values ($1, $2, $3, $4, $5, $6, $7)
       on conflict (id) do update set
         username = excluded.username,
         display = excluded.display,
         version = excluded.version,
         role = excluded.role,
         must_change = excluded.must_change,
         expires = excluded.expires`,
      [id, record.username, record.display, record.version, record.role, record.must_change ? 1 : 0, record.expires],
    );
  }

  async getSession(id) {
    const rows = await sql('select * from auth_sessions where id = $1', [id]);
    const row = rows[0];
    if (!row) return null;
    return {
      username: row.username,
      display: row.display,
      version: row.version,
      role: row.role,
      must_change: !!row.must_change,
      expires: Number(row.expires),
    };
  }

  async deleteSession(id) {
    await sql('delete from auth_sessions where id = $1', [id]);
  }

  async revokeUserSessions(username) {
    await sql('delete from auth_sessions where username = $1', [username]);
  }

  async persistSessions() {
    // Sessions are written eagerly; no-op for Postgres.
  }

  async isBootstrapConsumed() {
    const rows = await sql('select value from auth_meta where key = $1', ['bootstrap_consumed_at']);
    return rows.length > 0;
  }

  async consumeBootstrap() {
    await sql(
      `insert into auth_meta (key, value) values ($1, $2)
       on conflict (key) do update set value = excluded.value`,
      ['bootstrap_consumed_at', String(Math.floor(Date.now() / 1000))],
    );
  }
}
