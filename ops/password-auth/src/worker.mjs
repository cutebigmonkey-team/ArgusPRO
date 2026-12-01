/**
 * Cloudflare Worker entry. Prefer the Node local-server for first deploy if
 * KV namespaces are not yet provisioned; this module keeps the same HTTP API.
 */
import {AuthStore} from './store.mjs';
import {DriveReader} from './drive.mjs';
import {createHandler} from './handler.mjs';

let storePromise;
let handler;

async function getStore(env) {
  if (!storePromise) {
    // Worker isolates may remount; persist via a bound R2/KV in a follow-up.
    // Until then, use ephemeral memory seeded from ARGUS_AUTH_USERS_JSON if set.
    const store = await new AuthStore('/tmp/argus-password-auth-users.json').load();
    if (env.ARGUS_AUTH_USERS_JSON) {
      const parsed = JSON.parse(env.ARGUS_AUTH_USERS_JSON);
      store.data = parsed;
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
    handler = createHandler({
      store,
      drive,
      sessionSecret: env.ARGUS_SESSION_SECRET || 'missing',
      allowedOrigins: String(env.ARGUS_ALLOWED_ORIGINS || 'https://argusnews.online').split(',').map(s => s.trim()),
      bootstrapToken: env.ARGUS_BOOTSTRAP_TOKEN || '',
      secureCookies: true,
    });
    // Persist mutated users JSON back into the isolate memory; production should
    // bind Durable Object / KV. Local Node server remains the supported deploy path.
    const response = await handler(request);
    if (env.AUTH_BUCKET) {
      await env.AUTH_BUCKET.put('users.json', JSON.stringify(store.data));
    }
    return response;
  },
};
