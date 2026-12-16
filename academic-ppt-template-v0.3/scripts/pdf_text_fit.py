"""Check declared PDF text bounds and effective font sizes against a frozen sidecar.

Prototype gate for a scientific-slide work order, not a full visual audit.
"""
import argparse
from hashlib import sha256
import json
import math
from pathlib import Path
import sys
import unicodedata

TOL_PT = 2.0
FONT_TOL_PT = .1
SCOPE = ("Only text in the PDF blocks reached by unique declared anchors is checked. "
         "This does not prove complete slot coverage, visibility, renderer agreement, "
         "readability, lack of occlusion or the export's freshness.")


def short_read(path, cap):
    with path.open("rb") as file:
        raw = file.read(cap + 1)
    if len(raw) > cap:
        raise ValueError(f"{path.name}: file exceeds supported size")
    return raw


def normal(s):
    return " ".join(unicodedata.normalize("NFKC", s).split())


def object_without_duplicates(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise ValueError(f"duplicate sidecar key {key!r}")
        out[key] = value
    return out


def finite(value):
    return (type(value) in (float, int) and -1e9 <= value <= 1e9
            and math.isfinite(value))


def slots(raw):
    sidecar = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=object_without_duplicates)
    if (not isinstance(sidecar, dict) or set(sidecar) - {"case_id", "slots", "page_size_pt"}
        or not isinstance(sidecar.get("case_id"), str) or not normal(sidecar["case_id"])
        or not isinstance(sidecar.get("slots"), list) or not 1 <= len(sidecar["slots"]) <= 250):
        raise ValueError("sidecar needs case_id and 1–250 slots")
    page_size = sidecar.get("page_size_pt")
    if page_size is not None and (not isinstance(page_size, list) or len(page_size) != 2
                                  or not all(finite(v) and v > 0 for v in page_size)):
        raise ValueError("page_size_pt is an optional [width,height] in points")
    seen = set()
    for row in sidecar["slots"]:
        if not isinstance(row, dict) or set(row) != {"page", "slot", "box_pt", "min_pt", "anchors"}:
            raise ValueError("each slot needs page, slot, box_pt, min_pt, anchors")
        page, name, rect, minimum, phrases = (row[k] for k in
            ("page", "slot", "box_pt", "min_pt", "anchors"))
        if type(page) is not int or page < 1 or not isinstance(name, str) or not normal(name):
            raise ValueError("expected a 1-based page and named slot")
        if (page, name) in seen:
            raise ValueError(f"duplicate slot on page {page}: {name}")
        seen.add((page, name))
        if (not isinstance(rect, list) or len(rect) != 4 or not all(finite(v) for v in rect)
            or not 0 <= rect[0] < rect[2] or not 0 <= rect[1] < rect[3]):
            raise ValueError("box_pt must be [left,top,right,bottom] in PDF points")
        if not finite(minimum) or not 0 < minimum <= 200:
            raise ValueError("min_pt must be a positive point size")
        if (not isinstance(phrases, list) or not 1 <= len(phrases) <= 32
            or any(not isinstance(x, str) or not 1 <= len(normal(x)) <= 512 for x in phrases)
            or len({normal(x) for x in phrases}) != len(phrases)):
            raise ValueError("anchors must be 1–32 distinct, nonblank phrases")
    return sidecar


def text_page(page, flags):
    """Retain spans on their observed block; never join across unrelated PDF blocks."""
    blocks = {}
    for bi, block in enumerate(page.get_text("dict", flags=flags)["blocks"], 1):
        if block.get("type") != 0:
            continue
        chars, spans = [], []

        def append(s):
            for char in unicodedata.normalize("NFKC", s):
                if not char.isspace():
                    chars.append(char)
                elif chars and chars[-1] != " ":
                    chars.append(" ")

        for li, line in enumerate(block["lines"], 1):
            append(" ")
            for span in line["spans"]:
                txt = span["text"]
                append(txt)
                if normal(txt):
                    spans.append({"block": bi, "line": li, "text": txt, "bbox_pt": list(span["bbox"]),
                                  "font_pt": span["size"], "font": span["font"]})
        if spans:
            blocks[bi] = ("".join(chars).strip(), spans)
    return blocks


def search(blocks, phrase):
    needle = normal(phrase)
    hits = []
    for bi, (text, _) in blocks.items():
        at = text.find(needle)
        while at >= 0:
            hits.append(bi)
            # Two hits are already ambiguous. Include both block IDs even if identical.
            if len(hits) >= 2:
                return hits
            at = text.find(needle, at + 1)
    return hits


def fits(inner, outer, tol):
    x0, y0, x1, y1 = inner
    L, T, R, B = outer
    return x0 >= L - tol and y0 >= T - tol and x1 <= R + tol and y1 <= B + tol


def measure(pdf, sidecar, fitz):
    checked, issues, page_cache = [], [], {}
    flags = fitz.TEXTFLAGS_DICT & ~fitz.TEXT_PRESERVE_IMAGES
    with fitz.open(stream=pdf, filetype="pdf") as doc:
        if not doc.is_pdf or doc.needs_pass:
            raise ValueError("expected an unencrypted PDF")
        for row in sidecar["slots"]:
            n, name = row["page"], row["slot"]
            report = {"page": n, "slot": name, "box_pt": row["box_pt"],
                      "min_pt": row["min_pt"], "anchors": [], "spans": []}
            checked.append(report)
            before = len(issues)

            def issue(code, **detail):
                issues.append({"code": code, "page": n, "slot": name, **detail})

            if n > doc.page_count:
                issue("page_missing")
                report["status"] = "needs_review"
                continue
            page = doc[n - 1]
            frame = list(page.rect)
            if page.rotation:
                issue("unsupported_rotation", degrees=page.rotation)
            if (size := sidecar.get("page_size_pt")) and max(
                abs(page.rect.width - size[0]), abs(page.rect.height - size[1])) > TOL_PT:
                issue("page_size_mismatch", expected_pt=size, observed_pt=[page.rect.width, page.rect.height])
            if not fits(row["box_pt"], frame, TOL_PT):
                issue("slot_outside_page", page_bounds_pt=frame)
            if len(issues) != before:
                report["status"] = "needs_review"
                continue
            if n not in page_cache:
                page_cache[n] = text_page(page, flags)
            blocks = page_cache[n]
            touched = set()
            for phrase in row["anchors"]:
                found = search(blocks, phrase)
                report["anchors"].append({"text": phrase, "candidate_blocks": found})
                if not found:
                    issue("anchor_missing", anchor=phrase)
                elif len(found) != 1:
                    issue("anchor_ambiguous", anchor=phrase, candidate_blocks=found)
                else:
                    touched.update(found)
            report["checked_blocks"] = sorted(touched)
            for bi in sorted(touched):
                for obs in blocks[bi][1]:
                    report["spans"].append(obs)
                    box = obs["bbox_pt"]
                    if len(box) != 4 or not all(finite(v) for v in box) or not finite(obs["font_pt"]):
                        issue("invalid_span_geometry", span=obs)
                        continue
                    if obs["font_pt"] + FONT_TOL_PT < row["min_pt"]:
                        issue("text_below_minimum", span=obs)
                    if not fits(box, row["box_pt"], TOL_PT):
                        issue("text_outside_slot", span=obs)
            report["status"] = "checked" if len(issues) == before else "needs_review"
    return checked, issues


def run(pdf, binding):
    sidecar = slots(binding)
    report = {"case_id": sidecar["case_id"], "pdf_sha256": sha256(pdf).hexdigest(),
              "fit_contract_sha256": sha256(binding).hexdigest(), "scope": SCOPE,
              "bbox_tolerance_pt": TOL_PT, "font_tolerance_pt": FONT_TOL_PT}
    try:
        import pymupdf as fitz
    except ImportError:
        try:
            import fitz
        except ImportError:
            return report | {"status": "needs_review", "checks": [],
                             "issues": [{"code": "pymupdf_unavailable"}]}
    checked, issues = measure(pdf, sidecar, fitz)
    return report | {"status": "needs_review" if issues else "checks_passed",
                     "checks": checked, "issues": issues}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pdf", required=True, type=Path)
    parser.add_argument("--contract", required=True, type=Path)
    parser.add_argument("--report", type=Path, help="fresh JSON path; defaults to stdout")
    args = parser.parse_args(argv)
    try:
        report = run(short_read(args.pdf, 96 << 20), short_read(args.contract, 1 << 20))
        data = json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
        if args.report:
            with args.report.open("x", encoding="utf-8") as stream:
                stream.write(data)
        else:
            print(data, end="")
        return 0 if report["status"] == "checks_passed" else 2
    except (OSError, ValueError, RuntimeError, AttributeError) as exc:
        print(f"pdf_text_fit: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

