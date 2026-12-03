import test from 'node:test';
import assert from 'node:assert/strict';
import {parseJson} from './json-parse.mjs';
import {snapshotForCache} from './archive-cache.mjs';

test('small JSON stays on the caller thread', () => {
  assert.deepEqual(parseJson('{"ok":true}'), {ok: true});
});

test('archive cache keeps posts and drops secrets or empty snapshots', () => {
  const posts = snapshotForCache({items:[{id:'1'}], updated_at:'2026-12-03T00:00:00Z'});
  assert.equal(posts.snapshot.items[0].id, '1');
  assert.equal(snapshotForCache({items:[]}), null);
  assert.equal(snapshotForCache({items:[{id:'1'}], access_token:'secret'}), null);
  assert.equal(snapshotForCache({items:[{id:'1'}], password:'secret'}), null);
  assert.equal(snapshotForCache(null), null);
});
