"""Public regression URLs for the November 2026 Air Alert incident."""
import json
from pathlib import Path
from bs4 import BeautifulSoup
from run import date, error_code, fetch

INCIDENT = ('air_alert_ua/338381','dsns_telegram/79375')


def probe(identity):
    channel, number = identity.split('/')
    url = 'https://t.me/' + identity
    result = {'url':url,'published_at':None,'attempts':[]}
    for public_url in (url+'?embed=1','https://t.me/s/'+channel+'?before='+str(int(number)+1)):
        try:
            body, _ = fetch(public_url)
            card = BeautifulSoup(body,'html.parser').find(attrs={'data-post':identity})
            for link in card.select('a.tgme_widget_message_date[href]') if card else ():
                stamp = link.find('time', datetime=True)
                if stamp and link['href'].split('?')[0] == url and date(stamp['datetime']):
                    result.update(published_at=date(stamp['datetime']), verified_page=public_url)
                    return result
            result['attempts'].append('timestamp_not_exposed')
        except Exception as exc:
            status=error_code(exc)
            result['attempts'].append(status)
            if status in ('http_401','http_403','http_429'): break
    return result


if __name__=='__main__':
    rows=[probe(k) for k in INCIDENT]
    Path('incident-public.json').write_text(json.dumps(rows,indent=2),encoding='utf-8')
    print(json.dumps(rows))
    if not all(r['published_at'] for r in rows):
        raise SystemExit('A public incident timestamp could not be confirmed')
