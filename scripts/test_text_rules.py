"""Pin the literal text extractor's behavior, including fail-closed cases."""
import csv
import tempfile
import unittest
from pathlib import Path
from audit import REVIEW,SAME,UNIQUE,write_json
from batch import generate,verify,read_json
from text_rules import scales, Unresolved

EX=Path(__file__).resolve().parent.parent/"examples"


class TextRulesTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.order=self.root/"order.txt"
        self.guide=self.root/"guide.md"
        self.cfg=self.root/"spec.json"
        self.order.write_bytes((EX/"order.txt").read_bytes())
        self.guide.write_bytes((EX/"revisions.md").read_bytes())
        self.cfg.write_bytes((EX/"films.json").read_bytes())
        self.tables=[(EX/"films.csv",self.cfg)]
        self.opts=dict(dictionary=self.guide,order=self.order)
        self.spec=read_json(self.cfg)
        self.out=self.root/"output"

    def run_case(self):
        return generate(self.tables,self.out,"S",**self.opts)

    def change(self,path,old,new):
        content=path.read_text(encoding="utf8")
        self.assertIn(old,content)
        path.write_text(content.replace(old,new),encoding="utf8")

    def check_review(self,phrase):
        result=self.run_case()
        self.assertEqual(result["counts"][REVIEW],5)
        with (EX/"films.csv").open(encoding="utf8",newline="") as f:
            expected=list(csv.DictReader(f))
        self.assertEqual([r["raw"] for r in result["records"]],expected)
        for r in result["records"]:
            self.assertIsNone(r["value"])
            self.assertFalse(r["members"])
            self.assertIn(phrase,r["reason"])
        self.assertEqual(result["sources"][0]["schema_issues"][0]["code"],"TEXT_UNRESOLVED")
        self.assertEqual(verify(self.tables,self.out,"S",**self.opts),result)

    def test_evidence(self):
        report=self.run_case()
        self.assertEqual([r["status"] for r in report["records"]],[SAME,SAME,UNIQUE,REVIEW,REVIEW])
        self.assertEqual([r["value"] for r in report["records"]],["250","250","300",None,None])
        evidence=report["sources"][0]["bindings"]
        lines=self.guide.read_text(encoding="utf8").splitlines()
        self.assertEqual(evidence["selection"]["line"],1)
        self.assertEqual(lines[evidence["heading_line"]-1],"## 膜层乙版")
        for item in evidence["fields"].values():
            self.assertEqual(lines[item["line"]-1],item["quote"])
            self.assertIn(item["extracted"],item["quote"])

    def test_switch_and_stale_order(self):
        first=self.run_case()
        self.change(self.order,"乙版","甲版")
        with self.assertRaisesRegex(ValueError,"复算不一致"):
            verify(self.tables,self.out,"S",**self.opts)
        next_doc=generate(self.tables,self.root/"second","S",**self.opts)
        self.assertEqual(next_doc["counts"][SAME],5)
        self.assertEqual(first["sources"][0]["config_sha256"],next_doc["sources"][0]["config_sha256"])
        self.assertNotEqual(first["sources"][0]["bindings"]["order_sha256"],
                            next_doc["sources"][0]["bindings"]["order_sha256"])

    def test_scope_does_not_leak(self):
        self.change(self.guide,"缺失码按数值判定为 -9。","## 附录\n缺失码按数值判定为 -9。")
        self.check_review("numeric_missing")

    def test_duplicate_version(self):
        self.change(self.guide,"## 膜层甲版","## 膜层乙版")
        self.check_review("命中 2 次")

    def test_conflicting_orders(self):
        self.change(self.order,"本次采用","本次采用《膜层甲版》。\n本次采用")
        self.check_review("命中 2 行")

    def test_order_absent(self):
        self.change(self.order,"本次采用","上次采用")
        self.check_review("命中 0 行")

    def test_conflicting_order_evidence_only(self):
        self.change(self.order,"本次采用","本次采用《膜层甲版》。\n本次采用")
        report=self.run_case()
        evidence=report["sources"][0]["bindings"]
        self.assertEqual(evidence["selection"]["candidates"],[
            {"line":1,"quote":"本次采用《膜层甲版》。"},
            {"line":2,"quote":"本次采用《膜层乙版》。"}])
        self.assertEqual(evidence["fields"],{})
        self.assertNotIn("组内严格比较",str(evidence))

    def test_duplicate_heading_lines(self):
        self.change(self.guide,"## 膜层甲版","## 膜层乙版")
        evidence=self.run_case()["sources"][0]["bindings"]
        self.assertEqual([q["line"] for q in evidence["heading_candidates"]],[3,10])

    def test_duplicate_field_lines(self):
        self.change(self.guide,"统一单位为 nm。","统一单位为 nm。\n统一单位为 µm。")
        evidence=self.run_case()["sources"][0]["bindings"]
        self.assertEqual([q["line"] for q in evidence["fields"]["target"]["candidates"]],[13,14])

    def test_boundaries_evidence(self):
        self.change(self.order,"乙版》。","乙版》，另有例外。")
        evidence=self.run_case()["sources"][0]["bindings"]
        self.assertEqual(evidence["selection"]["line"],1)
        self.assertNotIn("extracted",evidence["selection"])

    def test_missing_order_file_parameter(self):
        with self.assertRaisesRegex(ValueError,"order"):
            generate(self.tables,self.out,"S",dictionary=self.guide)

    def test_deleted_version(self):
        self.change(self.order,"乙版","乙版二")
        self.check_review("命中 0 次")

    def test_repeated_field(self):
        self.change(self.guide,"统一单位为 nm。","统一单位为 nm。\n统一单位为 µm。")
        self.check_review("target")

    def test_changed_equation(self):
        self.change(self.guide,"10 Å = 1 nm","10 Å = 1 nm；1 Å = 10 nm")
        self.check_review("矛盾")

    def test_wrong_manual_key(self):
        self.spec.update(key=["plate"])
        write_json(self.cfg,self.spec)
        with self.assertRaisesRegex(ValueError,"冲突 key"):
            self.run_case()

    def test_single_version_bom_and_offset(self):
        lines=self.guide.read_text(encoding="utf8").split("## 膜层乙版")[-1]
        self.guide.write_bytes(("\ufeff\n"+lines).encode("utf8"))
        self.opts["order"]=None
        self.spec["text_bindings"]={"fields":self.spec["text_bindings"]["fields"],"flat":True}
        write_json(self.cfg,self.spec)
        report=self.run_case()
        self.assertEqual(report["sources"][0]["bindings"]["fields"]["key"]["line"],3)

    def test_direct_unit_relations(self):
        self.assertEqual(scales(["1 g = 1000 mg","1000 ug = 1 mg"],"mg"),
                         {"ug":"0.001","mg":"1","g":"1000"})
        for invalid in ["0 g = 10 mg","1 kg = 1000 g","3 g = 1 mg","10 g = 1 mg = 1 mg","1 mg = 1 mg"]:
            with self.assertRaises(Unresolved):
                scales([invalid],"mg")

    def test_metadata_drift(self):
        self.run_case()
        with self.guide.open("a",encoding="utf8") as f:
            f.write("\n附注已变更\n")
        with self.assertRaisesRegex(ValueError,"复算不一致"):
            verify(self.tables,self.out,"S",**self.opts)


if __name__=="__main__":
    unittest.main(verbosity=2)
