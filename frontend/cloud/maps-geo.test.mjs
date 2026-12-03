import test from 'node:test';
import assert from 'node:assert/strict';
import {aggregateGeoPosts, isSensitiveText, resolvePlace} from './maps-geo.mjs';
import {createWorkspaceData} from './workspace-data.mjs';

test('oblast names stay oblasts and sensitive cities roll up', () => {
  assert.equal(resolvePlace('Київська область').label, 'Київська область');
  assert.equal(resolvePlace('Київська область').level, 'region');
  assert.equal(resolvePlace('Київ, Україна').label, 'Київ');
  assert.equal(resolvePlace('Луцьк').label, 'Луцьк');
  assert.equal(resolvePlace('Луцьк').level, 'city');
  const rolled = resolvePlace('Луцьк', {sensitive: true});
  assert.equal(rolled.label, 'Волинська область');
  assert.equal(rolled.aggregated, true);
});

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

test('geo post total counts the region before the page limit', () => {
  const response = createWorkspaceData({
    updated_at: '2026-12-02T10:00:00Z',
    items: [1, 2, 3].map((n) => ({
      id: 'p' + n, platform: 'rss', origin: 'general', source_name: 'A', region: 'Львів',
      published_at: '2026-12-01T12:00:00Z', text: 'Новина ' + n, url: 'https://example.org/' + n,
    })),
  });
  const posts = JSON.parse(response('/api/maps/geo/posts?region=' + encodeURIComponent('Львів') + '&limit=1')).body;
  assert.equal(posts.total, 3);
  assert.equal(posts.posts.length, 1);
  const again = JSON.parse(response('/api/maps/geo/posts?region=' + encodeURIComponent('Львів') + '&limit=1')).body;
  assert.equal(again.total, 3);
});
