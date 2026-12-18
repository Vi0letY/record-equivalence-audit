"""Independently reread actual locked SVGs and compare each wanted PNG's decoded pixels."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from PIL import Image
import series


def pixels(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError("invalid path for preview")
    with Image.open(path) as im:
        if im.format!="PNG" or im.width*im.height>16_000_000 or getattr(im,"n_frames",1)!=1:
            raise ValueError("invalid PNG canvas")
        im.load()
        rgba=im.convert("RGBA")
        return rgba.size,hashlib.sha256(rgba.tobytes()).hexdigest()


def execute(args):
    args.action="verify"
    verified=series.run(args)
    manifest=series.j(args.out/"series-map.json")
    previews=[]
    with TemporaryDirectory(prefix="g01-independent-") as tmp:
        for f_id,item in manifest["figures"].items():
            if "png" not in item:
                continue
            exe=shutil.which(args.inkscape)
            if not exe:
                raise ValueError("Inkscape not available; pixel equivalence is unverified")
            svg=args.out/(f_id+".svg")
            actual=args.out/(f_id+".png")
            fresh=Path(tmp)/(f_id+".png")
            series.export_png(svg,fresh,item["canvas"][0],exe)
            if pixels(actual)!=pixels(fresh):
                raise ValueError(f"{f_id}: actual PNG pixels differ from a repeat rendering of the locked SVG")
            previews.append(f_id)
    return dict(verified,pixel_replay=previews,scope="same-exporter pixel pairing; not evaluation of the model, semantic correctness or other rendering engines")


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for k in ("case","task","lock","style","assets","out"):
        p.add_argument("--"+k,required=True,type=Path)
    p.add_argument("--inkscape",default="inkscape")
    a=p.parse_args()
    try:r=execute(a)
    except (OSError,ValueError,TypeError,KeyError,RuntimeError) as e:
        report={"ok":False,"detail":str(e)}
        if isinstance(e,series.LockError):
            report["code"]=e.code
        print(json.dumps(report,ensure_ascii=True));return 2
    print(json.dumps(r,ensure_ascii=True));return 0

if __name__=="__main__":raise SystemExit(main())
