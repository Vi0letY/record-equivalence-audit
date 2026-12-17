"""Bounded readability probe for a declared text span, not an accessibility certificate."""
from collections import Counter
from hashlib import sha256
import math

DPI = 144
MAX_PROBES = 128
MAX_PIXELS = 1_200_000
MAX_TOTAL_PIXELS = 16_000_000

# Relative luminance of sRGB pixels in the *actual* proof render.
def _channel(n):
    s = n / 255
    return s / 12.92 if s <= .04045 else ((s + .055) / 1.055) ** 2.4

_Y = tuple(map(_channel, range(256)))


def _luma(r, g, b):
    return .2126 * _Y[r] + .7152 * _Y[g] + .0722 * _Y[b]


def _ratio(a, b):
    return (max(a, b) + .05) / (min(a, b) + .05)


def _spans(page, flags):
    return [s for b in page.get_text("dict", flags=flags)["blocks"] if b.get("type") == 0
            for l in b["lines"] for s in l["spans"] if s["text"].strip()]


def _signature(s):
    return (s["text"], tuple(round(v, 2) for v in s["bbox"]))


def _render(page, box, fitz):
    return page.get_pixmap(clip=box, dpi=DPI, colorspace=fitz.csRGB, alpha=False, annots=True)


def _score(on, off, item):
    if (on.x, on.y, on.width, on.height, on.n) != (off.x, off.y, off.width, off.height, off.n) or on.n != 3:
        raise ValueError("probe raster geometry differs")
    a, b = on.samples, off.samples
    area = on.width * on.height
    if len(a) != 3*area or len(b) != 3*area or not area:
        raise ValueError("unexpected RGB raster")
    stats = dict(pixels=area, original_rgb_sha256=sha256(a).hexdigest(),
                 without_span_rgb_sha256=sha256(b).hexdigest())
    stats["changed_pixels"] = sum(a[i:i+3] != b[i:i+3] for i in range(0, len(a), 3))
    if not stats["changed_pixels"]:
        return dict(stats, decision="fail", signal="no_visible_ink")
    # Nonuniform background is inherently ambiguous: even a strong signal in one
    # part of a line cannot establish that the rest of the characters are readable.
    # Sample the *entire* ablated box. Do not infer a background from the font.
    channels = [b[j::3] for j in range(3)]
    spread = max(max(c)-min(c) for c in channels)
    stats["background_channel_range"] = spread
    if spread > 8:
        return dict(stats, decision="manual_review", signal="variable_background")
    # A conservative screen, not a normative WCAG ratio. Ignore near-flat noise
    # and use the 95th percentile of changed pixel ratios, not a single point.
    contrasts = []
    for i in range(0, len(a), 3):
        if a[i:i+3] != b[i:i+3]:
            contrasts.append(_ratio(_luma(*a[i:i+3]), _luma(*b[i:i+3])))
    contrasts.sort()
    core = contrasts[math.floor((len(contrasts)-1)*.95)]
    stats["p95_changed_pixel_ratio"] = round(core, 4)
    if core < 3 or stats["changed_pixels"] < max(6, area*.005):
        return dict(stats, decision="manual_review", signal="weak_or_sparse_ink")
    return dict(stats, decision="no_issue_seen", signal="strong_ink_on_near_uniform_background")


def probe(pdf, doc, fitz, wanted, flags):
    """Re-render real PDF clips with and without the isolated text in a memory-only copy.

    Returns one scoped status per requested anchor. Unknown isolation must never
    be called a pass. Annots/images/vector drawing are not stripped. Never output
    or use the modified PDF as a final deliverable.
    """
    results = [{"page": q["page"], "slot": q["slot"], "anchor": q["anchor"],
                "decision":"manual_review", "signal":"unresolved_span"} for q in wanted]
    if not wanted:
        return results
    by_page = {}
    for i, q in enumerate(wanted):
        if q.get("span") is not None:
            by_page.setdefault(q["page"], []).append(i)

    count = budget = 0
    open_kwargs = dict(stream=pdf,filetype="pdf")
    with fitz.open(**open_kwargs) as blank:
        for n, indexes in by_page.items():
            original, other = doc[n-1], blank[n-1]
            pack = {}
            try:
                spans = _spans(original, flags)
                all_signatures = Counter(map(_signature, spans))
                # Do not accidentally process pre-existing annotation actions/render layers.
                redaction_type = getattr(fitz, "PDF_ANNOT_REDACT", 12)
                if any(x.type[0] == redaction_type for x in (other.annots() or [])):
                    raise ValueError("pre-existing redaction annotation")
                for i in indexes:
                    q, result = wanted[i], results[i]
                    sp = q["span"]
                    box = fitz.Rect(sp["bbox_pt"])
                    result["bbox_pt"] = list(box)
                    expected = _signature({"text":sp["text"],"bbox":sp["bbox_pt"]})
                    if (box.is_empty or not all(math.isfinite(v) for v in box)
                            or not original.rect.contains(box) or not fitz.Rect(q["box"]).contains(box)
                            or box.width < 2 or box.height < 2 or all_signatures[expected] != 1):
                        result["signal"]="unresolved_geometry"
                        continue
                    # Reject potential co-removal of a different span. It might
                    # otherwise supply all the ink attributed to this anchor.
                    hit = [s for s in spans if fitz.Rect(s["bbox"]).intersects(box)]
                    if len(hit) != 1 or _signature(hit[0]) != expected:
                        result["signal"]="overlapping_or_merged_text"
                        continue
                    if expected not in pack:
                        pixels = (math.ceil(box.width * DPI / 72)+2)*(math.ceil(box.height*DPI/72)+2)
                        if pixels > MAX_PIXELS or count >= MAX_PROBES or budget+pixels > MAX_TOTAL_PIXELS:
                            result["signal"]="probe_budget"
                            continue
                        count += 1
                        budget += pixels
                        pack[expected] = (box,[])
                    pack[expected][1].append(i)
                if not pack:
                    continue
                for box, _ in pack.values():
                    other.add_redact_annot(box, fill=False, cross_out=False)
                # Named args on purpose. An older engine must not silently erase
                # overlapping images or vector content as a side effect.
                if not other.apply_redactions(images=0,graphics=0,text=0):
                    raise ValueError("could not isolate text")
                remains = Counter(map(_signature, _spans(other,flags)))
                if remains != all_signatures-Counter(pack.keys()):
                    raise ValueError("ablation changed other text or target did not isolate")
                for box, ids in pack.values():
                    obs = _score(_render(original,box,fitz), _render(other,box,fitz), results[ids[0]])
                    for i in ids:
                        results[i].update(obs)
            except (ValueError,TypeError,RuntimeError,AttributeError,OverflowError) as e:
                for i in indexes:
                    if results[i]["signal"] not in ("probe_budget","unresolved_geometry","overlapping_or_merged_text"):
                        results[i].update(decision="manual_review",signal="probe_unavailable",detail=str(e)[:200])
    return results
