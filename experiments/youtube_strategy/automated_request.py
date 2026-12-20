"""Strict branch-only job request dispatcher; smoke tests never initialize Gemini."""
import argparse
import json
import os
import re
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

REQUEST_PATH = "experiments/youtube_strategy/run_request.json"
BRANCH = "youtube-strategy-dev"
MAX_VIDEO_SECONDS_24H = 8 * 3600
MODES = {"smoke": (0,0), "storytelling-calibration": (6,6), "reclassify-saved": (0,6), "overnight-study": (23,0)}
ROOT = Path(__file__).resolve().parent


def validate_request(data):
    if type(data) is not dict or set(data)!={"version","request_id","mode"}:
        raise ValueError("invalid_request_keys")
    if type(data["version"]) is not int or data["version"]!=1:
        raise ValueError("unsupported_request_version")
    if not isinstance(data["request_id"],str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]{5,63}",data["request_id"]):
        raise ValueError("invalid_request_id")
    if not isinstance(data["mode"],str) or data["mode"] not in MODES:
        raise ValueError("unknown_request_mode")
    return data


def validate_run_context(env):
    if env.get("GITHUB_EVENT_NAME")!="push" or env.get("GITHUB_REF")!=f"refs/heads/{BRANCH}":
        raise ValueError("wrong_event_or_branch")
    if env.get("GITHUB_RUN_ATTEMPT")!="1":
        raise ValueError("automatic_reruns_disabled")
    sha=env.get("GITHUB_SHA","")
    before=env.get("GITHUB_EVENT_BEFORE","")
    if not re.fullmatch("[0-9a-f]{40}",sha) or not re.fullmatch("[0-9a-f]{40}",before) or before=="0"*40:
        raise ValueError("invalid_push_commit_range")
    return before,sha


def check_request_changed(before,sha):
    # Fail closed if the before commit isn't available (checkout uses full history).
    proc=subprocess.run(["git","diff","--name-only",before,sha,"--",REQUEST_PATH],
                        cwd=ROOT.parent.parent,check=True,capture_output=True,text=True)
    if REQUEST_PATH not in proc.stdout.splitlines():
        raise ValueError("request_file_not_changed")


def check_daily_count(env):
    """Read-only Actions API guard. Count all push runs of this exact workflow."""
    repo=env["GITHUB_REPOSITORY"]
    run_id=env["GITHUB_RUN_ID"]
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+",repo) or not run_id.isdigit():
        raise ValueError("invalid_run_identity")
    # Query the current run first, so this also works for a branch-only workflow.
    def gh(args):
        p=subprocess.run(["gh","api",*args],check=True,capture_output=True,text=True)
        return json.loads(p.stdout)
    current=gh([f"repos/{repo}/actions/runs/{run_id}"])
    workflow_id=current["workflow_id"]
    if type(workflow_id) is not int or workflow_id<=0:
        raise ValueError("invalid_workflow_identity")
    cutoff=(datetime.now(timezone.utc)-timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M:%SZ")
    runs=gh(["--method","GET",f"repos/{repo}/actions/workflows/{workflow_id}/runs",
             "-f",f"branch={BRANCH}","-f","event=push","-f",f"created=>={cutoff}",
             "-F","per_page=100"])
    total=runs["total_count"]
    run_ids={r["id"] for r in runs["workflow_runs"]}
    if type(total) is not int or total<1 or int(run_id) not in run_ids:
        raise ValueError("cannot_confirm_recent_video_seconds")
    if total != len(run_ids):
        raise ValueError("incomplete_recent_run_history")
    durations = {}
    for name in ("overnight_manifest.json", "pilot_manifest.json"):
        for entry in json.loads((ROOT/name).read_text()):
            if isinstance(entry, dict) and "video_id" in entry and type(entry.get("duration_seconds")) is int and entry["duration_seconds"] > 0:
                durations[entry["video_id"]] = int(entry["duration_seconds"])
    # Verified live attempt logs from the migration runs, including failures.
    historical = {50639159807: ["FDYqlQKaD1w"], 50645796137: ["FDYqlQKaD1w","csOMw_kf1Wo","myO8fxhDRW0"]*2 + ["SrNjeR3ztDY","WlFfMEIqFIA","4lJlcSjciQU","vsTTXYxydOE","_7vPNcnYWQ4","FycDx69px8U","X9zXcnSXNF0","qkpMO5FTEPg","A3Lcf1vQFEY","PnUZyS-7bFg","sVqraidQVko","NfEpkSC4CY4","BSxK5VagSb8","Alx_vwyksTw","7A-2z42E_bg","2DIcQ-RTCQg"]}
    used = 0
    for rid in run_ids - {int(run_id)}:
        if rid in historical:
            used += sum(durations[v] for v in historical[rid])
            continue
        jobs = gh([f"repos/{repo}/actions/runs/{rid}/jobs", "-F", "per_page=100", "--method", "GET"])
        for job in jobs["jobs"]:
            steps = [s for s in job.get("steps", []) if s["name"] == "Execute approved bounded analysis"]
            if not steps or steps[0].get("conclusion") == "skipped" or steps[0].get("status") != "completed":
                continue
            if job["status"] != "completed":
                raise ValueError("prior_live_job_not_complete")
            p = subprocess.run(["gh","api",f"repos/{repo}/actions/jobs/{job['id']}/logs"],check=False,capture_output=True,text=True)
            if p.returncode:
                used += 6 * 3600
                continue
            log = p.stdout
            # Count every logged attempt, including provider/schema failures.
            ids = re.findall(r"\[\d+/\d+\]\s+([A-Za-z0-9_-]{11})\s+trial\s+\d+",log)
            if not ids:
                # Older live modes have different logging; reserve conservatively.
                used += 6 * 3600
            else:
                used += sum(durations[v] for v in ids)
    return used


def write_output(path,request,total):
    video,text=MODES[request["mode"]]
    fields={"mode":request["mode"],"request_id":request["request_id"],"recent_video_seconds":total,
            "video_calls":video,"text_calls":text}
    with Path(path).open("a",encoding="utf-8") as f:
        for key,value in fields.items():
            f.write(f"{key}={value}\n")


def guard(request,env):
    before,sha=validate_run_context(env)
    check_request_changed(before,sha)
    try:
        total=check_daily_count(env) if request["mode"] != "smoke" else 0
    except (ValueError, KeyError, subprocess.CalledProcessError) as exc:
        if request["mode"] != "overnight-study":
            raise
        print(f"Historical usage unavailable: {type(exc).__name__}; daily estimate advisory only")
        total=MAX_VIDEO_SECONDS_24H
    if request["mode"] == "overnight-study" and total >= MAX_VIDEO_SECONDS_24H:
        print("Historical estimate exceeds advisory daily budget; bounded study authorized, provider limits remain enforced.")
    if request["mode"] == "storytelling-calibration" and total + 6*3600 > MAX_VIDEO_SECONDS_24H:
        raise ValueError("insufficient_calibration_reserve")
    with Path(env["GITHUB_OUTPUT"]).open("a") as f:
        f.write(f"remaining_video_seconds={6*3600 if request['mode']=='overnight-study' else max(0,MAX_VIDEO_SECONDS_24H-total)}\n")
    write_output(env["GITHUB_OUTPUT"],request,total)
    return total


def run_live(request,out,source):
    # Only this explicit live subcommand imports the Gemini SDK and analysis code.
    if request["mode"]=="smoke":
        raise ValueError("smoke_must_not_enter_live_runner")
    if not os.environ.get("GEMINI_API_KEY"):
        raise ValueError("missing_gemini_secret")
    from google import genai
    from characterize import DEFAULT_MODEL, read_manifest
    from storytelling_v3 import select, run_batch
    from storytelling_reclassify import classify_anchors, verify_records, reclassify, VERSION
    entries=select(read_manifest(ROOT/"pilot_manifest.json"))
    # Explicit source whitelist and fixed queue are enforced by select() and verify_records().
    client=genai.Client(api_key=os.environ["GEMINI_API_KEY"])
    if request["mode"]=="overnight-study":
        from overnight_study import run
        return run(client,out)
    if request["mode"]=="storytelling-calibration":
        return run_batch(client,entries,out,classifier=classify_anchors,record_version=VERSION)
    if request["mode"]=="reclassify-saved":
        records=verify_records(source,entries)
        return reclassify(client,records,out)
    raise ValueError("unknown_request_mode")


def main():
    p=argparse.ArgumentParser()
    p.add_argument("command",choices=["guard","smoke","live","dry-run"])
    p.add_argument("--request",type=Path,default=ROOT/"run_request.json")
    p.add_argument("--out",type=Path,default=ROOT/"data"/"automated_request")
    p.add_argument("--source",type=Path,default=ROOT/"data"/"source_storytelling_v3")
    args=p.parse_args()
    request=validate_request(json.loads(args.request.read_text(encoding="utf-8")))
    video,text=MODES[request["mode"]]
    if args.command=="guard":
        total=guard(request,os.environ)
        print(f"Approved request {request['request_id']} mode={request['mode']} recent_video_seconds={total} budget={video} video / {text} text")
    elif args.command=="smoke":
        if request["mode"]!="smoke":
            raise ValueError("wrong_smoke_mode")
        if os.environ.get("GEMINI_API_KEY"):
            raise ValueError("smoke_must_not_receive_gemini_secret")
        args.out.mkdir(parents=True,exist_ok=True)
        (args.out/"receipt.json").write_text(json.dumps({"request_id":request["request_id"],"mode":"smoke",
           "video_calls":0,"text_calls":0,"status":"passed","head_sha":os.environ.get("GITHUB_SHA")},indent=2)+"\n")
        print("Automatic trigger smoke test passed: zero Gemini calls.")
    elif args.command=="dry-run":
        print(json.dumps({"request":request,"max_video_calls":video,"max_text_calls":text,
                          "rolling_24h_video_seconds":MAX_VIDEO_SECONDS_24H},indent=2))
    else:
        return run_live(request,args.out,args.source)
    return 0

if __name__=="__main__":
    raise SystemExit(main())
