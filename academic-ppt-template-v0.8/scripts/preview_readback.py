"""Verify that submitted per-slide PNGs are actual rasters of the delivered PDF."""
from pathlib import Path
from hashlib import sha256
from tempfile import TemporaryDirectory
import argparse
import json
import re
import shutil
import subprocess


NAME=re.compile(r"page-(\d+)\.png\Z")
def digest(path):
 with path.open("rb") as f:
  h=sha256()
  while data:=f.read(1024*1024):h.update(data)
  return h.hexdigest()

def pixels(path):
 from PIL import Image
 if path.is_symlink():raise ValueError("preview cannot be symlink")
 with Image.open(path) as im:
  if im.format!="PNG" or max(im.size)>8192 or getattr(im,"n_frames",1)!=1:raise ValueError("invalid preview PNG")
  im.load();img=im.convert("RGB")
  return img.size,sha256(img.tobytes()).hexdigest()

def call(args):
 r=subprocess.run(args,capture_output=True,timeout=120)
 if r.returncode:raise ValueError(f"{Path(args[0]).name} failed (exit {r.returncode})")
 return r.stdout.decode(errors="replace")

def verify(deck,pdf,receipt,dpi):
 if not 36<=dpi<=300:raise ValueError("DPI out of preview range")
 for f in (deck,pdf,receipt):
  if f.is_symlink() or not f.is_file():raise ValueError("must inspect actual local files, not a symlink")
 rec=json.loads(receipt.read_text(encoding="utf-8-sig"))
 issues=[]; pages={}
 def error(code,page=None):issues.append({"code":code,"page":page})
 if rec.get("source_sha256")!=digest(deck) or rec.get("pdf_sha256")!=digest(pdf):error("stale_receipt")
 prevdir=receipt.parent
 listed=rec.get("png_pages")
 if not isinstance(listed,list):raise ValueError("receipt must list PNGs")
 for item in listed:
  n=item["file"];m=NAME.fullmatch(n)
  if not m or int(m[1])<1:raise ValueError("invalid preview filename")
  idx=int(m[1]);here=prevdir/n
  if idx in pages:raise ValueError("duplicate preview page number")
  pages[idx]=here
  if here.is_symlink() or not here.is_file():error("missing_preview",idx)
  elif digest(here)!=item["sha256"]:error("preview_fingerprint",idx)
 extra=set(prevdir.glob("page-*.png"))-set(pages.values())
 if extra:error("extra_preview")
 tool=shutil.which("pdftoppm")
 if not tool:raise ValueError("pdftoppm unavailable; cannot attest previews")
 info=shutil.which("pdfinfo")
 if not info:raise ValueError("pdfinfo unavailable")
 page_match=re.search(r"^Pages:\s+(\d+)",call([info,str(pdf)]),re.M)
 if not page_match or not 1<=int(page_match[1])<=80:raise ValueError("unknown or unsupported PDF page count")
 n=int(page_match[1])
 with TemporaryDirectory(prefix="buct-ppt-proof-") as tmp:
  prefix=Path(tmp)/"page"
  call([tool,"-png","-r",str(dpi),str(pdf),str(prefix)])
  fresh={int(NAME.fullmatch(f.name)[1]):f for f in Path(tmp).glob("page-*.png") if NAME.fullmatch(f.name)}
  if set(fresh)!=set(range(1,n+1)):error("rerender_page_count")
  for idx in sorted(set(fresh)-set(pages)):error("unlisted_page",idx)
  for idx in sorted(set(pages)-set(fresh)):error("no_pdf_page",idx)
  for idx in sorted(set(fresh)&set(pages)):
   if pages[idx].is_file() and not pages[idx].is_symlink():
    try:
     if pixels(pages[idx])!=pixels(fresh[idx]):error("wrong_preview_pixels",idx)
    except ImportError:error("preview_dependency_unavailable",idx)
    except (OSError,ValueError):error("preview_decode_error",idx)
 result={"status":"checks_passed" if not issues else "needs_review","page_count":n,
         "checked_previews":len(pages),"dpi":dpi,"issues":issues,
         "scope":"same-renderer repeat of delivered PDF, plus verified receipt. Does not prove typography or scientific interpretation."}
 return result

def main():
 p=argparse.ArgumentParser(description=__doc__)
 for k in ("deck","pdf","receipt","report"):p.add_argument("--"+k,type=Path,required=True)
 p.add_argument("--dpi",type=int,default=85)
 a=p.parse_args()
 try:
  result=verify(a.deck,a.pdf,a.receipt,a.dpi)
  with a.report.open("x",encoding="utf8") as f:json.dump(result,f,indent=2,ensure_ascii=False);f.write("\n")
 except (OSError,ValueError,KeyError,TypeError,subprocess.TimeoutExpired) as e:
  print(json.dumps({"status":"error","detail":str(e)},ensure_ascii=True));return 1
 print(json.dumps(result,ensure_ascii=True))
 return 0 if not result["issues"] else 2
if __name__=="__main__":raise SystemExit(main())
