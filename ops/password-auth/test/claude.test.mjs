import test from 'node:test';
import assert from 'node:assert/strict';
import {DatabaseSync} from 'node:sqlite';
import {readFileSync} from 'node:fs';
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

test('unlimited chat counts further requests after the daily allowance has been used', async t => {
  const db = new DatabaseSync(':memory:');
  t.after(() => db.close());
  db.exec(readFileSync(new URL('../migrations/006_claude_usage.sql', import.meta.url), 'utf8'));
  const env = {
    ANTHROPIC_API_KEY: 'test',
    AUTH_DB: {prepare: sql => ({bind: (...args) => ({first: () => db.prepare(sql).get(...args)})})},
  };
  let calls = 0;
  const send = () => {
    calls++;
    return Response.json({content: [{type: 'text', text: 'Готово'}]});
  };
  const ask = () => askClaude(env, [{role: 'user', content: 'Привіт'}], new AbortController().signal, send);
  env.ARGUS_CLAUDE_DAILY_REQUESTS = '1';
  assert.equal((await ask()).status, 200);
  assert.equal((await ask()).status, 429);
  env.ARGUS_CLAUDE_DAILY_REQUESTS = 'unlimited';
  assert.equal((await ask()).status, 200);
  assert.equal((await ask()).status, 200);
  assert.equal(db.prepare('SELECT requests FROM claude_usage').get().requests, 3);
  env.ARGUS_CLAUDE_DAILY_REQUESTS = '2';
  assert.equal((await ask()).status, 429);
  env.ARGUS_CLAUDE_DAILY_REQUESTS = 'invalid';
  assert.equal((await ask()).status, 503);
  assert.equal(calls, 3);
});
