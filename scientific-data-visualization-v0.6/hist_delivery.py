"""Work-order binding and reproducibility for the verified histogram branch."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import shutil
import histogram
import hist_contract


def digest(p):
    return sha256(p.read_bytes()).hexdigest()


def wrap(case,task,source,binding,out,preview_spec=None,font=None):
    c=json.loads(case.read_text(encoding="utf-8-sig"),object_pairs_hook=histogram.unique_object,parse_constant=histogram.reject_constant)
    spec=json.loads(binding.read_text(encoding="utf-8-sig"))
    if not c.get("case_id") or c["case_id"]!=spec.get("case_id") or not c.get("output_contract"):
        raise ValueError("case ID or original output contract unavailable; check actual task")
    if out.resolve() in {v.resolve().parent for v in (case,task,source,binding)} or out.is_symlink():
        raise ValueError("use a fresh, separate output directory")
    if (preview_spec is None)!=(font is None):raise ValueError("preview specification and font must both be supplied")
    seen=histogram.run("render",source,binding,out)
    checked=histogram.run("verify",source,binding,out)
    for k in ("case_id","source_records","plotted","unplotted","bins"):
        if checked[k]!=seen[k]:raise ValueError("histogram independent scan disagrees")
    shutil.copyfile(Path(__file__).resolve().with_name("histogram.py"),out/"histogram.py")
    shutil.copyfile(binding,out/"binding.json")
    with (out/"REPLAY.md").open("x",encoding="utf-8",newline="\n") as file:
        file.write("Reproduce from original source in a fresh directory:\n"
                   "    python -B histogram.py render ORIGINAL_SOURCE binding.json FRESH_OUTPUT\n"
                   "    python -B histogram.py verify ORIGINAL_SOURCE binding.json FRESH_OUTPUT\n"
                   "See audit.json and unplotted.csv for binding evidence and exclusions.\n")
    final={"case_id":c["case_id"],"status":"review" if seen["unplotted"] else "ok",
           "artifacts":["figure.svg","bins.csv","row-map.csv","unplotted.csv","caption.md","audit.json","histogram.py","binding.json","REPLAY.md"],
           "sources":[{"path":source.name,"sha256":digest(source)},{"path":case.name,"sha256":digest(case)},{"path":task.name,"sha256":digest(task)}],
           "uncertainty":"Counts only for explicit equal-width bins. No density, probability, trend or imputation; unplotted records remain in the ledger. SVG only, no unmeasured PNG/PDF properties claimed.",
           "change_log":{"imputed":0,"deleted":0,"not_plotted":seen["unplotted"]}}
    if preview_spec is not None:
        try:
            import hist_preview
            hist_preview.run("render",source,binding,out,preview_spec,font)
            hist_preview.run("verify",source,binding,out,preview_spec,font)
            for name in ("hist_preview.py","preview_png.py","chart.py","requirements-preview.txt"):
                shutil.copyfile(Path(__file__).resolve().with_name(name),out/name)
            shutil.copyfile(preview_spec,out/"preview-spec.json")
            final["artifacts"]+=["figure.png","preview-audit.json","hist_preview.py","preview_png.py","chart.py","requirements-preview.txt","preview-spec.json"]
            final["uncertainty"]=final["uncertainty"].replace("SVG only, no unmeasured PNG/PDF properties claimed.",
                "PNG width, DPI, visual pixel reconstruction and nominal point size verified; no PDF or publication-grade render claim.")
            with (out/"REPLAY.md").open("a",encoding="utf8",newline="\n") as file:
                file.write("Optional PNG requires Pillow and prior approved font bytes. From this folder:\n"
                           "    python -B hist_preview.py render ORIGINAL_SOURCE binding.json FRESH_OUTPUT preview-spec.json FONT_FILE\n"
                           "    python -B hist_preview.py verify ORIGINAL_SOURCE binding.json FRESH_OUTPUT preview-spec.json FONT_FILE\n")
        except (ValueError,OSError,ImportError,TypeError,KeyError) as e:
            final["status"]="partial"
            final["uncertainty"]+=f" PNG preview was not verified: {e}."
    try:
        hist_contract.check(final,c["output_contract"])
    except ValueError as e:
        final["status"]="partial"
        final["uncertainty"]+=f" Original output contract not satisfied or not safely understood: {e}."
    if any(not (out/n).is_file() or (out/n).is_symlink() for n in final["artifacts"]):
        raise ValueError("listed deliverable was not actually written as a regular file")
    with (out/"result.json").open("x",encoding="utf8",newline="\n") as file:
        json.dump(final,file,ensure_ascii=False,indent=2);file.write("\n")
    return {"ok":final["status"]!="partial",**{k:checked[k] for k in ("case_id","plotted","unplotted","bins")}}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for k in ("case","task","source","binding","output"):
        p.add_argument("--"+k,type=Path,required=True)
    p.add_argument("--preview-spec",type=Path)
    p.add_argument("--font",type=Path)
    a=p.parse_args()
    try:r=wrap(a.case,a.task,a.source,a.binding,a.output,a.preview_spec,a.font)
    except (ValueError,OSError,TypeError,KeyError) as e:
        print(json.dumps({"ok":False,"error":str(e)},ensure_ascii=True));return 2
    print(json.dumps(r,ensure_ascii=True))
    return 0 if r["ok"] else 2
if __name__=="__main__":raise SystemExit(main())
