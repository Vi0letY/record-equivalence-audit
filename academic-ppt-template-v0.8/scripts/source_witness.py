"""Check quoted evidence at a frozen source location. Offline; no inferred page labels or OCR."""
from hashlib import sha256
import os
import re
import subprocess
import unicodedata
import source_page_review

_MAX = 96 << 20
_TEXT_MAX = 16 << 20


def _fail(code, text):
    raise ValueError(f"source_{code}: {text}")


def _flat(text):
    # Preserve scientific symbols, case and punctuation. Only whitespace is folded.
    return " ".join(text.split())


def _legacy(text):
    return _flat(unicodedata.normalize("NFKC", text).replace("−", "-"))


def _poppler(args, raw):
    try:
        proc = subprocess.run(args, input=raw, capture_output=True, timeout=15,
                              env=dict(os.environ, LC_ALL="C"))
    except (OSError, subprocess.TimeoutExpired):
        _fail("unavailable", f"{args[0]} unavailable or timed out; inspect original PDF")
    if proc.returncode or proc.stderr.strip() or len(proc.stdout) > _TEXT_MAX:
        _fail("unreadable", f"{args[0]} failed, warned or exceeded 16 MiB; inspect original PDF")
    try:
        return proc.stdout.decode("utf-8")
    except UnicodeError:
        _fail("unreadable", f"{args[0]} did not return UTF-8")


def _pages(raw):
    info = _poppler(["pdfinfo", "-"], raw)
    count = re.findall(r"(?m)^Pages:[ \t]+([0-9]+)[ \t]*\r?$", info)
    if len(count) != 1 or not re.search(r"(?m)^Encrypted:[ \t]+no[ \t]*\r?$", info):
        _fail("unreadable", "cannot confirm physical page count or unencrypted PDF")
    if not 1 <= int(count[0]) <= 2000:
        _fail("unreadable", "PDF outside 1–2000 pages")
    pages = _poppler(["pdftotext", "-layout", "-enc", "UTF-8", "-", "-"], raw).split("\f")
    if pages and not pages[-1].strip():
        pages.pop()
    if len(pages) != int(count[0]):
        _fail("unreadable", "text boundaries differ from physical page count")
    return [_flat(page) for page in pages]


def _at_unique_excerpt(scope, quote):
    if not scope or "\ufffd" in scope or "\x00" in scope:
        _fail("unreadable", "empty or damaged text layer; inspect source and OCR manually")
    pos = scope.find(quote)
    if pos < 0:
        _fail("wrong_location", "excerpt not present at this location")
    if scope.find(quote, pos + 1) >= 0:
        _fail("ambiguous", "excerpt occurs more than once; include distinguishing context")
    end = pos + len(quote)
    # A substring of a different quantity or Latin identifier is not a quotation.
    before = scope[pos-1] if pos else " "
    after = scope[end] if end < len(scope) else " "
    left, right = quote[0], quote[-1]
    if ((before.isascii() and before.isalnum() and left.isascii() and left.isalnum())
            or (after.isascii() and after.isalnum() and right.isascii() and right.isalnum())
            or (left.isdigit() and before in "+−-.,")
            or (right.isdigit() and (after in "%‰" or
                (after in ".," and end + 1 < len(scope) and scope[end+1].isdigit())))):
        _fail("truncated", "excerpt cuts through an identifier or quantity; include context")
    return pos, end


def verify_source(locator, raw, *, require=False, cache=None, observed=None, evidence_dir=None):
    """raw must be bytes read via file_in(). Pass a fresh dict for each audit as cache."""
    if type(require) is not bool or not isinstance(locator, dict) or not isinstance(raw, bytes):
        _fail("invalid", "expected a source object, source bytes and boolean require_source_witness")
    name, loc, excerpt = (locator.get(k) for k in ("file", "locator", "excerpt"))
    if not all(isinstance(x, str) and x.strip() for x in (name, loc, excerpt)):
        _fail("invalid", "source file, locator and excerpt must be nonempty strings")
    digest = sha256(raw).hexdigest()
    record = {"file": name, "locator": loc, "sha256": digest,
              "excerpt_sha256": sha256(excerpt.encode("utf-8")).hexdigest()}
    pdf = name.lower().endswith(".pdf") or b"%PDF-" in raw[:1024]
    if "witness" not in locator:
        if require or pdf or re.search(r"(?i)^(?:pdf-page|lines):|\.pdf\b", loc.strip()):
            _fail("required", "use a frozen witness for the original file and location")
        if _legacy(excerpt) not in _legacy(raw.decode("utf-8-sig")):
            _fail("wrong_location", "excerpt not found in text file")
        return dict(record, locator_verified=False, scope="file_excerpt_only; review locator manually")
    w = locator["witness"]
    if not isinstance(w, dict) or (set(w) - {"shared_phrases","pdf_label","visual"}) not in ({"sha256", "physical_page"}, {"sha256", "lines"}):
        _fail("invalid", "witness needs sha256 and exactly one of physical_page or lines")
    if "physical_page" not in w and {"pdf_label","visual"} & set(w):
        _fail("invalid", "PDF review fields do not apply to UTF-8 line witnesses")
    try:
        visual = source_page_review.validate(w)
    except ValueError as exc:
        _fail("invalid", str(exc))
    if w["sha256"] != digest:
        _fail("changed", "source bytes do not match the frozen lowercase SHA-256")
    quote = _flat(excerpt)
    if not raw or len(raw) > _MAX or any(x in excerpt for x in ("\ufffd", "\x00", "\f")):
        _fail("unreadable", "invalid quote, empty source or source over 96 MiB")
    pending = []
    regions = {}
    if "physical_page" in w:
        n = w["physical_page"]
        if not pdf or type(n) is not int or n < 1 or loc != f"pdf-page:{n}":
            _fail("invalid", "expected one-based physical PDF page and matching pdf-page:N locator")
        if cache is None:
            cache = {}
        text_cache = cache.setdefault("v08-text-cache",{})
        if digest not in text_cache:
            pages = _pages(raw)
            if len(text_cache) < 3:
                text_cache[digest] = pages
        else:
            pages = text_cache[digest]
        if n > len(pages):
            _fail("wrong_location", f"physical page {n} outside the {len(pages)}-page file")
        scope = pages[n - 1]
        verified = {"physical_page": n, "page_count": len(pages)}
        method = "pdfinfo + pdftotext -layout; text layer only, not printed labels, OCR or visual verification"
        if "scan_region" in visual:
            # Explicit source image review never turns a transcription into a
            # verified quote. A real editable deck remains available for review.
            pending.append("scan_requires_visual_transcription_check")
            regions["scan_text"] = (visual["scan_region"],None)
        else:
            _at_unique_excerpt(scope, quote)
            if any(quote in page for i, page in enumerate(pages, 1) if i != n):
                _fail("ambiguous", "excerpt also occurs on another physical page; include context")
        if "printed_page" in visual:
            printed = visual["printed_page"]
            regions["printed_label"] = (printed["region"],printed["text"])
            pending.append("printed_page_number_needs_visual_confirmation")

        has_label = "pdf_label" in w
        try:
            key = ("v08-physical-view",digest,n,has_label)
            detail = cache.get(key)
            if detail is None:
                detail = source_page_review.details(raw,n,label=has_label)
                if len(cache)<32:
                    cache[key] = detail
            if detail["page_count"] != len(pages):
                raise ValueError("PDF readers disagree on physical page count")
        except (ImportError,OSError,ValueError,TypeError,RuntimeError,AttributeError) as e:
            record["visual_layer_screen"] = {"status":"unavailable","diagnostic":str(e)[:160]}
            if has_label:
                pending.append("pdf_label_metadata_reader_unavailable")
        else:
            hidden = detail["hidden_text_observed"]
            visible = quote in detail["visible_trace"]
            record["visual_layer_screen"] = {"status":"hidden_runs_observed" if hidden else "no_hidden_runs_observed",
                                               "not_a_visual_or_ocr_certificate":True}
            if hidden and not visible and "scan_text" not in regions:
                pending.append("quote_may_only_be_in_hidden_text_layer")
                regions["scan_text"] = ([0,0,1,1],None)
            if has_label:
                label = detail["label"]
                record["pdf_page_label"] = {"declared":w["pdf_label"],"metadata":label,
                    "same_label_on_physical_pages":detail["same_labels"],
                    "meaning":"PDF metadata label only; not the printed label"}
                if label is None:
                    pending.append("pdf_page_label_metadata_absent")
                elif label!=w["pdf_label"]:
                    _fail("label_mismatch", f"physical page {n} metadata label differs from the declared label")
                elif len(detail["same_labels"])!=1:
                    pending.append("pdf_page_label_nonunique")
        if pending:
            record["page_review"] = {"physical_page":n,"page_count":len(pages),"reasons":pending,
                                     "regions":[source_page_review.capture(raw,n,box,key=kind,
                                                expected_label=expected,dest=evidence_dir)
                                                 for kind,(box,expected) in regions.items()]}
    else:
        span = w["lines"]
        if pdf or not isinstance(span, list) or len(span) != 2 or any(type(i) is not int for i in span):
            _fail("invalid", "expected a UTF-8 text source and [start,end] line numbers")
        a, b = span
        if loc != f"lines:{a}-{b}" or not 1 <= a <= b:
            _fail("invalid", "expected inclusive one-based range and matching lines:A-B locator")
        if len(raw) > _TEXT_MAX:
            _fail("unreadable", "UTF-8 file exceeds 16 MiB")
        text = raw.decode("utf-8-sig")
        if "\f" in text:
            _fail("invalid", "page-delimited extraction is not original text; use the original PDF")
        lines = re.split(r"\r\n?|\n", text)
        if lines[-1] == "":
            lines.pop()
        if b > len(lines):
            _fail("wrong_location", f"line {b} outside the {len(lines)}-line file")
        scope = _flat(" ".join(lines[a-1:b]))
        start, end = _at_unique_excerpt(scope, quote)
        if start >= len(_flat(lines[a-1])) or end <= len(scope) - len(_flat(lines[b-1])):
            _fail("ambiguous", "use only the first through last lines touched by the excerpt")
        verified = {"lines": [a, b]}
        method = "original UTF-8, inclusive lines; not a PDF page or a semantics check"
    if "shared_phrases" in w:
        phrases = w["shared_phrases"]
        if (not isinstance(observed, str) or not isinstance(phrases, list)
                or not 1 <= len(phrases) <= 24
                or not all(isinstance(s, str) and s.strip() for s in phrases)):
            _fail("invalid", "shared_phrases needs 1–24 distinct quoted phrases and editable slide text")
        keys = list(map(_flat, phrases))
        if len(keys) != len(set(keys)):
            _fail("invalid", "duplicate shared_phrases")
        for key in keys:
            try:
                _at_unique_excerpt(quote, key)
                _at_unique_excerpt(_flat(observed), key)
            except ValueError as e:
                _fail("shared", f"qualifier not uniquely shared by quote and slide: {e}")
        record["shared_phrases"] = keys
    if pending:
        return dict(record, locator_verified=False, scope=method,
                    decision="manual_review", nominated_range=verified)
    return dict(record, locator_verified=True, scope=method, verified_range=verified,
                range_text_sha256=sha256(scope.encode("utf-8")).hexdigest())
