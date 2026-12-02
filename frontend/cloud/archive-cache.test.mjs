import test from 'node:test';
import assert from 'node:assert/strict';
import {createArchiveCache} from './archive-cache.mjs';
import {parseJsonBytes} from './json-parse.mjs';
import {stylesForHash} from './shell.mjs';

test('archive cache keeps one scope and rejects an empty payload', async () => {
  const rows = new Map();
  const cache = createArchiveCache({
    get: async key => rows.get(key) || null,
    set: async (key, value) => { rows.set(key, value); },
    clear: async () => { rows.clear(); },
  });
  await cache.save({scope: 'folder', id: 'file', version: '3', sha: 'abc', value: {items: [{id: '1'}], packages: []}});
  await cache.save({scope: 'folder', value: {items: 'nope'}});
  const loaded = await cache.load('folder');
  assert.equal(loaded.version, '3');
  assert.equal(loaded.value.items[0].id, '1');
  assert.equal(await cache.load('other'), null);
  await cache.purge();
  assert.equal(await cache.load('folder'), null);
});

test('small JSON stays on the main parser', async () => {
  const bytes = new TextEncoder().encode('{"ok":true}');
  assert.deepEqual(await parseJsonBytes(bytes), {ok: true});
});

test('section styles load only for the opened section', () => {
  assert.deepEqual(stylesForHash('#/'), []);
  assert.deepEqual(stylesForHash('#/tv'), ['television.css']);
  assert.deepEqual(stylesForHash('#/argus-ai'), ['rag-chat.css']);
  assert.deepEqual(stylesForHash('#/settings'), ['control-center.css']);
  assert.deepEqual(stylesForHash('#/comments'), []);
});
