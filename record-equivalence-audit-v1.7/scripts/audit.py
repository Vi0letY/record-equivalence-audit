"""Read-only, dictionary-driven audit of one comparable metric per CSV."""
import argparse
import csv
import hashlib
import io
import json
import re
import sys
from collections import Counter, defaultdict
from decimal import Decimal, Inexact, localcontext, DecimalException
from pathlib import Path

import schema
import text_rules

VERSION = "1.4.0"
UNIQUE, SAME, CONFLICT, REVIEW = STATES = ("无重复", "等价重复", "数值冲突", "无法判断")
OPS = {"strip": str.strip, "upper": str.upper, "lower": str.lower}
NUM = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
FIELDS = ("row_id", "normalized_key", "normalized_value", "normalized_unit", "factor",
          "interval", "group_id", "related_rows", "status", "reason", "rule_source")


def number(s):
    if not isinstance(s, str) or len(s) > 100 or not NUM.fullmatch(s.strip()):
        return None
    try:
        x = Decimal(s.strip())
        return x if abs(x.as_tuple().exponent) <= 100 else None
    except DecimalException:
        return None


def fmt(x):
    if x == 0:
        return "0"
    s = format(x, "f")
    return s.rstrip("0").rstrip(".") if "." in s else s


def present(x):
    return isinstance(x, str) and bool(x.strip())


def suspect(text):
    """Flag nonprinting storage artifacts. Never silently drop them from a key."""
    return any(ch in "\ufffd\ufeff\u200b\u2060" or ord(ch) < 32 or 127 <= ord(ch) <= 159
               for ch in text)


def strings(x):
    return isinstance(x, list) and all(present(a) for a in x)


def unique_object(pairs):
    out = {}
    for k, v in pairs:
        if k in out:
            raise ValueError(f"规则字段重复 {k}")
        out[k] = v
    return out


def validate(c):
    allowed = {"key", "key_source", "normalize", "key_missing", "value", "unit",
               "fixed_unit", "target", "factors", "unit_source", "protected", "rounding",
               "numeric_missing", "missing_source", "protected_match", "unrelated_units", "qc"}
    if not isinstance(c, dict) or set(c) - allowed:
        raise ValueError("规则应为对象，请检查未知配置项")
    keys = c.get("key", [])
    if not strings(keys) or len(keys) != len(set(keys)):
        raise ValueError("key 应为不重复的字段名数组，无依据时用 []")
    for name in ("key_source", "value", "unit", "fixed_unit", "target", "unit_source", "missing_source"):
        if name in c and not isinstance(c[name], str):
            raise ValueError(f"{name} 必须是字符串")
    if "unit" in c and "fixed_unit" in c:
        raise ValueError("行单位和整列固定单位不能同时指定")
    ignored = c.get("unrelated_units", {})
    if (not isinstance(ignored, dict) or (ignored and not c.get("fixed_unit"))
            or any(not present(k) or not present(v) for k,v in ignored.items())):
        raise ValueError("unrelated_units 仅用于固定单位，逐列提供不相关的字典依据")
    if not strings(c.get("protected", [])):
        raise ValueError("protected 应为字符串数组")
    if c.get("protected_match","strip") not in ("strip","exact"):
        raise ValueError("protected_match 只能为 strip 或 exact")
    if c.get("protected_match","strip") == "strip" and any(v != v.strip() for v in c.get("protected", [])):
        raise ValueError("保留文本含外围空白，请核实是否应使用 exact")
    missing = c.get("numeric_missing", [])
    if not strings(missing) or any(number(v) is None for v in missing):
        raise ValueError("numeric_missing 必须使用有限十进制字符串")
    if missing and not present(c.get("missing_source")):
        raise ValueError("数值缺失码须填写 missing_source，不能从本批数值推断")
    for name in ("normalize", "key_missing"):
        d = c.get(name, {})
        if not isinstance(d, dict) or any((keys and k not in keys) or not strings(v) for k, v in d.items()):
            raise ValueError(f"请检查 {name} 与主键字段的对应关系")
    if any(op not in OPS for ops in c.get("normalize", {}).values() for op in ops):
        raise ValueError("未知主键规范化方式")
    factors = c.get("factors", {})
    if not isinstance(factors, dict) or not all(present(k) for k in factors):
        raise ValueError("单位映射应为非空单位名到十进制字符串的对象")
    for symbol, raw in factors.items():
        f = number(raw)
        if f is None or f <= 0 or (symbol == c.get("target") and f != 1):
            raise ValueError(f"无效的单位乘数 {symbol}，目标单位乘数必须为 1")
    if "qc" in c:
        q = c["qc"]
        if (not isinstance(q, dict) or set(q) - {"min", "max", "integer", "source"}
                or not present(q.get("source")) or not present(c.get("target"))
                or type(q.get("integer", False)) is not bool
                or not ("min" in q or "max" in q or q.get("integer"))):
            raise ValueError("qc 需要依据、目标单位和至少一项明确条件")
        for kind in ("min", "max"):
            if kind in q and number(q[kind]) is None:
                raise ValueError("qc 界限须为有限十进制字符串")
        if "min" in q and "max" in q and number(q["min"]) > number(q["max"]):
            raise ValueError("qc 上下限颠倒")
    if "rounding" in c:
        r = c["rounding"]
        if not isinstance(r, dict) or set(r) - {"mode", "step_column", "source"}:
            raise ValueError("舍入规则结构错误")


def get_key(row, c):
    keys = c.get("key")
    if not keys or not present(c.get("key_source")):
        return None, "缺少明确主键或主键依据"
    values = []
    for name in keys:
        v = row.get(name, "")
        if suspect(v):
            return None, f"主键 {name} 含可疑编码或控制字符，需核对原件"
        missing = c.get("key_missing", {}).get(name, [])
        if not present(v) or v in missing:
            return None, f"主键缺失 {name}"
        for op in c.get("normalize", {}).get(name, []):
            v = OPS[op](v)
        if not present(v) or v in missing:
            return None, f"规范化后主键缺失 {name}"
        values.append(v)
    return tuple(values), ""


def measure(row, c, out, numeric_missing):
    raw = row.get(c.get("value"), "")
    unit = row.get(c.get("unit"), c.get("fixed_unit", ""))
    if suspect(raw) or suspect(unit):
        return None, "数值或单位含可疑编码或控制字符，需核对原件"
    errors = []
    x = number(raw)
    token = raw if c.get("protected_match") == "exact" else raw.strip()
    if not present(raw):
        errors.append("数值或字段缺失")
    elif token in c.get("protected", []):
        errors.append("命中字典保留文本，未参与换算")
    elif raw.lstrip().startswith(("<", ">", "≤", "≥")):
        errors.append("界限不能作为确定值")
    elif x is None:
        errors.append("无法解析为确定数值")
    elif x in numeric_missing:
        errors.append(f"换算前等于字典缺失码 {fmt(x)}，保留原文")
    if not present(c.get("unit_source")) or not present(c.get("target")):
        errors.append("缺少单位依据或目标单位")
    if not present(unit):
        errors.append("单位缺失")
    elif unit not in c.get("factors", {}):
        errors.append("单位未获字典映射")
    if errors:
        return None, "。".join(errors)
    f = number(c["factors"][unit])
    y = x * f
    q = c.get("qc", {})
    violations = []
    if "min" in q and y < number(q["min"]):
        violations.append("低于下限 " + q["min"])
    if "max" in q and y > number(q["max"]):
        violations.append("高于上限 " + q["max"])
    if q.get("integer") and y != y.to_integral_value():
        violations.append("不满足整数约束")
    if violations:
        return None, f"QC 待确认，候选值 {fmt(y)} {c['target']} " + "、".join(violations)
    out.update(normalized_value=fmt(y), normalized_unit=c["target"], factor=fmt(f))
    if "rounding" not in c:
        return (y, y, True, True), ""
    r = c["rounding"]
    if r.get("mode") != "half_up" or not present(r.get("source")) or not present(r.get("step_column")):
        return None, "舍入约定不完整或不支持"
    step = number(row.get(r["step_column"]))
    if step is None or suspect(row[r["step_column"]]) or step <= 0 or x % step != 0:
        return None, "舍入步长缺失、无效或与记录不符"
    half = step * f / 2
    lo, hi = y - half, y + half
    # HALF_UP rounds ties away from zero. Neither endpoint rounds to zero.
    out["interval"] = ("[" if y > 0 else "(") + fmt(lo) + ", " + fmt(hi) + ("]" if y < 0 else ")")
    return (lo, hi, y > 0, y < 0), ""


def disjoint(bounds):
    lo = max(b[0] for b in bounds)
    hi = min(b[1] for b in bounds)
    if lo != hi:
        return lo > hi
    return any((a == lo and not left) or (b == hi and not right) for a, b, left, right in bounds)


def decide(members):
    known = [m for m in members if m["_bounds"] is not None]
    if len(known) > 1 and disjoint([m["_bounds"] for m in known]):
        return CONFLICT, "可比较记录的数值或舍入区间无共同交集"
    if len(known) < len(members):
        return REVIEW, "组内存在未决记录，不能确认全组等价"
    if len(known) == 1:
        return UNIQUE, "该主键仅出现一次，未评估其他质量问题"
    if len({m["normalized_value"] for m in known}) == 1:
        return SAME, "同键且规范值相同，仅表示记录等价"
    return REVIEW, "舍入区间相容，规范值不同，无法确认等价"


def counts(records):
    n = Counter(rec["status"] for rec in records)
    return {s: n[s] for s in STATES}


def audit(rows, c, issues=()):
    validate(c)
    def errors(*roles):
        return "。".join(d["reason"] for d in issues if d["role"] in roles)
    key_error, value_error, step_error = errors("key"), errors("unit","value"), errors("step")
    numeric_missing = {number(v) for v in c.get("numeric_missing", [])}
    buckets = defaultdict(list)
    records, groups = [], []
    converted = changed_keys = 0
    for i, row in enumerate(rows, 1):
        m = dict.fromkeys(FIELDS, "")
        key, problem = (None, key_error) if key_error else get_key(row, c)
        bounds, issue = ((None, value_error) if value_error else measure(row, c, m, numeric_missing))
        if step_error and not value_error:
            bounds, issue = None, "。".join(filter(None,(issue,step_error)))
            m["interval"] = ""
        m.update(row_id=i, _bounds=bounds, status=REVIEW,
                 reason="。".join(dict.fromkeys(t for t in [problem, issue] if t)))
        m["rule_source"] = " | ".join(t for t in (c.get("key_source"), c.get("unit_source"),
                                                  c.get("rounding", {}).get("source"),
                                                  c.get("missing_source"), c.get("qc", {}).get("source")) if present(t))
        if key is not None:
            buckets[key].append(m)
            m["normalized_key"] = json.dumps(key, ensure_ascii=False)
            changed_keys += key != tuple(row[k] for k in c["key"])
        if m["normalized_unit"]:
            converted += row.get(c.get("unit"), c.get("fixed_unit")) != c["target"]
        records.append(m)

    for n, (key, members) in enumerate(buckets.items(), 1):
        gid = f"G{n:02d}"
        status, reason = decide(members)
        pending = [m["row_id"] for m in members if m["_bounds"] is None]
        ids = [m["row_id"] for m in members]
        for m in members:
            m["group_id"] = gid
            # Large groups share a single index instead of repeating a quadratic list.
            m["related_rows"] = (json.dumps([i for i in ids if i != m["row_id"]])
                                 if len(ids) <= 32 else f"groups.json#{gid}")
            if m["_bounds"] is not None:
                m.update(status=status, reason=reason)
        groups.append(dict(group_id=gid, key=key, status=status, reason=reason,
                           rows=ids, unresolved_rows=pending,
                           values=[m["normalized_value"] or None for m in members]))
    for m in records:
        del m["_bounds"]
    summary = dict(input_rows=len(rows), output_rows=len(records), group_count=len(groups),
                   ungrouped=sum(not m["group_id"] for m in records),
                   unit_conversions=converted, key_changes=changed_keys,
                   by_row=counts(records), by_group=counts(groups),
                   deleted=0, overwritten=0, imputed=0)
    if (len(rows) != sum(summary["by_row"].values()) or
            sum(len(g["rows"]) for g in groups) + summary["ungrouped"] != len(rows)):
        raise RuntimeError("行数核对失败")
    return records, groups, summary


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def prepare(data, rules, delimiter=",", dictionary=None, order=None):
    raw, config = data.read_bytes(), rules.read_bytes()
    provided = json.loads(config.decode("utf-8-sig"), object_pairs_hook=unique_object)
    external = dictionary.read_bytes() if dictionary is not None else None
    if isinstance(provided,dict) and "text_bindings" in provided:
        if external is None:
            raise ValueError("text_bindings 需要 --dictionary 原始文本")
        c, paths = text_rules.resolve(provided,external,dictionary.name,order)
    else:
        if order is not None:
            raise ValueError("--order 仅适用于有版本定位的文字字典")
        reference = (json.loads(external.decode("utf-8-sig"), object_pairs_hook=unique_object,
                                parse_float=Decimal, parse_int=Decimal) if external is not None else None)
        c, paths = schema.bind(provided, reference, dictionary.name if dictionary else "")
    validate(c)
    reader = csv.reader(io.StringIO(raw.decode("utf-8-sig"), newline=""), delimiter=delimiter, strict=True)
    header = next(reader, [])
    extra = ["audit_" + k for k in FIELDS]
    if (not header or not all(present(h) and not suspect(h) for h in header) or len(header) != len(set(header))
            or set(extra).intersection(header)):
        raise ValueError("表头为空、重复或与审查字段重名")
    check = schema.inspect(header,c,paths)
    if paths.get("unresolved"):
        check["issues"] = [dict(code="TEXT_UNRESOLVED",role=role,column=None,
                                reason=paths["unresolved"]) for role in ("key","value")]
    if paths:
        check.update(dictionary=dictionary.name, dictionary_sha256=hashlib.sha256(external).hexdigest())
    rows = []
    for i, values in enumerate(reader, 1):
        if len(values) != len(header):
            raise ValueError(f"第 {i} 条记录列数不匹配，未跳过或补齐")
        rows.append(dict(zip(header, values)))
    return raw,config,c,header,extra,rows,check


def run(data, rules, dest, case_id, delimiter=",", dictionary=None, order=None):
    raw,config,c,header,extra,rows,check = prepare(data,rules,delimiter,dictionary,order)
    with localcontext() as ctx:
        ctx.prec = 1024
        ctx.traps[Inexact] = True
        records, groups, summary = audit(rows, c, check["issues"])
    dest.mkdir(parents=True, exist_ok=False)
    (dest / "source.csv").write_bytes(raw)
    write_json(dest / "schema.json",check)
    if check["bindings"]:
        (dest / "config.json").write_bytes(config)
        write_json(dest / "rules.json",c)
    else:
        (dest / "rules.json").write_bytes(config)
    with (dest / "rows.csv").open("x", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(header + extra)
        for row, rec in zip(rows, records, strict=True):
            writer.writerow(list(row.values()) + [rec[k] for k in FIELDS])
    write_json(dest / "groups.json", groups)
    result = dict(case_id=case_id, version=VERSION, python=sys.version.split()[0],
                  status="empty" if not rows else ("review" if summary["by_row"][REVIEW] or
                                                    summary["by_row"][CONFLICT] else "ok"),
                  summary=summary, sources=[data.name, rules.name], delimiter=delimiter,
                  sha256={p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                          for p in sorted(dest.iterdir())},
                  uncertainty="仅审查本表记录等价性。冲突不判定真值，未决项见 rows.csv，未评估范围有效性。")
    write_json(dest / "result.json", result)
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for arg in ("data", "rules", "dest"):
        p.add_argument(arg, type=Path)
    p.add_argument("--case-id", required=True)
    p.add_argument("--tsv", action="store_true")
    p.add_argument("--dictionary", type=Path)
    p.add_argument("--order", type=Path)
    args = p.parse_args()
    try:
        result = run(args.data, args.rules, args.dest, args.case_id, "\t" if args.tsv else ",", args.dictionary,args.order)
    except FileExistsError:
        p.error("输出路径已存在，请指定新目录，不覆盖既有文件")
    except (OSError, ValueError, csv.Error, DecimalException, RuntimeError) as e:
        p.error(f"审查未完成，请勿使用残缺输出。{e}")
    print(json.dumps(result["summary"], ensure_ascii=True))


if __name__ == "__main__":
    main()
