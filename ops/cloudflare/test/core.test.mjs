import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { SOURCES } from '../src/sources.mjs';
import { authorized, boundedText, fetchFeed, hourKey, runId, validateSources, MAX_BYTES } from '../src/core.mjs';

test('20 unique verified feeds belong to the existing catalog', () => {
  validateSources(SOURCES);
  const catalog = JSON.parse(readFileSync(new URL('../../collect/sources.json', import.meta.url), 'utf8'));
  for (const source of SOURCES) {
    assert.ok(catalog.sources.some(item => item.id === source.id && item.url === source.url));
    assert.equal(source.status, 'verified_feed');
  }
  assert.throws(() => validateSources([...SOURCES.slice(1), SOURCES[1]]), /duplicate/);
  assert.throws(() => validateSources(SOURCES.slice(1)), /20/);
});
test('hour IDs deduplicate cron/manual launches and separate UTC hours', () => {
  assert.equal(hourKey('2026-10-30T12:59:59Z'), '2026-10-30T12:00:00.000Z');
  assert.equal(runId(SOURCES[0].id, '2026-10-30T12:01Z'), runId(SOURCES[0].id, '2026-10-30T12:59Z'));
  assert.notEqual(runId(SOURCES[0].id, '2026-10-30T12:01Z'), runId(SOURCES[0].id, '2026-10-30T13:01Z'));
});
test('never follows redirects or retries restricted responses', async () => {
  for (const status of [301, 302, 401, 403, 429, 500]) {
    let calls = 0;
    const result = await fetchFeed(SOURCES[0], {}, async (_, options) => {
      calls++; assert.equal(options.redirect, 'manual');
      assert.equal(options.headers.Cookie, undefined);
      return new Response('blocked', { status, headers: { location: 'http://127.0.0.1/' } });
    });
    assert.equal(calls, 1); assert.equal(result.body, null);
    assert.notEqual(result.status, 'fetched');
  }
});
test('conditional requests and 304 never create empty fake feeds', async () => {
  const result = await fetchFeed(SOURCES[0], { etag: '"v1"' }, async (_, options) => {
    assert.equal(options.headers['If-None-Match'], '"v1"'); return new Response(null, { status: 304 });
  });
  assert.equal(result.status, 'not_modified'); assert.equal(result.body, null);
});
test('bounded reader rejects declared and streamed oversized responses', async () => {
  await assert.rejects(boundedText(new Response('x', { headers: { 'content-length': MAX_BYTES + 1 } })), /too_large/);
  await assert.rejects(boundedText(new Response('x'.repeat(MAX_BYTES + 1))), /too_large/);
  assert.equal(await boundedText(new Response('Привіт')), 'Привіт');
});
test('HTML challenge and network failure are measured as failures', async () => {
  assert.equal((await fetchFeed(SOURCES[0], {}, async () => new Response('<html>captcha</html>'))).status, 'not_a_feed');
  assert.equal((await fetchFeed(SOURCES[0], {}, async () => { throw new Error('network'); })).status, 'fetch_error');
  const r = await fetchFeed(SOURCES[0], {}, async () => new Response('<feed xmlns="http://www.w3.org/2005/Atom"><entry/></feed>'));
  assert.equal(r.status, 'fetched'); assert.ok(r.bytes > 0);
});
test('private endpoints fail closed without a strong token', async () => {
  const token = 'a'.repeat(48);
  assert.equal(await authorized(new Request('https://example.com'), token), false);
  assert.equal(await authorized(new Request('https://example.com', { headers: { Authorization: `Bearer ${token}` } }), token), true);
  assert.equal(await authorized(new Request('https://example.com', { headers: { Authorization: `Bearer ${token}x` } }), token), false);
  assert.equal(await authorized(new Request('https://example.com'), ''), false);
});
