import json
import re
from urllib.request import Request,urlopen
from tiktok_clip import USER_AGENT
for owner,identity in [
    ("dsns.kharkiv","7702050405622058261"),
    ("dsns.kharkiv","7701995473007152405"),
    ("dsns.kharkiv","7701760188952497415"),
    ("dsns_odesa","7627411078300880148"),
    ("dsns_odesa","7696477797887446279")]:
    url=f"https://www.tiktok.com/@{owner}/video/{identity}"
    req=Request(url,headers={"User-Agent":USER_AGENT,"Referer":"https://www.tiktok.com/"})
    try:
        with urlopen(req, timeout=12) as res: html=res.read(5*1024*1024).decode()
        match=re.search(r'<script[^>]+id="__UNIVERSAL_DATA_FOR_REHYDRATION__"[^>]*>(.+?)</script>',html,re.S)
        item=json.loads(match[1])["__DEFAULT_SCOPE__"]["webapp.video-detail"]["itemInfo"]["itemStruct"]
        assert item["id"]==identity and item["author"]["uniqueId"]==owner
        v=item["video"]
        print("audio-info",owner,identity,item["desc"][:160],v.get("duration"),item.get("music",{}).get("title","")[:100])
        for c in v.get("subtitleInfos") or []:
            print("subtitle-list", identity,c.get("LanguageCodeName"),c.get("Format"))
    except (ValueError, TypeError, KeyError,OSError) as exc:
        print("audio-info", identity, type(exc).__name__)
