import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch
from overnight_study import *

def marker(kind,t,subject="test",basis="both"):
    return Marker(kind=kind,timestamp=t,subject=subject,evidence=subject,basis=basis)
def fake(markers):
    return Study(scope="complete_estimated",premise="",viewer_question="",
                 unexpected_combination="",relatability="",demonstrability="",replicability="",
                 originality_evidence="",opening="",progression="",ending="",resolution="uncertain",markers=markers)
def results(entry):
    vid=entry["video_id"]
    markers=[marker("concept","00:56","chalk robot")]
    if vid=="csOMw_kf1Wo": markers+=[marker("intermediate_success","02:40","caught fish")]
    if vid=="myO8fxhDRW0": markers+=[marker("intermediate_success","09:03","basketball intercepted")]
    return fake(markers)

class StudyTests(unittest.TestCase):
    def test_manifest_and_request(self):
        entries=get_manifest()
        self.assertEqual(len(entries),20)
        for e in entries:
            req=make_request(e)
            self.assertFalse(req["store"])
            self.assertEqual(req["input"][0]["processing"],{"type":"static","fps":1.0})
            self.assertNotIn("9:03",req["input"][1]["text"])
    def test_calibration_and_bounds(self):
        e=get_manifest()
        records={(x["video_id"],t):normalize(results(x),x) for x in e if x["video_id"] in ANCHORS for t in (1,2)}
        self.assertTrue(calibration(records)["pass"])
        records[("csOMw_kf1Wo",1)]["markers"][1]["kind"]="primary_success"
        self.assertFalse(calibration(records)["pass"])
        self.assertIn("invalid_marker_timestamp",normalize(fake([marker("concept","99:00")]),e[0])["quality_flags"])
    @patch("overnight_study.invoke")
    def test_complete_queue(self,invoke_mock):
        entries={e["url"]:e for e in get_manifest()}
        invoke_mock.side_effect=lambda c,req,m:(results(entries[req["input"][0]["uri"]]),{})
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)
            self.assertEqual(run(object(),p),0)
            self.assertEqual(invoke_mock.call_count,23)
            self.assertTrue(json.loads((p/"study_summary.json").read_text())["calibration"]["pass"])
    @patch("overnight_study.invoke")
    def test_gate_flags_but_allows_expansion(self,invoke_mock):
        invoke_mock.return_value=(fake([marker("concept","00:56","chalk robot")]),{})
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)
            self.assertEqual(run(object(),p),1)
            self.assertEqual(invoke_mock.call_count,23)
            self.assertEqual(sum(r["status"]=="skipped" for r in json.loads((p/"run_summary.json").read_text())),0)
            self.assertFalse(json.loads((p/"study_summary.json").read_text())["calibration"]["pass"])
    @patch("overnight_study.invoke")
    def test_quota_stops_first(self,invoke_mock):
        class Quota(Exception): code=429
        invoke_mock.side_effect=Quota()
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)
            self.assertEqual(run(object(),p),1)
            self.assertEqual(invoke_mock.call_count,1)
