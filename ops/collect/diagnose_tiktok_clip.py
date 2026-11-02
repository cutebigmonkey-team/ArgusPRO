"""Create short QA excerpts from verified public DSNS clips on the hosted runner."""
import sys, json
from vosk import Model, KaldiRecognizer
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
model=Model(sys.argv[1])
for owner, identity in clips:
    with tempfile.TemporaryDirectory() as tmp:
        work=Path(tmp)
        url=f"https://www.tiktok.com/@{owner}/video/{identity}"
        data=extract(url, identity, work, SimpleNamespace)
        print("audio-info",identity,data.get("clip_status"), flush=True)
        if data.get("clip_status") != "ok":
            continue
        pcm = subprocess.check_output(["ffmpeg","-loglevel","error","-i",str(work/"video.mp4"),"-vn","-ar","16000","-ac","1","-f","s16le","-"])
        rec=KaldiRecognizer(model,16000)
        lines=[]
        for i in range(0,len(pcm),8000):
            if rec.AcceptWaveform(pcm[i:i+8000]):
                lines.append(json.loads(rec.Result())["text"])
        lines.append(json.loads(rec.FinalResult())["text"])
        print("caption-check",identity," ".join(lines), flush=True)
        subprocess.run(["ffmpeg","-loglevel","error","-i",str(work/"video.mp4"),"-vf","fps=1/5,select=eq(n\\,1),scale=-2:600","-frames:v","1",str(out/(identity+".jpg"))],check=True)
