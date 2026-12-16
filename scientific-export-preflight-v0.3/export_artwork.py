"""S06 trusted make_figure to TIFF, PDF, or EPS with read-back preflight."""
import argparse
import hashlib
import importlib.util
import io
import json
import math
from pathlib import Path

from PIL import Image
from preflight_tiff import check

TYPES={"RGB","RGBA","L","CMYK"}
CODECS={"none":"raw","lzw":"tiff_lzw","deflate":"tiff_adobe_deflate","packbits":"packbits"}
KNOW={"case_id","file_name","format","width_mm","height_mm","dpi","mode","compression","max_bytes","transparent"}

def read_json(p):
    def unique(items):
        d={}
        for k,v in items:
            if k in d: raise ValueError(f"duplicate configuration field: {k}")
            d[k]=v
        return d
    return json.loads(p.read_text(encoding="utf-8-sig"),object_pairs_hook=unique)

def positive(cfg,k):
    v=cfg[k]
    if type(v) not in (int,float) or not math.isfinite(v) or v<=0:
        raise ValueError(f"{k} must be positive")
    return v

def hash_file(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()

def inspect_label_bounds(fig, renderer):
    from matplotlib.text import Text
    w,h=fig.canvas.get_width_height()
    issues=[]
    counted=0
    for artist in fig.findobj(match=Text):
        if not artist.get_visible() or not artist.get_text().strip():
            continue
        a=artist.axes
        if a is not None and not a.get_visible():
            continue
        # Matplotlib can keep off-view tick objects even when they are not drawn.
        if a is not None:
            is_offview=False
            for axis in (a.xaxis,a.yaxis):
                for tick in axis.get_major_ticks()+axis.get_minor_ticks():
                    if artist is tick.label1 or artist is tick.label2:
                        lo,hi=sorted(axis.get_view_interval())
                        if not axis.get_visible() or tick.get_loc()<lo or tick.get_loc()>hi:
                            is_offview=True
            if is_offview:
                continue
        b=artist.get_window_extent(renderer)
        if not all(math.isfinite(v) for v in (b.x0,b.y0,b.x1,b.y1)):
            issues.append({"text":artist.get_text()[:80],"reason":"non-finite text bounds"})
            continue
        counted+=1
        if b.x0 < -1 or b.y0 < -1 or b.x1 > w+1 or b.y1 > h+1:
            issues.append({"text":artist.get_text()[:80],"bounds_px":[round(v,2) for v in (b.x0,b.y0,b.x1,b.y1)]})
    return counted,issues

def render(script, cfg, width, height, dpi, mode, transparent):
    import matplotlib
    matplotlib.use("Agg",force=True)
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure
    spec=importlib.util.spec_from_file_location("_s06_trusted_plot",script)
    if spec is None or spec.loader is None: raise ValueError("cannot import supplied Python script")
    mod=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    with matplotlib.rc_context({"savefig.bbox":None}):
        fig=mod.make_figure()
        if not isinstance(fig,Figure):raise ValueError("make_figure() must return a Matplotlib Figure")
        FigureCanvasAgg(fig)
        fig.set_size_inches(width/25.4,height/25.4,forward=False)
        fig.set_dpi(dpi)
        fig.canvas.draw()
        labels,clipped=inspect_label_bounds(fig,fig.canvas.get_renderer())
        staged=io.BytesIO()
        fig.savefig(staged,format="png",dpi=dpi,transparent=transparent,bbox_inches=None,facecolor="none" if transparent else "white")
    staged.seek(0)
    with Image.open(staged) as im:
        rgba=im.convert("RGBA")
    if mode=="RGBA":
        final=rgba
    else:
        flat=Image.new("RGBA",rgba.size,"white")
        flat.alpha_composite(rgba)
        final=flat.convert("RGB").convert(mode)
    return final,labels,clipped

def dump(p,value):
    with p.open("x",encoding="utf-8",newline="\n") as f:
        json.dump(value,f,ensure_ascii=False,indent=2,allow_nan=False);f.write("\n")

def run(req, script, out):
    cfg=read_json(req)
    if not isinstance(cfg,dict):raise ValueError("explicit JSON object required")
    if str(cfg.get("format","")).lower()=="pdf" or str(cfg.get("file_name","")).lower().endswith(".pdf"):
        from pdf_export import run_pdf
        return run_pdf(req,script,out,cfg)
    if str(cfg.get("format","")).lower()=="eps" or str(cfg.get("file_name","")).lower().endswith(".eps"):
        from eps_export import run_eps
        return run_eps(req,script,out,cfg)
    width,height,dpi=(positive(cfg,k) for k in ("width_mm","height_mm","dpi"))
    filename=cfg["file_name"]; fmt=cfg.get("format","TIFF")
    if not isinstance(filename,str) or any(c in filename for c in "/\\:") or not filename.lower().endswith((".tiff",".tif")):
        raise ValueError("this starter accepts a TIFF local file name only")
    if not isinstance(fmt,str) or fmt.lower() not in ("tif","tiff"):raise ValueError("PDF/EPS not supported by this starter")
    mode,codec=cfg["mode"],cfg["compression"]
    transparent=cfg.get("transparent",False)
    if mode not in TYPES or codec not in CODECS or type(transparent)is not bool:
        raise ValueError("unsupported mode, compression, or transparent setting")
    if transparent and mode!="RGBA":raise ValueError("transparent TIFF requires RGBA in this implementation")
    if min(width*dpi/25.4,height*dpi/25.4)<1 or width*height*dpi*dpi/(25.4**2)>40_000_000:
        raise ValueError("refuse subpixel or excessive canvas size")
    # No overwrites of previous artifacts. The caller manages process isolation.
    if not out.is_dir() or any(out.iterdir()):raise ValueError("supply an existing, empty output folder")
    img,labels,clipped=render(script,cfg,width,height,dpi,mode,transparent)
    artwork=out/filename
    limits=dict(format={"value":"TIFF"},mode={"value":mode},compression={"value":codec},
      width_mm={"value":width,"atol":25.4/dpi+0.001},height_mm={"value":height,"atol":25.4/dpi+0.001},
      dpi_x={"value":dpi,"atol":0.01},dpi_y={"value":dpi,"atol":0.01},
      decodable={"value":True},frames={"value":1})
    if "max_bytes" in cfg:limits["bytes"]={"value":positive(cfg,"max_bytes"),"op":"max"}
    with artwork.open("xb") as f:
        img.save(f,format="TIFF",compression=CODECS[codec],dpi=(dpi,dpi))
    report=check(limits,artwork)
    with Image.open(artwork) as persisted:
        persisted.load()
        pixels_match=(persisted.mode==img.mode and persisted.size==img.size and
                      hashlib.sha256(persisted.tobytes()).digest()==hashlib.sha256(img.tobytes()).digest())
        alpha=bool("A" in persisted.getbands() and persisted.getchannel("A").getextrema()[0]<255)
    report["checks"].update({
        "decoded_pixels_equal_render":dict(required=True,measured=pixels_match,**{"pass":pixels_match}),
        "transparency":dict(required=transparent,measured=alpha,**{"pass":alpha==transparent}),
        "source_text_inside_canvas":dict(required=True,measured=not clipped,**{"pass":not clipped},
                           evidence="Agg layout bounds; not proof of external viewer compatibility or semantic completeness",
                           measured_labels=labels,examples=clipped[:32]),
    })
    for name in sorted(set(cfg)-KNOW):
        report["checks"][name]={"required":cfg[name],"measured":None,"pass":False,"note":"unsupported requirement; not inferred"}
    report["all_pass"]=all(row["pass"] for row in report["checks"].values()) and not report["read_error"]
    dump(out/"preflight.json",report)
    dump(out/"result.json",dict(case_id=cfg.get("case_id"),status="ok" if report["all_pass"] else "review",
      artifacts=[filename,"preflight.json"],sources={"plot_sha256":hash_file(script),"requirements_sha256":hash_file(req)},
      uncertainty=["TIFF read back and decoded; canvas text bounds are a limited clip check, not PDF/EPS, glyph availability, rendering on external software, or semantic review.",
                   "Changing DPI renders vectors on a larger grid; it does not recover lost detail in source bitmaps."]))
    return 0 if report["all_pass"] else 2

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    for n in ("requirements","plot","output"):ap.add_argument(n,type=Path)
    a=ap.parse_args()
    try:return run(a.requirements.resolve(),a.plot.resolve(),a.output.resolve())
    except (OSError,ValueError,ImportError,KeyError,AttributeError,TypeError) as e:
        print(f"TIFF export blocked: {e}")
        return 2

if __name__=="__main__":
    raise SystemExit(main())
