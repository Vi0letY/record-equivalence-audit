"""Orchestrate the plotted artifacts and an externally reviewed delivery checklist."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import sys

import chart
import delivery_gate


def verify_pixels(source,binding,out,font,png_spec):
    from PIL import Image
    import preview_png
    report=chart.read_json(out/"preview-audit.json")
    if chart.checksum(font)!=report.get("font_sha256"):
        raise ValueError("font differs from the actual export")
    expected,_=preview_png.raster(out/"figure.svg",font,png_spec["width_mm"],png_spec["dpi"],png_spec["min_pt"])
    with Image.open(out/"figure.png") as have:
        have.load()
        if have.mode!=expected.mode or have.size!=expected.size or have.tobytes()!=expected.tobytes():
            raise ValueError("PNG pixels do not match an independent repeat render of the verified SVG")


def run(a):
    plan=chart.read_json(a.checklist)
    configured=a.binding
    case=chart.read_json(a.case)
    if not isinstance(case.get("case_id"),str) or chart.read_json(configured).get("case_id")!=case["case_id"]:
        raise ValueError("binding case_id differs from original case_id")
    png=plan["png"]
    suite=["chart.py","preview_png.py"] if png is not None else ["chart.py"]
    expected={"spec":"binding.json","scripts":suite,"instructions":"REPLAY.md"}
    if plan["replay"]!=expected:
        raise ValueError("deliver.py replay paths do not match the approved checklist")
    if (a.output.resolve() in {x.resolve().parent for x in (a.case,a.task,a.source,a.checklist)}
        or a.output.is_symlink()):
        raise ValueError("use a separate fresh output directory")
    if a.verify_only:
        chart.verify(a.source,configured,a.output)
    else:
        here=Path(__file__).resolve().parent
        chart.render(a.source,configured,a.output)
        chart.verify(a.source,configured,a.output)
        png_issue=None
        emitted_suite=suite
        if png is not None:
            try:
                if a.font is None:raise ValueError("explicit font file required; cannot attest PNG")
                import preview_png
                preview_png.run(a.source,configured,a.output,a.font,png["width_mm"],png["dpi"],png["min_pt"])
            except (ImportError,OSError,ValueError) as exc:
                # Keep the source-verified SVG, but never present it as the full requested delivery.
                png_issue=f"PNG was not verified: {exc}."
                emitted_suite=["chart.py"]
        for name in emitted_suite:
            shutil.copyfile(here/name,a.output/name)
        shutil.copyfile(configured,a.output/"binding.json")
        extras=["binding.json",*emitted_suite,"REPLAY.md"]
        replay="""# Reproduce this scatterplot
Use the original source supplied with this case, unchanged, outside outputs. In a fresh directory run:
    python -B chart.py render ORIGINAL_SOURCE binding.json FRESH_OUTPUT
    python -B chart.py verify ORIGINAL_SOURCE binding.json FRESH_OUTPUT
Data exclusion and plot transformations are defined in binding.json and audited in plot-data.csv.
"""
        if png is not None and png_issue is None:
            replay+=f"""PNG: use Pillow >=10,<14, FontTools >=4,<5 and the same font file (SHA-256 {chart.checksum(a.font)}).
    python -B preview_png.py ORIGINAL_SOURCE binding.json FRESH_OUTPUT EXPLICIT_FONT --width-mm {png['width_mm']} --dpi {png['dpi']} --min-pt {png['min_pt']}
"""
            extras+=["figure.png","preview-audit.json"]
        with (a.output/"REPLAY.md").open("x",encoding="utf8",newline="\n") as f:f.write(replay)
        final=chart.read_json(a.output/"result.json")
        final["artifacts"]+=extras
        if png_issue is not None:
            final["status"]="partial"
            final["uncertainty"]+=" "+png_issue
        # Only this invocation's new result, never an existing result.
        (a.output/"result.json").write_text(json.dumps(final,ensure_ascii=False,indent=2)+"\n",encoding="utf8")
        if png_issue is not None:
            raise ValueError(png_issue)
    result=delivery_gate.verify(a.case,a.task,a.source,a.checklist,a.output)
    if png is not None:
        if a.font is None:raise ValueError("explicit font needed for independent repeated rendering")
        verify_pixels(a.source,configured,a.output,a.font,png)
        result["replayed_png_pixels_match"]=True
    return result


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for k in ("case","task","source","binding","checklist","output"):
        p.add_argument("--"+k,type=Path,required=True)
    p.add_argument("--font",type=Path)
    p.add_argument("--verify-only",action="store_true")
    a=p.parse_args()
    try:
        result=run(a)
    except (ValueError,TypeError,KeyError,OSError,ImportError,delivery_gate.CheckError) as exc:
        print(json.dumps({"ok":False,"error":str(exc)},ensure_ascii=True))
        return 2
    print(json.dumps(result,ensure_ascii=True))
    return 0

if __name__=="__main__":raise SystemExit(main())
