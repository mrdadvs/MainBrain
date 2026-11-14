import logging
import os
from pathlib import Path
from dotenv import load_dotenv
from sqlalchemy import select
from db import SessionLocal
from models import Video, Clip, TranscriptSegment, TranscriptWord
from util_ffmpeg import sha256_file, ffprobe, parse_created_time, extract_wav, frame_jpg, has_audio_stream
from transcribe import transcribe_words
from scenes import detect_scene_cuts, build_scenes

load_dotenv()

def _resolve_writable_work_dir(preferred: str | None, fallback: str = "/tmp/mainbrain_work") -> str:
    candidates: list[Path] = []
    if preferred:
        candidates.append(Path(preferred))
    candidates.append(Path(fallback))

    last_error: OSError | None = None
    for candidate in candidates:
        try:
            candidate.mkdir(parents=True, exist_ok=True)
            probe = candidate / ".write_probe"
            with probe.open("w", encoding="utf-8") as handle:
                handle.write("ok")
            probe.unlink(missing_ok=True)
            return str(candidate)
        except OSError as exc:
            last_error = exc
            continue

    raise RuntimeError(
        f"No writable MB_WORK directory available from {[str(c) for c in candidates]}: {last_error}"
    )


INBOX = os.getenv("MB_INBOX", "/mnt/nas/media/raw_media")
OUT_THUMBS = os.getenv("MB_OUT_THUMBS", "/mnt/nas/media/derived/thumbs")
WORK = _resolve_writable_work_dir(os.getenv("MB_WORK"))
WHISPER_MODEL = os.getenv("MB_WHISPER_MODEL", "small")
SCENE_THRESHOLD = float(os.getenv("MB_SCENE_THRESHOLD", "0.35"))

VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".avi", ".m4v"}
logger = logging.getLogger(__name__)

def is_video(path: str) -> bool:
    return os.path.splitext(path)[1].lower() in VIDEO_EXTS

def ingest_video(path: str) -> Video:
    st = os.stat(path)
    sha = sha256_file(path)
    meta = ffprobe(path)

    vstreams = [s for s in meta.get("streams", []) if s.get("codec_type") == "video"]
    v0 = vstreams[0] if vstreams else {}
    width = v0.get("width")
    height = v0.get("height")

    fps = None
    r = v0.get("r_frame_rate")
    if r and "/" in r:
        num, den = r.split("/", 1)
        try:
            fps = float(num) / float(den)
        except Exception:
            fps = None

    duration_s = None
    try:
        duration_s = float(meta.get("format", {}).get("duration"))
    except Exception:
        duration_s = None

    created_time = parse_created_time(meta)
    
    # Check for audio stream
    audio_streams = [s for s in meta.get("streams", []) if s.get("codec_type") == "audio"]
    has_audio = len(audio_streams) > 0

    with SessionLocal() as db:
        existing = db.scalar(select(Video).where(Video.sha256 == sha))
        if existing:
            return existing

        v = Video(
            path=path,
            sha256=sha,
            size_bytes=int(st.st_size),
            duration_s=duration_s,
            width=width,
            height=height,
            fps=fps,
            created_time=created_time,
            has_audio_stream=has_audio
        )
        db.add(v)
        db.commit()
        db.refresh(v)
        return v

def run_transcription(video: Video):
    """
    Transcribe video audio using Whisper.
    
    Handles three cases:
    1. Video has audio: transcribe normally
    2. Video has no audio stream: skip transcription, mark as no_audio_stream
    3. Audio extraction/transcription fails: mark as extraction_failed (error)
    """
    # Check if video has audio stream
    if not video.has_audio_stream:
        # Video has no audio stream - skip transcription gracefully
        with SessionLocal() as db:
            v = db.get(Video, video.id)
            v.has_transcript = True
            v.transcript_reason = "no_audio_stream"
            db.commit()
        return
    
    # Video has audio stream - attempt extraction and transcription
    wav_path = os.path.join(WORK, f"{video.sha256}.wav")
    try:
        extract_wav(video.path, wav_path)
        segs, words = transcribe_words(wav_path, model_name=WHISPER_MODEL)

        with SessionLocal() as db:
            v = db.get(Video, video.id)
            db.query(TranscriptSegment).filter_by(video_id=v.id).delete()
            db.query(TranscriptWord).filter_by(video_id=v.id).delete()

            db.add_all([TranscriptSegment(video_id=v.id, start_s=s["start"], end_s=s["end"], text=s["text"]) for s in segs])
            db.add_all([TranscriptWord(video_id=v.id, start_s=w["start"], end_s=w["end"], word=w["word"]) for w in words])

            v.has_transcript = True
            v.transcript_reason = "transcribed"
            db.commit()
    except Exception as e:
        # Audio extraction or transcription failed
        with SessionLocal() as db:
            v = db.get(Video, video.id)
            v.has_transcript = False
            v.transcript_reason = "extraction_failed"
            db.commit()
        raise  # Re-raise so worker marks job item as failed

def run_scenes(video: Video):
    if not video.duration_s:
        return

    cuts = detect_scene_cuts(video.path, threshold=SCENE_THRESHOLD)
    scenes = build_scenes(video.duration_s, cuts, min_len=1.5)

    with SessionLocal() as db:
        v = db.get(Video, video.id)
        db.query(Clip).filter_by(video_id=v.id).delete()

        for (a,b) in scenes:
            dur = b-a
            score = 0.0
            if 3 <= dur <= 20: score += 1.0
            if 5 <= dur <= 15: score += 0.5
            db.add(Clip(video_id=v.id, start_s=a, end_s=b, kind="scene", score=score))

        v.has_scenes = True
        db.commit()

def run_thumbs(video: Video):
    poster = os.path.join(OUT_THUMBS, video.sha256, "poster.jpg")
    frame_jpg(video.path, poster, t_s=0.0)

    with SessionLocal() as db:
        clips = db.scalars(select(Clip).where(Clip.video_id == video.id)).all()
        for c in clips:
            mid = (c.start_s + c.end_s) / 2.0
            out = os.path.join(OUT_THUMBS, video.sha256, f"clip_{c.id}.jpg")
            frame_jpg(video.path, out, t_s=mid)
            c.thumb_path = out
        v = db.get(Video, video.id)
        v.has_thumbs = True
        db.commit()

def process_one(path: str, move_to: str | None = None):
    video = ingest_video(path)
    run_transcription(video)
    run_scenes(video)
    run_thumbs(video)

    if move_to:
        logger.warning("move_to is ignored to preserve original camera media: %s", path)
    
    return video

def scan_root(root: str, move_to: str | None = None):
    paths = []
    for dirpath, _dirs, filenames in os.walk(root):
        for fn in filenames:
            p = os.path.join(dirpath, fn)
            if is_video(p):
                paths.append(p)
    paths.sort()
    for p in paths:
        process_one(p, move_to=move_to)

def run_files(paths: list[str], move_to: str | None = None):
    for p in paths:
        if os.path.isdir(p):
            scan_root(p, move_to=move_to)
        else:
            if is_video(p):
                process_one(p, move_to=move_to)
