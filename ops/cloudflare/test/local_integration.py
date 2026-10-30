"""Opt-in test against `wrangler dev` on loopback, with public catalog feeds."""
import collections, json, sys, time, urllib.request, urllib.error
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from client import process
TOKEN='local-integration-test-token-not-for-deployment-123456'
def request(path,data=None,auth=True):
    headers={'Content-Type':'application/json'}
    if auth:headers['Authorization']='Bearer '+TOKEN
    req=urllib.request.Request('http://127.0.0.1:8788'+path,headers=headers,data=json.dumps(data).encode() if data is not None else None)
    with urllib.request.urlopen(req,timeout=45) as r:return json.load(r)
try:
    request('/health',auth=False)
    raise AssertionError('Unauthenticated access accepted')
except urllib.error.HTTPError as e:assert e.code==401
assert request('/health')['source_count']==20
first=request('/run',{})
second=request('/run',{})
assert second['scheduled']==0 and second['already_exists']==20,second
for _ in range(60):
    payload=request('/results')
    if len(payload['results'])==20:break
    time.sleep(1)
assert len(payload['results'])==20,request('/metrics')
records,posts,ids=process(payload)
assert len(set(ids))==20
assert len(posts)>0 and not any(r['parse_status']=='invalid_feed' for r in records),records
states=[request('/status?id='+identity)['status'] for identity in ids]
assert all(status=='complete' for status in states),states
metrics=request('/metrics')
assert sum(row['runs'] for row in metrics['rows'])==20,metrics
request('/ack',{'ids':ids});request('/ack',{'ids':ids})
assert request('/results')['results']==[]
report={'environment':'local_workerd_not_cloud_free_plan','first_dispatch':first,'duplicate_dispatch':second,
    'runs':len(records),'posts':len(posts),'statuses':dict(collections.Counter(r['status'] for r in records)),
    'parse_statuses':dict(collections.Counter(r['parse_status'] for r in records)),
    'workflow_states':dict(collections.Counter(states)), 'auth_rejected':True,'ack_replay_safe':True,'provider_cpu_ms':None,'provider_billed_steps':None}
target=Path(__file__).resolve().parents[1]/'reports/local-integration.json'
target.parent.mkdir(exist_ok=True);target.write_text(json.dumps(report,indent=2),encoding='utf-8')
print(json.dumps(report))
