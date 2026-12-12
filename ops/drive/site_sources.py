"""Read individual operator submissions without replacing another operator's work."""
import json
import re
from urllib.parse import parse_qsl, urlencode, urlsplit

from registry import ENGINES
from source_origin import catalog_url

FILENAME = 'argus-site-source-v1.json'


def source_row(file):
    try:
        data = json.loads(file['description'])
        url = data['url']
        identity = catalog_url(url)
        if not identity or not re.fullmatch(r'[\w-]{10,200}', file['id']):
            return None
        platform, canonical = identity
        if platform == 'yandex':
            from yandex_address import publisher_url
            if not publisher_url(url):
                return None
        if platform == 'max':
            from max_address import channel
            if not channel({'platform':platform,'url':url}):
                return None
        host = urlsplit(url).hostname
        if (platform not in ENGINES or ENGINES[platform] == 'unsupported'
                or not re.fullmatch(r'(?:[a-zA-Z0-9-]+\.)+[a-zA-Z]{2,63}', host)
                or host.endswith(('.localhost', '.local', '.internal', '.test', '.invalid'))
                or len(url) > 2048 or any(ord(c) <= 32 for c in url)
                or any(re.search(r'token|secret|password|auth|session|email|api.?key', key, re.I)
                       for key, _ in parse_qsl(urlsplit(url).query, keep_blank_values=True))
                or not isinstance(data['name'], str) or not 1 <= len(data['name'].strip()) <= 200
                or not isinstance(data['region'], str) or len(data['region']) > 120
                or data['origin'] not in ('general', 'dsns')):
            return None
        if platform == 'telegram' and not re.fullmatch(r'/[a-z0-9_]{3,64}', urlsplit(canonical).path):
            return None
        return {'id':'web-'+file['id'], 'platform':platform, 'name':data['name'].strip(),
                'url':url if platform in ('rss','mailru','youtube') else canonical,
                'origin':data['origin'], 'region':data['region'], 'enabled':True,
                'references':[{'kind':'site_submission'}]}
    except (KeyError, TypeError, ValueError, AttributeError, UnicodeError):
        return None


def site_address_key(url):
    """Use the Sources tab's address identity before collector normalization."""
    try:
        parts=urlsplit(url)
    except (ValueError,TypeError):
        return url
    host=(parts.hostname or '').lower().removeprefix('www.')
    if host in ('yandex.ru','dzen.ru','zen.yandex.ru'):
        from yandex_address import address
        target=address(url)
        if target:return target.removeprefix('https://')
    if host=='max.ru':
        from max_address import channel
        handle=channel({'platform':'max','url':url})
        if handle:return 'max.ru/'+handle.lower()
    if host in {'t.me','web.telegram.org','telegram.me'}:
        identity=catalog_url(url)
        if identity and identity[0]=='telegram':
            return identity[1].removeprefix('https://')
    host={'m.facebook.com':'facebook.com','twitter.com':'x.com','threads.net':'threads.com'}.get(host,host)
    query=parts.query
    params=parse_qsl(query,keep_blank_values=True)
    clean=[(key,value) for key,value in params if not re.match(r'^(utm_|fbclid$|gclid$|yclid$)',key,re.I)]
    if len(clean)!=len(params):
        query=urlencode(clean)
    return host+parts.path.removesuffix('/')+('?' + query if query else '')


def with_submissions(store, catalog):
    rows = []
    page = None
    while True:
        result = store.service.files().list(
            q=f"'{store.root}' in parents and trashed=false and name='{FILENAME}' and mimeType='application/json'",
            orderBy='createdTime', fields='nextPageToken,files(id,description,createdTime)',
            pageSize=1000, pageToken=page).execute(num_retries=3)
        rows.extend(result.get('files', []))
        page = result.get('nextPageToken')
        if not page:
            break
    rows.sort(key=lambda f:(f['createdTime'], f['id']))
    sources=list(catalog['sources'])
    ids={source['id'] for source in sources}
    addresses={site_address_key(source['url']) for source in sources}
    for file in rows:
        row=source_row(file)
        if row is None or row['id'] in ids:
            continue
        key=site_address_key(json.loads(file['description'])['url'])
        if key not in addresses:
            sources.append(row)
            ids.add(row['id'])
            addresses.add(key)
    return {**catalog,'sources':sources}
