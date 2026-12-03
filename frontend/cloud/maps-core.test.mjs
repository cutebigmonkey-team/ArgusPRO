import test from 'node:test';
import assert from 'node:assert/strict';
import {FRAME_ALLOWLIST, MAPS, defaultMapId, isFrameAllowed, mapById, themedExternalUrl} from './maps-catalog.mjs';
import {catalogGroups, mapModeLabel, openUrlFor, probeReachability, readPrefs, resolveTheme, writePrefs} from './maps-core.mjs';

test('catalog is a single ARGUS maps list with nine provider maps and no Media map', () => {
  assert.equal(MAPS.length, 9);
  assert.ok(MAPS.every((m) => m.group === 'argus'));
  assert.equal(mapById('media'), null);
  assert.ok(mapById('dimap'));
  for (const id of ['nahr', 'mapa-ua', 'alerts', 'deepstate', 'ukrdaily', 'ria', 'globalmap', 'bezsvitla']) {
    assert.ok(mapById(id), id);
  }
  assert.equal(defaultMapId(), 'dimap');
  assert.deepEqual(catalogGroups().map((g) => g.id), ['argus']);
  assert.equal(catalogGroups()[0].items.length, 9);
});

test('iframe maps stay inside the allowlist and open inside ARGUS', () => {
  const embedded = MAPS.filter((m) => m.mode === 'iframe');
  assert.ok(embedded.length >= 6);
  for (const map of embedded) {
    assert.ok(isFrameAllowed(map.embedUrl || map.url), map.id);
    assert.equal(mapModeLabel(map, 'uk'), 'в ARGUS');
  }
  assert.ok(FRAME_ALLOWLIST.includes('https://dimap.live'));
  assert.ok(FRAME_ALLOWLIST.includes('https://mapa.ua'));
  assert.ok(FRAME_ALLOWLIST.includes('https://bezsvitla.com.ua'));
  assert.equal(isFrameAllowed('https://evil.example/'), false);
});

test('Bezsvitla embeds the outage schedule site inside ARGUS', () => {
  const map = mapById('bezsvitla');
  assert.equal(map.mode, 'iframe');
  assert.equal(map.embedUrl, 'https://bezsvitla.com.ua/');
  assert.ok(isFrameAllowed(map.embedUrl));
});

test('MAPA UA uses the official embed endpoint', () => {
  const mapa = mapById('mapa-ua');
  assert.equal(mapa.mode, 'iframe');
  assert.match(mapa.embedUrl, /mapa\.ua\/embed/);
  assert.match(themedExternalUrl(mapa, 'light'), /embed#.*mode=light/);
  assert.match(openUrlFor(mapa, 'dark'), /mode=dark/);
});

test('RIA carries a Russian state-media disclaimer and is not marked embeddable', () => {
  const ria = mapById('ria');
  assert.equal(ria.mode, 'external');
  assert.match(ria.disclaimerUk, /державне медіа/i);
  assert.match(ria.noteUk, /не є незалежно перевіреними/i);
});

test('blocked providers open in a new tab instead of an iframe', () => {
  for (const id of ['nahr', 'ukrdaily', 'ria']) {
    const map = mapById(id);
    assert.equal(map.mode, 'external', id);
    assert.equal(isFrameAllowed(map.url), false, id);
    assert.match(map.url, /^https:\/\//);
    assert.match(map.noteUk, /новій вкладці/);
    assert.equal(mapModeLabel(map, 'uk'), 'нова вкладка');
    assert.equal(mapModeLabel(map, 'en'), 'new tab');
  }
});

test('preferences persist selected map and panel state', () => {
  const store = new Map();
  const storage = {
    getItem: (k) => store.get(k) ?? null,
    setItem: (k, v) => store.set(k, v),
  };
  assert.equal(readPrefs(storage).mapId, 'dimap');
  assert.equal(writePrefs({mapId: 'deepstate', panelCollapsed: true, theme: 'light'}, storage), true);
  assert.deepEqual(readPrefs(storage), {mapId: 'deepstate', panelCollapsed: true, theme: 'light'});
  assert.equal(readPrefs(storage, 'missing').mapId, 'dimap');
  storage.setItem('argus-maps-v1', JSON.stringify({mapId: 'media', panelCollapsed: true, theme: 'dark'}));
  assert.deepEqual(readPrefs(storage), {mapId: 'dimap', panelCollapsed: true, theme: 'dark'});
  assert.equal(writePrefs({mapId: 'nope', panelCollapsed: false, theme: 'weird'}, storage), true);
  assert.equal(readPrefs(storage).mapId, 'dimap');
  assert.equal(readPrefs(storage).theme, 'system');
});

test('theme helpers resolve system preference', () => {
  assert.equal(resolveTheme('dark'), 'dark');
  assert.equal(resolveTheme('light'), 'light');
  assert.equal(resolveTheme('system', () => ({matches: true})), 'dark');
  assert.equal(openUrlFor(mapById('media'), 'dark'), '');
});

test('reachability probe treats opaque no-cors success as reachable', async () => {
  const ok = await probeReachability('https://example.test/', {
    timeoutMs: 50,
    fetchImpl: async () => undefined,
    now: () => 1_700_000_000_000,
  });
  assert.equal(ok.ok, true);
  assert.equal(ok.at, new Date(1_700_000_000_000).toISOString());
  const bad = await probeReachability('https://example.test/', {
    timeoutMs: 50,
    fetchImpl: async () => { throw new Error('offline'); },
  });
  assert.equal(bad.ok, false);
});
