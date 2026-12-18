"""Reproducible, traceable two-numeric-variable plot (standard-library SVG)."""
import argparse
import csv
from decimal import Decimal, InvalidOperation
import hashlib
import json
import math
from pathlib import Path
import sqlite3
import textwrap
import xml.etree.ElementTree as ET
from collections import Counter

NS="http://www.w3.org/2000/svg"
ET.register_namespace("",NS)
PALETTE=("#1c517e","#ad481d","#287253","#784a87","#8a6514","#245c60","#575859","#9a3550")
SHAPES=("circle","square","diamond","triangle","cross","ring","plus","triangle_down")
VIEW=(960,620)
MAX_ROWS=20000

def read_json(path):
 def unique(items):
  d={}
  for k,v in items:
   if k in d:raise ValueError(f"duplicate JSON key {k}")
   d[k]=v
  return d
 return json.loads(path.read_text(encoding="utf-8-sig"),object_pairs_hook=unique)

def checksum(path):
 return hashlib.sha256(path.read_bytes()).hexdigest()

def ident(s):
 if not isinstance(s,str) or not s or "\x00" in s:raise ValueError("invalid SQLite name")
 return '"'+s.replace('"','""')+'"'

def inputs(source,spec,cols):
 fmt=spec.get("input_format","csv")
 if fmt in ("csv","tsv"):
  with source.open(encoding=spec.get("encoding","utf-8-sig"),newline="") as f:
   r=csv.DictReader(f,delimiter="\t" if fmt=="tsv" else ",",strict=True)
   hdr=r.fieldnames or []
   if len(hdr)!=len(set(hdr)) or not hdr or "" in hdr or not set(cols)<=set(hdr):
    raise ValueError("missing/ambiguous data columns; verify original header")
   for seq,row in enumerate(r,1):
    if seq>MAX_ROWS:raise ValueError("source above supported limit; specify scope explicitly")
    if None in row or any(v is None for v in row.values()):raise ValueError(f"malformed record {seq}")
    yield str(seq),row
 elif fmt=="sqlite":
  sql=spec["sqlite"];table=sql["table"];key=sql["row_id"]
  if Path(str(source)+"-wal").exists() or Path(str(source)+"-journal").exists():
   raise ValueError("use a stable SQLite snapshot without pending WAL/journal")
  with sqlite3.connect(source.resolve().as_uri()+"?mode=ro",uri=True) as db:
   db.execute("PRAGMA query_only=ON")
   db.execute("PRAGMA trusted_schema=OFF")
   typ=db.execute("SELECT type FROM sqlite_schema WHERE name=?",(table,)).fetchone()
   if typ!=("table",):raise ValueError("SQLite source must be a named table")
   columns={r[1] for r in db.execute(f"PRAGMA table_info({ident(table)})")}
   read=list(dict.fromkeys([key,*cols]))
   if not set(read)<=columns:raise ValueError("missing SQLite column")
   query=f'SELECT {",".join(map(ident,read))} FROM {ident(table)} ORDER BY {ident(key)} COLLATE BINARY LIMIT ?'
   seen=set()
   for i,record in enumerate(db.execute(query,(MAX_ROWS+1,)),1):
    if i>MAX_ROWS:raise ValueError("SQLite source above supported limit")
    if record[0] is None or isinstance(record[0],bytes):raise ValueError("invalid SQLite row identifier")
    rid=str(record[0])
    if rid in seen:raise ValueError("duplicate SQLite row identifier")
    seen.add(rid)
    if any(isinstance(v,bytes) for v in record):raise ValueError("blob not supported")
    yield rid,{k:("" if v is None else str(v)) for k,v in zip(read,record)}
 else:raise ValueError("supported input: csv, tsv, sqlite")

def number(raw,missing):
 val=raw.strip()
 if val in missing:return None,"missing"
 try:d=Decimal(val)
 except InvalidOperation:return None,"not_numeric"
 if not d.is_finite():return None,"not_finite"
 try:f=float(d)
 except (OverflowError,ValueError):return None,"out_of_range"
 if not math.isfinite(f) or abs(f)>1e70 or (f==0 and d!=0):return None,"out_of_range"
 return f,None

def axis(raw,spec):
 required={"column","label","unit"}
 if not isinstance(spec,dict) or not required<=set(spec) or any(not isinstance(spec[k],str) or not spec[k].strip() for k in required):
  raise ValueError("each axis needs a column, label and explicit unit (use '1' if dimensionless)")
 scale=spec.get("scale","linear")
 if scale not in ("linear","log10"):raise ValueError("unsupported axis scale")
 n,err=number(raw,spec.get("missing",[""]))
 if n is not None and scale=="log10" and n<=0:return None,"nonpositive_on_log"
 return n,err

def collect(source,spec):
 x,y=spec["x"],spec["y"];group=spec.get("group")
 columns=[x["column"],y["column"]]+([group["column"]] if group else [])
 labels=group["labels"] if group else {"__all__":"Observations"}
 if not isinstance(labels,dict) or not labels or len(labels)>len(SHAPES) or any(not isinstance(s,str) or not s or len(s)>48 for s in labels.values()) or len(set(labels.values()))!=len(labels):
  raise ValueError("explicit, unique group labels required (max 8; use small multiples if many)")
 points=[]; rejected=[]
 for rid,row in inputs(source,spec,columns):
  xr,yr=row[columns[0]],row[columns[1]]; code=row[columns[2]] if group else "__all__"
  xv,xe=axis(xr,x);yv,ye=axis(yr,y)
  item={"source_row":rid,"x_raw":xr,"y_raw":yr,"group":code}
  why=[f"x:{xe}" for _ in [0] if xe]+[f"y:{ye}" for _ in [0] if ye]+(["group:unmapped"] if code not in labels else [])
  if why:rejected.append(item|{"reason":"; ".join(why)})
  else:points.append(item|{"x":xv,"y":yv})
 if not points:raise ValueError("no eligible observations")
 for key in ("x","y"):
  lookup={}
  for p in points:
   numeric=Decimal(p[key+"_raw"].strip())
   pix=math.log10(p[key]) if spec[key].get("scale")=="log10" else p[key]
   if pix in lookup and numeric!=lookup[pix]:
    raise ValueError(f"{key} axis precision collapses distinct input values; use a documented rescaling before plotting")
   lookup[pix]=numeric
 return points,rejected,labels

def frame_axis(values,scale):
 vs=[math.log10(x) for x in values] if scale=="log10" else values
 lo,hi=min(vs),max(vs)
 gap=hi-lo
 if not math.isfinite(gap):raise ValueError("axis overflow")
 if gap==0:
  delta=max(abs(lo)*0.08,0.15 if scale=="log10" else 1.0)
  lo-=delta;hi+=delta
 else:
  lo-=gap*.055;hi+=gap*.055
 offset=""
 if scale=="log10":
  candidates=[(float(j)+math.log10(m),m*10.0**j) for j in range(math.floor(lo),math.ceil(hi)+1) for m in (1,2,5)]
  candidates=[(p,d) for p,d in candidates if lo<=p<=hi]
  if len(candidates)>8:
   decade=[(p,d) for p,d in candidates if p==round(p)]
   candidates=decade[::max(1,math.ceil(len(decade)/8))]
  if len(candidates)<3:candidates=[(lo+(hi-lo)*j/4,10**(lo+(hi-lo)*j/4)) for j in range(5)]
  texts=None
  for n in (5,8,12,16,17):
   possible=[format(d,f".{n}g") for _,d in candidates]
   if len(set(possible))==len(possible):
    texts=possible;break
  if texts is None:raise ValueError("log ticks cannot be distinguished; rescale the source axis")
  tics=[(p,s) for (p,_),s in zip(candidates,texts)]
 else:
  rough=(hi-lo)/5
  if rough<=0:raise ValueError("axis range too narrow")
  base=10.0**math.floor(math.log10(rough))
  if not base:raise ValueError("axis underflow")
  step=next(k*base for k in (1,2,2.5,5,10) if k*base>=rough)
  exact=[Decimal(str(step))*j for j in range(math.ceil(lo/step),math.floor(hi/step)+1)]
  anchor=(exact[0] if exact and max(abs(lo),abs(hi))/(hi-lo)>10000 else Decimal(0))
  if anchor:
   offset=str(anchor.normalize()) if abs(anchor)>=Decimal("1e9") else format(anchor.normalize(),"f")
  tics=[(float(d),format((d-anchor).normalize(),"f") if 1e-5<=abs(d-anchor)<=1e7 else str((d-anchor).normalize())) for d in exact]
 if len({v for _,v in tics})!=len(tics):raise ValueError("indistinguishable tick labels")
 return lo,hi,tics,offset

def text(parent,x,y,label,**attrs):
 return elem(parent,"text",{"x":x,"y":y,**attrs},label)
def elem(parent,tag,attrs=None,label=None):
 child=ET.SubElement(parent,f"{{{NS}}}{tag}",{k:str(v) for k,v in (attrs or {}).items()})
 if label is not None:child.text=label
 return child
def coord(v):return f"{v:.4f}"
def label(spec):
 base=spec["label"];unit=spec["unit"];scale=spec.get("scale","linear")
 return base+("" if unit=="1" else f" ({unit})")+(" [log10 scale]" if scale=="log10" else "")
def setup(points,labels,spec):
 xscale=spec["x"].get("scale","linear");yscale=spec["y"].get("scale","linear")
 xa=frame_axis([p["x"] for p in points],xscale);ya=frame_axis([p["y"] for p in points],yscale)
 side=250 if spec.get("group") else 80
 profile=spec.get("layout","standard")
 if profile not in ("standard","one_column"):raise ValueError("unknown layout profile")
 if profile=="one_column" and len(labels)>2:raise ValueError("one-column profile supports at most two groups; split panels with documented scope")
 area=(145,112,922,400) if profile=="one_column" else (120,116,960-side,520)
 # margins leave a separate legend column; coordinates are always within the panel
 return xa,ya,area
def positions(p,spec,layout):
 (xlo,xhi,_,_),(ylo,yhi,_,_),(l,t,r,b)=layout
 x=math.log10(p["x"]) if spec["x"].get("scale")=="log10" else p["x"]
 y=math.log10(p["y"]) if spec["y"].get("scale")=="log10" else p["y"]
 return coord(l+(x-xlo)/(xhi-xlo)*(r-l)),coord(b-(y-ylo)/(yhi-ylo)*(b-t))
def mark(parent,shape):
 # finite finite-size marks at local origin; transform has exact source-derived coordinates
 if shape in ("circle","ring"):return elem(parent,"circle",{"r":4,"fill":"none"} if shape=="ring" else {"r":4})
 if shape=="square":return elem(parent,"rect",{"x":-3.8,"y":-3.8,"width":7.6,"height":7.6})
 paths={"diamond":"M0 -5 L5 0 L0 5 L-5 0Z","triangle":"M0 -5 L5 4 L-5 4Z",
        "triangle_down":"M-5 -4 L5 -4 L0 5Z","plus":"M-5 0 H5 M0 -5 V5","cross":"M-4 -4 L4 4 M-4 4 L4 -4"}
 return elem(parent,"path",{"d":paths[shape],"fill":"none"} if shape in ("cross","plus") else {"d":paths[shape]})
def svg(points,rejected,labels,spec):
 layout=setup(points,labels,spec);(xlo,xhi,xs,xo),(ylo,yhi,ys,yo),(l,t,r,b)=layout
 compact=spec.get("layout")=="one_column"
 tick_font=25 if compact else 14
 labels_font=26 if compact else 17
 def axis_label(axis_spec,offset):
  return label(axis_spec)+(f" [add {offset} to ticks]" if offset else "")
 groupstyle={k:(SHAPES[i],PALETTE[i]) for i,k in enumerate(labels)}
 count=Counter(p["group"] for p in points)
 root=ET.Element(f"{{{NS}}}svg",{"viewBox":"0 0 960 620","width":"960","height":"620","role":"img","aria-labelledby":"figure-title figure-desc","font-family":"Arial, 'Noto Sans CJK SC', 'Microsoft YaHei', sans-serif"})
 elem(root,"title",{"id":"figure-title"},spec["title"])
 elem(root,"desc",{"id":"figure-desc"},f"Source-mapped scatterplot. {len(points)} plotted; {len(rejected)} not plotted.")
 elem(root,"rect",{"width":960,"height":620,"fill":"#ffffff"})
 text(root,l,53,spec["title"],fill="#172633",**{"font-size":34 if compact else 28,"font-weight":"700"})
 text(root,l,86,f"{len(points):,} plotted | {len(rejected):,} not plotted" if compact else f"{len(points):,} observations plotted | {len(rejected):,} not plotted",fill="#4c5a64",**{"font-size":25 if compact else 14})
 if spec.get("title_note") and not compact:text(root,r,85,spec["title_note"],fill="#4c5a64",**{"font-size":13,"text-anchor":"end"})
 a=elem(root,"g",{"fill":"#344650","font-size":tick_font})
 for value,s in xs:
  x=coord(l+(value-xlo)/(xhi-xlo)*(r-l))
  elem(a,"line",{"x1":x,"x2":x,"y1":t,"y2":b,"stroke":"#e5ebee"})
  text(a,x,b+(31 if compact else 23),s,**{"text-anchor":"middle"})
 for value,s in ys:
  yy=coord(b-(value-ylo)/(yhi-ylo)*(b-t))
  elem(a,"line",{"x1":l,"x2":r,"y1":yy,"y2":yy,"stroke":"#e5ebee"})
  text(a,l-12,float(yy)+(8 if compact else 5),s,**{"text-anchor":"end"})
 elem(a,"path",{"d":f"M{l} {t} V{b} H{r}","stroke":"#354651","stroke-width":1.2,"fill":"none"})
 text(a,(l+r)/2,b+(70 if compact else 57),axis_label(spec["x"],xo),id="x-label",**{"font-size":labels_font,"text-anchor":"middle"})
 y=(t+b)/2
 text(a,42 if compact else 32,y,axis_label(spec["y"],yo),id="y-label",transform=f"rotate(-90 {42 if compact else 32} {y})",**{"font-size":labels_font,"text-anchor":"middle"})
 marks=elem(root,"g",{"id":"observations"})
 for p in points:
  x,yy=positions(p,spec,layout);shape,color=groupstyle[p["group"]]
  g=elem(marks,"g",{"data-row":p["source_row"],"data-group":p["group"],"transform":f"translate({x} {yy})",
        "fill":color,"stroke":color,"stroke-width":"1.2","opacity":"0.82"})
  elem(g,"title",{},f"row {p['source_row']} | x={p['x_raw']} | y={p['y_raw']}")
  mark(g,shape)
 if spec.get("group"):
  start=l if compact else r+31
  text(root,start,515 if compact else t+3,spec["group"].get("label","Series"),id="legend-title",fill="#172633",**{"font-size":25 if compact else 15,"font-weight":"700"})
  yy=550 if compact else t+30
  for k,v in labels.items():
   shape,color=groupstyle[k]
   lines=textwrap.wrap(f"{v}  [{count[k]}]",width=53 if compact else 20,break_long_words=True,break_on_hyphens=False)
   step=28 if compact else 17
   if yy+step*(len(lines)-1)>598:raise ValueError("legend cannot fit: shorten display labels or split panels")
   sym=elem(root,"g",{"data-legend":k,"transform":f"translate({start+8} {yy})","fill":color,"stroke":color,"stroke-width":"1.5"})
   mark(sym,shape)
   for j,line in enumerate(lines):
    text(sym,23 if compact else 15,5+j*step,line,fill="#344650",stroke="none",**{"font-size":25 if compact else 13})
   yy+=step*len(lines)+(8 if compact else 12)
 return root,layout
def write_json(path,obj):
 with path.open("x",encoding="utf-8",newline="\n") as f:json.dump(obj,f,ensure_ascii=False,indent=2,allow_nan=False);f.write("\n")
def provenance(source,specfile,points,rejected,labels):
 by=Counter(p["group"] for p in points); reason=Counter(r["reason"] for r in rejected)
 return {"plot":"scatter","input_rows":len(points)+len(rejected),"plotted_rows":len(points),"not_plotted":len(rejected),
         "groups":{k:{"label":v,"plotted":by[k]} for k,v in labels.items()},"reasons":dict(reason),
         "source_sha256":checksum(source),"spec_sha256":checksum(specfile)}

def render(source,specfile,out):
 spec=read_json(specfile)
 if not isinstance(spec.get("title"),str) or not spec["title"].strip() or len(spec["title"])>80:raise ValueError("short plot title required")
 points,rejections,labels=collect(source,spec)
 tree,layout=svg(points,rejections,labels,spec)
 out.mkdir(exist_ok=False)
 with (out/"figure.svg").open("xb") as f:ET.ElementTree(tree).write(f,encoding="utf-8",xml_declaration=True)
 data=provenance(source,specfile,points,rejections,labels)
 write_json(out/"audit.json",data)
 with (out/"plot-data.csv").open("x",encoding="utf-8",newline="") as f:
  writer=csv.writer(f);writer.writerow(["source_row","x_raw","y_raw","group","x_numeric","y_numeric","disposition","reason"])
  writer.writerows([p["source_row"],p["x_raw"],p["y_raw"],p["group"],p["x"],p["y"],"plotted",""] for p in points)
  writer.writerows([p["source_row"],p["x_raw"],p["y_raw"],p["group"],"","","not_plotted",p["reason"]] for p in rejections)
 caption=f"{spec['title']}\n\nScatterplot of {label(spec['x'])} vs {label(spec['y'])}. Each mark is one source record (n={len(points)}). Points can overlap. "
 if spec.get("group"):caption+="Series use both marker shape and color. "
 caption+=f"No aggregation, fit, statistical inference or imputation. {len(rejections)} source records were not plotted; see plot-data.csv for original values and reasons.\n"
 with (out/"caption.md").open("x",encoding="utf-8",newline="\n") as f:f.write(caption)
 write_json(out/"result.json",{"case_id":spec.get("case_id"),"status":"review" if rejections else "ok",
   "artifacts":["figure.svg","audit.json","plot-data.csv","caption.md"],"sources":[{"path":source.name,"sha256":data["source_sha256"]}],
   "uncertainty":"One mark per eligible source record; overplotting may occur. Omitted records are enumerated, no inferred scientific conclusions.",
   "change_log":{"imputed":0,"deleted":0,"not_plotted":len(rejections)}})

def verify(source,specfile,out):
 spec=read_json(specfile);points,rejected,labels=collect(source,spec)
 want,_=svg(points,rejected,labels,spec)
 path=out/"figure.svg"
 if path.stat().st_size>30_000_000:raise ValueError("SVG too large")
 raw=path.read_bytes()
 if b"<!DOCTYPE" in raw.upper() or b"<!ENTITY" in raw.upper():raise ValueError("unsafe SVG declarations")
 got=ET.fromstring(raw)
 # Compare actual SVG marker shapes, styles, numeric transforms, axes, labels and all legend elements.
 if ET.tostring(got)!=ET.tostring(want):raise ValueError("SVG geometry, labels or encoding do not match source and spec")
 if read_json(out/"audit.json")!=provenance(source,specfile,points,rejected,labels):
  raise ValueError("audit is inconsistent with original source")
 expected=[[p["source_row"],p["x_raw"],p["y_raw"],p["group"],str(p["x"]),str(p["y"]),"plotted",""] for p in points]
 expected += [[p["source_row"],p["x_raw"],p["y_raw"],p["group"],"","","not_plotted",p["reason"]] for p in rejected]
 with (out/"plot-data.csv").open(encoding="utf-8",newline="") as f:
  r=csv.reader(f,strict=True)
  if next(r)!=["source_row","x_raw","y_raw","group","x_numeric","y_numeric","disposition","reason"] or list(r)!=expected:
   raise ValueError("plot-data.csv does not reproduce the source row mapping")
 return len(points),len(rejected)

def main():
 ap=argparse.ArgumentParser(description=__doc__)
 ap.add_argument("mode",choices=["render","verify"]);ap.add_argument("source",type=Path)
 ap.add_argument("spec",type=Path);ap.add_argument("output",type=Path)
 a=ap.parse_args()
 try:
  if a.mode=="render":render(a.source,a.spec,a.output)
  n,r=verify(a.source,a.spec,a.output)
 except (OSError,ValueError,KeyError,TypeError,OverflowError,sqlite3.Error,csv.Error,ET.ParseError,StopIteration) as e:
  print(json.dumps({"ok":False,"error":str(e)},ensure_ascii=True));return 2
 print(json.dumps({"ok":True,"plotted":n,"not_plotted":r},ensure_ascii=True))
 return 0
if __name__=="__main__":raise SystemExit(main())
