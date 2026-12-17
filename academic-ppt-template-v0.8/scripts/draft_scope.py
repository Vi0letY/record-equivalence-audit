"""Inspect and compare a declared same-order, verbatim, plain-content source deck."""
from __future__ import annotations

import argparse
import io
import json
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

from pptx_opc import (Deck, GuardError, NS, file_in, image_size, named_shapes,
                      sha, shape_tree, tag)
from slide_content import editable, flags, meaningful, notes_body


def image_digest(deck, slide, shape):
    """Fingerprint original bytes only. Existing placement and PDF checks remain necessary."""
    if shape.tag != tag("p", "pic"):
        raise GuardError("Expected a picture")
    if shape.find("p:blipFill/a:tile", NS) is not None:
        raise GuardError("Tile fill requires a native review")
    for crop in shape.findall("p:blipFill/a:srcRect", NS):
        if any(int(v) for v in crop.attrib.values()):
            raise GuardError("Cropped image requires a native review")
    blips = shape.findall("p:blipFill/a:blip", NS)
    if (len(blips) != 1 or not blips[0].get(tag('r','embed')) or blips[0].get(tag('r','link'))
            or list(blips[0])):
        raise GuardError("Simple embedded picture required; review links, effects and extensions")
    part = deck.target(slide, blips[0].get(tag("r", "embed")), "image")
    raw = deck.parts[part]
    image_size(raw)
    return sha(raw)


def contents(deck, slide):
    """Never silently convert charts, grouped objects, hidden content or dynamic fields."""
    root = deck.x(slide)
    if root.tag != tag("p", "sld") or root.get("show") in {"false", "0"}:
        raise GuardError("Non-slide or hidden slide")
    if any(root.find(name, NS) is not None for name in ("p:timing", "p:transition", "p:cSld/p:bg")):
        raise GuardError("Animation, transition or custom background requires a native review")
    nodes = list(shape_tree(root))
    actual = [x for x in nodes if x.tag not in {tag("p","nvGrpSpPr"), tag("p","grpSpPr")}]
    shapes = list(named_shapes(root, {"sp", "pic"}))
    if not shapes or len(actual) != len(shapes):
        raise GuardError("Empty slide or unsupported object: retain originals in a native editor and verify")
    cells = {}
    for name, shape, meta in shapes:
        if not meaningful(name) or name in cells or flags(meta.find("p:cNvPr",NS), "hidden"):
            raise GuardError("Blank, duplicate or hidden shape name")
        if shape.tag == tag("p", "sp"):
            value = editable(shape)
            cells[name] = ("text", sha(value.encode("utf-8")))
        else:
            cells[name] = ("picture", image_digest(deck, slide, shape))
    notes = None
    if deck.one(slide, "notesSlide", optional=True):
        _, text = notes_body(deck,slide)
        notes = sha(text.encode("utf-8"))
    return cells, notes


def inspect(path):
    if path.stat().st_size > 256 * 1024**2:
        raise GuardError("Draft too large")
    raw = path.read_bytes()
    deck = Deck(io.BytesIO(raw))
    if not 1 <= len(deck.slides) <= 100:
        raise GuardError("Only 1 to 100 visible slides are supported")
    out = {"file":path.name,"sha256":sha(raw),"slides":[]}
    for n, part in enumerate(deck.slides, 1):
        try:
            cells, notes = contents(deck,part)
            out["slides"].append({"slide":n, "part":part,
                 "shapes":{k:{"kind":v[0],"sha256":v[1]} for k,v in cells.items()},
                 "notes_body_sha256":notes})
        except (ValueError, TypeError, KeyError, AttributeError, ET.ParseError) as e:
            raise GuardError(f"draft page {n}: {e}") from e
    return out


def prepare(contract, source_root, issue):
    if "draft" not in contract:
        if any("draft_names" in row for row in contract["slides"]):
            issue(None,"draft_contract","draft_names requires the original draft declaration")
            return {"status":"needs_review"}
        return None
    spec = contract["draft"]
    try:
        if (not isinstance(spec,dict) or set(spec)!={"file","sha256","mode"}
                or spec["mode"]!="same-order-verbatim"):
            raise GuardError("Declare the original file, sha256 and same-order-verbatim mode")
        data = inspect(file_in(source_root, spec["file"]))
        if data["sha256"] != spec["sha256"]:
            raise GuardError("Original PPTX digest differs from the reviewed source")
        if len(data["slides"]) != len(contract["slides"]):
            raise GuardError("Contract does not retain the complete original slide count")
        return {"status":"checked","file":spec["file"],"sha256":data["sha256"],
                "mode":spec["mode"],"slides":data["slides"]}
    except (ValueError, TypeError, KeyError, AttributeError, OSError, ET.ParseError,
            zipfile.BadZipFile, RuntimeError) as e:
        issue(None,"draft_source",e)
        return {"status":"needs_review"}


def compare(draft, n, row, deck, part, result, issue):
    """Compare final native objects to a separately hashed input, not to the build plan."""
    prior=draft["slides"][n-1]
    links=row.get("draft_names",{})
    try:
        if (not isinstance(links,dict) or not all(meaningful(x) and meaningful(y)
                                                  for x,y in links.items())
                or not set(links).issubset(prior["shapes"])):
            raise GuardError("draft_names must map known source names to new slot names")
        targets={links.get(k,k):(k,v) for k,v in prior["shapes"].items()}
        if len(targets)!=len(prior["shapes"]):
            raise GuardError("A source mapping collides with another target slot")
        actual, notes = contents(deck,part)
        records=[]
        result["draft_match"]={"source_slide":n,"source_part":prior["part"],
                               "objects":records, "notes_body_sha256":notes}
        for name,(src,exp) in targets.items():
            kind, value = actual.get(name,(None,None))
            same = (kind,value)==(exp["kind"],exp["sha256"])
            records.append({"source":src, "target":name, "kind":exp["kind"], "actual_sha256":value,
                            "source_sha256":exp["sha256"],"matched":same})
            if not same:
                issue(n,"draft_content",f"{src} -> {name}: missing, changed or wrong object type")
        for extra in sorted(set(actual)-set(targets)):
            issue(n,"draft_extra",f"Unmapped object: {extra}")
        if prior["notes_body_sha256"]!=notes:
            issue(n,"draft_notes","Original native speaker notes do not match on this slide")
        placed={f["slot"] for f in row.get("figures",[])}
        for name,(_,v) in targets.items():
            if v["kind"]=="picture" and name not in placed:
                issue(n,"draft_figure_scope",f"Declare a separate figure source and placement for {name}")
        return set(targets)
    except (ValueError, TypeError, KeyError, AttributeError, ET.ParseError) as e:
        issue(n,"draft_scope",e)
        return set()


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("draft",type=Path)
    try:
        print(json.dumps(inspect(p.parse_args().draft),ensure_ascii=False,indent=2))
    except (ValueError, TypeError, KeyError, AttributeError, OSError, ET.ParseError,
            zipfile.BadZipFile, RuntimeError) as exc:
        print(json.dumps({"status":"needs_review","detail":str(exc)},ensure_ascii=False))
        raise SystemExit(2)
