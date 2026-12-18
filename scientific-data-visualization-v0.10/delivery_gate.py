"""Read-only delivery check for the source-mapped scatter candidate.

This is not a platform validator and does not execute delivered code. The
checklist is reviewed outside the producer's output against the actual work
order, before anyone asks this gate for an acceptance verdict.
"""
import argparse
import csv
import hashlib
import io
import json
import math
from pathlib import Path
import re
import sys
import xml.etree.ElementTree as ET


SVG_NS = "{http://www.w3.org/2000/svg}"
FILE_LIMIT = 30_000_000
PIXEL_LIMIT = 12_000_000
BASE_FILES = {"figure.svg", "plot-data.csv", "audit.json", "caption.md"}
HASH = re.compile(r"[a-f0-9]{64}\Z")
FLAT = re.compile(r"[A-Za-z0-9_.-]{1,100}\Z")
N_PATTERN = re.compile(r"\(\s*n\s*=\s*(\d+)\s*\)", flags=re.I)


class CheckError(ValueError):
    def __init__(self, code, detail):
        super().__init__(detail)
        self.code = code


def require(condition, code, detail):
    if not condition:
        raise CheckError(code, detail)


def blob(path, code="FILE", limit=FILE_LIMIT):
    require(path.is_file(), code, f"Missing file: {path.name}")
    require(0 < path.stat().st_size <= limit, code, f"Empty/oversize file: {path.name}")
    data = path.read_bytes()
    require(0 < len(data) <= limit, code, f"Empty/oversize file: {path.name}")
    return data


def sha(data):
    return hashlib.sha256(data).hexdigest()


def unique(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, "JSON", f"Duplicate key: {key}")
        result[key] = value
    return result


def reject_constant(value):
    raise CheckError("JSON", f"Non-JSON value: {value}")


def parse(data):
    obj = json.loads(
        data.decode("utf-8-sig"), object_pairs_hook=unique, parse_constant=reject_constant
    )
    require(isinstance(obj, dict), "JSON", "Expected one JSON object")
    return obj


def own_file(output, name):
    require(
        isinstance(name, str) and FLAT.fullmatch(name) and name not in {".", ".."},
        "PATH", f"Artifact must be one plain filename: {name!r}",
    )
    path = output / name
    require(not path.is_symlink() and path.resolve().parent == output, "PATH",
            f"Linked or out-of-directory artifact: {name}")
    return path


def pin_input(path, sha_expected, output):
    resolved = path.resolve(strict=True)
    require(resolved != output and output not in resolved.parents, "TRUST_BOUNDARY",
            f"Original input and checklist belong outside output: {path.name}")
    data = blob(resolved, "INPUT")
    if sha_expected is not None:
        require(isinstance(sha_expected, str) and HASH.fullmatch(sha_expected)
                and sha_expected == sha(data), "INPUT_HASH",
                f"Reviewed SHA-256 does not match original {path.name}")
    return data


def list_of_strings(value, key, allow_empty=False):
    require(
        isinstance(value, list) and (bool(value) or allow_empty)
        and all(isinstance(item, str) and item for item in value)
        and len(set(value)) == len(value), "CHECKLIST",
        f"{key} must be a {'possibly empty' if allow_empty else 'nonempty'} list of unique strings",
    )
    return list(value)


def lookup(obj, pointer):
    require(pointer.startswith("/") and not re.search(r"~(?![01])", pointer),
            "CHECKLIST", f"Invalid JSON pointer: {pointer}")
    for component in pointer[1:].split("/"):
        field = component.replace("~1", "/").replace("~0", "~")
        if isinstance(obj, dict) and field in obj:
            obj = obj[field]
        elif isinstance(obj, list) and re.fullmatch(r"0|[1-9][0-9]{0,9}", field) and int(field) < len(obj):
            obj = obj[int(field)]
        else:
            raise CheckError("RESULT_FIELDS", f"Required result field missing: {pointer}")
    require(obj is not None and (not isinstance(obj, str) or bool(obj.strip())),
            "RESULT_FIELDS", f"Required result field has no value: {pointer}")
    return obj


def label(axis):
    require(isinstance(axis, dict), "REPLAY", "Expected a bound axis in the replay spec")
    title, unit, scale = axis.get("label"), axis.get("unit"), axis.get("scale", "linear")
    require(isinstance(title, str) and title.strip() and isinstance(unit, str) and unit.strip()
            and scale in {"linear", "log10"}, "REPLAY", "Axis label, unit and scale must be bound")
    return (
        f"{title}{'' if unit == '1' else ' (' + unit + ')'}"
        f"{' [log10 scale]' if scale == 'log10' else ''}"
    )


def read_mapping(raw):
    fields = [
        "source_row", "x_raw", "y_raw", "group", "x_numeric", "y_numeric", "disposition", "reason"
    ]
    seen = set()
    count = {"plotted": 0, "not_plotted": 0}
    reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
    require(reader.fieldnames == fields, "MAPPING", "Unexpected plot-data.csv columns")
    for record in reader:
        require(None not in record and all(record[k] is not None for k in fields),
                "MAPPING", "Malformed source row")
        row, state, reason = record["source_row"], record["disposition"], record["reason"]
        require(bool(row) and row not in seen and state in count
                and bool(reason.strip()) == (state == "not_plotted"), "MAPPING",
                f"Unmapped or duplicate row: {row!r}")
        seen.add(row)
        count[state] += 1
    return count


def check_caption(raw, spec, plotted, not_plotted):
    """v0.2 caption convention only, not an arbitrary prose/label grader."""
    text = raw.decode("utf-8-sig")
    require(N_PATTERN.findall(text) == [str(plotted)], "CAPTION", "Missing/wrong plotted n")
    require([str(not_plotted)] ==
            re.findall(r"(\d+)\s+source records were not plotted\b", text, re.I),
            "CAPTION", "Missing/wrong count of omitted source records")
    expected = f"Scatterplot of {label(spec.get('x'))} vs {label(spec.get('y'))}."
    require(expected in text, "CAPTION", "Caption axes, unit, or log scale differ from the binding")
    require(bool(spec.get("title")) and text.split("\n", 1)[0].strip() == spec["title"],
            "CAPTION", "Caption title differs from the binding")


def svg_aspect(raw):
    upper = raw.upper()
    require(b"<!DOCTYPE" not in upper and b"<!ENTITY" not in upper, "SVG", "Unexpected XML declaration")
    node = ET.fromstring(raw)
    require(node.tag == SVG_NS + "svg", "SVG", "Editable figure must be SVG")
    box = node.get("viewBox", "").split()
    require(len(box) == 4, "SVG", "Missing SVG viewBox")
    x, y, width, height = (float(v) for v in box)
    require(all(math.isfinite(v) for v in (x, y, width, height))
            and width > 0 and height > 0, "SVG", "Invalid SVG aspect")
    return height / width, node


def check_png(svg_raw, image_raw, report, requirement):
    """Check current bytes, not just metadata copied out of preview-audit.json."""
    try:
        from PIL import Image
    except ImportError as exc:
        raise CheckError("PNG_DEPENDENCY", "Pillow required for PNG read-back") from exc

    if requirement is not None:
        require(isinstance(requirement, dict) and set(requirement) == {"width_mm", "dpi", "min_pt"},
                "CHECKLIST", "PNG requirement needs width_mm, dpi and min_pt")
        require(all(type(v) in (int, float) and math.isfinite(v) and v > 0
                    for v in requirement.values()), "CHECKLIST", "Invalid reviewed PNG limits")
        width_mm, dpi, min_pt = (requirement[k] for k in ("width_mm", "dpi", "min_pt"))
    else:
        # An unsolicited optional PNG must still be decodable and correspond to the evidence.
        width_mm, dpi, min_pt = report.get("target_width_mm"), None, None
        require(type(width_mm) in (int, float) and math.isfinite(width_mm) and width_mm > 0,
                "PNG_REPORT", "Invalid optional PNG width declaration")
    require(sha(svg_raw) == report.get("source_svg_sha256"), "PNG_LINK", "SVG hash differs from PNG evidence")
    require(sha(image_raw) == report.get("png_sha256"), "PNG_LINK", "PNG hash differs from recorded export")

    aspect, svg = svg_aspect(svg_raw)
    try:
        with Image.open(io.BytesIO(image_raw), formats=("PNG",)) as img:
            width, height = img.size
            require(width > 0 and height > 0 and width * height <= PIXEL_LIMIT, "PNG_READBACK",
                    "Invalid or excessive PNG dimensions")
            require(not getattr(img, "is_animated", False), "PNG_READBACK",
                    "Expected a static PNG")
            img.verify()
        with Image.open(io.BytesIO(image_raw), formats=("PNG",)) as img:
            img.load()
            rgba = img.convert("RGBA")
            image = Image.new("RGBA", img.size, "white")
            image.alpha_composite(rgba)
            ext = image.convert("RGB").getextrema()
            read_dpi = img.info.get("dpi")
            require(any(lo != hi for lo, hi in ext), "PNG_READBACK", "Uniform/empty figure")
    except (OSError, SyntaxError, Image.DecompressionBombError) as exc:
        raise CheckError("PNG_READBACK", f"PNG read-back failed: {exc}") from exc
    require(read_dpi is not None and len(read_dpi) == 2
            and all(math.isfinite(v) and v > 0 for v in read_dpi), "PNG_READBACK", "No valid DPI in PNG")
    require(abs(height - round(width * aspect)) <= 1, "PNG_READBACK", "PNG aspect disagrees with SVG")
    require(report.get("png_pixels") == [width, height] and report.get("dpi") == list(read_dpi),
            "PNG_REPORT", "Recorded pixel size/DPI differ from the actual PNG")
    actual_mm = width * 25.4 / read_dpi[0]
    if dpi is not None:
        require(max(abs(v - dpi) for v in read_dpi) <= 0.1, "PNG_DPI", "PNG DPI below/different from target")
        require(abs(width - round(width_mm * dpi / 25.4)) <= 1 and
                abs(report.get("target_width_mm", 0) - width_mm) <= 0.001,
                "PNG_WIDTH", "PNG output width differs from reviewed specification")
    require(abs(actual_mm - width_mm) <= max(0.1, 25.4 / read_dpi[0]), "PNG_WIDTH",
            "Measured physical width differs from stated width")
    require(type(report.get("actual_width_mm")) in (float, int)
            and abs(report["actual_width_mm"] - actual_mm) <= 0.01, "PNG_REPORT",
            "Physical width evidence differs from measurements")
    widths = svg.get("viewBox").split()
    fonts = [float(node.attrib["font-size"]) for node in svg.iter(SVG_NS + "text")
             if "font-size" in node.attrib]
    require(fonts and all(math.isfinite(v) and v > 0 for v in fonts),
            "SVG", "No valid SVG text nominal size")
    effective_pt = min(fonts) * (width / float(widths[2])) * 72.0 / read_dpi[0]
    nominal_pt = report.get("min_nominal_text_pt")
    # Generator versions may use target widths, read-back widths, or integer glyph rounding.
    # Check the stricter of the measured SVG nominal size and claimed size, not excessive precision.
    require(type(nominal_pt) in (int, float) and math.isfinite(nominal_pt) and nominal_pt > 0,
            "PNG_REPORT", "No valid nominal text-size evidence")
    if min_pt is not None:
        require(min(nominal_pt, effective_pt) >= min_pt, "PNG_FONT",
                "Nominal figure text is below the reviewed threshold")
    return {"pixels": [width, height], "dpi": list(read_dpi), "width_mm": actual_mm,
            "min_svg_nominal_pt": round(effective_pt, 4)}


def verify(case_path, task_path, source_path, plan_path, output):
    require(not output.is_symlink() and output.is_dir(), "PATH", "Expected an output directory")
    output = output.resolve(strict=True)
    plan = parse(pin_input(plan_path, None, output))
    require(plan.get("profile") == "source-mapped-scatter-delivery-v1", "CHECKLIST",
            "Unsupported acceptance checklist, no schema inferred")
    for digest in ("case_sha256", "task_sha256", "source_sha256"):
        require(isinstance(plan.get(digest), str) and HASH.fullmatch(plan[digest]),
                "CHECKLIST", f"Missing original-input SHA-256: {digest}")

    case = parse(pin_input(case_path, plan["case_sha256"], output))
    pin_input(task_path, plan["task_sha256"], output)
    source_hash = sha(pin_input(source_path, plan["source_sha256"], output))
    case_id = case.get("case_id")
    require(isinstance(case_id, str) and case_id.strip() and "output_contract" in case
            and isinstance(case["output_contract"], (dict, list, str)) and case["output_contract"],
            "CASE", "Original case_id and nonempty output_contract required")
    result_pointers = list_of_strings(plan.get("required_result_fields"), "required_result_fields")
    require(plan.get("contract_mode") in {"reviewed-checklist", "object-required"},
            "CHECKLIST", "Review unknown output_contract before choosing an interpretation")
    if plan["contract_mode"] == "object-required":
        contract = case["output_contract"]
        require(isinstance(contract, dict) and contract.get("type") == "object"
                and isinstance(contract.get("properties"), dict), "CHECKLIST",
                "This reviewed mode only understands an explicit result-object contract")
        keys = list_of_strings(contract.get("required"), "case.output_contract.required")
        result_pointers.extend("/" + key.replace("~", "~0").replace("/", "~1") for key in keys)

    replay = plan.get("replay", {})
    require(isinstance(replay, dict) and set(replay) == {"spec", "scripts", "instructions"}
            and isinstance(replay["spec"], str) and replay["spec"].endswith(".json")
            and isinstance(replay["instructions"], str), "CHECKLIST",
            "Specify the reviewed binding, reproducible scripts, and rerun instructions")
    scripts = list_of_strings(replay["scripts"], "replay.scripts")
    require(all(name.endswith(".py") for name in scripts), "CHECKLIST",
            "This profile statically checks Python reproduction scripts only")
    require("png" in plan, "CHECKLIST", "Explicitly state PNG object or null if not required")
    require(set(plan) <= {"profile", "case_sha256", "task_sha256", "source_sha256", "contract_mode",
                         "required_result_fields", "required_artifacts", "replay", "png"},
            "CHECKLIST", "Unknown field in acceptance checklist")

    result = parse(blob(own_file(output, "result.json"), "RESULT"))
    require(result.get("case_id") == case_id, "CASE_ID", "result.json case_id differs from the original work order")
    require(result.get("status") in {"ok", "review"}, "RESULT_STATUS",
            "This candidate must report ok or review, not failed/partial")
    for pointer in dict.fromkeys(result_pointers):
        lookup(result, pointer)
    require(isinstance(result.get("uncertainty"), str) and bool(result["uncertainty"].strip()),
            "RESULT_FIELDS", "Uncertainty must be stated")
    listed = set(list_of_strings(result.get("artifacts"), "result.artifacts"))
    required = BASE_FILES | {replay["spec"], replay["instructions"], *scripts} | set(
        list_of_strings(plan.get("required_artifacts"), "required_artifacts", allow_empty=True)
    )
    require({"figure.png", "preview-audit.json"}.isdisjoint(required) or plan["png"] is not None,
            "CHECKLIST", "Required PNG artifacts need explicit reviewed PNG constraints")
    png_paths = {"figure.png", "preview-audit.json"}
    png_present = bool(
        png_paths & listed
        or any(own_file(output, name).exists() for name in png_paths)
    )
    needs_png = plan["png"] is not None or png_present
    if needs_png:
        required |= png_paths
    required.discard("result.json")
    for name in sorted(required | listed):
        path = own_file(output, name)
        require(path.is_file() and path.stat().st_size > 0, "MISSING_ARTIFACT", f"File missing/empty: {name}")
    require(required <= listed, "UNLISTED_ARTIFACT",
            f"Required artifact missing from result.json: {', '.join(sorted(required - listed))}")

    binding_raw = blob(own_file(output, replay["spec"]), "REPLAY")
    spec = parse(binding_raw)
    require(spec.get("case_id") == case_id, "CASE_ID", "Replay spec case differs from the work order")
    for script in scripts:
        # Compile syntax to an AST/code object; never import or execute an artifact.
        try:
            compile(blob(own_file(output, script), "REPLAY"), script, "exec")
        except (SyntaxError, ValueError) as exc:
            raise CheckError("REPLAY", f"Unusable script: {script}") from exc
    doc = blob(own_file(output, replay["instructions"]), "REPLAY").decode("utf-8-sig")
    require(replay["spec"] in doc and all(script in doc for script in scripts), "REPLAY",
            "Replay instructions do not name all the shipped scripts and binding")
    counts = read_mapping(blob(own_file(output, "plot-data.csv"), "MAPPING"))
    audit = parse(blob(own_file(output, "audit.json"), "AUDIT"))
    n, bad = counts["plotted"], counts["not_plotted"]
    expected = {"plotted_rows": n, "not_plotted": bad, "input_rows": n + bad}
    require(n > 0 and all(type(audit.get(k)) is int and audit[k] == v for k, v in expected.items()),
            "AUDIT", "Row counts disagree between mapping and audit")
    require(audit.get("source_sha256") == source_hash and audit.get("spec_sha256") == sha(binding_raw),
            "AUDIT", "Audit belongs to a different source or replay spec")
    sources = result.get("sources", [])
    require(isinstance(sources, list) and
            any(isinstance(v, dict) and v.get("sha256") == source_hash and v.get("path") == source_path.name
                for v in sources), "RESULT_SOURCE", "result.json does not bind this original source")
    changes = result.get("change_log")
    require(isinstance(changes, dict) and type(changes.get("not_plotted")) is int
            and changes["not_plotted"] == bad, "RESULT_COUNTS",
            "Result change_log count differs from mapping")
    check_caption(blob(own_file(output, "caption.md"), "CAPTION"), spec, n, bad)
    svg_raw = blob(own_file(output, "figure.svg"), "SVG")
    _, svg = svg_aspect(svg_raw)
    marks = svg.find(f"./{SVG_NS}g[@id='observations']")
    require(marks is not None and len(marks) == n, "SVG", "Number of SVG observations differs from mapping")
    png = None
    if needs_png:
        png = check_png(svg_raw, blob(own_file(output, "figure.png"), "PNG"),
                        parse(blob(own_file(output, "preview-audit.json"), "PNG_REPORT")),
                        plan["png"])
    return {
        "ok": True, "status": "local_checks_passed", "case_id": case_id,
        "plotted": n, "not_plotted": bad, "checked_result_fields": sorted(set(result_pointers)),
        "checked_artifacts": sorted(required | listed), "png": png,
        "limitations": [
            "Reviewed local checklist, not official schema or judging; check remaining constraints in the original task.",
            "Artifact/script presence is not an executed replay or scientific validity.",
            "PNG decoded and hashes cross-checked; this is not an independent pixel-for-pixel render.",
        ],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("case", "task", "source", "checklist", "output"):
        parser.add_argument("--" + name, required=True, type=Path)
    args = parser.parse_args()
    try:
        data = verify(args.case, args.task, args.source, args.checklist, args.output)
    except CheckError as exc:
        data = {"ok": False, "code": exc.code, "detail": str(exc)}
    except (OSError, ValueError, TypeError, OverflowError, csv.Error, ET.ParseError) as exc:
        data = {"ok": False, "code": "INVALID", "detail": str(exc)}
    print(json.dumps(data, ensure_ascii=True, allow_nan=False))
    return 0 if data["ok"] else 2


if __name__ == "__main__":
    sys.exit(main())
