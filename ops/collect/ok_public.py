"""Bounded anonymous OK.ru group forum; no session or paid provider."""
import json
import re
import time
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser
from functools import lru_cache
from datetime import datetime, timedelta, timezone

from bs4 import BeautifulSoup

HOSTS = {'ok.ru', 'www.ok.ru', 'm.ok.ru'}
ORIGIN = 'https://ok.ru'
UA = 'ArgusPRO/1.0 public-feed-reader'
GROUP = re.compile(r'/group/(\d{1,20})/?')
TOPIC = re.compile(r'/group/(\d{1,20})/topic/(\d{1,20})/?')
STOPS = {'http_401', 'http_403', 'http_429', 'login_required', 'challenge_required',
         'robots_disallowed', 'robots_unavailable', 'unexpected_destination'}


def parse_url(url):
    if not isinstance(url, str):
        return None
    try:
        value = urlsplit(url)
    except ValueError:
        return None
    return value if value.scheme == 'https' and value.netloc.lower() in HOSTS else None


def group_id(source):
    url = parse_url(source.get('url'))
    if source.get('platform') != 'ok' or not url or url.query or url.fragment:
        return None
    match = GROUP.fullmatch(url.path)
    return match[1] if match else None


def canonical(soup):
    link = soup.select_one('head link[rel~=canonical][href]')
    value = parse_url(link['href']) if link else None
    return value.path.rstrip('/') if value and not value.query and not value.fragment else None


def exact_topic(url):
    value = parse_url(url)
    match = TOPIC.fullmatch(value.path) if value else None
    return match.groups() if match else None


def read(url, timeout):
    from run import safe_url
    from http_pool import request
    if not parse_url(url):
        raise ValueError('unexpected_destination')
    safe_url(url)
    body, final = request(url, {'User-Agent': UA, 'Accept': 'text/html,*/*;q=0.5'}, timeout)
    if final != url:
        raise ValueError('unexpected_destination')
    return body.decode('utf-8', 'replace')


@lru_cache(maxsize=2)
def robots(bucket):
    parser = RobotFileParser()
    parser.set_url(ORIGIN + '/robots.txt')
    parser.parse(read(ORIGIN + '/robots.txt', 4).splitlines())
    return parser


def public_html(url, timeout):
    try:
        allowed = robots(int(time.monotonic() // 3600)).can_fetch(UA, url)
    except Exception:
        raise ValueError('robots_unavailable') from None
    if not allowed:
        raise ValueError('robots_disallowed')
    return read(url, timeout)


def page_guard(html, soup, path):
    from browser_public import page_error
    marker = page_error(ORIGIN + path, soup.get_text(' ', strip=True)[:10000])
    if ('__jhash_' in html[:65536] and '__jua_' in html[:65536]) or (
            not canonical(soup) and re.search(r'cf-chl-|/cdn-cgi/challenge-platform/', html[:65536], re.I)):
        marker = 'challenge_required'
    if marker:
        raise ValueError(marker)
    if canonical(soup) != path:
        raise ValueError('unexpected_destination')


def cards(group, html):
    soup = BeautifulSoup(html, 'html.parser')
    page_guard(html, soup, f'/group/{group}/topics')
    rows = {}
    for card in soup.select('.group-feed-list .groups_post[data-l]', limit=64):
        parts = card['data-l'].split(',')
        if len(parts) % 2 or len(parts) != len(set(parts[::2])) * 2:
            continue
        data = dict(zip(parts[::2], parts[1::2]))
        topic = data.get('topicId', '')
        if (data.get('groupId') != group or not re.fullmatch(r'\d{1,20}', topic)
                or data.get('state') != 'anonymGroupForum'
                or data.get('mtLocation') != 'WIDE_GROUP_FORUM'):
            continue
        content = card.select_one('.feed-i_post')
        if not content or content.find_parent(class_='groups_post') is not card:
            continue
        for a in content.select('a[href*="/topic/"]', limit=24):
            link = parse_url(urljoin(ORIGIN, a['href']))
            match = re.fullmatch(r'/(group/\d{1,20}|[\w.-]+)/topic/(\d{1,20})/?', link.path) if link else None
            if (match and match[2] == topic
                    and (not match[1].startswith('group/') or match[1] == 'group/' + group)):
                break
        else:
            continue
        parts = content.select('.media-text_cnt, .topic-text_content', limit=4)
        fallback = ' '.join(dict.fromkeys(part.get_text(' ', strip=True) for part in parts))[:100000]
        media = tuple(urljoin(ORIGIN, n['src']) for n in content.select('.media-photos img[src]', limit=12))
        if fallback or media:
            rows.setdefault(topic, (fallback, media, card.select_one('.feed_pin') is not None))
    return sorted(rows.items(), key=lambda pair: pair[1][2])


def article(group, topic, html, *, counters=None):
    from run import date
    path = f'/group/{group}/topic/{topic}'
    soup = BeautifulSoup(html, 'html.parser')
    page_guard(html, soup, path)
    from engagement_metrics import article_counters, unique_counts
    candidates = {}
    metrics = []
    for node in soup.select('script[type="application/ld+json"]', limit=12):
        script = node.string or node.get_text()
        if len(script) > 240000:
            continue
        try:
            doc = json.loads(script)
        except (ValueError, RecursionError):
            continue
        roots = doc[:64] if isinstance(doc, list) else [doc]
        for root in roots:
            if not isinstance(root, dict):
                continue
            graph = root.get('@graph')
            for item in [root] + (graph[:128] if isinstance(graph, list) else []):
                if (not isinstance(item, dict) or item.get('@type') != 'Article'
                        or exact_topic(item.get('url')) != (group, topic)):
                    continue
                stamp = item.get('datePublished')
                if not isinstance(stamp, str) or not re.fullmatch(
                        r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})', stamp):
                    continue
                value = date(stamp)
                if not value:
                    continue
                metrics.extend(article_counters(item).items())
                content = item.get('articleBody')
                content = BeautifulSoup(content[:100000], 'html.parser').get_text(' ', strip=True) if isinstance(content, str) else ''
                previous = candidates.get(value, '')
                candidates[value] = max((previous, content), key=len)
    if len(candidates) != 1:
        return None
    if counters is not None:
        counters.update(unique_counts(metrics))
    return next(iter(candidates.items()))


def collect(source, limit, *, fetcher=public_html, clock=time.monotonic, sleep=time.sleep, progress=None):
    from run import error_code, now, post
    from candidate_audit import windowed
    group = group_id(source)
    if group is None:
        return [], 'unsupported_source_shape', {'tool': 'ok_public_topics', 'posts': 0}
    records = []
    attempted = 0
    status = 'no_public_posts'
    stopped = None
    end = clock() + 26
    checked_at = datetime.now(timezone.utc)
    recent = {}
    if isinstance(progress, dict):
        for key, stamp in list((progress.get('date_probes') or {}).items())[-128:]:
            try:when = datetime.fromisoformat(stamp)
            except (TypeError, ValueError):continue
            if when.tzinfo and checked_at-timedelta(hours=6)<when<=checked_at:
                recent[key] = stamp
    try:
        root = fetcher(f'{ORIGIN}/group/{group}/topics', 7)
        stem = cards(group, root)
        unseen = [(topic, row) for topic, row in stem if 'ok:'+topic not in recent]
        for topic, (fallback, media, _) in unseen[:min(3, max(1, int(limit)))]:
            if end - clock() < 2:
                break
            sleep(1)
            permalink = f'{ORIGIN}/group/{group}/topic/{topic}'
            attempted += 1
            try:
                detail = fetcher(permalink, min(6, max(.1, end - clock())))
                metrics = {}
                value = article(group, topic, detail, counters=metrics)
            except Exception as error:
                stopped = error_code(error)
                if stopped in STOPS:
                    break
                continue
            if not value or value[0] > now():
                continue
            published, body = value
            record = post(source, 'ok:'+topic, permalink, body or fallback, published, media)
            if not record['text'] and not record['media_urls']:
                continue
            if metrics:
                record['engagement'] = metrics
            record.update(capture_mode='native_public_topics', date_source='public_permalink_metadata',
                          text_may_be_truncated=not bool(body))
            from record_quality import attest_social_observation
            attest_social_observation(record, body)
            records.append(record)
        verified = len(records)
        records = windowed(records)
        if records:
            status = 'ok'
            if isinstance(progress, dict):
                recent.update((r['canonical_key'], checked_at.isoformat()) for r in records)
                progress['date_probes'] = dict(list(recent.items())[-128:])
        elif stem and not unseen:
            status = 'no_new_posts'
        elif stopped is not None and stopped in STOPS:
            status = stopped
        elif verified:
            status = 'stale_feed_only'
        elif stem:
            status = 'unverified_publication_date'
        else:
            status = 'unverified_markup'
    except Exception as error:
        status = error_code(error)
    attempt = {'tool': 'ok_public_topics', 'posts': len(records),
               'status': status, 'detail_requests': attempted}
    if stopped is not None:
        attempt['detail_stop'] = stopped
    return records, status, attempt
