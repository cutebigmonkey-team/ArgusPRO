/** Shared factory for Node and Next.js route handlers. */
import {AuthStore} from './store.mjs';
import {PgAuthStore} from './pg-store.mjs';
import {DriveReader, FixtureDriveReader} from './drive.mjs';
import {createHandler} from './handler.mjs';
import {usingPostgres} from './db.mjs';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {mkdir} from 'node:fs/promises';

const root = path.dirname(fileURLToPath(import.meta.url));

export async function createApp(env = process.env) {
  const allowed = String(env.ARGUS_ALLOWED_ORIGINS || 'https://argusnews.online')
    .split(',')
    .map((s) => s.trim())
    .filter(Boolean);

  // Prefer durable Postgres (or local PGlite) unless an explicit file data dir is set
  // without DATABASE_URL — that path remains for CLI / set-temp-password helpers.
  let store;
  if (usingPostgres() || !env.ARGUS_AUTH_DATA_DIR) {
    store = await new PgAuthStore().load();
  } else {
    const dataDir = env.ARGUS_AUTH_DATA_DIR;
    await mkdir(dataDir, {recursive: true, mode: 0o700});
    store = await new AuthStore(path.join(dataDir, 'users.json')).load();
  }

  // Folder ID is already public in Pages config.js; OAuth JSON stays server-only.
  const folderId = env.ARGUS_DRIVE_FOLDER_ID || '1t2FpQpu7BmHGmVy5XF6DGmQAyhFZElFn';
  let drive = null;
  if (env.ARGUS_DRIVE_OAUTH) {
    drive = new DriveReader({
      oauth: env.ARGUS_DRIVE_OAUTH,
      folderId,
    });
  } else {
    const fixtures = path.join(root, '../fixtures');
    drive = await new FixtureDriveReader(fixtures, folderId).load();
  }

  const handle = createHandler({
    store,
    drive,
    sessionSecret: env.ARGUS_SESSION_SECRET || ('dev-only-' + Math.random().toString(36).slice(2)),
    allowedOrigins: allowed,
    bootstrapToken: env.ARGUS_BOOTSTRAP_TOKEN || '',
    secureCookies: env.ARGUS_SECURE_COOKIES !== '0',
  });

  return {handle, store, drive};
}
