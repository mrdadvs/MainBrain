"""Direct measurements for locally held, authorized video files only.
No downloads, network calls, or raw media output.
"""
import argparse
import json
import math
import re
import subprocess
from pathlib import Path
from caption_metrics import caption_metrics

SAMPLE_RATE = 16000
FRAME_MS = 30
FRAME_BYTES = SAMPLE_RATE * FRAME_MS // 1000 * 2
WINDOW_MS = 30000

def audio_frame_metrics(frames, vad):
    """Classify complete 30 ms PCM frames; partial trailing data is tracked."""
    counts = []
    total, voiced, tail = 0, 0, 0
    for frame in frames:
        if not frame:
            continue
        if len(frame) != FRAME_BYTES:
            if len(frame) > FRAME_BYTES or len(frame)%2:
                raise ValueError("Invalid PCM frame length")
            tail += len(frame)//2
            continue
        idx = total*FRAME_MS//WINDOW_MS
        if idx >= len(counts):
            counts.append([0,0])
        counts[idx][0] += FRAME_MS
        active = vad.is_speech(frame,SAMPLE_RATE)
        counts[idx][1] += FRAME_MS if active else 0
        total += 1
        voiced += int(active)
    elapsed = total*FRAME_MS/1000
    if not total:
        raise ValueError("No complete audio frames")
    return {"method":"webrtcvad_30ms_on_16khz_pcm", "classified_seconds":elapsed,
            "trailing_unclassified_seconds":tail/SAMPLE_RATE,
            "speech_detected_seconds":voiced*FRAME_MS/1000,
            "speech_detected_pct":round(100*voiced/total,2),
            "windows":[{"start_seconds":i*30,"classified_seconds":n/1000,
                        "speech_detected_seconds":s/1000} for i,(n,s) in enumerate(counts)],
            "limitation":"Voice activity detection can misclassify music, noise, and overlapping speech; not a perfect speech-time reference."}

def audio_vad(path,aggressiveness):
    try:
        import webrtcvad
    except ImportError as exc:
        raise RuntimeError("Install optional webrtcvad-wheels dependency for local audio analysis") from exc
    proc=subprocess.Popen(["ffmpeg","-nostdin","-v","error","-i",str(path),"-map","0:a:0",
                           "-vn","-ac","1","-ar",str(SAMPLE_RATE),"-f","s16le","pipe:1"],
                          stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
    try:
        with proc.stdout:
            result=audio_frame_metrics(iter(lambda:proc.stdout.read(FRAME_BYTES),b""),webrtcvad.Vad(aggressiveness))
        if proc.wait()!=0:
            raise RuntimeError("FFmpeg audio decode failed")
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
    result["aggressiveness"]=aggressiveness
    return result

def scene_candidates(path,threshold):
    if not 0<threshold<1:
        raise ValueError("Scene threshold must be between 0 and 1")
    # Decode every frame: the algorithm uses pre-scaled adjacent frames, not model estimates.
    cmd=["ffmpeg","-nostdin","-hide_banner","-loglevel","info","-i",str(path),"-map","0:v:0","-an",
         "-vf",f"setpts=PTS-STARTPTS,scale=320:-2,select='gt(scene,{threshold})',showinfo",
         "-f","null","-"]
    result=subprocess.run(cmd,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,text=True)
    if result.returncode:
        raise RuntimeError("FFmpeg scene detection failed")
    times=[float(x) for x in re.findall(r"pts_time:\s*([0-9]+(?:\.[0-9]*)?(?:e[+-]?\d+)?)",result.stderr,re.I)]
    if any(not math.isfinite(t) or t<0 for t in times):
        raise RuntimeError("Invalid frame timestamp")
    return {"method":"ffmpeg_scene_score_adjacent_decoded_frames","threshold":threshold,"scale_width":320,
            "candidate_count":len(times),"candidate_seconds":times,
            "limitation":"Threshold-based scene change candidates, not exact edit cuts; motion and fades affect detection."}

def probe(path):
    result=subprocess.run(["ffprobe","-v","error","-show_entries","format=duration:stream=codec_type",
                           "-of","json",str(path)],capture_output=True,text=True)
    if result.returncode:
        raise RuntimeError("FFprobe failed")
    d=json.loads(result.stdout)
    duration=float(d["format"]["duration"])
    if not math.isfinite(duration) or duration<=0:
        raise ValueError("Invalid media duration")
    return duration,{s["codec_type"] for s in d["streams"]}

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("media",type=Path)
    p.add_argument("--srt",type=Path,help="Optional matching non-rolling captions")
    p.add_argument("--scene-threshold",type=float,default=0.35)
    p.add_argument("--vad-aggressiveness",type=int,choices=range(4),default=2)
    p.add_argument("--skip-vad",action="store_true")
    p.add_argument("--skip-scenes",action="store_true")
    a=p.parse_args()
    if not a.media.is_file() or (a.srt and not a.srt.is_file()):
        p.error("A real local file is required; URL input is unsupported")
    duration,streams=probe(a.media)
    out={"method":"direct_local_media_analysis","runtime_seconds":duration}
    if not a.skip_vad and "audio" in streams:
        out["audio"]=audio_vad(a.media,a.vad_aggressiveness)
    if not a.skip_scenes and "video" in streams:
        out["scenes"]=scene_candidates(a.media,a.scene_threshold)
        out["scenes"]["candidates_per_video_minute"]=round(out["scenes"]["candidate_count"]*60/duration,2)
    if a.srt:
        out["captions"]=caption_metrics(a.srt.read_text(encoding="utf-8-sig"),math.ceil(duration))
    print(json.dumps(out,indent=2,allow_nan=False))

if __name__=="__main__":
    main()
