"""Optional raster of a histogram that already passed independent source verification."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import math
from PIL import Image
import histogram
from preview_png import raster

def digest(path):
    return sha256(path.read_bytes()).hexdigest()

def settings(path,font):
    x=json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(x,dict) or set(x)!={"width_mm","dpi","min_pt","font_sha256"}:
        raise ValueError("reviewed preview specification must declare width_mm,dpi,min_pt,font_sha256")
    if (type(x["width_mm"]) is not int or not 85<=x["width_mm"]<=210 or type(x["dpi"]) is not int
        or not 72<=x["dpi"]<=600 or type(x["min_pt"]) not in (int,float)
        or not math.isfinite(x["min_pt"]) or not 0<x["min_pt"]<=100):
        raise ValueError("invalid reviewed physical properties")
    if not font.is_file() or digest(font)!=x["font_sha256"]:
        raise ValueError("font bytes differ from independently selected digest")
    return x

def run(mode,source,binding,out,preview_spec,font):
    opt=settings(preview_spec,font)
    histogram.run("verify",source,binding,out)
    svg=out/"figure.svg"; png=out/"figure.png"; report=out/"preview-audit.json"
    want,pt=raster(svg,font,float(opt["width_mm"]),opt["dpi"],opt["min_pt"],kind="histogram")
    if mode=="render":
        if png.exists() or report.exists():raise ValueError("PNG already exists; do not overwrite a prior delivery")
        with png.open("xb") as f:want.save(f,format="PNG",dpi=(opt["dpi"],opt["dpi"]))
    if not png.is_file() or png.is_symlink():raise ValueError("missing regular figure.png")
    with Image.open(png) as got:
        if getattr(got,"is_animated",False) or getattr(got,"n_frames",1)!=1:
            raise ValueError("expected one static PNG frame; animated previews are not accepted")
        if got.format!="PNG" or got.size!=want.size or got.mode!="RGB":
            raise ValueError("delivered PNG does not have the requisites")
        got.load()
        dpi=got.info.get("dpi")
        if not dpi or max(abs(v-opt["dpi"]) for v in dpi)>.1:
            raise ValueError("actual PNG DPI does not match reviewed DPI")
        if got.tobytes()!=want.tobytes():
            raise ValueError("PNG pixels differ from fresh render of source-verified histogram")
    receipt={"dpi":list(dpi),"png_pixels":list(want.size),"target_width_mm":opt["width_mm"],
             "min_nominal_text_pt":pt,"source_svg_sha256":digest(svg),"font_sha256":opt["font_sha256"],
             "png_sha256":digest(png),"preview_spec_sha256":digest(preview_spec),
             "scope":"Narrow SVG-to-PNG preview; point size, canvas and used code points in font face 0 checked. Shaping, glyph design and publication suitability are not certified."}
    if mode=="render":
        with report.open("x",encoding="utf8",newline="\n") as f:
            json.dump(receipt,f,ensure_ascii=False,indent=2);f.write("\n")
    elif not report.is_file() or report.is_symlink() or json.loads(report.read_text(encoding="utf8"))!=receipt:
        raise ValueError("actual preview receipt does not agree with a fresh verification")
    return receipt

def main():
    q=argparse.ArgumentParser(description=__doc__)
    q.add_argument("mode",choices=("render","verify"))
    for k in ("source","binding","out","preview_spec","font"):q.add_argument(k,type=Path)
    a=q.parse_args()
    try:r=run(a.mode,a.source,a.binding,a.out,a.preview_spec,a.font)
    except (ValueError,OSError,TypeError,KeyError) as e:
        print(json.dumps({"ok":False,"error":str(e)}));return 2
    print(json.dumps({"ok":True,**r}));return 0
if __name__=="__main__":raise SystemExit(main())
