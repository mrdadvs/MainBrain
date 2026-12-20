import copy
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from storytelling_v2 import (Story, IDS, ROOT, select, normalize, agreement,
                             match_kind, request_args, run_batch, wire_schema, failure_info)
from characterize import read_manifest


def example():
    premise = {name: None for name in Story.model_fields["premise"].annotation.model_fields}
    premise.update(goal="Make a robot draw", evidence="Narrator describes building a drawing machine.")
    def beat(kind, start, end=None, cycle_id="c1"):
        return dict(kind=kind, start=start, end=end, cycle_id=cycle_id, evidence="Narrated event.",
                    basis="explicit_spoken", confidence="high")
    return {
        "scope_observed": "complete_estimated", "premise": premise,
        "arcs": [dict(kind="orientation", start="00:00", end="00:30", purpose="Goal", evidence="Spoken goal"),
                 dict(kind="build", start="00:40", end="02:00", purpose="Build", evidence="Narrated build")],
        "beats": [beat("challenge","00:30"), beat("premise","00:02",cycle_id=None),
                  beat("solution","00:40"), beat("attempt","00:50"), beat("test","01:20"),
                  beat("technical_explanation","01:00","01:15"), beat("mini_payoff","01:30"),
                  beat("mini_payoff","01:55"), beat("payoff_tease","00:10",cycle_id=None),
                  beat("final_payoff","02:10",cycle_id=None)],
        "cycles": [dict(id="c1", challenge="Make it draw", status="resolved")],
    }


def normalized(data=None):
    return normalize(Story.model_validate(data or example()), 150)


class StoryTests(unittest.TestCase):
    def test_metrics_and_order(self):
        s = normalized()
        m = s["metrics"]
        self.assertEqual(s["beats"][0]["kind"], "premise")
        self.assertEqual(m["cycle_timing"][0]["challenge_to_action_ms"], 20000)
        self.assertEqual(m["mini_payoff_intervals_ms"], [25000])
        self.assertEqual(m["first_tease_to_final_payoff_ms"], 120000)
        self.assertEqual(m["longest_explicit_explanation_ms"], 15000)
        self.assertAlmostEqual(m["labeled_arc_fraction"], 110/150, places=3)
        self.assertEqual(s["quality_flags"], [])

    def test_bad_times_and_overlap_preserve_valid(self):
        d = example()
        d["beats"][0]["start"] = "99:99"
        d["beats"][5]["end"] = "03:00"
        d["beats"][6]["cycle_id"] = "unknown"
        d["beats"].append(copy.deepcopy(d["beats"][1]))
        d["arcs"][1]["start"] = "00:25"
        s = normalized(d)
        self.assertEqual(s["scope_observed"], "partial_estimated")
        self.assertEqual(s["excluded"], {"arcs":1,"beats":2})
        self.assertEqual(set(s["quality_flags"]), {"invalid_beat_time","invalid_beat_end",
                         "unknown_cycle_link","duplicate_beat","overlapping_arcs"})
        self.assertIsNone(s["metrics"]["longest_explicit_explanation_ms"])
        self.assertIsNone(s["metrics"]["cycle_timing"][0]["challenge_to_action_ms"])

    def test_unavailable_no_claims(self):
        d = example()
        d["scope_observed"] = "unavailable"
        s = normalized(d)
        self.assertIsNone(s["premise"])
        self.assertIsNone(s["metrics"])
        self.assertEqual(s["beats"], [])
        self.assertEqual(agreement(s,s)["screen"], "review_required")
        self.assertIsNone(agreement(s,s)["all_beat_f1"])

    def test_repeatability_and_id_independence(self):
        d = example()
        d["cycles"][0]["id"] = "different"
        for b in d["beats"]:
            if b["cycle_id"]:
                b["cycle_id"] = "different"
        d["beats"][0]["start"] = "00:34"
        a = agreement(normalized(), normalized(d))
        self.assertEqual(a["all_beat_f1"], 1)
        self.assertEqual(a["major_beat_f1"], 1)
        self.assertEqual(a["screen"], "pass_repeatability_only")
        self.assertTrue(a["challenge_linked_cycle_statuses"][0]["status_agrees"])
        d["scope_observed"] = "partial_estimated"
        self.assertEqual(agreement(normalized(),normalized(d))["screen"],"review_required")

    def test_matching_maximizes_count(self):
        a = [{"start_ms": x, "event_id": i} for i,x in enumerate([0,14000])]
        b = [{"start_ms": x, "event_id": i+10} for i,x in enumerate([13000,29000])]
        self.assertEqual(match_kind(a,b), [(0,10,13000),(1,11,15000)])

    def test_arc_gaps_not_agreement(self):
        d = example()
        d["arcs"] = d["arcs"][:1]
        a = agreement(normalized(),normalized(d))
        self.assertAlmostEqual(a["macro_arc_same_label_fraction_of_union"],30/110,places=3)
        self.assertEqual(a["screen"],"review_required")

    def test_missing_beat_unmatched(self):
        d = example()
        d["beats"].pop()
        a = agreement(normalized(),normalized(d))
        self.assertEqual(a["by_kind"]["final_payoff"]["f1"], 0)
        self.assertEqual(len(a["unmatched_trial_1_event_ids"]),1)

    def test_scope_and_request(self):
        chosen = select(read_manifest(ROOT/"pilot_manifest.json"))
        self.assertEqual([e["video_id"] for e in chosen], list(IDS))
        self.assertEqual(sum(e["duration_seconds"] for e in chosen)*2,4952)
        req = request_args(chosen[0])
        self.assertIs(req["store"],False)
        self.assertEqual(req["input"][0]["processing"]["content_layers"],["audio","transcript"])
        self.assertNotIn("frames",req["input"][0]["processing"]["content_layers"])

    def test_six_requests_and_derived_files(self):
        chosen = select(read_manifest(ROOT/"pilot_manifest.json"))
        calls = []
        def create(**kw):
            calls.append(kw)
            return SimpleNamespace(status="completed", output_text=Story.model_validate(example()).model_dump_json())
        client = SimpleNamespace(interactions=SimpleNamespace(create=create))
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            self.assertEqual(run_batch(client,chosen,out),0)
            self.assertEqual(len(calls),6)
            self.assertEqual(calls[0],calls[3])
            self.assertEqual(len(list((out/"records").glob("*.json"))),6)
            self.assertTrue((out/"repeatability.json").exists())
            self.assertNotIn("output_text",(out/"records"/f"{IDS[0]}-trial-1.json").read_text())

    def test_wire_schema_reduced_but_local_validation_strict(self):
        import json
        from pydantic import ValidationError
        wire = wire_schema()
        text = json.dumps(wire)
        for removed in ("maxItems","maxLength","minLength","$ref","$defs","enum","anyOf"):
            self.assertNotIn('"'+removed+'"',text)
        self.assertEqual(wire["properties"]["beats"]["items"]["properties"]["end"]["type"],["string","null"])
        d = example()
        d["beats"][0]["kind"] = "made_up"
        with self.assertRaises(ValidationError):
            Story.model_validate(d)

    def test_bad_request_stops_after_canary(self):
        class BadRequestError(Exception):
            pass
        calls = []
        def create(**kw):
            calls.append(kw)
            raise BadRequestError("schema complexity. private details must not be saved.")
        client = SimpleNamespace(interactions=SimpleNamespace(create=create))
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            self.assertEqual(run_batch(client,select(read_manifest(ROOT/"pilot_manifest.json")),out),1)
            self.assertEqual(len(calls),1)
            data=(out/"run_summary.json").read_text()
            self.assertIn("provider_schema_or_grammar_rejection",data)
            self.assertNotIn("private details",data)
            self.assertEqual(data.count('"skipped"'),5)

    def test_quota_stops(self):
        class Quota(Exception):
            code = 429
        calls = []
        def create(**kw):
            calls.append(kw)
            raise Quota("do not log raw error")
        client = SimpleNamespace(interactions=SimpleNamespace(create=create))
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(run_batch(client,select(read_manifest(ROOT/"pilot_manifest.json")),Path(tmp)),1)
            self.assertEqual(len(calls),1)
            self.assertEqual((Path(tmp)/"run_summary.json").read_text().count('"skipped"'),5)


if __name__ == "__main__":
    unittest.main()
