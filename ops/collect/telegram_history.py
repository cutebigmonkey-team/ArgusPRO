"""Resume public Telegram history only after the batch is archived."""
import re
import time
from urllib.parse import urlsplit,parse_qs,urljoin
from bs4 import BeautifulSoup


def next_before(source,body,before=None):
    channel=urlsplit(source['url']).path.strip('/').removeprefix('s/').split('/')[0]
    soup=BeautifulSoup(body,'html.parser'); ids=[]
    for node in soup.select('.tgme_widget_message[data-post]'):
        match=re.fullmatch(re.escape(channel)+r'/(\d+)',node.get('data-post',''),re.I)
        if match and (before is None or int(match[1])<before): ids.append(int(match[1]))
    if not ids: return None,'no_verified_page'
    oldest=min(ids)
    for anchor in soup.select('a.tme_messages_more[href],a[data-before]'):
        url=urlsplit(urljoin('https://t.me/s/'+channel,anchor.get('href','')))
        raw=parse_qs(url.query).get('before',[anchor.get('data-before','')])[0]
        if url.hostname!='t.me' or url.path.rstrip('/')!='/s/'+channel: continue
        if raw.isdigit() and 0<int(raw)<=oldest and (before is None or int(raw)<before):
            return int(raw),'more_public_history'
    return None,'public_history_exhausted'


def collect(source,previous=None,max_pages=3,fetcher=None,parser=None,pause=time.sleep):
    from cloud_social import require_cloud,telegram_page
    from run import fetch,error_code,now
    require_cloud()
    if not 1<=max_pages<=5: raise ValueError('invalid_page_budget')
    channel=urlsplit(source['url']).path.strip('/').removeprefix('s/').split('/')[0]
    if not re.fullmatch(r'[A-Za-z0-9_]{3,64}',channel): raise ValueError('invalid_channel')
    previous=previous or {}; fetcher=fetcher or fetch; parser=parser or telegram_page
    result={}; pages=[]; before=previous.get('before'); update=None; exhausted=bool(previous.get('exhausted'))
    if before is not None and (type(before) is not int or before<1): raise ValueError('invalid_history_cursor')
    for index in range(max_pages):
        cursor=None if index==0 else before
        url='https://t.me/s/'+channel+('?'+'before='+str(cursor) if cursor else '')
        try:
            body,final=fetcher(url)
            if urlsplit(final).hostname!='t.me' or urlsplit(final).path.rstrip('/')!='/s/'+channel:
                raise ValueError('unexpected_telegram_redirect')
            rows=parser(source,body,100)
            if cursor is not None: rows=[p for p in rows if int(p['canonical_key'].rsplit('/',1)[1])<cursor]
            for post in rows: result[post['canonical_key']]=post
            next_cursor,status=next_before(source,body,cursor)
            pages.append({'before':cursor,'status':status,'posts':len(rows)})
            if status=='no_verified_page': break
            if index==0 and previous:
                if exhausted: break
                # Keep the committed historical cursor; the head is refreshed
                # independently so new posts do not move history forward again.
                if before is not None: pause(1); continue
            if status=='no_verified_page': break
            before=next_cursor; exhausted=status=='public_history_exhausted'
            update={'url':source['url'],'before':before,'exhausted':exhausted,'updated_at':now(),
                    'scope':'anonymous_public_history','tool':'tg-radar+TelegramChannels'}
            if exhausted: break
            pause(1)
        except Exception as error:
            status=error_code(error); pages.append({'before':cursor,'status':status,'posts':0}); break
    status=pages[-1]['status'] if pages else 'no_public_posts'
    failures={'http_401','http_403','http_429','login_required','challenge_required','timeout','collection_failed'}
    overall=status if status in failures or status.startswith('http_') else 'ok' if result else status
    return list(result.values()),overall,[{'tool':'telegram_public_history','status':overall,'posts':len(result),
        'pages':pages,'history_state':'public_history_exhausted' if exhausted else 'pending',
        'full_platform_history_guaranteed':False}],update
