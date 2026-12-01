/**
 * Cloudflare Worker entry with D1-backed Franchuk credentials.
 * Secrets: ARGUS_SESSION_SECRET, ARGUS_BOOTSTRAP_TOKEN, ARGUS_DRIVE_OAUTH.
 * Vars: ARGUS_DRIVE_FOLDER_ID, ARGUS_ALLOWED_ORIGINS.
 */
import {D1AuthStore} from './d1-store.mjs';
import {DriveReader} from './drive.mjs';
import {createHandler} from './handler.mjs';

export default {
  async fetch(request, env) {
    if (!env.AUTH_DB) {
      return Response.json({error: 'AUTH_DB binding missing'}, {status: 500});
    }
    const store = await new D1AuthStore(env.AUTH_DB).load();
    const folderId = env.ARGUS_DRIVE_FOLDER_ID || '1t2FpQpu7BmHGmVy5XF6DGmQAyhFZElFn';
    const drive = env.ARGUS_DRIVE_OAUTH
      ? new DriveReader({oauth: env.ARGUS_DRIVE_OAUTH, folderId})
      : null;
    const handler = createHandler({
      store,
      drive,
      sessionSecret: env.ARGUS_SESSION_SECRET || 'missing',
      allowedOrigins: String(env.ARGUS_ALLOWED_ORIGINS || 'https://argusnews.online')
        .split(',')
        .map((s) => s.trim())
        .filter(Boolean),
      bootstrapToken: env.ARGUS_BOOTSTRAP_TOKEN || '',
      secureCookies: true,
    });
    return handler(request);
  },
};
