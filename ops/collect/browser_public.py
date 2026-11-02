"""Bounded, logged-out browser collection, with incremental DOM extraction."""
import asyncio
import json
from pathlib import Path
import re
from urllib.parse import urlsplit, urlunsplit, urlencode, parse_qs


def facebook_owned(source,row,url):
    """Reject comments and unrelated/recommended stories in a profile feed."""
    if re.search(r'[?&](?:reply_)?comment_id=',url):return False
    target=urlsplit(source['url']);candidate=urlsplit(url)
    profile=target.path.strip('/').lower();path=candidate.path.strip('/').lower()
    author=urlsplit(row.get('ownerUrl') or '')
    from run import HOSTS
    owner=author.path.strip('/').lower() if author.hostname in HOSTS['facebook'] else ''
    if profile=='profile.php':
        identity=parse_qs(target.query).get('id',[''])[0]
        return bool(identity) and (str(row.get('ownerId',''))==identity or owner==identity or
            (owner=='profile.php' and parse_qs(author.query).get('id')==[identity]) or
            parse_qs(candidate.query).get('id')==[identity] or path.startswith(identity+'/posts/') or path.startswith(identity+'/videos/'))
    if '/posts/' in profile:profile=profile.split('/posts/')[0]
    if profile.startswith('groups/'):
        group='/'.join(profile.split('/')[:2]);return path.startswith(group+'/posts/')
    return bool(profile) and (owner==profile or any(path.startswith(profile+'/'+part+'/') for part in ('posts','videos','permalink','reel','reels')))


def normalize_rows(source,rows,limit):
    from run import HOSTS, IDENTITIES, post, social_url
    from public_embeds import timestamp
    platform=source['platform'];items={}
    for row in rows:
        if not isinstance(row,dict):continue
        url=row.get('url','')
        if not isinstance(url,str) or urlsplit(url).hostname not in HOSTS[platform]:continue
        match=re.search(IDENTITIES[platform],url)
        if not match:continue
        if platform=='facebook':
            from social_links import identity
            if not identity(url) or not facebook_owned(source,row,url):continue
            requested=identity(source['url'])
            if requested and requested['canonical_key']!='facebook:'+match[1]:continue
        if platform=='x' and urlsplit(url).path.split('/')[1].lower()!=urlsplit(source['url']).path.split('/')[1].lower():continue
        text=str(row.get('text') or '')
        media=(row.get('images') or [])+(row.get('videos') or [])
        if not text.strip() and not media:continue
        item=post(source,platform+':'+match[1],social_url(url),text,timestamp(row.get('publishedAt')),media)
        item.update(capture_mode='visible_public_card',text_may_be_truncated=True)
        items[item['canonical_key']]=item
        if len(items)>=limit:break
    return list(items.values())


async def context_for(browser):
    from run import safe_url
    context=await browser.new_context(locale='uk-UA',service_workers='block')
    async def route(route):
        try:
            if route.request.resource_type in ('media','font','image'):return await route.abort()
            await asyncio.to_thread(safe_url,route.request.url)
            await route.continue_()
        except Exception:await route.abort()
    await context.route('**/*',route)
    return context


def page_error(url,body):
    if '__jhash_' in body and '__jua_' in body:return 'challenge_required'
    if re.search(r'cf-chl-|/cdn-cgi/challenge-platform/|sorry, you have been blocked',body[:65536],re.I):return 'challenge_required'
    if re.search(r'captcha|verify you are human|just a moment|проверка браузера',body[:10000],re.I):return 'challenge_required'
    if re.search(r'/(?:login|accounts/login|checkpoint|auth)(?:/|\?|$)',url,re.I):return 'login_required'
    return None


async def collect(browser,source,limit):
    from run import error_code
    platform=source['platform']
    if platform in ('max','whatsapp'):raise ValueError('verified_post_identity_unavailable')
    adapter={'facebook':'Facebook','tiktok':'TikTok','instagram':'Instagram','vk':'Vk','ok':'Ok','threads':'Threads','x':'X'}[platform]
    if platform=='facebook':
        script=Path(__file__).with_name('facebook_cards.js').read_text(encoding='utf-8')
    else:
        cpp=(Path(__file__).resolve().parents[2]/'backend/src/platforms'/f'{adapter}Adapter.cpp').read_text()
        expression=re.search(r'extractionExpression\s*=\s*R"JS\((.*?)\)JS"',cpp,re.S)
        if not expression:raise ValueError('adapter_expression_missing')
        script=expression[1]
    targets=[source['url']]
    parsed=urlsplit(source['url'])
    if platform=='vk':targets=[urlunsplit(('https','m.vk.com',parsed.path,parsed.query,'')),source['url']]
    if platform=='instagram' and re.fullmatch(r'/[A-Za-z0-9_.]+/?',parsed.path):targets.append('https://www.instagram.com/'+parsed.path.strip('/')+'/embed/')
    if platform=='facebook':targets.append('https://www.facebook.com/plugins/page.php?'+urlencode({'href':source['url'],'tabs':'timeline','width':'500','height':'800'}))
    context=await context_for(browser);items={};last='no_public_posts'
    try:
        page=await context.new_page()
        for target in dict.fromkeys(targets):
            try:
                response=await page.goto(target,wait_until='domcontentloaded',timeout=15000)
                if response and response.status>=400:raise ValueError('http_'+str(response.status))
                await page.wait_for_timeout(1200)
                body=await page.locator('body').inner_text(timeout=2500)
                failure=page_error(page.url,body)
                if failure:raise ValueError(failure)
                scope=source
                if platform=='facebook':
                    from run import source_valid
                    if not source_valid({**source,'url':page.url}):raise ValueError('unexpected_destination')
                    if target==source['url'] and parsed.path.startswith('/share/') and not urlsplit(page.url).path.startswith('/share/'):
                        scope={**source,'url':page.url}
                # Collect before each scroll: virtualized feeds remove earlier cards.
                for step in range(4):
                    rows=await page.evaluate(script)
                    for item in normalize_rows(scope,rows,limit):
                        if platform=='facebook':
                            item['source_url']=source['url']
                            item['capture_mode']='facebook_page_plugin' if target!=source['url'] else 'facebook_public_timeline'
                        items[item['canonical_key']]=item
                    if len(items)>=limit:break
                    await page.evaluate('window.scrollBy(0,window.innerHeight)')
                    await page.wait_for_timeout(900)
                if items:return list(items.values())[:limit]
                last='login_required' if re.search(r'sign in|log in|увійти|войти',body,re.I) else 'no_public_posts'
            except Exception as error:
                last=error_code(error)
                if last in ('http_429','challenge_required') or (platform=='facebook' and last in ('http_401','http_403','login_required','unexpected_destination')):
                    raise ValueError(last) from None
        if last!='no_public_posts':raise ValueError(last)
        return []
    finally:await context.close()


async def website(browser,source,limit):
    """Render JavaScript news sites using the same dated-article acceptance rules."""
    from run import feed_posts
    from article_enrichment import row_post
    from web_pages import article_rows,article_links
    context=await context_for(browser)
    try:
        page=await context.new_page()
        async def read(url):
            response=await page.goto(url,wait_until='domcontentloaded',timeout=15000)
            if response and response.status>=400:raise ValueError('http_'+str(response.status))
            await page.wait_for_timeout(800)
            body=await page.content()
            if len(body)>8*1024**2:raise ValueError('response_too_large')
            error=page_error(page.url,await page.locator('body').inner_text(timeout=2000))
            if error:raise ValueError(error)
            return body,page.url
        body,url=await read(source['url']);feed=feed_posts(source,body,limit)
        if feed:return feed
        rows=article_rows(body,url)
        if not rows:
            for link in article_links(body,url,min(limit,3)):
                try:
                    body,final=await read(link);rows.extend(article_rows(body,final))
                except ValueError as error:
                    if str(error) in ('http_429','challenge_required'):raise
                    continue
        items=[]
        for row in rows[:limit]:
            item=row_post(source,row)
            item['rendered_by']='playwright';items.append(item)
        return items
    finally:await context.close()
