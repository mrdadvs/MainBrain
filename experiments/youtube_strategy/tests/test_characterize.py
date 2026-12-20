import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from characterize import read_manifest, analyze, request_args, dest_for, select_entries, preflight, run_batch, ROOT, DEFAULT_MODEL
from schema import Characterization, TimecodedCharacterization, normalize, parse_timecode, format_timecode

SYNTHETIC = {
  "coverage":"complete_estimated", "summary":"synthetic fixture, not an actual video",
  "initial_promise":"test", "hook_assessment":"test", "payoff_assessment":"test",
  "technical_explanation_style":"test", "editing_observations":"test", "audio_observations":"test",
  "narrative_beats":[{"start_timecode":"00:00","end_timecode":"00:05","kind":"hook","description":"test","visual_evidence":"test","audio_evidence":"test","confidence":"low"},
                     {"start_timecode":"00:05","end_timecode":"00:10","kind":"payoff","description":"test","visual_evidence":"test","audio_evidence":"test","confidence":"low"}],
  "notable_events":[{"timecode":"00:03","kind":"promise","description":"test","confidence":"low"}],
  "limitations":["synthetic"]
}

def converted(data=SYNTHETIC, duration=10):
    return normalize(TimecodedCharacterization.model_validate(data), duration)

class Fake:
    def __init__(self, response=SYNTHETIC):
        self.response=response
        self.count=0

    def create(self, **kwargs):
        self.count += 1
        assert kwargs["input"][0]["type"] == "video"
        return SimpleNamespace(output_text=json.dumps(self.response), status="completed", id="mock", usage=None)

class Tests(unittest.TestCase):
    def entry(self, duration=10):
        e=read_manifest(ROOT/"pilot_manifest.json")[0]
        e["duration_seconds"]=duration
        e["duration_source"]="Synthetic fixture"
        return e

    def test_valid_manifest(self):
        entries=read_manifest(ROOT/"pilot_manifest.json")
        self.assertEqual(len(entries),10)
        self.assertEqual(entries[0]["duration_seconds"],799)
        self.assertEqual(entries[1]["duration_seconds"],823)
        self.assertIsNone(entries[2]["duration_seconds"])

    def test_bad_url(self):
        data=read_manifest(ROOT/"pilot_manifest.json")
        data[0]["url"]="https://example.com"
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"m.json"
            p.write_text(json.dumps(data))
            with self.assertRaises(ValueError): read_manifest(p)

    def test_invalid_duration(self):
        for invalid in [0,-1,True,799.5,"799"]:
            with self.subTest(duration=invalid), tempfile.TemporaryDirectory() as d:
                data=read_manifest(ROOT/"pilot_manifest.json")
                data[0]["duration_seconds"]=invalid
                p=Path(d)/"m.json"
                p.write_text(json.dumps(data))
                with self.assertRaises(ValueError): read_manifest(p)

    def test_parse_timecode(self):
        self.assertEqual(parse_timecode("13:19"),799)
        self.assertEqual(parse_timecode("02:05"),125)
        self.assertEqual(format_timecode(799),"13:19")
        self.assertEqual(parse_timecode("100:05"),6005)

    def test_malformed_timecodes(self):
        for value in ["1339", "13:60", "1:19", "00:1", "-01:00", "00:00.5", "13:19 "]:
            with self.subTest(value=value), self.assertRaises(ValueError): parse_timecode(value)

    def test_order_validation(self):
        data=copy.deepcopy(SYNTHETIC)
        data["narrative_beats"][1]["start_timecode"]="00:04"
        with self.assertRaises(ValueError): converted(data)

    def test_original_runtime_regression(self):
        data=copy.deepcopy(SYNTHETIC)
        data["narrative_beats"][-1]["end_timecode"]="22:19"
        with self.assertRaisesRegex(ValueError, "beat_outside_verified_duration"):
            converted(data,799)

    def test_one_second_past_end(self):
        data=copy.deepcopy(SYNTHETIC)
        data["narrative_beats"][-1]["end_timecode"]="13:20"
        with self.assertRaisesRegex(ValueError,"beat_outside_verified_duration"):
            converted(data,799)

    def test_event_outside_duration(self):
        data=copy.deepcopy(SYNTHETIC)
        data["notable_events"][0]["timecode"]="00:11"
        with self.assertRaisesRegex(ValueError,"event_outside_verified_duration"):
            converted(data)

    def test_event_order(self):
        data=copy.deepcopy(SYNTHETIC)
        data["notable_events"].append({**data["notable_events"][0],"timecode":"00:02"})
        with self.assertRaisesRegex(ValueError,"events_out_of_order"):
            converted(data)

    def test_complete_requires_endpoint(self):
        with self.assertRaisesRegex(ValueError,"complete_coverage_missing_endpoint"):
            converted(SYNTHETIC,11)

    def test_complete_requires_contiguous_beats(self):
        data=copy.deepcopy(SYNTHETIC)
        data["narrative_beats"][1]["start_timecode"]="00:06"
        with self.assertRaisesRegex(ValueError,"complete_coverage_has_gap"):
            converted(data)

    def test_partial_can_have_gaps_but_is_still_bounded(self):
        data=copy.deepcopy(SYNTHETIC)
        data["coverage"]="partial"
        data["narrative_beats"][1]["start_timecode"]="00:06"
        normalized=converted(data,799)
        self.assertEqual(normalized.duration_seconds,799)
        self.assertEqual(normalized.narrative_beats[1].start_seconds,6)
        self.assertEqual(normalized.coverage,"partial")
        data["narrative_beats"][1]["end_timecode"]="13:20"
        with self.assertRaises(ValueError): converted(data,799)

    def test_stored_seconds_must_match_timecode(self):
        stored=converted().model_dump()
        stored["narrative_beats"][0]["start_seconds"]=1
        with self.assertRaisesRegex(ValueError, "timecode_seconds_mismatch"):
            Characterization.model_validate(stored)

    def test_mock_run_skip(self):
        fake=Fake()
        client=SimpleNamespace(interactions=fake)
        e=self.entry()
        with tempfile.TemporaryDirectory() as d:
            out=Path(d)
            status,p=analyze(client,e,DEFAULT_MODEL,1.0,"test",out)
            self.assertEqual(status,"saved")
            stored=json.loads(p.read_text())
            self.assertEqual(stored["source"]["video_id"],e["video_id"])
            self.assertEqual(stored["schema_version"],"0.2.0")
            self.assertEqual(stored["characterization"]["duration_seconds"],10)
            self.assertEqual(stored["characterization"]["notable_events"][0]["seconds"],3)
            self.assertEqual(stored["characterization"]["notable_events"][0]["timecode"],"00:03")
            self.assertEqual(stored["provenance"]["timestamp_accuracy"],"unverified_model_estimates")
            self.assertEqual(analyze(client,e,DEFAULT_MODEL,1.0,"test",out)[0],"already_exists")
            self.assertEqual(fake.count,1)

    def test_bad_response_is_not_saved(self):
        response=copy.deepcopy(SYNTHETIC)
        response["narrative_beats"][-1]["end_timecode"]="22:19"
        fake=Fake(response)
        with tempfile.TemporaryDirectory() as d:
            out=Path(d)
            with self.assertRaises(ValueError):
                analyze(SimpleNamespace(interactions=fake),self.entry(799),DEFAULT_MODEL,1.0,"test",out)
            self.assertEqual(list(out.glob("*.json")),[])

    def test_missing_duration_avoids_request(self):
        e=read_manifest(ROOT/"pilot_manifest.json")[2]
        fake=Fake()
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaisesRegex(ValueError,"verified_duration_required"):
                analyze(SimpleNamespace(interactions=fake),e,DEFAULT_MODEL,1.0,"test",Path(d))
            self.assertEqual(fake.count,0)

    def test_batch_preflight(self):
        with tempfile.TemporaryDirectory() as d:
            out=Path(d)/"characterizations"
            result=subprocess.run([sys.executable, str(ROOT/"characterize.py"), "--limit", "3", "--out", str(out)],
                                  capture_output=True, text=True)
            self.assertEqual(result.returncode,2)
            self.assertIn("no requests sent",result.stdout)
            self.assertTrue(all(r["reason"]=="verified_duration_required" for r in json.loads((out.parent/"run_summary.json").read_text())))

    def test_request_has_verified_runtime_audio_default_and_json(self):
        e=read_manifest(ROOT/"pilot_manifest.json")[0]
        args=request_args(e,DEFAULT_MODEL,2.0,"test")
        self.assertEqual(args["input"][0]["processing"],{"type":"static","fps":2.0})
        self.assertIn("13:19 (799 seconds)",args["input"][1]["text"])
        self.assertEqual(args["response_format"]["mime_type"],"application/json")
        self.assertNotIn("duration_estimate_seconds",args["response_format"]["schema"]["properties"])
        self.assertIn("start_timecode",args["response_format"]["schema"]["$defs"]["TimecodedBeat"]["properties"])
        self.assertNotIn("start_seconds",args["response_format"]["schema"]["$defs"]["TimecodedBeat"]["properties"])

    def test_select_single_comparator(self):
        entries=read_manifest(ROOT/"pilot_manifest.json")
        selected=select_entries(entries,"myO8fxhDRW0",1)
        self.assertEqual(len(selected),1)
        self.assertEqual(selected[0]["duration_seconds"],823)
        self.assertIn("13:43 (823 seconds)",request_args(selected[0],DEFAULT_MODEL,1.0,"test")["input"][1]["text"])

    def test_select_reject_unknown_or_batch_conflict(self):
        entries=read_manifest(ROOT/"pilot_manifest.json")
        with self.assertRaises(ValueError): select_entries(entries,"not-in-manifest",1)
        with self.assertRaises(ValueError): select_entries(entries,"myO8fxhDRW0",3)
        self.assertEqual(select_entries(entries,"",1)[0]["video_id"],"FDYqlQKaD1w")

    def test_named_batch_has_six_new_videos(self):
        entries=read_manifest(ROOT/"pilot_manifest.json")
        selected=select_entries(entries,"",1,"batch:mdv-smh-early-01")
        self.assertEqual(len(selected),6)
        self.assertEqual(sum(e["duration_seconds"] for e in selected),5970)
        self.assertEqual(sum(e["creator"]=="MrDadVs" for e in selected),2)
        self.assertEqual(sum(e["creator"]=="Stuff Made Here" for e in selected),4)
        self.assertIsNone(preflight(selected))
        self.assertNotIn("FDYqlQKaD1w",[e["video_id"] for e in selected])
        self.assertNotIn("myO8fxhDRW0",[e["video_id"] for e in selected])

    def test_unknown_batch_or_conflicting_selection(self):
        entries=read_manifest(ROOT/"pilot_manifest.json")
        for selection in ["batch:unknown","batch:","https://example.com"]:
            with self.subTest(selection=selection), self.assertRaises(ValueError):
                select_entries(entries,"",1,selection)
        with self.assertRaises(ValueError):
            select_entries(entries,"FDYqlQKaD1w",1,"batch:mdv-smh-early-01")
        self.assertEqual(select_entries(entries,"",1,"FDYqlQKaD1w")[0]["duration_seconds"],799)

    def test_batch_caps(self):
        e=self.entry(10)
        self.assertEqual(preflight([]),"empty_selection")
        self.assertEqual(preflight([e]*13),"video_count_cap_exceeded")
        self.assertEqual(preflight([self.entry(10801)]),"video_duration_cap_exceeded")

    def synthetic_batch(self):
        entries=[]
        for i in range(3):
            e=self.entry(10)
            e["video_id"]=f"synthetic{i:02d}"
            e["url"]="https://www.youtube.com/watch?v="+e["video_id"]
            entries.append(e)
        return entries

    def test_sequential_batch_preserves_partial_success(self):
        bad=copy.deepcopy(SYNTHETIC)
        bad["narrative_beats"][-1]["end_timecode"]="00:11"
        fake=Fake()
        responses=iter([SYNTHETIC,bad,SYNTHETIC])
        def next_response(**kwargs):
            fake.count+=1
            return SimpleNamespace(output_text=json.dumps(next(responses)),status="completed",id="mock",usage=None)
        fake.create=next_response
        with tempfile.TemporaryDirectory() as d:
            out=Path(d)/"characterizations"
            result=run_batch(SimpleNamespace(interactions=fake),self.synthetic_batch(),DEFAULT_MODEL,1.0,"test",out)
            self.assertEqual(result,1)
            summary=json.loads((out.parent/"run_summary.json").read_text())
            self.assertEqual([r["status"] for r in summary],["saved","failed","saved"])
            self.assertEqual(summary[1]["reason"],"beat_outside_verified_duration")
            self.assertEqual(len(list(out.glob("*.json"))),2)
            self.assertEqual(fake.count,3)

    def test_quota_stop_records_unattempted_entries(self):
        class QuotaError(Exception):
            code=429
        fake=Fake()
        def quota(**kwargs):
            fake.count+=1
            raise QuotaError()
        fake.create=quota
        with tempfile.TemporaryDirectory() as d:
            out=Path(d)/"characterizations"
            result=run_batch(SimpleNamespace(interactions=fake),self.synthetic_batch(),DEFAULT_MODEL,1.0,"test",out)
            self.assertEqual(result,1)
            self.assertEqual(fake.count,1)
            summary=json.loads((out.parent/"run_summary.json").read_text())
            self.assertEqual([r["status"] for r in summary],["failed","skipped","skipped"])
            self.assertEqual(summary[2]["reason"],"authorization_or_quota_stop")

    def test_batch_missing_runtime_no_requests(self):
        entries=self.synthetic_batch()
        entries[1]["duration_seconds"]=None
        entries[1]["duration_source"]=None
        fake=Fake()
        with tempfile.TemporaryDirectory() as d:
            out=Path(d)/"characterizations"
            self.assertEqual(run_batch(SimpleNamespace(interactions=fake),entries,DEFAULT_MODEL,1.0,"test",out),2)
            self.assertEqual(fake.count,0)
            summary=json.loads((out.parent/"run_summary.json").read_text())
            self.assertTrue(all(r["reason"]=="verified_duration_required" for r in summary))

    def test_duration_changes_cache_key(self):
        self.assertNotEqual(dest_for(self.entry(10),DEFAULT_MODEL,1.0,"test",Path(".")),
                            dest_for(self.entry(11),DEFAULT_MODEL,1.0,"test",Path(".")))

if __name__ == "__main__":
    unittest.main()
