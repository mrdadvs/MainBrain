"""One JSON analysis per public video, using Gemini's official video input."""
import argparse
import hashlib
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from pydantic import ValidationError
from schema import Characterization, TimecodedCharacterization, TimelineValidationError, normalize, format_timecode

ROOT = Path(__file__).resolve().parent
SCHEMA_VERSION = "0.2.0"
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
        duration = entry.get("duration_seconds")
        source = entry.get("duration_source")
        if duration is None:
            if source is not None:
                raise ValueError("Duration source supplied without duration")
        elif type(duration) is not int or duration <= 0 or not isinstance(source, str) or not source.strip():
            raise ValueError("Verified duration requires positive integer seconds and a nonempty source")
    return entries

def select_entries(entries, video_id, limit):
    if video_id:
        if limit != 1:
            raise ValueError("Choose one video ID or a batch limit, not both")
        selected = [entry for entry in entries if entry["video_id"] == video_id]
        if not selected:
            raise ValueError("Selected video ID is not in the approved manifest")
        return selected
    return entries[:limit]

def require_duration(entry):
    duration = entry.get("duration_seconds")
    source = entry.get("duration_source")
    if type(duration) is not int or duration <= 0 or not isinstance(source, str) or not source.strip():
        raise TimelineValidationError("verified_duration_required")
    return duration

def prompt_for(entry, prompt):
    duration = require_duration(entry)
    return (
        prompt.rstrip() + "\n\n"
        f"Independently verified video runtime: {format_timecode(duration)} ({duration} seconds). "
        "Use absolute playback timecodes starting at 00:00 and ending no later than this runtime. "
        "Do not output numeric seconds or infer a different duration."
    )

def request_args(entry, model, fps, prompt):
    return {
        "model": model,
        "input": [
            {"type": "video", "uri": entry["url"],
             "processing": {"type": "static", "fps": fps}},
            {"type": "text", "text": prompt_for(entry, prompt)}
        ],
        "response_format": {"type": "text", "mime_type": "application/json",
                            "schema": TimecodedCharacterization.model_json_schema()},
    }

def dest_for(entry, model, fps, prompt, out):
    key = hashlib.sha256((model + "|" + str(fps) + "|" + SCHEMA_VERSION + "|" + prompt_for(entry, prompt)).encode()).hexdigest()[:12]
    return out / f'{entry["video_id"]}-{key}.json'

def write_atomic(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")
    temp.replace(path)

def analyze(client, entry, model, fps, prompt, out):
    duration = require_duration(entry)
    path = dest_for(entry, model, fps, prompt, out)
    if path.exists():
        # Do not silently reuse corrupt existing characterizations.
        old = json.loads(path.read_text(encoding="utf-8"))
        stored = Characterization.model_validate(old["characterization"])
        if (old["schema_version"] != SCHEMA_VERSION or old["source"]["video_id"] != entry["video_id"]
                or old["source"]["duration_seconds"] != duration or stored.duration_seconds != duration):
            raise TimelineValidationError("stored_source_or_duration_mismatch")
        return "already_exists", path
    result = client.interactions.create(**request_args(entry, model, fps, prompt))
    if getattr(result, "status", "completed") not in ("completed", None):
        raise RuntimeError("Interaction did not finish successfully")
    analysis = normalize(TimecodedCharacterization.model_validate_json(result.output_text), duration)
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
            "timestamp_accuracy": "unverified_model_estimates",
            "duration_validation": "range_checked_against_external_runtime",
            "prompt_sha256": hashlib.sha256(prompt_for(entry, prompt).encode()).hexdigest(),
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
    parser.add_argument("--video-id", default="", help="Optional exact video ID already in the manifest; single-video run")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    try:
        entries = select_entries(read_manifest(args.manifest), args.video_id.strip(), args.limit)
    except ValueError as exc:
        parser.error(str(exc))
    prompt = (ROOT / "prompt.txt").read_text(encoding="utf-8")
    if args.dry_run:
        print(json.dumps({"model": args.model, "fps": args.fps, "videos": entries}, indent=2))
        return 0
    # Preflight the entire selected batch before sending any paid/quota-bearing requests.
    missing = [e["video_id"] for e in entries if e.get("duration_seconds") is None]
    if missing:
        write_atomic(args.out.parent / "run_summary.json", [
            {"video_id": vid, "status": "failed", "reason": "verified_duration_required"} for vid in missing
        ])
        print("Selected videos lack verified durations; no requests sent.", flush=True)
        return 2
    if not os.environ.get("GEMINI_API_KEY"):
        print("GEMINI_API_KEY is not set. No request sent.")
        return 2
    from google import genai
    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
    summary = []
    for entry in entries:
        try:
            result, path = analyze(client, entry, args.model, args.fps, prompt, args.out)
            saved = json.loads(path.read_text(encoding="utf-8"))["characterization"]
            summary.append({"video_id": entry["video_id"], "status": result, "file": path.name,
                            "coverage": saved["coverage"], "duration_seconds": saved["duration_seconds"],
                            "timestamp_accuracy": "unverified_model_estimates"})
            print(f'{entry["video_id"]}: {result}', flush=True)
        except Exception as exc:
            # Do not dump raw API errors, keys, or payloads into shared CI logs.
            code = getattr(exc, "code", None)
            summary.append({"video_id": entry["video_id"], "status": "failed",
                            "error_type": type(exc).__name__, "code": code if isinstance(code, (int, str)) and str(code).isdigit() else None})
            if isinstance(exc, TimelineValidationError):
                summary[-1]["reason"] = str(exc)
            elif isinstance(exc, ValidationError):
                # Only expose static reason codes from our validator, never model data.
                reasons = [str(e.get("ctx", {}).get("error")) for e in exc.errors()
                           if isinstance(e.get("ctx", {}).get("error"), TimelineValidationError)]
                summary[-1]["reason"] = reasons[0] if reasons else "invalid_response_schema"
            print(f'{entry["video_id"]}: {type(exc).__name__}; code={summary[-1]["code"]}; reason={summary[-1].get("reason")}', flush=True)
            # No automatic retry. Stop on authorization/quota issues to protect allowance.
            if str(code) in {"401", "403", "429"}:
                break
    write_atomic(args.out.parent / "run_summary.json", summary)
    return 1 if any(r["status"] == "failed" for r in summary) or len(summary) != len(entries) else 0

if __name__ == "__main__":
    raise SystemExit(main())
