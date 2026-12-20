"""Cue-first calibration. Never store generated transcript text.

Gemini returns source cue timestamps and text without our duration/bin grid.
Python parses cue clocks, counts words, allocates time bins, and screens anomalies.
A passing screen is not evidence that the model copied the upstream transcript faithfully.
"""
import argparse
import hashlib
import json
import math
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from pydantic import Field, ValidationError
from caption_metrics import count_words
from characterize import DEFAULT_MODEL, ROOT, preflight, read_manifest, require_duration, write_atomic
from measurement import (StrictModel, MeasurementError, EventType, HOOK_SECONDS, MAX_SOURCE_SECONDS,
                         EVENT_TYPES, queue_for, source_seconds, build_request as previous_request)
from quantitative import select_quantitative
from quantitative_schema import window_grid, rate
from schema import format_timecode

VERSION = "measurement-0.2.0"
START_ONLY_VERSION = "measurement-0.2.1"
RETEST_IDS = ("vsTTXYxydOE", "_7vPNcnYWQ4", "FycDx69px8U")
MAX_WINDOW_WPM = 350
MIN_SHORT_WINDOW_WORD_ALLOWANCE = 12
REPEAT_TOTAL_PCT = 5.0
REPEAT_OPENING_PCT = 10.0

class SourceCue(StrictModel):
    start_timecode: str = Field(min_length=1,max_length=30)
    end_timecode: str | None = Field(description="Original end timestamp if present, otherwise null")
    text: str = Field(min_length=1,max_length=16000)

class CueResponse(StrictModel):
    transcript_status: Literal["complete_as_provided","partial","unavailable"]
    cues: list[SourceCue]

class SourceStartCue(StrictModel):
    start_timecode: str = Field(min_length=1,max_length=30)
    text: str = Field(min_length=1,max_length=16000)

class StartCueResponse(StrictModel):
    transcript_status: Literal["complete_as_provided","partial","unavailable"]
    cues: list[SourceStartCue]

def normalize_start_cues(response,duration):
    """Do not infer ends: all words go in their source cue's start bin."""
    expanded=CueResponse(
        transcript_status=response.transcript_status,
        cues=[SourceCue(start_timecode=c.start_timecode,end_timecode=None,text=c.text)
              for c in response.cues],
    )
    result=normalize_cues(expanded,duration)
    result["timing_basis"]="source_cue_start_only; no ends inferred; model-returned times; zero allocated words does not establish silence"
    return result

class ClockHookEvent(StrictModel):
    kind: EventType
    timecode: str = Field(min_length=1,max_length=30,description="Absolute MM:SS playback time")
    evidence: str = Field(min_length=1,max_length=220)
    basis: Literal["visual","audio","both"]
    confidence: Literal["low","medium","high"]

class ClockHookResponse(StrictModel):
    events: list[ClockHookEvent]
    title_alignment: Literal["clear","partial","unclear","unavailable"]
    title_alignment_reason: str = Field(min_length=1,max_length=240)
    scope_observed: Literal["complete_estimated","partial_estimated","unavailable"]

def timecode_ms(value):
    # Allow MM:SS, HH:MM:SS, fractional seconds and explicit seconds (e.g. 12.5s).
    # Bare integers are rejected (they may be confused with MMSS).
    v=value.strip()
    if re.fullmatch(r"\d+(?:[.,]\d{1,3})?s",v):
        clock=v[:-1].replace(",",".").split(".")
        return int(clock[0])*1000+(int(clock[1].ljust(3,"0")) if len(clock)>1 else 0)
    m=re.fullmatch(r"(?:(\d+):)?(\d+):(\d{2})(?:[.,](\d{1,3}))?",v)
    if not m:
        raise MeasurementError("invalid_source_timecode")
    h,minute,second,fraction=m.groups()
    if int(second)>59 or (h is not None and int(minute)>59):
        raise MeasurementError("invalid_source_timecode")
    return ((int(h or 0)*60+int(minute))*60+int(second))*1000+int((fraction or "0").ljust(3,"0"))

def normalize_cues(response,duration):
    grid=window_grid(duration)
    limit=duration*1000
    counts=[0]*len(grid)
    cue_counts=[0]*len(grid)
    flags=set()
    total=0; inrange=0; outwords=0; badclock_words=0
    n_badclock=0; n_out=0; n_duplicate=0; n_overlap=0
    previous_start=None; previous_end=None
    starts=[]; ends=[]; seen=set()
    explicit_end=0; start_only=0
    if response.transcript_status!="complete_as_provided":
        flags.add("source_not_reported_complete")
    if response.transcript_status=="unavailable" and response.cues:
        flags.add("unavailable_status_has_cues")
    if not response.cues:
        flags.add("no_cues_returned")
    for cue in response.cues:
        n=count_words(cue.text); total+=n
        if not n:
            flags.add("cue_has_no_countable_words")
        try:
            start=timecode_ms(cue.start_timecode)
            end=timecode_ms(cue.end_timecode) if cue.end_timecode is not None else None
        except MeasurementError:
            n_badclock+=1; badclock_words+=n
            flags.add("invalid_source_timecode")
            continue
        starts.append(start)
        if end is not None:
            ends.append(end)
        if end is not None and end<=start:
            n_badclock+=1; badclock_words+=n
            flags.add("nonpositive_cue_interval")
            continue
        if previous_start is not None and start<previous_start:
            flags.add("source_cues_out_of_order")
        if previous_end is not None and start<previous_end:
            n_overlap+=1
            flags.add("overlapping_cues")
        previous_start=start
        previous_end=end
        key=(start,end," ".join(cue.text.casefold().split()))
        if key in seen:
            n_duplicate+=1
            flags.add("duplicate_cue")
        seen.add(key)
        if start>=limit or (end is not None and end>limit):
            n_out+=1;outwords+=n
            flags.add("source_cue_out_of_runtime")
            continue
        inrange+=n
        cue_counts[start//30000]+=1
        if end is None:
            start_only+=1
            counts[start//30000]+=n
        else:
            explicit_end+=1
            # No word-level timestamps; allocate uniformly spaced word midpoints.
            for i in range(n):
                t=start+((2*i+1)*(end-start))//(2*n)
                counts[t//30000]+=1
    assert sum(counts)==inrange
    rows=[]
    for i,(s,e) in enumerate(grid):
        n=counts[i]
        threshold=max(MIN_SHORT_WINDOW_WORD_ALLOWANCE,math.ceil(MAX_WINDOW_WPM*(e-s)/60))
        implausible=n>threshold
        if implausible:
            flags.add("implausible_window_word_density")
        rows.append({"index":i,"start_seconds":s,"end_seconds":e,
                     "cue_starts":cue_counts[i],"transcript_words_allocated":n,
                     "raw_wpm":rate(n,e-s),"density_screen":"fail" if implausible else "pass"})
    passed=not flags and bool(response.cues)
    first90=sum(counts[:3])
    return {"runtime_seconds":duration,"source_status_self_reported":response.transcript_status,
            "source_cue_count":len(response.cues),"earliest_source_start_ms":min(starts) if starts else None,
            "latest_source_start_ms":max(starts) if starts else None,
            "latest_source_end_ms":max(ends) if ends else None,
            "source_cues_with_end_used":explicit_end,"source_cues_start_only_used":start_only,
            "returned_text_word_count":total,"in_runtime_word_count":inrange,
            "outside_runtime_cues":n_out,"outside_runtime_word_count":outwords,
            "invalid_clock_cues":n_badclock,"invalid_clock_word_count":badclock_words,
            "duplicate_cues":n_duplicate,"overlapping_cues":n_overlap,
            "quality_flags":sorted(flags),"quality_screen":"pass_plausibility_only" if passed else "fail",
            "full_video_wpm_from_returned_text":rate(inrange,duration) if passed else None,
            "first_90s_words_allocated_raw":first90,
            "first_90s_wpm_from_returned_text":rate(first90,min(duration,90)) if passed else None,
            "speech_active_wpm":None,
            "density_max_wpm":MAX_WINDOW_WPM,
            "short_window_min_word_allowance":MIN_SHORT_WINDOW_WORD_ALLOWANCE,
            "timing_basis":"source_start_if_no_end_else_uniform_midpoints; model-returned times; zero allocated words does not establish silence",
            "windows":rows}

def symmetric(a,b):
    return round(abs(a-b)*200/(a+b),2) if a+b else 0.0

def compare(a,b):
    wa,wb=a["windows"],b["windows"]
    if [(w["start_seconds"],w["end_seconds"]) for w in wa] != [(w["start_seconds"],w["end_seconds"]) for w in wb]:
        raise MeasurementError("repeat_window_mismatch")
    td=symmetric(a["returned_text_word_count"],b["returned_text_word_count"])
    intro=symmetric(a["first_90s_words_allocated_raw"],b["first_90s_words_allocated_raw"])
    clean=a["quality_screen"]==b["quality_screen"]=="pass_plausibility_only"
    result=clean and td<=REPEAT_TOTAL_PCT and intro<=REPEAT_OPENING_PCT
    return {"screen":"pass_repeatability_only" if result else "fail",
            "both_pass_plausibility":clean,"symmetric_total_word_difference_pct_raw":td,
            "symmetric_opening_word_difference_pct_raw":intro,
            "total_threshold_pct":REPEAT_TOTAL_PCT,"opening_threshold_pct":REPEAT_OPENING_PCT,
            "window_absolute_word_differences":[abs(x["transcript_words_allocated"]-y["transcript_words_allocated"])
                                                for x,y in zip(wa,wb)],
            "limitation":"Agreement does not verify the source text or timing."}

def normalize_clock_hook(response,duration):
    scope=min(duration,HOOK_SECONDS)
    valid=[]; excluded=0; flags=set()
    for e in response.events:
        try:
            ms=timecode_ms(e.timecode)
        except MeasurementError:
            excluded+=1;flags.add("invalid_event_timecode");continue
        if ms>=scope*1000:
            excluded+=1;flags.add("event_outside_requested_scope");continue
        if response.scope_observed=="unavailable":
            excluded+=1;flags.add("unavailable_scope_has_events");continue
        item=e.model_dump(exclude={"timecode"})
        item["second"]=ms/1000
        valid.append(item)
    valid.sort(key=lambda e:e["second"])
    first={k:next((e["second"] for e in valid if e["kind"]==k),None) for k in EVENT_TYPES}
    observed=response.scope_observed
    if excluded and observed!="unavailable":
        observed="partial_estimated"
    return {"scope_seconds":scope,"scope_observed":observed,"events":valid,"excluded_events":excluded,
            "quality_flags":sorted(flags),"first_event_seconds":first,
            "title_alignment":response.title_alignment if observed!="unavailable" else "unavailable",
            "title_alignment_reason":response.title_alignment_reason if observed!="unavailable" else None,
            "observed_open_question_events_first_minute":sum(e["kind"]=="open_question" and e["second"]<60 for e in valid),
            "hook_effectiveness":"not_measured_without_audience_retention"}

def request_args(entry,profile,model,start_only=False):
    require_duration(entry)
    if profile=="transcript":
        # Intentionally omit the externally supplied runtime and any bin grid: collect
        # what source cues actually say, including timestamps beyond expected runtime.
        prompt=("Read the supplied timestamped transcript layer. Return the source transcript as chronological "
                "individual timestamped cues, with the original start timestamp, original end timestamp if supplied "
                "otherwise null, and the corresponding spoken text. Use the exact timestamp labels of the source "
                "(MM:SS, HH:MM:SS, fractional clocks or explicit seconds), not derived or estimated timestamps. "
                "Preserve each cue separately; do not combine cues, force a duration, put extra words into a final cue, "
                "rewrite, summarize, translate, count, or invent text. Exclude song lyrics and non-speech-only cues. "
                "Do not include overlapping rolling caption repeats; if the source cannot be copied as independent "
                "cues with original timestamps, mark partial or unavailable honestly. If there is no timestamped "
                "transcript input, return unavailable and no cues. Return complete_as_provided only if you copied "
                "all available spoken cues with original timing; if interrupted or incomplete, mark partial.")
        if start_only:
            prompt=("Read only the supplied timestamped transcript layer. Copy each original timestamped spoken "
                    "cue separately, in chronological order, using its original START timestamp label and associated "
                    "spoken text. Do not return an end timestamp, combine or split cues, infer intervals, force a duration, "
                    "invent timestamps, redistribute words, summarize, rewrite, translate or count. Preserve fillers if "
                    "present; exclude song lyrics and non-speech-only cues. Use exact source start labels (MM:SS, HH:MM:SS, "
                    "fractional clocks or explicit seconds). Do not include duplicated rolling caption text; if original "
                    "independent cues cannot be copied, mark partial or unavailable. Never invent content. If no timestamped "
                    "transcript is available, return unavailable and no cues. Mark complete_as_provided only when all "
                    "available spoken cues were copied with original start timestamps.")
            schema=StartCueResponse
        else:
            schema=CueResponse
        req={"model":model,"store":False,
             "input":[{"type":"video","uri":entry["url"],"processing":{"type":"static","content_layers":["transcript"]}},
                      {"type":"text","text":prompt}]}
    else:
        req,_=previous_request(entry,"hook",model)
        scope=min(require_duration(entry),HOOK_SECONDS)
        prompt=req["input"][1]["text"].replace("absolute playback seconds","absolute MM:SS playback timecodes")
        req["input"][1]["text"]=prompt+f" Use the absolute playback clock from 00:00 up to but excluding {format_timecode(scope)}; do not return later events."
        schema=ClockHookResponse
    req["response_format"]={"type":"text","mime_type":"application/json","schema":schema.model_json_schema()}
    return req,schema

def analyze(client,entry,profile,model,trial,out,start_only=False):
    req,schema=request_args(entry,profile,model,start_only)
    result=client.interactions.create(**req)
    if getattr(result,"status","completed") not in ("completed",None):
        raise MeasurementError("interaction_incomplete")
    response=schema.model_validate_json(result.output_text)
    if profile=="transcript":
        metrics=(normalize_start_cues if start_only else normalize_cues)(response,require_duration(entry))
    else:
        metrics=normalize_clock_hook(response,require_duration(entry))
    usage=getattr(result,"usage",None)
    if hasattr(usage,"model_dump"):
        usage=usage.model_dump(mode="json")
    elif not isinstance(usage,dict):
        usage=None
    record={"schema_version":START_ONLY_VERSION if start_only and profile=="transcript" else VERSION,"source":entry,"profile":profile,
            "provenance":{"created_utc":datetime.now(timezone.utc).isoformat(),"model":model,
                          "requested_processing":req["input"][0]["processing"],"store_requested":False,
                          "cue_timing_mode":"start_only" if start_only and profile=="transcript" else "default",
                          "prompt_sha256":hashlib.sha256(req["input"][1]["text"].encode()).hexdigest(),
                          "usage":usage,"trial":trial},
            "method":"count_model_returned_cue_text_not_verified_speech" if profile=="transcript" else "model_hook_characterization_not_retention",
            "metrics":metrics}
    path=out/profile/f"{entry['video_id']}-trial-{trial}.json"
    write_atomic(path,record)
    return metrics,path

def run_batch(client,entries,profile,repeat,model,out,start_only=False):
    queue=queue_for(entries,profile,repeat)
    summary=[{"video_id":e["video_id"],"profile":p,"trial":t,"status":"pending"} for e,p,t in queue]
    sp=out/"run_summary.json"; trials={}
    write_atomic(sp,summary)
    for i,(e,p,t) in enumerate(queue):
        row=summary[i]
        print(f"[{i+1}/{len(queue)}] {e['video_id']} {p} trial {t}",flush=True)
        try:
            m,path=analyze(client,e,p,model,t,out,start_only)
            row.update(status="saved",file=str(path.relative_to(out)))
            if p=="transcript":
                row.update(quality_screen=m["quality_screen"],quality_flags=m["quality_flags"],
                           returned_text_word_count=m["returned_text_word_count"])
                trials.setdefault(e["video_id"],{})[t]=m
            else:
                row.update(scope_observed=m["scope_observed"],excluded_events=m["excluded_events"],
                           quality_flags=m["quality_flags"])
        except Exception as exc:
            code=getattr(exc,"code",None)
            row.update(status="failed",error_type=type(exc).__name__,code=code if str(code).isdigit() else None)
            if isinstance(exc,MeasurementError):
                row["reason"]=str(exc)
            elif isinstance(exc,ValidationError):
                row["reason"]="invalid_response_schema"
            print(f"Request failed: {row['error_type']} code={row['code']} reason={row.get('reason')}",flush=True)
            if str(code) in {"401","403","429"}:
                for remaining in summary[i+1:]:
                    remaining.update(status="skipped",reason="authorization_or_quota_stop")
                write_atomic(sp,summary);break
        write_atomic(sp,summary)
    comparisons={vid:compare(v[1],v[2]) for vid,v in trials.items() if 1 in v and 2 in v}
    write_atomic(out/"repeatability.json",comparisons)
    # Keep suspect results for diagnosis, but mark the run non-passing.
    ok=all(r["status"]=="saved" and r.get("quality_screen","pass_plausibility_only")=="pass_plausibility_only"
           and not r.get("quality_flags") for r in summary)
    ok=ok and all(r["screen"]=="pass_repeatability_only" for r in comparisons.values())
    return 0 if ok else 1

def select_measurement_entries(entries, selection):
    if selection=="batch:cue-retest":
        return [select_quantitative(entries,vid)[0] for vid in RETEST_IDS]
    return select_quantitative(entries,selection)

def main():
    p=argparse.ArgumentParser()
    p.add_argument("--manifest",type=Path,default=ROOT/"pilot_manifest.json")
    p.add_argument("--out",type=Path,default=ROOT/"data"/"measurement_cues")
    p.add_argument("--selection",default="batch:quantitative-pilot")
    p.add_argument("--profile",choices=["both","transcript","hook"],default="both")
    p.add_argument("--repeat",type=int,choices=[1,2],default=2)
    p.add_argument("--model",default=DEFAULT_MODEL)
    p.add_argument("--start-only",action="store_true",help="Request source cue start times only; never infer ends")
    p.add_argument("--dry-run",action="store_true")
    args=p.parse_args()
    entries=select_measurement_entries(read_manifest(args.manifest),args.selection.strip())
    issue=preflight(entries)
    if issue:
        p.error(issue)
    queue=queue_for(entries,args.profile,args.repeat)
    if source_seconds(queue)>MAX_SOURCE_SECONDS:
        p.error("request_video_duration_cap_exceeded")
    if args.dry_run:
        print(json.dumps({"requests":len(queue),"source_seconds":source_seconds(queue),"start_only":args.start_only,
                          "queue":[[e["video_id"],pr,t] for e,pr,t in queue]},indent=2))
        return 0
    if args.start_only and args.out==ROOT/"data"/"measurement_cues":
        args.out=ROOT/"data"/"measurement_starts"
    if not os.environ.get("GEMINI_API_KEY"):
        p.error("GEMINI_API_KEY is not set")
    from google import genai
    return run_batch(genai.Client(api_key=os.environ["GEMINI_API_KEY"]),entries,args.profile,args.repeat,args.model,args.out,args.start_only)

if __name__=="__main__":
    raise SystemExit(main())
