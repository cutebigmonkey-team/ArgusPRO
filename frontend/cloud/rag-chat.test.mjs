import test from 'node:test';
import assert from 'node:assert/strict';
import {safeLink,readEvents} from './rag-chat.mjs';
const stream=(chunks)=>new ReadableStream({start(controller){for(const chunk of chunks)controller.enqueue(new TextEncoder().encode(chunk));controller.close();}});
test('source links reject scripts and embedded credentials',()=>{assert.equal(safeLink('javascript:alert(1)'),'');assert.equal(safeLink('https://key@host.test/a'),'');assert.equal(safeLink('https://t.me/test/12'),'https://t.me/test/12');});
test('SSE survives split frames and preserves Ukrainian',async()=>{const events=[];await readEvents(stream(['data: {"type":"del','ta","text":"Привіт"}\n','\ndata: {"type":"done"}\n\n']),event=>events.push(event));assert.equal(events[0].text,'Привіт');assert.equal(events.length,2);});
test('interrupted stream never pretends completion',async()=>{await assert.rejects(()=>readEvents(stream(['data: {"type":"delta","text":"a"}\n\n']),()=>{}),/перервано/);});
test('rate limit has clear user message',async()=>{await assert.rejects(()=>readEvents(stream(['data: {"type":"error","code":"rate_limit"}\n\n']),()=>{}),/Ліміт/);});
test('abort stops stream',async()=>{const controller=new AbortController();controller.abort();await assert.rejects(()=>readEvents(stream([]),()=>{},controller.signal),{name:'AbortError'});});
import {dateFilters} from './rag-chat.mjs';
test('date filters use Kyiv and preserve daylight-saving day lengths',()=>{
  const spring=dateFilters('2026-03-29','2026-03-29');
  assert.equal(spring.from,'2026-03-28T22:00:00.000Z');assert.equal(spring.to,'2026-03-29T21:00:00.000Z');
  const autumn=dateFilters('2026-10-25','2026-10-25');
  assert.equal(autumn.from,'2026-10-24T21:00:00.000Z');assert.equal(autumn.to,'2026-10-25T22:00:00.000Z');
});
