import test from 'node:test';
import assert from 'node:assert/strict';
import {createJournal} from './journal.mjs';
import {createWorkspaceData} from './workspace-data.mjs';
import {refreshInterval} from './refresh-settings.mjs';
import {createVisibility} from './client-visibility.mjs';

const ref=n=>({first:n,last:n,id:'file000000'+n,sha:String(n).padStart(64,'0')});
const row=(id,extra={})=>({id,platform:'rss',url:'https://example.org/'+id,text:id,files:[],
  origin:'unknown',published_at:null,observed_at:'2026-11-13T10:00:00Z',discovered_at:'2026-11-13T10:00:00Z',...extra});

test('verified journal delivery is visible immediately in discovery API without inventing publication dates',async()=>{
  const base={items:[],packages:[],updated_at:'2026-11-13T09:00:00Z'};
  const snapshot=await createJournal()(base,ref(1),async()=>({items:[row('new')],previous:null,updated_at:'2026-11-13T10:00:01Z'}));
  const api=createWorkspaceData(snapshot),get=query=>JSON.parse(api('/api/posts?'+query)).body.posts;
  assert.equal(get('origin=all&sort=discovered_at&time_basis=discovered_at&from=2026-11-13').length,1);
  assert.equal(get('time_basis=published_at&from=2026-11-13').length,0);
  assert.equal(get('origin=dsns').length,0);
  assert.equal(get('origin=general').length,0);
  assert.equal(get('')[0].publishedAt,'');
  assert.equal(snapshot.updated_at,'2026-11-13T10:00:01Z');
});

test('cold start uses compacted checkpoint and steady refresh fetches no old pages',async()=>{
  const read=createJournal(),base={items:[row('old')],packages:[],live_checkpoint:ref(100)};
  let loads=0;
  const snapshot=await read(base,ref(101),async cursor=>{loads++;assert.equal(cursor.last,101);return {items:[row('new')],previous:ref(100)};});
  assert.equal(loads,1);assert.equal(snapshot.items.length,2);
  assert.equal(await read(base,ref(101),()=>assert.fail('unchanged page reloaded')),snapshot);
});

test('failed catch-up and invalid checkpoint/head do not poison later retries',async()=>{
  const read=createJournal(),base={items:[],packages:[],live_checkpoint:ref(3)};
  await assert.rejects(read(base,ref(2),()=>assert.fail()));
  await assert.rejects(read(base,ref(4),async()=>{throw Error('offline');}));
  const snapshot=await read(base,ref(4),async()=>({items:[row('new')],previous:ref(3)}));
  assert.equal(snapshot.items.length,1);
});

test('rendering is unknown until measured by a supported client, separate from API visibility',()=>{
  let now=1000;const ledger=createVisibility({clock:()=>now,renderSupported:true,capacity:2});
  ledger.api([row('one')]);assert.equal(ledger.snapshot().windows['5m'].rendered_observed,0);
  ledger.rendered('not-in-api');ledger.rendered('one');
  assert.equal(ledger.snapshot().windows['5m'].rendered_observed,1);
  assert.equal(ledger.snapshot().windows['24h'].complete_window,false);
  ledger.api([row('two'),row('three')]);assert.equal(ledger.snapshot().truncated,true);
  assert.equal(createVisibility().snapshot().windows['5m'].rendered_observed,null);
  ledger.reset();assert.equal(ledger.snapshot().windows['5m'].api_visible_observed,0);
});

test('refresh configuration is bounded and defaults to seven seconds',()=>{
  assert.equal(refreshInterval(),7000);assert.equal(refreshInterval({refreshIntervalMs:2000}),2000);
  assert.equal(refreshInterval({refreshIntervalMs:0}),7000);assert.equal(refreshInterval({refreshIntervalMs:60001}),7000);
});
