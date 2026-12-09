import assert from 'node:assert/strict';
import {test} from 'node:test';
import worker from '../src/worker.mjs';
const origin = 'https://argusnews.online';
const request = () => new Request('https://unit.invalid/health',{headers:{Origin:origin}});
const valid = {
  ARGUS_ALLOWED_ORIGINS: origin,
  ARGUS_DRIVE_FOLDER_ID: 'test_folder_123456',
  ARGUS_DRIVE_OAUTH: JSON.stringify({client_id:'fixture',client_secret:'fixture',refresh_token:'fixture'}),
  ARGUS_SESSION_SECRET: 'unit-test-secret-not-used-for-deploy',
};
test('unconfigured Workers fail closed without touching D1', async () => {
  for (const bad of [{ARGUS_SESSION_SECRET:'short'},{ARGUS_DRIVE_OAUTH:'no'},
    {ARGUS_DRIVE_OAUTH:'{}'},{ARGUS_DRIVE_FOLDER_ID:''}]) {
    let touched = false;
    const res = await worker.fetch(request(),{...valid,...bad,AUTH_DB:{prepare(){touched=true;}}});
    assert.equal(res.status,503);
    assert.equal(res.headers.get('access-control-allow-origin'),origin);
    assert.deepEqual(await res.json(),{error:'auth_unavailable'});
    assert.equal(touched,false);
  }
});
test('a healthy probe requires the configured D1 schema', async () => {
  const broken = await worker.fetch(request(),{...valid,AUTH_DB:{prepare(){throw Error('missing table');}}});
  assert.equal(broken.status,503);
  const ready = await worker.fetch(request(),{...valid,AUTH_DB:{
    prepare(){return {bind(){return {first(){return {username:'franchuk'};}};}};},
  }});
  assert.equal(ready.status,200);
  assert.equal(ready.headers.get('access-control-allow-origin'),origin);
  assert.equal((await ready.json()).service,'argus-password-auth');
});

test('login preflight is independent of D1 and runtime secrets', async () => {
  const options = (requestOrigin) => new Request('https://unit.invalid/api/auth/login', {
    method: 'OPTIONS',
    headers: {Origin: requestOrigin, 'Access-Control-Request-Method': 'POST',
      'Access-Control-Request-Headers': 'content-type'},
  });
  let touched = 0;
  const env = {ARGUS_ALLOWED_ORIGINS: origin, AUTH_DB: {prepare() {
    touched++; throw Error('D1 unavailable');
  }}};
  for (const runtime of [{}, env, {...valid, ...env}]) {
    const res = await worker.fetch(options(origin), runtime);
    assert.equal(res.status, 204);
    assert.equal(res.headers.get('access-control-allow-origin'), origin);
    assert.equal(res.headers.get('access-control-allow-credentials'), 'true');
    assert.match(res.headers.get('access-control-allow-methods'), /POST/);
    assert.match(res.headers.get('access-control-allow-headers'), /content-type/i);
    assert.equal(await res.text(), '');
    const denied = await worker.fetch(options('https://untrusted.invalid'), runtime);
    assert.equal(denied.headers.get('access-control-allow-origin'), null);
    assert.equal(denied.headers.get('access-control-allow-credentials'), null);
  }
  assert.equal(touched, 0);
  const actual = await worker.fetch(new Request('https://unit.invalid/api/auth/login', {
    method: 'POST', headers: {Origin: origin, 'Content-Type': 'application/json'},
    body: JSON.stringify({username: 'fixture', password: 'fixture-password'}),
  }), {...valid, ...env});
  assert.equal(actual.status, 503);
  assert.equal(actual.headers.get('access-control-allow-origin'), origin);
  assert.equal(actual.headers.get('access-control-allow-credentials'), 'true');
  assert.deepEqual(await actual.json(), {error: 'auth_unavailable'});
  assert.equal(touched, 1);
});
