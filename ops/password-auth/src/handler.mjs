/** HTTP API for password login and read-only Drive proxy. Verified DSNS registration and password recovery. */
import {LOGIN_LIMIT, LOGIN_WINDOW_MS, SESSION_SECONDS, randomToken} from './crypto.mjs';

const COOKIE = 'argus_password_session';
const MAX_BODY = 8192;

function json(data, status = 200, headers = {}) {
  return new Response(JSON.stringify(data), {
    status,
    headers: {
      'Content-Type': 'application/json; charset=utf-8',
      'Cache-Control': 'no-store',
      ...headers,
    },
  });
}

export function cors(origin, allowed) {
  if (!origin || !allowed.includes(origin)) return {};
  return {
    'Access-Control-Allow-Origin': origin,
    'Access-Control-Allow-Credentials': 'true',
    'Access-Control-Allow-Headers': 'Authorization, Content-Type',
    'Access-Control-Allow-Methods': 'GET, POST, OPTIONS',
    'Access-Control-Max-Age': '600',
    Vary: 'Origin',
  };
}

function cookieHeader(value, maxAge, secure) {
  const parts = [
    `${COOKIE}=${value}`,
    'HttpOnly',
    'Path=/',
    `Max-Age=${maxAge}`,
    secure ? 'Secure' : '',
    secure ? 'SameSite=None' : 'SameSite=Lax',
  ].filter(Boolean);
  return parts.join('; ');
}

function readCookie(request) {
  const raw = request.headers.get('Cookie') || '';
  for (const part of raw.split(';')) {
    const [k, ...rest] = part.trim().split('=');
    if (k === COOKIE) return rest.join('=');
  }
  return '';
}

function clientKey(request) {
  return request.headers.get('CF-Connecting-IP')
    || request.headers.get('X-Forwarded-For')?.split(',')[0]?.trim()
    || 'local';
}

async function readJson(request) {
  const length = Number(request.headers.get('Content-Length') || 0);
  if (length > MAX_BODY) throw Object.assign(new Error('too_large'), {status: 413});
  const text = await request.text();
  if (text.length > MAX_BODY) throw Object.assign(new Error('too_large'), {status: 413});
  return text ? JSON.parse(text) : {};
}

export function createHandler({store, drive, sessionSecret, allowedOrigins, bootstrapToken, accountEmail = null, emailConfigured = false, push = null, claude = null, secureCookies = true}) {
  const attempts = new Map();

  function rateLimited(key) {
    const now = Date.now();
    const list = (attempts.get(key) || []).filter(t => t > now - LOGIN_WINDOW_MS);
    if (list.length >= LOGIN_LIMIT) {
      attempts.set(key, list);
      return true;
    }
    list.push(now);
    attempts.set(key, list);
    return false;
  }

  async function sessionFrom(request) {
    const bearer = request.headers.get('Authorization');
    const token = (bearer?.startsWith('Bearer ') ? bearer.slice(7) : '') || readCookie(request);
    if (!token) return null;
    const record = await store.getSessionAsync(token);
    if (!record || record.expires <= Math.floor(Date.now() / 1000)) {
      if (record) await store.deleteSessionAsync(token);
      return null;
    }
    if (!(await store.activeAsync(record))) {
      await store.deleteSessionAsync(token);
      return null;
    }
    return {token, ...record};
  }

  async function createSession(identity) {
    const token = randomToken(32);
    const expires = Math.floor(Date.now() / 1000) + SESSION_SECONDS;
    await store.putSessionAsync(token, {
      username: identity.username,
      display: identity.display,
      email: identity.email,
      version: identity.version,
      role: identity.role,
      must_change: identity.must_change,
      expires,
    });
    await store.persistSessions();
    return {token, expires};
  }

  return async function handle(request) {
    const url = new URL(request.url);
    const origin = request.headers.get('Origin') || '';
    const headers = cors(origin, allowedOrigins);

    if (request.method === 'OPTIONS') {
      return new Response(null, {status: 204, headers});
    }

    try {
      if (request.method === 'GET' && url.pathname === '/health') {
        return json({ok: true, service: 'argus-password-auth', account_email_configured: emailConfigured}, 200, headers);
      }

      if (request.method === 'GET' && url.pathname === '/setup') {
        if (!bootstrapToken) return json({error: 'setup_disabled'}, 404, headers);
        if (await store.isBootstrapConsumed()) {
          return new Response(setupUsedPage(), {
            status: 410,
            headers: {...headers, 'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-store', 'Referrer-Policy': 'no-referrer'},
          });
        }
        return new Response(setupPage(), {
          status: 200,
          headers: {...headers, 'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-store', 'Referrer-Policy': 'no-referrer'},
        });
      }

      if (request.method === 'POST' && url.pathname === '/api/auth/bootstrap-temp-password') {
        if (!bootstrapToken) return json({error: 'setup_disabled'}, 404, headers);
        if (await store.isBootstrapConsumed()) return json({error: 'setup_used'}, 410, headers);
        if (rateLimited('bootstrap:' + clientKey(request))) return json({error: 'rate_limited'}, 429, headers);
        const body = await readJson(request);
        if (body.token !== bootstrapToken) return json({error: 'forbidden'}, 403, headers);
        const result = await store.setTempPassword(body.username || 'Franchuk', body.password);
        await store.consumeBootstrap();
        return json({ok: true, username: result.username, must_change: true, temp_expires: result.temp_expires, one_time: true}, 200, headers);
      }

      const accountRoute = /^\/api\/auth\/(register|reset)\/(request|confirm)$/.exec(url.pathname);
      if (request.method === 'POST' && accountRoute) {
        if (!allowedOrigins.includes(origin)) return json({error: 'Доступ заборонено.'}, 403, headers);
        if (request.headers.get('Content-Type')?.split(';')[0].trim() !== 'application/json')
          return json({error: 'Потрібен JSON.'}, 415, headers);
        if (!accountEmail) return json({error: 'Поштовий сервіс тимчасово недоступний.'}, 503, headers);
        const result = await accountEmail({purpose: accountRoute[1], action: accountRoute[2],
          body: await readJson(request), ip: clientKey(request)});
        return json(result.data, result.status, headers);
      }

      if (request.method === 'POST' && url.pathname === '/api/auth/login') {
        if (rateLimited(clientKey(request))) return json({error: 'Забагато спроб. Спробуйте за хвилину.'}, 429, headers);
        const body = await readJson(request);
        const identity = await store.authenticate(body.username, body.password);
        if (!identity) return json({error: 'Неправильна електронна адреса або пароль.'}, 401, headers);
        const session = await createSession(identity);
        return json({
          authenticated: true,
          username: identity.display || identity.username,
          account_id: identity.username,
          email: identity.email,
          role: identity.role,
          must_change_password: identity.must_change,
          session_token: session.token,
          expires_in: SESSION_SECONDS,
        }, 200, {
          ...headers,
          'Set-Cookie': cookieHeader(session.token, SESSION_SECONDS, secureCookies),
        });
      }

      if (request.method === 'POST' && url.pathname === '/api/auth/logout') {
        // Trusted non-browser clients may continue to revoke their explicit bearer.
        if (origin ? !allowedOrigins.includes(origin) : !request.headers.get('Authorization')?.startsWith('Bearer ')) {
          return json({error:'forbidden'},403,headers);
        }
        const session = await sessionFrom(request);
        if (session) {
          await store.deleteSessionAsync(session.token);
          await store.persistSessions();
        }
        return json({authenticated: false}, 200, {
          ...headers,
          'Set-Cookie': cookieHeader('', 0, secureCookies),
        });
      }

      if (request.method === 'POST' && url.pathname === '/api/auth/resume') {
        // Dedicated browser operation: an allowlisted Origin, a preflighted JSON
        // request and the host-only HttpOnly cookie are all required.
        if (!allowedOrigins.includes(origin) || request.headers.has('Authorization') ||
            !/^application\/json(?:\s*;|$)/i.test(request.headers.get('Content-Type') || '')) {
          return json({error:'forbidden'},403,headers);
        }
        if (!readCookie(request)) return json({authenticated:false},401,headers);
        const session = await sessionFrom(request);
        if (!session) return json({authenticated:false},401,headers);
        const expiresIn = session.expires - Math.floor(Date.now() / 1000);
        if (expiresIn <= 0) return json({authenticated:false},401,headers);
        // No Set-Cookie, renewal, or change in privileges. The bearer is
        // restored into the current document's memory only.
        return json({authenticated:true, username:session.display || session.username,
          account_id:session.username, email:session.email, role:session.role, must_change_password:!!session.must_change,
          session_token:session.token, expires_in:expiresIn},200,headers);
      }

      if (request.method === 'GET' && url.pathname === '/api/auth/session') {
        const session = await sessionFrom(request);
        if (!session) return json({authenticated: false}, 401, headers);
        return json({
          authenticated: true,
          username: session.display || session.username,
          role: session.role,
          must_change_password: !!session.must_change,
        }, 200, headers);
      }

      if (request.method === 'POST' && url.pathname === '/api/auth/change-password') {
        const session = await sessionFrom(request);
        if (!session) return json({error: 'Потрібен вхід.'}, 401, headers);
        const body = await readJson(request);
        try {
          const updated = await store.changePassword(session.username, body.current_password, body.new_password);
          const profile = await store.userAsync(updated.username);
          const next = await createSession({
            ...updated,
            display: profile?.display || updated.username,
            email: session.email,
            role: 'reader',
            must_change: false,
          });
          return json({
            authenticated: true,
            username: updated.username,
            must_change_password: false,
            session_token: next.token,
            expires_in: SESSION_SECONDS,
          }, 200, {
            ...headers,
            'Set-Cookie': cookieHeader(next.token, SESSION_SECONDS, secureCookies),
          });
        } catch (error) {
          const map = {
            auth_failed: [401, 'Невірний поточний пароль.'],
            password_invalid: [400, 'Новий пароль: 16–128 символів.'],
            password_reuse: [400, 'Новий пароль має відрізнятися від поточного.'],
          };
          const [status, message] = map[error.message] || [400, 'Не вдалося змінити пароль.'];
          return json({error: message}, status, headers);
        }
      }

      if (url.pathname === '/api/ai/haiku' && request.method === 'POST') {
        if (!allowedOrigins.includes(origin)) return json({error:'forbidden'},403,headers);
        if (!request.headers.get('Authorization')?.startsWith('Bearer ')) return json({error:'auth_required'},401,headers);
        const session = await sessionFrom(request);
        if (!session) return json({error:'auth_required'},401,headers);
        if (session.must_change) return json({error:'password_change_required'},403,headers);
        if (!claude) return json({error:'Чат ще не налаштовано.'},503,headers);
        const body = await readJson(request);
        const result = await claude(body.messages,request.signal);
        return json(result.data,result.status,headers);
      }

      if (url.pathname.startsWith('/api/push/')) {
        // Writes need explicit authorization, never an ambient session cookie.
        if (!allowedOrigins.includes(origin)) return json({error:'forbidden'},403,headers);
        if (!request.headers.get('Authorization')?.startsWith('Bearer ')) return json({error:'auth_required'},401,headers);
        const session = await sessionFrom(request);
        if (!session) return json({error:'auth_required'},401,headers);
        if (session.must_change) return json({error:'password_change_required'},403,headers);
        if (!push) return request.method==='GET' && url.pathname==='/api/push/config'
          ? json({ready:false},200,headers) : json({error:'push_unavailable'},503,headers);
        const result=await push({request,path:url.pathname,session});
        return json(result.data,result.status,headers);
      }

      // Drive proxy requires a full session without forced password change.
      if (url.pathname.startsWith('/api/drive/')) {
        const session = await sessionFrom(request);
        if (!session) return json({error: 'Потрібен вхід.'}, 401, headers);
        if (session.must_change) return json({error: 'Спочатку змініть тимчасовий пароль.', must_change_password: true}, 403, headers);
        if (!drive) return json({error: 'Drive ще не підключено на сервері.'}, 503, headers);

        if (request.method === 'GET' && url.pathname === '/api/drive/folder') {
          await drive.assertFolder();
          return json({id: drive.folderId, ok: true}, 200, headers);
        }

        if (request.method === 'GET' && url.pathname === '/api/drive/recent-feed') {
          // Fixed, folder-scoped read only. No user-supplied name, ID or size.
          const limit = 2 * 1024 * 1024;
          const file = await drive.named('recent-feed.json', 16384);
          if (!file) return json({error: 'not_found'}, 404, headers);
          if (Number(file.size || 0) > limit) return json({error: 'too_large'}, 413, headers);
          const {bytes} = await drive.media(file.id, limit, {bounded:true});
          if (bytes.length > limit) return json({error: 'too_large'}, 413, headers);
          return new Response(bytes, {
            status: 200,
            headers: {...headers, 'Content-Type':'application/json; charset=utf-8',
              'Cache-Control':'private, no-store', 'X-Content-Type-Options':'nosniff'},
          });
        }

        if (request.method === 'GET' && url.pathname.startsWith('/api/drive/named/')) {
          const name = decodeURIComponent(url.pathname.slice('/api/drive/named/'.length));
          const file = await drive.named(name);
          return json({file}, 200, headers);
        }

        if (request.method === 'GET' && url.pathname.startsWith('/api/drive/file/') && url.pathname.endsWith('/media')) {
          const id = url.pathname.slice('/api/drive/file/'.length, -'/media'.length);
          const limit = Math.min(MAX_FROM(url), 100 * 1024 * 1024);
          const {bytes, contentType} = await drive.media(id, limit);
          return new Response(bytes, {
            status: 200,
            headers: {...headers, 'Content-Type': contentType, 'Cache-Control': 'no-store'},
          });
        }

        if (request.method === 'GET' && url.pathname.startsWith('/api/drive/file/')) {
          const id = url.pathname.slice('/api/drive/file/'.length);
          const meta = await drive.metadata(id, url.searchParams.get('fields') || 'id,name,size,version,mimeType');
          return json(meta, 200, headers);
        }

        if (request.method === 'GET' && url.pathname === '/api/drive/score-page') {
          return json(await drive.scorePage(url.searchParams.get('pageToken') || ''),200,headers);
        }
        if (request.method === 'GET' && url.pathname === '/api/drive/list') {
          const page = await drive.listByName(url.searchParams.get('name') || '', url.searchParams.get('pageToken') || '');
          return json(page, 200, headers);
        }

        return json({error: 'not_found'}, 404, headers);
      }

      return json({error: 'not_found'}, 404, headers);
    } catch (error) {
      const status = error.status || (error.message === 'too_large' ? 413 : 500);
      const safe = {
        400: 'Некоректний запит.',
        403: 'Доступ заборонено.',
        404: 'Не знайдено.',
        409: 'Конфлікт даних архіву.',
        413: 'Завеликий запит.',
        415: 'Непідтримуваний формат запиту.',
        429: 'Забагато запитів. Спробуйте пізніше.',
        502: 'Сховище тимчасово недоступне.',
      };
      const stage = status === 502 && [
        'drive_token_transport', 'drive_token_status', 'drive_token_payload',
        'drive_get_transport', 'drive_get_status', 'drive_read_transport',
      ].includes(error.message) ? error.message : undefined;
      return json({error: safe[status] || 'Серверна помилка.', ...(stage?{stage}:{})}, status, headers);
    }
  };
}

function MAX_FROM(url) {
  const value = Number(url.searchParams.get('limit') || 20 * 1024 * 1024);
  return Number.isFinite(value) && value > 0 ? value : 20 * 1024 * 1024;
}

function setupPage() {
  return `<!doctype html><html lang="uk"><head><meta charset="utf-8"><meta name="referrer" content="no-referrer">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Argus · тимчасовий пароль</title>
<style>body{font:15px/1.5 system-ui,sans-serif;max-width:420px;margin:48px auto;padding:0 16px;color:#14213a}
label{display:block;margin:14px 0 6px;font-weight:600}input{width:100%;padding:12px;border:1px solid #d4dce8;border-radius:8px;box-sizing:border-box}
button{margin-top:18px;width:100%;padding:14px;border:0;border-radius:8px;background:#245bc3;color:#fff;font-weight:600;cursor:pointer}
p{color:#536883;font-size:13px}#msg{color:#b32935;min-height:1.4em}</style></head>
<body><h1>Тимчасовий пароль Franchuk</h1>
<p>Одноразове налаштування. Пароль ніколи не зберігається відкритим текстом — лише хеш. Термін дії тимчасового пароля — 24 години; після першого входу потрібна зміна.</p>
<form id="f"><label>Токен розгортання</label><input name="token" type="password" autocomplete="off" required>
<label>Тимчасовий пароль (16–128)</label><input name="password" type="password" autocomplete="new-password" minlength="16" maxlength="128" required>
<button type="submit">Зберегти лише хеш</button></form><p id="msg" role="alert"></p>
<script>
document.getElementById('f').onsubmit=async(e)=>{e.preventDefault();const fd=new FormData(e.target);const msg=document.getElementById('msg');msg.textContent='';
try{const r=await fetch('/api/auth/bootstrap-temp-password',{method:'POST',headers:{'Content-Type':'application/json'},
body:JSON.stringify({username:'Franchuk',token:fd.get('token'),password:fd.get('password')})});
const data=await r.json();
if(r.ok){msg.textContent='Збережено. Форма більше не прийме повтор. Увійдіть на argusnews.online як Franchuk.';e.target.remove();}
else{msg.textContent=data.error==='setup_used'?'Це налаштування вже використано.':(data.error||'Помилка');}
}catch{msg.textContent='Мережева помилка';}};
</script></body></html>`;
}

function setupUsedPage() {
  return `<!doctype html><html lang="uk"><head><meta charset="utf-8"><meta name="referrer" content="no-referrer">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Argus · setup використано</title>
<style>body{font:15px/1.5 system-ui,sans-serif;max-width:420px;margin:48px auto;padding:0 16px;color:#14213a}p{color:#536883}</style></head>
<body><h1>Налаштування вже виконано</h1>
<p>Одноразовий bootstrap для тимчасового пароля Franchuk уже використано. Повторне задання через /setup вимкнено.</p>
</body></html>`;
}
