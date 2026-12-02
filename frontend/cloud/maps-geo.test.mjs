import test from 'node:test';
import assert from 'node:assert/strict';
import {aggregateGeoPosts, isSensitiveText, resolvePlace} from './maps-geo.mjs';
import {createWorkspaceData} from './workspace-data.mjs';

test('resolvePlace never invents coordinates for unknown regions', () => {
  assert.equal(resolvePlace(''), null);
  assert.equal(resolvePlace('невідоме село XYZ'), null);
  const kyiv = resolvePlace('м. Київ');
  assert.equal(kyiv.label, 'Київ');
  assert.ok(kyiv.confidence >= 0.85);
  assert.equal(kyiv.lat, 50.4501);
});

test('sensitive war mentions aggregate city hits to region level', () => {
  assert.equal(isSensitiveText('Обстріл околиць'), true);
  const place = resolvePlace('Харків', {sensitive: true});
  assert.equal(place.level, 'region');
  assert.equal(place.label, 'Харківська область');
  assert.equal(place.aggregated, true);
  assert.ok(place.confidence <= 0.65);
});

test('aggregateGeoPosts counts located and unlocated archive rows', () => {
  const result = aggregateGeoPosts([
    {id: '1', region: 'Львів', platform: 'telegram', category: 'info', publicationDay: '2026-12-01', title: 'Новина'},
    {id: '2', region: '', platform: 'rss', category: '', publicationDay: '2026-12-01', title: 'Без місця'},
    {id: '3', region: 'Львівська область', platform: 'telegram', category: 'info', publicationDay: '2026-12-02', title: 'Ще'},
  ], {maxPoints: 10});
  assert.equal(result.unlocated, 1);
  assert.ok(result.located >= 2);
  assert.ok(result.points.some((p) => p.label.includes('Львів')));
});

test('workspace maps geo endpoints return aggregates without fabricating posts', () => {
  const response = createWorkspaceData({
    updated_at: '2026-12-02T10:00:00Z',
    items: [
      {id: 'a', platform: 'rss', origin: 'general', source_name: 'A', region: 'Одеса', published_at: '2026-12-01T12:00:00Z', text: 'Порт', url: 'https://example.org/a'},
      {id: 'b', platform: 'telegram', origin: 'dsns', source_name: 'B', region: '', published_at: '2026-12-01T13:00:00Z', text: 'Без регіону', url: 'https://example.org/b'},
      {id: 'c', platform: 'rss', origin: 'general', source_name: 'A', region: 'Одеса', published_at: '2026-12-01T14:00:00Z', text: 'Обстріл району', url: 'https://example.org/c'},
    ],
  });
  const geo = JSON.parse(response('/api/maps/geo')).body;
  assert.equal(geo.unlocated, 1);
  assert.ok(geo.points.length >= 1);
  assert.ok(geo.points.every((p) => Number.isFinite(p.lat) && Number.isFinite(p.lng) && p.confidence > 0));
  const region = geo.points[0].id;
  const posts = JSON.parse(response('/api/maps/geo/posts?region=' + encodeURIComponent(region))).body;
  assert.ok(posts.posts.length >= 1);
  assert.ok(posts.posts.every((p) => p.id && !p.sample));
});
