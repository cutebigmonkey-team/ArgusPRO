"""Read a verified TikTok record and stage its public CDN stream on the same runner."""
import json
import subprocess
import urllib.error
import urllib.request
from urllib.parse import urlsplit

CAP = 40 * 1024 * 1024
CDNS = ("tiktok.com", "tiktokcdn.com", "tiktokcdn-us.com", "tiktokcdn-eu.com", "tiktokv.com",
        "tiktokv.us", "byteoversea.com", "ibytedtos.com", "muscdn.com")
USER_AGENT = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36"


def cdn_url(url):
    u = urlsplit(url)
    return (u.scheme == "https" and not u.username and not u.password and u.port in (443, None)
            and any(u.hostname == domain or (u.hostname or "").endswith("." + domain) for domain in CDNS))


class CDNRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not cdn_url(newurl):
            raise ValueError("unexpected_destination")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def download(url, target, post_url):
    if not url or not cdn_url(url):
        return "no_public_stream"
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Referer": post_url})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), CDNRedirect())
    try:
        with opener.open(req, timeout=12) as resp:
            if resp.headers.get_content_type() not in ("video/mp4", "application/octet-stream", "video/webm"):
                return "unexpected_media_type"
            if int(resp.headers.get("Content-Length") or 0) > CAP:
                return "outside_video_bounds"
            with target.open("wb") as out:
                while chunk := resp.read(131072):
                    if out.tell() + len(chunk) > CAP:
                        return "outside_video_bounds"
                    out.write(chunk)
        return "ok" if target.stat().st_size else "empty_stream"
    except urllib.error.HTTPError as exc:
        return "http_" + str(exc.code)
    except (ValueError, OSError):
        return "stream_unavailable"


def extract(binary, url, expected, work, dto_type):
    owner = urlsplit(url).path.split("/")[1]
    url = "https://www.tiktok.com/" + owner + "/video/" + expected
    run = subprocess.run([str(binary), "video", url, "-o", "jsonl", "-n", "1", "--timeout", "12s",
                          "--retries", "0", "--quiet", "--user-agent", USER_AGENT],
                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=25)
    if run.returncode:
        return {"status": {3: "no_public_posts", 4: "challenge_required", 6: "unavailable"}.get(run.returncode, "extraction_failed")}
    row = json.loads(run.stdout)
    author = row.get("author") or ""
    permalink = f"https://www.tiktok.com/@{author}/video/{expected}"
    if row.get("id") != expected or row.get("url") != permalink or "@" + author.lower() != owner.lower():
        return {"status": "unverified_video"}
    dto = dto_type(source_id=expected, url=url, title=row.get("desc"), duration=row.get("duration"),
                   width=row.get("width"), height=row.get("height"), thumbnail_url=row.get("cover"))
    fields = {"title": dto.title, "width": dto.width, "height": dto.height, "thumbnail": dto.thumbnail_url,
              "duration": dto.duration, "provider": "tiktok-cli"}
    status = "outside_video_bounds"
    if dto.duration and 0 < dto.duration <= 120:
        status = download(row.get("play_addr") or row.get("download_addr"), work/"video.mp4", url)
    return {"status": "ok", "metadata": {k: v for k, v in fields.items() if v is not None}, "clip_status": status}
