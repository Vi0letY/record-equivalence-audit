"""Independent TIFF preflight; only metrics explicitly supported here."""
import argparse
import json
from hashlib import sha256
from math import isfinite
from pathlib import Path
from PIL import Image

COMP = {1:"none", 5:"lzw", 8:"deflate", 32946:"deflate", 32773:"packbits", 7:"jpeg"}
MEASURES = {"format","width_px","height_px","dpi_x","dpi_y","width_mm","height_mm","mode","compression","bytes","frames","decodable"}

def scan(path):
    with Image.open(path) as im:
        if im.format != "TIFF":
            raise ValueError("actual file is not TIFF")
        width, height = im.size
        tags = im.tag_v2
        unit = tags.get(296)
        x, y = tags.get(282), tags.get(283)
        dpi_x = dpi_y = None
        if unit in (2,3) and x is not None and y is not None:
            factor = 1 if unit == 2 else 2.54
            dpi_x, dpi_y = float(x)*factor, float(y)*factor
            if not all(isfinite(n) and n > 0 for n in (dpi_x,dpi_y)):
                dpi_x = dpi_y = None
        mode, codec, frames = im.mode, tags.get(259), im.n_frames
        # This prototype accepts one-frame artwork and decodes that complete frame.
        im.load()
    return dict(format="TIFF",width_px=width,height_px=height,dpi_x=dpi_x,dpi_y=dpi_y,
                width_mm=width/dpi_x*25.4 if dpi_x else None,height_mm=height/dpi_y*25.4 if dpi_y else None,
                mode=mode,compression=COMP.get(codec),bytes=path.stat().st_size,frames=frames,decodable=True)

def check(requirements, path):
    if not isinstance(requirements,dict) or not requirements:
        raise ValueError("nonempty explicit spec required")
    observed, error = {}, None
    try:
        observed = scan(path)
    except (OSError,ValueError,SyntaxError,ZeroDivisionError,Image.DecompressionBombError) as e:
        error = str(e)
    result={}
    for k, rule in requirements.items():
        if not isinstance(rule,dict) or 'value' not in rule or set(rule)-{'value','atol','op'}:
            raise ValueError(f"bad check: {k}")
        expected = rule["value"]
        seen = observed.get(k)
        op, tol = rule.get("op","eq"),rule.get("atol",0)
        if type(tol) not in (int,float) or not isfinite(tol) or tol < 0 or op not in ("eq","min","max"):
            raise ValueError("bad comparison")
        if k not in MEASURES or seen is None:
            ok = False
        elif type(expected) in (int,float) and type(seen) in (int,float):
            ok = isfinite(expected) and (abs(seen-expected)<=tol if op=="eq" else seen+tol>=expected if op=="min" else seen-tol<=expected)
        else:
            ok = op=="eq" and type(seen)==type(expected) and seen==expected
        result[k] = {"required":expected,"measured":seen,"pass":bool(ok)}
        if seen is None:
            result[k]["note"]="not measured; cannot claim compliance"
    return {"file":path.name,"sha256":sha256(path.read_bytes()).hexdigest() if path.is_file() else None,
            "checks":result,"all_pass":not error and observed.get("frames")==1 and all(v["pass"] for v in result.values()),"read_error":error}

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("spec",type=Path); ap.add_argument("file",type=Path)
    args=ap.parse_args()
    report=check(json.loads(args.spec.read_text(encoding="utf-8-sig")),args.file)
    print(json.dumps(report,ensure_ascii=True,indent=2))
    return 0 if report["all_pass"] else 2

if __name__=="__main__":
    raise SystemExit(main())
