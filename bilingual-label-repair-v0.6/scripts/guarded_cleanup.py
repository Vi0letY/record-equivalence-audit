"""Reinsert reviewed image-model cleanup on an opaque textured background only."""
from __future__ import annotations
import argparse
import json
import subprocess
from pathlib import Path
from PIL import Image
from label_core import (CheckError, box, changed_pixels, job_model, load_image, mask, sha, within)
from label_guard import json_in
from PIL import ImageOps

def need(ok,reason):
    if not ok:raise CheckError(reason)

def filehash(p):
    return sha(p.read_bytes())

def closest_edge(pic,axis,expected,row):
    extent=pic.width if axis=="x" else pic.height
    cross=pic.height if axis=="x" else pic.width
    need(axis in ("x","y") and 6<=expected<extent-7 and 0<=row<cross,"invalid registration landmark")
    def v(k):return sum(pic.getpixel((k,row) if axis=="x" else (row,k))[:3])
    return max((abs(v(k+1)-v(k)),k) for k in range(expected-5,expected+6))

def landmarks(original,fit,anchors):
    need(isinstance(anchors,list) and all(isinstance(a,list) and len(a)==3 and
         a[0] in ("x","y") and type(a[1]) is int and type(a[2]) is int for a in anchors),
         "specify demonstrably correct source landmarks")
    need(len(anchors)==len({tuple(a) for a in anchors}) and all(sum(a[0]==axis for a in anchors)>=4 for axis in ("x","y")),
         "uniform resizing needs at least four distinct reviewed landmarks per axis")
    result=[]
    for n in anchors:
        c,i=closest_edge(original,*n); d,j=closest_edge(fit,*n)
        need(min(c,d)>=40 and abs(i-j)<=4,"landmark drift or unclear registration")
        result.append([*n,c,i,d,j])
    return result

def u8_luma(p):
    return (21*p[0]+72*p[1]+7*p[2])//100

def p95(a):
    return sorted(a)[int(.95*(len(a)-1))]

def run(a):
    src=load_image(a.original)
    candidate=load_image(a.candidate)
    job=json_in(a.job)
    review=json_in(a.review)
    langs,items,protected=job_model(job,src.size)
    need(review.get("original_sha256")==filehash(a.original) and review.get("job_sha256")==filehash(a.job)
         and review.get("candidate_sha256")==filehash(a.candidate),"review hashes do not bind this original, candidate and job")
    mode=review.get("mode")
    registration=[]
    if mode=="full":
        native=candidate
        native_box=(0,0,*src.size)
        if candidate.size!=src.size:
            w,h=candidate.size;ww,hh=src.size
            need(review.get("uniform_resize_reviewed") is True and abs((w/h)/(ww/h)-1)<=.001,
                 "the candidate cannot be stretched to the original")
            native=candidate.resize(src.size,Image.Resampling.LANCZOS)
            registration=landmarks(src,native,review.get("landmarks",[]))
    elif mode=="reviewed_native_crop":
        need(review.get("native_alignment_independently_reviewed") is True,
             "crop placement must be reviewed against original geometry and actual model output")
        native=candidate
        native_box=box(review.get("native_box"),src.size)
        need(native.size==(native_box[2]-native_box[0],native_box[3]-native_box[1]),
             "cropped proposal cannot be stretched")
    else:
        raise CheckError("mode must name full model canvas or explicitly reviewed native crop")
    trim=review.get("labels")
    need(isinstance(trim,dict) and set(trim)=={q["id"] for q in items},"every target needs its own confirmed text bounds")
    result=src.copy()
    reports=[]
    for q in items:
        key=q["id"]; t=trim[key]; strip=q["cleanup"]
        need(t.get("no_scientific_graphic_in_cleanup_reviewed") is True,
             key+": original art in cleanup unresolved")
        x,y,r,b=strip
        L,T,R,B=box(t.get("old_ink_box"),src.size)
        fade=t.get("fade_px",3)
        need(type(fade) is int and 2<=fade<=8,"fade width must be 2–8 px")
        need(within((L-fade,T-fade,R+fade,B+fade),strip),key+": old ink too close to protected boundary")
        collar=(x-3,y-3,r+3,b+3)
        need(within(collar,native_box) and (r-x)*(b-y)<=1_000_000,key+": unreviewed or excessive cleanup extent")
        ol=src.load(); dest=result.load(); nxt=native.load()
        nx,ny=native_box[:2]
        def proposed(xx,yy):return nxt[xx-nx,yy-ny]
        differences=[]
        cutoff=t.get("dark_ink_ceiling")
        if cutoff is not None:
            need(type(cutoff) is int and 15<=cutoff<=210,"pick a documented dark ink guard")
        for yy in range(collar[1],collar[3]):
            for xx in range(collar[0],collar[2]):
                if L<=xx<R and T<=yy<B:continue
                # Calibration ring must be known not to contain old ink or art; drift there means the crop may not match.
                s=ol[xx,yy]; p=proposed(xx,yy)
                need(s[3]==p[3]==255,key+": translucent texture not supported")
                if cutoff is not None:
                    need(u8_luma(s)>=cutoff+12,key+": dark source marks outside approved old ink bounds")
                differences.append(max(abs(c-d) for c,d in zip(s[:3],p[:3])))
        need(len(differences)>=30 and p95(differences)<=12 and max(differences)<=28,
             key+": model crop differs from the original around the old text; do not paste an unmatched patch")
        before=after=0
        for yy in range(y,b):
            for xx in range(x,r):
                s=ol[xx,yy]; p=proposed(xx,yy)
                need(s[3]==p[3]==255,key+": translucent cleanup not supported")
                if cutoff is not None:
                    before+=u8_luma(s)<cutoff
                    after+=u8_luma(p)<cutoff
                m=min(fade,xx-x,r-1-xx,yy-y,b-1-yy)
                if m:dest[xx,yy]=tuple(((fade-m)*i+m*j+fade//2)//fade for i,j in zip(s,p))
        if cutoff is not None:
            need(before>=4 and after==0,key+": image-model crop still has old dark marks, or the reviewed thresholds do not describe this figure")
        reports.append({"id":key,"cleanup":q["cleanup"],"old_ink_box":[L,T,R,B],"fade_px":fade,
                        "perimeter_p95_rgb_max":p95(differences),"perimeter_max_rgb_max":max(differences),
                        "dark_n_before":before if cutoff is not None else None,
                        "dark_n_model":after if cutoff is not None else None})
    exterior=changed_pixels(src,result,ImageOps.invert(mask(src.size,[q["cleanup"] for q in items])))
    need(exterior==0,"cleanup changed pixels outside approved rectangles")
    if a.output.exists() or a.report.exists():raise CheckError("use new output and review report")
    with a.output.open("xb") as f:result.save(f,format="PNG")
    report={"schema":"g04-reviewed-cleanup-v1","status":"local_pixel_checks_passed","mode":mode,"case_id":job["case_id"],
        "original_sha256":filehash(a.original),"candidate_sha256":filehash(a.candidate),
        "job_sha256":filehash(a.job),"cleanup_sha256":filehash(a.output),
        "cleanup_rgba_sha256":sha(result.tobytes()),"native_box":native_box,"landmarks":registration,
        "outside_changed":exterior,"labels":reports,
        "scope":"Actual model call must come from run trace; review residual glyphs, texture contours and scientific meaning inside each mask. The pixels alone do not certify any model identity."}
    with a.report.open("x",encoding="utf-8") as f:json.dump(report,f,indent=2,ensure_ascii=False);f.write("\n")
    return report

def main():
    p=argparse.ArgumentParser(description=__doc__)
    for k in ("original","candidate","job","review","output","report"):p.add_argument("--"+k,type=Path,required=True)
    try:r=run(p.parse_args());print(json.dumps(r,ensure_ascii=True));return 0
    except (OSError,ValueError,KeyError,TypeError,IndexError,subprocess.SubprocessError) as exc:
        print(json.dumps({"status":"failed","detail":str(exc)},ensure_ascii=True));return 2

if __name__=="__main__":raise SystemExit(main())
