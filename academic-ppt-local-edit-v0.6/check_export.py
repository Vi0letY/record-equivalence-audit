"""Bounded post-export checks for the combined chart, captions and notes route.

Runs native audit again. Reads two supplied PDFs, never executes Office, never
saves edited PDFs. Requires a trusted local Office export for each actual PPTX.
"""
import argparse
import json
import re
from decimal import Decimal
from pathlib import Path

import combined_edit as edit
import chart_patch as chart

try:
    import pymupdf as pdf
except ImportError:
    pdf = None


def ensure(cond, reason):
    if not cond:
        raise ValueError(reason)


def evidence_on_page(document, rev, parts, which, canvas):
    p = document[rev.slide["page"]-1]
    plan = rev.chart_plan
    observed, notes = [], []
    slides,_ = chart.all_slides(parts)
    _, site = chart.find_target(slides, plan)
    native, _ = chart.target_value(parts,site,plan,which)
    value = plan[which]
    bounds = native["root"].findall("c:chart/c:plotArea/c:valAx/c:scaling",chart.NS)
    if len(bounds)!=1:
        notes.append("verify value-axis scaling")
    else:
        for side in ("min","max"):
            token = bounds[0].find("c:"+side,chart.NS)
            if token is not None:
                bound = Decimal(token.get("val"))
                ensure(bound.is_finite(),"Invalid native value-axis limit")
                if (side=="min" and Decimal(value)<bound) or (side=="max" and Decimal(value)>bound):
                    notes.append("corrected measurement is outside the native "+side+" axis limit "+str(bound))
        if bounds[0].find("c:logBase",chart.NS) is not None:
            notes.append("manual check of logarithmic axis")

    def frame(emu):
        x,y,w,h = emu
        W,H = canvas
        ensure(w>0 and h>0 and 0<=x<x+w<=W and 0<=y<y+h<=H,"Native object off canvas")
        return pdf.Rect(p.rect.width*x/W,p.rect.height*y/H,p.rect.width*(x+w)/W,p.rect.height*(y+h)/H)

    def text(chars):
        return "".join(c["c"] for c in chars)

    def box(chars):
        rect = pdf.Rect(chars[0]["bbox"])
        for c in chars[1:]:
            rect |= pdf.Rect(c["bbox"])
        return rect

    def inside(rect, region):
        return (region+(-1,-1,1,1)).contains(rect)

    def cx(rect):
        return (rect.x0+rect.x1)/2

    def lines(region):
        return [row for row in rows if inside(box(row),region)]

    def glyphs(tag,row):
        for c in row:
            if not c["c"].isspace():
                observed.append((tag,c["c"],pdf.Rect(c["bbox"])))

    rows=[]
    raw=p.get_text("rawdict",flags=pdf.TEXTFLAGS_RAWDICT & ~pdf.TEXT_PRESERVE_IMAGES)
    for block in raw["blocks"]:
        for line in block.get("lines",[]):
            chars = [c for span in line["spans"] for c in span["chars"]]
            if chars and line["dir"]==(1.0,0.0):
                rows.append(chars)
    ensure(len(rows)<2500,"Too many PDF lines for bounded check")

    # Bind a printed label to the correct category by x coordinate, not
    # merely a matching number somewhere in the chart or another caption.
    region=frame(site["frame_emu"])
    # Chart marks, labels and automatic ticks can all reflow inside the
    # independently authorized native chart frame when a value changes.
    allowed=[("chart-frame:"+site["shape_id"],region)]
    group=lines(region)
    categories=[r for r in group if text(r).strip()==plan["category"]]
    if len(categories)!=1:
        notes.append("missing or ambiguous single-line category in chart")
    else:
        glyphs("category",categories[0])
        labels=[r for r in group if text(r).strip()==value and
                abs(cx(box(r))-cx(box(categories[0])))<=min(4,region.width/max(1,len(native["cats"]))/6)]
        if len(labels)!=1:
            notes.append("missing or displaced exact chart label under category "+plan["category"])
        else:
            glyphs("chart-value",labels[0])

    unit=rev.unit
    exact_unit=re.compile(r"(?<![\w%/·])"+re.escape(unit)+r"(?![\w%/·])")
    matches=[(r,m) for r in group for m in exact_unit.finditer(text(r))]
    if not matches:
        notes.append("no chart unit in the rendered frame")
    for r,m in matches:
        glyphs("chart-unit",r[m.start():m.end()])

    root=chart.xml(parts[rev.slide["part"]])
    seen=set()
    for entry in rev.edits:
        if entry["part"]!="slide":
            continue
        sid=entry["shape_id"]
        tag="text:"+sid+":"+str(entry["paragraph"])
        shape=root.find("./p:cSld/p:spTree/p:sp/p:nvSpPr/p:cNvPr[@id='"+sid+"']/../..",chart.NS)
        xfrm=shape.find("./p:spPr/a:xfrm",chart.NS) if shape is not None else None
        if xfrm is None or any(key in xfrm.attrib for key in ("rot","flipH","flipV")):
            notes.append(tag+" lacks direct, non-rotated bounds")
            continue
        off,ext=chart.one(xfrm,"a:off"),chart.one(xfrm,"a:ext")
        r=frame([int(off.get(k)) for k in ("x","y")]+[int(ext.get(k)) for k in ("cx","cy")])
        expected=entry["before" if which=="old" else "after"]
        found=[row for row in lines(r) if text(row).strip()==expected.strip()]
        if len(found)!=1 or id(found[0]) in seen:
            notes.append(tag+" expected unique full line inside original text frame")
            continue
        seen.add(id(found[0]))
        glyphs(tag,found[0])
        # Only the exact rendered line is allowed to differ, not the entire
        # textbox, which could contain other independent assertions.
        ink = box(found[0]) & r
        ensure(not ink.is_empty,"Approved line does not intersect its native frame")
        allowed.append((tag,ink))

    # Counterfactual on this in-memory copy: erase text only, keeping all
    # fill/occlusion paths and images. A PDF string hidden behind a shape
    # produces *no* visible ink change even when text extraction succeeds.
    ensure(len(observed)<=750,"Too much text to check automatically")
    def cut(rect):
        return p.get_pixmap(matrix=pdf.Matrix(2,2),clip=rect,colorspace=pdf.csGRAY,alpha=False).samples
    def inset(r,k):
        return pdf.Rect(r.x0+r.width*k,r.y0+r.height*k,r.x1-r.width*k,r.y1-r.height*k)
    for _,_,r in observed:
        ensure(0<r.width<140 and 0<r.height<140 and p.rect.contains(r),"Ambiguous or clipped glyph geometry")
    before=[cut(inset(r,.05)) for _,_,r in observed]
    if observed:
        # Small marks fully inside the glyph avoid removing adjacent labels.
        for _,_,r in observed:
            p.add_redact_annot(inset(r,.4),fill=False,cross_out=False)
        p.apply_redactions(images=0,graphics=0,text=0)
    witnesses={}
    for (tag,letter,r),old in zip(observed,before):
        new=cut(inset(r,.05))
        ensure(len(old)==len(new),"Unstable clip geometry")
        diff=sum(abs(a-b)>=40 for a,b in zip(old,new))
        record=witnesses.setdefault(tag,{"glyphs":0,"inconclusive":[],"ink_pixel_deltas":0})
        record["glyphs"]+=1
        record["ink_pixel_deltas"]+=diff
        if diff<2:
            record["inconclusive"].append({"glyph":letter,"bbox_pt":[round(x,1) for x in r]})
    for tag,record in witnesses.items():
        if record["inconclusive"]:
            notes.append(tag+" rendered glyph(s) invisible or inconclusive")
    return {"flags":notes,"ink_checks":witnesses},allowed


def outside_scope(before, after, allowed, matrix):
    """Compare actual rendered RGB outside native/chart and matched-line masks.

    Inputs are taken before the glyph visibility experiment alters in-memory
    page copies. Use one-pixel padding for rasterization only.
    """
    ensure(before.irect==after.irect and before.n==after.n==3 and
           before.stride==after.stride==before.width*3,"Inconsistent RGB raster geometry")
    w,h=before.width,before.height
    rows=[[] for _ in range(h)]
    masks=[]
    for version,tag,rect in allowed:
        em=rect*matrix
        box=em.irect
        bounds=pdf.IRect(box.x0-1,box.y0-1,box.x1+1,box.y1+1)&before.irect
        ensure(not bounds.is_empty,"Approved region is outside the raster")
        x1,x2=bounds.x0-before.x,bounds.x1-before.x
        for y in range(bounds.y0-before.y,bounds.y1-before.y):
            rows[y].append((x1,x2))
        masks.append({"version":version,"region":tag,"bbox_pt":[round(k,2) for k in rect],
                      "bbox_px_xyxy":[x1,bounds.y0-before.y,x2,bounds.y1-before.y]})

    left,right=before.samples_mv,after.samples_mv
    protected=changed=0
    minx,miny,maxx,maxy=w,h,-1,-1
    for y,intervals in enumerate(rows):
        cursor=0
        # Enumerate complementary ranges without double-counting overlapping
        # before/after masks. Short-circuit whole unchanged RGB intervals.
        for x1,x2 in sorted(intervals)+[(w,w)]:
            lo,hi=cursor,x1
            cursor=max(cursor,x2)
            if lo>=hi:
                continue
            protected+=hi-lo
            start,end=(y*w+lo)*3,(y*w+hi)*3
            if left[start:end]==right[start:end]:
                continue
            for pos in range(start,end,3):
                if left[pos:pos+3]!=right[pos:pos+3]:
                    changed+=1
                    x=(pos-start)//3+lo
                    minx,maxx=min(minx,x),max(maxx,x)
                    miny,maxy=min(miny,y),max(maxy,y)
    ensure(protected>0,"No protected target-page pixels outside approved regions")
    return {"raster_size_px":[w,h],"scale_px_per_pt":matrix.a,
            "scope_padding_px":1,"allowed_regions":masks,"protected_pixels":protected,
            "changed_protected_pixels":changed,
            "changed_bbox_px_xyxy":[minx,miny,maxx+1,maxy+1] if changed else None}


def verify(args):
    ensure(pdf is not None,"Requires local PyMuPDF with text-only redaction; otherwise review manually")
    src=edit.bounded(args.original,35_000_000)
    parts=chart.zipbytes(src)
    rev=edit.reviewed(args,src,parts)
    final=edit.bounded(args.actual,35_000_000)
    native=edit.audit(rev,final)
    slides,canvas=chart.all_slides(parts)
    ensure(1<=len(slides)<=60,"Slide count outside bounded check")
    pages=[]; masks=[]; findings=[]
    approved=[]; target_rasters=None
    raster_scale=pdf.Matrix(1.25,1.25)
    before=edit.bounded(args.before_pdf,60_000_000)
    after=edit.bounded(args.after_pdf,60_000_000)
    with pdf.open(stream=before,filetype="pdf") as a, pdf.open(stream=after,filetype="pdf") as b:
        ensure(not a.needs_pass and not b.needs_pass and len(a)==len(b)==len(slides),"PDF page count or encryption")
        for i in range(len(a)):
            left,right=a[i],b[i]
            ensure(left.rect==right.rect and left.rotation==right.rotation==0 and
                   64<=left.rect.width<=2000 and 64<=left.rect.height<=2000 and
                   abs(left.rect.width-canvas[0]/12700)<1 and abs(left.rect.height-canvas[1]/12700)<1,
                   "PDF canvas/rotation mismatch at page "+str(i+1))
            p1,p2=[p.get_pixmap(matrix=raster_scale,colorspace=pdf.csRGB,alpha=False) for p in (left,right)]
            d1,d2=chart.sha(p1.samples),chart.sha(p2.samples)
            target=i+1==rev.slide["page"]
            if target:
                target_rasters=(p1,p2)
            pages.append({"page":i+1,"target":target,"before_rgb_sha256":d1,"after_rgb_sha256":d2})
            if (d1==d2)==target:
                findings.append("Check unexpected page difference or missing edit: "+str(i+1))
        for doc,data,which in [(a,parts,"old"),(b,chart.zipbytes(final),"new")]:
            check,allowed=evidence_on_page(doc,rev,data,which,canvas)
            masks.append({"version":which,**check})
            approved.extend((which,tag,rect) for tag,rect in allowed)
            findings.extend(which+": "+k for k in check["flags"])
        ensure(target_rasters is not None,"Missing target page raster")
        scope=outside_scope(*target_rasters,approved,raster_scale)
        if scope["changed_protected_pixels"]:
            findings.append("Target-page RGB changed outside authorized chart frame and approved lines: "
                            +str(scope["changed_protected_pixels"])+" pixel(s)")
    return {"status":"review" if findings else "bounded_export_checks_pass","flags":findings,
            "case_id":rev.case,"page":rev.slide["page"],"native_audit":native,
            "input_pdf_sha256":[chart.sha(before),chart.sha(after)],"page_rasters":pages,
            "before_after":masks,"target_page_outside_scope":scope,
            "limits":["Supply fresh trusted exports. PDF origins are not inferred from filenames or bytes.",
                      "Exact single-line labels and glyph ink witnesses are not OCR or a general legibility proof.",
                      "Pixels inside authorized regions are not compared by the scope check.",
                      "Manually inspect scientific meaning, whole slide, export origin and task-specific constraints."]}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("original",type=Path)
    for n in ("actual","before-pdf","after-pdf","case","task","scope","source-root"):
        p.add_argument("--"+n,type=Path,required=True)
    p.add_argument("--scope-sha256",required=True)
    try:
        review=verify(p.parse_args())
        print(json.dumps(review,ensure_ascii=True))
        return 0 if not review["flags"] else 3
    except Exception as e:
        print(json.dumps({"status":"blocked","detail":str(e)[:500]},ensure_ascii=True))
        return 2


if __name__=="__main__":
    raise SystemExit(main())
