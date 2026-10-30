"""Cloud-only structural diagnostics; no cookies, text bodies or media download."""
import json
from pathlib import Path
import sys
sys.path.insert(0, str(Path('ops/collect').resolve()))
from bs4 import BeautifulSoup
from cloud_social import require_cloud
from remaining_http import PublicHTTP, StopCollection

require_cloud()
catalog = json.loads(Path('ops/collect/sources.json').read_text(encoding='utf-8'))
records = []
for source in [s for s in catalog['sources'] if s['platform']=='ok' and s.get('enabled',True)][:2]:
    try:
        body = PublicHTTP('ok',budget=3).request(source['url'])
        soup = BeautifulSoup(body,'html.parser')
        cards = []
        for card in soup.select('[data-feed-id]')[:2]:
            links = []
            for link in card.select('a[href]')[:24]:
                links.append({'href':link['href'][:300], 'class':link.get('class',[]),
                              'parent':link.parent.get('class',[]),
                              'grandparent':link.parent.parent.get('class',[])})
            cards.append({'attributes':{k:str(v)[:600] for k,v in card.attrs.items()}, 'links':links})
        records.append({'source':source['url'],'cards':cards})
    except StopCollection as error:
        records.append({'source':source['url'],'status':error.status})
Path('layout-report.json').write_text(json.dumps(records,ensure_ascii=False,indent=2),encoding='utf-8')
