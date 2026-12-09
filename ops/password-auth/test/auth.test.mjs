import test from 'node:test';
import assert from 'node:assert/strict';
import {mkdtemp, rm} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {AuthStore} from '../src/store.mjs';
import {FixtureDriveReader} from '../src/drive.mjs';
import {createHandler} from '../src/handler.mjs';

const root = path.dirname(fileURLToPath(import.meta.url));
const TEMP = 'TempPassword!234567890';
const NEXT = 'NewPassword!23456789012';

async function harness(providedDrive) {
  const dir = await mkdtemp(path.join(tmpdir(), 'argus-auth-'));
  const store = await new AuthStore(path.join(dir, 'users.json')).load();
  await store.setTempPassword('Franchuk', TEMP);
  const drive = providedDrive || await new FixtureDriveReader(path.join(root, '../fixtures')).load();
  const handle = createHandler({
    store,
    drive,
    sessionSecret: 'test-secret',
    allowedOrigins: ['https://argusnews.online', 'http://127.0.0.1:4173'],
    bootstrapToken: 'bootstrap-test-token',
    secureCookies: true,
  });
  return {dir, store, handle};
}

async function call(handle, method, urlPath, {body, token, origin} = {}) {
  const headers = {'Content-Type': 'application/json'};
  if (token) headers.Authorization = 'Bearer ' + token;
  if (origin) headers.Origin = origin;
  const response = await handle(new Request('https://auth.test' + urlPath, {
    method,
    headers,
    body: body ? JSON.stringify(body) : undefined,
  }));
  const text = await response.text();
  let data = null;
  try { data = text ? JSON.parse(text) : null; } catch { data = text; }
  return {status: response.status, data, headers: response.headers};
}

test('Franchuk account has no email and stores only a hash', async () => {
  const {dir, store} = await harness();
  const user = store.user('Franchuk');
  assert.equal(user.username, 'franchuk');
  assert.equal(user.display, 'Franchuk');
  assert.equal(user.email, undefined);
  assert.match(user.hash, /^[A-Za-z0-9+/=]+$/);
  assert.equal(user.must_change, true);
  assert.ok(user.temp_expires > Math.floor(Date.now() / 1000));
  await rm(dir, {recursive: true, force: true});
});

test('login rate limit, session cookie and Drive require auth', async () => {
  const {dir, handle} = await harness();
  const denied = await call(handle, 'GET', '/api/drive/named/catalog.json');
  assert.equal(denied.status, 401);

  const bad = await call(handle, 'POST', '/api/auth/login', {
    body: {username: 'Franchuk', password: 'wrong-password-xxxxx'},
    origin: 'https://argusnews.online',
  });
  assert.equal(bad.status, 401);

  const ok = await call(handle, 'POST', '/api/auth/login', {
    body: {username: 'Franchuk', password: TEMP},
    origin: 'https://argusnews.online',
  });
  assert.equal(ok.status, 200);
  assert.equal(ok.data.must_change_password, true);
  assert.ok(ok.data.session_token);
  assert.match(ok.headers.get('Set-Cookie') || '', /HttpOnly/);
  assert.match(ok.headers.get('Set-Cookie') || '', /SameSite=None/);

  const blocked = await call(handle, 'GET', '/api/drive/named/catalog.json', {token: ok.data.session_token});
  assert.equal(blocked.status, 403);
  assert.equal(blocked.data.must_change_password, true);

  const changed = await call(handle, 'POST', '/api/auth/change-password', {
    token: ok.data.session_token,
    body: {current_password: TEMP, new_password: NEXT},
  });
  assert.equal(changed.status, 200);
  assert.equal(changed.data.must_change_password, false);

  const oldSession = await call(handle, 'GET', '/api/auth/session', {token: ok.data.session_token});
  assert.equal(oldSession.status, 401);

  const feed = await call(handle, 'GET', '/api/drive/named/catalog.json', {token: changed.data.session_token});
  assert.equal(feed.status, 200);
  assert.equal(feed.data.file.name, 'catalog.json');

  const tempRejected = await call(handle, 'POST', '/api/auth/login', {
    body: {username: 'Franchuk', password: TEMP},
  });
  assert.equal(tempRejected.status, 401);

  const fresh = await call(handle, 'POST', '/api/auth/login', {
    body: {username: 'franchuk', password: NEXT},
  });
  assert.equal(fresh.status, 200);

  await call(handle, 'POST', '/api/auth/logout', {token: fresh.data.session_token});
  const after = await call(handle, 'GET', '/api/drive/named/catalog.json', {token: fresh.data.session_token});
  assert.equal(after.status, 401);
  await rm(dir, {recursive: true, force: true});
});

test('bootstrap form endpoint stores hash without registration', async () => {
  const dir = await mkdtemp(path.join(tmpdir(), 'argus-auth-'));
  const store = await new AuthStore(path.join(dir, 'users.json')).load();
  const handle = createHandler({
    store,
    drive: null,
    sessionSecret: 'x',
    allowedOrigins: ['https://argusnews.online'],
    bootstrapToken: 'boot',
    secureCookies: true,
  });
  const page = await call(handle, 'GET', '/setup');
  assert.equal(page.status, 200);
  const saved = await call(handle, 'POST', '/api/auth/bootstrap-temp-password', {
    body: {token: 'boot', username: 'Franchuk', password: TEMP},
  });
  assert.equal(saved.status, 200);
  assert.equal(store.user('Franchuk').must_change, true);
  assert.equal(await store.isBootstrapConsumed(), true);

  const again = await call(handle, 'POST', '/api/auth/bootstrap-temp-password', {
    body: {token: 'boot', username: 'Franchuk', password: TEMP},
  });
  assert.equal(again.status, 410);
  assert.equal(again.data.error, 'setup_used');

  const usedPage = await call(handle, 'GET', '/setup');
  assert.equal(usedPage.status, 410);
  await rm(dir, {recursive: true, force: true});
});

test('file store temp password and account survive reload', async () => {
  const dir = await mkdtemp(path.join(tmpdir(), 'argus-auth-'));
  const file = path.join(dir, 'users.json');
  const first = await new AuthStore(file).load();
  await first.setTempPassword('Franchuk', TEMP);
  const expires = first.user('Franchuk').temp_expires;
  const second = await new AuthStore(file).load();
  const user = second.user('Franchuk');
  assert.equal(user.must_change, true);
  assert.equal(user.temp_expires, expires);
  assert.ok(user.hash);
  const identity = await second.authenticate('Franchuk', TEMP);
  assert.equal(identity.must_change, true);
  await rm(dir, {recursive: true, force: true});
});

test('recent feed uses fixed private object, size and session access', async t => {
  const limit=2*1024*1024;
  const calls=[];
  let file={id:'RecentFixed12345',size:40},bytes=Buffer.from('{"schema":1}');
  const drive={
    async named(name,cap){calls.push([name,cap]);return file;},
    async media(id,cap,options){calls.push([id,cap,options]);return {bytes};},
  };
  const {dir,handle}=await harness(drive);
  t.after(()=>rm(dir,{recursive:true,force:true}));
  const origin='https://argusnews.online';
  const url='/api/drive/recent-feed?name=other.json&limit=99999999';
  assert.equal((await call(handle,'GET',url,{origin})).status,401);
  const temporary=await call(handle,'POST','/api/auth/login',{origin,body:{username:'Franchuk',password:TEMP}});
  assert.equal((await call(handle,'GET',url,{origin,token:temporary.data.session_token})).status,403);
  assert.equal(calls.length,0);
  const changed=await call(handle,'POST','/api/auth/change-password',{origin,token:temporary.data.session_token,
    body:{current_password:TEMP,new_password:NEXT}});
  const token=changed.data.session_token;
  const good=await call(handle,'GET',url,{origin,token});
  assert.equal(good.status,200);
  assert.deepEqual(good.data,{schema:1});
  assert.equal(good.headers.get('cache-control'),'private, no-store');
  assert.deepEqual(calls,[['recent-feed.json',16384],['RecentFixed12345',limit,{bounded:true}]]);
  file={...file,size:limit+1};
  assert.equal((await call(handle,'GET',url,{origin,token})).status,413);
  assert.equal(calls.length,3);
  file={...file,size:1};bytes=Buffer.alloc(limit+1);
  assert.equal((await call(handle,'GET',url,{origin,token})).status,413);
  file=null;
  assert.equal((await call(handle,'GET',url,{origin,token})).status,404);
});
