import test from 'node:test';
import assert from 'node:assert/strict';
import {coverageView} from './coverage.mjs';
test('no fabricated coverage without measurements',()=>assert.equal(coverageView({}),null));
test('stale data and unknown utilization remain explicit',()=>{
  const v=coverageView({coverage:{at:'2026-11-05T08:00:00Z',registered:1198,successful_sources_5m:4,
    coverage_5m_all_percent:100*4/1198,platforms:{x:{registered:31,successful_sources_5m:0,error_rate_1h:1}}}},Date.parse('2026-11-05T08:06:00Z'));
  assert.equal(v.stale,true);assert.match(v.lines.join('\n'),/Дані застарілі/);
  assert.match(v.lines.join('\n'),/CPU: —/);assert.match(v.platforms[0],/0\/31/);
});
