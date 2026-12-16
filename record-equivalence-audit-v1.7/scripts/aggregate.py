"""Audit an explicitly partitioned published table. No automatic repairs."""
import argparse
import csv
import hashlib
import io
import json
from decimal import DecimalException, Inexact, localcontext
from pathlib import Path

import audit
import contract
import schema
from batch import require


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def unpack(raw, config):
    require(isinstance(config, dict) and not set(config) - {
        "layout", "metric_column", "partition_source", "metrics", "encoding",
        "delimiter", "storage_source"}, "汇总表配置含未知字段")
    layout = config.get("layout")
    require(layout in ("long", "wide") and audit.present(config.get("partition_source")),
            "需明确 long 或 wide 及指标划分依据")
    encoding = config.get("encoding", "utf-8-sig")
    sep = config.get("delimiter", ",")
    require(encoding in ("utf-8-sig", "utf-16", "gb18030") and sep in (",", "\t", ";"),
            "编码或分隔符不在支持范围内")
    if encoding != "utf-8-sig" or sep != ",":
        require(audit.present(config.get("storage_source")), "非默认编码或分隔符须指明来源")
    if encoding == "utf-16":
        require(raw.startswith((b"\xff\xfe", b"\xfe\xff")), "UTF-16 须有 BOM")
    if encoding == "gb18030":
        require(not raw.startswith((b"\xef\xbb\xbf", b"\xff\xfe", b"\xfe\xff")),
                "BOM 和指定编码冲突")
    try:
        text = raw.decode(encoding, errors="strict")
    except UnicodeDecodeError as err:
        raise ValueError(f"{encoding} 解码失败，字节位置 {err.start}，禁止替换或忽略") from err
    require("\x00" not in text, "存在 NUL，请核实编码或损坏字节")
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=sep, strict=True)
    header = next(reader, [])
    require(header and all(audit.present(h) and not audit.suspect(h) for h in header)
            and len(set(header)) == len(header), "表头为空、损坏或重名")
    col = config.get("metric_column")
    if layout == "long":
        require(col in header, "长表缺少指标列")
    else:
        require("metric_column" not in config, "宽表按独立数值列区分指标")
    metrics = config.get("metrics")
    require(isinstance(metrics, dict) and metrics, "需提供逐指标规则")
    value_columns = set()
    inspections = {}
    for name, rule in metrics.items():
        require(audit.present(name) and not audit.suspect(name), "指标名为空或损坏")
        audit.validate(rule)
        value = rule.get("value")
        if layout == "wide":
            require(audit.present(value) and value not in value_columns, "宽表需为各指标指定不同数值列")
            value_columns.add(value)
        else:
            require(col not in (value, rule.get("unit"), rule.get("rounding", {}).get("step_column")),
                    "指标列不能兼任数值、单位或步长")
        inspections[name] = schema.inspect(header, rule, {})
    if layout == "wide":
        for rule in metrics.values():
            other_roles = set(rule.get("key", [])) | {rule.get("unit")}
            step = rule.get("rounding", {}).get("step_column")
            require(step is None or isinstance(step, str), "步长字段须为列名")
            require(not value_columns.intersection(other_roles | {step}),
                    "宽表数值列与键、单位或步长重叠，须复核字段角色")
    rows = []
    for i, values in enumerate(reader, 1):
        require(len(values) == len(header), f"第 {i} 条数据列数异常，检查引号与分隔符")
        rows.append(dict(zip(header, values)))
    return rows, inspections, encoding, sep


def build(data, rules, case_path):
    case = contract.read(case_path)
    require(isinstance(case, dict) and audit.present(case.get("case_id")), "缺少原始 case_id")
    raw, spec = data.read_bytes(), rules.read_bytes()
    config = json.loads(spec.decode("utf-8-sig"), object_pairs_hook=audit.unique_object,
                        parse_constant=contract.reject)
    rows, checks, enc, sep = unpack(raw, config)
    wide = config["layout"] == "wide"
    metrics = config["metrics"]
    partitions = {name: [] for name in metrics}
    records, groups, per_metric = [], [], []
    suspicious = []
    unknown = []
    for i, row in enumerate(rows, 1):
        for field, value in row.items():
            if audit.suspect(value):
                suspicious.append({"row": i, "column": field})
        names = metrics if wide else (row[config["metric_column"]],)
        for name in names:
            if name in partitions:
                partitions[name].append(i)
            else:
                unknown.append(i)
                records.append(dict(row=i, raw=row, metric=name, status=audit.REVIEW,
                                    reason="指标为空、损坏或未声明，禁止套用其他指标规则",
                                    value=None, unit=None, group_id=None, rule_source=config["partition_source"]))
    conversions = changes = 0
    for n, (name, ids) in enumerate(partitions.items(), 1):
        rule = metrics[name]
        issues = checks[name]["issues"]
        with localcontext() as ctx:
            ctx.prec = 1024
            ctx.traps[Inexact] = True
            detail, local_groups, summary = audit.audit([rows[i-1] for i in ids], rule, issues)
        conversions += summary["unit_conversions"]
        changes += summary["key_changes"]
        prefix = f"M{n:02d}-"
        for group in local_groups:
            group.update(metric=name, group_id=prefix + group["group_id"], key=list(group["key"]))
            for field in ("rows", "unresolved_rows"):
                group[field] = [ids[k-1] for k in group[field]]
            groups.append(group)
        for i, item in zip(ids, detail, strict=True):
            records.append(dict(row=i, raw=rows[i-1], metric=name, status=item["status"],
                                reason=item["reason"], value=item["normalized_value"] or None,
                                unit=item["normalized_unit"] or None, factor=item["factor"] or None,
                                interval=item["interval"] or None, normalized_key=(
                                    json.loads(item["normalized_key"]) if item["normalized_key"] else None),
                                group_id=prefix + item["group_id"] if item["group_id"] else None,
                                rule_source=item["rule_source"]))
        per_metric.append(dict(metric=name, target=rule.get("target"), summary=summary,
                               issues=issues, qc=rule.get("qc")))
    order = {name: i for i, name in enumerate(metrics)}
    records.sort(key=lambda r: (r["row"], order.get(r["metric"], -1)))
    expected = len(rows) * (len(metrics) if wide else 1)
    require(len(records) == expected == len({(r["row"], r["metric"]) for r in records}),
            "原行与指标映射不完整")
    counts = audit.counts(records)
    missing = [name for name, ids in partitions.items() if not ids]
    review = (counts[audit.REVIEW] or counts[audit.CONFLICT] or suspicious or missing
              or any(m["issues"] for m in per_metric))
    status = "empty" if not rows else ("review" if review else "ok")
    changeset = dict(input_rows=len(rows), metric_records=len(records), unit_conversions=conversions,
                     key_changes=changes, deleted=0, imputed=0, overwritten=0,
                     suspect_cells=suspicious, unknown_metric_rows=unknown, absent_metrics=missing)
    evidence = dict(table=data.name, input_sha256=digest(raw), rules=rules.name,
                    rules_sha256=digest(spec), case_sha256=digest(case_path.read_bytes()),
                    encoding=enc, delimiter=sep, partition=config["partition_source"],
                    storage_source=config.get("storage_source"), version=audit.VERSION)
    uncertainty = (f"按指标记录计，{counts[audit.REVIEW]} 条待确认，{counts[audit.CONFLICT]} 条冲突。"
                   f"可疑字符单元格 {len(suspicious)} 个，未出现的指标 {len(missing)} 个。"
                   "见变更与逐项依据。未判定冲突真值，未推断总体。")
    report = dict(case_id=case["case_id"], status=status, records=records, counts=counts,
                  sources=[evidence], uncertainty=uncertainty, change_log=changeset,
                  groups=groups, metrics=per_metric)
    return report, {"source.bin": raw, "rules.json": spec, "schema.json": encode(checks),
                    "result.json": encode(report)}, case


def encode(obj):
    return (json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf8")


def execute(mode, data, rules, folder, case_path, delivery=None):
    if delivery is not None and mode != "verify":
        raise ValueError("仅 verify 可核对最终交付")
    report, files, case = build(data, rules, case_path)
    if mode == "inspect":
        return json.loads(files["schema.json"])
    if mode == "run":
        folder.mkdir(parents=True, exist_ok=False)
        for name, value in files.items():
            with (folder / name).open("xb") as f:
                f.write(value)
    elif mode == "verify":
        for name, value in files.items():
            require((folder / name).read_bytes() == value, f"复算不一致 {name}")
        if delivery is not None:
            actual = contract.read(delivery)
            contract.validate(case, actual)
            for field in report:
                # The external contract may omit the internal grouping tables.
                if field in ("groups", "metrics") and field not in actual:
                    continue
                require(field in actual and contract.equal(actual[field], report[field]),
                        f"交付与复算不一致 {field}")
    else:
        raise ValueError("未知操作")
    return report


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("mode", choices=["inspect", "run", "verify"])
    p.add_argument("data", type=Path)
    p.add_argument("rules", type=Path)
    p.add_argument("folder", type=Path, nargs="?")
    p.add_argument("--case", required=True, type=Path)
    p.add_argument("--delivery", type=Path)
    a = p.parse_args()
    if (a.mode == "inspect") != (a.folder is None):
        p.error("inspect 不接收输出目录，run 和 verify 需要输出目录")
    try:
        result = execute(a.mode, a.data, a.rules, a.folder, a.case, a.delivery)
    except (OSError, ValueError, csv.Error, DecimalException, RuntimeError) as err:
        p.error(f"汇总表审查未完成，勿交付残缺结果。{err}")
    output = result if a.mode == "inspect" else {k: result[k] for k in ("status", "counts")}
    print(json.dumps(output, ensure_ascii=True, indent=2))


if __name__ == "__main__":
    main()
