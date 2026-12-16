"""Register a reviewed same-aspect cleanup output for flat, text-only mask regions.

Not a general image editor. Only use after human/independent confirmation that
each declared cleanup rectangle is uniform panel background behind text.
"""
import argparse
from hashlib import sha256
import json
import math
from pathlib import Path
from statistics import median
from PIL import Image


def filehash(path):
    return sha256(path.read_bytes()).hexdigest()


def opened(path):
    with Image.open(path) as im:
        if not (400 <= im.width <= 5000 and 240 <= im.height <= 4000 and im.width*im.height <= 14_000_000):
            raise ValueError("unsupported image size")
        if int(im.getexif().get(274,1)) != 1:raise ValueError("resolve EXIF orientation before defining anchors")
        return im.convert("RGB")


def region(im,box):
    x0,y0,x1,y1=box
    if not 5<=x0<x1<=im.width-5 or not 5<=y0<y1<=im.height-5:
        raise ValueError("cleanup strip must leave measurable surrounding pixels")
    if min(x1-x0,y1-y0)<10:raise ValueError("cleanup rectangle too small")
    outer=[(x,y) for x in range(x0,x1) for y in (y0-3,y0-2,y1+1,y1+2)]
    outer.extend((x,y) for y in range(y0,y1) for x in (x0-3,x0-2,x1+1,x1+2))
    inner=[(x,y) for x in range(x0,x1) for y in (y0,y0+1,y1-2,y1-1)]
    inner.extend((x,y) for y in range(y0,y1) for x in (x0,x0+1,x1-2,x1-1))
    return outer,inner


def adapt(original, candidate, job, review, out):
    if review.get("flat_text_only_reviewed") is not True:
        raise ValueError("cannot assume texture-free text-only cleanup")
    if review.get("original_sha256")!=filehash(original):
        raise ValueError("review is for a different source image")
    source,raw=opened(original),opened(candidate)
    ratio=(raw.width/raw.height)/(source.width/source.height)
    if abs(ratio-1)>.001:
        raise ValueError("aspect changed; reject instead of stretching")
    scaled=raw.resize(source.size,Image.Resampling.LANCZOS)
    def location(im,axis,mid,orth):
        px=im.load()
        if axis=="x":
            if not 6<=mid<im.width-7 or not 0<=orth<im.height:raise ValueError("invalid x landmark")
            level=lambda k:sum(px[k,orth])
        elif axis=="y":
            if not 6<=mid<im.height-7 or not 0<=orth<im.width:raise ValueError("invalid y landmark")
            level=lambda k:sum(px[orth,k])
        else:raise ValueError("invalid landmark axis")
        # contrast check prevents passing a blank/flat image as registered
        probes=[(abs(level(q+1)-level(q)),q) for q in range(mid-5,mid+6)]
        return max(probes)
    anchors=review.get("landmarks",[])
    if len(anchors)!=len({tuple(a) for a in anchors}) or sum(a[0]=="x" for a in anchors)<4 or sum(a[0]=="y" for a in anchors)<4:
        raise ValueError("at least four distinct landmark checks on each axis are required")
    result=[]
    for a,mid,orth in anchors:
        sc,ref=location(source,a,mid,orth);dc,found=location(scaled,a,mid,orth)
        if min(sc,dc)<27 or abs(ref-found)>4:
            raise ValueError("landmark contrast too weak or source frames not aligned")
        result.append([a,ref,found])
    jobs=job["labels"]
    if not isinstance(jobs,list) or not jobs:raise ValueError("require reviewed cleanup strips")
    preview=source.copy()
    modes=[]
    for label in jobs:
        box=tuple(label["cleanup"])
        if len(box)!=4 or not all(type(i) is int for i in box):raise ValueError("integer cleanup coordinates required")
        outer,inner=region(source,box)
        original_band=[source.getpixel(xy) for xy in outer]
        cleanup_band=[scaled.getpixel(xy) for xy in inner]
        to=tuple(round(median(c)) for c in zip(*original_band))
        fr=tuple(round(median(c)) for c in zip(*cleanup_band))
        # Restrict this path to the homogeneous scientific-figure label background.
        if any(max(abs(v-e) for v,e in zip(rgb,to))>4 for rgb in original_band):
            raise ValueError("source strip does not have a flat perimeter")
        patch=scaled.crop(box)
        delta=tuple(t-f for t,f in zip(to,fr))
        if max(map(abs,delta))>18:
            raise ValueError("cleanup color drift too large")
        if any(max(rgb)<170 for rgb in patch.getdata()):
            raise ValueError("dark residuals in cleared text strip; review model output")
        channels=patch.split()
        # A limited uniform per-channel offset, no edits to scientific graphics.
        matched=Image.merge("RGB",[channel.point([min(255,max(0,n+d)) for n in range(256)]) for channel,d in zip(channels,delta)])
        preview.paste(matched,box)
        modes.append({"id":label.get("id"),"channel_offsets":list(delta)})
    with out.open("xb") as f:preview.save(f,format="PNG")
    return {"ok":True,"original_sha256":filehash(original),"actual_model_cleanup_sha256":filehash(candidate),
            "registered_sha256":filehash(out),"original_size":list(source.size),"model_size":list(raw.size),
            "landmarks":result,"strips":modes,"scope":"explicit flat-text-only registration; no inference of figure semantics or official generator identity"}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for n in ["original","candidate","job","review","output","report"]:p.add_argument("--"+n,required=True,type=Path)
    a=p.parse_args()
    try:
        if a.output.exists() or a.report.exists():raise ValueError("fresh output and report paths required")
        result=adapt(a.original,a.candidate,json.loads(a.job.read_text(encoding="utf-8-sig")),
                    json.loads(a.review.read_text(encoding="utf-8-sig")),a.output)
        with a.report.open("x",encoding="utf8") as f:json.dump(result,f,indent=2,ensure_ascii=False);f.write("\n")
    except (OSError,ValueError,KeyError,TypeError,IndexError) as e:
        print(json.dumps({"ok":False,"error":str(e)},ensure_ascii=True));return 2
    print(json.dumps(result,ensure_ascii=True));return 0
if __name__=="__main__":raise SystemExit(main())
