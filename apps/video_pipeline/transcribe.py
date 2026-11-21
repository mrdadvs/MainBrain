from faster_whisper import WhisperModel
from pathlib import Path
import logging
import os
import sys
import time
import wave
import numpy as np
import re
WORD_CLEAN = re.compile(r"[^a-z0-9]+")
logger = logging.getLogger(__name__)


def _resolve_writable_cache_dir(
    preferred: str | None,
    fallback: str = "/tmp/mainbrain_cache",
) -> Path:
    candidates: list[Path] = []
    if preferred:
        candidates.append(Path(preferred))
    candidates.append(Path(fallback))

    last_error: OSError | None = None
    for index, candidate in enumerate(candidates):
        try:
            candidate.mkdir(parents=True, exist_ok=True)
            probe = candidate / ".write_probe"
            with probe.open("w", encoding="utf-8") as handle:
                handle.write("ok")
            probe.unlink(missing_ok=True)
            if index > 0:
                logger.warning(
                    "Whisper model cache %s unavailable; using fallback %s (models may be re-downloaded)",
                    preferred,
                    candidate,
                )
            return candidate
        except OSError as exc:
            last_error = exc
            continue

    raise RuntimeError(
        f"No writable cache directory available from {[str(c) for c in candidates]}: {last_error}"
    )


def _configure_model_cache() -> Path:
    cache_root = _resolve_writable_cache_dir(os.getenv("MB_MODEL_CACHE"))
    hf_home = cache_root / "hf"
    torch_home = cache_root / "torch"
    hf_home.mkdir(parents=True, exist_ok=True)
    torch_home.mkdir(parents=True, exist_ok=True)

    os.environ.setdefault("XDG_CACHE_HOME", str(cache_root))
    os.environ.setdefault("HF_HOME", str(hf_home))
    os.environ.setdefault("TRANSFORMERS_CACHE", str(hf_home / "transformers"))
    os.environ.setdefault("TORCH_HOME", str(torch_home))
    return cache_root


def preflight_whisper_model(model_name: str = "small") -> dict:
    """Load the Whisper model from the local cache only; never downloads."""
    cache_root = _configure_model_cache()
    model_dir = cache_root / "whisper"
    started = time.monotonic()
    try:
        WhisperModel(
            model_name,
            device="cpu",
            compute_type="int8",
            download_root=str(model_dir),
            local_files_only=True,
        )
    except Exception as exc:
        raise RuntimeError(
            f"Whisper model '{model_name}' is not loadable from {model_dir}: {type(exc).__name__}: {exc}"
        ) from exc
    return {
        "model": model_name,
        "cache_root": str(cache_root),
        "load_seconds": round(time.monotonic() - started, 2),
    }


if __name__ == "__main__":
    from dotenv import load_dotenv

    load_dotenv()
    try:
        result = preflight_whisper_model(os.getenv("MB_WHISPER_MODEL", "small"))
    except RuntimeError as exc:
        print(f"PREFLIGHT FAILED: {exc}", file=sys.stderr)
        sys.exit(1)
    print(f"PREFLIGHT OK: {result}")


def _load_wav_pcm16_mono(path: str) -> np.ndarray:
    with wave.open(path, "rb") as wav:
        channels = wav.getnchannels()
        sample_width = wav.getsampwidth()
        if sample_width != 2:
            raise ValueError(f"Unsupported WAV sample width: {sample_width}")
        frame_count = wav.getnframes()
        frames = wav.readframes(frame_count)

    audio = np.frombuffer(frames, dtype=np.int16)
    if channels > 1:
        audio = audio.reshape(-1, channels).mean(axis=1).astype(np.int16)
    return audio.astype(np.float32) / 32768.0


def transcribe_words(wav_path: str, model_name: str = "small"):
    cache_root = _configure_model_cache()
    model = WhisperModel(
        model_name,
        device="cpu",
        compute_type="int8",
        download_root=str(cache_root / "whisper"),
    )
    audio = _load_wav_pcm16_mono(wav_path)
    segments, _info = model.transcribe(
        audio,
        word_timestamps=True,
        vad_filter=True
    )

    seg_rows = []
    word_rows = []

    for seg in segments:
        text = (seg.text or "").strip()
        if text:
            seg_rows.append({"start": float(seg.start), "end": float(seg.end), "text": text})

        if getattr(seg, "words", None):
            for w in seg.words:
                ww = (w.word or "").strip().lower()
                ww = WORD_CLEAN.sub("", ww)
                if ww:
                    word_rows.append({
                        "start": float(w.start),
                        "end": float(w.end),
                        "word": ww
                    })

    return seg_rows, word_rows
