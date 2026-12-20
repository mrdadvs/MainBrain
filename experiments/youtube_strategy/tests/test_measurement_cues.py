import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from characterize import DEFAULT_MODEL, ROOT, read_manifest
from quantitative import select_quantitative
from measurement import MeasurementError
from measurement_cues import (CueResponse,ClockHookResponse,timecode_ms,normalize_cues,compare,
                              normalize_clock_hook,request_args,run_batch)

def cues(*rows,status="complete_as_provided"):
    return CueResponse.model_validate({"transcript_status":status,"cues":[
        {"start_timecode":s,"end_timecode":e,"text":t} for s,e,t in rows]})

def hook(*rows):
    return ClockHookResponse.model_validate({"events":[{"kind":k,"timecode":t,"evidence":"Shows the invention",
            "basis":"visual","confidence":"medium"} for k,t in rows],
            "title_alignment":"clear","title_alignment_reason":"Shows the central concept",
            "scope_observed":"complete_estimated"})

class CueTests(unittest.TestCase):
    def test_native_clock_parsing(self):
        for inp,n in [("13:19",799000),("01:02:03.12",3723120),("1:02,003",62003),("62.003s",62003)]:
            self.assertEqual(timecode_ms(inp),n)
        for inp in ("1319","1:60","1:60:01","-1s","00:00.0000"):
            with self.assertRaises(MeasurementError):timecode_ms(inp)
    def test_count_and_allocate_cross_boundary(self):
        m=normalize_cues(cues(("00:28","00:32","one two three four"),("00:33",None,"five")),60)
        self.assertEqual(m["returned_text_word_count"],5)
        self.assertEqual(m["in_runtime_word_count"],5)
        self.assertEqual([w["transcript_words_allocated"] for w in m["windows"]],[2,3])
        self.assertEqual(m["quality_screen"],"pass_plausibility_only")
        self.assertIsNone(m["speech_active_wpm"])
    def test_source_out_of_range_preserved_diagnosis(self):
        m=normalize_cues(cues(("00:00",None,"one two"),("02:00",None,"three four five")),60)
        self.assertEqual(m["returned_text_word_count"],5)
        self.assertEqual(m["in_runtime_word_count"],2)
        self.assertEqual(m["outside_runtime_word_count"],3)
        self.assertEqual(m["latest_source_start_ms"],120000)
        self.assertIn("source_cue_out_of_runtime",m["quality_flags"])
        self.assertIsNone(m["full_video_wpm_from_returned_text"])
    def test_end_crosses_runtime(self):
        m=normalize_cues(cues(("00:58","01:01","one two three")),60)
        self.assertEqual(m["outside_runtime_word_count"],3)
        self.assertEqual(m["in_runtime_word_count"],0)
    def test_tail_inflation_blocked(self):
        m=normalize_cues(cues(("00:00",None,"one"),("13:00",None," ".join(["word"]*144))),799)
        self.assertEqual(m["windows"][-1]["transcript_words_allocated"],144)
        self.assertEqual(m["windows"][-1]["density_screen"],"fail")
        self.assertIn("implausible_window_word_density",m["quality_flags"])
        self.assertIsNone(m["full_video_wpm_from_returned_text"])
    def test_partial_not_complete(self):
        m=normalize_cues(cues(("00:00",None,"one"),status="partial"),30)
        self.assertEqual(m["quality_screen"],"fail")
        self.assertIsNone(m["full_video_wpm_from_returned_text"])
    def test_invalid_clock_no_lost_count(self):
        m=normalize_cues(cues(("13xx",None,"one two"),("0:15",None,"three")),30)
        self.assertEqual(m["returned_text_word_count"],3)
        self.assertEqual(m["invalid_clock_word_count"],2)
        self.assertEqual(m["in_runtime_word_count"],1)
        self.assertIn("invalid_source_timecode",m["quality_flags"])
    def test_overlap_or_repeat_not_silently_removed(self):
        m=normalize_cues(cues(("00:01","00:05","one two"),("00:01","00:05","one two")),30)
        self.assertEqual(m["duplicate_cues"],1)
        self.assertEqual(m["overlapping_cues"],1)
        self.assertEqual(m["quality_screen"],"fail")
    def test_out_of_order(self):
        m=normalize_cues(cues(("00:10",None,"one"),("00:05",None,"two")),30)
        self.assertIn("source_cues_out_of_order",m["quality_flags"])
    def test_repeat_requires_clean_and_opening_agreement(self):
        a=normalize_cues(cues(("00:00",None,"one two"),("01:45",None,"three four")),120)
        b=normalize_cues(cues(("00:00",None,"one"),("01:45",None,"two three four")),120)
        self.assertEqual(compare(a,b)["symmetric_total_word_difference_pct_raw"],0)
        self.assertEqual(compare(a,b)["screen"],"fail")
        self.assertEqual(compare(a,a)["screen"],"pass_repeatability_only")
        bad=normalize_cues(cues(("00:00",None,"one two"),status="partial"),120)
        self.assertEqual(compare(bad,bad)["screen"],"fail")
    def test_hook_out_of_scope_quarantined(self):
        m=normalize_clock_hook(hook(("visual_proof","00:21"),("project_goal","00:15"),
                                    ("engineering_challenge","03:00"),("stakes","999")),799)
        self.assertEqual(m["first_event_seconds"]["project_goal"],15)
        self.assertEqual(m["excluded_events"],2)
        self.assertEqual(m["scope_observed"],"partial_estimated")
        self.assertIsNone(m["first_event_seconds"]["engineering_challenge"])
    def test_request_no_imposed_duration_bins(self):
        e=select_quantitative(read_manifest(ROOT/"pilot_manifest.json"),"batch:quantitative-pilot")[0]
        req,_=request_args(e,"transcript",DEFAULT_MODEL)
        p=req["input"][1]["text"]
        self.assertNotIn("13:19",p)
        self.assertNotIn("Window grid",p)
        self.assertEqual(req["input"][0]["processing"]["content_layers"],["transcript"])
        self.assertIs(req["store"],False)
    def test_failed_quality_keeps_derived_artifact_no_transcript(self):
        e=select_quantitative(read_manifest(ROOT/"pilot_manifest.json"),"batch:quantitative-pilot")[:1]
        response=SimpleNamespace(status="completed",output_text=json.dumps({"transcript_status":"complete_as_provided",
          "cues":[{"start_timecode":"99:00","end_timecode":None,"text":"secret test dialogue"}]}))
        client=SimpleNamespace(interactions=SimpleNamespace(create=lambda **kwargs:response))
        with tempfile.TemporaryDirectory() as td:
            out=Path(td)
            self.assertEqual(run_batch(client,e,"transcript",2,DEFAULT_MODEL,out),1)
            for p in out.rglob("*.json"):
                self.assertNotIn("secret test dialogue",p.read_text())
            s=json.loads((out/"run_summary.json").read_text())
            self.assertEqual(s[0]["status"],"saved")
            self.assertEqual(s[0]["quality_screen"],"fail")

if __name__=="__main__": unittest.main()
