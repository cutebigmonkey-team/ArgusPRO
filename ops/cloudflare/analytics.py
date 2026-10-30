"""Retrieve provider metrics; unavailable analytics remain explicitly unavailable."""
import datetime as dt
import json
import os
from pathlib import Path
import urllib.request
from client import NoRedirect

QUERY='''query Prototype($accountTag: string!, $start: Time!, $end: Time!) {
  viewer { accounts(filter: {accountTag: $accountTag}) {
    workersInvocationsAdaptive(limit: 100, filter: {scriptName: "argus-feeds-prototype", datetime_geq: $start, datetime_leq: $end}) {
      dimensions { status }
      sum { requests errors subrequests }
      quantiles { cpuTimeP50 cpuTimeP99 }
    }
    workflowsAdaptive(limit: 10000, filter: {workflowName: "argus-feed-probe", datetime_geq: $start, datetime_leq: $end}, orderBy: [datetime_ASC]) {
      datetime eventType instanceId stepCount wallTime
    }
  }}
}'''

def collect(output):
    token=os.environ.get('CLOUDFLARE_ANALYTICS_TOKEN','')
    account=os.environ.get('CLOUDFLARE_ACCOUNT_ID','')
    report={'status':'unavailable','reason':'analytics_credentials_not_configured'}
    if token and account:
        now=dt.datetime.now(dt.timezone.utc)
        data={'query':QUERY,'variables':{'accountTag':account,'start':(now-dt.timedelta(hours=24)).isoformat(),'end':now.isoformat()}}
        req=urllib.request.Request('https://api.cloudflare.com/client/v4/graphql',data=json.dumps(data).encode(),
            headers={'Authorization':'Bearer '+token,'Content-Type':'application/json'})
        try:
            with urllib.request.build_opener(NoRedirect()).open(req,timeout=45) as response:raw=response.read(8*1024*1024+1)
            if len(raw)>8*1024*1024:raise ValueError('response_too_large')
            result=json.loads(raw)
            if result.get('errors'):report={'status':'unavailable','reason':'provider_graphql_error','error_count':len(result['errors'])}
            else:report={'status':'available','window_end':now.isoformat(),'raw_provider_data':result.get('data'),
                'note':'Provider analytics may be sampled/delayed; stepCount is per-instance state, not an additive billing counter. Raw CPU quantiles retain provider units.'}
        except Exception as error:report={'status':'unavailable','reason':type(error).__name__}
    Path(output).write_text(json.dumps(report,indent=2),encoding='utf-8')
    print('Provider analytics:',report['status'])

if __name__=='__main__':collect('collection/cloudflare-prototype/analytics.json')
