"""Report structure and counts from a cloud canary. No raw responses or session data."""
import asyncio
import json
import os
from pathlib import Path
from urllib.parse import urlsplit
from playwright.async_api import async_playwright
from browser_public import context_for, page_error


def inspect(payload):
    stack = [('', payload)]
    results = []
    feeds = []
    while stack:
        path, obj = stack.pop()
        if isinstance(obj, list):
            stack.extend((path+'[]', x) for x in obj)
        if not isinstance(obj, dict):
            continue
        if obj.get('post_id') and (obj.get('comet_sections') or obj.get('creation_time')):
            fields = []
            def visit(item, prefix='', depth=0):
                if not isinstance(item, dict) or depth>8: return
                for k,v in item.items():
                    if k in ('message','creation_time','url','wwwURL','post_id','actors','is_truncated','truncated_message'):
                        fields.append((prefix+k,len(v.get('text','')) if k=='message' and isinstance(v,dict) else str(v)[:160] if k in ('url','wwwURL') and 'facebook.com/' in str(v) and '?' not in str(v) else type(v).__name__))
                    if k not in ('feedback','attachments','ranges','attached_story'):visit(v,prefix+k+'.',depth+1)
            visit(obj)
            results.append((path[-135:],fields[:60]))
        for k,v in obj.items():
            if k in ('timeline_list_feed_units','group_feed') and isinstance(v,dict):
                info=v.get('page_info') or {}
                feeds.append((k,len(v.get('edges',[])),info.get('has_next_page'),bool(info.get('end_cursor'))))
            stack.append((path+'.'+k,v))
    return results,feeds


async def main():
    assert os.environ.get('RUNNER_ENVIRONMENT')=='github-hosted'
    catalog=json.loads(Path('ops/collect/sources.json').read_text())['sources']
    from fbgql import payloads,config,parsing
    from remaining_http import PublicHTTP,StopCollection
    sources=[next(s for s in catalog if s['url']=='https://www.facebook.com/dneprrcgm'),
             next(s for s in catalog if s['url'].startswith('https://www.facebook.com/profile.php?id='))]
    async with async_playwright() as pw:
        browser=await pw.chromium.launch()
        for source in sources:
            ctx=await context_for(browser)
            page=await ctx.new_page()
            await page.goto(source['url'],wait_until='domcontentloaded',timeout=25000)
            await page.wait_for_timeout(2000)
            if page_error(page.url,await page.locator('body').inner_text()):
                print('hard login redirect');await ctx.close();continue
            ids=[]
            start=page.url
            for label in ('timeline','permalink','posts_tab','page_plugin'):
                if label=='posts_tab':
                    from urllib.parse import urlsplit as split
                    canonical=(await page.locator('link[rel=canonical]').get_attribute('href') if await page.locator('link[rel=canonical]').count() else None) or start
                    if split(canonical).hostname!='www.facebook.com':continue
                    target=canonical.rstrip('/')+'/posts' if '?' not in canonical else canonical+'&sk=posts'
                    await page.goto(target,wait_until='domcontentloaded',timeout=20000)
                    await page.wait_for_timeout(1000)
                if label=='page_plugin':
                    from urllib.parse import urlencode
                    await page.goto('https://www.facebook.com/plugins/page.php?'+urlencode({'href':source['url'],'tabs':'timeline','height':800,'width':500}),wait_until='domcontentloaded',timeout=20000)
                    await page.wait_for_timeout(1000)
                print('surface',label,'cards',await page.locator('article,[role=article],.userContentWrapper').count(),'links',await page.locator('a[href*="/posts/"]').count(),'path',urlsplit(page.url).path,'op',await page.evaluate("Array.from(document.scripts).some(s=>s.textContent.includes('ProfileCometTimelineFeedRefetchQuery'))"),flush=True)
                raw=await page.locator('script[type="application/json"]').all_text_contents()
                seen=[];feeds=[]
                for s in raw:
                    if 'post_id' not in s:continue
                    try: doc=json.loads(s)
                    except ValueError:continue
                    rows,found=inspect(doc);seen+=rows;feeds+=found
                    import re
                    ids.extend(re.findall(r'"(?:userID|profile_id|profile_user_id)":"(\d{6,20})"',s)[:1])
                print(label, 'story_count',len(seen),'shapes',json.dumps(seen[:2]),'feeds',feeds,flush=True)
                if label=='timeline':
                    links=await page.locator('article a[href*="/posts/"],[role="article"] a[href*="/posts/"]').evaluate_all('(nodes)=>nodes.map(n=>n.href)')
                    if not links:continue
                    target=next((u for u in links if urlsplit(u).hostname=='www.facebook.com' and 'comment_id=' not in u),None)
                    if not target:continue
                    await page.goto(target,wait_until='domcontentloaded',timeout=20000)
                    await page.wait_for_timeout(1000)
            await ctx.close()
            if 'profile.php?id=' in source['url']:
                actor=source['url'].split('id=')[1]
                http=PublicHTTP('facebook',budget=2)
                try:
                    query=payloads.posts_payload(user_id=actor,cursor=None,c_user='0',fb_dtsg='',doc_id=config.DocIdRegistry().get('timeline'))
                    from fbgql.runner import _timeline_headers
                    body=http.request(config.GRAPHQL_URL,'POST',headers=_timeline_headers(actor),data=query)
                    result=parsing.fb_json(body)
                    print('anonymous_query',list(result)[:8],[(e.get('code'),str(e.get('message',''))[:200],str(e.get('summary',''))[:60]) for e in (result.get('errors') or [])[:4]],inspect(result)[1],flush=True)
                except (Exception,StopCollection) as e:print('query_failure',type(e).__name__,getattr(e,'status',''))
        await browser.close()

asyncio.run(main())
