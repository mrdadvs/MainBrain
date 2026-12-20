import unittest
import tempfile
from pathlib import Path
from unittest.mock import patch
from automated_request import validate_request,validate_run_context,write_output,check_daily_count,MODES

GOOD={"version":1,"request_id":"smoke-0001","mode":"smoke"}
ENV={"GITHUB_EVENT_NAME":"push","GITHUB_REF":"refs/heads/youtube-strategy-dev",
     "GITHUB_RUN_ATTEMPT":"1","GITHUB_SHA":"a"*40,"GITHUB_EVENT_BEFORE":"b"*40,
     "GITHUB_REPOSITORY":"mrdadvs/MainBrain","GITHUB_RUN_ID":"456"}

class AutomatedRequestTests(unittest.TestCase):
    def test_request_modes_and_no_commands(self):
        self.assertEqual(validate_request(GOOD),GOOD)
        for extra in ({"command":"curl"}, {"mode":"arbitrary"}, {"request_id":"bad\nvalue"}, {"version":True}):
            with self.assertRaises(ValueError):
                validate_request({**GOOD,**extra})
        self.assertEqual(MODES["smoke"],(0,0))
        self.assertEqual(MODES["storytelling-calibration"],(6,6))

    def test_context(self):
        self.assertEqual(validate_run_context(ENV),("b"*40,"a"*40))
        for change in ({"GITHUB_REF":"refs/heads/master"},{"GITHUB_EVENT_NAME":"workflow_dispatch"},
                       {"GITHUB_RUN_ATTEMPT":"2"},{"GITHUB_EVENT_BEFORE":"0"*40}):
            with self.assertRaises(ValueError):
                validate_run_context({**ENV,**change})

    @patch("automated_request.subprocess.run")
    def test_rolling_cap_and_current_run_presence(self,run):
        from types import SimpleNamespace
        import json
        for count,present,ok in [(4,True,True),(5,True,False),(1,False,False)]:
            run.side_effect=[SimpleNamespace(stdout=json.dumps({"workflow_id":123})),
                             SimpleNamespace(stdout=json.dumps({"total_count":count,"workflow_runs":[{"id":456 if present else 999}]}))]
            if ok:
                self.assertEqual(check_daily_count(ENV),count)
            else:
                with self.assertRaises(ValueError):
                    check_daily_count(ENV)

    def test_output_is_fixed_allowlist(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"out"
            write_output(p,validate_request(GOOD),1)
            self.assertIn("mode=smoke\n",p.read_text())
            self.assertIn("video_calls=0\n",p.read_text())
            self.assertIn("text_calls=0\n",p.read_text())

if __name__=="__main__":
    unittest.main()
