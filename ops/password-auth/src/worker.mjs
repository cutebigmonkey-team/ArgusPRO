/**
 * Cloudflare Worker entry (optional alternate host). Prefer the Cursor/Node
 * deploy with Postgres for durable credentials. This Worker still uses the
 * same HTTP API; bind a durable store before relying on it across isolates.
 */
import {AuthStore} from './store.mjs';
import {DriveReader} from './drive.mjs';
import {createHandler} from './handler.mjs';

let storePromise;

async function getStore(env) {
  if (!storePromise) {
    const store = await new AuthStore('/tmp/argus-password-auth-users.json').load();
    if (env.ARGUS_AUTH_USERS_JSON) {
      store.data = JSON.parse(env.ARGUS_AUTH_USERS_JSON);
    }
    storePromise = store;
  }
  return storePromise;
}

export default {
  async fetch(request, env) {
    const store = await getStore(env);
    const drive = env.ARGUS_DRIVE_OAUTH && env.ARGUS_DRIVE_FOLDER_ID
      ? new DriveReader({oauth: env.ARGUS_DRIVE_OAUTH, folderId: env.ARGUS_DRIVE_FOLDER_ID})
      : null;
    const handler = createHandler({
      store,
      drive,
      sessionSecret: env.ARGUS_SESSION_SECRET || 'missing',
      allowedOrigins: String(env.ARGUS_ALLOWED_ORIGINS || 'https://argusnews.online').split(',').map(s => s.trim()),
      bootstrapToken: env.ARGUS_BOOTSTRAP_TOKEN || '',
      secureCookies: true,
    });
    const response = await handler(request);
    if (env.AUTH_BUCKET) {
      await env.AUTH_BUCKET.put('users.json', JSON.stringify(store.data));
    }
    return response;
  },
};
