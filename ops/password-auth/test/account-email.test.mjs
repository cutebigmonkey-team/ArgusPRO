import {test} from 'node:test';
import assert from 'node:assert/strict';
import {DatabaseSync} from 'node:sqlite';
import {readFileSync} from 'node:fs';
import {createAccountEmail} from '../src/account-email.mjs';
import {D1AuthStore} from '../src/d1-store.mjs';
import {createHandler} from '../src/handler.mjs';
import {sha256Hex} from '../src/crypto.mjs';

const origin='https://app.example.test', email='reader@dsns.gov.ua', owner='owner@dsns.gov.ua';
const setup={username:'reader.test',organization:'Тестовий підрозділ',password:'fixture-long-password-A'};
async function fixture() {
  const conn=new DatabaseSync(':memory:');
  for (const file of ['001_auth.sql','005_account_email.sql']) {
    conn.exec(readFileSync(new URL('../migrations/'+file,import.meta.url),'utf8'));
  }
  const db={
    prepare(sql) {
      const q=conn.prepare(sql);
      return {bind:(...args)=>({first:()=>q.get(...args),run:()=>({meta:q.run(...args)})})};
    },
    async batch(steps) {
      conn.exec('BEGIN');
      try {const results=steps.map(step=>step.run());conn.exec('COMMIT');return results;}
      catch(error){conn.exec('ROLLBACK');throw error;}
    },
  };
  const store=await new D1AuthStore(db,{ownerDigest:sha256Hex(owner)}).load();
  const mail=[], f={at:100000,fail:false};
  const accountEmail=createAccountEmail({db,from:'test@example.test',apiKey:'fixture',ownerDigest:sha256Hex(owner),
    now:()=>f.at,transport:async(url,options)=>{
      assert.equal(url,'https://api.resend.com/emails');
      if (f.fail) return Response.json({},{status:403});
      const message=JSON.parse(options.body);
      mail.push({to:message.to[0],code:message.text.match(/(?:[0-9A-F]{4}-){4}[0-9A-F]{4}/)[0]});
      return Response.json({id:'accepted'});
    }});
  const handle=createHandler({store,allowedOrigins:[origin],accountEmail});
  const call=async(path,body,options={})=>{
    const r=await handle(new Request('https://auth.test/api/auth/'+path,{
      method:options.method||'POST',headers:{Origin:origin,'Content-Type':'application/json',...options.headers},
      ...(body?{body:JSON.stringify(body)}:{}),
    }));
    return {status:r.status,...await r.json()};
  };
  return Object.assign(f,{call,conn,mail,store});
}

test('verified DSNS signup creates a reader only after proof and organization, and codes are single use',async()=>{
  const f=await fixture();
  assert.equal((await f.call('register/request',{email:'reader@dsns.gov.ua.other.test'})).status,400);
  assert.equal((await f.call('register/request',{email},{headers:{Origin:'https://untrusted.test'}})).status,403);
  assert.equal((await f.call('register/request',{email:owner})).status,202);
  assert.equal(f.mail.length,0);
  await f.call('register/request',{email:email.toUpperCase()});
  await f.call('register/request',{email});
  assert.equal(f.mail.length,1);
  assert.equal(f.mail[0].to,email);
  const reg={email,code:f.mail[0].code,...setup};
  const saved=f.conn.prepare('select digest from auth_email_codes').get();
  assert.equal(saved.digest,sha256Hex(reg.code.replaceAll('-','')));
  assert.equal((await f.call('register/confirm',{...reg,organization:' '})).status,400);
  assert.equal((await f.call('register/confirm',{...reg,username:'franchuk'})).status,409);
  assert.equal((await f.call('register/confirm',{...reg,code:'AAAA'})).status,400);
  assert.equal((await f.call('reset/confirm',reg)).status,400);
  const results=await Promise.all([f.call('register/confirm',reg),f.call('register/confirm',reg)]);
  assert.equal(results.filter(x=>x.status===200).length,1);
  const profile=f.conn.prepare('select role,verified_email,organization from auth_users where username=?').get(setup.username);
  assert.deepEqual({...profile},{role:'reader',verified_email:email,organization:setup.organization});
  assert.equal((await f.call('login',setup)).status,200);
  const byAddress=await f.call('login',{username:email,password:setup.password});
  assert.equal(byAddress.account_id,setup.username);
  assert.equal(byAddress.email,email);
  const legacy=await f.call('login',setup);
  assert.equal(legacy.email,email);
  assert.equal(legacy.account_id,byAddress.account_id);
  assert.equal((await f.call('register/confirm',reg)).status,400);
});

test('only the bound owner mailbox can reset Franchuk, old passwords and sessions cease to work',async()=>{
  const f=await fixture();
  await f.call('reset/request',{email});
  assert.equal(f.mail.length,0);
  await f.call('reset/request',{email:owner});
  const confirm={email:owner,code:f.mail[0].code,password:setup.password};
  assert.equal((await f.call('reset/confirm',{...confirm,email})).status,400);
  assert.equal((await f.call('reset/confirm',confirm)).username,owner);
  const identity=await f.call('login',{username:'Franchuk',password:setup.password});
  assert.equal(identity.status,200);
  assert.equal((await f.call('reset/confirm',confirm)).status,400);
  f.at+=900;
  await f.call('reset/request',{email:owner});
  const reset={...confirm,code:f.mail[1].code,password:'new-long-password-for-test'};
  assert.equal((await f.call('reset/confirm',reset)).status,200);
  assert.equal((await f.call('session',null,{method:'GET',headers:{Authorization:'Bearer '+identity.session_token}})).status,401);
  assert.equal((await f.call('login',{username:'Franchuk',password:setup.password})).status,401);
  assert.equal((await f.call('login',{username:'Franchuk',password:reset.password})).status,200);
});

test('provider rejection allows retry, newer codes supersede old ones, and expired proofs fail',async()=>{
  const f=await fixture();
  f.fail=true;
  assert.equal((await f.call('register/request',{email})).status,503);
  f.fail=false;
  await f.call('register/request',{email});
  f.at+=61;
  await f.call('register/request',{email});
  assert.equal(f.mail.length,2);
  assert.equal((await f.call('register/confirm',{...setup,email,code:f.mail[0].code})).status,400);
  f.at+=900;
  assert.equal((await f.call('register/confirm',{...setup,email,code:f.mail[1].code})).status,400);
  assert.equal(f.conn.prepare('select count(*) as n from auth_email_codes').get().n,0);
});

test('send attempts share a durable per-client limit across requests',async()=>{
  const f=await fixture();
  for (let i=0;i<10;i++) assert.equal((await f.call('register/request',{email})).status,202);
  assert.equal((await f.call('register/request',{email})).status,429);
  f.at+=901;
  assert.equal((await f.call('register/request',{email})).status,202);
});

test('signup needs no separate username and email sign-in keeps a stable account ID',async()=>{
  const f=await fixture();
  const address='a'.repeat(64)+'@dsns.gov.ua';
  await f.call('register/request',{email:address});
  const {organization,password}=setup;
  const confirmed=await f.call('register/confirm',{email:address,code:f.mail[0].code,organization,password});
  assert.equal(confirmed.status,200);
  assert.equal(confirmed.username,address);
  const id=f.conn.prepare('select username from auth_users where verified_email=?').get(address).username;
  assert.notEqual(id,address);
  const identity=await f.call('login',{username:' '+address.toUpperCase()+' ',password});
  assert.equal(identity.status,200);
  assert.equal(identity.account_id,id);
  assert.equal(identity.role,'reader');
  assert.equal((await f.call('login',{username:address,password:'bad'})).status,401);
  assert.equal((await f.call('login',{username:email,password})).status,401);
  const headers={Authorization:'Bearer '+identity.session_token};
  const changed=await f.call('change-password',{current_password:password,new_password:'fresh-fixture-password'},{headers});
  assert.equal(changed.status,200);
  assert.equal((await f.call('login',{username:address,password:'fresh-fixture-password'})).account_id,id);
  f.conn.prepare('update auth_users set enabled=0 where username=?').run(id);
  assert.equal((await f.call('login',{username:address,password:'fresh-fixture-password'})).status,401);
});

test('reserved owner email works before recovery and never overrides an existing binding',async()=>{
  const f=await fixture();
  await f.store.setTempPassword('franchuk',setup.password);
  const login=username=>f.call('login',{username,password:setup.password});
  const temporary=await login(owner.toUpperCase());
  assert.equal(temporary.account_id,'franchuk');
  assert.equal(temporary.email,owner);
  const resume=token=>f.call('resume',{}, {headers:{Cookie:'argus_password_session='+token}});
  const restored=await resume(temporary.session_token);
  assert.equal(restored.email,owner);
  assert.equal(restored.username,'Franchuk');
  assert.equal(temporary.must_change_password,true);
  assert.equal((await login('franchuk@dsns.gov.ua')).status,401);
  assert.equal((await login('owner@dsns.gov.ua.invalid')).status,401);
  assert.equal((await login('Franchuk')).account_id,temporary.account_id);
  f.conn.prepare("update auth_users set verified_email=? where username='franchuk'").run(email);
  assert.equal((await login(owner)).status,401);
  assert.equal((await login(email)).account_id,'franchuk');
});
