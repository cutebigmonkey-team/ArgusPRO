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
