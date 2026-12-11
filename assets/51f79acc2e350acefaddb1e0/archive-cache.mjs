const DB = 'argus-private-cache';
const STORE = 'archive';
const KEY = 'snapshot';
const SCOPE_KEY = 'argus-cache-scope';
const MAX_BYTES = 12 * 1024 * 1024;
const SECRET = ['token', 'access_token', 'refresh_token', 'sessionToken', 'password', 'authorization'];

let epoch = 0;
let memoryScope = '';

export function bindArchiveScope(scope) {
  memoryScope = String(scope || '');
  try {
    if (memoryScope) sessionStorage.setItem(SCOPE_KEY, memoryScope);
    else sessionStorage.removeItem(SCOPE_KEY);
  } catch { /* private mode or a non-browser test */ }
}

function activeScope() {
  try { return sessionStorage.getItem(SCOPE_KEY) || memoryScope || ''; }
  catch { return memoryScope || ''; }
}

export function snapshotForCache(snapshot) {
  if (!snapshot || typeof snapshot !== 'object' || !Array.isArray(snapshot.items) || snapshot.items.length === 0) return null;
  if (SECRET.some(key => Object.prototype.hasOwnProperty.call(snapshot, key))) return null;
  let raw;
  try { raw = JSON.stringify(snapshot); } catch { return null; }
  if (!raw || raw.length > MAX_BYTES) return null;
  return {savedAt: new Date().toISOString(), snapshot};
}

function idb() {
  return typeof indexedDB !== 'undefined' ? indexedDB : null;
}

function openDb() {
  const factory = idb();
  if (!factory) return Promise.resolve(null);
  return new Promise(resolve => {
    const request = factory.open(DB, 1);
    request.onupgradeneeded = () => {
      const db = request.result;
      if (!db.objectStoreNames.contains(STORE)) db.createObjectStore(STORE);
    };
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => resolve(null);
  });
}

function deleteDb() {
  const factory = idb();
  if (!factory) return Promise.resolve();
  return new Promise(resolve => {
    const request = factory.deleteDatabase(DB);
    request.onsuccess = request.onerror = request.onblocked = () => resolve();
  });
}

export function clearArchiveCache() {
  epoch += 1;
  return deleteDb();
}

export async function readArchiveCache() {
  const mine = epoch;
  const db = await openDb();
  if (!db || mine !== epoch) return null;
  return new Promise(resolve => {
    const request = db.transaction(STORE, 'readonly').objectStore(STORE).get(KEY);
    request.onsuccess = () => {
      const row = request.result;
      const scope = activeScope();
      if (mine !== epoch || !row || !scope || row.scope !== scope || !Array.isArray(row.snapshot?.items)) resolve(null);
      else resolve(row.snapshot);
    };
    request.onerror = () => resolve(null);
  });
}

export async function rememberArchive(snapshot) {
  const mine = epoch;
  const scope = activeScope();
  const packed = snapshotForCache(snapshot);
  if (!packed || !scope) return false;
  const record = {...packed, scope};
  const db = await openDb();
  if (!db || mine !== epoch) return false;
  return new Promise(resolve => {
    const tx = db.transaction(STORE, 'readwrite');
    tx.objectStore(STORE).put(record, KEY);
    tx.oncomplete = () => {
      if (mine !== epoch) { void deleteDb(); resolve(false); return; }
      resolve(true);
    };
    tx.onerror = tx.onabort = () => resolve(false);
  });
}
