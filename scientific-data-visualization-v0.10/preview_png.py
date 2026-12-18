"""Rasterize this skill's verified SVG vocabulary using Pillow; no redrawing from guessed data."""
import argparse
import json
import math
import re
from pathlib import Path
import xml.etree.ElementTree as ET
from PIL import Image, ImageColor, ImageDraw, ImageFont
import chart

class FontCoverageError(ValueError):
 """The supplied font cannot faithfully encode the figure's text."""


def require_glyphs(root,font):
 # The same face (index 0) is selected when Pillow rasterizes the figure.
 # Generated SVG uses simple <text> elements; title/desc tooltips aren't painted.
 chars={ord(ch) for node in root.iter("{"+chart.NS+"}text") for ch in (node.text or "")}
 if not chars:
  raise FontCoverageError("no visible-text characters found to check")
 try:
  from fontTools.ttLib import TTFont, TTLibError
 except ImportError as exc:
  raise FontCoverageError("PNG glyph verification needs FontTools (see requirements-preview.txt)") from exc
 try:
  with TTFont(font,fontNumber=0) as face:
   cmap=face.getBestCmap() or {}
 except (OSError,TTLibError,ValueError,KeyError) as exc:
  raise FontCoverageError("cannot read a Unicode character map for the supplied font's first face") from exc
 missing=sorted(cp for cp in chars if not cmap.get(cp) or cmap[cp]==".notdef")
 if missing:
  codes=", ".join(f"U+{cp:04X}" for cp in missing[:12])
  rest=f" (+{len(missing)-12} more)" if len(missing)>12 else ""
  raise FontCoverageError(f"PNG font lacks required glyphs: {codes}{rest}; use an approved font that covers the actual labels")


TOKEN=re.compile(r'[MLHVZ]|[-+]?(?:\d+(?:\.\d*)?|\.\d+)')
def rgb(c,opacity):
 return None if c in (None,"none") else ImageColor.getrgb(c)+(round(255*opacity),)
def path_parts(d):
 a=TOKEN.findall(d)
 if re.sub(TOKEN,"",d).strip(" ,\r\n\t"):raise ValueError("unsupported path syntax")
 parts=[];cur=[];x=y=0
 while a:
  cmd=a.pop(0)
  if cmd in ("M","L"):
   x,y=float(a.pop(0)),float(a.pop(0))
   if cmd=="M" and cur:parts.append((cur,False));cur=[]
   cur.append((x,y))
  elif cmd=="H":
   x=float(a.pop(0));cur.append((x,y))
  elif cmd=="V":
   y=float(a.pop(0));cur.append((x,y))
  elif cmd=="Z":
   parts.append((cur,True));cur=[]
  else:raise ValueError("unrecognized path command")
 if cur:parts.append((cur,False))
 return parts

def raster(svg_file,font,width_mm,dpi,min_pt,kind="scatter"):
 if not all(math.isfinite(v) and v>0 for v in [width_mm,dpi,min_pt]):raise ValueError("positive width, dpi and minimum point size required")
 root=ET.parse(svg_file).getroot()
 if kind=="scatter":
  if root.get("viewBox")!="0 0 960 620":raise ValueError("unknown chart viewport")
  view_w,view_h=960,620
 elif kind=="histogram":
  raw=root.get("viewBox","").split()
  if len(raw)!=4 or raw[:2]!=["0","0"] or not all(re.fullmatch(r"[1-9][0-9]{1,3}",n) for n in raw[2:]):
   raise ValueError("unknown histogram viewport")
  view_w,view_h=map(int,raw[2:])
  if not width_mm.is_integer() or view_w!=width_mm*4 or root.get("width")!=f"{int(width_mm)}mm":
   raise ValueError("histogram SVG width differs from the reviewed PNG width")
 else:raise ValueError("unsupported raster vocabulary")
 w=int(round(width_mm*dpi/25.4));h=int(round(w*view_h/view_w))
 if min(w,h)<1 or w*h*4>36_000_000:raise ValueError("render exceeds SVG preview capacity")
 require_glyphs(root,font)
 factor=w*2/view_w
 im=Image.new("RGB",(w*2,h*2),"white")
 dr=ImageDraw.Draw(im,"RGBA")
 font_sizes=[]
 fonts={}
 def xy(x,y,dx,dy):return (round((x+dx)*factor),round((y+dy)*factor))
 def draw(n,style,dx=0,dy=0):
  style=style | {k:n.get(k) for k in ("fill","stroke","stroke-width","font-size","text-anchor","font-weight","opacity") if n.get(k) is not None}
  transform=n.get("transform","")
  kind=n.tag.rsplit("}",1)[-1]
  rot=None
  if transform.startswith("translate(") and transform.endswith(")"):
   a,b=map(float,transform[10:-1].split());dx+=a;dy+=b
  elif kind=="text" and transform.startswith("rotate(-90 "):
   rot=-90
  elif transform:raise ValueError("unsupported SVG transform")
  val=lambda k,d=0:float(n.get(k,d))
  opacity=float(style["opacity"])
  fill,stroke=rgb(style["fill"],opacity),rgb(style["stroke"],opacity)
  sw=max(1,round(float(style["stroke-width"])*factor))
  if kind in ("svg","g"):
   for c in n:draw(c,style,dx,dy)
  elif kind=="line" and stroke:
   dr.line([xy(val("x1"),val("y1"),dx,dy),xy(val("x2"),val("y2"),dx,dy)],fill=stroke,width=sw)
  elif kind in ("rect","circle"):
   x,y,width,height=(val("x"),val("y"),val("width"),val("height")) if kind=="rect" else (-val("r"),-val("r"),2*val("r"),2*val("r"))
   bounds=[xy(x,y,dx,dy),xy(x+width,y+height,dx,dy)]
   (dr.rectangle if kind=="rect" else dr.ellipse)(bounds,fill=fill,outline=stroke,width=sw)
  elif kind=="path":
   for ps,closed in path_parts(n.get("d","")):
    pts=[xy(x,y,dx,dy) for x,y in ps]
    if closed and fill:dr.polygon(pts,fill=fill)
    if (stroke or (not closed and fill)) and len(pts)>=2:
     dr.line(pts+[pts[0]] if closed else pts,fill=stroke or fill,width=sw,joint="curve")
  elif kind=="text" and (s:=n.text):
   # A supplied font is used throughout; character coverage does not guarantee text shaping.
   px=float(style["font-size"]);font_sizes.append(px)
   size=max(1,round(px*factor))
   if size not in fonts:fonts[size]=ImageFont.truetype(str(font),size,index=0)
   f=fonts[size]
   anchor={"start":"ls","middle":"ms","end":"rs"}[style["text-anchor"]]
   pos=xy(val("x"),val("y"),dx,dy)
   if rot is None:
    box=dr.textbbox(pos,s,font=f,anchor=anchor)
    if box[0]<0 or box[1]<0 or box[2]>w*2 or box[3]>h*2:
     raise ValueError("rendered text exceeds the output canvas: "+s[:80])
    dr.text(pos,s,font=f,anchor=anchor,fill=fill)
   else:
    left,top,right,bottom=dr.textbbox((0,0),s,font=f,anchor=anchor)
    text_layer=Image.new("RGBA",(right-left+2,bottom-top+2))
    ImageDraw.Draw(text_layer).text((-left+1,-top+1),s,font=f,anchor=anchor,fill=fill)
    tile=text_layer.transpose(Image.Transpose.ROTATE_90)
    x1,y1=pos[0]+top-1,pos[1]-right-1
    if x1<0 or y1<0 or x1+tile.width>w*2 or y1+tile.height>h*2:
     raise ValueError("rotated text exceeds the output canvas: "+s[:80])
    im.paste(tile,(x1,y1),tile)
   # text elements contain no other supported content
  elif kind not in ("title","desc","line","text"):
   raise ValueError(f"unsupported SVG element {kind}")
 draw(root,{"fill":"#000000","stroke":"none","stroke-width":1,"font-size":14,"text-anchor":"start","opacity":1})
 measured_min=min(font_sizes)*width_mm*72/(25.4*view_w)
 if measured_min+1e-9<min_pt:
  raise ValueError(f"smallest nominal text {measured_min:.2f} pt at requested width, below {min_pt:.2f} pt; redesign for this width")
 return im.resize((w,h),Image.Resampling.LANCZOS),round(measured_min,4)

def run(source,spec,output,font,width_mm,dpi,min_pt):
 chart.verify(source,spec,output)
 path=output/"figure.png";report=output/"preview-audit.json";svg=output/"figure.svg"
 if path.exists() or report.exists():raise ValueError("preview already exists; use a fresh result")
 img,actual_pt=raster(svg,font,width_mm,dpi,min_pt)
 with path.open("xb") as f:img.save(f,format="PNG",dpi=(dpi,dpi))
 with Image.open(path) as other:
  other.load()
  d=other.info.get("dpi")
  if other.size!=img.size or other.format!="PNG" or not d or max(abs(v-dpi) for v in d)>.1:
   raise ValueError("read-back PNG size or DPI metadata mismatch")
  if not any(lo!=hi for lo,hi in other.convert("RGB").getextrema()):raise ValueError("nonuniform figure expected")
  obs={"png_pixels":list(other.size),"dpi":list(d),"target_width_mm":width_mm,"actual_width_mm":other.width*25.4/d[0],
       "min_nominal_text_pt":actual_pt,"source_svg_sha256":chart.checksum(svg),"font_sha256":chart.checksum(font),
       "png_sha256":chart.checksum(path),"limitations":"Verified SVG raster preview: used code points checked in font face 0; does not certify shaping, glyph design, publication print or color-vision suitability."}
 chart.write_json(report,obs)
 return obs

def main():
 ap=argparse.ArgumentParser(description=__doc__)
 for k in ("source","spec","output","font"):ap.add_argument(k,type=Path)
 ap.add_argument("--width-mm",type=float,default=165)
 ap.add_argument("--dpi",type=float,default=300)
 ap.add_argument("--min-pt",type=float,default=6)
 a=ap.parse_args()
 try:r=run(a.source,a.spec,a.output,a.font,a.width_mm,a.dpi,a.min_pt)
 except (OSError,ValueError,KeyError,TypeError,OverflowError,IndexError,ET.ParseError,ImportError) as e:
  print(json.dumps({"ok":False,"error":str(e)},ensure_ascii=True));return 2
 print(json.dumps({"ok":True,**r},ensure_ascii=True));return 0
if __name__=="__main__":raise SystemExit(main())
