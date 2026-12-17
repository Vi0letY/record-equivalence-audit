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
import pdf_ink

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


def validate_policy(policy):
    """Only use face names from the independently reviewed sidecar."""
    def label(v, cap=256):
        return (isinstance(v, str) and 1 <= len(v) <= cap and v.strip() == v
                and v.isprintable() and "\ufffd" not in v)

    def face(v):
        return label(v) and "*" not in v and "?" not in v

    required = {"requested_family", "primary_pdf_faces", "basis"}
    if (not isinstance(policy, dict) or not required <= set(policy) <= required | {"approved_substitutions"}
            or not label(policy["requested_family"]) or not label(policy["basis"], 1024)):
        raise ValueError("font_policy needs a requested_family, primary_pdf_faces and independent basis")
    main = policy["primary_pdf_faces"]
    alts = policy.get("approved_substitutions", [])
    if (not isinstance(main, list) or not 1 <= len(main) <= 32 or not all(map(face, main))
            or len(set(main)) != len(main) or not isinstance(alts, list) or len(alts) > 32):
        raise ValueError("use nonempty distinct literal PDF faces and an optional list of approvals")
    seen = set(main)
    for alt in alts:
        if (not isinstance(alt, dict) or set(alt) != {"pdf_face", "approval"}
                or not face(alt["pdf_face"]) or not label(alt["approval"], 1024)
                or alt["pdf_face"] in seen):
            raise ValueError("every substitute must be distinct with its own documented approval")
        seen.add(alt["pdf_face"])


def slots(raw):
    sidecar = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=object_without_duplicates)
    if (not isinstance(sidecar, dict) or set(sidecar) - {"case_id", "slots", "page_size_pt", "ink_check"}
        or not isinstance(sidecar.get("case_id"), str) or not normal(sidecar["case_id"])
        or not isinstance(sidecar.get("slots"), list) or not 1 <= len(sidecar["slots"]) <= 250):
        raise ValueError("sidecar needs case_id and 1–250 slots")
    if type(sidecar.get("ink_check", False)) is not bool:
        raise ValueError("ink_check must be boolean")
    page_size = sidecar.get("page_size_pt")
    if page_size is not None and (not isinstance(page_size, list) or len(page_size) != 2
                                  or not all(finite(v) and v > 0 for v in page_size)):
        raise ValueError("page_size_pt is an optional [width,height] in points")
    seen = set()
    for row in sidecar["slots"]:
        if not isinstance(row, dict) or set(row) - {"font_policy"} != {"page", "slot", "box_pt", "min_pt", "anchors"}:
            raise ValueError("each slot needs page, slot, box_pt, min_pt, anchors")
        page, name, rect, minimum, phrases = (row[k] for k in
            ("page", "slot", "box_pt", "min_pt", "anchors"))
        if "font_policy" in row:
            validate_policy(row["font_policy"])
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
        chars, spans, ranges = [], [], []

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
                lo = len(chars)
                append(txt)
                if normal(txt):
                    ranges.append((lo, len(chars)))
                    spans.append({"block": bi, "line": li, "text": txt, "bbox_pt": list(span["bbox"]),
                                  "font_pt": span["size"], "font": span.get("font")})
        if spans:
            blocks[bi] = ("".join(chars).strip(), spans, ranges)
    return blocks


def search(blocks, phrase):
    needle = normal(phrase)
    hits = []
    for bi, (text, _, _) in blocks.items():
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


def assess_faces(report, blocks, policy, issue):
    """Only inspect spans intersecting an anchor, never silently allow a page-wide face."""
    approvals = {x["pdf_face"]: x["approval"] for x in policy.get("approved_substitutions", [])}
    audit = report["font_audit"]
    matched = {}
    complete = True
    for anchor in report["anchors"]:
        found = anchor["candidate_blocks"]
        if len(found) != 1:
            complete = False  # Missing/ambiguous anchor already reported.
            continue
        bi = found[0]
        text, spans, ranges = blocks[bi]
        needle = normal(anchor["text"])
        start = text.index(needle)
        end = start + len(needle)
        linked = [j for j, (lo, hi) in enumerate(ranges)
                  if lo < end and hi > start and text[max(lo, start):min(hi, end)].strip()]
        if not linked:
            issue("font_evidence_missing", block=bi, anchor=anchor["text"])
            complete = False
        for j in linked:
            matched.setdefault((bi, j), []).append(anchor["text"])
    for (bi, j), keys in sorted(matched.items()):
        span = blocks[bi][1][j]
        face = span["font"]
        item = {"block": bi, "line": span["line"], "span": j + 1, "anchors": keys, "pdf_face": face}
        if not isinstance(face, str) or not normal(face):
            item["decision"] = "missing"
            issue("font_evidence_missing", block=bi, line=span["line"])
            complete = False
        elif face in policy["primary_pdf_faces"]:
            item["decision"] = "primary"
        elif face in approvals:
            item.update(decision="approved_substitute", approval=approvals[face])
        else:
            item["decision"] = "unapproved"
            issue("unapproved_pdf_face", requested_family=policy["requested_family"], **item)
            complete = False
        audit["decisions"].append(item)
    audit["status"] = "checked" if matched and complete else "needs_review"


def measure(pdf, sidecar, fitz):
    checked, issues, page_cache = [], [], {}
    probes, destinations = [], []
    want_ink = sidecar.get("ink_check", False)
    flags = fitz.TEXTFLAGS_DICT & ~fitz.TEXT_PRESERVE_IMAGES
    with fitz.open(stream=pdf, filetype="pdf") as doc:
        if not doc.is_pdf or doc.needs_pass:
            raise ValueError("expected an unencrypted PDF")
        for row in sidecar["slots"]:
            n, name = row["page"], row["slot"]
            report = {"page": n, "slot": name, "box_pt": row["box_pt"],
                      "min_pt": row["min_pt"], "anchors": [], "spans": []}
            if "font_policy" in row:
                report["font_audit"] = {"policy": row["font_policy"], "decisions": [], "status": "not_run"}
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
                    if want_ink:
                        # Don't infer visibility for a partial run from other
                        # characters in that run. Unresolved goes to review.
                        sp = [v for v in blocks[found[0]][1] if normal(v["text"]) == normal(phrase)]
                        probes.append({"page":n,"slot":name,"anchor":phrase,
                            "span":sp[0] if len(sp)==1 and any(c.isalnum() for c in phrase) else None,
                            "box":row["box_pt"]})
                        destinations.append(report)
            if "font_policy" in row:
                assess_faces(report, blocks, row["font_policy"], issue)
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
        if want_ink:
            for check, destination in zip(pdf_ink.probe(pdf, doc, fitz, probes, flags), destinations):
                destination.setdefault("ink_audit", []).append(check)
                if check["decision"] != "no_issue_seen":
                    destination["status"] = "needs_review"
                    issues.append({"code":"render_text_ink", **check,
                                   "action":"Inspect the actual rendered page, then fix or record the listed limit."})
    return checked, issues


def run(pdf, binding):
    sidecar = slots(binding)
    report = {"case_id": sidecar["case_id"], "pdf_sha256": sha256(pdf).hexdigest(),
              "fit_contract_sha256": sha256(binding).hexdigest(), "scope": SCOPE,
              "bbox_tolerance_pt": TOL_PT, "font_tolerance_pt": FONT_TOL_PT}
    if sidecar.get("ink_check"):
        report["ink_scope"] = ("Four observations: no visible ink, weak or sparse ink, varying background, "
            "or a strong signal from a declared complete span. Only anchors are screened, "
            "not all glyphs, viewers, figures or overlays.")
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


def check_record(path, expected):
    """A checked PDF is not a substitute for recording the corresponding decisions."""
    if path.is_symlink() or not path.is_file():
        return [{"code": "typography_record_missing"}]
    try:
        actual = json.loads(short_read(path, 64 << 20).decode("utf-8-sig"),
                            object_pairs_hook=object_without_duplicates)
        def canonical(obj):
            return json.dumps(obj, allow_nan=False, sort_keys=True)
        if canonical(actual) != canonical(expected):
            return [{"code": "typography_record_mismatch"}]
    except (OSError, ValueError, RecursionError):
        return [{"code": "typography_record_unreadable"}]
    return []


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pdf", required=True, type=Path)
    parser.add_argument("--contract", required=True, type=Path)
    dest = parser.add_mutually_exclusive_group()
    dest.add_argument("--report", type=Path, help="fresh JSON path; defaults to stdout")
    dest.add_argument("--verify-report", type=Path, help="verify an existing record against original sidecar and PDF")
    args = parser.parse_args(argv)
    try:
        report = run(short_read(args.pdf, 96 << 20), short_read(args.contract, 1 << 20))
        if args.verify_report:
            problems = check_record(args.verify_report, report)
            report = {"status": "needs_review" if problems else report["status"],
                      "record_matches": not problems, "pdf_sha256": report["pdf_sha256"],
                      "fit_contract_sha256": report["fit_contract_sha256"], "issues": problems + report["issues"]}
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
