"""Offline checks. Run with python -B scripts/test_audit.py."""
import csv
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from audit import run, UNIQUE, SAME, CONFLICT, REVIEW

EX = Path(__file__).resolve().parent.parent / "examples"


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def read(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


class AuditTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.config = load(EX / "rules.json")
        self.rows = read(EX / "six.csv")[:2]

    def check(self, expected):
        src, cfg, out = self.dir / "in.csv", self.dir / "rules.json", self.dir / "out"
        cfg.write_text(json.dumps(self.config), encoding="utf-8")
        with src.open("w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, self.rows[0] if self.rows else ["id"])
            writer.writeheader()
            writer.writerows(self.rows)
        raw = src.read_bytes()
        result = run(src, cfg, out, "local")
        self.assertEqual(result, load(out / "result.json"))
        self.assertEqual(raw, src.read_bytes())
        self.assertEqual(raw, (out / "source.csv").read_bytes())
        for file, digest in result["sha256"].items():
            self.assertEqual(digest, hashlib.sha256((out / file).read_bytes()).hexdigest())
        self.output = read(out / "rows.csv")
        self.groups = load(out / "groups.json")
        self.summary = result["summary"]
        self.assertEqual(expected, [r["audit_status"] for r in self.output])
        for a, b in zip(self.rows, self.output, strict=True):
            self.assertEqual(a, {k: b[k] for k in a})
        self.assertEqual(len(expected), self.summary["output_rows"])
        for s, v in self.summary["by_row"].items():
            self.assertEqual(v, expected.count(s))
        for s, v in self.summary["by_group"].items():
            self.assertEqual(v, sum(g["status"] == s for g in self.groups))
        self.assertTrue(all(self.summary[k] == 0 for k in ("deleted", "overwritten", "imputed")))
        return result

    def test_six(self):
        self.rows = read(EX / "six.csv")
        self.check([SAME, SAME, CONFLICT, CONFLICT, UNIQUE, UNIQUE])
        self.assertEqual([g["rows"] for g in self.groups], [[1, 2], [3, 4], [5], [6]])
        self.assertEqual([r["audit_normalized_value"] for r in self.output],
                         ["0.8", "0.8", "1.2", "0.12", "1.5", "3"])
        self.assertEqual(self.output[1]["audit_related_rows"], "[1]")
        self.assertEqual(self.summary["key_changes"], 1)
        self.assertEqual(self.summary["unit_conversions"], 4)

    def test_no_key(self):
        del self.config["key"]
        self.check([REVIEW, REVIEW])
        self.assertEqual(self.groups, [])

    def test_missing_key_evidence(self):
        self.config["key_source"] = ""
        self.check([REVIEW, REVIEW])
        self.assertEqual(self.summary["ungrouped"], 2)

    def test_blanks_not_a_group(self):
        for r in self.rows:
            r["time"] = " "
        self.check([REVIEW, REVIEW])
        self.assertEqual(self.groups, [])

    def test_no_key_coercion(self):
        self.config.pop("normalize")
        self.check([UNIQUE, UNIQUE])

    def test_unknown_unit_blocks_equivalence(self):
        self.rows[1]["unit"] = "ug/L"
        self.check([REVIEW, REVIEW])
        self.assertEqual(self.output[1]["audit_normalized_value"], "")
        self.assertEqual(self.groups[0]["unresolved_rows"], [2])

    def test_missing_unit_evidence(self):
        del self.config["unit_source"]
        self.check([REVIEW, REVIEW])
        self.assertEqual(self.summary["unit_conversions"], 0)

    def test_empty_unit(self):
        self.rows[1]["unit"] = ""
        self.check([REVIEW, REVIEW])

    def test_partial_conflict(self):
        self.rows[1]["concentration"] = "801"
        self.rows.append(dict(self.rows[0], concentration="NT"))
        self.check([CONFLICT, CONFLICT, REVIEW])
        self.assertEqual(self.groups[0]["status"], CONFLICT)
        self.assertEqual(self.groups[0]["unresolved_rows"], [3])

    def test_protected(self):
        self.rows = [dict(self.rows[0], concentration=v)
                     for v in ("NT", "ND", "-999", "<0.5", "", "≥1", "NaN", "0")]
        self.check([REVIEW] * len(self.rows))
        self.assertEqual([r["audit_normalized_value"] for r in self.output], [""] * 7 + ["0"])

    def test_zero_is_numeric(self):
        self.rows[0]["concentration"] = "0"
        self.rows[1]["concentration"] = "0.00"
        self.check([SAME, SAME])

    def test_no_float_loss(self):
        self.rows[0]["concentration"] = "1.00000000000000000000000000001"
        self.rows[1]["concentration"] = "1e3"
        self.check([CONFLICT, CONFLICT])

    def test_fixed_unit(self):
        del self.config["unit"]
        self.config["fixed_unit"] = "mg/L"
        for r in self.rows:
            del r["unit"]
        self.check([CONFLICT, CONFLICT])

    def test_rounding(self):
        self.rows = read(EX / "rounding.csv")
        self.config = load(EX / "rounding.json")
        self.check([REVIEW, REVIEW])
        self.assertEqual(self.output[0]["audit_interval"], "[1.195, 1.205)")
        self.assertEqual(self.output[1]["audit_interval"], "[1.2035, 1.2045)")

    def test_unknown_rounding(self):
        self.config["rounding"] = {"mode": "unknown"}
        self.check([REVIEW, REVIEW])

    def test_touching_intervals(self):
        self.config = load(EX / "rounding.json")
        self.rows = [dict(self.rows[0], time=t, concentration=v, step="1")
                     for t, v in [("a", "0"), ("a", "1"), ("b", "0"), ("b", "-1")]]
        self.check([CONFLICT] * 4)
        self.assertEqual(self.output[3]["audit_interval"], "(-1.5, -0.5]")

    def test_large_group_index(self):
        self.rows *= 100
        self.check([SAME] * 200)
        self.assertEqual(self.output[0]["audit_related_rows"], "groups.json#G01")
        self.assertEqual(len(self.groups[0]["rows"]), 200)

    def test_empty(self):
        self.rows = []
        self.assertEqual(self.check([])["status"], "empty")

    def test_never_overwrite(self):
        out = self.dir / "out"
        run(EX / "six.csv", EX / "rules.json", out, "first")
        with self.assertRaises(FileExistsError):
            run(EX / "rounding.csv", EX / "rounding.json", out, "second")
        self.assertEqual(load(out / "result.json")["case_id"], "first")

    def test_invalid_files(self):
        src = self.dir / "bad.csv"
        out = self.dir / "out"
        for raw in (b"", b"a,a\n1,2", b"a,b\n1", b"a\n\xff", b"a\n\n"):
            src.write_bytes(raw)
            with self.assertRaises(ValueError):
                run(src, EX / "rules.json", out, "invalid")
            self.assertFalse(out.exists())

    def test_bad_factor(self):
        self.config["factors"]["mg/L"] = "2"
        with self.assertRaises(ValueError):
            self.check([])
        self.assertFalse((self.dir / "out").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
