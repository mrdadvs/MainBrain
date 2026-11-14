from faster_whisper import WhisperModel
from pathlib import Path
import os
import wave
import numpy as np
import re
WORD_CLEAN = re.compile(r"[^a-z0-9]+")


def _resolve_writable_cache_dir(
    preferred: str | None,
    fallback: str = "/tmp/mainbrain_cache",
) -> Path:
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
