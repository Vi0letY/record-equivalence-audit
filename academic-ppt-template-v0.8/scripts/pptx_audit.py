"""Audit declared slide evidence independently of adaptation and report contextual defects."""
from __future__ import annotations

import json
import draft_scope
from source_witness import verify_source
import os
import re
import shutil
import subprocess
import tempfile
import unicodedata
from pathlib import Path

from pptx_build import input_box, ph_slot
from pptx_opc import (NS, Deck, GuardError, file_in, image_size, named_shapes, own_rect,
                      ph_key, placeholder, sha, tag)
from slide_content import editable, evidence, meaningful, notes_body

NUM = re.compile(r"(?<![\d.])[+\-]?\d+(?:[.,]\d+)*(?:[eE][+\-]?\d+)?(?:\s*%)?")


def normal(s):
    return " ".join(unicodedata.normalize("NFKC", s).replace("−", "-").split())


def numbers(s):
    return [v.replace(" ", "") for v in NUM.findall(normal(s))]


def in_order(xs, ys):
    it = iter(ys)
    return all(any(x == y for y in it) for x in xs)


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write_json(path, payload):
    with Path(path).open("x", encoding="utf-8") as file:
        json.dump(payload, file, indent=2, ensure_ascii=False, sort_keys=True)
        file.write("\n")


def get_visible(root, name):
    hits = [(shape, meta) for actual, shape, meta in named_shapes(root) if name == actual]
    if len(hits) != 1:
        raise GuardError(f"Expected a unique editable shape named {name!r}")
    shape, meta = hits[0]
    if meta.find("p:cNvPr", NS).get("hidden") in {"true", "1"}:
        raise GuardError(f"Shape {name!r} is hidden")
    return shape


def program(name):
    tool = shutil.which(name)
    if not tool:
        raise GuardError(f"{name} is not installed; local structure/code checks still work")
    return tool


def run(args, sec=120, env=None):
    r = subprocess.run(args, capture_output=True, check=False, timeout=sec, env=env)
    if r.returncode:
        msg = (r.stderr or r.stdout).decode(errors="replace").strip()[-750:]
        raise GuardError(f"{Path(args[0]).name} exited {r.returncode}: {msg}")
    return r.stdout.decode(errors="replace")


def fingerprint(path):
    path = Path(path)
    if not path.is_file():
        raise GuardError(f"File not found: {path}")
    import hashlib
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for data in iter(lambda: f.read(1024**2), b""):
            digest.update(data)
    return digest.hexdigest()


def render(deck_path, out_dir, *, png=False):
    runner = shutil.which("soffice") or program("libreoffice")
    src = Path(deck_path).resolve()
    Deck(src)  # reject malformed/macro-enabled input before invoking Office
    out = Path(out_dir).resolve()
    out.mkdir(parents=False, exist_ok=False)
    pdf = out / (src.stem + ".pdf")
    with tempfile.TemporaryDirectory(dir=out, prefix="office-") as tmp:
        env = dict(os.environ)
        env.update(HOME=tmp, TMPDIR=tmp, XDG_CACHE_HOME=tmp, XDG_CONFIG_HOME=tmp, XDG_DATA_HOME=tmp)
        prof = Path(tmp).resolve().as_uri() + "/office-profile"
        log = run([runner, f"-env:UserInstallation={prof}", "--headless", "--norestore",
                   "--convert-to", "pdf:impress_pdf_Export", "--outdir", str(out), str(src)], env=env)
    if not pdf.is_file() or pdf.stat().st_size == 0:
        raise GuardError("Office returned without a PDF: " + log.strip()[-500:])
    previews = []
    if png:
        run([program("pdftoppm"), "-png", "-r", "85", str(pdf), str(out / "page")])
        previews = [{"file": f.name, "sha256": fingerprint(f)} for f in sorted(out.glob("page-*.png"))]
        if not previews:
            raise GuardError("PDF generated, PNG rendering produced no page images")
    receipt = {"status": "rendered", "source_sha256": fingerprint(src), "pdf": pdf.name,
               "pdf_sha256": fingerprint(pdf), "png_pages": previews}
    write_json(out / "render_receipt.json", receipt)
    return receipt


def check_pdf_pictures(path, size, expected, issue):
    """Optional strict position + decoded pixel check for losslessly preserved PNG/JPEG.
    This confirms an image object is drawn at the planned box, not that art can't be occluded.
    A different encoder, colorspace, flattening or crop needs manual review.
    """
    if not expected:
        return {"status": "not_requested", "matched": 0, "requested": 0}
    matched = 0
    try:
        import pymupdf as fitz
    except ImportError:
        try:
            import fitz
        except ImportError:
            issue(None, "render_figure_unverified", "PyMuPDF unavailable for requested PDF figure checks")
            return {"status": "unverifiable", "matched": 0, "requested": len(expected)}
    try:
        with fitz.open(path) as doc:
            for n, name, raw, rect in expected:
                if n > len(doc):
                    issue(n, "render_figure_unverified", f"{name}: requested PDF page absent")
                    continue
                page = doc[n-1]
                if not size or page.rotation:
                    issue(n, "render_figure_unverified", f"{name}: unknown canvas or rotated PDF page")
                    continue
                x, y, w, h = rect
                xs, ys = page.rect.width/size[0], page.rect.height/size[1]
                target = x*xs, y*ys, (x+w)*xs, (y+h)*ys
                tolerance = max(2.0, max(w*xs, h*ys)*0.007)
                pix = fitz.Pixmap(raw)
                near = [f for f in page.get_image_info(hashes=True)
                        if all(abs(a-b) <= tolerance for a,b in zip(target, f["bbox"]))]
                if not near:
                    issue(n, "render_figure_placement", f"{name}: no PDF image object at the picture slot")
                elif not any((f["width"], f["height"], f["digest"]) ==
                             (pix.width, pix.height, pix.digest) for f in near):
                    issue(n, "render_figure_pixels",
                          f"{name}: decoded pixels differ; check lost/changed figure or renderer re-encoding")
                else:
                    matched += 1
    except (OSError, ValueError, RuntimeError, AttributeError) as e:
        issue(None, "render_figure_unverified", str(e))
    return {"status": "checked" if matched == len(expected) else "needs_review",
            "matched": matched, "requested": len(expected)}


def audit(template_path, deck_path, contract, source_root, pdf=None, receipt=None, source_review_dir=None):
    source, deck = Deck(template_path), Deck(deck_path)
    source_cache = {}
    if type(contract.get("require_source_witness", False)) is not bool:
        raise GuardError("require_source_witness must be boolean")
    catalog = source.catalog()
    issues, pages, planned_pdf_figures = [], [], []

    def issue(page, code, detail):
        row = {"slide": page, "code": code, "detail": str(detail)}
        issues.append(row)
        return row

    rows = contract["slides"]
    if not isinstance(rows, list) or not rows:
        raise GuardError("Independent contract must represent each intended slide")
    if not contract.get("case_id"):
        raise GuardError("Independent contract missing case_id")
    draft = draft_scope.prepare(contract, source_root, issue)
    if len(rows) != len(deck.slides):
        issue(None, "slide_count", f"expected {len(rows)}; found {len(deck.slides)}")
    if deck.size != source.size:
        issue(None, "slide_size", f"expected {source.size}; found {deck.size}")
    for i, row in enumerate(rows, 1):
        start_issues = len(issues)
        result = {"slide": i, "evidence": []}
        pages.append(result)
        if i > len(deck.slides):
            issue(i, "missing_slide", "slide is absent")
            result["status"] = "needs_review"
            continue
        current = deck.slides[i - 1]
        root = deck.x(current)
        if root.tag != tag("p", "sld"):
            issue(i, "slide_markup", "relationship does not point to a presentation slide")
            result["status"] = "needs_review"
            continue
        intended = None
        try:
            requested = source.resolve_layout(row["layout"], catalog)
            intended = source.layout_chain(requested)
            actual = deck.layout_chain(deck.one(current, "slideLayout"))
            result["template_chain"] = {"expected": intended, "actual": actual}
            differences = [k for k, a, b in zip(("layout", "master", "theme"),
                           source.signature_chain(intended), deck.signature_chain(actual)) if a != b]
            if differences:
                issue(i, "template_mismatch", "different design parts: " + ", ".join(differences))
            if root.get("show") in {"false", "0"}:
                issue(i, "hidden_slide", "slide is skipped during presentation")
            lc, mc = root.find("p:clrMapOvr/a:overrideClrMapping", NS), root.get("showMasterSp")
            if lc is not None or mc in {"false", "0"}:
                issue(i, "master_override", "slide changes color mapping or hides inherited master objects")
            layout_node = deck.x(actual[0])
            if (layout_node.get("showMasterSp") in {"false", "0"}
                    and source.x(intended[0]).get("showMasterSp") not in {"false", "0"}):
                issue(i, "master_override", "selected layout hides inherited master objects")
        except (GuardError, ValueError, AttributeError, KeyError, TypeError) as e:
            issue(i, "template_chain", e)

        required = set(row.get("placeholders", []))
        if draft and "slides" in draft:
            required.update(draft_scope.compare(draft, i, row, deck, current, result, issue))
        must_claim = row.get("claims", [])
        must_fig = row.get("figures", [])
        must_text = row.get("required_text", [])
        if (not isinstance(must_text, list) or not all(map(meaningful, must_text))
                or len(set(must_text)) != len(must_text)):
            issue(i, "text_contract", "required_text must be a list of unique nonblank slot names")
            must_text = []
        required.update(must_text)
        required.update(c["slot"] for c in must_claim)
        required.update(f["slot"] for f in must_fig)
        if not required:
            issue(i, "contract_coverage", "declare at least one required editable slot per page")
        for name in sorted(required):
            try:
                s = get_visible(root, name)
                if intended is None:
                    raise GuardError("Unresolved template layout; cannot verify placeholder")
                expected, exp_ph = ph_slot(source, intended[0], name)
                observed = placeholder(s)
                if observed is None or ph_key(observed) != ph_key(exp_ph):
                    raise GuardError(f"{name!r} does not inherit its intended placeholder")
                rect = own_rect(s)
                if s.tag == tag("p", "sp") and rect is not None and rect != own_rect(expected):
                    raise GuardError(f"{name!r} uses a different direct rectangle instead of template geometry")
            except (GuardError, ValueError, TypeError) as e:
                issue(i, "placeholder_binding", e)

        editable_values = {}
        for name in sorted(set(must_text) | {c["slot"] for c in must_claim}):
            try:
                observed = editable(get_visible(root, name))
                editable_values[name] = observed
                result["evidence"].append(evidence("editable-text", name, current, observed))
            except (GuardError, ValueError, TypeError) as e:
                issue(i, "editable_text", f"{name}: {e}")

        for claim in must_claim:
            name = claim["slot"]
            if name not in editable_values:
                continue
            try:
                observed = editable_values[name]
                needles = claim.get("phrases", [])
                if not needles and "numbers" not in claim:
                    raise GuardError("Claim contract has no actual assertions")
                if any(normal(x) not in normal(observed) for x in needles):
                    issue(i, "claim_text", f"Phrase absent from {name!r}")
                if "numbers" in claim:
                    expected = claim["numbers"]
                    if expected != numbers(observed):
                        issue(i, "claim_numbers", f"{name}: expected {expected}, observed {numbers(observed)}")
                else:
                    expected = []
                locator = claim["source"]
                raw = file_in(source_root, locator["file"]).read_bytes()
                proof = verify_source(locator, raw, require=contract.get("require_source_witness", False),
                                      cache=source_cache, observed=observed, evidence_dir=source_review_dir)
                if expected and not in_order(expected, numbers(locator["excerpt"])):
                    raise GuardError("Declared numeric tokens not found in that order in the cited excerpt")
                result["evidence"].append({"kind": "text-anchor", "slot": name, **proof})
                if proof.get("decision") == "manual_review":
                    item = issue(i,"source_manual_review", f"{name}: inspect the identified original PDF page")
                    item.update(decision="manual_review", evidence=proof["page_review"])
            except (GuardError, ValueError, OSError, KeyError, TypeError) as e:
                issue(i, "claim_source", f"{name}: {e}")

        for fig in must_fig:
            name = fig["slot"]
            try:
                p = get_visible(root, name)
                if p.tag != tag("p", "pic"):
                    raise GuardError("Figure is not a picture object")
                a = p.find("p:blipFill/a:blip", NS)
                if a is None or not a.get(tag("r", "embed")) or a.get(tag("r", "link")):
                    raise GuardError("Figure needs an actual embedded image, not an external link")
                if not str(fig["locator"]).strip():
                    raise GuardError("Figure locator absent")
                observed = deck.parts[deck.target(current, a.get(tag("r", "embed")), "image")]
                expected = file_in(source_root, fig["file"]).read_bytes()
                if sha(expected) != sha(observed):
                    issue(i, "figure_identity", f"{name}: image bytes differ from {fig['file']}")
                else:
                    result["evidence"].append({"kind": "image-bytes", "slot": name,
                        "file": fig["file"], "locator": fig["locator"], "sha256": sha(expected)})
                crop = p.find("p:blipFill/a:srcRect", NS)
                if crop is not None and any(int(v) != 0 for v in crop.attrib.values()):
                    issue(i, "figure_crop", f"{name}: non-zero crop hides some source pixels")
                iw, ih, _, _ = image_size(observed)
                rect = own_rect(p)
                if rect is None:
                    raise GuardError("No measurable picture rectangle")
                x, y, w, h = rect
                if fig.get("check_pdf_picture"):
                    planned_pdf_figures.append((i, name, expected, rect))
                if min(w, h) <= 0 or abs(w * ih - h * iw) / max(w * ih, h * iw) > 0.005:
                    issue(i, "figure_aspect", f"{name}: placed aspect ratio differs from the source")
                if intended is not None:
                    sp, ph = ph_slot(source, intended[0], name)
                    bx, by, bw, bh = input_box(source, intended[0], sp, ph)
                    if min(x - bx, y - by, bx + bw - x - w, by + bh - y - h) < -8:
                        issue(i, "figure_bounds", f"{name}: exceeds its source template placeholder")
                if deck.size and (min(x, y) < -8 or x+w > deck.size[0]+8 or y+h > deck.size[1]+8):
                    issue(i, "figure_bounds", f"{name}: exceeds slide canvas")
            except (GuardError, ValueError, OSError, KeyError, TypeError) as e:
                issue(i, "figure_evidence", f"{name}: {e}")

        cues = row.get("notes_phrases", [])
        if not isinstance(cues, list) or not all(map(meaningful, cues)):
            issue(i, "notes_contract", "notes_phrases must be a list of nonblank cues")
        elif cues:
            try:
                notes, note_text = notes_body(deck, current)
                if any(normal(x) not in normal(note_text) for x in cues):
                    raise GuardError("Expected speaker cues absent from the native notes body")
                result["evidence"].append(evidence("speaker-notes", "body", notes, note_text))
            except (GuardError, ValueError) as e:
                issue(i, "notes", e)
        result["status"] = "checked" if len(issues) == start_issues else "needs_review"

    render_report = {"status": "not_run", "scope": "no PDF supplied"}
    if pdf:
        start_issues = len(issues)
        try:
            linked = False
            if receipt:
                rec = read_json(receipt)
                linked = (rec["source_sha256"] == fingerprint(deck_path) and
                          rec["pdf_sha256"] == fingerprint(pdf))
                if not linked:
                    issue(None, "render_source", "PDF receipt does not match the current deck and PDF")
            meta = run([program("pdfinfo"), str(Path(pdf).resolve())])
            count = re.search(r"^Pages:\s+(\d+)\s*$", meta, re.M)
            actual_n = int(count.group(1)) if count else None
            if actual_n != len(rows):
                issue(None, "render_page_count", f"expected {len(rows)}; found {actual_n}")
            content = run([program("pdftotext"), "-layout", str(Path(pdf).resolve()), "-"])
            split = content.rstrip("\f").split("\f")
            for i, row in enumerate(rows, 1):
                if i > len(split):
                    break
                for ph in row.get("render_phrases", []):
                    if normal(ph) not in normal(split[i-1]):
                        issue(i, "render_text", f"Rendered page is missing its expected anchor: {ph}")
            figure_report = check_pdf_pictures(str(Path(pdf).resolve()), deck.size,
                                               planned_pdf_figures, issue)
            render_report = {"status": "checked" if len(issues) == start_issues else "needs_review",
                             "scope": "page count, text anchors and requested PDF picture objects; still inspect visually",
                             "linked_receipt": linked, "page_count": actual_n, "figures": figure_report}
        except (GuardError, subprocess.TimeoutExpired, ValueError, OSError, KeyError) as e:
            issue(None, "render_unavailable", e)
            render_report = {"status": "unverifiable", "scope": str(e)}

    if draft and any(r["code"].startswith("draft_") or r["code"] in {
            "slide_count","missing_slide","slide_markup","placeholder_binding"} for r in issues):
        draft["status"]="needs_review"
    return {**({"draft":draft} if draft else {}), "case_id": contract["case_id"], "status": "needs_review" if issues else "checks_passed",
            "audit_scope": "declared deterministic checks, not scientific or visual grading",
            "pptx_sha256": fingerprint(deck_path), "template_sha256": fingerprint(template_path),
            "slide_count": len(deck.slides), "pages": pages, "issues": issues, "render": render_report}

