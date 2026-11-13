from faster_whisper import WhisperModel
import re
WORD_CLEAN = re.compile(r"[^a-z0-9]+")

def transcribe_words(wav_path: str, model_name: str = "small"):
    model = WhisperModel(model_name, device="cpu", compute_type="int8")
    segments, _info = model.transcribe(
        wav_path,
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
