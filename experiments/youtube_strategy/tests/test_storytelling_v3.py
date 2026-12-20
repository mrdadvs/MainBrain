import copy
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from characterize import ROOT,read_manifest
from storytelling_v3 import (Extraction,Interpretation,normalize_extraction,normalize_labels,
    extraction_request,label_request,select,compare,run_batch,wire_schema,Premise)


def sample():
    return {"scope":"complete_estimated","anchors":[
        {"start":"00:02","end":None,"subject":"robot goal","event":"Creator plans a drawing robot.","basis":"explicit_spoken"},
        {"start":"00:20","end":None,"subject":"timing belt","event":"Creator reports the timing belt slips during tests.","basis":"explicit_spoken"},
        {"start":"00:31","end":None,"subject":"gear drive","event":"Creator proposes a geared drive to replace the belt.","basis":"explicit_spoken"},
        {"start":"00:42","end":"00:49","subject":"gear drive","event":"Creator describes the geared drive test working.","basis":"explicit_spoken"}]}


def labels():
    p={k:None for k in Premise.model_fields}
    p["goal"]="Build a drawing robot."
    return {"premise":p,"labels":[
        {"anchor_id":i,"role":role,"detail":detail,"phase":phase,"cycle":cid,"confidence":"high"}
        for i,role,detail,phase,cid in [
        (1,"setup","premise","orientation",None),(2,"outcome","setback","evaluation","a"),
        (3,"response","proposed_solution","strategy","a"),(4,"outcome","intermediate_payoff","resolution","a")]],
        "cycles":[{"id":"a","challenge":"Fix timing belt","status":"resolved"}]}


def record(raw=None,labs=None):
    ext=normalize_extraction(Extraction.model_validate(raw or sample()),60)
    result=normalize_labels(Interpretation.model_validate(labs or labels()),ext)
    return {"extraction":ext,"interpretation":result}


class StoryV3Tests(unittest.TestCase):
    def test_two_separate_requests(self):
        e=select(read_manifest(ROOT/"pilot_manifest.json"))[0]
        a=extraction_request(e)
        b=label_request(record()["extraction"]["anchors"])
        self.assertEqual(a["input"][0]["processing"]["content_layers"],["audio","transcript"])
        self.assertEqual([x["type"] for x in b["input"]],["text"])
        self.assertNotIn(e["url"],b["input"][0]["text"])
        self.assertIs(a["store"],False)
        self.assertIs(b["store"],False)
        self.assertNotIn('"maxItems"',str(wire_schema(Extraction)))
        self.assertNotIn("enum",wire_schema(Interpretation))

    def test_anchor_validation(self):
        s=sample()
        s["anchors"][0]["start"]="01:05"
        s["anchors"][3]["end"]="00:01"
        e=normalize_extraction(Extraction.model_validate(s),60)
        self.assertEqual(e["scope"],"partial_estimated")
        self.assertEqual(e["excluded"],1)
        self.assertEqual(len(e["anchors"]),3)
        self.assertIn("invalid_anchor_end",e["quality_flags"])
        self.assertIsNone(e["anchors"][-1]["end_ms"])

    def test_classification_cannot_change_anchor(self):
        r=record()
        self.assertEqual(r["interpretation"]["events"][1]["start_ms"],20000)
        self.assertEqual(r["interpretation"]["events"][1]["role"],"outcome")
        self.assertEqual(r["interpretation"]["metrics"]["earliest_detected_detail_ms"]["setback"],20000)

    def test_unknown_missing_conflicting_labels(self):
        l=labels()
        l["labels"][0]["anchor_id"]=99
        l["labels"][1]["role"]="problem"
        l["labels"][2]["cycle"]="invented"
        r=record(labs=l)["interpretation"]
        self.assertEqual(set(r["quality_flags"]),{"unknown_anchor_id","role_detail_conflict","unknown_cycle_link","missing_labels"})
        self.assertEqual(len(r["events"]),2)

    def test_agreement_and_classification_distinct(self):
        a=record()
        d=labels(); d["labels"][1].update(role="problem",detail="obstacle")
        b=record(labs=d)
        c=compare(a,b)
        self.assertEqual(c["temporal_anchor_f1"],1)
        self.assertEqual(c["lexically_supported_anchor_f1"],1)
        self.assertEqual(c["role_agreement"],.75)
        self.assertEqual(c["fine_detail_agreement"],.75)
        self.assertEqual(c["phase_agreement"],1)

    def test_same_time_unrelated_not_evidence_supported(self):
        s=sample()
        for n,a in enumerate(s["anchors"]):
            a.update(subject="moon",event="Astronomer observes Jupiter.")
        c=compare(record(),record(raw=s))
        self.assertEqual(c["temporal_anchor_f1"],1)
        self.assertEqual(c["lexically_supported_anchor_f1"],0)
        self.assertIsNone(c["role_agreement"])
        self.assertEqual(c["screen"],"review_required")

    def test_unavailable_and_partial(self):
        a=record()
        b=copy.deepcopy(a); b["interpretation"]=None
        c=compare(a,b)
        self.assertEqual(c["temporal_anchor_f1"],1)
        self.assertIsNone(c["role_agreement"])
        self.assertEqual(c["screen"],"review_required")
        b=copy.deepcopy(a); b["extraction"]["scope"]="partial_estimated"
        self.assertEqual(compare(a,b)["screen"],"review_required")

    def test_run_six_video_six_text_calls(self):
        calls=[]
        def create(**req):
            is_video=req["input"][0]["type"]=="video"
            calls.append(is_video)
            raw=Extraction.model_validate(sample()) if is_video else Interpretation.model_validate(labels())
            return SimpleNamespace(status="completed",output_text=raw.model_dump_json())
        client=SimpleNamespace(interactions=SimpleNamespace(create=create))
        with tempfile.TemporaryDirectory() as tmp:
            out=Path(tmp)
            self.assertEqual(run_batch(client,select(read_manifest(ROOT/"pilot_manifest.json")),out),0)
            self.assertEqual(calls,[True,False]*6)
            self.assertEqual(len(list((out/"records").glob("*.json"))),6)

    def test_partial_extraction_preserved_if_classifier_fails(self):
        calls=[]
        def create(**req):
            calls.append(req)
            if req["input"][0]["type"]=="video":
                return SimpleNamespace(status="completed",output_text=Extraction.model_validate(sample()).model_dump_json())
            return SimpleNamespace(status="completed",output_text='{"labels":[]}')
        client=SimpleNamespace(interactions=SimpleNamespace(create=create))
        with tempfile.TemporaryDirectory() as tmp:
            out=Path(tmp)
            self.assertEqual(run_batch(client,select(read_manifest(ROOT/"pilot_manifest.json")),out),1)
            self.assertEqual(len(calls),2)
            self.assertEqual(len(list((out/"records").glob("*.json"))),1)
            self.assertIn("validation_fields",(out/"run_summary.json").read_text())

if __name__=="__main__":
    unittest.main()
