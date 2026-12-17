"""Expose physically identified PDF pages or regions for human/agent review without OCR claims."""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
import math
from pathlib import Path


def _fitz():
    try:
        import pymupdf as fitz
    except ImportError:
        import fitz
    return fitz


def _text(s):
    return " ".join(s.split())


def _label(x):
    return (isinstance(x,str) and 0<len(x)<=80 and x==x.strip() and x.isprintable()
            and "\ufffd" not in x)


def _rect(x):
    if (not isinstance(x,list) or len(x)!=4 or
            any(type(v) not in (int,float) or not math.isfinite(v) or not 0<=v<=1 for v in x)
            or x[2]-x[0]<.008 or x[3]-x[1]<.008):
        raise ValueError("use normalized [left,top,right,bottom] within the PDF page")
    return x


def validate(w):
    if "pdf_label" in w and not _label(w["pdf_label"]):
        raise ValueError("pdf_label must be a short literal metadata label")
    visual = w.get("visual")
    if "visual" in w and (not isinstance(visual,dict) or not visual
                          or set(visual)-{"scan_region","printed_page"}):
        raise ValueError("visual supports scan_region and/or printed_page")
    visual = visual or {}
    if "scan_region" in visual:
        _rect(visual["scan_region"])
    if "printed_page" in visual:
        p = visual["printed_page"]
        if not isinstance(p,dict) or set(p)!={"text","region"} or not _label(p["text"]):
            raise ValueError("printed_page needs literal text and precise region")
        _rect(p["region"])
    return visual


def _check_doc(doc,n):
    if not doc.is_pdf or doc.needs_pass or type(n) is not int or not 1<=n<=doc.page_count:
        raise ValueError("expected an existing physical page of the original unencrypted PDF")


def _trace(page):
    visible, hidden = [], []
    for run in page.get_texttrace():
        try:
            text = "".join(chr(c[0]) for c in run["chars"])
        except (TypeError,ValueError):
            continue
        if not text.strip():
            continue
        # Ignore-text PDF render mode / zero opacity are not visual evidence.
        dest = hidden if run.get("type")==3 or run.get("opacity",1)<.01 else visible
        dest.append(text)
    return _text(" ".join(visible)), any(any(c.isalnum() for c in q) for q in hidden)


def details(raw, n, *, label=False):
    """Optional metadata/layer check. Return no inferred page label or OCR transcript."""
    f = _fitz()
    with f.open(stream=raw,filetype="pdf") as doc:
        _check_doc(doc,n)
        p = doc[n-1]
        result = {"physical_page":n,"page_count":doc.page_count,"label":None,"same_labels":[]}
        if label:
            checked = doc.get_page_labels()
            if checked:
                result["label"] = p.get_label() or None
                if result["label"]:
                    result["same_labels"] = [i+1 for i in range(doc.page_count)
                                                if doc[i].get_label()==result["label"]]
        vis, has_hidden = _trace(p)
        result["visible_trace"] = vis
        result["hidden_text_observed"] = has_hidden
        return result


def _save(path, raw):
    if path.is_symlink():
        raise ValueError("existing evidence path is a symlink")
    if path.exists():
        if path.read_bytes()!=raw:
            raise ValueError("existing source evidence path differs")
    else:
        with path.open("xb") as f:
            f.write(raw)


def capture(raw, n, region, *, key, dest=None, expected_label=None):
    """Draw exactly the nominated region. A raster carries no confirmation of meaning."""
    out = {"physical_page":n,"kind":key,"region":_rect(region),
           "source_sha256":sha256(raw).hexdigest(),"decision":"manual_review"}
    if expected_label is not None:
        out["expected_printed_text"] = expected_label
    try:
        fitz = _fitz()
        with fitz.open(stream=raw,filetype="pdf") as doc:
            _check_doc(doc,n)
            p = doc[n-1]
            r = p.rect
            x0,y0,x1,y1=region
            clip=fitz.Rect(r.x0+x0*r.width,r.y0+y0*r.height,r.x0+x1*r.width,r.y0+y1*r.height)
            if clip.width<2 or clip.height<2:
                raise ValueError("declared proof region too small")
            out["box_pt"] = list(clip)
            if expected_label and p.rotation==0:
                # For orientation only. Visible printed text is checked on crop,
                # never promoted from a possibly incorrect/invisible OCR layer.
                text = _text(p.get_textbox(clip))
                out["text_layer_hint"] = ("exact" if text==expected_label else
                                          "different" if text else "no_text")
            if dest is not None:
                scale=min(2.5,1700/max(clip.width,clip.height))
                im=p.get_pixmap(clip=clip,matrix=fitz.Matrix(scale,scale),colorspace=fitz.csRGB,
                                alpha=False,annots=True)
                png=im.tobytes("png")
                digest=sha256(png).hexdigest()
                folder=Path(dest)
                if folder.is_symlink():
                    raise ValueError("use a real new evidence directory")
                folder.mkdir(exist_ok=True)
                name=f"source-{out['source_sha256'][:12]}-page-{n}-{key}-{digest[:12]}.png"
                _save(folder/name,png)
                out.update(image=name,image_sha256=digest,pixels=[im.width,im.height])
    except (ImportError,OSError,ValueError,TypeError,RuntimeError,AttributeError,OverflowError) as e:
        out["capture_unavailable"]=str(e)[:200]
    return out


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdf",type=Path)
    parser.add_argument("--physical-page", type=int,required=True)
    parser.add_argument("--region",nargs=4,type=float, default=[0,0,1,1])
    parser.add_argument("--out-dir",type=Path,required=True)
    parser.add_argument("--expected-sha256",required=True)
    a=parser.parse_args()
    try:
        with a.pdf.open("rb") as f:raw=f.read((96<<20)+1)
        if len(raw)>96<<20 or sha256(raw).hexdigest()!=a.expected_sha256:
            raise ValueError("original PDF bytes do not match the reviewed SHA-256 or exceed limit")
        result=capture(raw,a.physical_page,a.region,key="page",dest=a.out_dir)
        print(json.dumps(result,indent=2,ensure_ascii=False))
        return 2 if "capture_unavailable" in result else 0
    except (OSError,ValueError) as e:
        print(json.dumps({"decision":"fail","detail":str(e)},ensure_ascii=False))
        return 2


if __name__=="__main__":
    raise SystemExit(main())
