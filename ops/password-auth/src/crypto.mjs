/** Password hashing matched to ops/local-storage/auth_store.py (scrypt N=32768,r=8,p=3). */
import {scrypt, randomBytes, timingSafeEqual, createHmac, createHash} from 'node:crypto';
import {promisify} from 'node:util';

const scryptAsync = promisify(scrypt);
export const USERNAME = /^[a-z0-9][a-z0-9_.-]{2,63}$/;
export const SESSION_SECONDS = 3600;
export const TEMP_SECONDS = 24 * 3600;
export const LOGIN_LIMIT = 20;
export const LOGIN_WINDOW_MS = 60_000;

export function normalizeUsername(value) {
  if (typeof value !== 'string') throw new Error('login_invalid');
  const name = value.trim().toLowerCase();
  if (!USERNAME.test(name)) throw new Error('login_invalid');
  return name;
}

export function validatePassword(password) {
  if (typeof password !== 'string' || password.length < 16 || password.length > 128 || !password.trim()) {
    throw new Error('password_invalid');
  }
}

export async function hashPassword(password, salt = randomBytes(16)) {
  validatePassword(password);
  const digest = await scryptAsync(password, salt, 32, {N: 32768, r: 8, p: 3, maxmem: 64 * 1024 * 1024});
  return {salt, hash: Buffer.from(digest)};
}

export async function verifyPassword(password, salt, expected) {
  if (typeof password !== 'string' || password.length > 128) return false;
  const actual = await scryptAsync(password || 'x', salt, 32, {N: 32768, r: 8, p: 3, maxmem: 64 * 1024 * 1024});
  return timingSafeEqual(Buffer.from(actual), Buffer.from(expected));
}

export function randomToken(bytes = 32) {
  return randomBytes(bytes).toString('base64url');
}

export function signSession(payload, secret) {
  const body = Buffer.from(JSON.stringify(payload)).toString('base64url');
  const sig = createHmac('sha256', secret).update(body).digest('base64url');
  return `${body}.${sig}`;
}

export function readSession(token, secret) {
  if (typeof token !== 'string' || !token.includes('.')) return null;
  const [body, sig] = token.split('.');
  if (!body || !sig) return null;
  const expected = createHmac('sha256', secret).update(body).digest('base64url');
  const a = Buffer.from(sig);
  const b = Buffer.from(expected);
  if (a.length !== b.length || !timingSafeEqual(a, b)) return null;
  try {
    const payload = JSON.parse(Buffer.from(body, 'base64url').toString('utf8'));
    if (!payload || typeof payload !== 'object') return null;
    if (typeof payload.exp !== 'number' || payload.exp * 1000 <= Date.now()) return null;
    return payload;
  } catch {
    return null;
  }
}

export function sha256Hex(bytes) {
  return createHash('sha256').update(bytes).digest('hex');
}
