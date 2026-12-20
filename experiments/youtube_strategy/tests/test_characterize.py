import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from characterize import read_manifest, analyze, request_args, ROOT, DEFAULT_MODEL
from schema import Characterization

SYNTHETIC = {
  "duration_estimate_seconds": 10, "coverage":"complete_estimated", "summary":"synthetic fixture, not an actual video",
  "initial_promise":"test", "hook_assessment":"test", "payoff_assessment":"test",
  "technical_explanation_style":"test", "editing_observations":"test", "audio_observations":"test",
  "narrative_beats":[{"start_seconds":0,"end_seconds":5,"kind":"hook","description":"test","visual_evidence":"test","audio_evidence":"test","confidence":"low"},
                     {"start_seconds":5,"end_seconds":10,"kind":"payoff","description":"test","visual_evidence":"test","audio_evidence":"test","confidence":"low"}],
  "notable_events":[{"seconds":3,"kind":"promise","description":"test","confidence":"low"}],
  "limitations":["synthetic"]
}
class Fake:
    count=0
    def create(self, **kwargs):
        self.count += 1
        assert kwargs["input"][0]["type"] == "video"
        return SimpleNamespace(output_text=json.dumps(SYNTHETIC), status="completed", id="mock", usage=None)

class Tests(unittest.TestCase):
    def test_valid_manifest(self):
        self.assertEqual(len(read_manifest(ROOT/"pilot_manifest.json")),3)
    def test_bad_url(self):
        data=read_manifest(ROOT/"pilot_manifest.json")
        data[0]["url"]="https://example.com"
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"m.json"
            p.write_text(json.dumps(data))
            with self.assertRaises(ValueError): read_manifest(p)
    def test_order_validation(self):
        data=json.loads(json.dumps(SYNTHETIC))
        data["narrative_beats"][1]["start_seconds"]=4
        with self.assertRaises(ValueError): Characterization.model_validate(data)
    def test_mock_run_skip(self):
        fake=Fake()
        client=SimpleNamespace(interactions=fake)
        e=read_manifest(ROOT/"pilot_manifest.json")[0]
        with tempfile.TemporaryDirectory() as d:
            out=Path(d)
            status,p=analyze(client,e,DEFAULT_MODEL,1.0,"test",out)
            self.assertEqual(status,"saved")
            self.assertEqual(json.loads(p.read_text())["source"]["video_id"],e["video_id"])
            self.assertEqual(analyze(client,e,DEFAULT_MODEL,1.0,"test",out)[0],"already_exists")
            self.assertEqual(fake.count,1)
    def test_request_has_audio_default_and_json(self):
        e=read_manifest(ROOT/"pilot_manifest.json")[0]
        args=request_args(e,DEFAULT_MODEL,2.0,"test")
        self.assertEqual(args["input"][0]["processing"],{"type":"static","fps":2.0})
        self.assertEqual(args["response_format"]["mime_type"],"application/json")

if __name__ == "__main__":
    unittest.main()
