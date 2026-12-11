"""Native anonymous feed surfaces; source identity remains the catalogue URL."""
import re
from urllib.parse import urlsplit

# Public group aliases verified against each page's canonical numeric group.
OK_ALIASES = {'51773151707254': 'tassagency', '53584201908342': 'mchsrussia'}

# Signed VK wall IDs verified 2026-12-11 against two distinct Original
# permalinks at https://www.tmaks.ru/c/vk/<handle>. Never infer the sign.
# These aliases identify existing catalog sources and do not add new targets.
VK_WALL_IDS = {
    'mchs__russia': '-32123991',    # wall-32123991_174013, wall-32123991_174012
    'rt_russian': '-40316705',      # wall-40316705_55773876, wall-40316705_55773851
    'solovievlive': '-52620949',    # wall-52620949_9400258, wall-52620949_9400120
    'gov': '-112292509',            # wall-112292509_68015, wall-112292509_68014
    'sobchak_public': '-223127324', # wall-223127324_158400, wall-223127324_157848
    'novostinamaile': '-106879986', # wall-106879986_5253051, wall-106879986_5253049
}


def vk_wall_id(seed):
    if not seed:
        return None
    return VK_WALL_IDS.get(seed[2]) if seed[1]=='handle' else seed[2]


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
