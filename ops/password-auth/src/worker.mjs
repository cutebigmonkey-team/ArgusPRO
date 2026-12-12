/**
 * Cloudflare Worker entry with D1-backed Franchuk credentials.
 * Secrets: ARGUS_SESSION_SECRET, ARGUS_BOOTSTRAP_TOKEN, ARGUS_DRIVE_OAUTH.
 * Vars: ARGUS_DRIVE_FOLDER_ID, ARGUS_ALLOWED_ORIGINS.
 */
import {askClaude} from './claude.mjs';
import {createAccountEmail} from './account-email.mjs';
import {D1AuthStore} from './d1-store.mjs';
import {DriveReader} from './drive.mjs';
import {createHandler, cors} from './handler.mjs';
import {createPushApi} from './push-api.mjs';
import {D1PushStore} from './push-store.mjs';
import {canaryPushSender,scheduledPush} from './push-scheduler.mjs';
export {ArgusPushCoordinator} from './push-scheduler.mjs';

export default {
  async scheduled(_event,env){
    const result=await scheduledPush(env);
    if(result.status==='unavailable')console.warn('argus_push_stage_unavailable');
  },
  async fetch(request, env) {
    const allowedOrigins = String(env.ARGUS_ALLOWED_ORIGINS || 'https://argusnews.online')
      .split(',').map(value => value.trim()).filter(Boolean);
    const origin = request.headers.get('Origin') || '';
    // A preflight negotiates browser transport, not authentication. It must
    // not touch D1, Drive configuration or any other runtime dependency.
    const corsHeaders = cors(origin, allowedOrigins);
    if (request.method === 'OPTIONS') {
      return new Response(null, {status: 204, headers: corsHeaders});
    }
    const unavailable = () => Response.json({error: 'auth_unavailable'}, {
      status: 503,
      headers: {...corsHeaders, 'Cache-Control': 'no-store', Vary: 'Origin'},
    });
    if (!env.AUTH_DB || !/^[A-Za-z0-9_-]{10,200}$/.test(env.ARGUS_DRIVE_FOLDER_ID || '')
        || !/^\S{32,}$/.test(env.ARGUS_SESSION_SECRET || '')) return unavailable();
    const owner = {ownerEmail: env.ARGUS_OWNER_RECOVERY_EMAIL, ownerDigest: env.ARGUS_OWNER_RECOVERY_EMAIL_SHA256};
    let store, oauth;
    try {
      oauth = JSON.parse(env.ARGUS_DRIVE_OAUTH || '');
      if (!['client_id','client_secret','refresh_token'].every(key => typeof oauth?.[key] === 'string' && oauth[key])) return unavailable();
      store = await new D1AuthStore(env.AUTH_DB, owner).load();
    } catch {
      return unavailable();
    }
    const drive = new DriveReader({oauth, folderId: env.ARGUS_DRIVE_FOLDER_ID});
    const handler = createHandler({
      store,
      drive,
      sessionSecret: env.ARGUS_SESSION_SECRET,
      emailConfigured: Boolean(env.RESEND_API_KEY && (env.RESEND_FROM || env.RESEND_FROM_EMAIL)),
      accountEmail: createAccountEmail({db: env.AUTH_DB, apiKey: env.RESEND_API_KEY,
        from: env.RESEND_FROM || env.RESEND_FROM_EMAIL, ...owner}),
      allowedOrigins,
      claude:(messages,signal)=>askClaude(env,messages,signal),
      push: createPushApi({store:new D1PushStore(env.AUTH_DB),sender:canaryPushSender(env)}),
      bootstrapToken: env.ARGUS_BOOTSTRAP_TOKEN || '',
      secureCookies: true,
    });
    return handler(request);
  },
};
