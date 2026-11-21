import logging
import os
import shutil
import tempfile
from pathlib import Path
from dotenv import load_dotenv
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from db import SessionLocal
from models import Video, Clip, TranscriptSegment, TranscriptWord
from util_ffmpeg import (
    sha256_file,
    ffprobe,
    parse_created_time,
    extract_wav,
    frame_jpg,
    build_lightweight_proxy,
)
from transcribe import transcribe_words
from pipeline_errors import run_stage
from scenes import detect_scene_cuts, build_scenes
from image_media import process_image
from media_types import MEDIA_TYPE_IMAGE, media_type_for_path
from derived_media import (
    validate_local_media_mount,
    local_thumbnail_path,
    nas_thumbnail_path,
    local_proxy_path,
    nas_proxy_path,
    copy_verified,
    enforce_local_proxy_capacity,
)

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
WORK = _resolve_writable_work_dir(os.getenv("MB_WORK"))
WHISPER_MODEL = os.getenv("MB_WHISPER_MODEL", "small")
SCENE_THRESHOLD = float(os.getenv("MB_SCENE_THRESHOLD", "0.35"))
LOCAL_STAGING_BUFFER_BYTES = 1 * 1024 * 1024 * 1024

logger = logging.getLogger(__name__)

def is_video(path: str) -> bool:
    return media_type_for_path(path) == "video"


def is_importable_media(path: str) -> bool:
    return media_type_for_path(path) is not None


def proxy_path_for_video(video_id: int) -> str:
    return str(nas_proxy_path(video_id))


def _ensure_local_staging_capacity(source_path: str):
    source_size = os.path.getsize(source_path)
    # Headroom for local copy + intermediate WAV/proxy writes.
    required = source_size + max(source_size // 2, LOCAL_STAGING_BUFFER_BYTES)
    free = shutil.disk_usage(WORK).free
    if free < required:
        raise RuntimeError(
            f"Insufficient local staging space in {WORK}: "
            f"need {required / (1024 ** 3):.2f} GB, have {free / (1024 ** 3):.2f} GB"
        )


def _stage_video_locally(source_path: str, staging_dir: str) -> str:
    _ensure_local_staging_capacity(source_path)
    suffix = Path(source_path).suffix.lower() or ".mp4"
    staged = Path(staging_dir) / f"source{suffix}"
    shutil.copy2(source_path, staged)
    return str(staged)


def ingest_video(path: str, metadata_path: str | None = None) -> Video:
    inspect_path = metadata_path or path
    st = os.stat(inspect_path)
    sha = sha256_file(inspect_path)
    meta = ffprobe(inspect_path)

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
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            existing = db.scalar(select(Video).where(Video.sha256 == sha))
            if existing:
                return existing
            raise
        db.refresh(v)
        return v

def run_transcription(video: Video, source_path: str | None = None, staging_dir: str | None = None):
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
    source = source_path or video.path
    work_dir = staging_dir or WORK
    wav_path = os.path.join(work_dir, f"{video.sha256}.wav")
    try:
        extract_wav(source, wav_path)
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
    finally:
        try:
            if os.path.exists(wav_path):
                os.remove(wav_path)
        except OSError:
            logger.warning("Failed to remove temporary WAV: %s", wav_path)

def run_scenes(video: Video, source_path: str | None = None):
    if not video.duration_s:
        return

    source = source_path or video.path
    cuts = detect_scene_cuts(source, threshold=SCENE_THRESHOLD)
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

def run_thumbs(video: Video, source_path: str | None = None):
    validate_local_media_mount()
    source = source_path or video.path
    poster_local = local_thumbnail_path(video.sha256)
    poster_nas = nas_thumbnail_path(video.sha256)
    frame_jpg(source, str(poster_local), t_s=0.0)
    copy_verified(poster_local, poster_nas)

    with SessionLocal() as db:
        clips = db.scalars(select(Clip).where(Clip.video_id == video.id)).all()
        for c in clips:
            mid = (c.start_s + c.end_s) / 2.0
            out_local = poster_local.parent / f"clip_{c.id}.jpg"
            out_nas = poster_nas.parent / f"clip_{c.id}.jpg"
            frame_jpg(source, str(out_local), t_s=mid)
            copy_verified(out_local, out_nas)
            c.thumb_path = str(out_nas)
        v = db.get(Video, video.id)
        v.has_thumbs = True
        v.thumbnail_path = str(poster_nas)
        v.local_thumbnail_path = str(poster_local)
        db.commit()

def run_proxy(video: Video, source_path: str | None = None):
    validate_local_media_mount()
    proxy_local = local_proxy_path(video.id)
    proxy_nas = nas_proxy_path(video.id)
    source = source_path or video.path
    build_lightweight_proxy(source, str(proxy_local))
    copy_verified(proxy_local, proxy_nas)
    with SessionLocal() as db:
        v = db.get(Video, video.id)
        v.proxy_ready = True
        v.proxy_path = str(proxy_nas)
        v.local_proxy_path = str(proxy_local)
        enforce_local_proxy_capacity(db)
        db.commit()


def generate_proxy_only(video: Video):
    staging_dir = tempfile.mkdtemp(prefix="video-stage-", dir=WORK)
    try:
        staged_source = _stage_video_locally(video.path, staging_dir)
        run_proxy(video, source_path=staged_source)
    finally:
        shutil.rmtree(staging_dir, ignore_errors=True)


def process_one(path: str, move_to: str | None = None):
    if media_type_for_path(path) == MEDIA_TYPE_IMAGE:
        video = run_stage("image", process_image, path)
        if move_to:
            logger.warning("move_to is ignored to preserve original camera media: %s", path)
        return video

    staging_dir = tempfile.mkdtemp(prefix="video-stage-", dir=WORK)
    staged_source = None
    try:
        staged_source = run_stage("staging", _stage_video_locally, path, staging_dir)
        video = run_stage("ingest", ingest_video, path, metadata_path=staged_source)
        run_stage("transcription", run_transcription, video, source_path=staged_source, staging_dir=staging_dir)
        run_stage("scenes", run_scenes, video, source_path=staged_source)
        run_stage("thumbs", run_thumbs, video, source_path=staged_source)
        run_stage("proxy", run_proxy, video, source_path=staged_source)
    finally:
        shutil.rmtree(staging_dir, ignore_errors=True)

    if move_to:
        logger.warning("move_to is ignored to preserve original camera media: %s", path)
    
    return video

def scan_root(root: str, move_to: str | None = None):
    paths = []
    for dirpath, _dirs, filenames in os.walk(root):
        for fn in filenames:
            p = os.path.join(dirpath, fn)
            if is_importable_media(p):
                paths.append(p)
    paths.sort()
    for p in paths:
        process_one(p, move_to=move_to)

def run_files(paths: list[str], move_to: str | None = None):
    for p in paths:
        if os.path.isdir(p):
            scan_root(p, move_to=move_to)
        else:
            if is_importable_media(p):
                process_one(p, move_to=move_to)
