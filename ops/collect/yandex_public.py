"""Public Yandex newsroom and legacy Zen publisher feeds, without scripts or sessions."""
from datetime import datetime, timezone
from hashlib import sha256
import json
import re
import time
from urllib.error import HTTPError
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup
from crawl_common import USER_AGENT, robots_error
import depth
from yandex_address import NEWS, address


def reader(home):
    # The newsroom disallows '/?' and '/company/*.rss'. Use the same wildcard
    # parser as Scrapy. urllib.robotparser loses the '?' and blocks every path.
    from protego import Protego
    from browser_public import page_error
    from http_pool import request
    from run import safe_url
    root = 'https://' + urlsplit(home).netloc
    until = depth.source_deadline.get() or time.monotonic()+25
    def raw(url):
        if not url.startswith(root+'/'):
            raise ValueError('unexpected_destination')
        safe_url(url)
        seconds = min(7, until-time.monotonic()-1)
        if seconds < 1:
            raise TimeoutError()
        data, final = request(url, {'User-Agent':USER_AGENT, 'Accept':'text/html,text/plain'}, seconds)
        if final != url:
            raise ValueError('unexpected_destination')
        return data.decode('utf-8-sig', 'replace')

    robots_url = root+'/robots.txt'
    try:
        rules = raw(robots_url)
    except HTTPError as error:
        if error.code != 404:
            raise
        rules = ''
    error = robots_error(robots_url, rules)
    if error:
        raise ValueError(error)
    policy = Protego.parse(rules)
    delay = max(1, policy.crawl_delay(USER_AGENT) or 0)
    last = time.monotonic()
    def get(url):
        nonlocal last
        if not policy.can_fetch(url, USER_AGENT):
            raise ValueError('robots_denied')
        pause = max(0, last+delay-time.monotonic())
        if time.monotonic()+pause+2 >= until:
            raise TimeoutError()
        time.sleep(pause)
        last = time.monotonic()
        html = raw(url)
        failure = page_error(url,html)
        if failure:
            raise ValueError(failure)
        if 'sso.dzen.ru' in html[:500] or 'type="password"' in html[:65536]:
            raise ValueError('login_required')
        return BeautifulSoup(html, 'html.parser')
    return get


def page(soup, url):
    link = soup.select_one('link[rel=canonical][href]')
    if not link or link['href'] != url:
        raise ValueError('unexpected_destination')
    for script in soup.find_all('script'):
        raw = script.string or ''
        marker = re.match(r'\s*Client\.default\(\s*', raw)
        if marker:
            data,_ = json.JSONDecoder().raw_decode(raw, marker.end())
            if isinstance(data,dict) and data.get('baseUrl') == url and isinstance(data.get('page'),dict):
                return data['page']
    raise ValueError('unverified_markup')


def timestamp(value):
    if not isinstance(value, str) or 'T' not in value:
        return None
    try:
        dt = datetime.fromisoformat(value)
        if dt.utcoffset() is not None and dt <= datetime.now(timezone.utc):
            return dt.astimezone(timezone.utc).isoformat()
    except (ValueError,OverflowError):
        pass
    return None


def article(source, url, title, body, stamp, media=None):
    from run import post
    key = 'yandex:' + sha256(url.encode()).hexdigest()
    text = '\n\n'.join(dict.fromkeys([title.strip(),body.strip()]))
    images = [media] if isinstance(media,str) and media.startswith('https://avatars.mds.yandex.net/') else []
    item = post(source,key,url,text,stamp,images)
    item.update(capture_mode='yandex_newsroom' if url.startswith(NEWS+'/') else 'dzen_public',
                text_may_be_truncated=len(item['text']) < len(text) or text.endswith(('…','...')))
    return item


def newsroom(source, soup, get, limit):
    rows = page(soup, NEWS).get('news',{}).get('list')
    if not isinstance(rows, list):
        raise ValueError('unverified_markup')
    seen = set()
    for row in rows[:60]:
        if not isinstance(row,dict) or not re.fullmatch(r'/company/news/[A-Za-z0-9_-]{4,160}',str(row.get('url',''))):
            continue
        url = 'https://yandex.ru'+row['url']
        stamp = timestamp(row.get('date'))
        if not stamp or url in seen:
            continue
        seen.add(url)
        detail = get(url)
        obj = page(detail,url).get('article')
        body = detail.select_one('article.news-article .news-article__text')
        if (not isinstance(obj,dict) or timestamp(obj.get('date')) != stamp or not body
                or not isinstance(obj.get('title'),str) or not obj['title'].strip()):
            continue
        text = body.get_text('\n',strip=True)
        if text:
            yield article(source,url,obj['title'],text,stamp,row.get('previewImage'))
        if len(seen)>=min(4,limit):
            break


def dzen(source, home, soup, get, limit):
    # Do not assign recommended posts to the requested channel. A structured
    # detail must identify that exact author, or the requested news section.
    canonical = soup.select_one('link[rel=canonical][href]')
    if not canonical or address(canonical['href']) != home:
        raise ValueError('publisher_unverified')
    rubric = home.startswith('https://dzen.ru/news/rubric/')
    seen = set()
    for link in soup.select('main a[href],article a[href]')[:200]:
        url = urljoin(home,link['href']).split('?')[0].split('#')[0].rstrip('/')
        if url in seen or not re.fullmatch(r'https://dzen\.ru/(?:a|b|news/story)/[A-Za-z0-9_-]{6,220}',url):
            continue
        seen.add(url)
        detail = get(url)
        target = detail.select_one('link[rel=canonical][href]')
        if target and target['href'].rstrip('/') == url:
            for script in detail.select('script[type="application/ld+json"]')[:12]:
                try:
                    data = json.loads(script.string or '')
                except (ValueError,RecursionError):
                    continue
                for obj in data if isinstance(data,list) else [data]:
                    if not isinstance(obj,dict) or obj.get('@type') not in ('NewsArticle','Article','BlogPosting'):
                        continue
                    if obj.get('isAccessibleForFree',True) is not True or str(obj.get('url','')).rstrip('/') != url:
                        continue
                    author = obj.get('author')
                    if rubric:
                        if address(obj.get('articleSection')) != home:
                            continue
                    elif not isinstance(author,dict) or address(author.get('url')) != home:
                        continue
                    stamp = timestamp(obj.get('datePublished'))
                    title, body = obj.get('headline'), obj.get('articleBody')
                    if stamp and all(isinstance(v,str) and v.strip() for v in (title,body)):
                        yield article(source,url,title,body,stamp)
        if len(seen)>=min(limit,4):
            break


def collect(source, limit):
    from run import error_code
    home = address(source.get('url'))
    if not home or source.get('platform') != 'yandex' or limit < 1:
        raise ValueError('invalid_source')
    items = {}
    status = 'unverified_markup'
    try:
        get = reader(home)
        soup = get(home)
        results = newsroom(source,soup,get,limit) if home==NEWS else dzen(source,home,soup,get,limit)
        for item in results:
            items[item['canonical_key']] = item
            if len(items) >= limit:
                break
        if items:
            status = 'ok'
    except Exception as error:
        status = error_code(error)
    return list(items.values()), status, [{'tool':'yandex_public','status':status,'posts':len(items)}]
