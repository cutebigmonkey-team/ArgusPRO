"""Read-only Linux integration evidence, using a snapshot of registered sources."""
import asyncio
import json
import os
from pathlib import Path
import sys
import time

from run import collect_source, error_code, now, fetch
from runtime_policy import require_cloud

OUT=Path('collection/six-platform-probe')

async def main():
    require_cloud()
    from playwright.async_api import async_playwright
    import depth
    OUT.mkdir(parents=True,exist_ok=True)
    catalog=json.loads(Path(sys.argv[1]).read_text())
    result={'at':now(),'sha':os.getenv('GITHUB_SHA'),'runtime':'github-hosted',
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
        await browser.close()
    return result

if __name__=='__main__':asyncio.run(main())
