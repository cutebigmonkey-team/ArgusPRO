"""Publisher identities displayed by Sources, including rows from legacy Drive posts."""
from collections import defaultdict
from datetime import datetime
from functools import lru_cache
import hashlib
import json
import re
from urllib.parse import parse_qs, urlsplit

from site_sources import site_address_key
from source_discovery import profile
from source_origin import PRIORITY_TELEGRAM
from url_identity import url_ok

PRIORITY_OWNERS=tuple(sorted('https://t.me/'+handle for _,handle in PRIORITY_TELEGRAM))


@lru_cache(maxsize=4096)
def _address(platform, url):
    if not url_ok(url) or len(url)>2048:
        return ''
    try:
        parts=urlsplit(url)
        host=(parts.hostname or '').lower()
        if (parts.port or not re.fullmatch(r'(?:[a-z0-9-]+\.)+[a-z]{2,63}',host)
                or host.endswith(('.localhost','.local','.internal','.invalid','.test'))
                or any(re.search(r'token|secret|password|auth|session|email|api.?key',key,re.I)
                       for key in parse_qs(parts.query,keep_blank_values=True))):
            return ''
        if platform in ('rss','mailru'):
            if platform=='mailru' and host!='mail.ru' and not host.endswith('.mail.ru'):
                return ''
            return url
        if platform=='facebook' and host in ('facebook.com','www.facebook.com','m.facebook.com'):
            group=re.fullmatch(r'/groups/([A-Za-z0-9_.-]+)/?',parts.path)
            if group:return 'https://www.facebook.com/groups/'+group[1]
        identity=profile(url)
        return identity[1] if identity and identity[0]==platform else ''
    except (TypeError,ValueError,UnicodeError):
        return ''


def publisher_url(platform, url):
    """Derive a publisher only from an owner-bearing public permalink."""
    if not url_ok(url):return ''
    parts=urlsplit(url)
    host=(parts.hostname or '').lower().removeprefix('www.')
    path=parts.path
    if platform=='max' and host=='max.ru':
        match=re.fullmatch(r'/([a-zA-Z0-9_][a-zA-Z0-9_-]{2,63})/[a-zA-Z0-9_-]{11}/?',path)
        return _address(platform,'https://max.ru/'+match[1]) if match else ''
    if platform=='telegram' and host in ('t.me','telegram.me'):
        match=re.fullmatch(r'/(?:s/)?([A-Za-z][\w]{2,63})/\d+/?',path,re.ASCII)
        return _address(platform,'https://t.me/'+match[1]) if match else ''
    if platform=='facebook' and host in ('facebook.com','m.facebook.com'):
        group=re.fullmatch(r'/groups/([A-Za-z0-9_.-]+)/(?:posts|permalink)/[^/]+/?',path)
        if group:return _address(platform,'https://www.facebook.com/groups/'+group[1])
        owner=re.fullmatch(r'/([A-Za-z0-9_.-]+)/(?:posts|videos|photos)/[^/]+/?',path)
        if owner:return _address(platform,'https://www.facebook.com/'+owner[1])
        params=parse_qs(parts.query)
        if path in ('/permalink.php','/story.php') and len(params.get('id',[]))==1 and params.get('story_fbid'):
            uid=params['id'][0]
            if re.fullmatch(r'[0-9]{1,30}',uid):
                return _address(platform,'https://www.facebook.com/profile.php?id='+uid)
    if platform in ('tiktok','threads'):
        match=re.fullmatch(r'/(@[A-Za-z0-9_.]+)/(?:video|post)/[A-Za-z0-9_-]+/?',path)
        if match:return _address(platform,'https://'+host+'/'+match[1])
    if platform=='ok' and host=='ok.ru':
        match=re.fullmatch(r'/(group|profile)/(\d+)/(?:topic|status)/\d+/?',path)
        if match:return _address(platform,'https://ok.ru/'+match[1]+'/'+match[2])
    if platform in ('rss','mailru') and parts.scheme in ('http','https'):
        return _address(platform,parts.scheme+'://'+parts.netloc+'/')
    if platform=='vk' and host in ('vk.ru','vk.com'):
        match=re.fullmatch(r'/wall(-?)(\d+)_\d+/?',path)
        if match:return _address(platform,'https://vk.com/'+('public' if match[1] else 'id')+match[2])
    return ''


def projection(item):
    if item.get('sample'):return None
    platform=item['platform']
    url=item.get('url') or ''
    source_url=item.get('source_url') or ''
    identity=item.get('source_id') or (source_url if url_ok(source_url) else '') or item.get('source_name') or ''
    if not identity and url_ok(url):
        parts=urlsplit(url)
        if platform in ('rss','web','website'):identity=parts.hostname or ''
        elif platform=='telegram' and publisher_url(platform,url):identity=site_address_key(publisher_url(platform,url))
    label=item.get('source_name') or identity or platform
    address=_address(platform,source_url)
    owner=''
    # Search results can quote another publisher. Their article URL cannot
    # establish ownership of the source that initiated discovery.
    publisher_post = item.get('source_match') != 'search_query_only' and item.get('capture_mode') != 'search_preview'
    if publisher_post:
        owner=publisher_url(platform,url)
    if platform in ('rss','mailru') and owner and address and urlsplit(owner).hostname!=urlsplit(address).hostname:
        owner=''  # A syndicated article is not the address of its feed.
    address=address or owner
    origin=item.get('origin') if item.get('origin') in ('general','dsns') else 'unknown'
    sample=''
    if publisher_post and not address and not item.get('source_id'):
        from archive_publisher_probe import sample_url
        sample=sample_url(platform,url)
    return platform,identity,label,address,origin,owner,sample


def supplemental_feed_time(item):
    url=item.get('url')
    origin=item.get('origin') or 'unknown'
    if (origin not in ('general','dsns','unknown') or item.get('sample')
            or item.get('published_at_is_estimated') or not url_ok(url)
            or item.get('published_at') and (origin!='unknown' or item.get('published_at_precision') not in (None,'source','exact'))
            or len(url)>2048 or any(ord(c)<32 for c in url)):
        return None
    stamp=item.get('published_at') or item.get('discovered_at')
    if (not isinstance(stamp,str) or len(stamp)>64 or not re.fullmatch(
            r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})',stamp)):
        return None
    try:
        from recent_feed import epoch_us
        moment=datetime.fromisoformat(stamp.replace('Z','+00:00'))
        return epoch_us(moment) if moment.utcoffset() is not None else None
    except (ValueError,OverflowError):
        return None


_MONITOR_FIELDS=('platform','source_id','published_at','published_at_is_estimated',
                 'discovered_at','observed_at','discovery_is_upper_bound','first_archived_at')


def _pack_monitor(item):
    # The TEMP projection is rebuilt on each startup. Store field positions
    # once per process and preserve the distinction between absent and null.
    values=[]
    mask=0
    for i,key in enumerate(_MONITOR_FIELDS):
        if key in item:
            mask |= 1 << i
            values.append(item[key])
    return json.dumps([mask,*values],ensure_ascii=False,separators=(',',':'))


def _unpack_monitor(raw):
    mask,*values=json.loads(raw)
    fields=(key for i,key in enumerate(_MONITOR_FIELDS) if mask & (1 << i))
    return dict(zip(fields,values,strict=True))


class ArchiveSourceIndex:
    """Connection-local metadata. The verified archive and warm-cache format stay intact."""
    def __init__(self,db):
        self.db=db
        # Repeated publisher addresses used to occupy both the per-post row
        # and its grouping index. Intern the exact GROUP BY key in SQLite so
        # replacements and rollbacks never leave stale IDs in memory.
        db.execute('CREATE TEMP TABLE archive_publishers (publisher BLOB PRIMARY KEY, '
                   'platform TEXT, identity TEXT, address TEXT, owner TEXT, UNIQUE(platform,identity,address,owner)) WITHOUT ROWID')
        db.execute('CREATE TEMP TABLE archive_source_posts (post_id TEXT PRIMARY KEY, platform TEXT, publisher BLOB NOT NULL, label TEXT, origin TEXT, owner TEXT, sample TEXT, feed_time INTEGER, monitor TEXT NOT NULL, priority_us INTEGER) WITHOUT ROWID')
        db.execute('CREATE INDEX temp.priority_publications ON archive_source_posts(owner,priority_us DESC,post_id DESC) WHERE priority_us IS NOT NULL')
        db.execute('CREATE INDEX temp.undated_origin ON archive_source_posts(origin,feed_time DESC,post_id DESC) WHERE feed_time IS NOT NULL')
        db.execute('CREATE INDEX temp.undated_platform ON archive_source_posts(platform,origin,feed_time DESC,post_id DESC) WHERE feed_time IS NOT NULL')
        db.execute('CREATE INDEX temp.archive_source_groups ON archive_source_posts(publisher)')

    def put(self,item,initial=False):
        row=projection(item)
        publisher=None
        prior=None if initial else self.db.execute(
            'SELECT publisher FROM archive_source_posts WHERE post_id=?',(item['id'],)).fetchone()
        if row:
            # Both monitor summaries only consume these fields. Keep their scans off
            # full article bodies, attachments and comments in the sole Drive lane.
            monitor=_pack_monitor(item)
            # Only an owner-bearing original can supply a priority preview.
            platform,identity,label,address,origin,owner,sample=row
            priority_us=None
            if (platform=='telegram' and origin=='general' and owner in PRIORITY_OWNERS
                    and address==owner and not item.get('internal') and not item.get('confidential')
                    and item.get('visibility','public')=='public'
                    and re.fullmatch(r'https://(?:t\.me|telegram\.me)/(?:s/)?[a-z0-9_]+/\d+/?',item['url'],re.I|re.ASCII)):
                from recent_feed import precise_publication
                _,priority_us=precise_publication(item)
            key=(platform,identity,address,owner)
            existing=self.db.execute('SELECT publisher FROM archive_publishers WHERE '
                                     'platform=? AND identity=? AND address=? AND owner=?',key).fetchone()
            if existing:
                publisher=existing[0]
            else:
                # Full and optimized replay can encounter different obsolete
                # revisions. Derive the same compact ID regardless of order.
                # Reuse requires exact tuple equality above. A conflicting ID
                # fails the transaction instead of joining unrelated publishers.
                raw=json.dumps(key,ensure_ascii=False,separators=(',',':')).encode('utf-8')
                publisher=hashlib.sha256(raw).digest()[:16]
                self.db.execute('INSERT INTO archive_publishers VALUES(?,?,?,?,?)',(publisher,*key))
            self.db.execute('INSERT OR REPLACE INTO archive_source_posts VALUES(?,?,?,?,?,?,?,?,?,?)',
                            (item['id'],platform,publisher,label,origin,owner if priority_us is not None else None,
                             sample,supplemental_feed_time(item),monitor,priority_us))
        elif not initial:
            self.db.execute('DELETE FROM archive_source_posts WHERE post_id=?',(item['id'],))
        if prior and prior[0]!=publisher:
            self.db.execute('DELETE FROM archive_publishers WHERE publisher=?1 AND NOT EXISTS '
                            '(SELECT 1 FROM archive_source_posts WHERE publisher=?1)',prior)

    def priority_ids(self, at):
        for owner in PRIORITY_OWNERS:
            yield from self.db.execute('SELECT post_id FROM archive_source_posts WHERE owner=? AND priority_us<=? '
                                       'ORDER BY priority_us DESC,post_id DESC LIMIT 10',(owner,at))

    def supplemental(self, origin, at, platform=None):
        scope = ' AND platform=?' if platform else ''
        args = (origin,at,platform) if platform else (origin,at)
        return self.db.execute('SELECT post_id FROM archive_source_posts WHERE origin=? AND feed_time<=?'
                               +scope+' ORDER BY feed_time DESC,post_id DESC LIMIT 50',args)

    def monitor_items(self):
        # Match archive discovery order on equal timestamps and on legacy rows.
        cursor=self.db.execute('SELECT s.monitor FROM posts p JOIN archive_source_posts s ON s.post_id=p.id '
                               'ORDER BY p.discovered DESC,p.id DESC')
        return (_unpack_monitor(row[0]) for row in cursor)

    def groups(self):
        return self.db.execute("SELECT p.platform,p.identity,MIN(s.label),p.address,MIN(s.origin),MAX(s.origin),"
                               "p.owner,MIN(NULLIF(s.sample,'')) FROM archive_source_posts s "
                               "JOIN archive_publishers p USING(publisher) GROUP BY s.publisher "
                               "ORDER BY p.platform,p.identity,p.address,p.owner")


def _key(platform,url):
    key=site_address_key(url)
    return key.casefold() if platform in ('facebook','telegram','instagram','threads','tiktok','vk','ok','x') else key


def site_roster(registered, catalog, groups, polling=None):
    """Return distinct visible IDs, their actual target leases and unresolved reasons."""
    from yandex_address import NEWS, RETIRED_ID, address
    def retired(platform, sid, url):
        return platform=='yandex' and (sid==RETIRED_ID or address(url)==NEWS)
    targets=list(catalog['sources'])
    physical={(r['platform'],r['id']):r for r in targets}
    used={r['id'] for r in targets}
    addresses=defaultdict(set)
    for r in targets:
        addresses[r['platform'],_key(r['platform'],r['url'])].add(r['id'])
    roster={r['platform']+':'+r['id']:{'platform':r['platform'],'target_ids':[r['id']]} for r in registered
            if not retired(r['platform'],r['id'],r.get('url'))}
    archive=defaultdict(list)
    samples=defaultdict(set)
    for p,sid,label,url,origin,other_origin,owner,sample in groups:
        if retired(p,sid,url):continue
        if sample:samples[p,sid].add(sample)
        entry=physical.get((p,sid))
        if (entry and owner and url and _key(p,entry['url'])==_key(p,url)
                and p not in ('rss','mailru')):
            # The same archived record contains both the catalog source
            # identity and an owner-bearing original URL, including numeric VK IDs.
            addresses[p,_key(p,owner)].add(sid)
        archive[p,sid].append((label,url,origin if origin==other_origin else 'unknown'))
    by_name=defaultdict(list)
    for r in targets:by_name[r['platform'],' '.join(r.get('name','').casefold().split())].append(r)
    for (p,sid),evidence in sorted(archive.items()):
        site_id=p+':'+sid
        if site_id in roster:continue
        row={'platform':p,'target_ids':[]}
        roster[site_id]=row
        if (p,sid) in physical:
            row['target_ids']=[sid]
            continue
        options={url for _,url,_ in evidence if url}
        candidates={r['id'] for label,_,_ in evidence
                    for r in by_name[p,' '.join(label.casefold().split())]}
        if candidates:row['candidate_ids']=sorted(candidates)
        resolved_publisher = None
        if samples[p,sid] and (not options or polling):
            sample=min(samples[p,sid])
            token=hashlib.sha256((p+'\0'+sid+'\0'+sample).encode()).hexdigest()
            resolver='owner-probe-'+token
            health=(polling or {}).get(resolver,{})
            publisher=_address(p,health.get('verified_archive_publisher','')) if health.get('url')==sample else ''
            # After the new target archives a post, its own source URL joins
            # the older, addressless group. Keep the same proved publisher
            # only if every explicit address agrees with that exact probe.
            if publisher and (not options or options=={publisher}):
                resolved_publisher = publisher
                options.add(publisher)
                evidence=[(label,publisher,origin) for label,_,origin in evidence]
            elif not options and resolver not in used:
                targets.append({'id':resolver,'platform':p,'url':sample,'name':min(e[0] for e in evidence),
                                'origin':'unknown','region':'','enabled':True,'resolve_archived_publisher':True})
                used.add(resolver)
                row['resolver_id']=resolver
        if not options:
            row['reason']='archive_publisher_address_unverified'
            continue
        # A shared display label (e.g. a generic profile path) can denote
        # multiple publisher accounts. Each proven target needs a receipt.
        leases=set()
        for url in sorted(options):
            key=(p,_key(p,url))
            matched=addresses[key]
            if not matched and p in ('rss','mailru'):
                # A publication host alone cannot identify one of several feeds.
                same_host=[r for r in targets if r['platform']==p and
                           (urlsplit(r['url']).hostname or '').lower().removeprefix('www.')==
                           (urlsplit(url).hostname or '').lower().removeprefix('www.')]
                by_publisher=[r for r in same_host if r['id'] in candidates]
                if len(same_host)==len(by_publisher)==1:matched={by_publisher[0]['id']}
                elif same_host:
                    row['reason']='archive_feed_identity_unverified'
                    continue
            if not matched and candidates and url != resolved_publisher:
                row['reason']='archive_publisher_alias_unverified'
                continue
            if not matched:
                stable=hashlib.sha256((p+'\0'+key[1]).encode()).hexdigest()
                safe_id=sid and len(sid)<=160 and re.fullmatch(r'[\w. -]+',sid) and not sid.startswith('.')
                new_id=sid if safe_id and len(options)==1 and sid not in used else 'archive-'+stable
                if new_id in used:
                    row['reason']='archive_target_id_conflict'
                    continue
                names={label for label,addr,_ in evidence if addr==url}
                origins={origin for _,addr,origin in evidence if addr==url}
                added={'id':new_id,'platform':p,'url':url,'name':min(names),'origin':next(iter(origins)) if len(origins)==1 else 'unknown',
                       'region':'','enabled':True,'references':[{'kind':'archived_public_publisher'}]}
                targets.append(added)
                used.add(new_id)
                addresses[key].add(new_id)
            leases.update(matched)
        row['target_ids']=sorted(leases)
        if any(not url for _,url,_ in evidence):row['reason']='archive_publisher_evidence_incomplete'
    return {**catalog,'sources':targets},roster
