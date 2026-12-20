"""Self-contained exploratory report; missing time stays visibly unclassified."""
from html import escape
from collections import defaultdict
from statistics import mean
COLORS=dict(zip("hook problem explanation build test setback iteration payoff personality other unknown".split(), "#eab308 #3b82f6 #8b5cf6 #64748b #06b6d4 #ef4444 #f97316 #22c55e #ec4899 #a3a3a3 #e5e7eb".split()))
def render(summary,path):
    def e(x): return escape(str(x))
    def block(role,pct,tip=""):
        return f'<span title="{e(tip or role)}" style="width:{pct:.6f}%;background:{COLORS[role]}"></span>'
    def intervals(v):
        total=v["source"]["duration_seconds"]*1000
        cursor=0
        result=[]
        for s in (v.get("data") or {}).get("timeline",[]):
            a,b=s["start_ms"],s["end_ms"]
            if a>cursor: result.append((cursor,a,"unknown"))
            result.append((a,b,s["role"]))
            cursor=b
        if cursor<total: result.append((cursor,total,"unknown"))
        return total,result
    def allocation(v,lo=0,hi=1):
        total,segs=intervals(v)
        return {k:sum(max(0,min(b,total*hi)-max(a,total*lo)) for a,b,r in segs if r==k)/(total*(hi-lo))*100 for k in COLORS}
    def bar(parts): return '<div class="bar">'+''.join(parts)+'</div>'
    def mix(vs,lo=0,hi=1):
        rows=[allocation(v,lo,hi) for v in vs]
        return bar(block(k,mean([r[k] for r in rows]),f'{k}: {mean([r[k] for r in rows]):.1f}%') for k in COLORS)
    h=['<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Creator narrative study</title><style>body{font:16px system-ui;color:#172033;background:#f6f8fb;max-width:1100px;margin: auto;padding:28px}section{background:white;border:1px solid #dbe2ea;border-radius:12px;padding:22px;margin:20px 0}h1{font-size:34px}h2{margin-top:0}.bar{display:flex;height:22px;border-radius:4px;overflow:hidden;background:#e5e7eb}.bar span{display:block;height:100%}.legend{display:inline-block;margin:5px 12px 5px 0}.dot{display:inline-block;width:12px;height:12px;margin-right:5px}small{color:#536174}table{border-collapse:collapse;width:100%}td,th{padding:8px;text-align:left;border-bottom:1px solid #ddd}.axis{display:flex;justify-content:space-between;color:#536174;font-size:12px}details{margin:10px 0}a{color:#1755a3}</style><h1>Creator narrative study</h1>']
    h.append(f'<p>Exploratory audio-first estimates · {summary["attempted_video_calls"]} requests attempted · calibration: {e((summary.get("calibration") or {}).get("pass","pending"))}. Not measured retention or verified originality.</p>')
    h.append('<section><h2>Legend</h2>'+''.join(f'<span class="legend"><i class="dot" style="background:{c}"></i>{k}</span>' for k,c in COLORS.items())+'<p>Unknown includes missing intervals. Hover over bars for labels. Creator averages weight each available video equally; missing videos are excluded and counts shown.</p></section>')
    groups=defaultdict(list)
    for v in summary["per_video"]: groups[v["source"]["creator"]].append(v)
    h.append('<section><h2>Creator time allocation</h2>')
    for g,vs in groups.items():
        valid=[v for v in vs if (v.get("data") or {}).get("timeline")]
        h.append(f'<p><b>{e(g)}</b> · {len(valid)}/{len(vs)} timelines</p>')
        if valid:
            h.append(mix(valid))
            h.append('<small>'+ ' · '.join(f'{k}: {mean([allocation(v)[k] for v in valid]):.1f}%' for k in COLORS)+'</small>')
    h.append('</section><section><h2>Progression by runtime decile</h2>')
    for g,vs in groups.items():
        valid=[v for v in vs if (v.get("data") or {}).get("timeline")]
        h.append(f'<h3>{e(g)}</h3>')
        if valid:
            for i in range(10): h.append(f'<small>{i*10}–{(i+1)*10}%</small>'+mix(valid,i/10,(i+1)/10))
    h.append('</section><section><h2>Milestone medians</h2><table><tr><th>Creator</th><th>Valid videos</th><th>Concept</th><th>Preview</th><th>First success</th><th>Primary result</th></tr>')
    for g,m in summary["creator_metrics"].items():
        def cell(k):
            x=m[k]; f=x["median_fraction"]
            return "—" if f is None else f'{100*f:.1f}% (n={x["n"]})'
        h.append('<tr><td>'+e(g)+'</td><td>'+str(m["valid_video_count"])+'</td>'+''.join('<td>'+cell(k)+'</td>' for k in ("concept","preview","first_actual_success","primary_result"))+'</tr>')
    h.append('</table></section>')
    for g,vs in groups.items():
        h.append(f'<section><h2>{e(g)} · individual videos</h2>')
        for v in vs:
            src=v["source"]; d=v.get("data") or {}; total,segs=intervals(v)
            h.append(f'<h3><a href="{e(src["url"])}">{e(src["title"])}</a></h3><small>{e(v["status"])} · {total/60000:.1f} min · flags: {e(d.get("quality_flags",[])+d.get("timeline_flags",[]))}</small>')
            h.append(bar(block(k,100*(b-a)/total,f'{a/1000:.0f}–{b/1000:.0f}s: {k}') for a,b,k in segs))
            h.append('<div class="axis"><span>0%</span><span>25%</span><span>50%</span><span>75%</span><span>100%</span></div>')
            if d:
                h.append('<details><summary>Story evidence and idea dimensions</summary>')
                for k in ("premise","viewer_question","unexpected_combination","relatability","demonstrability","replicability","originality_evidence","opening","progression","ending","resolution"):
                    h.append(f'<p><b>{e(k.replace("_"," "))}:</b> {e(d.get(k,""))}</p>')
                for m in d.get("markers",[]): h.append(f'<p><small>{m["start_ms"]/1000:.0f}s · {e(m["kind"])} · {e(m["basis"])}</small> {e(m["evidence"])}</p>')
                h.append('</details>')
        h.append('</section>')
    h.append('<section><h2>Interpretation and next steps</h2><p>Compare early problem/explanation allocation against test and payoff timing. Review outliers against actual playback before changing editing strategy. Repeatability is not accuracy; no causal claims about views. Shot cuts require separate analysis.</p><ul>'+''.join('<li>'+e(x)+'</li>' for x in summary["limitations"])+'</ul></section></html>')
    path.write_text("".join(h),encoding="utf-8")
