"""Read-only Linux integration evidence, using a snapshot of registered sources."""
import asyncio
import json
import os
from pathlib import Path
import sys
import time
import subprocess
import tempfile

from run import collect_source, error_code, now, fetch
from runtime_policy import require_cloud

OUT=Path('collection/six-platform-probe')

async def main():
    require_cloud()
    from playwright.async_api import async_playwright
    import depth
    OUT.mkdir(parents=True,exist_ok=True)
    catalog=json.loads(Path(sys.argv[1]).read_text())
    result={'at':now(),'sha':os.getenv('GITHUB_SHA'),'runtime':os.getenv('ARGUS_COLLECTOR_RUNTIME','github-hosted'),
            'storage_write':False,'sources':[]}
    async with async_playwright() as pw:
        browser=await pw.chromium.launch(headless=True)
        for source in catalog['sources']:
            trace={'attempts':[]};depth.attempt_trace.set(trace)
            depth.bounded_poll.set(True)
            started=time.monotonic()
            try:
                rows,status,attempts=await asyncio.wait_for(collect_source(browser,source,5),40)
            except Exception as exc:
                rows,status,attempts=[],error_code(exc),trace['attempts']
            entry={'source_id':source['id'],'platform':source['platform'],'url':source['url'],
                   'checked_at':now(),'seconds':round(time.monotonic()-started,2),'status':status,
                   'attempts':attempts,'posts':rows}
            result['sources'].append(entry)
            (OUT/'result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2))
            print(json.dumps({k:entry[k] for k in ('source_id','platform','status','seconds')}),flush=True)
            print('SIX_PROBE '+json.dumps(entry,ensure_ascii=True),flush=True)
        await browser.close()
    if '--libraries' in sys.argv:
        from python_social_worker import instagram, classify
        from remaining_worker import skraper, fbgql
        from remaining_social import normalize
        from remaining_http import PublicHTTP, StopCollection
        result['candidates']=[]
        rate_limited=set()
        for source in catalog['sources']:
            platform=source['platform']
            if platform not in {'instagram','facebook','vk','ok'}:continue
            if platform in rate_limited:continue
            if platform=='instagram':
                # Each independent candidate has a single attempt; no cookies,
                # account login, proxy, retries or media file downloads.
                for tool in ('instaloader','gallery-dl'):
                    with tempfile.TemporaryDirectory() as temp:
                        output=Path(temp)/'rows.json'
                        if tool=='instaloader':
                            command=[sys.executable,str(Path(__file__).with_name('six_library_probe.py')),source['url'],str(output)]
                        else:
                            command=[sys.executable,'-m','gallery_dl','--dump-json','--range','1-5','--retries','0','-o','timeout=12',source['url']]
                        try:
                            p=await asyncio.to_thread(subprocess.run,command,capture_output=True,text=True,timeout=35)
                            data=json.loads(output.read_text()) if output.exists() else {'status':('invalid_cli_arguments' if p.returncode==2 else classify(RuntimeError(p.stderr))) if p.returncode else 'unverified_posts','exit_code':p.returncode,'rows':[]}
                            if tool=='gallery-dl' and p.returncode==0:
                                # Preserve raw metadata for review, without claiming
                                # output messages are normalized profile posts.
                                data['raw_metadata']=json.loads(p.stdout)
                        except Exception as exc:data={'status':classify(exc),'rows':[]}
                        entry={'tool':tool,'source_id':source['id'],'url':source['url'],**data}
                        result['candidates'].append(entry)
                        print('SIX_CANDIDATE '+json.dumps(entry,ensure_ascii=True),flush=True)
                        if entry['status']=='http_429':
                            rate_limited.add(platform)
                            break
            if platform in rate_limited:continue
            if platform=='facebook':
                detail={}
                try:
                    raw=await asyncio.to_thread(fbgql,source,PublicHTTP(platform,budget=3),5,detail)
                    rows=normalize(source,raw,5,'fbgql')
                    data={'status':'ok' if rows else 'unverified_posts','rows':rows,'details':detail}
                except StopCollection as exc:data={'status':exc.status,'rows':[],'details':detail}
                except Exception as exc:data={'status':error_code(exc),'error_type':type(exc).__name__,'rows':[],'details':detail}
                entry={'tool':'fbgql','source_id':source['id'],'url':source['url'],**data}
                result['candidates'].append(entry)
                print('SIX_CANDIDATE '+json.dumps(entry,ensure_ascii=True),flush=True)
                if entry['status']=='http_429':
                    rate_limited.add(platform)
                    continue
            with tempfile.TemporaryDirectory() as temp:
                detail={}
                try:
                    raw=await asyncio.to_thread(skraper,source,Path('/probe-tools'),PublicHTTP(platform,budget=3),Path(temp),detail,5)
                    rows=normalize(source,raw,5,'skraper')
                    data={'status':'ok' if rows else 'unverified_posts','rows':rows,'details':detail}
                except StopCollection as exc:data={'status':exc.status,'rows':[],'details':detail}
                except Exception as exc:data={'status':error_code(exc),'error_type':type(exc).__name__,'rows':[],'details':detail}
                entry={'tool':'skraper','source_id':source['id'],'url':source['url'],**data}
                result['candidates'].append(entry)
                print('SIX_CANDIDATE '+json.dumps(entry,ensure_ascii=True),flush=True)
                if entry['status']=='http_429':rate_limited.add(platform)
        (OUT/'result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2))
    return result

if __name__=='__main__':asyncio.run(main())
