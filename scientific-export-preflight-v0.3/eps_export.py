"""EPS export, DSC geometry checks, and optional Ghostscript read-back."""
import importlib.util
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from PIL import Image

NUM=rb"[+-]?(?:\d+(?:\.\d*)?|\.\d+)"
SUP={"case_id","file_name","format","width_mm","height_mm","max_bytes","transparent"}

def dsc(path):
    b=path.read_bytes()
    header=b.splitlines()[0]
    if not (header.startswith(b"%!PS-Adobe-") and b"EPSF-" in header):
        raise ValueError("file is not a text EPSF")
    sizes={}
    for name in ("BoundingBox","HiResBoundingBox"):
        pattern=rb"^%%"+name.encode()+rb":[ \t]+("+NUM+rb")[ \t]+("+NUM+rb")[ \t]+("+NUM+rb")[ \t]+("+NUM+rb")[ \t]*\r?$"
        hits=re.findall(pattern,b,re.M)
        if hits:
            if len(set(hits))!=1:raise ValueError(f"conflicting DSC {name}")
            l,bottom,r,t=map(float,hits[0]);w,h=r-l,t-bottom
            if not all(math.isfinite(v) and v>0 for v in (w,h)):raise ValueError("invalid DSC extent")
            sizes[name]=[w*25.4/72,h*25.4/72]
    if "BoundingBox" not in sizes:raise ValueError("DSC BoundingBox missing")
    return sizes

def raster(path):
    app=os.environ.get("S06_GHOSTSCRIPT") or shutil.which("gswin64c") or shutil.which("gs")
    if not app:return None,{"reason":"Ghostscript unavailable; EPS rendering not measured"}
    with tempfile.TemporaryDirectory() as directory:
        preview=Path(directory)/"eps-preview.png"
        proc=subprocess.run([app,"-dSAFER","-dBATCH","-dNOPAUSE","-dEPSCrop","-sDEVICE=png16m","-r96",
                             "-sOutputFile="+str(preview),"-f",str(path.resolve())],capture_output=True,timeout=30)
        if proc.returncode or not preview.is_file():return False,{"reason":"Ghostscript did not render one complete image","exit":proc.returncode}
        with Image.open(preview) as im:
            im.load()
            pix=im.convert("RGB")
            nonuniform=any(lo!=hi for lo,hi in pix.getextrema())
            return nonuniform,{"tool":"Ghostscript","pixels":list(im.size),"nonuniform":nonuniform}

def alpha_risks(fig):
    from matplotlib.collections import Collection
    from matplotlib.image import AxesImage
    from matplotlib.lines import Line2D
    from matplotlib.patches import Patch
    from matplotlib.text import Text
    from matplotlib.colors import to_rgba
    def semialpha(x):
        return 0<float(x)<1
    for artist in fig.findobj():
        if not artist.get_visible():continue
        value=artist.get_alpha()
        if value is not None:
            if isinstance(value,(int,float)) and semialpha(value):return True
            if hasattr(value,"min") and value.size and (value.min()<1):return True
        if isinstance(artist,AxesImage):
            arr=artist.get_array()
            if arr is not None and getattr(arr,"ndim",0)==3 and arr.shape[-1]==4:
                max_value=255 if arr.dtype.kind in "ui" else 1
                if (arr[...,3]<max_value).any():return True
        if isinstance(artist,(Patch,Collection)):
            for color in (artist.get_facecolor(),artist.get_edgecolor()):
                if getattr(color,"ndim",0)==2:
                    if any(semialpha(c[3]) for c in color):return True
                elif len(color)==4 and semialpha(color[3]):return True
        if isinstance(artist,(Line2D,Text)):
            color=artist.get_color()
            if color is not None and semialpha(to_rgba(color)[3]):return True
    return False

def run_eps(req,script,out,cfg):
    import matplotlib
    matplotlib.use("Agg",force=True)
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure
    from export_artwork import dump,hash_file,inspect_label_bounds,positive
    width,height=(positive(cfg,k) for k in ("width_mm","height_mm"))
    if min(width,height)<1 or max(width,height)>1200:raise ValueError("unsupported EPS dimensions")
    name=cfg["file_name"]
    if not isinstance(name,str) or any(c in name for c in "/\\:") or not name.lower().endswith(".eps"):
        raise ValueError("use a local .eps file name")
    if cfg.get("transparent",False) not in (True,False) or ("transparent" in cfg and type(cfg["transparent"]) is not bool):
        raise ValueError("transparent must be boolean")
    if not out.is_dir() or any(out.iterdir()):raise ValueError("output directory must be empty")
    spec=importlib.util.spec_from_file_location("_s06_trusted_plot_eps",script)
    if spec is None or spec.loader is None:raise ValueError("unreadable plot script")
    mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod)
    file=out/name
    with matplotlib.rc_context({"savefig.bbox":None,"ps.fonttype":42}):
        fig=mod.make_figure()
        if not isinstance(fig,Figure):raise ValueError("make_figure() must return a Matplotlib Figure")
        FigureCanvasAgg(fig);fig.set_size_inches(width/25.4,height/25.4,forward=False)
        fig.set_dpi(96);fig.canvas.draw()
        labels,clipped=inspect_label_bounds(fig,fig.canvas.get_renderer())
        risk=alpha_risks(fig)
        with file.open("xb") as out_file:
            fig.savefig(out_file,format="eps",bbox_inches=None,transparent=False,facecolor="white")
    boxes=dsc(file)
    measured=boxes.get("HiResBoundingBox",boxes["BoundingBox"])
    tol=0.12 if "HiResBoundingBox" in boxes else (2*25.4/72+0.02)
    rendered,render_note=raster(file)
    checks={}
    def check(key,required,actual,pass_,evidence=None):
        checks[key]={"required":required,"measured":actual,"pass":bool(pass_)}
        if evidence is not None:checks[key]["evidence"]=evidence
    check("format","EPS","EPS",True)
    for k,i,want in (("width_mm",0,width),("height_mm",1,height)):
        check(k,want,measured[i],abs(measured[i]-want)<=tol,{"DSC_mm":boxes,"tolerance_mm":tol})
    check("renderable_nonuniform_page",True,rendered,rendered is True,render_note)
    check("source_text_inside_canvas",True,not clipped,not clipped,{"labels":labels,"issues":clipped[:32],"method":"Agg bounds"})
    check("source_semitransparency_detected",False,risk,not risk,"matplotlib EPS flattens unsupported transparency; rendered EPS alone is not evidence of preservation")
    if cfg.get("transparent"):
        check("transparent",True,None,False,"this EPS workflow does not preserve alpha")
    if "max_bytes" in cfg:
        cap=positive(cfg,"max_bytes");size=file.stat().st_size
        check("max_bytes",cap,size,size<=cap)
    for key in sorted(set(cfg)-SUP):
        check(key,cfg[key],None,False,"not measured by this EPS stage")
    ok=all(row["pass"] for row in checks.values())
    dump(out/"preflight.json",dict(file=name,sha256=hash_file(file),checks=checks,all_pass=ok))
    dump(out/"result.json",dict(case_id=cfg.get("case_id"),status="ok" if ok else "review",artifacts=[name,"preflight.json"],
       sources={"plot_sha256":hash_file(script),"requirements_sha256":hash_file(req)},
       uncertainty=["DSC size and Ghostscript rendering are not proof of font embedding, exact stroke widths, full vector preservation or unrelated software compatibility."]))
    return 0 if ok else 2
