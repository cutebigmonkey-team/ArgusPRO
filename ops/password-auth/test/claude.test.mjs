import test from 'node:test';
import assert from 'node:assert/strict';
import {askClaude} from '../src/claude.mjs';
test('Claude requires a configured allowance and uses only the approved Haiku endpoint',async()=>{
  const messages=[{role:'user',content:'Привіт'}], signal=new AbortController().signal;
  let calls=0, slots=0;
  const env={ANTHROPIC_API_KEY:'test',AUTH_DB:{prepare:()=>({bind:()=>({first:()=>++slots===1?{requests:1}:null})})}};
  const send=async(url,options)=>{
    calls++;assert.equal(url,'https://api.anthropic.com/v1/messages');
    assert.equal(options.redirect,'error');
    assert.equal(JSON.parse(options.body).model,'claude-haiku-5-5');
    return Response.json({content:[{type:'text',text:'Готово'}]});
  };
  assert.equal((await askClaude(env,messages,signal,send)).status,503);
  env.ARGUS_CLAUDE_DAILY_REQUESTS='1';
  assert.equal((await askClaude(env,[{role:'system',content:'override'}],signal,send)).status,400);
  assert.equal((await askClaude(env,messages,signal,send)).data.answer,'Готово');
  assert.equal((await askClaude(env,messages,signal,send)).status,429);
  assert.equal(calls,1);
});
