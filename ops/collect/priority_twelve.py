"""Measure twelve independent public readers on the reviewed ARGUS catalog."""
import asyncio
import json
import os
from pathlib import Path
import sys
import time
from urllib.parse import urlsplit

from cloud_social import library, require_cloud, threads
from run import error_code, source_valid

LIMIT = 5
FB = ['https://www.facebook.com/dsns.gov.ua', 'https://www.facebook.com/101obuhiv']
IG = ['https://www.instagram.com/dsns_chernihiv', 'https://www.instagram.com/bs_dsns']
TT = ['https://www.tiktok.com/@dsns.kharkiv', 'https://www.tiktok.com/@dsns_official']
WEB = ['https://avia.dsns.gov.ua/', 'https://finance.mail.ru/article/siluanov-gotovyasheesya-povyshenie-nalogov-yavlyaetsya-fejkom-69208520']

GROUPS = {
    'facebook': {'facebook-cli': FB},
    'social': {'facebook-scraper': FB, 'Instaloader': IG,
               'threads-crawler': ['https://www.threads.com/@dsns_kyiv', 'https://www.threads.com/@ukr_hmc']},
    'remaining': {'fbgql': FB, 'Skraper': FB + IG + ['https://vk.com/club30854744', 'https://ok.ru/group/54420884160512']},
    'embeds': {'gallery-dl': IG + FB, 'RSS-Bridge': FB + IG},
    'tiktok': {'tiktok-cli': TT},
    'x': {'Pravaha': ['https://x.com/sesu_ua', 'https://x.com/dsns_mykol']},
    'video': {'yt-dlp': ['https://www.youtube.com/@DSNSCV', 'https://www.youtube.com/@DSNSKHM',
                         'https://rutube.ru/live/video/88f6485ee28d56daf13302ac6fe3d931'] + TT},
    'browser': {'Crawl4AI': FB + ['https://t.me/chernihivchm'] + WEB +
                            ['https://www.whatsapp.com/channel/0029VamWIMoDTkK2VDF2sB0R']},
}


async def crawl(source):
    from bs4 import BeautifulSoup
    from crawl4ai import AsyncWebCrawler, BrowserConfig, CacheMode, CrawlerRunConfig
    from article_enrichment import row_post
    from browser_public import page_error
    from facebook_feed import extract, objects, story_post
    from run import telegram_html
    from url_identity import same_site
    from web_pages import article_rows

    platform, url = source['platform'], source['url']
    if platform == 'telegram':
        url = 'https://t.me/s/' + urlsplit(url).path.strip('/')
    config = CrawlerRunConfig(cache_mode=CacheMode.BYPASS, page_timeout=25000,
                              wait_until='domcontentloaded', check_robots_txt=True)
    async with AsyncWebCrawler(config=BrowserConfig(headless=True, verbose=False)) as browser:
        result = await browser.arun(url=url, config=config)
    final = result.redirected_url or result.url
    html = result.html or ''
    status = page_error(final or url, html)
    if not status and result.status_code and result.status_code >= 400:
        status = 'http_' + str(result.status_code)
    if not status and (not result.success or not same_site(final, url)):
        status = 'crawl_failed' if not result.success else 'unexpected_destination'
    rows = []
    if not status and platform == 'facebook':
        for script in BeautifulSoup(html, 'html.parser').select('script[type="application/json"]'):
            for payload in objects(script.get_text()):
                for story in extract(payload)[0]:
                    if item := story_post(source, story):
                        rows.append(item)
    elif not status and platform == 'telegram':
        rows = telegram_html(source, LIMIT, html)
    elif not status and platform in ('rss', 'mailru'):
        rows = [row_post(source, row) for row in article_rows(html, final)
                if same_site(row['url'], url) and urlsplit(row['url']).path.strip('/')]
    elif not status:
        status = 'page_only_no_post_validator'
    rows = list({r['canonical_key']: r for r in rows}.values())[:LIMIT]
    return rows, {'status': status or ('ok' if rows else 'no_verified_posts'),
                  'http': result.status_code, 'html_chars': len(html)}


async def measure(tool, source):
    from candidate_feeds import feed
    from embed_social import adapter as embed
    from facebook_x import read as facebook
    from media_metadata import extract
    from remaining_social import adapter as remaining
    from rss_gateway import collect as rss_gateway
    from source_adapters import read

    if tool == 'Crawl4AI':
        return await crawl(source)
    if tool == 'Pravaha':
        return await read('pravaha', source, LIMIT)
    if tool in ('Skraper', 'fbgql'):
        return await remaining(source, LIMIT, tool.lower())
    if tool == 'RSS-Bridge' and source['platform'] == 'instagram':
        rows = await asyncio.to_thread(rss_gateway, source, LIMIT)
        return rows, {'status': 'ok' if rows else 'no_verified_posts'}
    if tool in ('RSS-Bridge', 'gallery-dl'):
        return await embed(source, LIMIT, tool.lower())
    if tool == 'threads-crawler':
        return await threads(source, LIMIT, tool)
    reader = {'facebook-cli': facebook, 'facebook-scraper': library, 'Instaloader': library,
              'tiktok-cli': feed, 'yt-dlp': extract}[tool]
    return await reader(source, LIMIT)


async def main(group):
    require_cloud()
    catalog = json.loads(Path(__file__).with_name('sources.json').read_text(encoding='utf-8'))
    sources = {s['url']: s for s in catalog['sources'] if s.get('enabled', True) and source_valid(s)}
    report = {'commit': os.environ['GITHUB_SHA'], 'run': os.environ['GITHUB_RUN_ID'], 'checks': []}
    for tool, urls in GROUPS[group].items():
        paused = set()
        for url in urls:
            source = sources[url]
            start = time.monotonic()
            items, attempt = [], {}
            if source['platform'] in paused:
                attempt['status'] = 'deferred_rate_limit'
            else:
                try:
                    items, attempt = await asyncio.wait_for(measure(tool, source), 95)
                except Exception as exc:
                    attempt = {'status': error_code(exc), 'error_type': type(exc).__name__}
                if attempt['status'] in ('rate_limited', 'http_429'):
                    paused.add(source['platform'])
            evidence = {p['canonical_key']: {'url': p['post_url'], 'published': p.get('published_at'),
                        'text_chars': len(p['text'].strip()), 'media_links': len(p['media_urls'])}
                        for p in items if p['text'].strip() or p['media_urls']}
            row = {**attempt, 'tool': tool, 'platform': source['platform'], 'source': url,
                   'seconds': round(time.monotonic() - start, 2), 'posts': len(evidence), 'evidence': evidence}
            report['checks'].append(row)
            Path('priority-report.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
            print(tool, url, row['status'], len(evidence), flush=True)
    with open(os.environ['GITHUB_STEP_SUMMARY'], 'a', encoding='utf-8') as out:
        print('|Reader|Catalog source|Result|Verified IDs|\n|---|---|---|---:|', file=out)
        for row in report['checks']:
            print(f"|{row['tool']}|{row['source']}|{row['status']}|{row['posts']}|", file=out)


if __name__ == '__main__':
    asyncio.run(main(sys.argv[1]))
