"""Analyze only a staged clip. Use the upstream audio, Whisper, frame and OCR stages."""
import csv
import io
import json
import os
from pathlib import Path
import subprocess
import sys


def frame_text(frame):
    result = subprocess.run(["tesseract", str(frame), "stdout", "-l", "ukr+eng", "--psm", "11", "tsv"],
                            capture_output=True, text=True, encoding="utf-8", check=True, timeout=12)
    rows = csv.DictReader(io.StringIO(result.stdout), delimiter="\t", quoting=csv.QUOTE_NONE)
    return " ".join(r["text"].strip() for r in rows if r["level"] == "5" and r["text"].strip()
                    and float(r["conf"]) >= 55)


def analyze(root, work):
    sys.path.insert(0, str(root / "tiktok-video-analyzer"))
    import analyze_tiktok as upstream
    os.environ["PATH"] = str(Path(sys.executable).parent) + os.pathsep + os.environ["PATH"]
    os.environ["OMP_NUM_THREADS"] = "2"
    os.environ["OPENBLAS_NUM_THREADS"] = "1"
    video = work / "video.mp4"
    probe = subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=width,height",
                                     "-of", "json", str(video)], timeout=10)
    info = json.loads(probe)
    duration = float(info["format"]["duration"])
    if not 0 < duration <= 121 or any(s.get("width", 0) * s.get("height", 0) > 4096 * 2160 for s in info["streams"]):
        return {"status": "outside_video_bounds"}
    wav = upstream.step_audio(video, work)
    transcript = upstream.step_transcribe(wav, work, str(root / "whisper-models/small.pt"), None)
    frames = upstream.step_frames(video, work, 5)
    stamps = upstream.estimate_frame_times(frames, duration)
    speech = [{"start": s["start"], "end": s["end"], "text": s["text"].strip()}
              for s in transcript.get("segments", []) if s.get("text", "").strip()]
    screens = [{"seconds_approx": stamps.get(f.name), "text": frame_text(f)} for f in frames]
    screens = [s for s in screens if s["text"]]
    return {"status": "ok" if speech or screens else "no_text_extracted", "speech": speech,
            "language": transcript.get("language"), "screen": screens}


if __name__ == "__main__":
    root, work = map(Path, sys.argv[1:])
    (work / "analysis.json").write_text(json.dumps(analyze(root, work)))
