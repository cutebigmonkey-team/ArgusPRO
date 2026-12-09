import assert from 'node:assert/strict';
import test from 'node:test';
import {createHandler} from '../src/handler.mjs';

const origin='https://argusnews.online';
const host='https://auth.argusnews.online';
const token='s'.repeat(43);
const base=()=>({username:'franchuk',display:'Franchuk',role:'reader',version:1,
  must_change:true,expires:Math.floor(Date.now()/1000)+53});
function fixture(){
  const sessions=new Map([[token,base()]]);
  let active=true,deleted=0;
  const handler=createHandler({allowedOrigins:[origin],drive:{assertFolder:async()=>{},folderId:'fixture-folder'},
    store:{
      getSessionAsync:async id=>sessions.get(id),
      activeAsync:async ()=>active,
      deleteSessionAsync:async id=>{deleted++;sessions.delete(id);},
      persistSessions:async ()=>{},
    }});
  const call=async (route,{method='POST',from=origin,cookie=true,bearer=false,type='application/json'}={})=>{
    const headers={};
    if(from)headers.Origin=from;
    if(cookie)headers.Cookie='argus_password_session='+token;
    if(bearer)headers.Authorization='Bearer '+token;
    if(type)headers['Content-Type']=type;
    const response=await handler(new Request(host+route,{method,headers}));
    return {status:response.status,headers:response.headers,body:await response.json()};
  };
  return {call,sessions,deactivate(){active=false;},deleted:()=>deleted};
}

test('valid same-site password cookie restores only for exact CORS Origin, preserves expiry and forced change',async()=>{
  const f=fixture();
  const original={...f.sessions.get(token)};
  const result=await f.call('/api/auth/resume');
  assert.equal(result.status,200);
  assert.equal(result.headers.get('Access-Control-Allow-Origin'),origin);
  assert.equal(result.headers.get('Access-Control-Allow-Credentials'),'true');
  assert.equal(result.headers.get('Cache-Control'),'no-store');
  assert.equal(result.headers.has('Set-Cookie'),false);
  assert.equal(result.body.session_token,token);
  assert.equal(result.body.account_id,'franchuk');
  assert.equal(result.body.must_change_password,true);
  assert.ok(result.body.expires_in<=53 && result.body.expires_in>0);
  assert.deepEqual(f.sessions.get(token),original);
  assert.equal((await f.call('/api/drive/folder',{method:'GET'})).status,403);
  const old=await f.call('/api/auth/session',{method:'GET'});
  assert.equal(old.status,200);
  assert.ok(!Object.hasOwn(old.body,'session_token'));
});

test('resume rejects cross-origin, same-site sibling, missing Origin, bearer and non-JSON requests',async()=>{
  const f=fixture();
  for(const options of [{from:'https://example.org'},{from:'https://other.argusnews.online'},{from:''},
                        {from:'null'},{bearer:true},{type:'text/plain'}]){
    const result=await f.call('/api/auth/resume',options);
    assert.equal(result.status,403,JSON.stringify(options));
    assert.ok(!Object.hasOwn(result.body,'session_token'));
  }
  assert.equal((await f.call('/api/auth/resume',{cookie:false})).status,401);
  assert.equal(f.deleted(),0);
});

test('expired, revoked and explicitly signed-out sessions never resume',async()=>{
  for(const state of ['expired','revoked','explicit_logout']){
    const f=fixture();
    if(state==='expired')f.sessions.get(token).expires=Math.floor(Date.now()/1000)-1;
    if(state==='revoked')f.deactivate();
    if(state==='explicit_logout'){
      assert.equal((await f.call('/api/auth/logout',{from:'https://other.argusnews.online'})).status,403);
      assert.equal(f.deleted(),0);
      const logout=await f.call('/api/auth/logout',{bearer:true});
      assert.equal(logout.status,200);
      assert.match(logout.headers.get('Set-Cookie'),/Max-Age=0/);
    }
    const result=await f.call('/api/auth/resume');
    assert.equal(result.status,401,state);
    assert.ok(!Object.hasOwn(result.body,'session_token'));
    assert.equal(f.sessions.has(token),false,state);
  }
});
