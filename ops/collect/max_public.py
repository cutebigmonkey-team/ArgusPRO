"""Anonymous MAX channel previews and their public, same-channel permalinks."""
import asyncio
import json
from datetime import datetime, timedelta, timezone
import re
import time
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup

import candidate_audit
import depth
from crawl_common import CrawlState, STOP
from max_address import channel

ORIGIN = 'https://max.ru'
MONTHS = ('января февраля марта апреля мая июня июля августа сентября октября ноября декабря').split()
DATE = re.compile(r'\b(\d{1,2}) (' + '|'.join(MONTHS) + r') (\d{4}), (\d{1,2}):(\d{2})\b', re.I)
LABEL_DATE = re.compile(DATE.pattern + r'$', re.I)
MSK = timezone(timedelta(hours=3))


def _matches(url, target):
    """Compare handles case-insensitively but never fold the public post token."""
    try:
        url, target = urlsplit(url), urlsplit(target)
    except ValueError:
        return False
    path = url.path.rstrip('/').split('/')
    want = target.path.rstrip('/').split('/')
    return (url.scheme == 'https' and url.netloc.lower() in ('max.ru', 'www.max.ru')
            and not url.query and not url.fragment and len(path) == len(want)
            and len(path) >= 2 and path[1].lower() == want[1].lower() and path[2:] == want[2:])


def _document(body, final, target, *, counters=None):
    if not _matches(final, target):
        raise ValueError('unexpected_destination')
    if isinstance(body, bytes):
        body = body.decode('utf-8', 'replace')
    soup = BeautifulSoup(body, 'html.parser')
    canonical = soup.select_one('link[rel~=canonical][href]')
    if canonical and not _matches(urljoin(final, canonical['href']), target):
        raise ValueError('unexpected_destination')
    if counters is not None:
        from engagement_metrics import article_counters, unique_counts
        metrics = []
        for script in soup.select('script[type="application/ld+json"]', limit=12):
            if not script.string or len(script.string) > 240000:
                continue
            try:
                data = json.loads(script.string)
            except (ValueError, RecursionError):
                continue
            for root in (data[:32] if isinstance(data, list) else [data]):
                if not isinstance(root, dict):
                    continue
                graph = root.get('@graph')
                for item in [root] + (graph[:64] if isinstance(graph, list) else []):
                    if (isinstance(item, dict) and item.get('@type') in ('Article', 'NewsArticle', 'SocialMediaPosting',
                            'BlogPosting', 'DiscussionForumPosting') and isinstance(item.get('url'), str)
                            and _matches(item['url'], target)):
                        metrics.extend(article_counters(item).items())
        counters.update(unique_counts(metrics))
    for tag in soup.select('head, script, style, noscript, template, [hidden]'):
        tag.decompose()
    return soup


def _stamp(match):
    # MAX's public HTML renders absolute dates at Moscow time, including the year.
    try:
        d, month, year, h, m = match.groups()
        local = datetime(int(year), MONTHS.index(month.lower()) + 1, int(d), int(h), int(m), tzinfo=MSK)
        return local.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        return None


def previews(source, body, final, limit):
    from run import post
    owner = channel(source)
    if not owner:
        raise ValueError('invalid_source')
    url = ORIGIN + '/' + owner
    soup = _document(body, final, url)
    items = {}
    now = datetime.now(timezone.utc)
    # A channel description can contain arbitrary links. Only consume the
    # dated list under the public feed heading, never "other posts" on a detail.
    heading = next((h for h in soup.select('h2', limit=24)
                    if ' '.join(h.get_text(' ', strip=True).split()).lower() == 'последние публикации'), None)
    if heading is None:
        return []
    for link in soup.select('li a[href], article a[href]', limit=128):
        section = link.find_previous('h2')
        if section is not heading:
            continue
        try:
            target = urljoin(url, link['href'])
            token = urlsplit(target).path.rstrip('/').split('/')[-1]
        except ValueError:
            continue
        if not re.fullmatch(r'[A-Za-z0-9_-]{11}', token) or not _matches(target, url + '/' + token):
            continue
        candidate_audit.count('raw_input')
        label = ' '.join(link.get_text(' ', strip=True).split())
        stamp = LABEL_DATE.search(label)
        if not stamp:
            candidate_audit.reject('unverified_publication_date')
            continue
        instant = _stamp(stamp)
        if not instant or instant > now:
            candidate_audit.reject('future_publication' if instant else 'unverified_publication_date')
            continue
        text = label[:stamp.start()].strip()
        key = 'max:' + owner.lower() + '/' + token
        if not text or key in items:
            continue
        row = post(source, key, url + '/' + token, text, instant.isoformat())
        row.update(capture_mode='max_public', text_may_be_truncated=True, date_source='public_channel')
        items[key] = row
    return sorted(items.values(), key=lambda item: item['published_at'], reverse=True)[:limit]


def enrich(row, body, final):
    """Upgrade only a matching excerpt, never a recommendation or a channel profile."""
    metrics = {}
    soup = _document(body, final, row['post_url'], counters=metrics)
    text = ' '.join(soup.get_text(' ', strip=True).split())
    date = DATE.search(text)
    if not date or _stamp(date) != datetime.fromisoformat(row['published_at']):
        return False
    content, marker, _ = text[date.end():].partition('Перейти к посту')
    content = content.strip()
    if content.startswith('Переслано из '):
        content = content.replace(' Открыть оригинал ', ' ', 1)
    teaser = row['text'].rstrip('… .')
    if not marker or not teaser or not content.startswith(teaser) or len(content) > 100000:
        return False
    images = []
    for image in soup.select('img[alt][src]', limit=24):
        try:
            parsed = urlsplit(image['src'])
        except ValueError:
            continue
        photo = re.fullmatch(r'(.+) — фото \d+', ' '.join(image['alt'].split()), re.I)
        caption = photo[1].rstrip('… .') if photo else ''
        if (caption and caption in content and not image.find_previous('h2')
                and parsed.scheme == 'https' and parsed.netloc == 'i.oneme.ru'):
            images.append(image['src'])
    if metrics:
        row['engagement'] = metrics
    row.update(text=content, text_may_be_truncated=content.endswith(('…', '...')),
               media_urls=list(dict.fromkeys(images))[:12])
    return True


def _recent(rows, probes, now):
    """A small cursor of detail receipts, restricted to the current channel window."""
    recent = {}
    for row in rows:
        key = row['canonical_key']
        for name, ttl in ((key, timedelta(hours=24)), (key + ':retry', timedelta(minutes=10))):
            try:
                checked = datetime.fromisoformat(probes.get(name))
                if now - ttl < checked <= now:
                    recent[name] = probes[name]
                    break
            except (TypeError, ValueError):
                continue
    return recent


async def collect(source, limit):
    """Return dated excerpts immediately if an optional detail fails or is throttled."""
    from run import error_code
    rows = []
    attempt = {'tool': 'max_public', 'detail_requests': 0}
    owner = channel(source)
    status = 'invalid_source'
    if owner and limit > 0:
        url = ORIGIN + '/' + owner
        pages, _, seconds = depth.policy('max')
        pages = min(11, pages, 1 + limit)
        deadline = min(time.monotonic() + seconds, depth.source_deadline.get() or float('inf')) - 1
        # Reuse the robots-aware, bounded HTTP transport without changing parser accounting.
        counts = candidate_audit.current.get()
        reader = CrawlState({'platform': 'rss', 'url': url}, 1, pages)
        candidate_audit.current.set(counts)

        async def read(target):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError('source_deadline')
            reader.allowed = lambda dest: dest == ORIGIN + '/robots.txt' or _matches(dest, target)
            return await asyncio.wait_for(asyncio.to_thread(reader.read, target), remaining)

        try:
            rows = previews(source, *await read(url), limit)
            status = 'ok' if rows else 'unverified_markup'
            progress = depth.browser_progress.get()
            known = (progress or {}).get('max_last_post_id')
            probes = (progress or {}).get('date_probes')
            now = datetime.now(timezone.utc)
            recent = _recent(rows, probes if isinstance(probes, dict) else {}, now)
            if progress is not None:
                progress['date_probes'] = recent
            since = candidate_audit.publication_window.get()
            for row in rows:
                key = row['canonical_key']
                if (time.monotonic() + 1 >= deadline or attempt['detail_requests'] >= pages - 1
                        or (probes is None and key == known)
                        or (since and datetime.fromisoformat(row['published_at']) < since)):
                    break
                if key in recent or key + ':retry' in recent:
                    continue
                attempt['detail_requests'] += 1
                # A repeated slow detail must leave the next live poll enough
                # room to reach older posts. A failed detail is never marked full.
                recent[key + ':retry'] = now.isoformat()
                if enrich(row, *await read(row['post_url'])) and not row['text_may_be_truncated']:
                    recent[key] = recent.pop(key + ':retry')
                else:
                    attempt['unconfirmed_details'] = attempt.get('unconfirmed_details', 0) + 1
        except Exception as error:
            reason = error_code(error)
            if rows:
                attempt['detail_stop'] = reason
            if not rows or reason in STOP or reason.startswith('robots_') or reason == 'http_503':
                status = reason
    attempt.update(status=status, posts=len(rows))
    return rows, status, [attempt]
