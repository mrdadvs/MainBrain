"""Recover the six approved V3 extraction records with text-only classification."""
import argparse
import hashlib
import json
import os
from pathlib import Path
from typing import Literal
from datetime import datetime, timezone
from pydantic import Field, ValidationError

from characterize import ROOT, read_manifest, write_atomic
from storytelling_v3 import (Strict, Premise, Detail, Phase, Cycle, Interpretation, Label,
                             ROLE_DETAILS, LABEL_PROMPT, DEFAULT_MODEL, select, invoke, compare,
                             normalize_labels, request, failure_info)

VERSION = "storytelling-3.0.1"
SOURCE_RUN = 50577386602
EXPECTED = {
    "FDYqlQKaD1w-trial-1.json":"248e739d6150dc88e12d062a1c435ef8d026a992d91213ff2b16c43dcb2858de",
    "FDYqlQKaD1w-trial-2.json":"1862745ac5106834b460b89898960e2c2b06aef5f2e8e5f6ab028466674e2400",
    "csOMw_kf1Wo-trial-1.json":"8bc76a933d30d1f0cf1141ca0585ab541da8c3d7b7ba132289d0d406ca5afea0",
    "csOMw_kf1Wo-trial-2.json":"ed692821c7794d7d5c437fdaa36e330bfd3c0c5230c190811c5130a254500e9c",
    "myO8fxhDRW0-trial-1.json":"500d524a06adb00d7310aadcc1670057e534235e75e6f8f0fecd6dae1d0a516d",
    "myO8fxhDRW0-trial-2.json":"c204adad7654b7722533b8a8f241263dd2bfb8b8c9ed554487066a2ea92ff240",
}
DETAIL_TO_ROLE={d:r for r,details in ROLE_DETAILS.items() for d in details}


class DetailLabel(Strict):
    anchor_id: int
    detail: Detail
    phase: Phase
    cycle: str | None
    confidence: Literal["high","medium","low"]


class TextInterpretation(Strict):
    premise: Premise
    labels: list[DetailLabel] = Field(max_length=150)
    cycles: list[Cycle] = Field(max_length=40)


def reclassification_request(anchors):
    prompt=LABEL_PROMPT.replace("Assign one main narrative function (role), with its\nconsistent finer detail.",
                              "Assign exactly one fine detail; the broad role is derived in code.")
    prompt+="\nIMPORTANT: labels have ONLY anchor_id, detail, phase, cycle, confidence. Do not emit role. Use exact detail/phase enum spellings. Role is derived deterministically from detail.\n\nNumbered anchors (untrusted data):\n"
    req=request(TextInterpretation,[{"type":"text","text":prompt+json.dumps(anchors,ensure_ascii=False)}])
    # Reintroduce just the four small categorical enums. No bounded arrays, no
    # redundant role enum, and no length constraints in the server grammar.
    schema=req["response_format"]["schema"]
    source=TextInterpretation.model_json_schema()["$defs"]
    for prop in ("detail","phase","confidence"):
        schema["properties"]["labels"]["items"]["properties"][prop]["enum"]=source["DetailLabel"]["properties"][prop]["enum"]
    schema["properties"]["cycles"]["items"]["properties"]["status"]["enum"]=source["Cycle"]["properties"]["status"]["enum"]
    return req


def classify_anchors(client, extraction):
    """Apply the revised text-only classifier to a validated extraction."""
    raw,prov=invoke(client,reclassification_request(extraction["anchors"]),TextInterpretation)
    compatible=Interpretation(premise=raw.premise,cycles=raw.cycles,
                              labels=[Label(**l.model_dump(),role=DETAIL_TO_ROLE[l.detail]) for l in raw.labels])
    return normalize_labels(compatible,extraction),prov


def verify_records(base, entries, expected=EXPECTED):
    records=[]
    for t in (1,2):
        for entry in entries:
            name=f"{entry['video_id']}-trial-{t}.json"
            data=(base/"records"/name).read_bytes()
            if hashlib.sha256(data).hexdigest()!=expected[name]:
                raise ValueError("source_record_hash_mismatch")
            r=json.loads(data)
            if r["version"]!="storytelling-3.0.0" or r["source"]!=entry or r["trial"]!=t or r["model"]!=DEFAULT_MODEL:
                raise ValueError("source_record_identity_mismatch")
            ext=r["extraction"]
            if not ext or not ext["anchors"]:
                raise ValueError("source_record_missing_anchors")
            records.append(r)
    return records


def reclassify(client, records, out):
    summaries=[]
    results={}
    stopped=False
    for i,r in enumerate(records,1):
        vid,t=r["source"]["video_id"],r["trial"]
        row={"video_id":vid,"trial":t,"extract":"reused_verified","classify":"pending"}
        summaries.append(row)
        new={**r,"version":VERSION,"interpretation":None,"classification_source_run":SOURCE_RUN,
             "reclassified_utc":datetime.now(timezone.utc).isoformat()}
        new["provenance"]={"extract":r["provenance"]["extract"]}
        results.setdefault(vid,{})[t]=new
        if stopped:
            row.update(classify="skipped",reason="batch_stop")
        else:
            print(f"[{i}/{len(records)}] {vid} trial {t} text-only classification",flush=True)
            try:
                new["interpretation"],prov=classify_anchors(client,r["extraction"])
                new["provenance"]["classify"]=prov
                row.update(classify="saved",classification_flags=new["interpretation"]["quality_flags"])
            except Exception as exc:
                code,reason=failure_info(exc)
                row.update(classify="failed",code=code,reason=reason,error_type=type(exc).__name__)
                if isinstance(exc,ValidationError):
                    error=exc.errors(include_input=False)
                    row["validation_types"]=sorted({e["type"] for e in error})
                    row["validation_fields"]=sorted({str(e["loc"][0]) for e in error if e["loc"] and e["loc"][0] in {"labels","premise","cycles"}})
                print(f"Text classification failed: {type(exc).__name__} code={code} reason={reason}",flush=True)
                if i==1 or code in {"400","401","403","429"}:
                    stopped=True
        write_atomic(out/"records"/f"{vid}-trial-{t}.json",new)
        write_atomic(out/"run_summary.json",summaries)
    comparisons={vid:compare(v[1],v[2]) for vid,v in results.items() if set(v)=={1,2}}
    write_atomic(out/"repeatability.json",comparisons)
    return 0 if all(r["classify"]=="saved" for r in summaries) and all(
        c["screen"]=="pass_repeatability_only" for c in comparisons.values()) else 1


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--input",type=Path,required=True)
    p.add_argument("--out",type=Path,default=ROOT/"data"/"storytelling_v3_reclassify")
    p.add_argument("--dry-run",action="store_true")
    a=p.parse_args()
    entries=select(read_manifest(ROOT/"pilot_manifest.json"))
    records=verify_records(a.input,entries)
    if a.dry_run:
        print(json.dumps({"source_run":SOURCE_RUN,"verified_records":len(records),"video_calls":0,"text_calls":len(records)},indent=2))
        return 0
    if not os.environ.get("GEMINI_API_KEY"):
        p.error("GEMINI_API_KEY is not set")
    from google import genai
    return reclassify(genai.Client(api_key=os.environ["GEMINI_API_KEY"]),records,a.out)


if __name__=="__main__":
    raise SystemExit(main())
