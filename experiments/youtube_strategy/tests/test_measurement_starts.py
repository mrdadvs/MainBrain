import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from pydantic import ValidationError
from characterize import DEFAULT_MODEL, ROOT, read_manifest
from measurement_cues import (StartCueResponse,normalize_start_cues,request_args,
                              select_measurement_entries,run_batch,compare,RETEST_IDS)
from measurement import queue_for,source_seconds

def starts(*rows,status="complete_as_provided"):
    return StartCueResponse.model_validate({"transcript_status":status,"cues":[
            {"start_timecode":s,"text":t} for s,t in rows]})

class StartCueTests(unittest.TestCase):
    def test_end_time_forbidden(self):
        with self.assertRaises(ValidationError):
            StartCueResponse.model_validate({"transcript_status":"complete_as_provided","cues":[
                {"start_timecode":"00:01","end_timecode":"00:02","text":"one"}]})
    def test_allocates_to_start_bin(self):
        m=normalize_start_cues(starts(("00:29","one two three"),("00:30","four")),60)
        self.assertEqual([x["transcript_words_allocated"] for x in m["windows"]],[3,1])
        self.assertEqual(m["source_cues_with_end_used"],0)
        self.assertEqual(m["source_cues_start_only_used"],2)
        self.assertEqual(m["quality_screen"],"pass_plausibility_only")
        self.assertIn("no ends inferred",m["timing_basis"])
    def test_bad_start_still_rejected(self):
        m=normalize_start_cues(starts(("01:01","one"),("00:10","two"),("n/a","three")),60)
        self.assertEqual(m["quality_screen"],"fail")
        self.assertIn("source_cue_out_of_runtime",m["quality_flags"])
        self.assertIn("source_cues_out_of_order",m["quality_flags"])
        self.assertIn("invalid_source_timecode",m["quality_flags"])
        self.assertIsNone(m["full_video_wpm_from_returned_text"])
    def test_high_density_still_rejected(self):
        r=normalize_start_cues(starts(("00:59"," ".join(["word"]*20))),60+1)
        self.assertEqual(r["quality_screen"],"pass_plausibility_only")
        r=normalize_start_cues(starts(("01:00"," ".join(["word"]*20))),60+1)
        self.assertIn("implausible_window_word_density",r["quality_flags"])
    def test_exact_retest_queue(self):
        entries=select_measurement_entries(read_manifest(ROOT/"pilot_manifest.json"),"batch:cue-retest")
        self.assertEqual(tuple(e["video_id"] for e in entries),RETEST_IDS)
        q=queue_for(entries,"transcript",2)
        self.assertEqual(len(q),6)
        self.assertEqual(source_seconds(q),6138)
    def test_distinct_start_only_schema(self):
        e=select_measurement_entries(read_manifest(ROOT/"pilot_manifest.json"),"batch:cue-retest")[0]
        r,schema=request_args(e,"transcript",DEFAULT_MODEL,True)
        self.assertIs(schema,StartCueResponse)
        self.assertNotIn("end_timecode",r["response_format"]["schema"]["$defs"]["SourceStartCue"]["properties"])
        self.assertNotIn("21:19",r["input"][1]["text"])
        self.assertFalse(r["store"])
    def test_mock_batch_start_only_provenance_and_privacy(self):
        e=select_measurement_entries(read_manifest(ROOT/"pilot_manifest.json"),"batch:cue-retest")[:1]
        response=SimpleNamespace(status="completed",output_text=json.dumps({
          "transcript_status":"complete_as_provided","cues":[{"start_timecode":"00:01","text":"secret synthetic speech"}]}))
        client=SimpleNamespace(interactions=SimpleNamespace(create=lambda **kw:response))
        with tempfile.TemporaryDirectory() as td:
            out=Path(td)
            self.assertEqual(run_batch(client,e,"transcript",2,DEFAULT_MODEL,out,True),0)
            for f in out.rglob("*.json"):
                self.assertNotIn("secret synthetic speech",f.read_text())
            a=json.loads((out/"transcript"/f"{RETEST_IDS[0]}-trial-1.json").read_text())
            self.assertEqual(a["schema_version"],"measurement-0.2.1")
            self.assertEqual(a["provenance"]["cue_timing_mode"],"start_only")
            self.assertEqual(a["metrics"]["source_cues_with_end_used"],0)
            self.assertEqual(json.loads((out/"repeatability.json").read_text())[RETEST_IDS[0]]["screen"],"pass_repeatability_only")

if __name__=="__main__": unittest.main()
