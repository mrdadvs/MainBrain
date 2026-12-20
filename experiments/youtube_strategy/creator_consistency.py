"""Offline descriptive comparisons of saved narrative timelines."""
import json,sys
from pathlib import Path
from collections import defaultdict
from statistics import mean,median,pstdev
from html import escape
from itertools import combinations

ROLES="hook problem explanation build test setback iteration payoff personality other unknown".split()
def metrics(v):
    d=v.get("data") or {}; total=v["source"]["duration_seconds"]*1000
    segs=d.get("timeline",[])
    if not segs: return None
    vals={k:0.0 for k in ROLES}; cursor=0; seq=[]; starts={}; events=[]
    for s in sorted(segs,key=lambda x:x["start_ms"]):
        a=max(cursor,min(total,s["start_ms"])); b=min(total,s["end_ms"])
        if b<=a: continue
        vals["unknown"]+=100*(a-cursor)/total
        k=s["role"] if s["role"] in ROLES else "unknown"
        vals[k]+=100*(b-a)/total
        starts.setdefault("first "+k,100*a/total)
        if not seq or seq[-1]!=k: seq.append(k)
        if k in ("test","payoff"): events.append(a)
        cursor=b
    vals["unknown"]+=100*(total-cursor)/total
    vals.update(starts)
    vals["role transitions per minute"]=max(0,len(seq)-1)/(total/60000)
    vals["test/payoff events per minute"]=len(events)/(total/60000)
    vals["longest gap between test/payoff starts (s)"]=max(b-a for a,b in zip([0]+events,events+[total]))/1000
    for k in ("concept","preview","first_actual_success","primary_result"):
        times=[m["start_ms"] for m in d.get("markers",[]) if m["kind"]==k]
        if times: vals["milestone "+k]=100*min(times)/total
    return vals,seq
def main():
    src=Path(sys.argv[1]); out=Path(sys.argv[2]); out.mkdir(parents=True,exist_ok=True)
    summary=json.loads(src.read_text()); groups=defaultdict(list); coverage=defaultdict(lambda:[0,0]); excluded=[]
    for v in summary["per_video"]:
        g=v["source"]["creator"]; coverage[g][1]+=1
        m=metrics(v)
        if m and m[0]["unknown"]<=10:
            groups[g].append((v,m[0],m[1])); coverage[g][0]+=1
        else: excluded.append(v["source"]["title"])
    keys=sorted({k for rows in groups.values() for _,m,_ in rows for k in m})
    stats={}
    for g,rows in groups.items():
        stats[g]={}
        for k in keys:
            x=[m[k] for _,m,_ in rows if k in m]
            if x: stats[g][k]=dict(n=len(x),median=median(x),mean=mean(x),sd=pstdev(x),minimum=min(x),maximum=max(x))
    diffs=[]
    base=stats.get("MrDadVs",{})
    for g,st in stats.items():
        if g=="MrDadVs": continue
        for k in ROLES[:-1]:
            if k in base and k in st:
                diffs.append(dict(creator=g,metric=k,delta_pp=base[k]["median"]-st[k]["median"]))
    diffs.sort(key=lambda x:abs(x["delta_pp"]),reverse=True)
    result=dict(coverage=dict(coverage),excluded=excluded,stats=stats,differences=diffs,calibration=summary.get("calibration"),audio_metrics="Not measured")
    (out/"consistency.json").write_text(json.dumps(result,indent=2))
    lines=["# Creator consistency report","", "Exploratory estimates, not measured retention. Excludes timelines with >10% unknown coverage. Population SD is descriptive; small samples. Missing milestones are not zero.","", "## Coverage"]
    for g,(n,t) in coverage.items(): lines.append(f"- {g}: {n}/{t}")
    lines+=["","## Biggest median time-allocation differences (MrDadVs minus comparator)"]
    for x in diffs[:15]: lines.append(f"- {x['creator']}: {x['metric']} {x['delta_pp']:+.1f} percentage points")
    for g,st in stats.items():
        lines+=["",f"## {g}","| Metric | n | Median | SD | Range |","|---|---:|---:|---:|---:|"]
        for k,x in st.items(): lines.append(f"| {k} | {x['n']} | {x['median']:.1f} | {x['sd']:.1f} | {x['minimum']:.1f}–{x['maximum']:.1f} |")
        lines+=["","Role sequences:"]
        for v,m,seq in groups[g]: lines.append("- "+v["source"]["title"]+": "+" → ".join(seq))
    lines+=["","Audio WPM and pauses: not measured. Excluded: "+", ".join(excluded)]
    report="\n".join(lines)
    (out/"consistency.md").write_text(report)
    (out/"consistency.html").write_text("<!doctype html><meta charset=utf-8><title>Creator consistency</title><style>body{font:16px system-ui;max-width:1100px;margin:30px auto;padding:20px}pre{white-space:pre-wrap}</style><h1>Creator consistency</h1><pre>"+escape(report)+"</pre>")
    print(report)
if __name__=="__main__": main()
