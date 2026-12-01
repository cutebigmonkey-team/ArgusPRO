"""Native anonymous feed surfaces; source identity remains the catalogue URL."""
import re
from urllib.parse import urlsplit

# Public group aliases verified against each page's canonical numeric group.
OK_ALIASES = {'51773151707254': 'tassagency', '53584201908342': 'mchsrussia'}


def wall_surface(source):
    platform=source.get('platform'); p=urlsplit(source.get('url',''))
    if p.scheme!='https' or p.username or p.password or p.query or p.fragment:
        return None
    path=p.path.strip('/')
    # VK club/public pages often bounce anonymous browser sessions to login.*.
    # The numeric wall feed stays on vk hosts and matches wall_owner().
    if platform=='vk' and p.hostname in {'vk.com','www.vk.com','m.vk.com','vk.ru','www.vk.ru','m.vk.ru'}:
        club=re.fullmatch(r'(?:club|public)(\d+)',path)
        if club:
            return ('https://m.vk.com/wall-'+club[1],source)
        user=re.fullmatch(r'id(\d+)',path)
        if user:
            return ('https://m.vk.com/wall'+user[1],source)
        # Screen-name walls: keep catalogue URL; browser_public adds m.vk.com fallback.
        # Do not invent club IDs — anonymous resolve happens via redirect on navigation.
    # VK's readable widget is excluded: its robots policy disallows /widget_*.
    if platform=='ok' and p.hostname in {'ok.ru','www.ok.ru'} and re.fullmatch(r'group/\d+',path):
        public_path=OK_ALIASES.get(path.split('/')[1],path)
        return ('https://ok.ru/'+public_path+'/topics',source)
    return None
