"""Independent work-order coverage gate. Python 3.10+, standard library."""
import argparse
import csv
import json
from collections import Counter
from pathlib import Path


def read_json(path):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError(f"duplicate JSON key: {key}")
            result[key] = value
        return result
    return json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique)


def csv_rows(path, encoding, delimiter, columns):
    with path.open(encoding=encoding, newline="") as file:
        reader = csv.DictReader(file, delimiter=delimiter, strict=True)
        header = reader.fieldnames or []
        if not header or "" in header or len(header) != len(set(header)):
            raise ValueError(f"invalid header: {path.name}")
        if missing := sorted(set(columns) - set(header)):
            raise ValueError(f"missing columns in {path.name}: {missing}")
        for n, row in enumerate(reader, 1):
            if None in row or any(value is None for value in row.values()):
                raise ValueError(f"malformed data record {n} in {path.name}")
            yield n, row


def rooted(root, name):
    relative = Path(name)
    if relative.is_absolute() or relative.anchor:
        raise ValueError("use an input-relative source path")
    path = (root / relative).resolve()
    if not path.is_relative_to(root.resolve()):
        raise ValueError("source path escapes input folder")
    return path


def inventory(spec, root):
    expected, partitions, unknown = {}, set(), []
    for sheet, config in spec["sheets"].items():
        metrics = config["metrics"]
        if not metrics or not config["basis"].strip():
            raise ValueError(f"{sheet}: supply metrics and work-order evidence")
        partitions.update((sheet, metric) for metric in metrics)
        common = config.get("identity", {})
        selector = config.get("metric_column")
        strict = "excluded_metrics" in config
        excluded = config.get("excluded_metrics", [])
        if strict and (not isinstance(selector, str) or not selector
                       or not isinstance(excluded, list)
                       or any(not isinstance(item, str) or not item for item in excluded)
                       or len(set(excluded)) != len(excluded) or set(excluded) & set(metrics)):
            raise ValueError(f"{sheet}: excluded_metrics must be unique nonempty codes outside scope on a long table")
        excluded = set(excluded)
        cols = set(common.values())
        if selector:
            cols.add(selector)
        for fields in metrics.values():
            if not fields or set(fields) & {"sheet", "row", "metric"} or set(fields) & set(common):
                raise ValueError(f"{sheet}: invalid or overlapping source field mapping")
            cols.update(fields.values())
        if set(common) & {"sheet", "row", "metric"}:
            raise ValueError(f"{sheet}: invalid identity field")
        source = rooted(root, config["file"])
        for n, row in csv_rows(source, config.get("encoding", "utf-8-sig"),
                               config.get("delimiter", ","), cols):
            if strict and row[selector] not in metrics and row[selector] not in excluded:
                unknown.append((sheet, str(n), row[selector]))
            chosen = [row[selector]] if selector else metrics
            for metric in chosen:
                if metric in metrics:
                    mapping = common | metrics[metric]
                    expected[sheet, str(n), metric] = {
                        output: row[original] for output, original in mapping.items()
                    }
    if not partitions:
        raise ValueError("no applicable partitions declared")
    return expected, partitions, unknown


def audit(spec, root, configured=None, delivery=None):
    if configured is None and delivery is None:
        raise ValueError("supply --configured and/or --delivery")
    expected, partitions, unknown = inventory(spec, root)
    report = {"expected_rows": len(expected), "expected_partitions": sorted(partitions)}
    issues = {"unknown_source_metrics": unknown}
    if configured is not None:
        plan = []
        for sheet, metrics in configured.items():
            if not isinstance(metrics, list) or any(not isinstance(m, str) for m in metrics):
                raise ValueError("configured JSON must map each sheet to a list of metric names")
            plan.extend((sheet, metric) for metric in metrics)
        counts = Counter(plan)
        issues.update(missing_partitions=sorted(partitions-set(counts)),
                      unexpected_partitions=sorted(set(counts)-partitions),
                      duplicate_partitions=sorted(key for key, count in counts.items() if count > 1))
    if delivery is not None:
        identity = ("sheet", "row", "metric")
        mapped = set().union(*(set(fields) for fields in expected.values()))
        counts, mismatches = Counter(), []
        for n, row in csv_rows(delivery, "utf-8-sig", ",", set(identity) | mapped):
            key = row["sheet"], row["row"], row["metric"]
            counts[key] += 1
            if key in expected:
                different = sorted(c for c, original in expected[key].items() if row[c] != original)
                if different:
                    mismatches.append({"record": key, "delivery_row": n, "fields": different})
        report["actual_rows"] = sum(counts.values())
        issues.update(missing_rows=sorted(set(expected)-set(counts)),
                      unexpected_rows=sorted(set(counts)-set(expected)),
                      duplicate_rows=sorted(key for key, count in counts.items() if count > 1),
                      changed_source_fields=mismatches)
    report.update(ok=not any(issues.values()), issue_counts={k: len(v) for k, v in issues.items()},
                  issue_examples={k: v[:20] for k, v in issues.items() if v})
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("spec", type=Path)
    parser.add_argument("input_root", type=Path)
    parser.add_argument("--configured", type=Path)
    parser.add_argument("--delivery", type=Path)
    args = parser.parse_args()
    try:
        report = audit(read_json(args.spec), args.input_root,
                       read_json(args.configured) if args.configured else None, args.delivery)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, csv.Error) as error:
        report = {"ok": False, "invalid_input": str(error)}
    print(json.dumps(report, ensure_ascii=True, indent=2))
    return 0 if report["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
