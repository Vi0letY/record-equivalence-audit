"""Read actual slide text runs and native notes bodies, not whole-page XML text."""
from __future__ import annotations

import unicodedata

from pptx_opc import GuardError, NS, named_shapes, sha, tag


def meaningful(value):
    # A blank slot containing only spacing, field separators or zero-width controls is not filled.
    return isinstance(value, str) and any(not c.isspace() and unicodedata.category(c) not in
                                          {"Cf", "Cc", "Cs"} for c in value)


def flags(node, attr):
    if node is None:
        return False
    return node.get(attr, "0") not in {"false", "0"}


def editable(shape):
    """Return plain text without guessing the displayed value of a cached field."""
    if shape.tag != tag("p", "sp"):
        raise GuardError("Expected a native text shape, not a picture, group or graphic")
    meta = shape.find("p:nvSpPr/p:cNvPr", NS)
    if meta is None or flags(meta, "hidden"):
        raise GuardError("Text shape is hidden or missing shape identity")
    locks = shape.findall("p:nvSpPr/p:cNvSpPr/a:spLocks", NS)
    if any(flags(node, "noTextEdit") or flags(node, "noSelect") for node in locks):
        raise GuardError("Shape explicitly restricts selection or text editing")
    bodies = shape.findall("p:txBody", NS)
    if len(bodies) != 1:
        raise GuardError("Expected a unique direct text body")
    lines = []
    for para in bodies[0].findall("a:p", NS):
        chunks = []
        for c in para:
            if c.tag == tag("a", "r"):
                runs = c.findall("a:t", NS)
                if len(runs) != 1:
                    raise GuardError("Malformed editable text run")
                chunks.append(runs[0].text or "")
            elif c.tag == tag("a", "br"):
                chunks.append("\n")
            elif c.tag not in (tag("a", "pPr"), tag("a", "endParaRPr")):
                raise GuardError("Dynamic field or unsupported paragraph content: verify manually")
        lines.append("".join(chunks))
    value = "\n".join(lines)
    if not meaningful(value):
        raise GuardError("No nonblank editable text in the required body")
    return value


def notes_body(deck, slide):
    part = deck.one(slide, "notesSlide")
    root = deck.x(part)
    if root.tag != tag("p", "notes") or deck.one(part, "slide") != slide:
        raise GuardError("Speaker notes do not belong to this slide")
    choices = [s for _, s, _ in named_shapes(root, {"sp"})
               if s.find("p:nvSpPr/p:nvPr/p:ph[@type='body']", NS) is not None]
    if len(choices) != 1:
        raise GuardError(f"Expected one speaker-notes body, found {len(choices)}")
    return part, editable(choices[0])


def evidence(kind, slot, part, value):
    return {"kind": kind, "slot": slot, "part": part,
            "text_sha256": sha(value.encode("utf-8")), "characters": len(value)}
