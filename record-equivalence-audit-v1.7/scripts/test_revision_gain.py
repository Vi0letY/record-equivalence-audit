"""Same input, stale manual mapping vs order-selected mapping. Synthetic only."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from audit import SAME, UNIQUE, REVIEW, write_json
from batch import generate,verify

EX = Path(__file__).resolve().parent.parent/"examples"


class RevisionGain(unittest.TestCase):
    def test_revision_gain(self):
        with TemporaryDirectory() as td:
            work=Path(td)
            manual=work/"old.json"
            write_json(manual,dict(key=["plate"],key_source="revisions.md L4",value="old_value",
                                   unit="old_unit",target="µm",unit_source="revisions.md L6–7",
                                   factors={"µm":"1","mm":"1000"},numeric_missing=["-8"],
                                   missing_source="revisions.md L8"))
            truth=[(SAME,"250",[1,2]),(SAME,"250",[1,2]),(UNIQUE,"300",[3]),
                   (REVIEW,None,[4,5]),(REVIEW,None,[4,5])]
            for label,cfg,options,expected in [
                ("stale",manual,{},(2,0)),
                ("selected",EX/"films.json",dict(dictionary=EX/"revisions.md",order=EX/"order.txt"),(5,5))]:
                params=([(EX/"films.csv",cfg)],work/label,"film")
                report=generate(*params,**options)
                self.assertEqual(report,verify(*params,**options))
                records=report["records"]
                status=sum(r["status"]==status for r,(status,_,_) in zip(records,truth,strict=True))
                full=sum((r["status"],r["value"],r["members"])==row for r,row in zip(records,truth,strict=True))
                self.assertEqual((status,full),expected)
                print(f"{label}: status={status}/5, status+value+members={full}/5")


if __name__=="__main__":
    unittest.main(verbosity=2)
