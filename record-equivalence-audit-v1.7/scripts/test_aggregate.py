"""Synthetic work orders only. Expected values are hand calculated."""
import csv
import io
import json
import tempfile
import unittest
from pathlib import Path

import aggregate
import batch
import contract
from audit import UNIQUE, SAME, CONFLICT, REVIEW, write_json

EX = Path(__file__).resolve().parents[1] / "examples"


class PublishedTables(unittest.TestCase):
    def setUp(self):
        space = tempfile.TemporaryDirectory()
        self.addCleanup(space.cleanup)
        root = Path(space.name)
        self.data, self.rules, self.case = [root/name for name in ("a.csv", "r.json", "case.json")]
        self.folder, self.delivery = root/"audit", root/"final.json"
        self.data.write_bytes((EX/"aggregate.csv").read_bytes())
        self.config = contract.read(EX/"aggregate.json")
        self.original = contract.read(EX/"case.json")
        write_json(self.case, self.original)
        write_json(self.rules, self.config)

    def run_audit(self):
        write_json(self.rules, self.config)
        return aggregate.execute("run", self.data, self.rules, self.folder, self.case)

    def verify(self):
        return aggregate.execute("verify", self.data, self.rules, self.folder, self.case, self.delivery)

    def put(self, text):
        self.data.write_bytes(("id,metric,v,u\n"+text).encode())

    def test_published_example(self):
        report = self.run_audit()
        rows = report["records"]
        self.assertEqual([r["status"] for r in rows], [
            SAME, UNIQUE, SAME, REVIEW, REVIEW, REVIEW, REVIEW, REVIEW, CONFLICT, CONFLICT, REVIEW, UNIQUE])
        self.assertEqual([r["value"] for r in rows],
                         ["1000","1","1000",None,None,"0",None,None,"10","20",None,"0"])
        self.assertEqual(report["groups"][0]["rows"], [1,3])
        self.assertEqual(report["groups"][1]["unresolved_rows"], [4,5])
        self.assertEqual(report["change_log"]["unknown_metric_rows"], [11])
        self.assertEqual(report["change_log"]["unit_conversions"], 2)
        self.assertEqual([r["raw"] for r in rows],
                         list(csv.DictReader(io.StringIO(self.data.read_text(encoding="utf8")))))
        self.assertEqual(len({g["group_id"] for g in report["groups"]}), len(report["groups"]))
        write_json(self.delivery, report)
        self.assertEqual(self.verify(), report)

    def test_six_regression(self):
        self.put("01,质量,1,g\n01,计数,1,个\n02,质量,99,g\n02,质量,99,g\n03\ufffd,质量,0,g\n03\ufffd,质量,0,g\n")
        rows = self.run_audit()["records"]
        self.assertEqual([r["status"] for r in rows], [UNIQUE,UNIQUE,REVIEW,REVIEW,REVIEW,REVIEW])
        self.assertTrue(all(r["group_id"] is None for r in rows[4:]))

    def wide(self):
        self.config.pop("metric_column")
        self.config["layout"] = "wide"
        self.config["metrics"]["质量"].update(value="mass",unit="mass_unit")
        self.config["metrics"]["计数"].update(value="num",unit="num_unit")
        self.data.write_bytes("id,mass,mass_unit,num,num_unit\n01,1,g,0,个\n01,1000,mg,-1,个\n".encode())

    def test_wide_independent_metrics(self):
        self.wide()
        report = self.run_audit()
        self.assertEqual([(r["row"],r["status"]) for r in report["records"]],
                         [(1,SAME),(1,REVIEW),(2,SAME),(2,REVIEW)])
        self.assertEqual(report["change_log"]["input_rows"], 2)
        self.assertEqual(report["change_log"]["metric_records"], 4)
        self.assertEqual(report["records"][1]["value"], "0")
        self.assertIsNone(report["records"][3]["value"])

    def test_wide_reject_overlap(self):
        self.wide()
        self.config["metrics"]["质量"]["key"] = ["num"]
        with self.assertRaises(ValueError):
            self.run_audit()

    def test_invalid_units_key_and_unknown(self):
        self.put("x,质量,1,kg\nx,质量,1,mg\nx,质量 ,1,g\nx,计数,0,个\n")
        self.config["metrics"]["计数"].pop("key_source")
        rows = self.run_audit()["records"]
        self.assertEqual([r["status"] for r in rows], [REVIEW]*4)
        self.assertEqual([r["value"] for r in rows], [None, "1", None, "0"])
        self.assertIsNone(rows[3]["group_id"])

    def test_conflict_with_outlier(self):
        self.put("x,质量,1,mg\nx,质量,2,mg\nx,质量,2,g\n")
        report = self.run_audit()
        self.assertEqual([r["status"] for r in report["records"]],[CONFLICT,CONFLICT,REVIEW])
        self.assertEqual(report["groups"][0]["unresolved_rows"], [3])

    def test_qc_missing_precedence(self):
        self.put("01,计数,-9.99e2,个\n02,计数,<0.01,个\n03,质量,0,g\n04,质量,1.00000000000000000001,g\n")
        rows = self.run_audit()["records"]
        self.assertIn("缺失码",rows[0]["reason"])
        self.assertIn("界限",rows[1]["reason"])
        self.assertEqual([r["value"] for r in rows],[None,None,"0",None])

    def test_qc_bad_configs(self):
        for qc in [{"min":"-1"},{"min":"0","max":"-1","source":"p"},
                   {"source":"p","integer":1},{"max":"NaN","source":"p"},{"source":"p","mix":"2"}]:
            self.config["metrics"]["质量"]["qc"] = qc
            with self.subTest(qc=qc), self.assertRaises(ValueError):
                self.run_audit()
        self.assertFalse(self.folder.exists())

    def test_storage_formats(self):
        for enc, sep in [("utf-16","\t"),("gb18030",";"),("utf-8-sig",",")]:
            with self.subTest(enc=enc):
                self.folder = self.data.parent/enc
                text = 'id,metric,v,u\n"001",质量,0.1,g\n001,质量,100,mg\n'.replace(",",sep)
                raw = text.encode(enc)
                self.data.write_bytes(raw)
                self.config.update(storage_source="D1",encoding=enc,delimiter=sep)
                r = self.run_audit()
                self.assertEqual(r["counts"][SAME],2)
                self.assertEqual(r["records"][0]["raw"]["id"],"001")
                self.assertEqual((self.folder/"source.bin").read_bytes(),raw)
                self.assertEqual(self.data.read_bytes(),raw)

    def test_fail_closed_on_bad_bytes_or_csv(self):
        for raw in (b"id,x\n1,\xff\n",b"x,\x00\n",b"id,metric,v,u\nx,x,1\n",
                    b'id,metric,v,u\nx,"1',b"id,metric,v,v\n","id,met\ufffdric,v,u\n".encode()):
            self.data.write_bytes(raw)
            with self.subTest(raw=raw),self.assertRaises((ValueError,csv.Error)):
                self.run_audit()
            self.assertFalse(self.folder.exists())

    def test_no_encoding_guess(self):
        self.config.update(encoding="utf-16")
        with self.assertRaisesRegex(ValueError,"来源"):
            self.run_audit()
        self.config.update(storage_source="D1")
        with self.assertRaisesRegex(ValueError,"BOM"):
            self.run_audit()

    def test_hidden_chars_and_unknowns(self):
        self.put("x,质量,1\u200b,mg\ny,质量,1,m\ufeffg\nz,质\ufffd量,0,g\n")
        report=self.run_audit()
        self.assertEqual(report["counts"][REVIEW],3)
        self.assertEqual(len(report["change_log"]["suspect_cells"]),3)
        self.assertEqual(report["change_log"]["absent_metrics"],["计数"])

    def test_missing_or_tampered_delivery(self):
        report = self.run_audit()
        for key in ["case_id","status","change_log","records","sources","uncertainty"]:
            copy = dict(report)
            del copy[key]
            write_json(self.delivery,copy)
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.verify()
        for key,val in [("status","ok"),("case_id","other"),("groups",[]),("counts",{})]:
            write_json(self.delivery,dict(report,**{key:val}))
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.verify()
        report["change_log"]["deleted"] = False
        write_json(self.delivery,report)
        with self.assertRaises(ValueError):
            self.verify()

    def test_changed_rule_or_snapshot_and_no_overwrite(self):
        write_json(self.delivery,self.run_audit())
        with self.assertRaises(FileExistsError):
            self.run_audit()
        (self.folder/"source.bin").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError,"source.bin"):
            self.verify()
        (self.folder/"source.bin").write_bytes(self.data.read_bytes())
        self.config["metrics"]["质量"]["qc"]["max"]="1001"
        write_json(self.rules,self.config)
        with self.assertRaisesRegex(ValueError,"rules.json"):
            self.verify()

    def test_extended_contract(self):
        self.original["output_contract"]["required"].append("review_notes")
        write_json(self.case,self.original)
        report=self.run_audit()
        write_json(self.delivery,report)
        with self.assertRaisesRegex(ValueError,"review_notes"):
            self.verify()
        write_json(self.delivery,dict(report,review_notes=["synthetic"]))
        self.verify()

    def test_reject_nested_contract_errors(self):
        report=self.run_audit()
        for invalid in [True, 1.1, "1", None]:
            report["records"][0]["row"]=invalid
            with self.assertRaisesRegex(ValueError,"row"):
                contract.validate(self.original,report)
        self.original["output_contract"]["properties"]["other"]={"pattern":"x"}
        with self.assertRaisesRegex(ValueError,"未支持"):
            contract.validate(self.original,dict(report,records=[]))

    def test_other_contracts(self):
        doc = dict(case_id="a", score=0)
        contract.validate(dict(case_id="a",output_contract=["score"]),doc)
        for spec in [{},["extra"],{"fields":["score"]},{"required":["score"],"additionalProperties":False}]:
            with self.assertRaises(ValueError):
                contract.validate(dict(case_id="a",output_contract=spec),doc)
        for invalid in ['{"x":0,"x":1}','{"x":NaN}']:
            self.delivery.write_text(invalid,encoding="utf8")
            with self.assertRaises(ValueError):
                contract.read(self.delivery)

    def test_batch_requires_declared_extra_fields(self):
        tables = [(EX/"six.csv", EX/"rules.json")]
        report = batch.generate(tables, self.folder, "synthetic-aggregate")
        write_json(self.delivery, report)
        write_json(self.case, dict(case_id="synthetic-aggregate",
                                  output_contract={"required":["status","change_log"]}))
        with self.assertRaisesRegex(ValueError,"change_log"):
            batch.verify(tables, self.folder, "synthetic-aggregate", delivery=self.delivery, case=self.case)
        changes = contract.read(self.folder/"table-01"/"result.json")["summary"]
        write_json(self.delivery, dict(report, status="review", change_log=changes))
        batch.verify(tables, self.folder, "synthetic-aggregate", delivery=self.delivery, case=self.case)

    def test_empty_and_numeric_zero(self):
        self.put("")
        report = self.run_audit()
        self.assertEqual(report["status"], "empty")
        self.assertEqual(report["records"], [])
        self.assertEqual(report["change_log"]["input_rows"], 0)

    def test_qc_on_single_table(self):
        self.put("x,质量,1,mg\nx,质量,9000,mg\n")
        write_json(self.rules,self.config["metrics"]["质量"])
        report=batch.generate([(self.data,self.rules)],self.folder,"m")
        self.assertEqual(report["counts"][REVIEW],2)
        self.assertEqual([r["value"] for r in report["records"]],["1",None])
        self.assertIn("候选值", report["records"][1]["reason"])


if __name__=="__main__":
    unittest.main()
