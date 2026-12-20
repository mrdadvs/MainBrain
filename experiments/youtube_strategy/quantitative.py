"""Independent, quota-bounded quantitative estimates from approved YouTube videos."""
import argparse
import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from pydantic import ValidationError

from characterize import DEFAULT_MODEL, ROOT, read_manifest, require_duration, preflight, write_atomic, select_entries
from schema import format_timecode, TimelineValidationError
from quantitative_schema import (
    MODELS, WINDOW_SECONDS, window_grid, normalize_quantitative, QuantitativeValidationError,
)

SCHEMA_VERSION = "quantitative-0.1.0"
LAYERS = {"audio":["audio","transcript"], "visual":["frames"]}
PILOT_IDS = ("FDYqlQKaD1w","myO8fxhDRW0")
EXPANSION_IDS = ("SrNjeR3ztDY","vsTTXYxydOE","csOMw_kf1Wo","_7vPNcnYWQ4","FycDx69px8U","X9zXcnSXNF0")
BATCHES = {
    "quantitative-pilot": PILOT_IDS,
    "quantitative-expansion": EXPANSION_IDS,
    "quantitative-study01": PILOT_IDS+EXPANSION_IDS,
}

def select_quantitative(entries, selection):
    if selection.startswith("batch:"):
        name = selection.removeprefix("batch:")
        if name not in BATCHES:
            raise ValueError("Unknown quantitative study batch")
        return [select_entries(entries, vid, 1)[0] for vid in BATCHES[name]]
    if not selection:
        raise ValueError("An explicit approved video or quantitative batch is required")
    return select_entries(entries, selection, 1)

def full_prompt(entry, profile):
    duration = require_duration(entry)
    template = (ROOT / f"quantitative_{profile}_prompt.txt").read_text(encoding="utf-8")
    grid = "\n".join(f"{i}: {format_timecode(start)}–{format_timecode(end)} ({end-start}s)"
                     for i,(start,end) in enumerate(window_grid(duration)))
    return template.rstrip() + f"\n\nVerified runtime: {format_timecode(duration)} ({duration}s).\nWindow grid:\n{grid}\n"

def request_args(entry, profile, model):
    processing = {"type":"static","content_layers":LAYERS[profile]}
    if profile == "visual":
        processing["fps"] = 1.0
    return {"model":model,"input":[{"type":"video","uri":entry["url"],"processing":processing},
                                    {"type":"text","text":full_prompt(entry,profile)}],
            "response_format":{"type":"text","mime_type":"application/json","schema":MODELS[profile].model_json_schema()}}

def path_for(entry, profile, model, out):
    key = hashlib.sha256((SCHEMA_VERSION+"|"+model+"|"+profile+"|"+full_prompt(entry,profile)).encode()).hexdigest()[:12]
    return out / profile / f"{entry['video_id']}-{key}.json"

def analyze(client, entry, profile, model, out):
    duration = require_duration(entry)
    path = path_for(entry,profile,model,out)
    # The output contains raw model numerical estimates, not source captions.
    if path.exists():
        old = json.loads(path.read_text(encoding="utf-8"))
        if (old["schema_version"] != SCHEMA_VERSION or old["profile"] != profile
                or old["source"]["video_id"] != entry["video_id"] or old["source"]["duration_seconds"] != duration):
            raise QuantitativeValidationError("cached_source_mismatch")
        recalc = normalize_quantitative(profile,MODELS[profile].model_validate(old["model_estimates"]),duration)
        if recalc != old["analysis"]:
            raise QuantitativeValidationError("cached_analysis_mismatch")
        return "already_exists",path
    request = request_args(entry,profile,model)
    result = client.interactions.create(**request)
    if getattr(result,"status","completed") not in ("completed",None):
        raise RuntimeError("Interaction did not finish successfully")
    estimates = MODELS[profile].model_validate_json(result.output_text)
    analysis = normalize_quantitative(profile,estimates,duration)
    usage = getattr(result,"usage",None)
    if hasattr(usage,"model_dump"):
        usage = usage.model_dump(mode="json")
    elif not isinstance(usage,dict):
        usage = None
    record = {
        "schema_version":SCHEMA_VERSION, "profile":profile, "source":entry,
        "provenance":{
            "created_utc":datetime.now(timezone.utc).isoformat(), "provider":"gemini","model":model,
            "requested_content_layers":LAYERS[profile],"requested_visual_fps":1.0 if profile=="visual" else None,
            "processing_mode":"static","window_seconds":WINDOW_SECONDS,
            "metric_basis":"model_estimates_with_deterministic_aggregation_not_direct_measurements",
            "prompt_sha256":hashlib.sha256(full_prompt(entry,profile).encode()).hexdigest(),
            "interaction_id":getattr(result,"id",None),"usage":usage,
        },
        "model_estimates":estimates.model_dump(mode="json"),"analysis":analysis,
    }
    write_atomic(path,record)
    return "saved",path

def run_batch(client, entries, profiles, model, out):
    issue = preflight(entries)
    queue = [(entry,profile) for entry in entries for profile in profiles]
    summary = [{"video_id":entry["video_id"],"profile":profile,"status":"pending"} for entry,profile in queue]
    path = out / "run_summary.json"
    if issue:
        for row in summary: row.update(status="failed",reason=issue)
        write_atomic(path,summary)
        return 2
    write_atomic(path,summary)
    for i,(entry,profile) in enumerate(queue):
        row = summary[i]
        print(f"[{i+1}/{len(queue)}] {entry['video_id']} {profile}: starting",flush=True)
        try:
            status, file = analyze(client,entry,profile,model,out)
            saved = json.loads(file.read_text(encoding="utf-8"))
            row.update(status=status,file=str(file.relative_to(out)),coverage=saved["analysis"]["summary"]["coverage"],
                       coverage_pct=saved["analysis"]["summary"]["coverage_pct"])
            print(f"{entry['video_id']} {profile}: {status}",flush=True)
        except Exception as exc:
            code = getattr(exc,"code",None)
            row.update(status="failed",error_type=type(exc).__name__,
                       code=code if isinstance(code,(int,str)) and str(code).isdigit() else None)
            if isinstance(exc,(QuantitativeValidationError,TimelineValidationError)):
                row["reason"]=str(exc)
            elif isinstance(exc,ValidationError):
                row["reason"]="invalid_model_response_schema"
            print(f"{entry['video_id']} {profile}: {row['error_type']}; code={row['code']}; reason={row.get('reason')}",flush=True)
            if str(code) in {"401","403","429"}:
                for remaining in summary[i+1:]: remaining.update(status="skipped",reason="authorization_or_quota_stop")
                write_atomic(path,summary)
                break
        write_atomic(path,summary)
    return 0 if all(r["status"] in {"saved","already_exists"} for r in summary) else 1

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--manifest",type=Path,default=ROOT/"pilot_manifest.json")
    parser.add_argument("--selection",default="batch:quantitative-pilot")
    parser.add_argument("--profile",choices=["audio","visual","both"],default="both")
    parser.add_argument("--model",default=DEFAULT_MODEL)
    parser.add_argument("--out",type=Path,default=ROOT/"data"/"quantitative")
    parser.add_argument("--dry-run",action="store_true")
    args=parser.parse_args()
    try:
        entries=select_quantitative(read_manifest(args.manifest),args.selection.strip())
    except ValueError as exc:
        parser.error(str(exc))
    profiles=["audio","visual"] if args.profile=="both" else [args.profile]
    issue=preflight(entries)
    if args.dry_run:
        total=sum(e.get("duration_seconds") or 0 for e in entries)
        print(json.dumps({"selection":args.selection,"profiles":profiles,"model":args.model,
            "source_seconds":total,"max_request_video_seconds":total*len(profiles),
            "request_count":len(entries)*len(profiles),"preflight_issue":issue,"videos":entries},indent=2))
        return 2 if issue else 0
    if issue:
        print(f"Batch preflight: {issue}; no requests sent.",flush=True)
        return run_batch(None,entries,profiles,args.model,args.out)
    if not os.environ.get("GEMINI_API_KEY"):
        print("GEMINI_API_KEY is not set; no requests sent.",flush=True)
        return 2
    from google import genai
    client=genai.Client(api_key=os.environ["GEMINI_API_KEY"])
    return run_batch(client,entries,profiles,args.model,args.out)

if __name__=="__main__":
    raise SystemExit(main())
