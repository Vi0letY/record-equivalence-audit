"""Cross-batch contract tests. Uses only the standard library."""
import csv
import json
import tempfile
import unittest
from pathlib import Path

from audit import SAME, UNIQUE, REVIEW, CONFLICT, write_json
from batch import generate, verify, read_json

EX = Path(__file__).resolve().parent.parent / "examples"


class BatchTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.base = Path(work.name)
        self.data = self.base/"records.tsv"
        self.config = self.base/"rules.json"
        self.rules = dict(key=["key"],key_source="D1",unit="u",value="v",target="nm",
                          factors={"nm":"1","um":"1000"},unit_source="D2",
                          protected=["-1"],numeric_missing=["-888"],missing_source="D3")
        write_json(self.config,self.rules)
        self.tables = [(self.data,self.config)]
        self.out = self.base/"out"
        self.put([("a","0","nm"),("a","0.001","um"),("a","-888","nm")])

    def put(self, rows):
        with self.data.open("w",encoding="utf-8",newline="") as f:
            w = csv.writer(f,delimiter="\t")
            w.writerow(["key","v","u"])
            w.writerows(rows)

    def produce(self):
        return generate(self.tables,self.out,"case")

    def test_numeric_vs_text(self):
        self.put([("a","-8.88e2","um"),("a","-888.00","nm"),("b","-1","nm"),
                  ("c","-1.00","nm"),("d","-0.888","um"),("d","-0.8880","um"),
                  ("e","0","nm"),("e","-0","nm"),("f","-888.0000000000000001","nm")])
        records = self.produce()["records"]
        self.assertEqual([r["status"] for r in records],
                         [REVIEW, REVIEW, REVIEW, UNIQUE, SAME, SAME, SAME, SAME, UNIQUE])
        self.assertEqual([r["value"] for r in records],
                         [None,None,None,"-1","-888","-888","0","0","-888.0000000000000001"])

    def test_exact_text_vs_trimmed(self):
        self.put([("a","-1","nm"),("b"," -1 ","nm"),("c"," -888.0 ","um")])
        self.assertEqual([r["value"] for r in self.produce()["records"]],[None,None,None])
        self.rules["protected_match"]="exact"
        write_json(self.config,self.rules)
        doc=generate(self.tables,self.base/"exact","case")
        self.assertEqual([r["value"] for r in doc["records"]],[None,"-1",None])

    def test_provenance_required(self):
        self.rules.pop("missing_source")
        write_json(self.config,self.rules)
        with self.assertRaisesRegex(ValueError,"missing_source"):
            self.produce()
        self.assertFalse((self.out/"result.json").exists())

    def test_bad_numeric_code(self):
        self.rules["numeric_missing"]=["NaN"]
        write_json(self.config,self.rules)
        with self.assertRaisesRegex(ValueError,"numeric_missing"):
            self.produce()

    def test_two_batches_one_rule(self):
        first=self.produce()
        self.assertEqual([r["status"] for r in first["records"]],[CONFLICT,CONFLICT,REVIEW])
        self.assertIn("第1、2行数值冲突",first["uncertainty"])
        self.assertNotIn("第1、2、3",first["uncertainty"])
        self.put([("b","-888.00","nm"),("b","-0.888E+3","nm")])
        second=generate(self.tables,self.base/"new","case")
        self.assertEqual(second["counts"][REVIEW],2)
        self.assertNotIn("冲突",second["uncertainty"])
        self.assertEqual(first["sources"][0]["rules_sha256"],second["sources"][0]["rules_sha256"])
        with self.assertRaisesRegex(ValueError,"复算不一致"):
            verify(self.tables,self.out,"case")

    def test_delivery_stale_or_corrupted(self):
        original=self.produce()
        delivery=self.base/"delivery.json"
        write_json(delivery,dict(original, extra="separate"))
        self.assertEqual(original,verify(self.tables,self.out,"case",delivery=delivery))
        for key in ("uncertainty","counts","records","sources","case_id"):
            with self.subTest(key=key):
                altered=read_json(self.out/"result.json")
                if key=="records":
                    altered[key][0]["raw"]["v"]="123"
                elif key=="counts":
                    altered[key][REVIEW]+=1
                else:
                    altered[key]="第12行和第14行冲突"
                write_json(delivery,altered)
                with self.assertRaisesRegex(ValueError,key):
                    verify(self.tables,self.out,"case",delivery=delivery)

    def test_tampered_evidence(self):
        self.produce()
        for name in ("rows.csv","groups.json","rules.json","source.csv","result.json"):
            path=self.out/"table-01"/name
            content=path.read_bytes()
            path.write_bytes(content+b" ")
            with self.assertRaisesRegex(ValueError,"复算不一致"):
                verify(self.tables,self.out,"case")
            path.write_bytes(content)

    def test_empty_and_missing_keys(self):
        self.rules["key"]=[]
        write_json(self.config,self.rules)
        doc=self.produce()
        self.assertTrue(all(not r["members"] and r["status"]==REVIEW for r in doc["records"]))
        self.put([])
        doc=generate(self.tables,self.base/"empty","case")
        self.assertEqual(doc["records"],[])
        self.assertIn("空表",doc["uncertainty"])

    def test_independent_tables(self):
        ts=[(EX/"six.csv",EX/"rules.json"),(EX/"rounding.csv",EX/"rounding.json")]
        report=generate(ts,self.out,"study","amount")
        self.assertEqual([r["members"] for r in report["records"]],
                         [[1,2],[1,2],[3,4],[3,4],[5],[6],[1,2],[1,2]])
        self.assertEqual(report["counts"],{UNIQUE:2,REVIEW:2,CONFLICT:2,SAME:2})
        self.assertEqual(report["records"][-1]["amount"],"1.204")
        self.assertEqual(report,verify(ts,self.out,"study","amount"))

    def test_ambiguous_identity(self):
        with self.assertRaisesRegex(ValueError,"文件名重复"):
            generate(self.tables*2,self.out,"test")
        with self.assertRaisesRegex(ValueError,"重名"):
            generate(self.tables,self.out,"test","raw")

    def test_compact(self):
        self.put([("x","1","nm")]*1001)
        with self.assertRaisesRegex(ValueError,"compact"):
            self.produce()
        result=generate(self.tables,self.base/"compact","test",compact=True)
        self.assertTrue(all(r["group_id"]=="G01" and "members" not in r for r in result["records"]))
        self.assertEqual(result["counts"][SAME],1001)


if __name__ == "__main__":
    unittest.main(verbosity=2)
