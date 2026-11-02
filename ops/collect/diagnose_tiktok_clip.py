"""Create short QA excerpts from verified public DSNS clips on the hosted runner."""
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
from tiktok_clip import extract
from urllib.parse import urlsplit

clips = [("dsns.kharkiv","7702050405622058261"),("dsns.kharkiv","7701760188952497415"),
         ("dsns.kharkiv","7701995473007152405"),("dsns_odesa","7627411078300880148")]
out = Path("audio-qa")
out.mkdir()
for owner, identity in clips:
    with tempfile.TemporaryDirectory() as tmp:
        work=Path(tmp)
        url=f"https://www.tiktok.com/@{owner}/video/{identity}"
        data=extract(url, identity, work, SimpleNamespace)
        print("audio-info",identity,data.get("clip_status"), flush=True)
        if data.get("clip_status") != "ok":
            continue
        subprocess.run(["ffmpeg","-loglevel","error","-ss","1","-i",str(work/"video.mp4"),"-t","12","-vn",
                        "-ac","1","-ar","22050","-b:a","48k",str(out/(identity+".mp3"))], check=True)
        subprocess.run(["ffmpeg","-loglevel","error","-ss","6","-i",str(work/"video.mp4"),"-frames:v","1",
                        "-vf","scale=-2:500",str(out/(identity+".jpg"))], check=True)
