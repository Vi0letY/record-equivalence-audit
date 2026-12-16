"""Populate a fresh PPTX from an explicit plan and the real design graph of a supplied template."""
from __future__ import annotations

import copy
import xml.etree.ElementTree as ET
from pathlib import Path

from pptx_opc import (NS, R, CT, Deck, GuardError, dump_xml, file_in, image_size, named_shapes,
                      own_rect, ph_key, placeholder, rel_name, rel_xml, sha, tag, write_new_zip)

CTYPE = "application/vnd.openxmlformats-officedocument.presentationml."
TYPES = {"sld": CTYPE + "slide+xml", "notes": CTYPE + "notesSlide+xml",
         "notesMaster": CTYPE + "notesMaster+xml", "main": CTYPE + "presentation.main+xml"}


def add(parent, pre, name, attrs=None):
    return ET.SubElement(parent, tag(pre, name), attrs or {})


def new_canvas(kind, name=None):
    root = ET.Element(tag("p", kind))
    cs = add(root, "p", "cSld", {"name": name} if name else None)
    st = add(cs, "p", "spTree")
    group = add(st, "p", "nvGrpSpPr")
    add(group, "p", "cNvPr", {"id": "1", "name": ""})
    add(group, "p", "cNvGrpSpPr")
    add(group, "p", "nvPr")
    add(st, "p", "grpSpPr")
    return root, st


def ph_slot(deck, layout, label):
    hits = [(shape, placeholder(shape)) for name, shape, _ in
            named_shapes(deck.x(layout), {"sp"}) if name == label and placeholder(shape) is not None]
    if len(hits) != 1:
        raise GuardError(f"Slot {label!r} not unique in {layout}")
    return hits[0]


def input_box(deck, layout, shape, ph):
    own = own_rect(shape)
    if own is not None:
        return own
    master = deck.one(layout, "slideMaster")
    read = [own_rect(x) for _, x, _ in named_shapes(deck.x(master), {"sp"})
            if placeholder(x) is not None and ph_key(placeholder(x)) == ph_key(ph)]
    if len(read) == 1 and read[0]:
        return read[0]
    raise GuardError("Cannot resolve the picture slot size from its layout/master; review required")


def add_text_slot(tree, sid, name, ph, value):
    if not isinstance(value, str):
        raise GuardError("Text placeholder value must be a string")
    shp = add(tree, "p", "sp")
    nv = add(shp, "p", "nvSpPr")
    add(nv, "p", "cNvPr", {"id": str(sid), "name": name})
    add(nv, "p", "cNvSpPr")
    add(nv, "p", "nvPr").append(copy.deepcopy(ph))
    add(shp, "p", "spPr")  # No independent placement/style overrides: inherit from layout.
    tx = add(shp, "p", "txBody")
    add(tx, "a", "bodyPr")
    add(tx, "a", "lstStyle")
    for line in value.split("\n"):
        para = add(tx, "a", "p")
        add(add(para, "a", "r"), "a", "t").text = line
    return shp


def set_rect(shape, box):
    x, y, w, h = box
    tx = add(shape, "a", "xfrm")
    add(tx, "a", "off", {"x": str(x), "y": str(y)})
    add(tx, "a", "ext", {"cx": str(w), "cy": str(h)})


def contain(iw, ih, box):
    x, y, w, h = box
    if w < 1 or h < 1:
        raise GuardError("Invalid picture slot box")
    if iw * h > ih * w:
        nh = max(1, w * ih // iw)
        return x, y + (h - nh) // 2, w, nh
    nw = max(1, h * iw // ih)
    return x + (w - nw) // 2, y, nw, h


def add_picture_slot(tree, sid, name, ph, rid, rect):
    pic = add(tree, "p", "pic")
    nv = add(pic, "p", "nvPicPr")
    add(nv, "p", "cNvPr", {"id": str(sid), "name": name})
    add(add(nv, "p", "cNvPicPr"), "a", "picLocks", {"noChangeAspect": "1"})
    add(nv, "p", "nvPr").append(copy.deepcopy(ph))
    fill = add(pic, "p", "blipFill")
    add(fill, "a", "blip", {tag("r", "embed"): rid})
    add(add(fill, "a", "stretch"), "a", "fillRect")
    sppr = add(pic, "p", "spPr")
    set_rect(sppr, rect)
    add(add(sppr, "a", "prstGeom", {"prst": "rect"}), "a", "avLst")


def clr_map(root, map_node=None):
    sub = add(root, "p", "clrMapOvr")
    if map_node is None:
        add(sub, "a", "masterClrMapping")
    else:
        sub.append(copy.deepcopy(map_node))


def design_subset(deck, roots):
    pending, copied = list(roots), {}
    allowed = {"slideMaster", "slideLayout", "theme", "themeOverride", "image"}
    while pending:
        src = pending.pop()
        if src in copied:
            continue
        copied[src] = deck.parts[src]
        for rid, rel in deck.rels(src).items():
            kind = rel.get("Type", "").removeprefix(R + "/")
            if kind not in allowed:
                raise GuardError(f"Template design relationship not supported: {kind} in {src}")
            pending.append(deck.target(src, rid, kind))
        if rel_name(src) in deck.parts:
            copied[rel_name(src)] = deck.parts[rel_name(src)]
    return copied


def types(deck, parts, special):
    source = deck.x("[Content_Types].xml")
    root = ET.Element(tag("ct", "Types"))
    defaults = {}
    for n in source.findall("ct:Default", NS):
        defaults[n.get("Extension").lower()] = n.get("ContentType")
    defaults.update({"png": "image/png", "jpeg": "image/jpeg",
                     "rels": "application/vnd.openxmlformats-package.relationships+xml"})
    for ext, ctype in sorted(defaults.items()):
        add(root, "ct", "Default", {"Extension": ext, "ContentType": ctype})
    existing = {n.get("PartName").lstrip("/"): n.get("ContentType") for
                n in source.findall("ct:Override", NS)}
    existing.update(special)
    for part, ctype in sorted(existing.items()):
        if part in parts:
            add(root, "ct", "Override", {"PartName": f"/{part}", "ContentType": ctype})
    return dump_xml(root)


def main_presentation(deck, n_notes, slides):
    root = ET.Element(tag("p", "presentation"))
    for k in ("rtl", "firstSlideNum", "showSpecialPlsOnTitleSld", "autoCompressPictures", "compatMode"):
        if k in deck.root.attrib:
            root.set(k, deck.root.get(k))
    lst = add(root, "p", "sldMasterIdLst")
    relationships = []
    for i, master in enumerate(deck.masters, 1):
        rid = f"rIdDesign{i}"
        add(lst, "p", "sldMasterId", {"id": str(2**31 + i - 1), tag("r", "id"): rid})
        relationships.append((rid, "slideMaster", master))
    if n_notes:
        lst = add(root, "p", "notesMasterIdLst")
        add(lst, "p", "notesMasterId", {tag("r", "id"): "rIdNotesDesign"})
        relationships.append(("rIdNotesDesign", "notesMaster", n_notes))
    lst = add(root, "p", "sldIdLst")
    for i, part in enumerate(slides, 1):
        rid = f"rIdContent{i}"
        add(lst, "p", "sldId", {"id": str(255 + i), tag("r", "id"): rid})
        relationships.append((rid, "slide", part))
    for local in ("sldSz", "notesSz", "defaultTextStyle"):
        node = deck.root.find("p:" + local, NS)
        if node is not None:
            root.append(copy.deepcopy(node))
        elif local == "notesSz":
            add(root, "p", local, {"cx": "6858000", "cy": "9144000"})
    return dump_xml(root), dump_xml(rel_xml(deck.main, relationships))


def adapt(template_path, plan, source_root, destination):
    template = Deck(template_path)
    if not template.size or min(template.size) <= 0:
        raise GuardError("Template slide size missing")
    catalog = template.catalog()
    plans = plan["slides"]
    if not isinstance(plans, list) or not 1 <= len(plans) <= 100:
        raise GuardError("Plan needs 1–100 slides in order")
    notes_needed = any(s.get("notes") for s in plans)
    existing_notes = template.refs(template.main, "notesMasterIdLst", "notesMasterId", "notesMaster")
    if len(existing_notes) > 1:
        raise GuardError("Multiple notes masters not supported")
    notes_part = (existing_notes[0] if existing_notes else
                  "ppt/notesMasters/guard-notesMaster.xml") if notes_needed else None
    roots = template.masters + (existing_notes if notes_needed else [])
    parts = design_subset(template, roots)
    special = {template.main: TYPES["main"]}
    default_notes_ph = ET.Element(tag("p", "ph"), {"type": "body", "idx": "1"})
    if notes_part and not existing_notes:
        notes_master, tree = new_canvas("notesMaster", "Editable speaker notes")
        shape = add_text_slot(tree, 2, "Speaker Notes", default_notes_ph, "")
        set_rect(shape.find("p:spPr", NS), (700000, 1200000, 5300000, 6200000))
        mapping = {k: k for k in ("accent1", "accent2", "accent3", "accent4", "accent5", "accent6",
                                  "hlink", "folHlink")}
        mapping.update(bg1="lt1", tx1="dk1", bg2="lt2", tx2="dk2")
        add(notes_master, "p", "clrMap", mapping)
        parts[notes_part] = dump_xml(notes_master)
        parts[rel_name(notes_part)] = dump_xml(rel_xml(
            notes_part, [("rIdTheme", "theme", template.one(template.masters[0], "theme"))]))
        special[notes_part] = TYPES["notesMaster"]
    elif notes_part:
        available = [placeholder(s) for _, s, _ in named_shapes(template.x(notes_part), {"sp"})
                     if placeholder(s) is not None and placeholder(s).get("type") == "body"]
        if len(available) != 1:
            raise GuardError("Existing notes master does not have a unique notes body")
        default_notes_ph = available[0]

    slides = []
    for i, row in enumerate(plans, 1):
        layout = template.resolve_layout(row["layout"], catalog)
        root, tree = new_canvas("sld")
        clr_map(root)
        slide_part = f"ppt/slides/guard-slide-{i}.xml"
        slide_rels = [("rIdLayout", "slideLayout", layout)]
        text_slots, pictures = row.get("text", {}), row.get("figures", {})
        if not text_slots or not isinstance(text_slots, dict) or not isinstance(pictures, dict):
            raise GuardError(f"Slide {i} needs at least one named editable text slot")
        if set(text_slots) & set(pictures):
            raise GuardError(f"Slide {i} reuses a placeholder")
        unused_ph, sid = set(), 2
        for slot, value in text_slots.items():
            _, ph = ph_slot(template, layout, slot)
            if ph.get("type") in {"pic", "chart", "tbl", "clipArt", "media", "dgm"}:
                raise GuardError(f"Slide {i} slot {slot!r} is not a text slot")
            if ph_key(ph) in unused_ph:
                raise GuardError(f"Slide {i} has ambiguous template slot inheritance")
            unused_ph.add(ph_key(ph))
            add_text_slot(tree, sid, slot, ph, value)
            sid += 1
        for slot, path in pictures.items():
            template_shape, ph = ph_slot(template, layout, slot)
            if ph.get("type", "obj") not in {"pic", "obj"} or ph_key(ph) in unused_ph:
                raise GuardError(f"Slide {i} slot {slot!r} is not a distinct picture or content slot")
            unused_ph.add(ph_key(ph))
            raw = file_in(source_root, path).read_bytes()
            iw, ih, ext, _ = image_size(raw)
            part = f"ppt/media/guard-{sha(raw)}.{ext}"
            parts[part] = raw
            rid = f"rIdFigure{sid}"
            box = contain(iw, ih, input_box(template, layout, template_shape, ph))
            if min(box[:2]) < 0 or box[0]+box[2] > template.size[0]+8 or box[1]+box[3] > template.size[1]+8:
                raise GuardError(f"Slide {i} picture slot is outside slide")
            add_picture_slot(tree, sid, slot, ph, rid, box)
            slide_rels.append((rid, "image", part))
            sid += 1
        if row.get("notes"):
            notes_slide, notes_tree = new_canvas("notes")
            add_text_slot(notes_tree, 2, "Speaker Notes", default_notes_ph, row["notes"])
            clr_map(notes_slide)
            note = f"ppt/notesSlides/guard-notes-{i}.xml"
            parts[note] = dump_xml(notes_slide)
            parts[rel_name(note)] = dump_xml(rel_xml(
                note, [("rIdNotesMaster", "notesMaster", notes_part), ("rIdSlide", "slide", slide_part)]))
            special[note] = TYPES["notes"]
            slide_rels.append(("rIdNotes", "notesSlide", note))
        parts[slide_part] = dump_xml(root)
        parts[rel_name(slide_part)] = dump_xml(rel_xml(slide_part, slide_rels))
        special[slide_part] = TYPES["sld"]
        slides.append(slide_part)
    parts[template.main], parts[rel_name(template.main)] = main_presentation(template, notes_part, slides)
    parts[rel_name("")] = dump_xml(rel_xml("", [("rIdPresentation", "officeDocument", template.main)]))
    parts["[Content_Types].xml"] = types(template, parts, special)
    write_new_zip(destination, parts)
    result = Deck(destination)
    if len(result.slides) != len(slides):
        raise GuardError("Output did not preserve requested slide count")
    for slide, row in zip(result.slides, plans):
        intended = template.layout_chain(template.resolve_layout(row["layout"], catalog))
        chosen = result.layout_chain(result.one(slide, "slideLayout"))
        if result.signature_chain(chosen) != template.signature_chain(intended):
            raise GuardError("Read-back template chain changed")
    return {"status": "adapted", "slide_count": len(slides), "output": str(Path(destination)),
            "next": "Run independent audit, real render and visual inspection"}

