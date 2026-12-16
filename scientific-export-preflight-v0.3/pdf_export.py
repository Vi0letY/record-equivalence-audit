"""PDF export with independent file checks and fail-closed unsupported metrics."""
import hashlib
import importlib.util
import json
import math
import shutil
import subprocess
import tempfile
from pathlib import Path
from PIL import Image

PATH_OPS={b"m",b"l",b"c",b"v",b"y",b"re",b"h"}
PAINT_OPS={b"S",b"s",b"f",b"F",b"f*",b"B",b"B*",b"b",b"b*"}
SUPPORTED={"case_id","file_name","format","width_mm","height_mm","max_bytes","embed_fonts","keep_vector"}

def obj(x):
    return x.get_object() if hasattr(x,"get_object") else x

def font_evidence(font):
    font=obj(font)
    sub=str(font.get("/Subtype",""))
    name=str(font.get("/BaseFont",""))
    descendants=obj(font.get("/DescendantFonts",[]))
    parts=[obj(x) for x in descendants] or [font]
    embedded=bool(parts) and all(
        any(key in obj(part.get("/FontDescriptor",{})) for key in ("/FontFile","/FontFile2","/FontFile3"))
        for part in parts
    )
    return {"name":name,"subtype":sub,"embedded":embedded}

def page_inventory(reader,page):
    from pypdf.generic import ContentStream
    fonts={}
    active=set()
    drawn_paths=images=0
    def walk(stream,res,depth=0):
        nonlocal drawn_paths,images
        if stream is None:return
        if depth>24:raise ValueError("PDF Form nesting too deep")
        res=obj(res)
        has_path=False
        for operands,op in ContentStream(stream,reader).operations:
            if op in PATH_OPS:has_path=True
            if op in PAINT_OPS or op==b"n":
                drawn_paths+=int(op in (b"S",b"s",b"B",b"B*",b"b",b"b*") and has_path)
                has_path=False
            if op==b"Tf" and operands:
                name=operands[0]
                font=obj(res.get("/Font",{})).get(name)
                if font is None:raise ValueError("font resource not found")
                detail=font_evidence(font)
                fonts[(str(name),detail["name"],detail["subtype"],detail["embedded"])]=detail
            if op==b"INLINE IMAGE":images+=1
            if op==b"Do" and operands:
                x=obj(res.get("/XObject",{})).get(operands[0])
                if x is None:raise ValueError("drawing resource not found")
                item=obj(x)
                sub=item.get("/Subtype")
                if sub=="/Image":images+=1
                elif sub=="/Form":
                    ref=getattr(x,"idnum",None)
                    token=("ref",ref) if ref is not None else ("obj",id(item))
                    if token in active:raise ValueError("recursive Form stream")
                    active.add(token)
                    walk(item,item.get("/Resources",res),depth+1)
                    active.remove(token)
    walk(page.get_contents(),page.get("/Resources",{}))
    return list(fonts.values()),drawn_paths,images

def page_box_mm(page,box):
    unit=float(page.get("/UserUnit",1))
    if unit<=0 or not math.isfinite(unit):raise ValueError("invalid PDF page unit")
    x,y=float(box.width)*unit*25.4/72,float(box.height)*unit*25.4/72
    return [y,x] if int(page.rotation)%180 else [x,y]

def raster_check(path):
    renderer=shutil.which("pdftoppm")
    if renderer is None:return None,"pdftoppm not available"
    with tempfile.TemporaryDirectory() as tmp:
        pdf=Path(path).resolve()
        prefix=Path(tmp)/"preview"
        p=subprocess.run([renderer,"-f","1","-l","1","-singlefile","-r","96","-png",str(pdf),str(prefix)],
                         capture_output=True,timeout=20)
        image=prefix.with_suffix(".png")
        if p.returncode or not image.is_file():return False,"Poppler could not render the PDF"
        with Image.open(image) as im:
            im.load()
            pix=im.convert("RGB")
            nonblank=any(lo!=hi for lo,hi in pix.getextrema())
            return bool(nonblank),{"tool":"pdftoppm","pixels":list(im.size),"nonuniform":nonblank}

def run_pdf(req,script,out,cfg):
    import matplotlib
    matplotlib.use("Agg",force=True)
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure
    from pypdf import PdfReader
    from export_artwork import dump,hash_file,inspect_label_bounds,positive
    width,height=(positive(cfg,k) for k in ("width_mm","height_mm"))
    if max(width,height)>1200 or min(width,height)<1:raise ValueError("unsupported PDF dimensions")
    name=cfg["file_name"]
    if not isinstance(name,str) or any(c in name for c in "/\\:") or not name.lower().endswith(".pdf"):
        raise ValueError("use a local .pdf file name")
    if not out.is_dir() or any(out.iterdir()):raise ValueError("output directory must be empty")
    if any(type(cfg[k]) is not bool for k in ("embed_fonts","keep_vector") if k in cfg):raise ValueError("expected boolean PDF flags")
    spec=importlib.util.spec_from_file_location("_s06_trusted_plot_pdf",script)
    if spec is None or spec.loader is None:raise ValueError("unreadable plot script")
    mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod)
    path=out/name
    with matplotlib.rc_context({"savefig.bbox":None,"pdf.fonttype":42,"pdf.use14corefonts":False}):
        fig=mod.make_figure()
        if not isinstance(fig,Figure):raise ValueError("make_figure() must return a Matplotlib Figure")
        FigureCanvasAgg(fig);fig.set_size_inches(width/25.4,height/25.4,forward=False)
        fig.set_dpi(96);fig.canvas.draw()
        label_count,clip=inspect_label_bounds(fig,fig.canvas.get_renderer())
        with path.open("xb") as out_file:
            fig.savefig(out_file,format="pdf",bbox_inches=None)
    reader=PdfReader(path,strict=True)
    assert len(reader.pages)>0
    page=reader.pages[0]
    media=page_box_mm(page,page.mediabox)
    crop=page_box_mm(page,page.cropbox)
    fonts,paths,images=page_inventory(reader,page)
    render,render_note=raster_check(path)
    checks={}
    def row(k,want,actual,ok,note=None):
        checks[k]={"required":want,"measured":actual,"pass":bool(ok)}
        if note is not None:checks[k]["evidence"]=note
    row("format","PDF","PDF",True)
    row("pages",1,len(reader.pages),len(reader.pages)==1)
    for k,expect,m,c in zip(("width_mm","height_mm"),(width,height),media,crop):
        row(k,expect,{"MediaBox":m,"CropBox":c},max(abs(m-expect),abs(c-expect))<=0.1)
    row("renderable_nonuniform_page",True,render,render is True,render_note)
    row("source_text_inside_canvas",True,not clip,not clip,{"labels":label_count,"issues":clip[:32],"method":"Agg preflight, not an external glyph or layout comparison"})
    if "max_bytes" in cfg:
        cap=positive(cfg,"max_bytes");sz=path.stat().st_size
        row("max_bytes",cap,sz,sz<=cap)
    if cfg.get("embed_fonts"):
        row("embed_fonts",True,fonts,bool(fonts) and all(f["embedded"] for f in fonts),"text font resources actually selected with Tf")
    if cfg.get("keep_vector"):
        row("keep_vector",True,{"stroked_paths":paths,"image_draws":images},paths>0,
            "at least one stroked path in exported page or nested Form; does not prove every source object is vector")
    for k in sorted(set(cfg)-SUPPORTED):
        row(k,cfg[k],None,False,"not measured; PDF has no single page DPI")
    ok=all(x["pass"] for x in checks.values())
    dump(out/"preflight.json",dict(file=name,sha256=hash_file(path),checks=checks,all_pass=ok))
    dump(out/"result.json",dict(case_id=cfg.get("case_id"),status="ok" if ok else "review",artifacts=[name,"preflight.json"],
         sources={"plot_sha256":hash_file(script),"requirements_sha256":hash_file(req)},
         uncertainty=["Vector evidence only confirms stroked paths exist. Render via Poppler is not an external publication-software or glyph-completeness claim."]))
    return 0 if ok else 2
