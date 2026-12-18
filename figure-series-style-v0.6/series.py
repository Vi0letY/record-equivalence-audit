"""G01: build and inspect a source-locked, one-dimensional scientific figure series."""
import argparse
import base64
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

from PIL import Image

SVG = "http://www.w3.org/2000/svg"
XLINK = "http://www.w3.org/1999/xlink"
ET.register_namespace("", SVG)
ET.register_namespace("xlink", XLINK)
Q = lambda tag: f"{{{SVG}}}{tag}"
HREF = f"{{{XLINK}}}href"
PNG_URI = "data:image/png;base64,"
VALID_ID = re.compile(r"[a-zA-Z][a-zA-Z0-9_-]{0,63}\Z")
PNG_NAME = re.compile(r"[a-zA-Z0-9_-]{1,64}\.png\Z")
RGB = re.compile(r"#[0-9a-fA-F]{6}\Z")
MAX_FILE = 30_000_000


class LockError(ValueError):
    def __init__(self, code, msg):
        super().__init__(msg)
        self.code = code


def check(test, code, msg):
    if not test:
        raise LockError(code, msg)


def read(path, limit=MAX_FILE):
    check(path.is_file() and 0 < path.stat().st_size <= limit, "FILE", f"Missing/empty/large file: {path.name}")
    return path.read_bytes()


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def unique(pairs):
    obj = {}
    for k, v in pairs:
        check(k not in obj, "JSON", f"Duplicate key: {k}")
        obj[k] = v
    return obj


def j(path):
    obj = json.loads(read(path).decode("utf-8-sig"), object_pairs_hook=unique)
    check(isinstance(obj, dict), "JSON", f"Expected JSON object: {path.name}")
    return obj


def write_json(path, obj):
    with path.open("x", encoding="utf-8", newline="\n") as f:
        json.dump(obj, f, indent=2, ensure_ascii=False, sort_keys=True, allow_nan=False)
        f.write("\n")


def text(value, maximum=80):
    forbidden = re.compile(r"[\x00-\x1f<>]")
    return isinstance(value, str) and 0 < len(value.strip()) <= maximum and not forbidden.search(value)


def png(raw, limits):
    try:
        with Image.open(io.BytesIO(raw), formats=["PNG"]) as im:
            check(not getattr(im, "is_animated", False) and 0 < im.width * im.height <= limits,
                  "PNG", "Invalid, oversized, or animated PNG")
            im.verify()
        with Image.open(io.BytesIO(raw), formats=["PNG"]) as im:
            im.load()
            rgba = im.convert("RGBA")
            return im.size, rgba.getchannel("A").getextrema(), rgba.convert("RGB").getextrema()
    except (OSError, SyntaxError, Image.DecompressionBombError) as exc:
        raise LockError("PNG", f"Cannot decode PNG: {exc}") from exc


def get_pair(items, lo, hi):
    return isinstance(items, list) and len(items)==2 and all(type(n) is int and lo<=n<=hi for n in items)


def get_resources(args,profile):
    if args.out.exists():
        out = args.out.resolve()
        for p in (args.case,args.task,args.lock,args.style,args.assets):
            check(not p.resolve().is_relative_to(out), "INPUT", "Trusted inputs must be outside candidate output")
    case, lock, style, registry = map(j, (args.case,args.lock,args.style,args.assets))
    check(text(case.get("case_id")) and case.get("output_contract") and case["case_id"]==lock.get("case_id"),
          "CASE", "A real input case_id and output_contract are required")
    check(lock.get("profile")==profile and lock.get("case_sha256")==digest(read(args.case))
          and lock.get("task_sha256")==digest(read(args.task)), "LOCK", "Reviewed lock does not bind this case/work order")
    check(text(style.get("version")) and text(style.get("font_family")), "STYLE", "Explicit style version and font family needed")
    for k in ("ink","muted","accent","paper","rule"):
        check(isinstance(style.get(k), str) and RGB.fullmatch(style[k]), "STYLE", f"Invalid style color: {k}")
    for k,lo,hi in (("icon",64,144),("primary",17,36),("detail",15,30),("title",23,48)):
        check(type(style.get(k)) is int and lo<=style[k]<=hi, "STYLE", f"Invalid style size: {k}")
    rolemap, choices, figures = lock["asset_roles"], registry["approved"], lock["figures"]
    check(isinstance(rolemap,dict) and rolemap and isinstance(choices,dict), "ASSET", "Explicit role and approval tables required")
    accepted={}
    for role, expected in rolemap.items():
        check(VALID_ID.fullmatch(role) and text(expected["asset_id"]) and text(expected["source_ref"],240),
              "ASSET", f"Invalid trusted role binding {role}")
        record=choices.get(expected["asset_id"],{})
        check(isinstance(record,dict) and text(record.get("version")) and text(record.get("review_note"),300)
              and text(record.get("provenance"),300) and record.get("source_ref")==expected["source_ref"]
              and isinstance(record.get("file"),str) and PNG_NAME.fullmatch(record["file"]),
              "ASSET", f"No matching reviewed PNG version for {role}")
        path=args.assets.resolve().parent/record["file"]
        check(not path.is_symlink() and (not args.out.exists() or not path.resolve().is_relative_to(args.out.resolve())),
              "ASSET", "Approved assets must be outside output and cannot be symlinks")
        raw=read(path,5_000_000)
        check(digest(raw)==record.get("sha256"), "ASSET", f"Approved PNG bytes changed for {role}")
        size,alpha,ext=png(raw,4_000_000)
        check(alpha[1]>0 and any(lo!=hi for lo,hi in ext), "ASSET", f"Blank illustration {role}")
        accepted[role] = {**record, "asset_id":expected["asset_id"], "pixel_size":list(size), "bytes":raw}
    check(isinstance(figures,list) and 0<len(figures)<=24, "LAYOUT", "Require at most 24 declared figures")
    return case,lock,style,accepted


def get_inputs(args):
    case,lock,style,accepted=get_resources(args,"g01-linear-lock-v1")
    figures=lock["figures"]
    fig_ids=set()
    for f in figures:
        fid=f["id"]
        check(isinstance(fid,str) and VALID_ID.fullmatch(fid) and fid not in fig_ids
              and text(f["title"],60) and len(f["title"])<=120 and text(f["source_ref"],240)
              and f["orientation"] in {"lr","tb"} and type(f["preview"]) is bool
              and get_pair(f["canvas"],240,2000), "LAYOUT", "Ambiguous figure identity, orientation, or canvas")
        fig_ids.add(fid)
        width, height = f["canvas"]
        nodes=f["nodes"]
        check(isinstance(nodes,list) and 2<=len(nodes)<=8,"LAYOUT", f"{fid}: linear chain needs 2 to 8 nodes")
        ids=set()
        for n in nodes:
            ident, role = n["id"], n["role"]
            check(isinstance(ident,str) and VALID_ID.fullmatch(ident) and ident not in ids
                  and role in accepted and text(n["source_ref"],240)
                  and isinstance(n["lines"],list) and 1<=len(n["lines"])<=2
                  and all(text(line,28) for line in n["lines"]) and get_pair(n["anchor"],0,2000),
                  "LOCK", f"{fid}: unknown asset role, missing provenance or invalid node")
            ids.add(ident)
            x,y=n["anchor"]
            r=style["icon"]//2
            half_estimate=max(r,max(len(line) for line in n["lines"])*style["primary"]*.4)
            check(half_estimate+16 < x < width-half_estimate-16 and y-r>=105
                  and y+r+style["primary"]+style["detail"]+42<height,
                  "LAYOUT", f"{fid}/{ident}: preserve content; review canvas/anchors to avoid clipping")
        for a,b in zip(nodes,nodes[1:]):
            x1,y1=a["anchor"];x2,y2=b["anchor"]
            lr=(f["orientation"]=="lr")
            minimum=style["icon"] + (38 if lr else style["primary"]+style["detail"]+61)
            check((lr and y1==y2 and x2-x1>=minimum) or (not lr and x1==x2 and y2-y1>=minimum),
                  "LAYOUT", f"{fid}: non-linear, overlapping or reversed anchors; no automatic rearrangement")
    return case,lock,style,accepted


def elem(parent, tag, attrs=None, body=None):
    node = ET.SubElement(parent,Q(tag),{k:str(v) for k,v in (attrs or {}).items()})
    if body is not None:
        node.text=body
    return node


def placement(style,index):
    return style["icon"]//2+style["primary"]+(index*(style["detail"]+7))


def graphic(f,s,assets):
    w,h=f["canvas"]
    doc=ET.Element(Q("svg"),{"viewBox":f"0 0 {w} {h}","width":str(w),"height":str(h)})
    elem(doc,"title",body=f["title"])
    elem(doc,"rect",{"id":"paper","width":w,"height":h,"fill":s["paper"]})
    elem(doc,"line",{"id":"header-rule","x1":32,"x2":w-32,"y1":84,"y2":84,
                     "stroke":s["rule"],"stroke-width":2})
    elem(doc,"text",{"id":"figure-title","x":34,"y":59,"font-family":s["font_family"],
                     "font-size":s["title"],"font-weight":700,"fill":s["ink"]},f["title"])
    arrows=elem(doc,"g",{"id":"arrows"})
    nodes=elem(doc,"g",{"id":"nodes"})
    r=s["icon"]//2
    for a,b in zip(f["nodes"],f["nodes"][1:]):
        x1,y1=a["anchor"]; x2,y2=b["anchor"]
        edge=elem(arrows,"g",{"data-from":a["id"],"data-to":b["id"]})
        if f["orientation"]=="lr":
            start=(x1+r+10,y1); end=(x2-r-12,y2)
            head=(end,(end[0]-12,end[1]-6),(end[0]-12,end[1]+6))
        else:
            start=(x1,y1+placement(s,len(a["lines"])-1)+13);end=(x2,y2-r-12)
            head=(end,(end[0]-6,end[1]-12),(end[0]+6,end[1]-12))
        elem(edge,"line",{"x1":start[0],"y1":start[1],"x2":end[0],"y2":end[1],
                          "stroke":s["accent"],"stroke-width":2})
        elem(edge,"polygon",{"points":" ".join(f"{x},{y}" for x,y in head),"fill":s["accent"]})
    for n in f["nodes"]:
        x,y=n["anchor"]; asset=assets[n["role"]]
        g=elem(nodes,"g",{"id":n["id"],"data-role":n["role"],"transform":f"translate({x} {y})"})
        elem(g,"image",{HREF:PNG_URI+base64.b64encode(asset["bytes"]).decode("ascii"),
                        "x":-r,"y":-r,"width":s["icon"],"height":s["icon"],
                        "preserveAspectRatio":"xMidYMid meet"})
        for i,line in enumerate(n["lines"]):
            elem(g,"text",{"x":0,"y":placement(s,i),"text-anchor":"middle",
                           "font-family":s["font_family"],"font-size":s["primary" if i==0 else "detail"],
                           "fill":s["ink" if i==0 else "muted"]},line)
    return ET.tostring(doc,encoding="utf-8",xml_declaration=True)


def verify_svg(raw, f, s, assets):
    # Check actual content and geometry. Do not regenerate SVG or trust the result manifest.
    forbid=raw.upper()
    check(b"<!DOCTYPE" not in forbid and b"<!ENTITY" not in forbid,"SVG","Unsafe XML in generated SVG")
    doc=ET.fromstring(raw)
    id=f["id"]
    w,h=f["canvas"]
    check(doc.tag==Q("svg") and doc.attrib=={"viewBox":f"0 0 {w} {h}","width":str(w),"height":str(h)},
          "LAYOUT", f"{id}: canvas changed")
    check([e.tag for e in doc]==list(map(Q,["title","rect","line","text","g","g"])),
          "SVG", f"{id}: unsupported extra/missing layers")
    title,paper,rule,textnode,arrows,nodes=doc
    check(title.text==textnode.text==f["title"],"LABEL",f"{id}: figure title changed")
    check(textnode.attrib=={"id":"figure-title","x":"34","y":"59","font-family":s["font_family"],
          "font-size":str(s["title"]),"font-weight":"700","fill":s["ink"]}
          and paper.attrib=={"id":"paper","width":str(w),"height":str(h),"fill":s["paper"]}
          and rule.attrib=={"id":"header-rule","x1":"32","x2":str(w-32),"y1":"84","y2":"84","stroke":s["rule"],"stroke-width":"2"},
          "STYLE",f"{id}: title/background style differs from reference")
    check(arrows.attrib=={"id":"arrows"} and nodes.attrib=={"id":"nodes"}
          and not any(len(e)>0 for e in (title,paper,rule,textnode)), "SVG", f"{id}: unexpected extra graphics")
    check(len(nodes)==len(f["nodes"]),"NODE_COUNT",f"{id}: locked node count changed")
    ids={}
    r=s["icon"]//2
    for actual,n in zip(nodes,f["nodes"]):
        slug,role=n["id"],n["role"]
        attrs=actual.attrib.copy(); t=attrs.pop("transform","")
        check(actual.tag==Q("g") and attrs=={"id":slug,"data-role":role},"ROLE",f"{id}/{slug}: role/order changed")
        m=re.fullmatch(r"translate\((\d+) (\d+)\)",t)
        check(m,"LAYOUT",f"{id}/{slug}: unsupported placement")
        ids[slug]=tuple(map(int,m.groups()))
        check(len(actual)==1+len(n["lines"]) and [x.tag for x in actual]==[Q("image")]+[Q("text")]*len(n["lines"])
              and not any(len(x)>0 for x in actual), "LABEL", f"{id}/{slug}: missing or extra editable text")
        img=actual[0]; attrs=img.attrib.copy(); payload=attrs.pop(HREF,"")
        check(payload.startswith(PNG_URI) and attrs=={"x":str(-r),"y":str(-r),"width":str(s["icon"]),
              "height":str(s["icon"]),"preserveAspectRatio":"xMidYMid meet"},"ASSET",f"{id}/{slug}: invalid icon placement/source")
        check(digest(base64.b64decode(payload[len(PNG_URI):],validate=True))==assets[role]["sha256"],
              "ASSET",f"{id}/{slug}: image bytes differ from approved role variant")
        for i,(line,xml) in enumerate(zip(n["lines"],list(actual)[1:])):
            check(xml.text==line,"LABEL",f"{id}/{slug}: fact text or unit changed")
            check(xml.attrib=={"x":"0","y":str(placement(s,i)),"text-anchor":"middle",
                  "font-family":s["font_family"],"font-size":str(s["primary" if not i else "detail"]),
                  "fill":s["ink" if not i else "muted"]},"STYLE",f"{id}/{slug}: role text style changed")
    check(len(arrows)==len(nodes)-1,"EDGE",f"{id}: missing/extra arrow")
    for a,b,edge in zip(f["nodes"],f["nodes"][1:],arrows):
        check(edge.tag==Q("g") and edge.attrib=={"data-from":a["id"],"data-to":b["id"]}
              and [e.tag for e in edge]==[Q("line"),Q("polygon")] and not any(len(e) for e in edge),
              "EDGE",f"{id}: direction/connectivity changed")
        x1,y1=ids[a["id"]];x2,y2=ids[b["id"]]
        k,l=edge
        check(set(k.attrib)=={"x1","x2","y1","y2","stroke","stroke-width"} and
              set(l.attrib)=={"points","fill"} and k.get("stroke")==l.get("fill")==s["accent"]
              and k.get("stroke-width")=="2","STYLE",f"{id}: arrow style altered")
        a1,b1,a2,b2=[int(k.get(e)) for e in ("x1","y1","x2","y2")]
        points=[tuple(map(int, v.split(","))) for v in l.get("points","").split()]
        if f["orientation"]=="lr":
            check(y1==y2==b1==b2 and x1+r<a1<a2<x2-r,"ORIENTATION",f"{id}: expected left to right")
            check(len(points)==3 and points[0]==(a2,b2) and
                  all(a1<p[0]<a2 and abs(p[1]-b2)==6 for p in points[1:]) and points[1][1]!=points[2][1],
                  "EDGE",f"{id}: arrowhead points away from required destination")
        else:
            check(x1==x2==a1==a2 and y1+r<b1<b2<y2-r,"ORIENTATION",f"{id}: expected top to bottom")
            check(len(points)==3 and points[0]==(a2,b2) and
                  all(b1<p[1]<b2 and abs(p[0]-a2)==6 for p in points[1:]) and points[1][0]!=points[2][0],
                  "EDGE",f"{id}: arrowhead points away from required destination")
    check(all(ids[n["id"]]==tuple(n["anchor"]) for n in f["nodes"]),"LAYOUT",f"{id}: approved anchors changed")
    return textnode


def render_png(svg, dest, width, executable, *, probe=False):
    check(executable, "EXPORT", "Inkscape is unavailable: keep SVG evidence and report missing required preview")
    with tempfile.TemporaryDirectory(prefix=".g01-render-",dir=dest.parent) as area:
        home=Path(area)
        env={**os.environ,"HOME":str(home),"XDG_CONFIG_HOME":str(home),"XDG_CACHE_HOME":str(home),
             "XDG_DATA_HOME":str(home),"TMPDIR":str(home)}
        run=subprocess.run([executable,str(svg.resolve()),"--export-type=png","--export-area-page",
                            f"--export-filename={dest.resolve()}",f"--export-width={2*width}",
                            *(["--export-background-opacity=0"] if probe else [])],
                           capture_output=True,text=True,timeout=40,env=env)
        check(run.returncode==0 and dest.is_file(),"EXPORT","Inkscape did not produce a PNG")


def verify_title_ink(title, figure, executable):
    """Measure rendered title alpha in the exact 2x scale, including normally clipped area."""
    key=figure["id"]
    width,height=figure["canvas"]
    pad=64
    wide=max(width+2*pad, 96*len(title.text.strip())+3*pad)
    tall=224  # title has only the verified x=34, y=59 and font-size<=48
    # The title is a direct child of a root with no inherited style. Copy only that
    # verified node, preserving text and all its attributes. Integer offset keeps
    # the same subpixel phase as the unchanged final PNG; the probe is never delivered.
    probe=ET.Element(Q("svg"),{"viewBox":f"{-pad} {-pad} {wide} {tall}",
                              "width":str(wide),"height":str(tall)})
    elem(probe,"text",title.attrib,title.text)
    try:
        with tempfile.TemporaryDirectory(prefix="g01-title-") as area:
            path=Path(area)
            svg, dest=path/"title.svg", path/"title.png"
            svg.write_bytes(ET.tostring(probe,encoding="utf-8",xml_declaration=True))
            render_png(svg,dest,wide,executable,probe=True)
            with Image.open(dest,formats=["PNG"]) as im:
                check(im.size==(2*wide,2*tall) and getattr(im,"n_frames",1)==1,
                      "TITLE_REVIEW", f"{key}: unexpected title probe raster size or frame count")
                bbox=im.convert("RGBA").getchannel("A").getbbox()
    except (OSError,subprocess.SubprocessError,Image.DecompressionBombError) as exc:
        raise LockError("TITLE_REVIEW",f"{key}: Inkscape title-ink verification unavailable") from exc
    except LockError as exc:
        if exc.code=="EXPORT":
            raise LockError("TITLE_REVIEW",f"{key}: Inkscape did not produce a verifiable title probe") from exc
        raise
    check(bbox, "TITLE_REVIEW", f"{key}: title has no visible ink in probe; check font and text")
    x0,y0,x1,y1=bbox
    check(0<x0<x1<2*wide and 0<y0<y1<2*tall,
          "TITLE_REVIEW", f"{key}: title ink reaches diagnostic raster boundary; measure before delivery")
    bounds=[x0-2*pad,y0-2*pad,x1-2*pad,y1-2*pad]
    x0,y0,x1,y1=bounds
    check(0<=x0<x1<=width*2 and 0<=y0<y1<=height*2, "TITLE_CLIPPED",
          f"{key}: title ink {bounds} exceeds {width*2}x{height*2} canvas at 2x; "
          "preserve text, font, canvas and anchor unless an explicit layout revision is approved")
    return bounds


def export_png(svg, dest, width, executable):
    render_png(svg,dest,width,executable)
    return verify_png(read(dest),width)


def verify_png(raw, width, height=None):
    sz, alpha, ext=png(raw,16_000_000)
    check(sz[0]==2*width and (height is None or sz[1]==2*height) and alpha[1]==255
          and any(lo!=hi for lo,hi in ext),"PNG", "PNG is blank or does not match this SVG canvas")
    return list(sz)


def run(args):
    case,lock,style,assets=get_inputs(args)
    figures=lock["figures"]
    o=args.out.resolve()
    if args.action=="build":
        o.mkdir(parents=False,exist_ok=False)
    else:
        check(o.is_dir() and not args.out.is_symlink(),"OUTPUT","Expected real output directory")
    manifest={"schema":"g01-series-reuse-v1","case_id":case["case_id"],
              "style_version":style["version"],"source":{"case_sha256":lock["case_sha256"],
              "task_sha256":lock["task_sha256"],"lock_sha256":digest(read(args.lock)),
              "style_sha256":digest(read(args.style)),"assets_sha256":digest(read(args.assets))},
              "approved_assets":{role:{k:v for k,v in data.items() if k!="bytes"} for role,data in assets.items()},
              "figures":{}}
    executable=shutil.which(args.inkscape)
    ink_boxes={}
    for f in figures:
        key=f["id"]; sfile,pfile=o/(key+".svg"),o/(key+".png")
        check(not sfile.is_symlink() and not pfile.is_symlink(),"OUTPUT","Linked figure file")
        raw=graphic(f,style,assets) if args.action=="build" else read(sfile)
        title=verify_svg(raw,f,style,assets)
        if executable:
            ink_boxes[key]=verify_title_ink(title,f,executable)
        if args.action=="build":
            with sfile.open("xb") as fp:fp.write(raw)
        row={"source_ref":f["source_ref"],"orientation":f["orientation"],"canvas":f["canvas"],
             "svg":{"name":sfile.name,"sha256":digest(raw)},"stages":[
                {"node_id":n["id"],"role":n["role"],"asset_id":assets[n["role"]]["asset_id"],
                 "version":assets[n["role"]]["version"],"asset_sha256":assets[n["role"]]["sha256"],
                 "label_lines":n["lines"],"anchor":n["anchor"],"source_ref":n["source_ref"]} for n in f["nodes"]]}
        if f["preview"]:
            if args.action=="build":
                check(executable,"TITLE_REVIEW",
                      f"{key}: Inkscape unavailable; SVG kept for review, required PNG not generated")
                export_png(sfile,pfile,f["canvas"][0],executable)
            pbytes=read(pfile)
            row["png"]={"name":pfile.name,"pixels":verify_png(pbytes,*f["canvas"]),"sha256":digest(pbytes)}
        elif pfile.exists():
            raise LockError("OUTPUT",f"{key}: unexpected stale preview")
        manifest["figures"][key]=row
    if args.action=="build":
        write_json(o/"series-style.json",style)
        write_json(o/"series-map.json",manifest)
    else:
        check(j(o/"series-style.json")==style and j(o/"series-map.json")==manifest,
              "MANIFEST", "Evidence does not match original task and actual figures")
    check(executable,"TITLE_REVIEW",
          "Inkscape unavailable; editable SVGs are review drafts, not verified title renders")
    return {"ok":True,"kind":"local_lock_checks","case_id":case["case_id"],"figures":len(figures),
            "nodes":sum(len(f["nodes"]) for f in figures),"previews":sum(f["preview"] for f in figures),
            "title_ink_boxes_2x_px":ink_boxes,
            "note":"Title extent is checked in this Inkscape/font environment; use the actual case output_contract separately."}


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("action",choices=["build","verify"])
    for arg in ("case","task","lock","style","assets","out"):
        ap.add_argument("--"+arg,required=True,type=Path)
    ap.add_argument("--inkscape",default="inkscape")
    a=ap.parse_args()
    try:
        r=run(a)
    except (OSError,ValueError,TypeError,KeyError,IndexError,ET.ParseError,subprocess.SubprocessError) as exc:
        r={"ok":False,"code":getattr(exc,"code","INVALID"),"detail":str(exc)}
    print(json.dumps(r,ensure_ascii=True))
    sys.exit(0 if r["ok"] else 2)


if __name__=="__main__":
    main()
