"""Descriptive grouped contrasts, independent scales per variable. Python 3.10+."""
import argparse
import csv
from decimal import Decimal, localcontext
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path
import shutil
import sqlite3
import tempfile
import xml.etree.ElementTree as ET

import chart
import hist_contract

ROOT = Path(__file__).resolve().parent
CODE = ("compare.py", "chart.py", "hist_contract.py")
VERSION = "0.9"
STATS = ("min", "q1", "median", "q3", "max")
NOTE = ("The fine line spans observed min to max; the thick bar shows Q1 to Q3 (vertical notch if equal). "
        "Downward triangles mark medians. Linear sample quantiles use rank (n−1)p, zero-based. "
        "Ranges are not confidence intervals or errors. No significance or causal inference. "
        "Positions compare categories within each row panel only. Different panels use independent scales.")
def need(cond, why):
    if not cond:
        raise ValueError(why)

def dump(p, value):
    p.write_text(json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2)+"\n",
                 encoding="utf-8", newline="\n")

def clean(s):
    return isinstance(s,str) and s and s.strip()==s and s.isprintable() and len(s)<=120

def check_spec(s):
    keys={"case_id","input_format","group","measures","width_mm","min_pt"}
    required=keys|({"sqlite"} if s.get("input_format")=="sqlite" else set())
    need(required<=s.keys()<=required|{"png","row_id"}, "review binding fields; do not ignore extra rules")
    need(s["input_format"] in {"csv","tsv","sqlite"}, "unsupported input")
    need(clean(s["case_id"]), "supply case_id")
    if s["input_format"]=="sqlite":
        need("row_id" not in s and set(s["sqlite"])=={"table","row_id"} and
             all(clean(v) for v in s["sqlite"].values()), "specify SQLite table and unique key")
    if "row_id" in s:
        need(clean(s["row_id"]),"invalid row key")
    need(type(s["width_mm"]) is int and 85<=s["width_mm"]<=200 and
         type(s["min_pt"]) in (float,int) and 5<=s["min_pt"]<=12, "width: 85–200 mm; minimum type: 5–12 pt")
    if "png" in s:
        p=s["png"]
        need(set(p)=={"dpi","font_sha256"} and type(p["dpi"]) is int and 300<=p["dpi"]<=600,
             "PNG requires reviewed font hash and 300–600 dpi")
    g=s["group"]
    need(set(g)=={"column","label","labels"} and clean(g["column"]) and clean(g["label"]),
         "explicit group field, label and ordered category mapping required")
    labs=g["labels"]
    need(isinstance(labs,dict) and 2<=len(labs)<=10 and all(clean(k) and clean(v) for k,v in labs.items())
         and len(set(labs.values()))==len(labs),"2–10 unique, named categories; no ambiguous labels")
    ms=s["measures"]
    need(isinstance(ms,list) and 1<=len(ms)<=4, "supply 1–4 variables")
    for m in ms:
        need(set(m)=={"column","label","unit","missing"} and all(clean(m[k]) for k in ("column","label","unit")),
             "name each measure, unit and explicit missing tokens; no unsupported transforms")
        need(isinstance(m["missing"],list) and all(isinstance(t,str) and t==t.strip() for t in m["missing"]),
             "literal missing tokens required")
    need(len({g["column"],*(m["column"] for m in ms)})==len(ms)+1 and
         len({chart.label(m) for m in ms})==len(ms), "each measure needs a distinct field and caption")
    need(s.get("row_id",s.get("sqlite",{}).get("row_id")) not in [g["column"]]+[m["column"] for m in ms],
         "a source key is not a measure or a repeated grouping attribute")

def quantiles(pairs):
    # Exact interpolation of decimal inputs. Each statistic can be traced to one or two row keys.
    pairs=sorted(pairs)
    count=len(pairs)
    need(count>0,"one category has no valid data for a requested variable")
    result={"n":count, "support":{}}
    for j,stat in enumerate(STATS):
        i,r=divmod((count-1)*j,4)
        a,aid=pairs[i]
        b,bid=pairs[i+bool(r)]
        with localcontext() as ctx:
            ctx.prec=190
            q=(a*(4-r)+b*r)/4
        need(Fraction(q)==(Fraction(a)*(4-r)+Fraction(b)*r)/4,
             "input precision exceeds exact interpolation budget")
        result[stat]=str(q)
        result["support"][stat]={"keys":[aid,bid],"right_weight":r/4}
    return result

def check_group_types(source,s):
    # chart.inputs returns strings. Refuse to conflate INTEGER 1 and TEXT '1' in SQLite.
    with sqlite3.connect(source.resolve().as_uri()+"?mode=ro",uri=True) as db:
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        table=s["sqlite"]["table"]
        need(db.execute("SELECT type FROM sqlite_schema WHERE name=?",(table,)).fetchone()==("table",),
             "select a physical table")
        key=chart.ident(s["group"]["column"])
        types={row[0] for row in db.execute(f"SELECT DISTINCT typeof({key}) FROM {chart.ident(table)}")}
        need(types in ({"text"},{"integer"},{"real"}),"mixed, missing or unsupported category storage; review mapping")

def calculate(source,s):
    ms=s["measures"]; g=s["group"]
    if s["input_format"]=="sqlite":check_group_types(source,s)
    labels=g["labels"]
    buckets=[{k:[] for k in labels} for _ in ms]
    totals=dict.fromkeys(labels,0)
    columns=[g["column"]]+[m["column"] for m in ms]+([s["row_id"]] if "row_id" in s else [])
    rows=[]; keys=set(); omitted=0; duplicate_values=0; seen=set()
    for rid,row in chart.inputs(source,s,columns):
        if "row_id" in s:
            rid=row[s["row_id"]]
        need(clean(rid) and rid not in keys,"empty, invalid or duplicate source key")
        keys.add(rid)
        code=row[g["column"]]
        need(code in labels,f"unknown/missing group at {rid}; obtain an explicit mapping")
        totals[code]+=1
        raw=[row[m["column"]] for m in ms]
        duplicate_values+=int((code,*raw) in seen)
        seen.add((code,*raw))
        entry={"source_key":rid,"group":code,"raw":raw,"status":[]}
        for i,(v,m) in enumerate(zip(raw,ms)):
            _,issue=chart.number(v,m["missing"])
            if issue=="missing":
                omitted+=1; entry["status"].append("unplotted: declared missing")
            else:
                need(not issue,f"{m['column']} at {rid}: {issue}; do not silently convert or drop")
                entry["status"].append("used")
                buckets[i][code].append((Decimal(v.strip()),rid))
        rows.append(entry)
    need(all(totals.values()),"requested category absent; cannot silently reduce scope")
    panels=[]
    for m,b in zip(ms,buckets):
        groups=[]
        for k in labels:
            q=quantiles(b[k])
            groups.append({"code":k,"label":labels[k],"missing":totals[k]-q["n"], **q})
        panels.append({"variable":m["column"],"axis":chart.label(m),"groups":groups})
    return rows,panels,{"rows":len(rows),"unplotted_cells":omitted,
        "repeated_group_value_vectors_retained":duplicate_values,
        "small_groups":[[p["variable"],q["code"]] for p in panels for q in p["groups"] if q["n"]<4]}

def draw(s,panels,path):
    # Horizontal position only, never an area or a double axis. Order is the approved binding order.
    width=s["width_mm"]*4
    fs=max(10.4, s["min_pt"]*4*25.4/72+0.1)
    step=fs*2.8
    group_count=len(panels[0]["groups"])
    stride=step*group_count+5.1*fs
    height=round(4.9*fs+stride*len(panels))
    need(height<=1080,"split tall batches into smaller figures with distinct file sets")
    root=ET.Element("{"+chart.NS+"}svg",{"width":f"{s['width_mm']}mm","height":f"{height/4:g}mm",
        "viewBox":f"0 0 {width} {height}","font-family":"DejaVu Sans, sans-serif",
        "font-size":str(fs),"fill":"#192d3b","role":"img"})
    group=s["group"]["label"]
    chart.elem(root,"title",label="Distribution by "+group)
    chart.elem(root,"desc",label=NOTE)
    def span(t):
        return sum(1.1 if ord(c)>256 or c in "MW@" else .69 for c in t)*fs
    def txt(el,x,y,t,anchor="start",size=1,**attrs):
        return chart.text(el,chart.coord(x),chart.coord(y),t,
                          **{"text-anchor":anchor,"font-size":chart.coord(fs*size),**attrs})
    def line(el,x,y,u,v,c="#627584",w=1,**attrs):
        return chart.elem(el,"line",{"x1":chart.coord(x),"y1":chart.coord(y),"x2":chart.coord(u),
                  "y2":chart.coord(v),"stroke":c,"stroke-width":chart.coord(w),**attrs})
    def median(el,x,y):
        r=.40*fs
        coords=[(x-r,y-1.6*r),(x+r,y-1.6*r),(x,y)]
        return chart.elem(el,"path",{"d":"M"+" L".join(chart.coord(a)+" "+chart.coord(b) for a,b in coords)+" Z",
                        "fill":"#142f44"})
    title="Distribution by "+group
    need(span(title)*1.25<=width-24,"shorten group label or widen figure")
    txt(root,12,fs*1.7,title,size=1.22)
    ink="#1b7977"
    x=12;y=3.35*fs
    for tag,kind in (("Min–max","thin"),("Q1–Q3","thick"),("Median","triangle")):
        if kind=="triangle":median(root,x+fs,y+.33*fs)
        else:line(root,x,y,x+2*fs,y,ink if kind=="thick" else "#455e6d",fs*(.6 if kind=="thick" else .17))
        txt(root,x+2.5*fs,y+.34*fs,tag)
        x+=span(tag)+4.2*fs
    need(x-1.7*fs<=width-5,"widen chart for legend or lower requested minimum only if permitted")
    left=12+max([span(q["label"]) for q in panels[0]["groups"]]+[span("n = 20000")])+fs
    right=width-2.5*fs
    need(right-left>=fs*14,"group labels too long for the requested column width")
    for j,p in enumerate(panels):
        start=fs*4.9+j*stride
        title=chr(65+j)+"   "+p["axis"] if len(panels)>1 else p["axis"]
        allq={Decimal(q[k]) for q in p["groups"] for k in STATS}
        need(len({float(x) for x in allq})==len(allq),"numeric precision collapses distinct statistics")
        lo,hi,ticks,offset=chart.frame_axis([float(x) for x in allq],"linear")
        if offset:title+="    [ticks + ("+offset+")]"
        need(span(title)*1.12<=width-24,"axis title too long; review label or width")
        def project(v):return left+(float(v)-lo)/(hi-lo)*(right-left)
        e=chart.elem(root,"g",{"id":f"panel-{j+1}","data-column":p["variable"],
                              "data-domain":f"{lo} {hi}","data-range":f"{left} {right}"})
        txt(e,12,start+fs*.66,title,size=1.10)
        y0=start+fs*1.55
        y1=y0+group_count*step
        end=left-fs*2
        need(len(ticks)>=2,"insufficient ticks")
        for v,t in ticks:
            pos=project(v)
            need(pos-span(t)/2>=end and pos+span(t)/2<=width-2,
                 "axis labels collide or clip; rescale or increase width")
            end=pos+span(t)/2+fs*.45
            line(e,pos,y0,pos,y1,"#d1dce0",.9)
            txt(e,pos,y1+fs*1.25,t,"middle")
        line(e,left,y1,right,y1,"#687e8a",1)
        for k,q in enumerate(p["groups"]):
            cy=y0+(k+.55)*step
            el=chart.elem(e,"g",{"id":f"p{j+1}-g{k+1}","data-code":q["code"],"data-n":q["n"]})
            chart.elem(el,"title",label="; ".join(a+": "+q[a] for a in STATS))
            txt(el,12,cy-.16*fs,q["label"])
            txt(el,12,cy+fs*.93,"n = "+str(q["n"]),fill="#465c6a")
            a,b,c,d,f=[project(q[name]) for name in STATS]
            if b!=d:
                need(d-b>=.7,"IQR below printable resolution; widen or request a different scale")
            for u,v,z,w in ((a,f,"#455e6d",.16),(b,d,ink,.65)):
                line(el,u,cy,v,cy,z,w*fs)
            for u in (a,f):
                line(el,u,cy-.34*fs,u,cy+.34*fs,"#455e6d",.13*fs)
            if b==d:
                line(el,b,cy-.32*fs,d,cy+.32*fs,ink,.13*fs)
            median(el,c,cy-.44*fs)
    ET.ElementTree(root).write(path,encoding="utf-8",xml_declaration=True)

def render_png(s,svg,font,path):
    from PIL import Image,ImageFont, __version__ as pillow_version
    from preview_png import raster
    png=s["png"]; dpi=png["dpi"]
    need(font is not None and chart.checksum(font)==png["font_sha256"],"unconfirmed font or changed bytes")
    im,pt=raster(svg,font,float(s["width_mm"]),dpi,s["min_pt"],kind="histogram")
    from fontTools import __version__ as fonttools_version
    root=ET.parse(svg).getroot()
    boxes=[]
    for t in root.iter("{"+chart.NS+"}text"):
        f=ImageFont.truetype(str(font),round(float(t.get("font-size"))*10),index=0)
        anchor={"start":"ls","middle":"ms","end":"rs"}[t.get("text-anchor")]
        a,b,c,d=f.getbbox(t.text,anchor=anchor)
        x=float(t.get("x"));y=float(t.get("y"))
        box=(x+a/10,y+b/10,x+c/10,y+d/10)
        need(not any(min(other[2],box[2])>max(other[0],box[0]) and min(other[3],box[3])>max(other[1],box[1])
                     for other in boxes),"rendered text overlaps; change width or label")
        boxes.append(box)
    im.save(path,dpi=(dpi,dpi))
    with Image.open(path) as got:
        got.load()
        actual=got.info["dpi"]
        need(got.n_frames==1 and got.size==im.size and got.tobytes()==im.tobytes() and
             max(abs(v-dpi) for v in actual)<.1,"PNG re-read mismatch")
        return {"pillow":pillow_version,"fonttools":fonttools_version,"pixels":list(got.size),"dpi":list(actual),"min_nominal_text_pt":pt,
                "png_sha256":chart.checksum(path),"font_sha256":png["font_sha256"]}

def build(a,out):
    s=chart.read_json(a.binding); check_spec(s)
    c=chart.read_json(a.case)
    need(c["case_id"]==s["case_id"] and c.get("output_contract"),"case identity or contract missing")
    need(a.task.read_text(encoding="utf-8-sig").strip(),"empty task")
    need(("png" in s)==bool(a.font),"specify PNG settings and --font together")
    inputs=[a.source,a.case,a.task]
    refs=[{"path":p.name,"sha256":chart.checksum(p)} for p in inputs]
    rows,panels,audit=calculate(a.source,s)
    need(refs==[{"path":p.name,"sha256":chart.checksum(p)} for p in inputs],"input changed while reading")
    out.mkdir(parents=True,exist_ok=False)
    dump(out/"snapshot.json",{"columns":[m["column"] for m in s["measures"]],"group_column":s["group"]["column"],"rows":rows})
    dump(out/"statistics.json",panels)
    draw(s,panels,out/"figure.svg")
    caption=["Distributions by "+s["group"]["label"]+". "+NOTE,
             "n counts valid observations per group and variable. Repeated values are retained; only explicitly marked missing values are unplotted. "+
             str(audit["unplotted_cells"])+" measurement cells not plotted. No imputation or outlier deletion."]
    for j,p in enumerate(panels):
        label=(chr(65+j)+". " if len(panels)>1 else "")+p["axis"]
        caption.append(label+" — "+"; ".join(f"{q['label']}: n={q['n']}, median {q['median']} [Q1 {q['q1']}, Q3 {q['q3']}], missing {q['missing']}" for q in p["groups"])+".")
    if audit["small_groups"]:
        caption.append("Caution: n < 4 in at least one group. Quartiles are descriptive only and may coincide.")
    (out/"caption.md").write_text("\n\n".join(caption)+"\n",encoding="utf-8",newline="\n")
    replay="python -B compare.py --case CASE --task TASK --source ORIGINAL --binding binding.json --output FRESH_DIR"
    error=""
    code=list(CODE)
    if "png" in s:
        code.append("preview_png.py")
        replay+=" --font CONFIRMED_FONT"
        try:
            audit["png"]=render_png(s,out/"figure.svg",a.font,out/"figure.png")
        except (OSError,ValueError,ImportError,KeyError,TypeError,ArithmeticError) as exc:
            error=" Missing or unverified PNG: "+str(exc)
            (out/"figure.png").unlink(missing_ok=True)
    for f in code:shutil.copyfile(ROOT/f,out/f)
    shutil.copyfile(a.binding,out/"binding.json")
    (out/"REPLAY.md").write_text("Run from this folder with original inputs:\n\n    "+replay+"\n\n"
        "Python >=3.10. PNG also needs Pillow >=10,<14, FontTools >=4,<5 and approved original font. "
        "Verify with the trusted external copy of compare.py, external binding, original inputs and --verify-only.\n",
        encoding="utf-8",newline="\n")
    audit.update({"version":VERSION,"source":refs[0],"binding_sha256":chart.checksum(a.binding),
                  "svg_sha256":chart.checksum(out/"figure.svg"),"group_order":list(s["group"]["labels"]),
                  "decision":"Unordered categories: compare within-panel positions, not numeric code distances, connected trends or pie shares."})
    dump(out/"audit.json",audit)
    result={"case_id":c["case_id"],"status":"review" if audit["unplotted_cells"] or audit["small_groups"] else "ok",
        "artifacts":sorted(f.name for f in out.iterdir()),"sources":refs,
        "main_result":{"figure":"figure.svg","summary":"statistics.json","group_by":s["group"]["column"],
                       "variables":[p["variable"] for p in panels],"source_rows":len(rows)},
        "uncertainty":NOTE+" Group labels, units and requested scope require independent review.",
        "change_log":{"deleted":0,"imputed":0,"unplotted_cells":audit["unplotted_cells"]}}
    try:
        hist_contract.check(result,c["output_contract"])
    except ValueError as exc:
        error+=" Result contract not fully validated: "+str(exc)
    if error:
        result["status"]="partial"
        result["uncertainty"]+=error
    dump(out/"result.json",result)
    return result

def run(a):
    out=a.output
    need(not out.is_symlink() and not ROOT.is_relative_to(out.resolve()),"unsafe output directory")
    for p in (a.source,a.task,a.case,a.binding,a.font):
        need(p is None or not p.resolve().is_relative_to(out.resolve()),"use independent originals outside output")
    if not a.verify_only:
        need(not out.exists(),"use a new directory")
        initial=build(a,out)
        need(initial["status"]!="partial",initial["uncertainty"])
    need(out.is_dir() and all(f.is_file() and not f.is_symlink() for f in out.iterdir()),"unexpected directory or link")
    with tempfile.TemporaryDirectory(prefix="compare-") as tmp:
        ref=Path(tmp)/"reference"
        wanted=build(a,ref)
        need(wanted["status"]!="partial",wanted["uncertainty"])
        need({p.name for p in out.iterdir()}=={p.name for p in ref.iterdir()},"delivery files differ from contract")
        for p in ref.iterdir():
            need(chart.checksum(p)==chart.checksum(out/p.name),"delivery differs from external replay: "+p.name)
    return {"ok":True,"case_id":wanted["case_id"],"status":wanted["status"],**wanted["main_result"]}

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    for key in ("case","task","source","binding","output"):
        ap.add_argument("--"+key,required=True,type=Path)
    ap.add_argument("--verify-only",action="store_true")
    ap.add_argument("--font",type=Path)
    try:
        print(json.dumps(run(ap.parse_args()),ensure_ascii=True));return 0
    except (OSError,TypeError,ValueError,KeyError,ArithmeticError,ImportError,csv.Error,sqlite3.Error,ET.ParseError) as exc:
        print(json.dumps({"ok":False,"error":str(exc)},ensure_ascii=True));return 2

if __name__=="__main__":
    raise SystemExit(main())
