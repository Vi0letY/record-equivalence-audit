"""Input lock, local font resolution, line fitting and pixel primitives for G04."""
from __future__ import annotations

import functools
import hashlib
import math
import re
import subprocess
import unicodedata
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFont

ID = re.compile(r"[a-z][a-z0-9_-]{0,39}\Z")
HEX = re.compile(r"#[0-9A-Fa-f]{6}\Z")
STRICT_TEXT = re.compile(r"[\x00-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]")
Image.MAX_IMAGE_PIXELS = 32_000_000


class CheckError(ValueError):
    pass


def sha(value):
    return hashlib.sha256(value).hexdigest()


def load_image(source):
    with Image.open(source) as image:
        if (getattr(image, "n_frames", 1) != 1 or
                image.width * image.height > Image.MAX_IMAGE_PIXELS):
            raise CheckError("Only one raster image, with at most 32 million pixels, is supported")
        if image.getexif().get(274, 1) != 1:
            raise CheckError("Non-default EXIF orientation: normalize before fixing coordinate boxes")
        return image.convert("RGBA")


def text_clean(value):
    if (not isinstance(value, str) or not value or value != value.strip() or
            len(value) > 420 or STRICT_TEXT.search(value)):
        raise CheckError("Exact label must be a single visible line of at most 420 characters")
    return value


def box(value, size):
    if not isinstance(value, list) or len(value) != 4 or any(type(q) is not int for q in value):
        raise CheckError("A box is four integer pixel coordinates")
    l, t, r, b = value
    if not (0 <= l < r <= size[0] and 0 <= t < b <= size[1]):
        raise CheckError(f"Box {value} outside the original canvas")
    return tuple(value)


def clipped(a, b):
    return min(a[2], b[2]) > max(a[0], b[0]) and min(a[3], b[3]) > max(a[1], b[1])


def within(child, parent):
    return child[0] >= parent[0] and child[1] >= parent[1] and child[2] <= parent[2] and child[3] <= parent[3]


def job_model(job, size):
    """Exact two-language keys; a case generates only the explicitly desired version."""
    if not isinstance(job.get("case_id"), str) or not job["case_id"].strip():
        raise CheckError("case_id missing")
    langs = job.get("languages")
    if langs not in (["zh"], ["en"], ["zh", "en"], ["en", "zh"]):
        raise CheckError("Explicit languages must be [zh], [en], [zh,en] or [en,zh]")
    protected = [box(r, size) for r in job.get("protected", [])]
    labels = job.get("labels", [])
    if not 1 <= len(labels) <= 48:
        raise CheckError("Expected 1 to 48 labelled object regions")
    result = []
    ids = set()
    previous_boxes = []
    for raw in labels:
        ident = raw.get("id", "")
        if not isinstance(ident, str) or not ID.fullmatch(ident) or ident in ids:
            raise CheckError(f"Bad or duplicate label id {ident!r}")
        ids.add(ident)
        point = raw.get("object", "")
        if not isinstance(point, str) or not point.strip():
            raise CheckError(f"{ident}: affected object is unspecified")
        erase = box(raw["cleanup"], size)
        slot = box(raw["slot"], size)
        opt = raw.get("slots_by_language")
        use_disjoint = "slots_by_language" in raw
        if use_disjoint:
            if not isinstance(opt, dict) or set(opt) != set(langs):
                raise CheckError(f"{ident}: the approved regions must match exactly the requested languages")
            slots = {lang: box(opt[lang],size) for lang in langs}
            if any(not within(q,slot) for q in slots.values()):
                raise CheckError(f"{ident}: each approved region must remain in the same object slot")
            if len(langs)==2 and slots[langs[0]][3] > slots[langs[1]][1]:
                raise CheckError(f"{ident}: language regions must follow the approved top-to-bottom order")
        else:
            slots = dict.fromkeys(langs,slot)
        shapes = tuple(dict.fromkeys([erase,*slots.values()]))
        if any(clipped(q, z) for q in shapes for z in (*protected, *previous_boxes)):
            raise CheckError(f"{ident}: cleanup or text region intersects a protected region or another label")
        previous_boxes.extend(shapes)
        txt = {}
        exact = raw.get("text", {})
        for lang in langs:
            config = exact[lang]
            value = text_clean(config["exact"])
            font = text_clean(config["font"])
            if ":" in font or "," in font or "/" in font:
                raise CheckError(f"{ident}: font must name a single installed family")
            locks = config.get("locks", [])
            if not isinstance(locks, list) or any(not l or l not in value for l in locks):
                raise CheckError(f"{ident}: explicit lock not in approved text")
            txt[lang] = dict(exact=value, font=font, locks=locks)
        min_px = raw["min_px"]
        max_px = raw["max_px"]
        padded = raw.get("pad", 4)
        allowed = raw.get("max_lines_per_language", 2)
        color = raw.get("color", "#19324A")
        if (type(min_px) is not int or type(max_px) is not int or
                not 8 <= min_px <= max_px <= 96 or type(allowed) is not int or
                not 1 <= allowed <= 8 or type(padded) is not int or not 0 <= padded <= 60 or
                not HEX.fullmatch(color)):
            raise CheckError(f"{ident}: font size range, padding, maximum lines or color invalid")
        interiors={lang:tuple(v+(padded if i<2 else -padded) for i,v in enumerate(q))
                   for lang,q in slots.items()}
        if any(q[0]>=q[2] or q[1]>=q[3] for q in interiors.values()):
            raise CheckError(f"{ident}: no usable slot area after padding")
        offsets=raw.get("approved_offsets", [])
        if (not isinstance(offsets,list) or len(offsets)>8 or
                any(not isinstance(q,list) or len(q)!=2 or q==[0,0] or
                    any(type(v) is not int or abs(v)>dim for v,dim in zip(q,size)) for q in offsets)
                or len(set(map(tuple,offsets)))!=len(offsets)):
            raise CheckError(f"{ident}: expected up to eight distinct approved nonzero integer offsets [dx,dy]")
        result.append(dict(id=ident, object=point, cleanup=erase, slot=slot, slots=slots,
                           interiors=interiors, disjoint=use_disjoint, offsets=offsets,
                           text=txt, min_px=min_px, max_px=max_px, color=color, max_lines=allowed))
    return langs, result, protected


def mask(size, boxes):
    im = Image.new("L", size, 0)
    for spot in boxes:
        # PIL's box paste is half-open, as are the checked contract boxes.
        im.paste(255, spot)
    return im


def max_delta(a, b):
    diff = ImageChops.difference(a, b)
    bands = list(diff.split())
    while len(bands) > 1:
        bands[-2:] = [ImageChops.lighter(bands[-2], bands[-1])]
    return bands[0]


def changed_pixels(a, b, region=None):
    if a.size != b.size:
        raise CheckError("Pixel comparison on different canvas sizes")
    delta = max_delta(a, b)
    if region is not None:
        delta = ImageChops.multiply(delta, region)
    return sum(delta.histogram()[1:])


def font_command(args):
    return subprocess.run(args, capture_output=True, text=True, check=True, timeout=20).stdout.strip()


@functools.lru_cache(maxsize=30)
def family_record(family):
    """Check the resolved family, face index and glyph coverage; never accept a silent fallback."""
    data = font_command(["fc-match", "--format", "%{family}|%{file}|%{index}\n", family+":style=Regular"])
    if not data or len(data.splitlines()) != 1:
        raise CheckError(f"Font family {family!r} cannot be resolved uniquely")
    names, path, idx = data.split("|")
    if family.casefold() not in [x.strip().casefold() for x in names.split(",")] or not Path(path).is_file():
        raise CheckError(f"Requested font {family!r} missing (resolved {names!r})")
    index = int(idx or "0")
    charset = font_command(["fc-query", "-i", str(index), "--format", "%{charset}", path])
    ranges = []
    for part in charset.split():
        spans = part.split("-")
        ranges.append((int(spans[0], 16), int(spans[-1], 16)))
    if not ranges:
        raise CheckError(f"Font {family!r} has no detectable glyph catalogue")
    return path, index, tuple(ranges), sha(Path(path).read_bytes())


def verify_glyphs(family, value):
    p, i, ranges, digest = family_record(family)
    for c in set(value):
        if not any(a <= ord(c) <= b for a,b in ranges):
            raise CheckError(f"Font {family!r} has no glyph for {c} U+{ord(c):04X}")
    return digest


@functools.lru_cache(maxsize=120)
def font_face(family, px):
    path, index, _, _ = family_record(family)
    return ImageFont.truetype(path, px, index=index)


def char_is_han(c):
    o = ord(c)
    return 0x3400 <= o <= 0x9fff or 0x20000 <= o <= 0x323af


CLOSE = set("，。、；：！？）】》」』”’…·,.;:!?)]>%％")
OPEN = set("（【《「『“‘([{<")
ATOM = re.compile(r"(?:[−+\-≤≥±<>]\s*)?\d+(?:\.\d+)?(?:[eE][−+\-]?\d+)?\s*(?:°[CF]|[%％]|[a-zA-ZμµΩ][a-zA-ZμµΩ²³−·/^0-9-]*)")


def boundaries(value, locks):
    forbidden = set()
    for m in ATOM.finditer(value):
        forbidden.update(range(m.start()+1,m.end()))
    for piece in locks:
        offset = 0
        while (i := value.find(piece, offset)) >= 0:
            forbidden.update(range(i+1,i+len(piece)))
            offset = i+1
    result = [0]
    for i in range(1,len(value)):
        a,b = value[i-1],value[i]
        if i in forbidden or unicodedata.combining(b) or a in OPEN or b in CLOSE:
            continue
        if ((a == " " and b != " ") or
                (not b.isspace() and (char_is_han(a) or char_is_han(b) or a in CLOSE))):
            result.append(i)
    return [*result,len(value)]


def ink_bbox(font, value, x=0, base=0):
    a,b,c,d=font.getbbox(value,anchor="ls")
    return (x+a,base+b,x+c,base+d)


def wrap(value, locks, ft, max_width, line_cap):
    cuts = boundaries(value, locks)
    rows = []
    i = 0
    while i < len(cuts)-1:
        selected = None
        for j in range(i+1,len(cuts)):
            piece=value[cuts[i]:cuts[j]]
            left, _, right, _ = ink_bbox(ft,piece)
            width=max(ft.getlength(piece),right)-min(0,left)
            if width<=max_width:
                selected=j
            elif selected is not None:
                break
        if selected is None:
            return None
        piece=value[cuts[i]:cuts[selected]]
        if not piece.strip():
            return None
        rows.append((cuts[i],cuts[selected],piece))
        i=selected
        if len(rows)>line_cap:
            return None
    return rows


def choose_layout(item, langs):
    for lang in langs:
        c=item["text"][lang]
        verify_glyphs(c["font"],c["exact"])
    for px in range(item["max_px"],item["min_px"]-1,-1):
        res=[]
        cursor=item["interiors"][langs[0]][1]
        ok=True
        gap=max(2,round(px*.16))
        for lang in langs:
            inside=item["interiors"][lang]
            x0,y0,x1,y1=inside
            if item["disjoint"]:
                cursor=max(y0,cursor)
            c=item["text"][lang]
            ft=font_face(c["font"],px)
            rows=wrap(c["exact"],c["locks"],ft,x1-x0,item["max_lines"])
            if not rows:
                ok=False
                break
            # Advance according to real ink bounds; separate every bilingual row.
            for start,end,piece in rows:
                left,top,right,bottom=ink_bbox(ft,piece)
                x=x0-min(left,0)
                base=cursor-top
                rect=ink_bbox(ft,piece,x,base)
                if not within(rect,inside) or rect[2]<=rect[0] or rect[3]<=rect[1]:
                    ok=False
                    break
                res.append(dict(lang=lang,text=piece,start=start,end=end,font=c["font"],size=px,
                                x=x,base=base,box=rect,color=item["color"]))
                cursor=rect[3]+gap
            if not ok:
                break
            cursor+=gap
        if ok and res:
            return res
    raise CheckError(f"{item['id']}: locked text does not fit at the minimum size; enlarge the verified safe slot")


def paint(base, lines):
    bg=base.copy()
    im=Image.new("RGBA",base.size)
    draw=ImageDraw.Draw(im)
    for line in lines:
        f=font_face(line["font"],line["size"])
        draw.text((line["x"],line["base"]),line["text"],font=f,fill=line["color"],anchor="ls")
    return Image.alpha_composite(bg,im)

