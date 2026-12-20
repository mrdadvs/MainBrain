import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from measurement import (TranscriptResponse,HookResponse,normalize_transcript,normalize_hook,repeat_comparison,
                         build_request,queue_for,source_seconds,run_batch,MeasurementError)
from characterize import ROOT,DEFAULT_MODEL,read_manifest
from quantitative import select_quantitative
from local_media_metrics import audio_frame_metrics,FRAME_BYTES

def transcript(*rows):
    return TranscriptResponse.model_validate({"windows":[{"index":i,"status":s,"text":t} for i,s,t in rows]})
def hook(*events):
    return HookResponse.model_validate({"events":[{"kind":k,"second":s,"evidence":"Shows the prototype",
                                       "basis":"visual","confidence":"medium"} for k,s in events],
                                       "title_alignment":"clear","title_alignment_reason":"Shows the promised project",
                                       "scope_observed":"complete_estimated"})

class MeasurementTests(unittest.TestCase):
    def test_count_and_final_bin(self):
        a=normalize_transcript(transcript((0,"speech","I've built a robot."),(1,"speech","Yes!")),35)
        self.assertEqual(a["transcript_word_count"],5)
        self.assertEqual(a["coverage_pct"],100)
        self.assertEqual(a["windows"][1]["words_per_video_minute"],12)
        self.assertIsNone(a["speech_wpm"])
        self.assertNotIn("robot",json.dumps(a))
    def test_missing_not_zero(self):
        a=normalize_transcript(transcript((0,"speech","One two")),35)
        self.assertIsNone(a["windows"][1]["transcript_word_count"])
        self.assertIsNone(a["full_video_wpm"])
        self.assertIsNone(a["first_90s_wpm"])
    def test_no_speech_legitimate_zero(self):
        a=normalize_transcript(transcript((0,"no_speech","")),5)
        self.assertEqual(a["transcript_word_count"],0)
        self.assertEqual(a["full_video_wpm"],0)
    def test_duplicate_window(self):
        with self.assertRaisesRegex(MeasurementError,"duplicate_or_out_of_range"):
            normalize_transcript(transcript((0,"speech","foo"),(0,"speech","bar")),60)
    def test_duplicate_text(self):
        t="one two three four five six seven eight"
        with self.assertRaisesRegex(MeasurementError,"duplicate_long"):
            normalize_transcript(transcript((0,"speech",t),(1,"speech",t)),60)
    def test_unavailable_text_rejected(self):
        with self.assertRaisesRegex(MeasurementError,"non_speech"):
            normalize_transcript(transcript((0,"unavailable","foo")),30)
    def test_empty_speech_rejected(self):
        with self.assertRaisesRegex(MeasurementError,"speech_window_missing"):
            normalize_transcript(transcript((0,"speech","[music]")),30)
    def test_repeat_check(self):
        a=normalize_transcript(transcript((0,"speech","one two three")),30)
        b=normalize_transcript(transcript((0,"speech","one two three four")),30)
        r=repeat_comparison(a,b)
        self.assertEqual(r["symmetric_total_difference_pct"],28.57)
        self.assertEqual(r["repeatability_screen"],"fail_or_incomplete")
        self.assertEqual(repeat_comparison(a,a)["repeatability_screen"],"pass")
    def test_hook_validation(self):
        h=normalize_hook(hook(("visual_proof",20),("project_goal",3),("open_question",59)),200)
        self.assertEqual(h["first_event_seconds"]["project_goal"],3)
        self.assertEqual(h["open_question_events_first_minute"],1)
        self.assertIsNone(h["first_event_seconds"]["motivation"])
        with self.assertRaisesRegex(MeasurementError,"outside_scope"):
            normalize_hook(hook(("visual_proof",180)),300)
    def test_request_and_budget(self):
        e=select_quantitative(read_manifest(ROOT/"pilot_manifest.json"),"batch:quantitative-pilot")
        self.assertEqual(len(queue_for(e,"both",2)),6)
        self.assertEqual(source_seconds(queue_for(e,"both",2)),3604)
        t,_=build_request(e[0],"transcript",DEFAULT_MODEL)
        self.assertEqual(t["input"][0]["processing"]["content_layers"],["transcript"])
        self.assertIs(t["store"],False)
        h,_=build_request(e[0],"hook",DEFAULT_MODEL)
        self.assertEqual(h["input"][0]["processing"]["end_offset"],"180s")
    def test_privacy_batch_artifacts(self):
        e=select_quantitative(read_manifest(ROOT/"pilot_manifest.json"),"batch:quantitative-pilot")[:1]
        windows=[{"index":i,"status":"no_speech","text":""} for i in range(27)]
        windows[0]={"index":0,"status":"speech","text":"secret synthetic test sentence"}
        response=SimpleNamespace(status="completed",output_text=json.dumps({"windows":windows}))
        client=SimpleNamespace(interactions=SimpleNamespace(create=lambda **kw:response))
        with tempfile.TemporaryDirectory() as td:
            out=Path(td)
            self.assertEqual(run_batch(client,e,"transcript",2,DEFAULT_MODEL,out),0)
            for f in out.rglob("*.json"):
                self.assertNotIn("secret synthetic test sentence",f.read_text())
            self.assertEqual(json.loads((out/"repeatability.json").read_text())[e[0]["video_id"]]["repeatability_screen"],"pass")
    def test_vad_frame_aggregation(self):
        vad=SimpleNamespace(is_speech=lambda b,s:b[0]==1)
        result=audio_frame_metrics([b"\x01"*FRAME_BYTES,b"\x00"*FRAME_BYTES,b"\x00\x00"],vad)
        self.assertEqual(result["speech_detected_seconds"],0.03)
        self.assertEqual(result["classified_seconds"],0.06)
        self.assertEqual(result["speech_detected_pct"],50)
        self.assertEqual(result["trailing_unclassified_seconds"],1/16000)

if __name__=="__main__":
    unittest.main()
