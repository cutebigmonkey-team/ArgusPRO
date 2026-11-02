"""Measure the page and its declared media URLs in one fresh public session."""
import json
import re
import time
from http.cookiejar import CookieJar
from urllib.parse import parse_qs, urlsplit
from urllib.request import build_opener, HTTPCookieProcessor, Request
from urllib.error import HTTPError
from tiktok_clip import CDNRedirect, cdn_url, USER_AGENT

videos = [("@dsns.kharkiv", "7702050405622058261"), ("@dsns_borispil", "7529159938774420742")]
for owner, identity in videos:
    url = f"https://www.tiktok.com/{owner}/video/{identity}"
    jar = CookieJar()
    session = build_opener(HTTPCookieProcessor(jar), CDNRedirect())
    req = Request(url, headers={"User-Agent":USER_AGENT, "Accept":"text/html", "Referer":"https://www.tiktok.com/"})
    with session.open(req, timeout=15) as res:
        html=res.read(6*1024*1024).decode()
    script=re.search(r'<script[^>]+id="__UNIVERSAL_DATA_FOR_REHYDRATION__"[^>]*>(.+?)</script>',html,re.S)
    print("page",identity, bool(script), [c.name for c in jar],flush=True)
    if not script:
        continue
    item=json.loads(script[1])["__DEFAULT_SCOPE__"]["webapp.video-detail"]["itemInfo"]["itemStruct"]
    if item["id"] != identity or item["author"]["uniqueId"] != owner[1:]: raise ValueError("Post mismatch")
    v=item["video"]
    print("title/duration", ascii(item.get("desc","")[:220]), v.get("duration"))
    options=[("play", v.get("playAddr")), ("download",v.get("downloadAddr"))]
    for fmt in (v.get("bitrateInfo") or [])[:3]:
        options += [("format",u) for u in fmt.get("PlayAddr",{}).get("UrlList",[])[:1]]
    seen=set()
    for key, link in options:
        if not isinstance(link,str) or not cdn_url(link) or link in seen:continue
        seen.add(link)
        parts=urlsplit(link)
        query=parse_qs(parts.query)
        exp=int((query.get("expire") or [0])[0])
        print("stream",key,parts.hostname,query.get("tk"),"ttl",int(exp-time.time()) if exp else None)
        headers={"User-Agent":USER_AGENT, "Referer": "https://www.tiktok.com/", "Range":"bytes=0-1023", "Accept":"*/*"}
        req=Request(link,headers=headers)
        try:
            with session.open(req,timeout=12) as res:
                prefix=res.read(24); print("result",res.status,res.headers.get_content_type(),prefix[:12].hex(),flush=True)
                if b"ftyp" in prefix:break
        except HTTPError as exc:
            print("result",exc.code,exc.headers.get_content_type(),flush=True)
            if exc.code==429:break
