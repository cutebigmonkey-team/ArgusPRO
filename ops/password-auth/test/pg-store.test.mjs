import test from 'node:test';
import assert from 'node:assert/strict';

const TEMP = 'TempPassword!234567890';

test('pg/pglite store keeps Franchuk hash and temp expiry across new store instances', async () => {
  process.env.ARGUS_AUTH_STORE = 'postgres';
  delete process.env.DATABASE_URL;
  delete process.env.ARGUS_AUTH_DATA_DIR;

  // Fresh module graph so PGlite boots clean for this test file.
  const {PgAuthStore} = await import('../src/pg-store.mjs?' + Date.now());
  const first = await new PgAuthStore().load();
  await first.setTempPassword('Franchuk', TEMP);
  const row = await first.userAsync('Franchuk');
  assert.equal(row.must_change, true);
  assert.ok(row.temp_expires > Math.floor(Date.now() / 1000));
  assert.ok(row.hash);
  assert.equal(row.email, undefined);

  const sessionId = 'sess-persist-1';
  await first.putSessionAsync(sessionId, {
    username: row.username,
    display: row.display,
    version: row.version,
    role: row.role,
    must_change: true,
    expires: Math.floor(Date.now() / 1000) + 3600,
  });

  const second = await new PgAuthStore().load();
  const again = await second.userAsync('Franchuk');
  assert.equal(again.hash, row.hash);
  assert.equal(again.temp_expires, row.temp_expires);
  assert.equal(again.must_change, true);
  const session = await second.getSessionAsync(sessionId);
  assert.equal(session.username, 'franchuk');
  const identity = await second.authenticate('Franchuk', TEMP);
  assert.equal(identity.must_change, true);

  await second.consumeBootstrap();
  assert.equal(await second.isBootstrapConsumed(), true);
  assert.equal(await first.isBootstrapConsumed(), true);
});
