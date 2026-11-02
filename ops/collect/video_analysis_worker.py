"""Analyze only a staged clip. Use the upstream audio, Whisper, frame and OCR stages."""
import json
import os
from pathlib import Path
import subprocess
import sys


def analyze(root, work):
    sys.path.insert(0, str(root / "tiktok-video-analyzer"))
    import analyze_tiktok as upstream
    os.environ["PATH"] = str(Path(sys.executable).parent) + os.pathsep + os.environ["PATH"]
    video = work / "video.mp4"
    probe = subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "format=duration:stream=width,height",
                                     "-of", "json", str(video)], timeout=10)
    info = json.loads(probe)
    duration = float(info["format"]["duration"])
    if not 0 < duration <= 121 or any(s.get("width", 0) * s.get("height", 0) > 4096 * 2160 for s in info["streams"]):
        return {"status": "outside_video_bounds"}
    wav = upstream.step_audio(video, work)
    transcript = upstream.step_transcribe(wav, work, "tiny", None)
    frames = upstream.step_frames(video, work, 5)
    ocr = upstream.step_ocr(frames)
    stamps = upstream.estimate_frame_times(frames, duration)
    speech = [{"start": s["start"], "end": s["end"], "text": s["text"].strip()}
              for s in transcript.get("segments", []) if s.get("text", "").strip()]
    screens = [{"seconds_approx": stamps.get(f["frame"]), "text": " ".join(t["text"] for t in f["texts"]
               if t.get("text") and (t.get("confidence") or 0) >= 0.65)} for f in ocr]
    screens = [s for s in screens if s["text"]]
    return {"status": "ok" if speech or screens else "no_text_extracted", "speech": speech, "screen": screens}


if __name__ == "__main__":
    root, work = map(Path, sys.argv[1:])
    (work / "analysis.json").write_text(json.dumps(analyze(root, work)))
