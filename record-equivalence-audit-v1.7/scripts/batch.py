"""Produce and recheck per-table evidence and a current-batch JSON report."""
import argparse
import csv
import json
import sys
from decimal import DecimalException
from pathlib import Path
from tempfile import TemporaryDirectory

import contract

from audit import CONFLICT, REVIEW, VERSION, counts, present, run, prepare, unique_object


def read_json(p):
    return json.loads(p.read_text(encoding="utf-8-sig"), object_pairs_hook=unique_object)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def evidence(group, rows):
    """Two extremal witnesses suffice for an empty intersection of 1-D intervals."""
    pending = set(group["unresolved_rows"])
    known = [i for i in group["rows"] if i not in pending]
    if group["status"] == CONFLICT:
        from decimal import Decimal
        def bounds(i):
            row = rows[i-1]
            span = row["audit_interval"]
            if not span:
                x = Decimal(row["audit_normalized_value"])
                return (x, False), (x, True)
            lo, hi = map(Decimal, span[1:-1].split(","))
            return (lo, span[0] == "("), (hi, span[-1] == "]")
        left = max(known, key=lambda i: bounds(i)[0])
        right = min(known, key=lambda i: bounds(i)[1])
        require(left != right, "冲突证据缺少不同记录")
        def label(i):
            r = rows[i-1]
            return f"第{i}行 " + (r["audit_interval"] or r["audit_normalized_value"])
        return f"{label(left)} 与{label(right)} 无共同可能值"
    if pending:
        at = min(pending)
        tail = "" if len(pending)==1 else f"等 {len(pending)} 行"
        return f"第{at}行{tail}缺少比较依据。{rows[at-1]['audit_reason']}"
    return group["reason"]


def collect(folder, name, value_field, compact):
    meta = read_json(folder/"result.json")
    groups = read_json(folder/"groups.json")
    with (folder/"rows.csv").open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    with (folder/"source.csv").open(encoding="utf-8-sig", newline="") as f:
        raw = list(csv.DictReader(f, delimiter=meta["delimiter"]))
    members, details, unresolved = {}, {}, set()
    conflicts = []
    links = 0
    for g in groups:
        gid, ids = g["group_id"], g["rows"]
        require(gid not in details and ids and ids == sorted(set(ids)), "重复组号或成员异常")
        require(all(1 <= i <= len(rows) and i not in members for i in ids), "分组重复或行号越界")
        require(all(rows[i-1]["audit_group_id"] == gid for i in ids), "组号与行不一致")
        require(set(g["unresolved_rows"]).issubset(ids), "未决行越界")
        unresolved.update(g["unresolved_rows"])
        members.update(dict.fromkeys(ids, g))
        links += len(ids) ** 2
        details[gid] = evidence(g, rows)
        if g["status"] == CONFLICT:
            active = [i for i in ids if rows[i-1]["audit_status"] == CONFLICT]
            require(len(active) >= 2, "冲突组缺少证据")
            conflicts.append(active)
    require(compact or links <= 1_000_000, "组成员展开超过百万项，请使用 --compact，按组号查阅 groups.json")
    records = []
    for i, (original, r) in enumerate(zip(raw, rows, strict=True), 1):
        require(all(r[k] == v for k,v in original.items()) and int(r["audit_row_id"]) == i,
                f"{name} 第{i}行原文或顺序不一致")
        g = members.get(i)
        who = g["group_id"] if g else ""
        require(who == r["audit_group_id"], "分组成员漏列")
        status = r["audit_status"]
        pending = not g or i in unresolved
        require(status == (REVIEW if pending else g["status"]), "分组状态不一致")
        v = r["audit_normalized_value"] or None
        reason = r["audit_reason"] if pending else details[who]
        if v is not None:
            reason = f"{v} {r['audit_normalized_unit']}。{reason}"
        entry = dict(table=name, row=i, raw=original, status=status, reason=reason)
        entry[value_field] = v
        if compact:
            entry["group_id"] = who or None
        else:
            entry["members"] = g["rows"] if g else []
        records.append(entry)
    stats = meta["summary"]
    require(counts(records) == stats["by_row"] and counts(groups) == stats["by_group"]
            and len(records) == stats["output_rows"] == stats["input_rows"]
            and len(records) - len(members) == stats["ungrouped"], "行、组、摘要不一致")
    schema = read_json(folder/"schema.json")
    notes = list(dict.fromkeys(item["reason"] for item in schema["issues"]))
    if not records:
        notes.append("空表")
    for subset in conflicts:
        notes.append("第" + "、".join(map(str, subset)) + "行数值冲突")
    if stats["by_row"][REVIEW]:
        notes.append(f"{stats['by_row'][REVIEW]} 行待确认")
    if stats["ungrouped"]:
        notes.append(f"{stats['ungrouped']} 行未分组")
    if not notes:
        notes.append("未发现冲突或未决项")
    rules = read_json(folder/"rules.json")
    refs = [rules.get(k) for k in ("key_source", "unit_source", "missing_source")]
    refs.append(rules.get("rounding", {}).get("source"))
    refs.append(rules.get("qc", {}).get("source"))
    source = dict(table=name, evidence=folder.name, rules=meta["sources"][1],
                  target=rules.get("target"), references=[v for v in refs if present(v)],
                  status=meta["status"], input_sha256=meta["sha256"]["source.csv"],
                  rules_sha256=meta["sha256"]["rules.json"],
                  schema_issues=schema["issues"], bindings=schema["bindings"])
    if schema["bindings"]:
        source.update(dictionary=schema["dictionary"],dictionary_sha256=schema["dictionary_sha256"],
                      config_sha256=meta["sha256"]["config.json"])
    return records, source, name + "（" + "，".join(notes) + "）"


def generate(tables, dest, case_id, field="value", compact=False, dictionary=None, order=None):
    require(tables and present(case_id), "请提供表和真实案例标识")
    require(present(field) and field not in {"table","row","raw","status","reason","members","group_id"},
            "规范值字段名为空或重名")
    require(len({data.name for data,_ in tables}) == len(tables), "表文件名重复，不能唯一定位")
    dest.mkdir(parents=True, exist_ok=False)
    all_rows, sources, notes = [], [], []
    for n, (data, config) in enumerate(tables, 1):
        folder = dest/f"table-{n:02d}"
        run(data, config, folder, case_id, "\t" if data.suffix.lower() == ".tsv" else ",", dictionary,order)
        rows, source, note = collect(folder, data.name, field, compact)
        all_rows.extend(rows)
        sources.append(source)
        notes.append(note)
    require(dictionary is None or any(s["bindings"] for s in sources),
            "指定了 --dictionary 但没有任何 bindings，无法确认字段来源")
    report = dict(case_id=case_id, records=all_rows, counts=counts(all_rows), sources=sources,
                  uncertainty="。".join(notes)+"。仅审查记录等价性，不裁定真值。")
    with (dest/"result.json").open("x", encoding="utf8", newline="\n") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
        f.write("\n")
    return report


def verify(tables, dest, case_id, field="value", compact=False, delivery=None, dictionary=None, order=None,
           case=None):
    """Replay against the declared external inputs, not just their stored snapshots."""
    require(case is None or delivery is not None, "--case 须与 --delivery 一起使用")
    with TemporaryDirectory() as tmp:
        expected = Path(tmp)/"expected"
        report = generate(tables, expected, case_id, field, compact, dictionary,order)
        for path in sorted(expected.rglob("*")):
            if path.is_file():
                rel = path.relative_to(expected)
                require(path.read_bytes() == (dest/rel).read_bytes(), f"复算不一致 {rel}")
        if delivery is not None:
            if case is not None:
                contract.validate(contract.read(case), contract.read(delivery))
            actual = read_json(delivery)
            require(isinstance(actual,dict), "外层交付必须是 JSON 对象")
            for key, value in report.items():
                require(key in actual and json.dumps(actual[key],sort_keys=True)==json.dumps(value,sort_keys=True),
                        f"外层交付与复算不一致 {key}")
    return report


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=["inspect","run", "verify"])
    p.add_argument("dest", type=Path, nargs="?")
    p.add_argument("--dictionary",type=Path)
    p.add_argument("--order",type=Path)
    p.add_argument("--table", action="append", nargs=2, metavar=("DATA","RULES"), required=True, type=Path)
    p.add_argument("--case-id")
    p.add_argument("--value-field", default="value")
    p.add_argument("--compact", action="store_true")
    p.add_argument("--delivery", type=Path)
    p.add_argument("--case", type=Path)
    args = p.parse_args()
    if args.case and (args.action != "verify" or not args.delivery):
        p.error("--case 仅用于 verify --delivery")
    params = (args.table, args.dest, args.case_id, args.value_field, args.compact)
    try:
        if args.action == "inspect":
            if args.dest or args.delivery:
                p.error("inspect 仅输出到控制台，不接收输出目录或交付路径")
            checks = []
            for data,config in args.table:
                *_,rows,check = prepare(data,config,"\t" if data.suffix.lower()==".tsv" else ",",args.dictionary,args.order)
                checks.append(dict(table=data.name,rows=len(rows),**check))
            require(not args.dictionary or any(ch["bindings"] for ch in checks),
                    "指定了字典但未绑定字段")
            print(json.dumps(checks,ensure_ascii=False,indent=2))
            return
        if not args.dest or not args.case_id:
            p.error("run 和 verify 需要输出目录和 --case-id")
        if args.action == "run":
            if args.delivery:
                p.error("--delivery 仅用于 verify")
            report = generate(*params,dictionary=args.dictionary,order=args.order)
        else:
            report = verify(*params, delivery=args.delivery, dictionary=args.dictionary, order=args.order,
                            case=args.case)
    except (OSError, ValueError, csv.Error, DecimalException, RuntimeError) as e:
        p.error(f"批次未通过，勿交付残缺输出。{e}")
    print(json.dumps(dict(action=args.action,version=VERSION,counts=report["counts"])))


if __name__ == "__main__":
    main()
