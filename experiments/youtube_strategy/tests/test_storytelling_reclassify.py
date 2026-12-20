import hashlib,json,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
from storytelling_reclassify import (DetailLabel, TextInterpretation, reclassification_request,
                                     verify_records,reclassify,DETAIL_TO_ROLE)
from storytelling_v3 import select
from characterize import ROOT,read_manifest
from test_storytelling_v3 import record, labels

class RecoveryTests(unittest.TestCase):
    def test_wire_enums_only_no_role_or_media(self):
        req=reclassification_request(record()["extraction"]["anchors"])
        self.assertEqual([v["type"] for v in req["input"]],["text"])
        props=req["response_format"]["schema"]["properties"]["labels"]["items"]["properties"]
        self.assertNotIn("role",props)
        self.assertIn("intermediate_payoff",props["detail"]["enum"])
        self.assertIn("sponsor",props["phase"]["enum"])
        self.assertEqual(DETAIL_TO_ROLE["setback"],"outcome")
        self.assertNotIn("maxItems",json.dumps(req["response_format"]["schema"]))

    def make_source(self,base):
        entries=select(read_manifest(ROOT/"pilot_manifest.json"))
        (base/"records").mkdir()
        expected={}
        for t in (1,2):
            for e in entries:
                r={**record(),"version":"storytelling-3.0.0","source":e,"trial":t,
                   "model":"gemini-3.5-flash-lite","provenance":{"extract":{"input_sha256":"test"}}}
                name=f"{e['video_id']}-trial-{t}.json"
                data=json.dumps(r).encode()
                (base/"records"/name).write_bytes(data)
                expected[name]=hashlib.sha256(data).hexdigest()
        return entries,expected

    def test_verified_six_reclassification_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp); entries,expected=self.make_source(base)
            records=verify_records(base,entries,expected)
            calls=[]
            def create(**req):
                calls.append(req)
                l=labels()
                for a in l["labels"]:
                    del a["role"]
                return SimpleNamespace(status="completed",output_text=TextInterpretation.model_validate(l).model_dump_json())
            client=SimpleNamespace(interactions=SimpleNamespace(create=create))
            self.assertEqual(reclassify(client,records,base/"out"),0)
            self.assertEqual(len(calls),6)
            self.assertTrue(all(len(c["input"])==1 and c["input"][0]["type"]=="text" for c in calls))
            r=json.loads((base/"out/records/FDYqlQKaD1w-trial-1.json").read_text())
            self.assertEqual(r["extraction"],records[0]["extraction"])
            self.assertEqual(r["interpretation"]["events"][1]["role"],"outcome")

    def test_hash_mismatch_stops_before_requests(self):
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp); entries,expected=self.make_source(base)
            f=base/"records/FDYqlQKaD1w-trial-1.json"
            f.write_bytes(f.read_bytes()+b" ")
            with self.assertRaisesRegex(ValueError,"source_record_hash_mismatch"):
                verify_records(base,entries,expected)

if __name__=="__main__":
    unittest.main()
