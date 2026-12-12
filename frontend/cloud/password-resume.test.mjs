import assert from 'node:assert/strict';
import test from 'node:test';

let seq=0;
const token='s'.repeat(43);
const different='d'.repeat(43);
const response=(overrides={})=>Response.json({authenticated:true,username:'Franchuk',account_id:'franchuk',
  session_token:token,expires_in:300,must_change_password:false,...overrides});
function deferred() {
  let resolve;const promise=new Promise(ok=>{resolve=ok;});return {resolve,promise};
}
function boot(fetcher) {
  globalThis.location=new URL('https://argusnews.online/');
  globalThis.window={isSecureContext:true,ARGUS_CLOUD_CONFIG:{authBaseUrl:'https://auth.argusnews.online/',
    folderId:'fixture_folder_1234',clientId:'fixture.apps.googleusercontent.com'}};
  globalThis.fetch=fetcher;
  return import('./drive.mjs?password-resume-fixture='+(++seq));
}

test('resumed credential is memory-only, keeps password mode/push, and explicit logout alone revokes',async()=>{
  const calls=[];
  const drive=await boot(async(url,options)=>{
    calls.push([new URL(url),options]);
    return new URL(url).pathname.includes('resume')?response():Response.json({ready:true});
  });
  assert.deepEqual(await drive.resumePasswordSession(),{account_id:'franchuk',must_change_password:false});
  assert.equal(calls[0][0].host,'auth.argusnews.online');
  assert.equal(calls[0][1].credentials,'include');
  assert.equal(calls[0][1].method,'POST');
  assert.ok(!Object.hasOwn(calls[0][1].headers,'Authorization'));
  assert.deepEqual(await drive.readIdentity(),{provider:'password',displayName:'Franchuk',role:'reader'});
  assert.deepEqual(await drive.devicePushRequest('config'),{ready:true});
  assert.equal(calls[1][1].headers.Authorization,'Bearer '+token);
  drive.clearSession(); // reload/pagehide, never a server-side logout
  assert.equal(calls.filter(([u])=>u.pathname==='/api/auth/logout').length,0);
  await drive.resumePasswordSession();
  drive.clearSession({revoke:true});
  drive.clearSession({revoke:true});
  assert.equal(calls.filter(([u])=>u.pathname==='/api/auth/logout').length,1);
});

test('unauthenticated, expired, or malformed resume fails closed; mandatory password change is preserved',async()=>{
  const answers=[Response.json({authenticated:false},{status:401}),response({expires_in:0}),
    response({account_id:'../../other'}),response({must_change_password:true})];
  const drive=await boot(async()=>answers.shift());
  for(let i=0;i<3;i++) assert.equal(await drive.resumePasswordSession(),null);
  assert.deepEqual(await drive.resumePasswordSession(),{account_id:'franchuk',must_change_password:true});
  assert.equal(drive.requiresPasswordChange(),true);
  await assert.rejects(drive.devicePushRequest('config'),e=>e.status===403);
});

test('late cookie resume cannot replace a newer password sign-in even if abort is ignored',async()=>{
  const delayed=deferred();let signal;
  const drive=await boot((url,opts)=>{
    if(new URL(url).pathname==='/api/auth/resume'){signal=opts.signal;return delayed.promise;}
    return Promise.resolve(response({username:'Other Reader',account_id:'other',session_token:different}));
  });
  const pending=drive.resumePasswordSession();
  await drive.passwordSignIn('other','fixture-no-secret');
  assert.equal(signal.aborted,true);
  delayed.resolve(response());
  assert.equal(await pending,null);
  assert.equal((await drive.readIdentity()).displayName,'Other Reader');
});

test('late cookie resume after document disposal or explicit logout is rejected',async()=>{
  for(const revoke of [false,true]){
    const delayed=deferred();let signal, revocations=0;
    const drive=await boot((url,opts)=>{
      if (new URL(url).pathname==='/api/auth/logout') {
        revocations++;
        assert.equal(opts.credentials,'include');
        assert.ok(!opts.headers.Authorization); // pending cookie restored no bearer yet
        return Promise.resolve(Response.json({}));
      }
      signal=opts.signal;return delayed.promise;
    });
    const pending=drive.resumePasswordSession();
    drive.clearSession({revoke});
    assert.equal(signal.aborted,true);
    delayed.resolve(response());
    assert.equal(await pending,null);
    assert.equal(revocations,revoke?1:0);
  }
});

test('password profiles show the mailbox without changing the preferences identity',async()=>{
  const email='fixture@dsns.gov.ua';
  const drive=await boot(async()=>response({email}));
  await drive.resumePasswordSession();
  const user=await drive.readIdentity();
  assert.equal(user.emailAddress,email);
  assert.equal(user.displayName,'Franchuk');
  const {profileDisplayName}=await import('./preferences.mjs');
  assert.equal(profileDisplayName(user,{},'ARGUS'),email);
  assert.equal(profileDisplayName({...user,provider:'google'}, {}, 'ARGUS'),'Franchuk');
  assert.equal(profileDisplayName(user,{name:'Chosen name'},'ARGUS'),'Chosen name');
});
