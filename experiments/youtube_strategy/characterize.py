"""One JSON analysis per public video, using Gemini's official video input."""
import argparse
import hashlib
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from schema import Characterization

ROOT = Path(__file__).resolve().parent
SCHEMA_VERSION = "0.1.0"
DEFAULT_MODEL = "gemini-3.5-flash-lite"

def read_manifest(path):
    entries = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(entries, list):
        raise ValueError("Manifest must be a JSON array")
    ids = set()
    for entry in entries:
        vid = entry["video_id"]
        if not isinstance(vid, str) or not re.fullmatch(r"[A-Za-z0-9_-]{11}", vid):
            raise ValueError("Invalid YouTube ID")
        if vid in ids:
            raise ValueError("Duplicate video")
        ids.add(vid)
        if entry["url"] != f"https://www.youtube.com/watch?v={vid}":
            raise ValueError("Only exact canonical YouTube watch URLs are accepted")
        for key in ("creator", "title", "sample_role", "source_note"):
            if not isinstance(entry[key], str):
                raise ValueError(f"Manifest field {key} must be a string")
    return entries

def request_args(entry, model, fps, prompt):
    return {
        "model": model,
        "input": [
            {"type": "video", "uri": entry["url"],
             "processing": {"type": "static", "fps": fps}},
            {"type": "text", "text": prompt}
        ],
        "response_format": {"type": "text", "mime_type": "application/json",
                            "schema": Characterization.model_json_schema()},
    }

def dest_for(entry, model, fps, prompt, out):
    key = hashlib.sha256((model + "|" + str(fps) + "|" + SCHEMA_VERSION + "|" + prompt).encode()).hexdigest()[:12]
    return out / f'{entry["video_id"]}-{key}.json'

def write_atomic(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")
    temp.replace(path)

def analyze(client, entry, model, fps, prompt, out):
    path = dest_for(entry, model, fps, prompt, out)
    if path.exists():
        # Do not silently reuse corrupt existing characterizations.
        old = json.loads(path.read_text(encoding="utf-8"))
        Characterization.model_validate(old["characterization"])
        if old["source"]["video_id"] != entry["video_id"]:
            raise ValueError("Stored source mismatch")
        return "already_exists", path
    result = client.interactions.create(**request_args(entry, model, fps, prompt))
    if getattr(result, "status", "completed") not in ("completed", None):
        raise RuntimeError("Interaction did not finish successfully")
    analysis = Characterization.model_validate_json(result.output_text)
    usage = getattr(result, "usage", None)
    if hasattr(usage, "model_dump"):
        usage = usage.model_dump(mode="json")
    elif not isinstance(usage, dict):
        usage = None
    record = {
        "schema_version": SCHEMA_VERSION,
        "source": entry,
        "provenance": {
            "created_utc": datetime.now(timezone.utc).isoformat(),
            "provider": "gemini",
            "model": model,
            "requested_visual_fps": fps,
            "audio_requested": "default audiovisual processing",
            "processing_mode": "static",
            "prompt_sha256": hashlib.sha256(prompt.encode()).hexdigest(),
            "interaction_id": getattr(result, "id", None),
            "usage": usage,
        },
        "characterization": analysis.model_dump(mode="json"),
    }
    write_atomic(path, record)
    return "saved", path

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", type=Path, default=ROOT / "pilot_manifest.json")
    parser.add_argument("--out", type=Path, default=ROOT / "data" / "characterizations")
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--fps", type=float, choices=[1.0, 2.0, 4.0, 8.0], default=1.0)
    parser.add_argument("--limit", type=int, choices=[1, 2, 3], default=1)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    entries = read_manifest(args.manifest)[:args.limit]
    prompt = (ROOT / "prompt.txt").read_text(encoding="utf-8")
    if args.dry_run:
        print(json.dumps({"model": args.model, "fps": args.fps, "videos": entries}, indent=2))
        return 0
    if not os.environ.get("GEMINI_API_KEY"):
        print("GEMINI_API_KEY is not set. No request sent.")
        return 2
    from google import genai
    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
    summary = []
    for entry in entries:
        try:
            result, path = analyze(client, entry, args.model, args.fps, prompt, args.out)
            summary.append({"video_id": entry["video_id"], "status": result, "file": path.name})
            print(f'{entry["video_id"]}: {result}', flush=True)
        except Exception as exc:
            # Do not dump raw API errors, keys, or payloads into shared CI logs.
            code = getattr(exc, "code", None)
            summary.append({"video_id": entry["video_id"], "status": "failed",
                            "error_type": type(exc).__name__, "code": code if isinstance(code, (int, str)) and str(code).isdigit() else None})
            print(f'{entry["video_id"]}: {type(exc).__name__}; code={summary[-1]["code"]}', flush=True)
            # No automatic retry. Stop on authorization/quota issues to protect allowance.
            if str(code) in {"401", "403", "429"}:
                break
    write_atomic(args.out.parent / "run_summary.json", summary)
    return 1 if any(r["status"] == "failed" for r in summary) or len(summary) != len(entries) else 0

if __name__ == "__main__":
    raise SystemExit(main())
