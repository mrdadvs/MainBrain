"""Deterministic word counts for user-supplied, non-rolling SRTs; never stores transcript text."""
import argparse
import html
import json
import re
from pathlib import Path
from quantitative_schema import WINDOW_SECONDS, window_grid

TIMESTAMP = r"(\d{2,}:\d{2}:\d{2}[,.]\d{3})"
TIMING = re.compile(rf"^{TIMESTAMP}\s+-->\s+{TIMESTAMP}(?:\s+.*)?$")
WORD = re.compile(r"\b[\w]+(?:['’\-][\w]+)*\b", re.UNICODE)

def timestamp_ms(value):
    hours,minutes,seconds=value.replace(",",".").split(":")
    whole,ms=seconds.split(".")
    if int(minutes)>59 or int(whole)>59:
        raise ValueError("Invalid SRT clock")
    return ((int(hours)*60+int(minutes))*60+int(whole))*1000+int(ms)

def count_words(text):
    plain=html.unescape(re.sub(r"<[^>]*>"," ",text))
    plain=re.sub(r"\[[^\]]*\]"," ",plain)
    return len(WORD.findall(plain))

def read_cues(text):
    cues=[]
    previous_end=0
    for block in re.split(r"\n\s*\n",text.replace("\r\n","\n").replace("\r","\n").strip()):
        if not block.strip(): continue
        lines=block.splitlines()
        timing_index=1 if lines[0].strip().isdigit() else 0
        match=TIMING.fullmatch(lines[timing_index].strip()) if timing_index<len(lines) else None
        if not match:
            raise ValueError("Invalid SRT cue timing")
        start,end=(timestamp_ms(value) for value in match.groups())
        if end<=start or start<previous_end:
            raise ValueError("Overlapping, rolling, or non-positive SRT cues are not supported")
        cues.append((start,end,count_words(" ".join(lines[timing_index+1:]))))
        previous_end=end
    if not cues:
        raise ValueError("No SRT cues found")
    return cues

def caption_metrics(text,duration_seconds):
    grid=window_grid(duration_seconds)
    cues=read_cues(text.lstrip("\ufeff"))
    if cues[-1][1] > duration_seconds*1000:
        raise ValueError("Caption cue extends beyond supplied playback duration")
    counts=[0]*len(grid)
    for start,end,count in cues:
        # Without actual word times, assign each word a uniformly spaced midpoint.
        # Integer arithmetic keeps the allocation reproducible and total count exact.
        for i in range(count):
            position=start+((2*i+1)*(end-start))//(2*count)
            counts[position//(WINDOW_SECONDS*1000)]+=1
    total=sum(counts)
    return {
        "method":"deterministic_count_of_supplied_srt_text",
        "runtime_seconds":duration_seconds,"caption_text_word_count":total,
        "words_per_full_video_minute_from_caption_text":round(total*60/duration_seconds,2),
        "caption_cue_coverage_seconds":round(sum(end-start for start,end,_ in cues)/1000,3),
        "window_allocation":"estimated_word_midpoints_uniformly_distributed_within_cues",
        "limitations":[
            "Requires non-overlapping, non-rolling captions matching the published video.",
            "Word count is exact for the parsed caption text under this tokenizer, not necessarily all spoken words.",
            "Caption cue duration is not measured speaking time; no words-per-speaking-minute is asserted.",
            "No raw captions are emitted; bracketed sound labels and markup are excluded.",
        ],
        "windows":[{"index":i,"start_seconds":start,"end_seconds":end,"caption_word_count_allocated":counts[i],
                    "words_per_video_minute_from_caption_allocation":round(counts[i]*60/(end-start),2)}
                   for i,(start,end) in enumerate(grid)],
    }

def main():
    p=argparse.ArgumentParser()
    p.add_argument("srt",type=Path,help="User-supplied SRT, matching the published edit")
    p.add_argument("--duration-seconds",required=True,type=int)
    args=p.parse_args()
    print(json.dumps(caption_metrics(args.srt.read_text(encoding="utf-8-sig"),args.duration_seconds),indent=2))

if __name__=="__main__":
    main()
