"""Independent dictionary binding and input schema regression tests."""
import json
import tempfile
import unittest
from pathlib import Path

from audit import CONFLICT, SAME, UNIQUE, REVIEW, write_json, prepare
from batch import generate, verify, read_json


class MappingTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.out = root/"out"
        self.data, self.rules, self.dictionary = (root/v for v in ("in.csv","cfg.json","dict.json"))
        self.data.write_text("sample,visit,x,unit\na,1,1,mg\na,1,1,g\na,2,1,mg\n", encoding="utf8")
        self.c = dict(key=["sample","visit"],key_source="D1",value="x",unit="unit",
                      target="mg",factors={"mg":"1","g":"1000"},unit_source="D2")
        self.doc = [{"identity":["sample","visit"],"value":"x","src":"unit","to":"mg",
                     "multipliers":{"mg":1,"g":1000},"na":[-900]}]
        self.bindings = {"key":[0,"identity"],"value":[0,"value"],"unit":[0,"src"],
                         "factors":[0,"multipliers"],"target":[0,"to"],"numeric_missing":[0,"na"]}
        self.tables = [(self.data,self.rules)]
        write_json(self.dictionary,self.doc)

    def execute(self,bound=False):
        write_json(self.rules,self.c)
        return generate(self.tables,self.out,"X",dictionary=self.dictionary if bound else None)

    def test_mistyped_primary_key(self):
        self.c["key"]=["sample","visits"]
        doc=self.execute()
        self.assertTrue(all(r["members"]==[] and r["status"]==REVIEW for r in doc["records"]))
        self.assertIn("表头缺少 key 列 visits",doc["uncertainty"])
        self.assertEqual(doc["records"][1]["value"],"1000")

    def test_missing_value_header(self):
        self.c["value"]="new"
        doc=self.execute()
        self.assertTrue(all(r["status"]==REVIEW and r["value"] is None for r in doc["records"]))
        self.assertEqual(doc["records"][0]["members"],[1,2])

    def test_step_header(self):
        self.c["rounding"]=dict(mode="half_up",step_column="step",source="D3")
        doc=self.execute()
        self.assertEqual(doc["records"][1]["value"],"1000")
        self.assertIn("step",doc["uncertainty"])
        self.assertEqual(doc["counts"][REVIEW],3)

    def test_key_value_collision(self):
        self.c["key"]=["sample","x"]
        doc=self.execute()
        self.assertEqual(doc["sources"][0]["schema_issues"][0]["code"],"ROLE_COLLISION")
        self.assertEqual(doc["counts"][REVIEW],3)
        self.assertTrue(all(r["members"]==[] for r in doc["records"]))

    def test_fixed_unit_not_overriding_column(self):
        self.c.pop("unit")
        self.c["fixed_unit"]="mg"
        doc=self.execute()
        self.assertEqual(doc["counts"][REVIEW],3)
        self.assertTrue(all(r["value"] is None for r in doc["records"]))
        self.assertIn("UNIT_AMBIGUITY",str(doc["sources"]))

    def test_unrelated_unit_requires_evidence(self):
        self.data.write_text("sample,visit,x,time_unit\na,1,1,h\na,1,1,min\n")
        self.c.pop("unit")
        self.c.update(fixed_unit="mg",unrelated_units={"time_unit":"D4 belongs to duration"})
        self.assertEqual(self.execute()["counts"][SAME],2)

    def test_unbound_cannot_guarantee_semantics(self):
        self.c["key"]=["sample"]
        self.assertEqual(self.execute()["counts"][CONFLICT],3)

    def test_bound_conflict_with_manual_rule(self):
        self.c.update(bindings=self.bindings,key=["sample"])
        with self.assertRaisesRegex(ValueError,"冲突 key"):
            self.execute(True)
        self.assertFalse((self.out/"result.json").exists())

    def test_bound_wrong_factor(self):
        self.c.update(bindings=self.bindings,factors={"mg":"1","g":"1"})
        with self.assertRaisesRegex(ValueError,"冲突 factors"):
            self.execute(True)

    def test_invalid_path(self):
        self.c={"bindings":{"key":[-1,"identity"]}}
        with self.assertRaisesRegex(ValueError,"路径"):
            self.execute(True)

    def test_missing_reference(self):
        self.c={"bindings":self.bindings}
        with self.assertRaisesRegex(ValueError,"dictionary"):
            self.execute()

    def test_decimal_and_snapshot(self):
        self.c={"bindings":self.bindings}
        self.dictionary.write_text(json.dumps(self.doc).replace("1000","1000.00000000000000000000000000001"))
        doc=self.execute(True)
        self.assertEqual(doc["records"][1]["value"],"1000.00000000000000000000000000001")
        self.assertEqual((self.out/"table-01/config.json").read_bytes(),self.rules.read_bytes())
        self.assertEqual(read_json(self.out/"table-01/rules.json")["numeric_missing"],["-900"])
        self.assertEqual(doc,verify(self.tables,self.out,"X",dictionary=self.dictionary))
        self.dictionary.write_text(json.dumps(self.doc))
        with self.assertRaisesRegex(ValueError,"复算不一致"):
            verify(self.tables,self.out,"X",dictionary=self.dictionary)

    def test_same_config_new_dictionary(self):
        self.c={"bindings":self.bindings}
        first=self.execute(True)
        self.assertEqual([r["status"] for r in first["records"]],[CONFLICT,CONFLICT,UNIQUE])
        self.doc[0].update(identity=["sample","visit","day"],value="mass",src="u",multipliers={"mg":1,"kg":1e6})
        write_json(self.dictionary,self.doc)
        self.data.write_text("sample,visit,day,mass,u\na,1,0,1000000,mg\na,1,0,1,kg\na,1,1,5,mg\n")
        other=generate(self.tables,self.out.parent/"updated","X",dictionary=self.dictionary)
        self.assertEqual([r["status"] for r in other["records"]],[SAME,SAME,UNIQUE])
        self.assertEqual(other["sources"][0]["config_sha256"],first["sources"][0]["config_sha256"])
        self.assertNotEqual(other["sources"][0]["dictionary_sha256"],first["sources"][0]["dictionary_sha256"])

    def test_inspect_no_artifacts(self):
        write_json(self.rules,self.c)
        check=prepare(self.data,self.rules)[-1]
        self.assertFalse(check["issues"])
        self.assertFalse(self.out.exists())


if __name__=="__main__":
    unittest.main(verbosity=2)
