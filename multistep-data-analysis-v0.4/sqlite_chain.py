"""Read-only SQLite cohort -> exact summary -> observation SVG + Markdown, one commit marker."""
import argparse
import csv
from contextlib import closing
from decimal import Decimal, localcontext, ROUND_HALF_EVEN
from fractions import Fraction
from hashlib import sha256
from io import StringIO
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import sys
import xml.etree.ElementTree as ET

FILES = ("rows.csv", "stats.json", "figure.svg", "report.md")
COMMIT = "COMPLETE.json"
FAILED = "FAILED.json"
SVG = "http://www.w3.org/2000/svg"
IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,62}")
TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}")
NUM = re.compile(r"(?:[0-9]{1,13}(?:\.[0-9]{1,10})?|\.[0-9]{1,10})")

INTEGER_LABEL = re.compile(r"0|[1-9][0-9]{0,18}")


class Gate(ValueError):
    def __init__(self, code, detail):
        super().__init__(detail)
        self.code = code


def need(value, code, detail):
    if not value:
        raise Gate(code, detail)


def jdata(value):
    return (json.dumps(value, sort_keys=True, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode()


def digest(b):
    return sha256(b).hexdigest()


def file_sha(p):
    h = sha256()
    with p.open("rb") as f:
        for block in iter(lambda: f.read(1024**2), b""):
            h.update(block)
    return h.hexdigest()


def raw_file(p, limit=16 << 20):
    with p.open("rb") as f:
        raw = f.read(limit + 1)
    need(len(raw) <= limit, "oversized_file", p.name)
    return raw


def unique(pairs):
    ans = {}
    for k, v in pairs:
        need(k not in ans, "invalid_json", f"duplicate JSON key {k}")
        ans[k] = v
    return ans


def order_spec(raw):
    order = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique)
    keys = {"case_id", "source_sha256", "table", "id_column", "cohort_column", "value_column", "target", "unit"}
    need(isinstance(order, dict) and set(order) in (keys, keys | {"real_policy"}), "order_schema",
         "expected fields case_id, source_sha256, table, id_column, cohort_column, value_column, target, unit")
    need(all(isinstance(order[k], str) for k in keys), "order_schema", "work order values must be strings")
    for k in ("table", "id_column", "cohort_column", "value_column"):
        need(IDENT.fullmatch(order[k]), "order_identifier", f"{k}: use a plain SQLite identifier")
    need(len({order[k] for k in ("id_column", "cohort_column", "value_column")}) == 3,
         "order_schema", "ID, cohort and value columns must be distinct")
    need(TOKEN.fullmatch(order["target"]) and TOKEN.fullmatch(order["case_id"]), "order_schema",
         "case and cohort must be stable nonempty labels")
    need(re.fullmatch(r"[0-9a-f]{64}", order["source_sha256"]), "order_schema", "expected a lowercase source SHA256")
    need(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 ./^%_-]{0,23}", order["unit"]),
         "order_schema", "use an explicit short ASCII unit, 1 for dimensionless")
    if "real_policy" in order:
        p = order["real_policy"]
        need(isinstance(p, dict) and set(p) == {"decimal_places", "basis"}
             and type(p["decimal_places"]) is int and 0 <= p["decimal_places"] <= 10
             and isinstance(p["basis"], str) and 6 <= len(p["basis"].strip()) <= 400
             and all(c.isprintable() for c in p["basis"]),
             "real_policy_invalid", "REAL requires independently reviewed decimal_places (0 to 10) and a basis")
    return order


def recover_reviewed_decimal(value, places, key):
    # Binary64 is never treated as an exact decimal; only a unique candidate on a declared lattice is admitted.
    need(math.isfinite(value) and 0 <= value <= 1e13 and
         not (value == 0 and math.copysign(1.0, value) < 0),
         "real_outside_domain", f"{key}: unsupported REAL magnitude or sign")
    with localcontext() as ctx:
        ctx.prec = 80
        step = Decimal(1).scaleb(-places)
        possible = Decimal.from_float(value).quantize(step, rounding=ROUND_HALF_EVEN)
        need(float(possible) == value, "real_off_declared_grid",
             f"{key}: REAL cannot come from the declared decimal grid without rounding away source information")
        need(all(float(v) != value for v in (possible - step, possible + step)),
             "real_grid_ambiguous", f"{key}: different decimals map to the same REAL at this scale")
        literal = format(possible, "f")
    need(NUM.fullmatch(literal), "real_outside_domain", f"{key}: recovered decimal exceeds work order bounds")
    return literal


def no_sidecars(path):
    for suffix in ("-wal", "-journal", "-shm"):
        p = Path(str(path) + suffix)
        need(not p.exists() and not p.is_symlink(), "unsealed_snapshot",
             f"SQLite {suffix} present; use a sealed input, never ignore or delete sidecars")


def cohort_param(conn, table, column, target):
    # Check actual storage across the entire filter column before selecting any rows.
    kinds = conn.execute(f'SELECT DISTINCT typeof("{column}") FROM "{table}" LIMIT 2').fetchall()
    need(kinds, "row_count_unsupported", "target cohort empty or exceeds 2000 rows")
    need(len(kinds) == 1, "cohort_storage_mixed",
         "cohort column uses mixed storage classes; review the work-order dictionary before grouping")
    if kinds == [("text",)]:
        return target
    need(kinds == [("integer",)], "cohort_storage_unsupported",
         "cohort column must use only TEXT or only INTEGER; no NULL, REAL or BLOB labels")
    need(INTEGER_LABEL.fullmatch(target), "cohort_target_invalid",
         "INTEGER cohort target needs a canonical nonnegative decimal label without leading zeros")
    number = int(target)
    need(number <= 2**63 - 1, "cohort_target_invalid", "INTEGER cohort target exceeds signed SQLite int64 range")
    return number


def read_set(path, order, order_sha):
    path = path.resolve(strict=True)
    no_sidecars(path)
    before = file_sha(path)
    need(before == order["source_sha256"], "source_changed", "SQLite bytes differ from frozen work order")
    # Identifiers were validated; bound values are not part of SQL syntax.
    table, ident, cohort, value = (order[k] for k in ("table", "id_column", "cohort_column", "value_column"))
    # SQLite unary + is a no-op on values and removes expression affinity.
    qry = f'SELECT "{ident}", "{value}" FROM "{table}" WHERE (+"{cohort}") COLLATE BINARY = ? ORDER BY "{ident}" COLLATE BINARY LIMIT 2001'
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as conn:
        conn.execute("PRAGMA query_only=ON")
        conn.execute("PRAGMA trusted_schema=OFF")
        need(conn.execute("PRAGMA trusted_schema").fetchone() == (0,), "sqlite_safety_unavailable",
             "SQLite must support turning trusted_schema off")
        meta = conn.execute("SELECT type, sql FROM sqlite_schema WHERE name = ?", (table,)).fetchone()
        need(meta and meta[0] == "table" and re.match(r"^CREATE\s+TABLE\b", meta[1] or "", re.I),
             "table_not_supported", "only a plain local table, not a view or virtual table, is supported")
        cols = {r[1] for r in conn.execute(f'PRAGMA table_info("{table}")')}
        need({ident, cohort, value} <= cols, "missing_fields", "approved fields absent from the table")
        target = cohort_param(conn, table, cohort, order["target"])
        values = conn.execute(qry, (target,)).fetchall()
    no_sidecars(path)
    need(file_sha(path) == before, "source_changed", "SQLite snapshot changed during read")
    need(1 <= len(values) <= 2000, "row_count_unsupported", "target cohort empty or exceeds 2000 rows")
    rows, seen, storage = [], set(), []
    policy = order.get("real_policy")
    for key, val in values:
        need(type(key) in (str, int) and TOKEN.fullmatch(str(key)) and str(key) not in seen,
             "row_key_invalid", "stable unique ASCII record keys required")
        key = str(key)
        if type(val) is float and policy is not None:
            literal = recover_reviewed_decimal(val, policy["decimal_places"], key)
            storage.append(("real", val.hex()))
        else:
            need(type(val) in (str, int) and NUM.fullmatch(str(val)), "value_unsupported",
                 f"{key}: use exact nonnegative TEXT/INTEGER, or an independently reviewed REAL policy")
            literal = str(val)
            storage.append(("integer" if type(val) is int else "text", ""))
        seen.add(key)
        rows.append((key, literal))
    root = {"case_id": order["case_id"], "order_sha256": order_sha, "source_sha256": before,
            "cohort": order["target"], "rowset_sha256": digest(jdata(rows))}
    if policy is not None:
        root["real_policy"] = policy
        root["real_count"] = sum(kind == "real" for kind, _ in storage)
        root["storage_sha256"] = digest(jdata(storage))
    return root, rows, storage


def exact_text(n):
    if n.denominator == 1:
        return str(n.numerator)
    d, a, b = n.denominator, 0, 0
    while d % 2 == 0:
        d //= 2
        a += 1
    while d % 5 == 0:
        d //= 5
        b += 1
    k = max(a, b)
    if d != 1:
        return f"{n.numerator}/{n.denominator}"
    mantissa = str(abs(n.numerator) * 2 ** (k - a) * 5 ** (k - b)).zfill(k + 1)
    return ("-" if n < 0 else "") + mantissa[:-k] + "." + mantissa[-k:]


def rows_csv(rows, storage=None):
    buf = StringIO(newline="")
    w = csv.writer(buf, lineterminator="\n")
    if storage is not None:
        w.writerow(["record_id", "decimal_value", "sqlite_storage", "original_binary64_hex"])
        w.writerows(key_value + origin for key_value, origin in zip(rows, storage))
    else:
        w.writerow(["record_id", "raw_value"])
        w.writerows(rows)
    return buf.getvalue().encode()


def analytics(rows):
    scalars = [Fraction(Decimal(v)) for _, v in rows]
    total = sum(scalars, Fraction())
    return scalars, {"n": len(rows), "sum": exact_text(total), "mean": exact_text(total / len(rows))}


def render_svg(order, rows, values):
    W, H, L, R, T, B = 760, 370, 105, 735, 105, 300
    hi = max(1, max(values))
    show_keys = len(rows) <= 12 and all(len(k) <= 11 for k, _ in rows)
    root = ET.Element("svg", {"xmlns": SVG, "viewBox": f"0 0 {W} {H}", "width": str(W), "height": str(H),
                              "font-family": "Arial, sans-serif", "role": "img"})
    def el(p, tag, attrs=None, text=None):
        e = ET.SubElement(p, tag, attrs or {})
        e.text = text
        return e
    def text(x, y, val, size, anchor="start"):
        el(root, "text", {"x": str(x), "y": str(y), "font-size": str(size),
                         "text-anchor": anchor, "fill": "#203142"}, val)
    def line(x1, y1, x2, y2, c):
        el(root, "line", {"x1": str(x1), "y1": str(y1), "x2": str(x2), "y2": str(y2), "stroke": c})
    el(root, "title", text=f"Observations in cohort {order['target']}")
    el(root, "desc", text="One point per selected source row, ordered by stable record key.")
    el(root, "rect", {"width": str(W), "height": str(H), "fill": "#ffffff"})
    text(L, 42, f"Cohort {order['target']}: {len(rows)} observed values", 24)
    text(L, 77, f"Measurement ({order['unit']})", 16)
    for j in (0, 1, 2):
        y = B - (B - T) * j / 2
        line(L, y, R, y, "#d7dfe5" if j else "#344b5a")
        text(L - 12, y + 4, exact_text(Fraction(hi * j, 2)), 13, "end")
    line(L, T, L, B, "#344b5a")
    dots = el(root, "g", {"id": "observations"})
    for i, ((key, raw), value) in enumerate(zip(rows, values)):
        x = L + Fraction((R - L) * (2*i + 1), 2*len(rows))
        y = B - (B - T) * value / hi
        mark = el(dots, "circle", {"cx": f"{float(x):.5f}", "cy": f"{float(y):.5f}",
            "r": "5.5" if show_keys else "3.1", "fill": "#185f87", "data-key": key, "data-value": raw})
        el(mark, "title", text=f"{key}: {raw} {order['unit']}")
        if show_keys:
            text(f"{float(x):.5f}", B + 23, key, 12, "middle")
    text((L + R) / 2, 345, "Record key" if show_keys else "Observations in record-key order", 15, "middle")
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def readable_report(order, root, rows, stats):
    u = order["unit"]
    body = [f"# Cohort {order['target']}", "",
            f"{stats['n']} observations; exact sum {stats['sum']} {u}; mean {stats['mean']} {u}.",
            "", "Only the cohort selected by the frozen work order was queried. No values were cleaned or inferred.",
            "See [observation plot](figure.svg), [source row extract](rows.csv), and [exact summary](stats.json)."]
    if "real_policy" in root:
        body[4] = "Only the cohort selected by the frozen work order was queried. No values were cleaned, and measurement precision was not inferred."
        body += ["", f"Interpreted {root['real_count']} binary64 measurements on the independently declared "
                 f"{root['real_policy']['decimal_places']}-decimal grid; original binary64 hexadecimal values "
                 "are in the row extract. This identifies admissible decimals, not the original text."]
    if len(rows) <= 12:
        body += ["", "| Record key | Observed value |", "|---|---:|"]
        body += [f"| {k} | {v} {u} |" for k, v in rows]
    body += ["", f"Analysis case: {order['case_id']}. Source row-set SHA-256: {root['rowset_sha256']}.",
             "This report is deliverable only with a verified COMPLETE.json and no FAILED.json.", ""]
    return "\n".join(body).encode()


def checkpoint(root, outputs):
    h = {k: digest(v) for k, v in outputs.items()}
    return {"status": "complete", "root": root, "version": 1,
        "artifacts": {"rows.csv": {"sha256": h["rows.csv"], "input_rowset": root["rowset_sha256"]},
                      "stats.json": {"sha256": h["stats.json"], "input_rows": h["rows.csv"]},
                      "figure.svg": {"sha256": h["figure.svg"], "input_rows": h["rows.csv"]},
                      "report.md": {"sha256": h["report.md"], "input_rows": h["rows.csv"],
                                    "input_stats": h["stats.json"], "input_figure": h["figure.svg"]}}}


def emit(out, name, data):
    with (out / name).open("xb") as f:
        f.write(data)


def publish_marker(out, name, result):
    temp = "." + name + ".new"
    emit(out, temp, jdata(result))
    os.replace(out / temp, out / name)  # publish one marker; same directory and filesystem


def setup(db, binding):
    raw = raw_file(binding, 65536)
    o = order_spec(raw)
    root, rows, storage = read_set(db, o, digest(raw))
    return o, root, rows, storage


def deliver(db, binding, out):
    out.mkdir(exist_ok=False)
    stage, passed = "query", []
    try:
        o, root, rows, storage = setup(db, binding)
        outputs = {"rows.csv": rows_csv(rows, storage if "real_policy" in o else None)}
        emit(out, "rows.csv", outputs["rows.csv"])
        passed.append("rows.csv")
        stage = "aggregate"
        values, stats = analytics(rows)
        outputs["stats.json"] = jdata(stats | {"case_id": o["case_id"], "cohort": o["target"],
                                             "unit": o["unit"], "rowset_sha256": root["rowset_sha256"]})
        emit(out, "stats.json", outputs["stats.json"])
        passed.append("stats.json")
        stage = "figure"
        outputs["figure.svg"] = render_svg(o, rows, values)
        emit(out, "figure.svg", outputs["figure.svg"])
        passed.append("figure.svg")
        stage = "report"
        outputs["report.md"] = readable_report(o, root, rows, stats)
        emit(out, "report.md", outputs["report.md"])
        passed.append("report.md")
        stage = "readback"
        need(all(raw_file(out / k) == v for k, v in outputs.items()), "readback_mismatch", "artifact changed during run")
        stage = "publish"
        publish_marker(out, COMMIT, checkpoint(root, outputs))
        return {"status": "complete", "case_id": o["case_id"], "cohort": o["target"], **stats}
    except (ValueError, OSError, sqlite3.Error) as exc:
        info = {"status": "failed", "failed_stage": stage, "partial_material": passed,
                "detail": str(exc), "code": getattr(exc, "code", "stage_failure")}
        publish_marker(out, FAILED, info)
        return info


def audit(db, binding, out):
    # Failure label wins even if a formerly successful result and marker are copied here.
    need(not (out / FAILED).exists(), "failed_run_not_publishable", "this run has an explicit failure marker")
    need((out / COMMIT).is_file(), "incomplete_run", "missing completion marker")
    rec = json.loads(raw_file(out / COMMIT, 65536), object_pairs_hook=unique)
    o, root, rows, storage = setup(db, binding)
    need(rec.get("root") == root and rec.get("status") == "complete", "workorder_mismatch",
         "completion marker is not tied to this frozen order and selected rows")
    actual = {name: raw_file(out / name) for name in FILES}
    need(rec == checkpoint(root, actual), "checkpoint_mismatch", "artifact hashes or dependencies differ from the marker")
    values, stats = analytics(rows)
    target = {"rows.csv": rows_csv(rows, storage if "real_policy" in o else None),
              "stats.json": jdata(stats | {"case_id": o["case_id"], "cohort": o["target"],
                                           "unit": o["unit"], "rowset_sha256": root["rowset_sha256"]}),
              "figure.svg": render_svg(o, rows, values), "report.md": readable_report(o, root, rows, stats)}
    for name in FILES:
        need(actual[name] == target[name], "mixed_stage",
             f"{name} differs from a fresh derivation of the approved cohort; self-reported hashes are not sufficient")
    # Parse the actual known-safe SVG after canonical-byte verification:
    # inventory is on the physical artifact, not inferred from an auxiliary JSON.
    svg = ET.fromstring(actual["figure.svg"])
    marks = svg.findall(f"./{{{SVG}}}g[@id='observations']/{{{SVG}}}circle")
    need([(p.get("data-key"), p.get("data-value")) for p in marks] == rows,
         "figure_row_mismatch", "actual plotted observations do not match the queried rows")
    return {"status": "verified", "case_id": o["case_id"], "cohort": o["target"], "visible_marks": len(marks), **stats}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode", choices=("run", "verify"))
    p.add_argument("--db", type=Path, required=True)
    p.add_argument("--order", type=Path, required=True)
    p.add_argument("--out", type=Path, required=True)
    a = p.parse_args()
    try:
        result = (deliver if a.mode == "run" else audit)(a.db, a.order, a.out)
        print(json.dumps(result, ensure_ascii=False))
        return 0 if result["status"] in ("complete", "verified") else 2
    except (ValueError, AttributeError, OSError, sqlite3.Error) as exc:
        print(json.dumps({"status": "needs_review", "code": getattr(exc, "code", "input_error"),
                          "detail": str(exc)}, ensure_ascii=False))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

