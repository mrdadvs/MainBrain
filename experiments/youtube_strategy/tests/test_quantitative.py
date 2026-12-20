import copy
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from characterize import ROOT, DEFAULT_MODEL, read_manifest
from quantitative import (select_quantitative, request_args, full_prompt, path_for, analyze, run_batch, PILOT_IDS)
from quantitative_schema import (AudioResponse, VisualResponse, normalize_quantitative, window_grid,
                                 QuantitativeValidationError)
from caption_metrics import caption_metrics

AUDIO={
    "word_count_basis":"transcript_and_audio",
    "windows":[
        {"index":0,"confidence":"medium","word_count_estimate":60,"speech_seconds_estimate":20,
         "music_without_speech_seconds_estimate":5,"quiet_seconds_estimate":2},
        {"index":1,"confidence":"high","word_count_estimate":10,"speech_seconds_estimate":5,
         "music_without_speech_seconds_estimate":0,"quiet_seconds_estimate":0},
    ],
    "limitations":["synthetic fixture"]
}
VISUAL={
    "windows":[
        {"index":0,"confidence":"medium","presenter_to_camera_seconds_estimate":6,
         "hands_on_build_seconds_estimate":7,"prototype_demo_seconds_estimate":10,
         "technical_visual_seconds_estimate":3,"graphics_text_seconds_estimate":2,
         "successful_demo_seconds_estimate":4,"sampled_visual_changes_estimate":8},
        {"index":1,"confidence":"high","presenter_to_camera_seconds_estimate":0,
         "hands_on_build_seconds_estimate":0,"prototype_demo_seconds_estimate":4,
         "technical_visual_seconds_estimate":0,"graphics_text_seconds_estimate":0,
         "successful_demo_seconds_estimate":2,"sampled_visual_changes_estimate":2},
    ],
    "limitations":["synthetic fixture"]
}

def audio(data=AUDIO,duration=35):
    return normalize_quantitative("audio",AudioResponse.model_validate(data),duration)

def visual(data=VISUAL,duration=35):
    return normalize_quantitative("visual",VisualResponse.model_validate(data),duration)

class Fake:
    def __init__(self,responses):
        self.responses=iter(responses)
        self.count=0
    def create(self,**kwargs):
        self.count+=1
        item=next(self.responses)
        if isinstance(item,Exception): raise item
        return SimpleNamespace(output_text=json.dumps(item),status="completed",id="mock",usage=None)

class Tests(unittest.TestCase):
    def entry(self):
        e=read_manifest(ROOT/"pilot_manifest.json")[0]
        e["duration_seconds"]=35
        e["duration_source"]="Synthetic fixture"
        return e

    def test_exact_window_grid(self):
        self.assertEqual(window_grid(799)[-1],(780,799))
        self.assertEqual(window_grid(823)[-1],(810,823))
        self.assertEqual(window_grid(30),[(0,30)])

    def test_manifest_selections(self):
        manifest=read_manifest(ROOT/"pilot_manifest.json")
        self.assertEqual(tuple(e["video_id"] for e in select_quantitative(manifest,"batch:quantitative-pilot")),PILOT_IDS)
        self.assertEqual(len(select_quantitative(manifest,"batch:quantitative-expansion")),6)
        self.assertEqual(len(select_quantitative(manifest,"batch:quantitative-study01")),8)
        for invalid in ["","https://bad.example","batch:unknown"]:
            with self.assertRaises(ValueError): select_quantitative(manifest,invalid)

    def test_request_layers_independent(self):
        e=self.entry()
        a=request_args(e,"audio",DEFAULT_MODEL)
        v=request_args(e,"visual",DEFAULT_MODEL)
        self.assertEqual(a["input"][0]["processing"],{"type":"static","content_layers":["audio","transcript"]})
        self.assertEqual(v["input"][0]["processing"],{"type":"static","content_layers":["frames"],"fps":1.0})
        self.assertIn("1: 00:30–00:35 (5s)",full_prompt(e,"audio"))
        self.assertNotIn("fps",a["input"][0]["processing"])

    def test_audio_rate_definitions(self):
        r=audio()
        self.assertEqual(r["summary"]["word_count_estimate"],70)
        self.assertEqual(r["summary"]["words_per_full_video_minute_estimate"],120)
        self.assertEqual(r["summary"]["words_per_speaking_minute_estimate"],168)
        self.assertEqual(r["summary"]["speech_pct_of_observed_time_estimate"],71.43)
        self.assertEqual(r["windows"][0]["other_sound_seconds_estimate"],3)
        self.assertEqual(r["windows"][1]["words_per_video_minute_estimate"],120)

    def test_visual_percent_partition(self):
        r=visual()
        percentages=r["summary"]["visual_pct_of_observed_time_estimate"]
        self.assertAlmostEqual(sum(percentages.values()),100,places=1)
        self.assertEqual(r["summary"]["prototype_demo_seconds_estimate"],14)
        self.assertEqual(r["summary"]["successful_demo_seconds_estimate"],6)
        self.assertEqual(r["summary"]["other_visual_seconds_estimate"],3)
        self.assertEqual(r["windows"][1]["window_seconds"],5)

    def test_partial_missing_window_no_extrapolation(self):
        data=copy.deepcopy(AUDIO)
        data["windows"].pop()
        r=audio(data)
        self.assertEqual(r["summary"]["coverage"],"partial_estimated")
        self.assertEqual(r["summary"]["coverage_pct"],85.71)
        self.assertIsNone(r["summary"]["words_per_full_video_minute_estimate"])
        self.assertEqual(r["summary"]["words_per_observed_video_minute_estimate"],120)
        self.assertIsNone(r["windows"][1]["word_count_estimate"])

    def test_reordered_indices_sorted(self):
        data=copy.deepcopy(AUDIO)
        data["windows"].reverse()
        self.assertEqual(audio(data)["windows"],audio()["windows"])

    def test_duplicate_or_out_of_range(self):
        for index in [0,2]:
            data=copy.deepcopy(AUDIO)
            data["windows"][1]["index"]=index
            with self.assertRaisesRegex(ValueError,"duplicate_or_out_of_range"): audio(data)

    def test_audio_overflow_and_zero_speech(self):
        for key,value,reason in [
            ("music_without_speech_seconds_estimate",20,"partition"),
            ("speech_seconds_estimate",0,"zero_speech"),
        ]:
            data=copy.deepcopy(AUDIO)
            data["windows"][0][key]=value
            with self.assertRaisesRegex(ValueError,reason): audio(data)

    def test_visual_constraints(self):
        for key,value,reason in [
            ("presenter_to_camera_seconds_estimate",30,"partition"),
            ("successful_demo_seconds_estimate",11,"successful_demo"),
            ("sampled_visual_changes_estimate",30,"visual_changes"),
        ]:
            data=copy.deepcopy(VISUAL)
            data["windows"][0][key]=value
            with self.assertRaisesRegex(ValueError,reason): visual(data)

    def test_no_observations_fail(self):
        data=copy.deepcopy(AUDIO)
        data["windows"]=[]
        with self.assertRaisesRegex(ValueError,"no_observed_windows"): audio(data)

    def test_unavailable_cannot_have_values(self):
        data=copy.deepcopy(AUDIO)
        data["windows"][0]["confidence"]="unavailable"
        with self.assertRaisesRegex(ValueError,"unavailable_window_has_values"): audio(data)

    def test_missing_numeric_value_fails(self):
        data=copy.deepcopy(AUDIO)
        data["windows"][0]["word_count_estimate"]=None
        with self.assertRaisesRegex(ValueError,"observed_window_missing_values"): audio(data)

    def test_high_wpm_flag(self):
        data=copy.deepcopy(AUDIO)
        data["windows"][0]["word_count_estimate"]=125
        self.assertIn("one_or_more_windows_above_350_estimated_spoken_wpm_spot_check",audio(data)["warnings"])

    def test_cache_validation_and_profile_separation(self):
        fake=Fake([AUDIO,VISUAL])
        client=SimpleNamespace(interactions=fake)
        with tempfile.TemporaryDirectory() as d:
            out=Path(d)
            e=self.entry()
            a=analyze(client,e,"audio",DEFAULT_MODEL,out)[1]
            v=analyze(client,e,"visual",DEFAULT_MODEL,out)[1]
            self.assertNotEqual(a,v)
            self.assertEqual(analyze(client,e,"audio",DEFAULT_MODEL,out)[0],"already_exists")
            self.assertEqual(fake.count,2)
            saved=json.loads(a.read_text())
            self.assertEqual(saved["provenance"]["metric_basis"],"model_estimates_with_deterministic_aggregation_not_direct_measurements")
            saved["analysis"]["summary"]["word_count_estimate"]=0
            a.write_text(json.dumps(saved))
            with self.assertRaisesRegex(ValueError,"cached_analysis_mismatch"): analyze(client,e,"audio",DEFAULT_MODEL,out)

    def test_batch_keeps_valid_profile_when_other_fails(self):
        bad=copy.deepcopy(VISUAL)
        bad["windows"][0]["successful_demo_seconds_estimate"]=999
        fake=Fake([AUDIO,bad])
        with tempfile.TemporaryDirectory() as d:
            out=Path(d)
            self.assertEqual(run_batch(SimpleNamespace(interactions=fake),[self.entry()],["audio","visual"],DEFAULT_MODEL,out),1)
            summary=json.loads((out/"run_summary.json").read_text())
            self.assertEqual([r["status"] for r in summary],["saved","failed"])
            self.assertEqual(len(list((out/"audio").glob("*.json"))),1)
            self.assertEqual(summary[1]["reason"],"successful_demo_exceeds_all_demos")

    def test_quota_stops_remaining_profiles(self):
        class Quota(Exception): code=429
        fake=Fake([Quota()])
        with tempfile.TemporaryDirectory() as d:
            out=Path(d)
            self.assertEqual(run_batch(SimpleNamespace(interactions=fake),[self.entry()],["audio","visual"],DEFAULT_MODEL,out),1)
            summary=json.loads((out/"run_summary.json").read_text())
            self.assertEqual([r["status"] for r in summary],["failed","skipped"])
            self.assertEqual(fake.count,1)

    def test_missing_duration_preflight(self):
        e=read_manifest(ROOT/"pilot_manifest.json")[2]
        fake=Fake([])
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(run_batch(SimpleNamespace(interactions=fake),[e],["audio","visual"],DEFAULT_MODEL,Path(d)),2)
            self.assertEqual(fake.count,0)

    def test_exact_caption_count_and_estimated_bins(self):
        srt="1\n00:00:28,000 --> 00:00:32,000\nOne two three four\n\n2\n00:00:33,000 --> 00:00:35,000\n[Music] <i>It's time.</i>\n"
        r=caption_metrics(srt,35)
        self.assertEqual(r["caption_text_word_count"],6)
        self.assertEqual([w["caption_word_count_allocated"] for w in r["windows"]],[2,4])
        self.assertEqual(r["caption_cue_coverage_seconds"],6)
        self.assertNotIn("words_per_speaking_minute",r)

    def test_overlapping_srt_rejected(self):
        srt="1\n00:00:01,000 --> 00:00:03,000\nOne\n\n2\n00:00:02,000 --> 00:00:04,000\nTwo"
        with self.assertRaisesRegex(ValueError,"Overlapping"): caption_metrics(srt,10)

if __name__=="__main__":
    unittest.main()
