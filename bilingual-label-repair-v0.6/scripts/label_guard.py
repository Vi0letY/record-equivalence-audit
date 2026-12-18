#!/usr/bin/env python3
"""G04 guard: build an editable, exact text overlay after bounded image-model cleanup."""
from __future__ import annotations

import argparse
import base64
import io
import json
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

from PIL import Image, ImageChops, ImageOps
from local_visibility import plan, problem, placement_matches
from label_core import (CheckError, boundaries, changed_pixels, font_face, ink_bbox,
                        job_model, load_image, mask, paint, sha, verify_glyphs, within)

SVG="http://www.w3.org/2000/svg"
XML="http://www.w3.org/XML/1998/namespace"
XLINK="http://www.w3.org/1999/xlink"
ET.register_namespace("",SVG)
ET.register_namespace("xlink",XLINK)
PX=lambda name:"{"+SVG+"}"+name


def json_in(path):
    raw=Path(path).read_bytes()
    if len(raw)>1000000:
        raise CheckError("Workorder JSON too large")
    return json.loads(raw.decode("utf-8"))


def write_json(path, value):
    with Path(path).open("x",encoding="utf-8") as f:
        json.dump(value,f,ensure_ascii=False,indent=2,sort_keys=True)
        f.write("\n")


def measure_outside(original, updated, allowed):
    return changed_pixels(original,updated,ImageOps.invert(allowed))


def target_boxes(items):
    return [q for i in items for q in (i["cleanup"],*i["slots"].values())]


def line_pixels(clean, final, rect):
    # Validated, disjoint ink boxes use half-open pixel coordinates.
    # Count AA changes too: a small glyph need not contain any solid ink.
    return changed_pixels(clean.crop(rect),final.crop(rect))


def png_bytes(im):
    dst=io.BytesIO()
    im.save(dst,format="PNG",compress_level=6)
    return dst.getvalue()



def check_cleanup_receipt(path, original, job_bytes, job, items):
    """Detect a stale reviewed-cleanup receipt, not a forged review or model claim."""
    r=json_in(path)
    checks=(
        r.get("schema")=="g04-reviewed-cleanup-v1",
        r.get("status")=="local_pixel_checks_passed",
        r.get("case_id")==job["case_id"],
        r.get("original_sha256")==sha(Path(original).read_bytes()),
        r.get("job_sha256")==sha(job_bytes),
        type(r.get("outside_changed")) is int and r["outside_changed"]==0,
        isinstance(r.get("labels"),list) and
        [(x.get("id"),x.get("cleanup")) for x in r["labels"]]==[(i["id"],list(i["cleanup"])) for i in items],
    )
    if not all(checks):
        raise CheckError("Reviewed cleanup report does not match this original, frozen job or regions; rerun guarded_cleanup")
    for k in ("cleanup_sha256","cleanup_rgba_sha256"):
        t=r.get(k)
        if not isinstance(t,str) or len(t)!=64 or any(c not in "0123456789abcdef" for c in t):
            raise CheckError("Reviewed cleanup report lacks the checked raster hashes")
    return r


def svg_bytes(bg, labels, plans):
    w,h=bg.size
    root=ET.Element(PX("svg"),{"width":str(w),"height":str(h),"viewBox":f"0 0 {w} {h}"})
    url="data:image/png;base64,"+base64.b64encode(png_bytes(bg)).decode("ascii")
    ET.SubElement(root,PX("image"),{"id":"clean-background","x":"0","y":"0","width":str(w),
                                   "height":str(h),"{"+XLINK+"}href":url})
    for label in labels:
        g=ET.SubElement(root,PX("g"),{"id":"label-"+label["id"],"data-label":label["id"]})
        for z in plans[label["id"]]:
            node=ET.SubElement(g,PX("text"),{
                "x":str(z["x"]),"y":str(z["base"]),"font-family":z["font"],"font-size":str(z["size"]),
                "fill":z["color"],"data-start":str(z["start"]),"data-end":str(z["end"]),
                "{"+XML+"}lang":z["lang"],"{"+XML+"}space":"preserve",
            })
            node.text=z["text"]
    return ET.tostring(root,encoding="utf-8",xml_declaration=True)


def masks(original_path, job, dest):
    orig=load_image(original_path)
    langs,items,protected=job_model(job,orig.size)
    if Path(dest).exists():
        raise CheckError("Mask target already exists")
    clean_mask=mask(orig.size,[item["cleanup"] for item in items])
    with Path(dest).open("xb") as f:
        clean_mask.save(f,format="PNG")
    return {"case_id":job["case_id"],"status":"mask_ready","size":orig.size,"languages":langs,
            "polarity":"white pixels may be edited for old-text cleanup; black must stay untouched",
            "boxes":{i["id"]:i["cleanup"] for i in items},"protected":protected}


def compose(original_path, cleaned_path, job, dest, cleanup_report=None, job_bytes=None):
    original, model_clean=load_image(original_path),load_image(cleaned_path)
    if original.size!=model_clean.size:
        raise CheckError("Cleanup candidate dimensions do not match; refuse resampling or registration guessing")
    langs,items,protected=job_model(job,original.size)
    erasable=mask(original.size,[item["cleanup"] for item in items])
    allowed=mask(original.size,target_boxes(items))
    permitted_background=Image.composite(model_clean,original,erasable)
    receipt=None
    if cleanup_report is not None:
        receipt=check_cleanup_receipt(cleanup_report,original_path,job_bytes,job,items)
        if sha(Path(cleaned_path).read_bytes())!=receipt["cleanup_sha256"] or sha(permitted_background.tobytes())!=receipt["cleanup_rgba_sha256"]:
            raise CheckError("Supplied cleanup differs from reviewed raster; do not compose or reuse a stale base")
    edit_plan={i["id"]:plan(i,langs,permitted_background) for i in items}
    painted_lines=[z for item in items for z in edit_plan[item["id"]]]
    result=paint(permitted_background,painted_lines)
    if measure_outside(original,result,allowed)!=0:
        raise CheckError("Internal guard: non-target pixels changed")
    for item in items:
        for z in edit_plan[item["id"]]:
            if not line_pixels(permitted_background,result,z["box"]):
                span=f"{z['lang']}[{z['start']}:{z['end']}]"
                raise CheckError(f"{item['id']}: {span} changes no pixels against the cleaned background")
            issue=problem(permitted_background,result,z)
            if issue:
                raise CheckError(f"{item['id']}: {issue[0]}: {issue[1]}")
    dest=Path(dest)
    dest.mkdir(exist_ok=False)
    png=png_bytes(result)
    svg=svg_bytes(permitted_background,items,edit_plan)
    (dest/"figure.png").write_bytes(png)
    (dest/"figure-editable.svg").write_bytes(svg)
    ledger={"case_id":job["case_id"],"status":"composed","languages":langs,"canvas":original.size,
            "origin_claim":"cleanup image supplied by caller; this script did not call a model",
            "original_sha256":sha(Path(original_path).read_bytes()),
            "cleanup_sha256":sha(Path(cleaned_path).read_bytes()),
            "final_png_sha256":sha(png),"editable_svg_sha256":sha(svg),
            "discarded_cleanup_pixels_outside_cleanup":measure_outside(original,model_clean,erasable),
            "final_pixels_changed_outside_cleanup_and_slots":0,
            "labels":[dict(id=i["id"],object=i["object"],cleanup=i["cleanup"],slot=i["slot"],
                approved={l:i["text"][l]["exact"] for l in langs},
                fonts={l:verify_glyphs(i["text"][l]["font"],i["text"][l]["exact"]) for l in langs},
                lines=edit_plan[i["id"]]) | ({"slots_by_language":i["slots"]} if i["disjoint"] else {}) for i in items]}
    if receipt is not None:
        ledger["cleanup_review"]={"status":"bound_to_reviewed_raster",
            "report_sha256":sha(Path(cleanup_report).read_bytes()),
            "decoded_raster_sha256":receipt["cleanup_rgba_sha256"]}
    write_json(dest/"label-ledger.json",ledger)
    return ledger


def unpack_svg(path,size):
    raw=Path(path).read_bytes()
    if len(raw)>80_000_000 or b"<!DOCTYPE" in raw.upper() or b"<!ENTITY" in raw.upper():
        raise CheckError("SVG too large or has a DTD/entity")
    root=ET.fromstring(raw)
    w,h=size
    if root.tag!=PX("svg") or root.attrib!={"width":str(w),"height":str(h),"viewBox":f"0 0 {w} {h}"}:
        raise CheckError("SVG root does not preserve the exact shared canvas")
    children=list(root)
    if not children or children[0].tag!=PX("image") or len(list(children[0])):
        raise CheckError("Editable source lacks its fixed, first background layer")
    image=dict(children[0].attrib)
    href=image.pop("{"+XLINK+"}href","")
    if (image!={"id":"clean-background","x":"0","y":"0","width":str(w),"height":str(h)} or
            not href.startswith("data:image/png;base64,")):
        raise CheckError("Background must be a local embedded PNG at native size")
    bg=load_image(io.BytesIO(base64.b64decode(href[len("data:image/png;base64,"):],validate=True)))
    if bg.size!=size:
        raise CheckError("Embedded background size differs from the source")
    groups={}
    for g in children[1:]:
        key=g.get("data-label")
        if g.tag!=PX("g") or not key or g.attrib!={"id":"label-"+key,"data-label":key} or key in groups:
            raise CheckError("SVG contains an extra, altered or duplicate label group")
        groups[key]=list(g)
    return bg,groups,raw


def audit(original_path, final_path, editable_path, job, cleanup_report=None, job_bytes=None):
    orig=load_image(original_path)
    rendered=load_image(final_path)
    langs,items,protected=job_model(job,orig.size)
    statuses=[]
    issues=[]
    def defect(label,code,why):
        issues.append(dict(label=label,code=code,detail=str(why)))
    if rendered.size!=orig.size:
        return {"case_id":job["case_id"],"status":"needs_review","issues":[
            dict(label=None,code="canvas_size",detail="final PNG dimensions differ")]}
    allowed=mask(orig.size,target_boxes(items))
    erasable=mask(orig.size,[i["cleanup"] for i in items])
    outside=measure_outside(orig,rendered,allowed)
    if outside:
        defect(None,"non_target_pixels",f"{outside} changed pixels outside the target regions")
    if protected:
        count=changed_pixels(orig,rendered,mask(orig.size,protected))
        if count:
            defect(None,"protected_pixels",f"{count} changed pixels within protected objects")
    try:
        bg,groups,raw=unpack_svg(editable_path,orig.size)
    except (CheckError,ValueError,ET.ParseError,OSError) as e:
        defect(None,"invalid_editable_source",e)
        return {"case_id":job["case_id"],"status":"needs_review","issues":issues}
    receipt_status="unbound_needs_separate_review"
    if cleanup_report is not None:
        receipt_status="review_mismatch"
        try:
            receipt=check_cleanup_receipt(cleanup_report,original_path,job_bytes,job,items)
            if sha(bg.tobytes())!=receipt["cleanup_rgba_sha256"]:
                raise CheckError("Embedded SVG base is not the approved cleaned raster")
            receipt_status="bound_to_reviewed_raster"
        except (ValueError, TypeError, AttributeError, OSError) as e:
            defect(None,"cleanup_review_mismatch",e)
    if measure_outside(orig,bg,erasable):
        defect(None,"background_pixels","editable background changes non-cleanup pixels")
    if set(groups)!={i["id"] for i in items}:
        defect(None,"label_set","editable SVG and approved label objects do not match")
    painted=[]
    attrnames={"x","y","font-family","font-size","fill","data-start","data-end",
               "{"+XML+"}lang","{"+XML+"}space"}
    have_bounds=True
    for item in items:
        ident=item["id"]
        records=[]
        nodes=groups.get(ident,[])
        ordered_langs=[]
        last_end={l:0 for l in langs}
        previous=[]
        for tag in nodes:
            try:
                if (tag.tag!=PX("text") or len(list(tag)) or set(tag.attrib)!=attrnames or
                        tag.get("{"+XML+"}space")!="preserve" or not tag.text):
                    raise CheckError("Must be visible, editable native SVG text; style, paths and masks not accepted")
                lang=tag.get("{"+XML+"}lang")
                if lang not in langs:
                    defect(ident,"language_version",f"unexpected language {lang!r}")
                    have_bounds=False
                    continue
                if not ordered_langs or ordered_langs[-1]!=lang:
                    ordered_langs.append(lang)
                c=item["text"][lang]
                i,j=(int(tag.get(k)) for k in ("data-start","data-end"))
                if (i!=last_end[lang] or i>=j or j>len(c["exact"]) or tag.text!=c["exact"][i:j]
                        or j not in boundaries(c["exact"],c["locks"])):
                    defect(ident,"exact_literal",f"{lang}: rendered text/spans differ from frozen source")
                last_end[lang]=j
                family,sz=tag.get("font-family"),int(tag.get("font-size"))
                if not item["min_px"]<=sz<=item["max_px"]:
                    defect(ident,"font_size",f"{sz}px outside {item['min_px']}–{item['max_px']}px")
                    if not 1<=sz<=120:
                        raise CheckError("Unusable fontsize")
                if family!=c["font"] or tag.get("fill")!=item["color"]:
                    defect(ident,"font_or_color","not the approved font family or color")
                    if family!=c["font"]:
                        raise CheckError("Unapproved font will not be rendered")
                verify_glyphs(family,tag.text)
                x,base=int(tag.get("x")),int(tag.get("y"))
                ft=font_face(family,sz)
                rect=ink_bbox(ft,tag.text,x,base)
                n_pixels=None
                if not within(rect,item["interiors"][lang]) or rect[0]>=rect[2] or rect[1]>=rect[3]:
                    defect(ident,"ink_bounds",f"actual font ink rectangle {rect} exceeds/empties its slot")
                    have_bounds=False
                else:
                    n_pixels=line_pixels(bg,rendered,rect)
                    if not n_pixels:
                        defect(ident,"invisible_line",f"{lang}[{i}:{j}] changes no pixels against the cleaned background")
                if any(not rect[1]>=old[3]+2 for old in previous):
                    defect(ident,"row_overlap","ordered label lines are overlapping or too close")
                previous.append(rect)
                records.append(dict(lang=lang,text=tag.text,start=i,end=j,font=family,size=sz,
                                    x=x,base=base,box=rect,color=tag.get("fill"),
                                    pixels_changed_from_clean=n_pixels))
                if n_pixels and tag.get("fill")==item["color"]:
                    issue=problem(bg,rendered,records[-1])
                    if issue:
                        defect(ident,*issue)
                painted.append(records[-1])
            except (ValueError,TypeError,KeyError,FileNotFoundError,subprocess.SubprocessError) as e:
                defect(ident,"unverifiable_text",e)
                have_bounds=False
        try:
            if not placement_matches(item,langs,bg,records):
                defect(ident,"placement","does not match the frozen layout or its first safe authorized offset")
        except (CheckError, OSError, subprocess.SubprocessError) as e:
            defect(ident,"placement",e)
        if ordered_langs!=langs:
            defect(ident,"language_version","missing/duplicated/reordered required language layer")
        for l in langs:
            parts=[r["text"] for r in records if r["lang"]==l]
            if "".join(parts)!=item["text"][l]["exact"] or len(parts)>item["max_lines"]:
                defect(ident,"coverage",f"{l}: text missing, altered or over its allowed number of lines")
        if not changed_pixels(bg,rendered,mask(orig.size,item["slots"].values())):
            defect(ident,"invisible_text","PNG has no visible text change from its cleaned base in this slot")
        statuses.append(dict(label=ident,object=item["object"],lines=records))
    if have_bounds and set(groups)=={i["id"] for i in items}:
        replay=paint(bg,painted)
        delta=changed_pixels(replay,rendered)
        if delta:
            defect(None,"svg_png_mismatch",f"{delta} pixels differ from replay of the editable layer")
    return {"case_id":job["case_id"],"status":"needs_review" if issues else "checks_passed",
            "coverage":statuses,"languages":langs,"pixels_changed_outside_allowed":outside,
            "input_sha256":sha(Path(original_path).read_bytes()),
            "final_png_sha256":sha(Path(final_path).read_bytes()),"editable_svg_sha256":sha(raw),
            "issues":issues,"cleanup_review":receipt_status,
            "scope":"literal text and checked geometry/pixels; independently review legibility and the cleanup inside the allowed mask"}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    sub=p.add_subparsers(dest="cmd",required=True)
    for command in ("mask","compose","audit"):
        s=sub.add_parser(command)
        s.add_argument("--original",required=True)
        s.add_argument("--job",required=True)
        s.add_argument("--output",required=True)
        if command!="mask":
            s.add_argument("--cleanup-report",type=Path,help="Fresh report from guarded_cleanup; mandatory for that workflow")
        if command=="compose":
            s.add_argument("--cleaned",required=True)
        if command=="audit":
            s.add_argument("--png",required=True)
            s.add_argument("--svg",required=True)
    a=p.parse_args()
    try:
        work=json_in(a.job)
        if a.cmd=="mask":
            report=masks(a.original,work,a.output)
        elif a.cmd=="compose":
            report=compose(a.original,a.cleaned,work,a.output,a.cleanup_report,Path(a.job).read_bytes())
        else:
            report=audit(a.original,a.png,a.svg,work,a.cleanup_report,Path(a.job).read_bytes())
            write_json(a.output,report)
        print(json.dumps(report,ensure_ascii=False,indent=2,sort_keys=True))
        return 2 if report["status"]=="needs_review" else 0
    except (ValueError,TypeError,AttributeError,KeyError,OSError,ET.ParseError,subprocess.SubprocessError) as e:
        print(json.dumps({"status":"failed","detail":str(e)},ensure_ascii=False),file=sys.stderr)
        return 1


if __name__=="__main__":
    raise SystemExit(main())

