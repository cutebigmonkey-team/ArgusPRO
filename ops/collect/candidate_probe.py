"""Small cloud acceptance run using public catalog URLs, separate from the archive."""
import argparse
import asyncio
import json
import os
from pathlib import Path

from candidate_feeds import feed
from candidate_media import enrich

PROFILE = "https://www.tiktok.com/@dsns.kharkiv"
VIDEO = PROFILE + "/video/7702050405622058261"
THREADS = "https://www.threads.com/@dsns_kyiv"


async def main():
    p = argparse.ArgumentParser()
    p.add_argument("mode", choices=["feeds", "media"])
    mode = p.parse_args().mode
    catalog = json.loads(Path(__file__).with_name("sources.json").read_text(encoding="utf-8"))
    sources = {s["url"]: s for s in catalog["sources"] if s.get("enabled", True)}
    video = {**sources[PROFILE], "url": VIDEO}
    if mode == "feeds":
        outcomes = []
        for source in [sources[THREADS], video, sources[PROFILE]]:
            if any(row["url"].startswith(PROFILE) and row["status"] == "http_429" for row in outcomes):
                continue
            items, attempt = await feed(source, 3)
            outcomes.append({**attempt, "url": source["url"], "keys": [p["canonical_key"] for p in items]})
    else:
        item = {"platform": "tiktok", "canonical_key": "tiktok:" + VIDEO.rsplit("/", 1)[-1],
                "post_url": VIDEO, "text": "", "media_urls": []}
        outcome = await enrich(item)
        analysis = item.get("video_analysis") or {}
        outcomes = [{**outcome, "url": VIDEO, "speech_sample": analysis.get("speech", [])[:4],
                     "screen_sample": analysis.get("screen", [])[:4], "speech_segments": len(analysis.get("speech", [])),
                     "screen_frames": len(analysis.get("screen", []))}]
    print(json.dumps(outcomes), flush=True)
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a") as out:
        out.write("```json\n" + json.dumps(outcomes, indent=2) + "\n```\n")
    Path(mode+"-outcomes.json").write_text(json.dumps(outcomes, indent=2))
    if mode == "media" and not (outcomes[0]["speech_segments"] and outcomes[0]["screen_frames"]):
        raise RuntimeError("Live DSNS video did not produce both timed speech and frame text")
    if any(r.get(k) in {"invalid_output", "worker_failed", "invalid_source", "unsupported_source_shape"}
           for r in outcomes for k in ("status", "saver_backend", "tiktok-video-analyzer")):
        raise RuntimeError("Adapter failed its cloud contract")


if __name__ == "__main__":
    asyncio.run(main())
