"""Traceable count histogram for a work order with explicit equal-width bin edges.

Usage: python -B histogram.py {render,verify} SOURCE SPEC OUTPUT
This module is offline, uses only the Python standard library, and never edits SOURCE.
"""
import argparse
from bisect import bisect_right
from collections import Counter
import csv
from dataclasses import dataclass
from decimal import Context, Decimal, InvalidOperation, localcontext
from fractions import Fraction
import hashlib
from io import StringIO
import json
import math
import sqlite3
from pathlib import Path
import re
import sys
from textwrap import wrap
import xml.etree.ElementTree as ET


SVG = "http://www.w3.org/2000/svg"
ET.register_namespace("", SVG)
NUMERIC = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
COORD = re.compile(r"-?[0-9]{1,5}(?:\.[0-9]{1,5})?")
CLOSURE = "left_closed_right_open_except_final_right_closed"
MAX_SOURCE = 16 * 1024 * 1024
MAX_ROWS = 20000
ROW_HEADER = ("source_record", "source_id", "raw_value", "status", "bin", "reason")


@dataclass(frozen=True)
class Spec:
    case_id: str
    title: str
    column: str
    axis_label: str
    unit: str
    missing: frozenset
    edges: tuple
    row_id: str | None
    input_format: str
    width_mm: int
    sqlite: dict | None = None

    @property
    def x_title(self):
        return self.axis_label if self.unit == "1" else f"{self.axis_label} ({self.unit})"


def read_bytes(path, limit):
    with path.open("rb") as handle:
        data = handle.read(limit + 1)
    if len(data) > limit:
        raise ValueError(f"{path.name} exceeds supported limits ({limit} bytes)")
    return data


def digest(data):
    return hashlib.sha256(data).hexdigest()


def unique_object(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key!r}")
        result[key] = value
    return result


def reject_constant(name):
    raise ValueError("JSON numbers must be finite")


def only_keys(obj, required, optional=()):
    if not isinstance(obj, dict) or not set(required) <= obj.keys():
        raise ValueError(f"expected object with fields: {', '.join(required)}")
    unknown = obj.keys() - set(required) - set(optional)
    if unknown:
        raise ValueError(f"unsupported binding field(s): {', '.join(sorted(unknown))}")


def short_text(value, name, limit=120):
    if (not isinstance(value, str) or not value.strip() or len(value) > limit
        or any(not (32 <= ord(c) <= 0xD7FF or 0xE000 <= ord(c) <= 0xFFFD
                        or 0x10000 <= ord(c) <= 0x10FFFF) for c in value)):
        raise ValueError(f"{name} requires nonempty single-line text (max {limit} characters)")
    return value


def parse_number(value):
    value = value.strip()
    if value.casefold().lstrip("+-") in {"inf", "infinity", "nan", "snan"}:
        return None, "non_finite"
    if len(value) > 512:
        return None, "numeric_limit"
    if not NUMERIC.fullmatch(value):
        return None, "not_numeric"
    try:
        return Decimal(value), ""
    except InvalidOperation:
        return None, "numeric_limit"


def load_spec(raw):
    obj = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique_object,
                     parse_float=Decimal, parse_constant=reject_constant)
    only_keys(obj, ("case_id", "title", "x", "bin_edges"), ("row_id", "input_format", "width_mm", "sqlite"))
    x = obj["x"]
    only_keys(x, ("column", "label", "unit"), ("missing",))
    missing = x.get("missing", [""])
    if not isinstance(missing, list) or any(not isinstance(t, str) for t in missing):
        raise ValueError("x.missing must list exact, trimmed string tokens")
    raw_edges = obj["bin_edges"]
    if not isinstance(raw_edges, list) or not 2 <= len(raw_edges) <= 65:
        raise ValueError("bin_edges requires 2–65 explicit numeric edges")
    edges = []
    for value in raw_edges:
        if type(value) not in (str, int, Decimal):
            raise ValueError("each bin edge must be a decimal number or numeric string")
        number, reason = parse_number(str(value))
        if reason or (number and (len(number.as_tuple().digits) > 64
                                  or not -80 <= number.adjusted() <= 80)):
            raise ValueError("bin edges must be finite with ≤64 significant digits and adjusted exponent in [-80, 80]")
        edges.append(number or Decimal(0))
    # At these input limits an edge subtraction requires at most 225 significant digits.
    with localcontext(Context(prec=250)):
        widths = [right - left for left, right in zip(edges, edges[1:])]
        if widths[0] <= 0 or any(v != widths[0] for v in widths):
            raise ValueError("bin edges must be strictly increasing and exactly equal-width")
    row_id = short_text(obj["row_id"], "row_id") if "row_id" in obj else None
    fmt = obj.get("input_format", "csv")
    info = None
    if fmt == "sqlite":
        if row_id is not None:
            raise ValueError("SQLite row_id belongs in sqlite binding")
        info = obj.get("sqlite")
        only_keys(info, ("table", "row_id", "value_storage"), ("real_places", "precision_source"))
        for key in ("table", "row_id"):
            short_text(info[key], "sqlite." + key)
        if info["row_id"] == x["column"] or info["value_storage"] not in ("integer", "text", "real"):
            raise ValueError("SQLite primary key and bound measurement must differ; declare measurement storage")
        if info["value_storage"] == "real":
            if type(info.get("real_places")) is not int or not 0 <= info["real_places"] <= 24:
                raise ValueError("SQLite REAL requires explicitly approved decimal places")
            short_text(info.get("precision_source"), "sqlite.precision_source", 500)
        elif "real_places" in info or "precision_source" in info:
            raise ValueError("REAL precision binding only applies to REAL measurements")
        row_id = info["row_id"]
    elif fmt not in ("csv", "tsv") or "sqlite" in obj:
        raise ValueError("input_format requires csv, tsv or a declared sqlite binding")
    width = obj.get("width_mm", 165)
    if type(width) is not int or not 85 <= width <= 210:
        raise ValueError("width_mm must be an integer in [85, 210]")
    return Spec(short_text(obj["case_id"], "case_id", 64),
                short_text(obj["title"], "title"),
                short_text(x["column"], "x.column"),
                short_text(x["label"], "x.label"),
                short_text(x["unit"], "x.unit", 24),
                frozenset(v.strip() for v in missing), tuple(edges), row_id, fmt, width, info)


def decimal_text(value):
    if not value:
        return "0"
    with localcontext(Context(prec=250)):
        n = value.normalize()
    plain, sci = format(n, "f"), str(n)
    return plain if len(plain) <= max(9, len(sci)) else sci


def fast_bin(edges, value):
    return min(bisect_right(edges, value), len(edges) - 1)


def scan_bin(edges, value):
    for i in range(1, len(edges)):
        if edges[i - 1] <= value < edges[i] or (i == len(edges) - 1 and value == edges[i]):
            return i
    raise ValueError("in-range observation did not map to an interval")


def classify(raw, spec, choose_bin):
    if raw.strip() in spec.missing:
        return None, "missing"
    value, reason = parse_number(raw)
    if reason:
        return None, reason
    if value < spec.edges[0]:
        return None, "below_range"
    if value > spec.edges[-1]:
        return None, "above_range"
    return choose_bin(spec.edges, value), ""


def observations(raw, spec, choose_bin):
    reader = csv.reader(StringIO(raw.decode("utf-8-sig"), newline=""), strict=True,
                        delimiter="," if spec.input_format == "csv" else "\t")
    header = next(reader, [])
    if (not header or any(not c for c in header) or len(set(header)) != len(header)
        or spec.column not in header or (spec.row_id is not None and spec.row_id not in header)):
        raise ValueError("source header is missing, nonunique, or does not contain the bound fields")
    xi = header.index(spec.column)
    ri = header.index(spec.row_id) if spec.row_id is not None else None
    rows, seen = [], set()
    counts = [0] * (len(spec.edges) - 1)
    for ordinal, row in enumerate(reader, 1):
        if ordinal > MAX_ROWS:
            raise ValueError("source exceeds supported row count")
        if len(row) != len(header):
            raise ValueError(f"source record {ordinal} has an unexpected number of fields")
        row_id = str(ordinal) if ri is None else row[ri]
        if not row_id.strip() or row_id in seen:
            raise ValueError(f"source record {ordinal} has empty or duplicate source ID")
        seen.add(row_id)
        value = row[xi]
        bin_id, reason = classify(value, spec, choose_bin)
        if bin_id is not None:
            counts[bin_id - 1] += 1
        rows.append((ordinal, row_id, value, "unplotted" if reason else "plotted",
                     bin_id if bin_id is not None else "", reason))
    return counts, rows


def sqlite_decimal(value, places):
    if not math.isfinite(value):
        raise ValueError("non-finite SQLite REAL")
    scale = 10 ** places
    exact = Fraction.from_float(value) * scale
    nearest = round(exact)
    matches = [n for n in range(nearest - 1, nearest + 2)
               if float(Fraction(n, scale)).hex() == value.hex()]
    if len(matches) != 1:
        raise ValueError("SQLite REAL has no unique round-trip point on the approved decimal grid")
    n = matches[0]
    sign = "-" if n < 0 else ""
    whole, part = divmod(abs(n), scale)
    return sign + str(whole) + (f".{part:0{places}d}" if places else "")


def sqlite_observations(raw, spec, choose_bin):
    if raw[:16] != b"SQLite format 3\x00" or raw[18:20] != b"\x01\x01":
        raise ValueError("SQLite binding requires a standalone SQLite snapshot in rollback-journal format")
    info = spec.sqlite
    db = sqlite3.connect(":memory:")
    def ident(value):
        return '"' + value.replace('"', '""') + '"'
    try:
        if not hasattr(db, "deserialize"):
            raise ValueError("native SQLite histogram requires Python 3.11+ with SQLite deserialize")
        db.deserialize(raw)
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        matching = [r for r in db.execute("PRAGMA table_list")
                    if r[0] == "main" and r[1] == info["table"] and r[2] == "table"]
        if len(matching) != 1 or info["table"].lower().startswith("sqlite_"):
            raise ValueError("SQLite source requires an exact ordinary table, not a view or a system table")
        t = ident(info["table"])
        columns = db.execute(f"PRAGMA main.table_xinfo({t})").fetchall()
        primary = [r[1] for r in columns if r[5] > 0]
        measured = [r for r in columns if r[1] == spec.column and r[6] == 0]
        if primary != [spec.row_id] or len(measured) != 1:
            raise ValueError("SQLite source requires the bound single-column primary key and an ordinary measurement")
        k, x = ident(spec.row_id), ident(spec.column)
        observed = db.execute(f"SELECT {k}, {x}, typeof({k}), typeof({x}) "
                              f"FROM main.{t} ORDER BY {k} COLLATE BINARY LIMIT ?", (MAX_ROWS + 1,)).fetchall()
    except sqlite3.Error as exc:
        raise ValueError(f"SQLite snapshot read failed: {exc}") from None
    finally:
        db.close()
    if len(observed) > MAX_ROWS:
        raise ValueError("SQLite source exceeds supported row count")
    key_types = {r[2] for r in observed}
    if len(key_types) != 1 or not (key_types <= {"integer", "text"}):
        raise ValueError("SQLite source primary key must be nonempty and one of INTEGER or TEXT, not mixed")
    counts = [0] * (len(spec.edges) - 1)
    rows, seen = [], set()
    for ordinal, (key, value, key_type, storage) in enumerate(observed, 1):
        sid = str(key)
        if not sid.strip() or sid in seen:
            raise ValueError(f"SQLite source record {ordinal} has empty or duplicate source ID")
        seen.add(sid)
        float_hex = ""
        if storage == "null":
            number, bin_id, reason = "", None, "missing"
        else:
            if storage != info["value_storage"]:
                raise ValueError(f"SQLite measurement storage differs from declaration at key {sid!r}")
            try:
                number = sqlite_decimal(value, info["real_places"]) if storage == "real" else str(value)
            except (ValueError, OverflowError) as exc:
                raise ValueError(f"{exc} at key {sid!r}") from None
            if storage == "real":
                float_hex = value.hex()
            bin_id, reason = classify(number, spec, choose_bin)
        if bin_id is not None:
            counts[bin_id - 1] += 1
        rows.append((ordinal, sid, number, "unplotted" if reason else "plotted",
                     bin_id if bin_id is not None else "", reason, key_type, storage, float_hex))
    return counts, rows


def count_axis(counts):
    max_count = max(1, max(counts))
    rough = (max_count + 4) // 5
    decade = 10 ** (len(str(rough)) - 1)
    step = next(m * decade for m in (1, 2, 5, 10) if m * decade >= rough)
    y_max = ((max_count + step - 1) // step) * step
    return y_max, list(range(0, y_max + 1, step))


def layout(spec, counts):
    # One viewBox unit is exactly 0.25mm. The smallest nominal font is 10 units ≈ 7.09pt.
    w = 4 * spec.width_mm
    y_max, yticks = count_axis(counts)
    texts = [decimal_text(v) for v in spec.edges]
    # Reserve generous character bounds rather than guessing a user's font metrics.
    half_widths = [Fraction(11 * len(s), 2) for s in texts]
    left = max(30 + 10 * len(str(y_max)), int(half_widths[0]) + 12)
    right = w - max(15, int(half_widths[-1]) + 12)
    if right - left < 92:
        raise ValueError("exact edge labels do not fit at this physical width")
    title = wrap(spec.title, max(4, (w - left - 15) // 16))
    x_label = wrap(spec.x_title, max(4, (right - left) // 13))
    top = 31 + 18 * len(title)
    bottom = top + max(157, w // 2)
    nbins = len(counts)
    x = [left + Fraction((right - left) * i, nbins) for i in range(nbins + 1)]
    for stride in range(1, nbins + 1):
        ix = [*range(0, nbins, stride), nbins]
        if all(x[b] - x[a] >= half_widths[a] + half_widths[b] + 4
               for a, b in zip(ix, ix[1:])):
            break
    else:
        raise ValueError("exact endpoint labels do not fit; choose a wider figure")
    return w, bottom + 34 + 15 * len(x_label), left, top, right, bottom, y_max, yticks, ix, title, x_label


def element(parent, tag, attrs=None, text=None):
    node = ET.SubElement(parent, f"{{{SVG}}}{tag}", attrs or {})
    node.text = text
    return node


def geom(value):
    # Only presentation coordinates are rounded. Source values and edges remain exact.
    value = Fraction(value)
    with localcontext(Context(prec=32)):
        return f"{Decimal(value.numerator) / Decimal(value.denominator):.5f}"


def make_svg(spec, counts, total, layout_values):
    w, h, l, t, r, b, ymax, yticks, ix, title, labels = layout_values
    root = ET.Element(f"{{{SVG}}}svg",
        {"viewBox": f"0 0 {w} {h}", "width": f"{spec.width_mm}mm", "height": f"{geom(Fraction(h, 4))}mm",
         "role": "img", "aria-labelledby": "figure-title figure-desc",
         "font-family": "Arial, 'Noto Sans CJK SC', 'Microsoft YaHei', sans-serif"})
    element(root, "title", {"id": "figure-title"}, spec.title)
    element(root, "desc", {"id": "figure-desc"},
            f"Equal-width histogram of {spec.x_title}. {sum(counts)} in range of {total} source records. "
            "The final interval includes its right endpoint. Exact values and sources are linked by bin number.")
    element(root, "rect", {"width": str(w), "height": str(h), "fill": "white"})

    def label(x, y, text, size, **other):
        return element(root, "text",
            {"x": geom(x), "y": geom(y), "font-size": str(size), "fill": "#20303d", **other}, text)

    def line(x1, y1, x2, y2, color, **other):
        return element(root, "line", {"x1": geom(x1), "y1": geom(y1), "x2": geom(x2), "y2": geom(y2),
                                      "stroke": color, **other})

    for i, line_text in enumerate(title):
        label(l, 19 + 18 * i, line_text, 14, **{"font-weight": "bold"})
    label(l, t - 10, f"{sum(counts)} in range · {total - sum(counts)} excluded", 10)
    for i in yticks:
        y = b - Fraction((b - t) * i, ymax)
        line(l, y, r, y, "#dde4e9")
        label(l - 7, y + 3, str(i), 10, **{"text-anchor": "end", "data-y-tick": str(i)})
    bars = element(root, "g", {"id": "bins", "data-y-max": str(ymax)})
    for i, n in enumerate(counts):
        span = Fraction(r - l, len(counts))
        x0, x1 = l + i * span, l + (i + 1) * span
        height = Fraction((b - t) * n, ymax)
        number, low, high = str(i + 1), decimal_text(spec.edges[i]), decimal_text(spec.edges[i + 1])
        closed = i == len(counts) - 1
        rect = element(bars, "rect", {"x": geom(x0), "width": geom(x1 - x0),
            "y": geom(b - height), "height": geom(height), "fill": "#437c9e",
            "stroke": "#244f68", "stroke-width": "0.65",
            "data-bin": number, "data-count": str(n), "data-low": low, "data-high": high,
            "data-right-closed": str(closed).lower()})
        element(rect, "title", {}, f"Bin {number}: [{low}, {high}{']' if closed else ')'}, count {n}")
    line(l, b, r, b, "#354550", id="x-axis")
    line(l, b, l, t, "#354550", id="y-axis")
    for i in ix:
        x = l + Fraction((r - l) * i, len(counts))
        line(x, b, x, b + 4, "#354550")
        label(x, b + 17, decimal_text(spec.edges[i]), 10, **{"text-anchor": "middle", "data-edge-index": str(i)})
    for i, s in enumerate(labels):
        label(Fraction(l + r, 2), b + 34 + i * 15, s, 11, **{"text-anchor": "middle"})
    mid = Fraction(t + b, 2)
    label(16, mid, "Count", 11,
          transform=f"rotate(-90 16 {geom(mid)})", **{"text-anchor": "middle"})
    if not sum(counts):
        label(Fraction(l + r, 2), mid, "No in-range observations", 11, **{"text-anchor": "middle"})
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def csv_data(header, rows):
    buf = StringIO(newline="")
    writer = csv.writer(buf, lineterminator="\r\n")
    writer.writerow(header)
    writer.writerows(rows)
    return buf.getvalue().encode("utf-8")


def artifacts(spec, source, binding, counts, rows, layout_values):
    n = sum(counts)
    excluded = [row for row in rows if row[5]]
    edges = [decimal_text(v) for v in spec.edges]
    bins = [(i + 1, edges[i], edges[i + 1], str(i == len(counts) - 1).lower(), count)
            for i, count in enumerate(counts)]
    audit = {"case_id": spec.case_id, "source_sha256": digest(source), "spec_sha256": digest(binding),
             "source_records": len(rows), "plotted": n, "unplotted": len(excluded),
             "bin_edges": edges, "closure": CLOSURE, "y_measure": "count", "width_mm": spec.width_mm,
             "row_id_column": spec.row_id, "unplotted_by_reason": dict(Counter(row[5] for row in excluded))}
    caption = (f"{spec.title}\n\nHistogram of {spec.x_title}. Bars show observed counts, not a density. "
               f"{n} of {len(rows)} source records are plotted; {len(excluded)} are not plotted. "
               "Equal-width bins use [left, right), except the final bin includes the right edge. "
               "No records were imputed, transformed or discarded from the audit. "
               "See bins.csv and row-map.csv for exact counts and source records; "
               "unplotted.csv states why each unplotted record was omitted from the chart.\n")
    header = ROW_HEADER
    if spec.sqlite:
        audit["sqlite_binding"] = spec.sqlite
        audit["sqlite_value_identity"] = {"ordinal_basis": "primary key binary order",
                                           "raw_value_for_real": "uniquely round-tripped decimal grid text, not original measurement text"}
        header += ("sqlite_key_type", "sqlite_value_type", "sqlite_real_hex")
        caption += ("The source is a standalone SQLite snapshot. REAL values, if any, "
                    "use explicitly declared decimal precision and retain original binary storage evidence.\n")
    return {
        "figure.svg": make_svg(spec, counts, len(rows), layout_values),
        "bins.csv": csv_data(("bin", "left", "right", "right_inclusive", "count"), bins),
        "row-map.csv": csv_data(header, rows),
        "unplotted.csv": csv_data(header, excluded),
        "caption.md": caption.encode("utf-8"),
        "audit.json": (json.dumps(audit, sort_keys=True, ensure_ascii=False, indent=2) + "\n").encode("utf-8"),
    }


def verify_bars(svg, spec, counts, layout_values):
    if b"<!DOCTYPE" in svg or b"<!ENTITY" in svg:
        raise ValueError("unexpected SVG declaration")
    root = ET.fromstring(svg)
    _, _, l, t, r, b, ymax, *_ = layout_values
    group = root.find(f"{{{SVG}}}g[@id='bins']")
    if group is None or group.get("data-y-max") != str(ymax) or len(group) != len(counts):
        raise ValueError("unexpected SVG bin count or y-axis range")

    def coord_attr(node, key):
        value = node.get(key, "")
        if not COORD.fullmatch(value):
            raise ValueError(f"invalid SVG coordinate: {key}")
        return Fraction(value)

    def point(actual, expected, description):
        if abs(actual - expected) > Fraction(1, 100000):
            raise ValueError(f"SVG geometry mismatch: {description}")

    for axis_id, positions in (
        ("x-axis", {"x1": l, "y1": b, "x2": r, "y2": b}),
        ("y-axis", {"x1": l, "y1": b, "x2": l, "y2": t}),
    ):
        line = root.find(f"{{{SVG}}}line[@id='{axis_id}']")
        if line is None:
            raise ValueError(f"missing {axis_id}")
        for k, v in positions.items():
            point(coord_attr(line, k), v, axis_id)

    for i, (rect, count) in enumerate(zip(group, counts), 1):
        if (rect.tag != f"{{{SVG}}}rect" or rect.get("data-bin") != str(i)
            or rect.get("data-count") != str(count)
            or rect.get("data-low") != decimal_text(spec.edges[i - 1])
            or rect.get("data-high") != decimal_text(spec.edges[i])
            or rect.get("data-right-closed") != str(i == len(counts)).lower()):
            raise ValueError(f"SVG bin {i} count or interval mismatch against source")
        xywh = [coord_attr(rect, k) for k in ("x", "y", "width", "height")]
        x, y, width, height = xywh
        point(x, l + Fraction((i - 1) * (r - l), len(counts)), f"bin {i} left edge")
        point(width, Fraction(r - l, len(counts)), f"bin {i} width")
        point(y + height, b, f"bin {i} baseline")
        point(height, Fraction(count * (b - t), ymax), f"bin {i} height")
        if height < 0:
            raise ValueError(f"bin {i} height is negative")


def run(mode, source_path, spec_path, output):
    binding = read_bytes(spec_path, 65536)
    spec = load_spec(binding)
    if spec.sqlite:
        for suffix in ("-wal", "-journal", "-shm"):
            sibling = Path(str(source_path) + suffix)
            if sibling.exists() or sibling.is_symlink():
                raise ValueError("SQLite histogram requires a standalone snapshot without database sidecars")
    source = read_bytes(source_path, MAX_SOURCE)
    choose_bin = fast_bin if mode == "render" else scan_bin
    counts, rows = ((sqlite_observations if spec.sqlite else observations)
                    (source, spec, choose_bin))
    shape = layout(spec, counts)
    want = artifacts(spec, source, binding, counts, rows, shape)
    if mode == "render":
        output.mkdir(exist_ok=False)
        for name, data in want.items():
            with (output / name).open("xb") as handle:
                handle.write(data)
    else:
        actual_svg = read_bytes(output / "figure.svg", 1 << 20)
        verify_bars(actual_svg, spec, counts, shape)
        for name, data in want.items():
            got = actual_svg if name == "figure.svg" else read_bytes(output / name, len(data))
            if got != data:
                raise ValueError(f"{name} does not match the original data and binding")
    return {"status": "rendered" if mode == "render" else "verified", "case_id": spec.case_id,
            "source_records": len(rows), "plotted": sum(counts), "unplotted": len(rows) - sum(counts),
            "bins": len(counts)}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("render", "verify"))
    parser.add_argument("source", type=Path)
    parser.add_argument("spec", type=Path)
    parser.add_argument("output", type=Path, help="fresh directory for render; existing directory for verify")
    args = parser.parse_args(argv)
    try:
        print(json.dumps(run(args.mode, args.source, args.spec, args.output), ensure_ascii=False))
    except (OSError, ValueError, InvalidOperation, csv.Error, ET.ParseError) as exc:
        print(f"histogram: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
