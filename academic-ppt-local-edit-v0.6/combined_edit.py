"""Verify one explicitly reviewed chart + slide text + native notes correction.

The scope file is an independent work order. This program does not infer scope
or certify scientific claims, PDF rendering, complex objects or external links.
"""
import argparse
from dataclasses import dataclass
import io
import json
import os
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory
from zipfile import BadZipFile, ZipFile, ZipInfo, ZIP_DEFLATED

import chart_patch as chart

try:
    import text_scope_patch as native
except ImportError:
    native = None


SCHEMA = "ppt-combined-correction/1"
ROOT = set("schema case_id case_sha256 task_sha256 source_sha256 slide chart unit body speaker evidence".split())
CHART = set("shape_id sheet cell category series old new".split())
SLIDE = set("page id part notes_part".split())
QUOTE = set("file sha256 mode locator excerpt".split())
ENTRY = set("shape_id paragraph before after".split())
NUM = re.compile(r"[+-]?\d{1,13}(?:\.\d{1,12})?\Z")


def need(test, detail, code="SCOPE"):
    chart.require(test, code, detail)


def bounded(path, maxlen):
    need(path.is_file() and 0 < path.stat().st_size <= maxlen, "Missing or unsupported input file", "INPUT")
    raw = path.read_bytes()
    need(0 < len(raw) <= maxlen, "Invalid input length", "INPUT")
    return raw


def read_json(raw):
    def pairs(items):
        out = {}
        for k, v in items:
            need(k not in out, f"Duplicate JSON key: {k}", "SCOPE")
            out[k] = v
        return out

    def malformed(word):
        raise ValueError("Invalid JSON number: " + word)

    return json.loads(raw.decode("utf-8-sig"), object_pairs_hook=pairs, parse_constant=malformed)


def fields(row, keys, name):
    need(isinstance(row, dict) and row.keys() == keys, f"Missing or unknown fields in {name}")


def words(x, limit=2048):
    return isinstance(x, str) and 0 < len(x) <= limit and x.strip() and all(
        ord(c) >= 32 and not 0xd800 <= ord(c) <= 0xdfff and c not in "\ufffe\uffff" for c in x)


def ident(x):
    return isinstance(x, str) and re.fullmatch(r"[1-9][0-9]{0,11}", x) is not None


def verify_sha(given, raw, label):
    sha = chart.sha(raw)
    need(isinstance(given, str) and given == sha, f"{label} SHA-256 does not match frozen scope", "LOCK")
    return sha


def to_zip(parts):
    """Deterministic ZIP wrapper; the actual audited member bytes stay intact."""
    f = io.BytesIO()
    with ZipFile(f, "w", compression=ZIP_DEFLATED, compresslevel=6) as z:
        for key in sorted(parts):
            entry = ZipInfo(key)
            entry.create_system = 3
            entry.external_attr = 0o100644 << 16
            z.writestr(entry, parts[key], compress_type=ZIP_DEFLATED, compresslevel=6)
    return f.getvalue()


def mentions(text, unit, value):
    # Search exact unit tokens and complete decimal literals; no whole-text folding.
    pat = re.compile(r"(?<![\w.,+\-−±])(?P<num>[+-]?\d{1,13}(?:\.\d{1,12})?)"
                     r"[ \u00a0\u202f]{0,3}" + re.escape(unit) + r"(?![\w%/·])")
    return [m for m in pat.finditer(text) if chart.decimal(chart.order_number(m["num"])) == value]


def scoped_text(edit, unit, old, new, role):
    fields(edit, ENTRY, role)
    need(ident(edit["shape_id"]) and type(edit["paragraph"]) is int and 1 <= edit["paragraph"] <= 200,
         f"{role}: actual shape ID and one-based paragraph required")
    before, after = edit["before"], edit["after"]
    need(words(before, 6000) and words(after, 6000) and before != after, f"{role}: exact nonempty paragraph required")
    matched = mentions(before, unit, old)
    need(len(matched) == 1, f"{role}: expected one unambiguous original value with the declared unit", "VALUE")
    left, old_end = matched[0].span("num")
    end = old_end + len(after) - len(before)
    newer = after[left:end]
    need(end > left and after[:left] == before[:left] and after[end:] == before[old_end:]
         and NUM.fullmatch(newer) and chart.decimal(chart.order_number(newer)) == new,
         f"{role}: only the reviewed value may change; the unit and other words must stay", "VALUE")


def evidence(root, row, chart_plan, unit):
    fields(row, QUOTE, "evidence")
    for k in ("file", "locator", "excerpt"):
        need(isinstance(row[k], str) and 0 < len(row[k]) <= 2000 and row[k].strip(), f"evidence {k} required")
    base = root.resolve(strict=True)
    name = row["file"]
    need(base.is_dir() and not any(c in name for c in "\\:\x00")
         and all(v not in ("", ".", "..") for v in name.split("/")), "Evidence must use a path relative to the input root")
    file = (base / name).resolve(strict=True)
    need(file.is_relative_to(base), "Evidence escapes the source root")
    raw = bounded(file, 30_000_000)
    frozen = verify_sha(row["sha256"], raw, "Source evidence")
    quote = row["excerpt"]
    need(chart_plan["category"] in quote and len(mentions(quote, unit, chart.decimal(chart_plan["new"]))) == 1,
         "The evidence quote needs the exact chart category and one occurrence of the corrected value with unit", "EVIDENCE")
    if row["mode"] == "text-lines":
        tag = re.fullmatch(r"lines:([1-9][0-9]{0,6})-([1-9][0-9]{0,6})", row["locator"])
        need(tag is not None and len(raw) <= 4_000_000, "Use lines:A-B on readable UTF-8", "EVIDENCE")
        a, b = map(int, tag.groups())
        lines = raw.decode("utf-8-sig").splitlines()
        need(1 <= a <= b <= len(lines) and b - a < 25 and "\x00" not in quote
             and "\n".join(lines[a-1:b]).count(quote) == 1,
             "Quote is not uniquely present in the nominated original lines", "EVIDENCE")
        mode = "frozen_utf8_lines"
    else:
        need(row["mode"] == "manual-locator" and words(row["locator"], 350)
             and not re.match(r"(?i)lines:", row["locator"]),
             "Unknown evidence mode or empty manual locator", "EVIDENCE")
        mode = "hash_bound_locator_not_independently_verified"
    return dict(file=name, sha256=frozen, locator=row["locator"], verification=mode,
                excerpt_sha256=chart.sha(quote.encode("utf-8")))


def chart_unit(data, unit):
    """Require a native label on this chart, not merely a unit printed nearby."""
    labels = [("series", data["series"])]
    for kind, path in (("chart_title","./c:chart/c:title"),
                       ("value_axis_title","./c:chart/c:plotArea/c:valAx/c:title")):
        for n in data["root"].findall(path, chart.NS):
            ts = n.findall(".//a:t", chart.NS) or n.findall(".//c:strCache/c:pt/c:v", chart.NS)
            labels.append((kind, "".join(t.text or "" for t in ts)))
    pat = re.compile(r"(?<![\w%/·])"+re.escape(unit)+r"(?![\w%/·])")
    matched = [kind for kind,label in labels if pat.search(label)]
    need(matched, "No declared unit in the selected chart series or title/value-axis title", "VALUE")
    return sorted(set(matched))


def links(parts, owner, kind):
    if chart.relationship_file(owner) not in parts:
        return []
    _, entries = chart.rels(parts, owner)
    return [chart.resolve(owner, e.get("Target")) for e in entries.values() if e.get("Type") == chart.R + "/" + kind]


def note_binding(parts, slides, slide):
    locs = links(parts, slide, "notesSlide")
    need(len(locs) == 1 and locs[0] in parts, "Need one existing native notes part on the target slide", "NOTES_OWNER")
    note = locs[0]
    need(native.parse(parts[note]).tag == native.NS(native.P, "notes"), "Invalid native notes part", "NOTES_OWNER")
    owners = [s["part"] for s in slides
              for _ in (n for n in links(parts, s["part"], "notesSlide") if n == note)]
    need(owners == [slide] and links(parts, note, "slide") == [slide],
         "Notes ownership is shared or disagrees with the reciprocal slide relationship", "NOTES_OWNER")
    return note


def paragraph(parts, loc, sid, index, speaker):
    root = native.parse(parts[loc])
    need(root.get("show") not in ("0", "false"), "Target slide is hidden")
    sp = native.shp(root, sid, speaker)
    count = len(root.xpath("./p:cSld/p:spTree//p:cNvPr[@id=$sid]", namespaces=native.N, sid=sid))
    meta = sp.find("p:nvSpPr/p:cNvPr", namespaces=native.N)
    need(meta is not None and meta.get("id") == sid and count == 1 and meta.get("hidden") not in ("1", "true"),
         "Expected an unambiguous editable object, not a hidden or wrong placeholder",
         "NOTES_OWNER" if speaker else "SCOPE")
    ph = sp.find("p:nvSpPr/p:nvPr/p:ph", namespaces=native.N)
    need(speaker or ph is None or ph.get("type") not in {"ftr", "dt", "sldNum", "sldImg"},
         "A footer or page-number field does not count as visible body text")
    available = native.paragraphs(sp)
    need(1 <= index <= len(available), "Paragraph outside identified object")
    runs = native.plain_p(available[index-1])
    need(runs, "Native plain text runs needed (no fields, inline breaks or transformed text)")
    return "".join(t.text or "" for t in runs)


@dataclass
class Reviewed:
    raw: bytes
    original: dict
    task_sha: str
    case_sha: str
    scope_sha: str
    case: str
    slide: dict
    chart_plan: dict
    edits: list
    evidence: dict
    unit: str

    def base_stage(self, middle):
        return dict(case_id=self.case, original_sha256=chart.sha(middle), edits=self.edits)


def reviewed(args, original_raw, parts):
    need(all(getattr(args, name) is not None for name in ("scope", "case", "task", "source_root")),
         "Supply --scope, --case, --task and --source-root", "INPUT")
    scope_raw = bounded(args.scope, 500_000)
    scope_sha = verify_sha(args.scope_sha256, scope_raw, "Independently reviewed coverage table")
    scope = read_json(scope_raw)
    fields(scope, ROOT, "coverage table")
    need(scope["schema"] == SCHEMA and words(scope["case_id"], 200), "Unknown scope schema or invalid case_id")
    original_sha = verify_sha(scope["source_sha256"], original_raw, "Original PPTX")
    c = bounded(args.case, 2_000_000)
    case_sha = verify_sha(scope["case_sha256"], c, "Original case")
    case = read_json(c)
    need(isinstance(case, dict) and case.get("case_id") == scope["case_id"], "Original case_id differs", "LOCK")
    t = bounded(args.task, 2_000_000)
    task_sha = verify_sha(scope["task_sha256"], t, "Original task")
    need(t.decode("utf-8-sig").strip(), "Original task is blank", "INPUT")
    slide = scope["slide"]
    fields(slide, SLIDE, "target slide")
    need(type(slide["page"]) is int and slide["page"] > 0 and ident(slide["id"]),
         "Use both original page (one-based) and PresentationML slide ID")
    rs, _ = chart.all_slides(parts)
    need([(s["slide_id"],s["part"]) for s in rs] == native.slides(parts),
         "PresentationML slide readers disagree", "LOCK")
    need(any(s["slide_id"] == slide["id"] and s["page"] == slide["page"] and s["part"] == slide["part"] for s in rs),
         "Page, slide ID and actual slide part do not match", "LOCK")
    need(note_binding(parts, rs, slide["part"]) == slide["notes_part"], "Frozen speaker part does not match", "NOTES_OWNER")

    cp = scope["chart"]
    fields(cp, CHART, "chart target")
    need(all(words(v, 200) for v in cp.values()) and ident(cp["shape_id"]) and
         re.fullmatch(r"B[1-9][0-9]{0,3}", cp["cell"]), "Use exact chart IDs and a real B-column cell")
    plan = cp | {"slide_id": slide["id"], "source_sha256": original_sha}
    spelling = {}
    for name in ("old","new"):
        raw = plan[name]
        plain = chart.order_number(raw)
        if raw != plain:
            spelling[name] = raw
            plan[name] = plain
    if spelling:
        plan["order_spelling"] = spelling
    old, new = chart.decimal(plan["old"]), chart.decimal(plan["new"])
    need(old != new, "No approved chart value change", "VALUE")
    _, site = chart.find_target(rs, plan)
    root = native.parse(parts[slide["part"]])
    chart_ids = root.xpath("./p:cSld/p:spTree//p:cNvPr[@id=$sid]", namespaces=native.N, sid=plan["shape_id"])
    need(len(chart_ids) == 1 and chart_ids[0].get("hidden") not in ("1","true"), "Ambiguous or hidden chart shape")
    original_chart, _ = chart.target_value(parts, site, plan, "old")
    unit = scope["unit"]
    need(words(unit, 48) and unit == unit.strip(), "An explicit, unchanged unit is required")
    chart_unit(original_chart,unit)
    proof = evidence(args.source_root, scope["evidence"], plan, unit)
    # Deliberately cannot infer authorizations from a generated deck. An
    # independent reader has to list all required native surface locations.
    edits = []
    for role, category, loc in (("visible text","body",slide["part"]),("speaker notes","speaker",slide["notes_part"])):
        rows = scope[category]
        need(isinstance(rows, list) and 1 <= len(rows) <= 20,
             f"Coverage requires at least one reviewed {role} item")
        seen = set()
        for edit in rows:
            scoped_text(edit, unit, old, new, role)
            key = edit["shape_id"], edit["paragraph"]
            need(key not in seen, "Duplicate approved object/paragraph")
            seen.add(key)
            note = category == "speaker"
            before = paragraph(parts, loc, *key, note)
            need(before == edit["before"], f"{role}: original paragraph mismatch", "LOCK")
            edits.append(edit | {"slide_id":slide["id"],"part":"notes" if note else "slide",
                                 "source":proof["file"]+" "+proof["locator"]})
    return Reviewed(original_raw, parts, task_sha, case_sha, scope_sha,
                    scope["case_id"], slide, plan, edits, proof, unit)


def plan_native(rev, middle, parts):
    plan = rev.base_stage(middle)
    # Verify the bound component artifact independently of output/receipt claims.
    need(plan["original_sha256"] == chart.sha(middle) and chart.zipbytes(middle) == parts,
         "Chart-stage payload changed beneath the reviewed text edit", "LOCK")
    changes, _ = native.plan_patch(parts, plan)
    return changes, chart.sha(json.dumps(plan, ensure_ascii=False, sort_keys=True).encode("utf-8"))


def audit(rev, final_raw):
    got = chart.zipbytes(final_raw)
    rs, _ = chart.all_slides(got)
    s = rev.slide
    need(note_binding(got, rs, s["part"]) == s["notes_part"], "Final speaker owner differs", "NOTES_OWNER")

    # Reconstruct the chart-only stage from the actual output by removing exactly
    # the approved slide/notes edits. Do not run the writer or trust an old report.
    expected_touched = {s["part"],s["notes_part"]}
    need(expected_touched <= got.keys(), "Missing native approved body or notes XML")
    mid_parts = got | {key:rev.original[key] for key in expected_touched}
    chart_readback = chart.audit(rev.original, mid_parts, rev.chart_plan)
    middle = to_zip(mid_parts)
    edits, native_plan_sha = plan_native(rev, middle, mid_parts)
    need(edits.keys() == expected_touched, "Coverage is not both approved body and notes")
    allowed = mid_parts | edits
    different = sorted(k for k in set(got) | set(allowed) if got.get(k) != allowed.get(k))
    need(not different, "Final object missing, uncorrected, or changed outside reviewed scope: " +
         ", ".join(different[:8]), "FINAL_READBACK")
    coverage = []
    for edit in rev.edits:
        note = edit["part"] == "notes"
        loc = s["notes_part"] if note else s["part"]
        value = paragraph(got, loc, edit["shape_id"], edit["paragraph"], note)
        need(value == edit["after"], "Native readback does not equal the reviewed new text", "FINAL_READBACK")
        coverage.append({"role":"speaker" if note else "body","page":s["page"],"slide_id":s["id"],"part":loc,
                         "shape_id":edit["shape_id"],"paragraph":edit["paragraph"],
                         "verified_text_sha256":chart.sha(value.encode("utf-8"))})
    _,site = chart.find_target(rs, rev.chart_plan)
    c, idx = chart.target_value(got, site, rev.chart_plan, "new")
    need(c["chart_vals"][idx].text == c["sheet_vals"][idx].text == rev.chart_plan["new"],
         "Final chart and embedded workbook do not carry the approved decimal spelling", "FINAL_READBACK")
    coverage.insert(0, {"role":"chart","page":s["page"],"slide_id":s["id"],"part":site["chart"],
                       "shape_id":site["shape_id"],"sheet":c["sheetname"],"cell":c["keys"][idx],
                       "category":c["cats"][idx],"series":c["series"],"native_unit_labels":chart_unit(c,rev.unit)})
    return {
        "case_id":rev.case,"status":"structural_pass","frozen_scope_sha256":rev.scope_sha,
        "input_case_sha256":rev.case_sha,"input_task_sha256":rev.task_sha,
        "source_evidence":rev.evidence,
        "sha256_chain":{"original":chart.sha(rev.raw),"chart_only_canonical":chart.sha(middle),
                        "bound_native_plan":native_plan_sha,"final":chart.sha(final_raw)},
        "coverage":coverage,"correction":{"old":rev.chart_plan["old"],"new":rev.chart_plan["new"],"unit":rev.unit},
        "changed_original_parts":sorted(n for n in rev.original if rev.original[n] != got[n]),
        "added_parts":sorted(got.keys()-rev.original.keys()),"chart_readback":chart_readback,
        "uncertainty":["Checks only independently enumerated roles and exact local value changes; no scientific inference.",
                       "No visual, rendering, notes playback, complex object or whole-contest claim.",
                       "Human must confirm source interpretation (manual locator is not verified) and complete the original output contract."],
    }


def build(rev):
    chart_stage = chart.patch(rev.original, rev.chart_plan)
    created = [key for key in chart_stage.keys()-rev.original.keys() if key.endswith(".xlsx")]
    need(len(created) == 1, "Expected exactly one cloned workbook")
    chart_stage[created[0]] = to_zip(chart.zipbytes(chart_stage[created[0]], nested=True))
    middle = to_zip(chart_stage)
    native_edits, _ = plan_native(rev, middle, chart_stage)
    return to_zip(chart_stage | native_edits)


def put(path, raw):
    need(path.suffix.lower() == ".pptx" and not os.path.lexists(path), "Choose a new .pptx output", "INPUT")
    # Materialize only a fully audited file. A no-overwrite link publishes the
    # already complete file atomically on the destination filesystem.
    with TemporaryDirectory(prefix=".verified-ppt-", dir=path.parent) as tmp:
        complete = Path(tmp) / "complete.pptx"
        with complete.open("xb") as f:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        os.link(complete, path)


def inspect(raw, parts, args):
    rs, _ = chart.all_slides(parts)
    texts = {s["slide_id"]:s for s in native.catalog(parts)}
    report = chart.inspect(parts)
    for slide in report["slides"]:
        txt = texts[slide["slide_id"]]
        slide["editable_shapes"] = txt["editable_shapes"]
        try:
            note = note_binding(parts, rs, slide["part"])
            node = native.shp(native.parse(parts[note]), notes=True)
            sid = node.find("p:nvSpPr/p:cNvPr", namespaces=native.N).get("id")
            slide["speaker"] = {"part":note,"shape_id":sid,"paragraphs":txt["speaker_body"]}
        except (ValueError,KeyError,TypeError,AttributeError) as exc:
            slide["speaker"] = {"status":"unsupported","reason":str(exc)}
    report["source_sha256"] = chart.sha(raw)
    for name in ("case", "task"):
        f = getattr(args,name)
        if f:
            report[name+"_sha256"] = chart.sha(bounded(f,2_000_000))
    return report


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=("inspect","patch","audit"))
    p.add_argument("original", type=Path)
    for n in ("case","task","scope","source-root","out","actual"):
        p.add_argument("--"+n, type=Path)
    p.add_argument("--scope-sha256", help="SHA-256 captured independently before patching")
    args = p.parse_args()
    try:
        need(native is not None, "lxml is not available for native paragraph checks", "DEPENDENCY")
        need(args.original.suffix.lower() == ".pptx", "The original must be a PPTX file", "INPUT")
        raw = bounded(args.original,35_000_000)
        parts = chart.zipbytes(raw)
        if args.action == "inspect":
            report = inspect(raw,parts,args)
        else:
            review = reviewed(args,raw,parts)
            if args.action == "patch":
                need(args.out and args.actual is None, "Supply --out for patch", "INPUT")
                final = build(review)
                report = audit(review, final)
                put(args.out, final)
            else:
                need(args.actual and args.out is None, "Supply --actual for audit", "INPUT")
                report = audit(review, bounded(args.actual,35_000_000))
        print(json.dumps(report,ensure_ascii=True))
        return 0
    except (ValueError,TypeError,KeyError,IndexError,AttributeError,OSError,BadZipFile) as exc:
        print(json.dumps({"status":"blocked","code":getattr(exc,"code","INPUT_OR_FORMAT"),"detail":str(exc)},ensure_ascii=True))
        return 2
    except Exception as exc:
        if (native is not None and isinstance(exc,native.E.XMLSyntaxError)) or isinstance(exc,chart.E.ParseError):
            print(json.dumps({"status":"blocked","code":"XML","detail":str(exc)},ensure_ascii=True))
            return 2
        raise


if __name__ == "__main__":
    raise SystemExit(main())
