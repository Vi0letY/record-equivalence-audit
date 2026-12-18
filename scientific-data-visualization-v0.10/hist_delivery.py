"""Create or independently recheck this skill's histogram delivery (offline)."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import shutil
import csv
import histogram
import hist_contract

TRUSTED = Path(__file__).resolve().parent
CORE = ["figure.svg", "bins.csv", "row-map.csv", "unplotted.csv", "caption.md",
        "audit.json", "histogram.py", "binding.json", "REPLAY.md"]
PNG_CODE = ["hist_preview.py", "preview_png.py", "chart.py", "requirements-preview.txt"]
PNG = ["figure.png", "preview-audit.json", *PNG_CODE, "preview-spec.json"]
BASE_NOTE = ("Counts only for explicit equal-width bins. No density, probability, trend or imputation; "
             "unplotted records remain in the ledger. ")
SVG_NOTE = "SVG only, no unmeasured PNG/PDF properties claimed."
PNG_NOTE = "PNG width, DPI, visual pixel reconstruction, nominal point size and used code points in the supplied font verified; no shaping, PDF or publication-grade claim."
REPLAY = ("Reproduce from original source in a fresh directory:\n"
          "    python -B histogram.py render ORIGINAL_SOURCE binding.json FRESH_OUTPUT\n"
          "    python -B histogram.py verify ORIGINAL_SOURCE binding.json FRESH_OUTPUT\n"
          "See audit.json and unplotted.csv for binding evidence and exclusions.\n")
PNG_REPLAY = ("Optional PNG requires Pillow, FontTools and prior approved font bytes. See requirements-preview.txt. From this folder:\n"
              "    python -B hist_preview.py render ORIGINAL_SOURCE binding.json FRESH_OUTPUT preview-spec.json FONT_FILE\n"
              "    python -B hist_preview.py verify ORIGINAL_SOURCE binding.json FRESH_OUTPUT preview-spec.json FONT_FILE\n")


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"),
                      object_pairs_hook=histogram.unique_object,
                      parse_constant=histogram.reject_constant)


def inputs(case, task, source, binding, out, preview_spec, font):
    if (preview_spec is None) != (font is None):
        raise ValueError("preview specification and font must both be supplied")
    if out.is_symlink() or TRUSTED.is_relative_to(out.resolve()):
        raise ValueError("use a separate output directory")
    for p in (case, task, source, binding, preview_spec, font):
        if p is not None and p.resolve().is_relative_to(out.resolve()):
            raise ValueError("originals and approved bindings must be external to the delivery")
    c = read_json(case)
    spec = histogram.load_spec(histogram.read_bytes(binding, 65536))
    if not isinstance(c, dict) or c.get("case_id") != spec.case_id or not c.get("output_contract"):
        raise ValueError("case ID or original output contract unavailable; check actual task")
    return c


def manifest(case, task, source, checked, png):
    excluded = checked["unplotted"]
    return {
        "case_id": checked["case_id"], "status": "review" if excluded else "ok",
        "artifacts": CORE + (PNG if png else []),
        "sources": [{"path": p.name, "sha256": sha256(p.read_bytes()).hexdigest()}
                    for p in (source, case, task)],
        "uncertainty": BASE_NOTE + (PNG_NOTE if png else SVG_NOTE),
        "change_log": {"imputed": 0, "deleted": 0, "not_plotted": excluded},
    }


def summary(checked, ok):
    return {"ok": ok, **{k: checked[k] for k in ("case_id", "plotted", "unplotted", "bins")}}


def verify_delivery(case, task, source, binding, out, preview_spec=None, font=None):
    """Validate from trusted originals. Files in out are only ever read as data."""
    c = inputs(case, task, source, binding, out, preview_spec, font)
    if not out.is_dir():
        raise ValueError("missing delivery directory")
    names = set()
    for p in out.iterdir():
        if p.is_symlink() or not p.is_file():
            raise ValueError(f"unexpected nonregular file: {p.name}")
        names.add(p.name)
    if "result.json" not in names:
        raise ValueError("missing result.json")
    actual = read_json(out / "result.json")
    if not isinstance(actual, dict) or actual.get("status") == "partial":
        raise ValueError("result missing or explicitly partial")
    hist_contract.check(actual, c["output_contract"])
    declared = actual.get("artifacts")
    if not isinstance(declared, list) or not all(isinstance(x, str) for x in declared):
        raise ValueError("missing or invalid artifact list")
    # Do not open arbitrary paths from a submitted manifest. Only trusted names are read.
    png = preview_spec is not None
    if not png and (set(PNG) & (names | set(declared))):
        raise ValueError("preview requires an externally reviewed specification and font")
    expected = CORE + (PNG if png else [])
    if set(declared) != set(expected) or len(declared) != len(expected):
        raise ValueError("artifact manifest inconsistent with the requested delivery")
    if names != set(expected) | {"result.json"}:
        raise ValueError("actual output files differ from the artifact manifest")
    refs = {"binding.json": binding, "histogram.py": TRUSTED / "histogram.py"}
    if png:
        refs["preview-spec.json"] = preview_spec
        refs.update({n: TRUSTED / n for n in PNG_CODE})
    for name, ref in refs.items():
        if (out / name).read_bytes() != ref.read_bytes():
            raise ValueError(f"{name} differs from the external binding or trusted code")
    if (out / "REPLAY.md").read_bytes() != (REPLAY + (PNG_REPLAY if png else "")).encode():
        raise ValueError("replay instructions differ from the checked workflow")
    checked = histogram.run("verify", source, binding, out)
    if not hist_contract.equal(actual, manifest(case, task, source, checked, png)):
        raise ValueError("result does not match current inputs, provenance or counts")
    if png:
        import hist_preview
        hist_preview.run("verify", source, binding, out, preview_spec, font)
    return summary(checked, True)


def wrap(case, task, source, binding, out, preview_spec=None, font=None):
    c = inputs(case, task, source, binding, out, preview_spec, font)
    seen = histogram.run("render", source, binding, out)
    checked = histogram.run("verify", source, binding, out)
    if summary(checked, True) != summary(seen, True):
        raise ValueError("histogram independent scan disagrees")
    shutil.copyfile(TRUSTED / "histogram.py", out / "histogram.py")
    shutil.copyfile(binding, out / "binding.json")
    png = False
    issue = ""
    if preview_spec is not None:
        try:
            import hist_preview
            hist_preview.run("render", source, binding, out, preview_spec, font)
            for name in PNG_CODE:
                shutil.copyfile(TRUSTED / name, out / name)
            shutil.copyfile(preview_spec, out / "preview-spec.json")
            png = True
        except (ValueError, OSError, ImportError, TypeError, KeyError) as exc:
            issue = f" PNG preview was not verified: {exc}."
    with (out / "REPLAY.md").open("x", encoding="utf-8", newline="\n") as f:
        f.write(REPLAY + (PNG_REPLAY if png else ""))
    final = manifest(case, task, source, checked, png)
    if issue:
        final["status"] = "partial"
        final["uncertainty"] += issue
    try:
        hist_contract.check(final, c["output_contract"])
    except ValueError as exc:
        final["status"] = "partial"
        final["uncertainty"] += f" Original output contract not satisfied or not safely understood: {exc}."
    with (out / "result.json").open("x", encoding="utf-8", newline="\n") as f:
        json.dump(final, f, ensure_ascii=False, indent=2)
        f.write("\n")
    if final["status"] == "partial":
        return summary(checked, False) | {"error": final["uncertainty"]}
    return verify_delivery(case, task, source, binding, out, preview_spec, font)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for k in ("case", "task", "source", "binding", "output"):
        p.add_argument("--" + k, type=Path, required=True)
    p.add_argument("--preview-spec", type=Path)
    p.add_argument("--font", type=Path)
    p.add_argument("--verify-only", action="store_true",
                   help="recheck the entire existing delivery without writing to it")
    a = p.parse_args()
    try:
        command = verify_delivery if a.verify_only else wrap
        r = command(a.case, a.task, a.source, a.binding, a.output, a.preview_spec, a.font)
    except (ValueError, OSError, ImportError, TypeError, KeyError, csv.Error,
            ArithmeticError, histogram.ET.ParseError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=True))
        return 2
    print(json.dumps(r, ensure_ascii=True))
    return 0 if r["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
