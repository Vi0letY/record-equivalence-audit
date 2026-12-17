"""Minimal, read-only OPC/PresentationML reader used by the adapter and the audit."""
from __future__ import annotations

import hashlib
import io
import json
import posixpath
import re
import stat
import struct
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path, PurePosixPath
from urllib.parse import unquote, urlsplit

P = "http://schemas.openxmlformats.org/presentationml/2006/main"
A = "http://schemas.openxmlformats.org/drawingml/2006/main"
R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
REL = "http://schemas.openxmlformats.org/package/2006/relationships"
CT = "http://schemas.openxmlformats.org/package/2006/content-types"
NS = {"p": P, "a": A, "r": R, "rel": REL, "ct": CT}
for prefix in ("p", "a", "r"):
    ET.register_namespace(prefix, NS[prefix])

LIMIT = 256 * 1024**2
LIMIT_XML = 16 * 1024**2


class GuardError(ValueError):
    pass


def tag(prefix, name):
    return "{" + NS[prefix] + "}" + name


def xml(data):
    if len(data) > LIMIT_XML or re.search(br"<!\s*(?:DOCTYPE|ENTITY)\b", data, re.I):
        raise GuardError("XML too large or has a DTD")
    return ET.fromstring(data)


def dump_xml(node):
    ns = node.tag.split("}", 1)[0].lstrip("{")
    if ns in {REL, CT}:
        ET.register_namespace("", ns)
    return ET.tostring(node, encoding="utf-8", xml_declaration=True)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def rel_name(owner):
    return posixpath.join(posixpath.dirname(owner), "_rels",
                          posixpath.basename(owner) + ".rels")


def target_part(owner, target):
    decoded = unquote(target)
    uri = urlsplit(decoded)
    if uri.scheme or uri.netloc or uri.query or uri.fragment or "\\" in decoded:
        raise GuardError("Unsupported or non-package relationship target")
    path = decoded[1:] if decoded.startswith("/") else posixpath.join(posixpath.dirname(owner), decoded)
    path = posixpath.normpath(path)
    if path in {"", ".", ".."} or path.startswith("../"):
        raise GuardError("Relationship escapes package")
    return path


def rel_xml(owner, items):
    root = ET.Element(tag("rel", "Relationships"))
    for rid, kind, part in items:
        rel_add(root, owner, rid, kind, part)
    return root


def rel_add(root, owner, rid, kind, part):
    ET.SubElement(root, tag("rel", "Relationship"), {
        "Id": rid, "Type": R + "/" + kind,
        "Target": posixpath.relpath(part, posixpath.dirname(owner) or "."),
    })


def registry(root, list_local, item_local):
    return root.findall(f"p:{list_local}/p:{item_local}", NS)


def shape_tree(root):
    tree = root.find("p:cSld/p:spTree", NS)
    if tree is None:
        raise GuardError("No slide shape tree")
    return tree


def named_shapes(root, kinds=None):
    tree = shape_tree(root)
    for shp in list(tree):
        kind = shp.tag.rsplit("}", 1)[-1]
        if kind not in (kinds or {"sp", "pic", "graphicFrame"}):
            continue
        prop = next((x for x in shp if x.find("p:cNvPr", NS) is not None), None)
        if prop is None:
            continue
        name = prop.find("p:cNvPr", NS).get("name", "")
        yield name, shp, prop


def placeholder(shape):
    return shape.find(".//p:ph", NS)


def ph_key(ph):
    idx = ph.get("idx", "0")
    return (str(int(idx)), ph.get("type", "obj"))


def own_rect(shape):
    tx = shape.find("p:spPr/a:xfrm", NS)
    if tx is None:
        return None
    off, ext = tx.find("a:off", NS), tx.find("a:ext", NS)
    if off is None or ext is None:
        return None
    return tuple(int(k) for k in (off.get("x"), off.get("y"), ext.get("cx"), ext.get("cy")))


def paragraphs(node):
    """Keep word order within a shape and don't use notes or master text as slide text."""
    return "\n".join("".join(t.text or "" for t in p.iter(tag("a", "t")))
                     for p in node.iter(tag("a", "p")))


def file_in(root, name):
    if not isinstance(name, str) or not name or "\\" in name:
        raise GuardError("Expected a POSIX relative file path")
    parts = PurePosixPath(name)
    if parts.is_absolute() or ".." in parts.parts or ":" in name:
        raise GuardError("Evidence path must stay under the source root")
    base = Path(root).resolve()
    resolved = (base / name).resolve()
    if not resolved.is_relative_to(base) or not resolved.is_file():
        raise GuardError(f"Missing or out-of-root source: {name}")
    if resolved.stat().st_size > LIMIT:
        raise GuardError(f"File too large: {name}")
    return resolved


def image_size(data):
    """Read pixel area for PNG and JPEG without importing an image package."""
    if data.startswith(b"\x89PNG\r\n\x1a\n") and len(data) >= 33 and data[12:16] == b"IHDR":
        w, h = struct.unpack(">II", data[16:24])
        if w and h:
            return w, h, "png", "image/png"
    if data.startswith(b"\xff\xd8"):
        pos = 2
        while pos < len(data) and data[pos] == 0xFF:
            while pos < len(data) and data[pos] == 0xFF:
                pos += 1
            if pos + 2 >= len(data):
                break
            marker = data[pos]
            pos += 1
            if marker in {0xDA, 0xD9}:
                break
            if marker in {0x01, *range(0xD0, 0xD8)}:
                continue
            n = int.from_bytes(data[pos:pos+2], "big")
            if n < 2 or pos + n > len(data):
                break
            if marker in {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB,
                          0xCD, 0xCE, 0xCF} and n >= 7:
                h, w = struct.unpack(">HH", data[pos+3:pos+7])
                if w and h:
                    return w, h, "jpeg", "image/jpeg"
            pos += n
    raise GuardError("Image dimensions unsupported; use PNG or JPEG with known pixel dimensions")


class Deck:
    def __init__(self, path):
        if isinstance(path, (str, Path)) and Path(path).stat().st_size > LIMIT:
            raise GuardError("Package too large")
        with zipfile.ZipFile(path) as z:
            infos = [i for i in z.infolist() if not i.is_dir()]
            if (len(infos) > 4000 or sum(i.file_size for i in infos) > LIMIT
                    or len({i.filename.lower() for i in infos}) != len(infos)):
                raise GuardError("Too many package members, oversized contents or duplicate part names")
            for i in infos:
                raw = i.filename
                pp = PurePosixPath(raw)
                if (not raw or pp.is_absolute() or ".." in pp.parts or "\\" in raw
                        or str(pp) != raw or ":" in raw or stat.S_ISLNK(i.external_attr >> 16)):
                    raise GuardError("Unexpected path or symlink in package")
                if "vbaproject" in raw.lower() or "vbadata" in raw.lower():
                    raise GuardError("Macro-enabled packages not supported")
            self.parts = {i.filename: z.read(i) for i in infos}
        self._xml_cache = {}
        self._rel_cache = {}
        self._design_cache = {}
        self.main = self.one("", "officeDocument")
        self.root = self.x(self.main)
        if self.root.tag != tag("p", "presentation"):
            raise GuardError("Expected unencrypted transitional PresentationML")
        self.masters = self.refs(self.main, "sldMasterIdLst", "sldMasterId", "slideMaster")
        if not self.masters:
            raise GuardError("No registered slide master")
        self.slides = self.refs(self.main, "sldIdLst", "sldId", "slide")
        size = self.root.find("p:sldSz", NS)
        self.size = (int(size.get("cx")), int(size.get("cy"))) if size is not None else None

    def x(self, part):
        if part not in self.parts:
            raise GuardError(f"Missing package part: {part}")
        if part not in self._xml_cache:
            self._xml_cache[part] = xml(self.parts[part])
        return self._xml_cache[part]

    def rels(self, owner):
        if owner not in self._rel_cache:
            self._rel_cache[owner] = {}
            part = rel_name(owner)
            if part in self.parts:
                for n in self.x(part).findall("rel:Relationship", NS):
                    rid = n.get("Id")
                    if not rid or rid in self._rel_cache[owner]:
                        raise GuardError(f"Missing or duplicate relationship ID: {owner}")
                    self._rel_cache[owner][rid] = n
        return self._rel_cache[owner]

    def target(self, owner, rid, kind=None):
        rel = self.rels(owner).get(rid)
        if rel is None or (kind and rel.get("Type") != R + "/" + kind):
            raise GuardError(f"Missing {kind or 'target'} for {rid} in {owner}")
        if rel.get("TargetMode", "Internal") != "Internal":
            raise GuardError(f"External relationship not followed: {owner}")
        part = target_part(owner, rel.get("Target", ""))
        if part not in self.parts:
            raise GuardError(f"Missing relationship target {part}")
        return part

    def one(self, owner, kind, optional=False):
        ids = [i for i, n in self.rels(owner).items() if n.get("Type") == R + "/" + kind]
        if not ids and optional:
            return None
        if len(ids) != 1:
            raise GuardError(f"Expected one {kind} relationship for {owner}, found {len(ids)}")
        return self.target(owner, ids[0], kind)

    def refs(self, owner, list_local, item_local, kind):
        result = [self.target(owner, n.get(tag("r", "id")), kind)
                  for n in registry(self.x(owner), list_local, item_local)]
        if len(set(result)) != len(result):
            raise GuardError(f"Multiple registrations of the same {kind}")
        return result

    def layout_chain(self, layout, master=None):
        bound = self.one(layout, "slideMaster")
        if ((master and master != bound) or bound not in self.masters or layout not in
                self.refs(bound, "sldLayoutIdLst", "sldLayoutId", "slideLayout")):
            raise GuardError("Layout does not belong to its registered master")
        theme = self.one(bound, "theme")
        if (self.x(layout).tag != tag("p", "sldLayout") or self.x(bound).tag != tag("p", "sldMaster")
                or self.x(theme).tag != tag("a", "theme")):
            raise GuardError("Template relationships reference incorrect part types")
        return layout, bound, theme

    def catalog(self):
        info = {}
        for master in self.masters:
            for name in self.refs(master, "sldLayoutIdLst", "sldLayoutId", "slideLayout"):
                if name in info:
                    raise GuardError("Layout registered under multiple masters")
                _, _, theme = self.layout_chain(name, master)
                root = self.x(name)
                info[name] = {
                    "name": root.find("p:cSld", NS).get("name", "") or root.get("matchingName", ""),
                    "type": root.get("type", "cust"), "part": name, "master": master, "theme": theme,
                    "placeholders": [{"name": label, "idx": ph_key(ph)[0], "type": ph_key(ph)[1]}
                                     for label, sp, _ in named_shapes(root, {"sp"})
                                     if (ph := placeholder(sp)) is not None],
                }
        return info

    def resolve_layout(self, requested, catalog):
        if requested in catalog:
            return requested
        found = [part for part, v in catalog.items() if v["name"] == requested]
        if len(found) != 1:
            raise GuardError(f"Layout {requested!r} must resolve uniquely; choose part from catalog")
        return found[0]

    def design_signature(self, part):
        """Canonical tree fingerprint; excludes master registry IDs, hashes linked design assets."""
        if part not in self._design_cache:
            def tree(n):
                if n.tag == tag("p", "sldLayoutIdLst"):
                    return None
                attr = {}
                for key, val in n.attrib.items():
                    if key.startswith("{" + R + "}"):
                        rel = self.rels(part).get(val)
                        if rel is None:
                            raise GuardError(f"Broken XML relationship in {part}")
                        if rel.get("TargetMode", "Internal") == "Internal":
                            val = sha(self.parts[self.target(part, val)])
                        else:
                            val = "external:" + rel.get("Target", "")
                    attr[key] = val
                level = [c for child in n if (c := tree(child)) is not None]
                return n.tag, attr, n.text if n.text and (n.text.strip() or n.tag == tag("a", "t")) else "", level
            self._design_cache[part] = sha(json.dumps(tree(self.x(part)), sort_keys=True,
                                                       ensure_ascii=False).encode())
        return self._design_cache[part]

    def signature_chain(self, chain):
        return tuple(self.design_signature(p) for p in chain)


def write_new_zip(destination, parts):
    with Path(destination).open("xb") as f, zipfile.ZipFile(f, "w", zipfile.ZIP_DEFLATED) as out:
        for name, data in sorted(parts.items()):
            info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            out.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED)

