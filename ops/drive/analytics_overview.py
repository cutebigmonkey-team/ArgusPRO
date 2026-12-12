"""Unfiltered analytics for a fast first paint, without keeping archive texts."""
from collections import Counter
from datetime import datetime
from functools import lru_cache
import re
from sys import getsizeof
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

_KYIV = ZoneInfo('Europe/Kyiv')
_TIMESTAMP = re.compile(r'^\d{4}-\d{2}-\d{2}T.*(?:Z|[+-]\d{2}:\d{2})$')
_MAX_LINK_BYTES = 4 * 1024**2
_MAX_CANDIDATE_BYTES = 12 * 1024**2
_ESTIMATES = {'p': 'positive', 'z': 'neutral', 'n': 'negative', '-': None}


def _keys(row):
    prefix = row[1] + ':'
    yield prefix + row[0]
    for alias in row[10]:
        if alias != row[0] and alias.strip():
            yield prefix + alias


def _possible_links(rows):
    # A repeated identity always sets both bits on its first occurrence.
    # Collisions only retain extra candidates, never merge unrelated posts.
    low = bytearray(1 << 21)
    high = bytearray(1 << 21)
    mask = len(low) - 1
    shared = set()
    remaining = _MAX_LINK_BYTES
    for row in rows():
        for key in _keys(row):
            digest = hash(key)
            i, j = (digest >> 3) & mask, (digest >> 27) & mask
            x, y = 1 << (digest & 7), 1 << ((digest >> 24) & 7)
            if low[i] & x and high[j] & y and key not in shared:
                remaining -= getsizeof(key) + 128  # set entries and union links
                if remaining < 0:
                    raise ValueError('analytics_overview_link_limit')
                shared.add(key)
            low[i] |= x
            high[j] |= y
    return shared


def _stamp(row):
    return row[20], row[0]


def _observed(value):
    try:
        dt = datetime.fromisoformat(value)
        return int(dt.timestamp() * 1000) if dt.tzinfo is not None else None
    except (ValueError, OverflowError, OSError):
        return None


def _unique(rows):
    shared = _possible_links(rows)
    # Only records with potentially shared identities need a second look.
    links, candidates = {}, []
    remaining = _MAX_CANDIDATE_BYTES

    def root(key):
        while key in links:
            parent = links[key]
            if parent in links:
                links[key] = links[parent]
            key = parent
        return key

    for row in rows():
        group = None
        if shared:
            for key in _keys(row):
                if key not in shared:
                    continue
                other = root(key)
                if group is None:
                    group = other
                elif other != group:
                    links[other] = group
        if group is None:
            yield row, _stamp(row)
        else:
            # A pathological alias graph can connect every row. Omit the
            # optional overview in that case, never emit truncated totals.
            remaining -= (getsizeof(row) + sum(map(getsizeof, row)) +
                          sum(map(getsizeof, row[10])) + getsizeof(group) + 384)
            if remaining < 0:
                raise ValueError('analytics_overview_candidate_limit')
            candidates.append((group, row))

    # Map iteration in the browser preserves the group's first position, even
    # when a later member replaces it. Restore both ordering and winner here.
    winners = {}
    candidates.sort(key=lambda pair: _stamp(pair[1]), reverse=True)
    for key, row in candidates:
        group = root(key)
        prior = winners.get(group)
        observed = _observed(row[9])
        if prior and prior[2] is not None and observed is not None and prior[2] > observed:
            continue
        winners[group] = (row, prior[1] if prior else _stamp(row), observed)
    for row, position, _ in winners.values():
        yield row, position


@lru_cache(maxsize=2048)
def _source_url(url):
    try:
        parts = urlsplit(url)
        if parts.scheme in ('http', 'https') and parts.hostname:
            return parts._replace(scheme=parts.scheme.lower(), netloc=parts.netloc.lower(),
                                  path=parts.path or '/').geturl()
    except ValueError:
        pass
    return ''


def _source(row):
    identity = row[3] or _source_url(row[5]) or row[4]
    if identity or not row[14]:
        return identity
    parts = urlsplit(_source_url(row[14]))
    host = parts.hostname or ''
    if host in ('t.me', 'telegram.me'):
        segments = [p for p in parts.path.split('/') if p]
        if segments and segments[0] == 's':
            segments = segments[1:]
        return host + '/' + segments[0] if segments else ''
    return host if row[1] in ('rss', 'web', 'website') else ''


def _day(value, now):
    if value and _TIMESTAMP.fullmatch(value):
        try:
            authored = datetime.fromisoformat(value)
            if authored > now:
                return None
            return authored.astimezone(_KYIV).date().isoformat()
        except (ValueError, OverflowError):
            pass
    return ''


class _Totals:
    def __init__(self, official):
        self.official = official
        self.posts = self.views = self.comments = self.interactions = 0
        self.seen_views = self.seen_comments = self.seen_interactions = self.complete = 0
        self.sources, self.groups, self.best = set(), {}, []
        self.days, self.platforms, self.regions = Counter(), Counter(), Counter()
        self.region_order = {}
        self.tone = Counter(positive=0, neutral=0, negative=0, unclassified=0)
        self.estimates, self.daily = Counter(), {}

    def add(self, row, position, day):
        platform, region = row[1], row[6]
        views, likes, comments = row[11:14]
        source = _source(row)
        self.posts += 1
        self.days[day] += 1
        self.platforms[platform] += 1
        self.tone[row[18] or 'unclassified'] += 1
        if row[19]:
            self.tone['supplemental'] += 1
        estimate = _ESTIMATES[row[21]] if len(row) > 21 else None
        if estimate:
            if row[18] or row[19]:
                raise ValueError('analytics_conflicting_tone')
            self.estimates[estimate] += 1
        if day and self.daily is not None:
            if day not in self.daily:
                self.daily[day] = Counter(positive=0, neutral=0, negative=0, unclassified=0)
            self.daily[day][row[18] or estimate or 'unclassified'] += 1
            if len(self.daily) > 3660:
                self.daily = None
        if region:
            self.regions[region] += 1
            if position > self.region_order.get(region, ()):
                self.region_order[region] = position
        if source:
            self.sources.add((platform, source))
        if views is not None:
            self.seen_views += 1
            self.views += views
        if comments is not None:
            self.seen_comments += 1
            self.comments += comments
        engagement = (likes or 0) + (comments or 0)
        if likes is not None or comments is not None:
            self.seen_interactions += 1
            self.interactions += engagement
        complete = likes is not None and comments is not None
        self.complete += complete
        if not self.official:
            return
        name = row[4] or platform
        key = platform, source or name
        previous = self.groups.get(key)
        if not previous or position > previous[0]:
            previous = (position, dict(sourceId=source, sourceName=name, platform=platform,
                                       count=previous[1]['count'] if previous else 0))
            self.groups[key] = previous
        previous[1]['count'] += 1
        rank = (engagement, position)
        if complete and (len(self.best) < 5 or rank > self.best[-1][0]):
            self.best.append((rank, dict(id=row[0], sourceId=source, sourceName=name,
                                         platform=platform, title='', text=row[15], likes=likes,
                                         commentsCount=comments, engagementKnown=True)))
            self.best.sort(key=lambda entry: entry[0], reverse=True)
            del self.best[5:]

    def body(self):
        def coverage(known, complete=None):
            return dict(knownPosts=known, completePosts=known if complete is None else complete,
                        totalPosts=self.posts)

        body = dict(
            totalPosts=self.posts, uniqueSources=len(self.sources), undatedPosts=self.days[''],
            totalViews=self.views if self.seen_views else None,
            totalComments=self.comments if self.seen_comments else None,
            totalInteractions=self.interactions if self.seen_interactions else None,
            postTone=dict(self.tone),
            metricCoverage=dict(views=coverage(self.seen_views), comments=coverage(self.seen_comments),
                                interactions=coverage(self.seen_interactions, self.complete)),
            postsByDay=[dict(date=k, posts=v) for k, v in sorted(self.days.items()) if k],
            platformBreakdown=[dict(platform=k, count=v) for k, v in
                               sorted(self.platforms.items(), key=lambda p: (-p[1], p[0]))],
            regionBreakdown=[dict(region=k, count=self.regions[k]) for k in
                             sorted(self.regions, key=self.region_order.get, reverse=True)],
        )
        # Old clients can only label high-confidence results. Supply the
        # expanded distribution separately for clients that label estimates.
        expanded = self.tone.copy()
        if self.estimates:
            expanded.update(self.estimates)
            expanded['estimated'] = sum(self.estimates.values())
            expanded['unclassified'] -= expanded['estimated']
        body['postToneV2'] = dict(expanded)
        if self.daily is not None:
            body['postToneByDay'] = [dict(date=k, **v) for k, v in sorted(self.daily.items())]
        if self.official:
            order = lambda g: (-g['count'], g['platform'], g['sourceId'])
            body['topSources'] = sorted((g for _, g in self.groups.values()), key=order)[:8]
            body['topPosts'] = [p for _, p in self.best]
        return body


def overview(rows, now):
    """Summarize two passes over a repeatable factory of decoded v2 records."""
    general, dsns = _Totals(False), _Totals(True)
    for row, position in _unique(rows):
        day = _day(row[8], now)
        if day is not None:
            (dsns if row[2] == 'dsns' else general).add(row, position, day)
    return {'general': general.body(), 'dsns': dsns.body()}
