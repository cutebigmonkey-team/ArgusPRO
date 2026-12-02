const DB = 'argus-private-v1';
const STORE = 'archive';

export function createArchiveCache(storage) {
  return {
    async load(scope) {
      if (!scope) return null;
      const row = await storage.get(scope);
      if (!row || row.scope !== scope || !row.value || !Array.isArray(row.value.items)) return null;
      return row;
    },
    async save(row) {
      if (!row?.scope || !row.value || !Array.isArray(row.value.items)) return;
      await storage.set(row.scope, {
        scope: row.scope,
        id: row.id || '',
        version: row.version || '',
        sha: row.sha || '',
        savedAt: row.savedAt || new Date().toISOString(),
        value: row.value,
      });
    },
    async purge() { await storage.clear(); },
  };
}

function memoryStorage() {
  const rows = new Map();
  return {
    get: async key => rows.get(key) || null,
    set: async (key, value) => { rows.set(key, value); },
    clear: async () => { rows.clear(); },
  };
}

function idbRequest(request) {
  return new Promise((resolve, reject) => {
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
  });
}

function idbStorage() {
  const open = () => new Promise((resolve, reject) => {
    const request = indexedDB.open(DB, 1);
    request.onupgradeneeded = () => {
      if (!request.result.objectStoreNames.contains(STORE)) request.result.createObjectStore(STORE);
    };
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
  });
  const run = async (mode, fn) => {
    const db = await open();
    try {
      const tx = db.transaction(STORE, mode);
      const done = new Promise((resolve, reject) => {
        tx.oncomplete = () => resolve();
        tx.onerror = () => reject(tx.error);
        tx.onabort = () => reject(tx.error || new Error('Збереження архіву перервано.'));
      });
      const result = await fn(tx.objectStore(STORE));
      await done;
      return result;
    } finally { db.close(); }
  };
  return {
    get: async scope => {
      try { return await run('readonly', store => idbRequest(store.get(scope))) || null; }
      catch { return null; }
    },
    set: async (scope, value) => {
      try { await run('readwrite', store => idbRequest(store.put(value, scope))); }
      catch { /* Quota or private mode: the network copy remains authoritative. */ }
    },
    clear: async () => {
      try { await run('readwrite', store => idbRequest(store.clear())); }
      catch { /* Already empty or unavailable. */ }
    },
  };
}

const cache = createArchiveCache(typeof indexedDB === 'undefined' ? memoryStorage() : idbStorage());

export function loadArchiveCache(scope) { return cache.load(scope); }
export function saveArchiveCache(row) { return cache.save(row); }
export function purgeArchiveCache() { return cache.purge(); }
