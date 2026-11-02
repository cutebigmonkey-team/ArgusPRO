import json
import re
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from tiktok_clip import USER_AGENT

for owner in ("dsns_if", "dsns_cherkasy", "dsns_chernihiv", "dsns_khmelnytskiy", "dsns_zp_press", "volyn.dsns.ua", "dsns_mykol", "mrcshrdsns", "dsns_zakarpattya"):
    try:
        req = Request("https://www.tiktok.com/embed/@" + owner, headers={"User-Agent": USER_AGENT})
        with urlopen(req, timeout=12) as resp:
            html = resp.read(3*1024*1024).decode()
        script = re.search(r'<script[^>]+id="__FRONTITY_CONNECT_STATE__"[^>]*>(.+?)</script>', html, re.S)
        if script:
            rows = json.loads(script[1])["source"]["data"]["/embed/@"+owner]["videoList"]
            for row in rows[:12]:
                print("catalog", owner, row["id"], str(row.get("desc") or row.get("title",""))[:240])
    except (KeyError, OSError, ValueError) as e:
        print(type(e).__name__)
