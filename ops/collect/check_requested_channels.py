"""Compare numeric Telegram Web bookmarks with identifiers in public preview cards."""
import base64
import json
from pathlib import Path
import time
from bs4 import BeautifulSoup
from crawl_common import CrawlState
from run import error_code

targets = {'mash':1117628569}
results=[]
reader=CrawlState({'platform':'rss','url':'https://t.me/'},1000,len(targets))
for handle, native_id in targets.items():
    row={'handle':handle,'bookmark_peer':native_id}
    try:
        body,final=reader.read('https://t.me/s/'+handle)
        soup=BeautifulSoup(body,'html.parser')
        cards=[c for c in soup.select('[data-post]') if c['data-post'].lower().startswith(handle+'/')]
        row.update(title=soup.title.get_text(strip=True) if soup.title else '',cards=len(cards),final_url=final)
        peers=set()
        for card in cards:
            try:
                data=json.loads(base64.urlsafe_b64decode(card.get('data-view','')+'==='))
            except (ValueError,UnicodeError):
                continue
            if 'c' in data:peers.add(int(data['c']))
        row['public_peers']=sorted(peers)
        row['public_post']=('https://t.me/'+cards[-1]['data-post']) if cards else None
    except Exception as e:
        row['status']=error_code(e)
    results.append(row)
    if row.get('status') in ('http_429','http_403','robots_denied'):break
    time.sleep(1)
Path('requested-channel-checks.json').write_text(json.dumps(results,ensure_ascii=False,indent=2))
print(json.dumps(results,ensure_ascii=True))
