import test from 'node:test';
import assert from 'node:assert/strict';
import {createWorkspaceData} from './workspace-data.mjs';
import {validateAnalysis} from './analysis.mjs';
const p={id:'one',platform:'rss',source_name:'ДСНС',text:'synthetic',published_at:'2026-10-30T10:00:00Z',files:[]};
const a={format:'argus-typesafe-v1',snapshot_sha256:'a'.repeat(64),reports:[],assessments:{one:{status:'completed',version:'argus-dsns-v1',needs_review:false,
  assessments:{topic:{value:'fire'},sentiment:{value:'negative'},critical:{value:true},complaint:{value:true},relevance:{value:true},resonance:{value:null},risk:{value:'high'}}}}};
test('classified topics, DSNS relevance, risk and sentiment reach the existing analytics contract',()=>{
  const response=createWorkspaceData({items:[p,{...p,id:'two'}]},a);
  const s=JSON.parse(response('/api/analytics/summary')).body;
  assert.equal(s.sentiment.negative,1);assert.equal(s.sentiment.neutral,0);
  assert.equal(s.ai.assessed,1);assert.equal(s.ai.unassessed,1);assert.equal(s.ai.relevant,1);assert.equal(s.ai.critical,1);
  assert.equal(s.ai.highRisk,1);assert.equal(s.ai.resonance,0);assert.equal(s.topics[0].label,'Пожежі');
  assert.equal(s.postsByDay[0].negative,1);
  assert.equal(JSON.parse(response('/api/analytics/summary?from=2026-10-31')).body.ai.assessed,0);
});
test('missing, blocked and uncertain results are never neutral or assessed',()=>{
  for(const status of ['blocked_privacy','uncertain','pending_budget']){
    const copy=structuredClone(a);copy.assessments.one.status=status;
    const s=JSON.parse(createWorkspaceData({items:[p]},copy)('/api/analytics/summary')).body;
    assert.equal(s.ai.assessed,0);assert.equal(s.ai.unassessed,1);assert.equal(s.sentiment.neutral,0);
  }
});
test('invalid analysis format fails closed',()=>{assert.throws(()=>validateAnalysis({}));assert.equal(validateAnalysis(a),a);});
