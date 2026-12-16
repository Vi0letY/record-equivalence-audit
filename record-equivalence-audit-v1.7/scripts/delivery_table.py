"""Project audited records into the work order's CSV without recalculating values."""
import argparse
import csv
import io
import json
from pathlib import Path


def load(path):
    def unique(items):
        d = {}
        for k, v in items:
            if k in d:
                raise ValueError(f"duplicate JSON field {k}")
            d[k] = v
        return d
    def invalid(text):
        raise ValueError(f"not standard JSON: {text}")
    return json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique, parse_constant=invalid)


def resolve(item, path):
    if not isinstance(path, list) or not path or any(not isinstance(p, str) or not p for p in path):
        raise ValueError("field paths must be nonempty lists of literal string keys")
    for part in path:
        if not isinstance(item, dict) or part not in item:
            raise ValueError(f"source field missing: {path}")
        item = item[part]
    return item


def scalar(value, null_text):
    if value is None:
        return null_text
    if type(value) not in (str, int, bool):
        raise ValueError("unsupported CSV field type; preserve decimal values as JSON strings")
    return ("true" if value else "false") if isinstance(value, bool) else str(value)


def render(source, mapping):
    records = source["records"]
    cols = mapping["columns"]
    if not isinstance(records, list) or not isinstance(cols, list) or not cols:
        raise ValueError("records array and nonempty columns array required")
    if any(not isinstance(c, dict) or not isinstance(c.get("name"), str) or
           not c["name"] or set(c)-{"name", "path", "values", "null"} for c in cols):
        raise ValueError("invalid column config")
    names = [c["name"] for c in cols]
    if len(names) != len(set(names)):
        raise ValueError("duplicate CSV header")
    out = io.StringIO(newline="")
    w = csv.writer(out, lineterminator="\r\n")
    w.writerow(names)
    ids = set()
    for r in records:
        row_id, metric = r["row"], r["metric"]
        if type(row_id) is not int or row_id < 1 or not isinstance(metric, str) or not metric:
            raise ValueError("invalid original row or metric")
        key = row_id, metric
        if key in ids:
            raise ValueError(f"duplicate record key {key}")
        ids.add(key)
        row = []
        for col in cols:
            null_text = col.get("null", "")
            translations = col.get("values")
            if not isinstance(null_text, str) or (translations is not None and
                (not isinstance(translations, dict) or any(type(x) is not str for x in translations.values()))):
                raise ValueError("null and translated values must be explicit strings")
            value = resolve(r, col["path"])
            if translations is not None and value is not None:
                if not isinstance(value, str) or value not in translations:
                    raise ValueError(f"unmapped value for {col['name']}")
                value = translations[value]
            row.append(scalar(value, null_text))
        w.writerow(row)
    sep = mapping.get("delimiter", ",")
    if sep not in (",", "\t", ";"):
        raise ValueError("unsupported delimiter")
    # CSV is emitted from Python csv rows, not by replacing delimiters in text.
    if sep != ",":
        other = io.StringIO(newline="")
        csv.writer(other, lineterminator="\r\n", delimiter=sep).writerows(csv.reader(io.StringIO(out.getvalue(), newline="")))
        out = other
    return out.getvalue().encode("utf-8"), len(ids)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("command", choices=["export", "verify"])
    p.add_argument("audit", type=Path)
    p.add_argument("mapping", type=Path)
    p.add_argument("delivery", type=Path)
    a = p.parse_args()
    try:
        expected, rows = render(load(a.audit), load(a.mapping))
        if a.command == "export":
            with a.delivery.open("xb") as f:
                f.write(expected)
        elif a.delivery.read_bytes() != expected:
            raise ValueError("delivery differs from the explicit projection")
    except (OSError, KeyError, TypeError, ValueError, csv.Error) as e:
        print(json.dumps({"ok":False,"error":str(e)}, ensure_ascii=True))
        return 2
    print(json.dumps({"ok":True,"rows":rows}, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
