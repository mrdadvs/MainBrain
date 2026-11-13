import json, subprocess, hashlib, os
from datetime import datetime

def run(cmd: list[str]) -> str:
    p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if p.returncode != 0:
        raise RuntimeError(f"Command failed: {' '.join(cmd)}\n{p.stderr}")
    return p.stdout

def sha256_file(path: str, chunk_size=1024*1024) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(chunk_size)
            if not b:
                break
            h.update(b)
    return h.hexdigest()

def ffprobe(path: str) -> dict:
    out = run([
        "ffprobe", "-v", "error", "-print_format", "json",
        "-show_format", "-show_streams", path
    ])
    return json.loads(out)

def parse_created_time(meta: dict) -> datetime | None:
    tags = (meta.get("format", {}).get("tags") or {})
    ct = tags.get("creation_time")
    if not ct:
        return None
    try:
        if ct.endswith("Z"):
            return datetime.fromisoformat(ct.replace("Z", "+00:00"))
        return datetime.fromisoformat(ct)
    except Exception:
        return None

def has_audio_stream(video_path: str) -> bool:
    """Check if video has at least one audio stream."""
    try:
        meta = ffprobe(video_path)
        audio_streams = [s for s in meta.get("streams", []) if s.get("codec_type") == "audio"]
        return len(audio_streams) > 0
    except Exception:
        return False

def extract_wav(video_path: str, wav_path: str):
    os.makedirs(os.path.dirname(wav_path), exist_ok=True)
    run([
        "ffmpeg", "-y", "-i", video_path,
        "-vn", "-ac", "1", "-ar", "16000",
        "-c:a", "pcm_s16le", wav_path
    ])

def frame_jpg(video_path: str, out_jpg: str, t_s: float):
    os.makedirs(os.path.dirname(out_jpg), exist_ok=True)
    run([
        "ffmpeg", "-y", "-ss", str(t_s), "-i", video_path,
        "-frames:v", "1", "-q:v", "2", out_jpg
    ])
