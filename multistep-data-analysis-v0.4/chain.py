"""Read-only group descriptives bound across import, cleaning, figure and report."""
import argparse
from collections import Counter, defaultdict
from decimal import InvalidOperation
from fractions import Fraction
import html
import json
from pathlib import Path
import sqlite3
import sys
import unicodedata

import chain_io
from chain_io import (
    Stop, CHANNELS, ROW_ID, as_decimal, bare, csv_bytes, display, emit,
    exact, guard, load_source, read_json, recover, schema_check, sha, typed, validate_plan, words,
)

VERSION = "0.4.0"
FILE_MAP = {
    "ledger": "source_audit.jsonl", "clean": "clean.csv", "summary": "group_summary.csv",
    "figure": "figure.svg", "report": "report.md", "quality": "quality.json",
    "query": "query.txt", "plan": "plan.lock.json",
}


def condition(value, rules, rp, sentinels, valid, review):
    if value is None and rules["null_policy"] == "review":
        return "unresolved_value", "SQL_NULL_requires_review", None, False
    if value is None or (type(value) is str and value in rules["missing_text"]):
        return "missing", "null_or_exact_text_missing_code", None, False
    if type(value) is float:
        d = recover(value, rp) if rp is not None else None
        if d is None:
            return "unresolved_precision", "REAL_has_no_verified_unique_decimal_grid_value", None, False
    else:
        d = as_decimal(str(value)) if type(value) in (str, int) else None
    if d is None:
        return ("invalid" if rules["invalid_policy"] == "exclude" else "unresolved_value",
                "not_an_accepted_decimal_lexeme", None, False)
    if d in sentinels:
        return "missing", "declared_numeric_missing_code", None, False
    if valid and not valid[0] <= d <= valid[1]:
        return "out_of_range", "outside_work_order_valid_interval", d, False
    alert = bool(review and not review[0] <= d <= review[1])
    return "included", ("retain_for_review" if alert else "allowed_measurement"), d, alert


def clean_rows(rows, plan, mapped, valid, review):
    guard(bool(rows), "import", "empty source table")
    rules = plan["clean"]
    sentinels = {as_decimal(s) for s in rules["missing_numeric"]}
    rp = plan["source"].get("real_policy")
    ledger, duplicates, seen = [], defaultdict(list), set()
    for row_id, sample, group, value in rows:
        row, sr = typed(row_id), typed(sample)
        guard(row[0] in ("text", "integer") and ROW_ID.fullmatch(row[1]) and row[1] not in seen,
              "import", "source row identifier absent, colliding, or not a stable token")
        seen.add(row[1])
        claim = mapped.get(typed(group))
        if sr[0] not in ("text", "integer") or not ROW_ID.fullmatch(sr[1]):
            decision, reason, decimal, flag = "invalid_sample_key", "sample_identity_unresolved", None, False
        elif claim is None:
            decision, reason, decimal, flag = "unmapped_group", "group_type_and_value_not_approved", None, False
        elif not claim["include"]:
            decision, reason, decimal, flag = "not_requested", "group_excluded_by_work_order", None, False
        else:
            decision, reason, decimal, flag = condition(value, rules, rp, sentinels, valid, review)
        vk, vt = typed(value)
        guard(vt is None or len(vt) <= 256, "import", f"{row[1]}: measurement exceeds ledger limit")
        tg, gv = typed(group)
        guard(gv is None or len(gv) <= 256, "import", f"{row[1]}: group value exceeds ledger limit")
        guard(sr[1] is None or len(sr[1]) <= 256, "import", f"{row[1]}: sample identity exceeds ledger limit")
        item = {
            "row_id": row[1], "row_storage": row[0], "sample_id": sr[1], "sample_storage": sr[0],
            "group_storage": tg, "group_raw": gv, "group": claim["label"] if claim else None,
            "value_storage": vk, "raw_value": vt, "decimal": exact(decimal) if decimal is not None else None,
            "decision": decision, "reason": reason, "review": flag, "retained_row": None
        }
        ledger.append(item)
        if sr[0] in ("text", "integer") and ROW_ID.fullmatch(sr[1]):
            duplicates[sr].append(item)
    ledger.sort(key=lambda row: row["row_id"])
    for rr in duplicates.values():
        if len(rr) <= 1 or all(x["decision"] == "not_requested" for x in rr):
            continue
        rr.sort(key=lambda row: row["row_id"])
        methods = {(x["group"], x["decision"], x["decimal"]) for x in rr}
        if len(methods) == 1 and rr[0]["decision"] == "included" and rules["duplicate"] == "identical_keep_first":
            for x in rr[1:]:
                x.update(decision="duplicate", reason="identical_sample_and_decimal_kept_first", review=False,
                         retained_row=rr[0]["row_id"])
        else:
            for x in rr:
                x["prior_decision"] = x["decision"]
                x.update(decision="unresolved_repeat", reason="repeated_sample_requires_resolution", review=False)
    return ledger


def grouped(accepted, ordered):
    by = defaultdict(list)
    for row in accepted:
        by[row["group"]].append(Fraction(row["decimal"]))
    result = {}
    for label in ordered:
        a = sorted(by[label])
        n = len(a)
        result[label] = {"n": n, "sum": exact(sum(a)) if n else "0", "mean": exact(sum(a)/n) if n else None,
                         "median": exact((a[(n-1)//2]+a[n//2])/2) if n else None,
                         "min": exact(a[0]) if n else None, "max": exact(a[-1]) if n else None}
    return result


def chart(summary, ordered, metric, linked):
    e = html.escape
    def cells(s):
        return sum(2 if unicodedata.east_asian_width(c) in ("W","F") else 1 for c in s)
    ready = [summary[k] for k in ordered if summary[k]["n"]]
    low = min(Fraction(s["min"]) for s in ready)
    high = max(Fraction(s["max"]) for s in ready)
    left = max(130, max(cells(x) for x in ordered)*8+35)
    right, row_h, first = left+480, 38, 67
    width = max(right+128, 8*(cells(metric["unit"])+64)+24, 12*(cells(metric["label"])+10)+24)
    cap = 0 if high != low else Fraction(1)
    lo, hi = low - cap, high + cap
    def pos(num):
        return display(Fraction(left) + (right-left)*(Fraction(num)-lo)/(hi-lo), 6)
    h = first + row_h*len(ordered) + 50
    result = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{h}" '
              f'viewBox="0 0 {width} {h}" data-cohort-sha256="{linked}" role="img">',
              '<rect width="100%" height="100%" fill="white"/>',
              '<g fill="#172533" font-family="DejaVu Sans,sans-serif" font-size="13">',
              f'<text x="24" y="25" font-size="17" font-weight="700">{e(metric["label"])} by group</text>',
              f'<text x="24" y="46">{e(metric["unit"])} · dot: mean; line: observed min–max (not a CI)</text>']
    for idx, label in enumerate(ordered):
        y = first + row_h*idx + 10
        s = summary[label]
        result.append(f'<text x="24" y="{y+4}">{e(label)}</text>')
        a, b, m = (pos(s[k]) for k in ("min", "max", "mean"))
        result += [
            f'<g data-group="{e(label)}" data-n="{s["n"]}" data-mean="{s["mean"]}">',
            f'<line x1="{a}" x2="{b}" y1="{y}" y2="{y}" stroke="#24466f" stroke-width="2.5"/>',
            f'<line x1="{a}" x2="{a}" y1="{y-5}" y2="{y+5}" stroke="#24466f"/>',
            f'<line x1="{b}" x2="{b}" y1="{y-5}" y2="{y+5}" stroke="#24466f"/>',
            f'<circle cx="{m}" cy="{y}" r="5" fill="#18628d"/>',
            f'<text x="{right+28}" y="{y+4}">n={s["n"]}</text>',
            '</g>']
    y = h - 40
    result.append(f'<line x1="{left}" x2="{right}" y1="{y}" y2="{y}" stroke="#172533"/>')
    ticks = [lo + (hi-lo)*n/4 for n in range(5)]
    labels = [exact(v) for v in ticks]
    # Omit intermediate ticks when exact labels are too wide; keep truthful scale.
    if max(map(len, labels)) > 15:
        ticks, labels = [lo,hi], [exact(lo),exact(hi)]
    for v, label in zip(ticks, labels):
        x = pos(v)
        anchor = "start" if v == lo else ("end" if v == hi else "middle")
        result.append(f'<line x1="{x}" x2="{x}" y1="{y}" y2="{y+5}" stroke="#172533"/>')
        result.append(f'<text x="{x}" y="{y+21}" text-anchor="{anchor}">{label}</text>')
    return ("\n".join(result+["</g>", "</svg>"])+"\n").encode()


def report(summary, order, ledger, dispositions, review_count, quality):
    def safe(value):
        return html.escape(str(value), quote=True).replace("|", "&#124;").replace("\n", " ")
    lines = [
        f"# {safe(order['case_id'])} 分析交接", "",
        f"来源：{safe(order['source']['provenance'])}", "",
        f"指标：{safe(order['metric']['label'])}；单位：{safe(order['metric']['unit'])}。", "",
        f"原始行 {len(ledger)}；保留 {dispositions.get('included', 0)}；"
        f"排除或待确认 {len(ledger)-dispositions.get('included', 0)}；保留复核 {review_count}。", "",
        "各处理决定：" + "，".join(f"{k}={v}" for k,v in sorted(dispositions.items())) + "。", "",
        f"清洗依据：{safe(order['clean']['basis'])}", "",
        f"分析依据：{safe(order['analysis']['basis'])}", "",
        "|组|n|精确和|精确均值|中位数|最小|最大|",
        "|---|---:|---:|---:|---:|---:|---:|"]
    for label, s in summary.items():
        lines.append("|"+"|".join([safe(label)] + [str(s[k]) if s[k] is not None else "—"
                      for k in ("n", "sum", "mean", "median", "min", "max")])+"|")
    lines += [
        "", "图中点是均值，线段是观察最小至最大值，不是置信区间。这里只做描述，不作因果或总体推断。", "",
        "各组均值、图与本报告绑定到同一次清洗的记录；复跑需原库、此次计划和本版入口。", "",
        f"- 源 SHA-256：{quality['source_sha256']}",
        f"- 纳入行 SHA-256：{quality['included_sha256']}",
        "- source_audit.jsonl 按行保留原记录与处理；query.txt 记录只读导入口径；"
        " plan.lock.json 保留依据与阈值。", "", "## 不确定性"]
    lines += ["- "+safe(x) for x in order["uncertainty"]]
    return ("\n".join(lines)+"\n").encode()


def check_roles(case, case_raw, task_raw, role_path, delivery, resolved, values):
    """Read a separately reviewed role→field contract, not the projection's inverse."""
    names = {role: role for role in CHANNELS}
    card = None
    if role_path is not None:
        raw = bare(role_path, 32768, "delivery")
        try:
            card = read_json(raw, "roles")
            task = task_raw.decode("utf-8-sig")
        except (UnicodeError, Stop) as exc:
            raise Stop("delivery", "invalid role card or non-UTF8 task") from exc
        guard(type(card) is dict and set(card) == {"case_id", "case_sha256", "task_sha256", "aliases"}
              and card["case_id"] == case["case_id"] and card["case_sha256"] == sha(case_raw)
              and card["task_sha256"] == sha(task_raw),
              "delivery", "role card does not bind this case and task")
        aliases = card["aliases"]
        guard(type(aliases) is dict and aliases and aliases.keys() <= CHANNELS,
              "delivery", "specify only reviewed noncanonical roles in aliases")
        contract = case["output_contract"]
        props, required = contract.get("properties", {}), contract["required"]
        guard(type(props) is dict and type(required) is list, "delivery", "malformed alias contract")
        seen = set()
        for role, binding in aliases.items():
            guard(type(binding) is dict and set(binding) == {"field", "source", "quote"},
                  "delivery", f"{role}: field, source and quote required")
            field, source, quote = binding["field"], binding["source"], binding["quote"]
            guard(words(field, 128) and field not in CHANNELS | {"case_id"}
                  and (field in props or field in required),
                  "delivery", f"{role}: alias must be a declared noncanonical output field")
            guard(words(quote, 512) and quote != field and quote not in seen,
                  "delivery", f"{role}: distinct evidence excerpt required")
            seen.add(quote)
            if source == "task.md":
                guard(field in quote and quote in task, "delivery", f"{role}: field excerpt not in original task")
            else:
                prop = props.get(field)
                guard(source == "description" and type(prop) is dict and
                      isinstance(prop.get("description"), str) and quote in prop["description"],
                      "delivery", f"{role}: excerpt not in original property description")
            names[role] = field
    guard(len(set(names.values())) == len(CHANNELS) and set(resolved) == {"case_id", *names.values()},
          "delivery", "need all six roles once; noncanonical names require independent --roles evidence")
    for role, field in names.items():
        guard(delivery[field] == role and emit(resolved[field]) == emit(values[role]),
              "delivery", f"{field}: does not contain independently declared {role}")
    return card


def build(case_path, task_path, source_path, plan_path, role_path=None):
    case_raw = bare(case_path, 1_000_000, "binding")
    task_raw = bare(task_path, 2_000_000, "binding")
    plan_raw = bare(plan_path, 500_000, "binding")
    case, plan, mappings, valid, review = validate_plan(case_raw, task_raw, plan_raw)
    rows, query = load_source(source_path, plan)
    ledger = clean_rows(rows, plan, mappings, valid, review)
    accepted = [x for x in ledger if x["decision"] == "included"]
    dispositions = dict(Counter(x["decision"] for x in ledger))
    labels = [g["label"] for g in plan["groups"] if g["include"]]
    review_count = sum(x["review"] for x in accepted)
    ledger_bytes = ("\n".join(json.dumps(x, ensure_ascii=False, sort_keys=True, allow_nan=False)
                              for x in ledger)+"\n").encode()
    clean_bytes = csv_bytes(["row_id","sample_id","group","value","review"],
                            [[x["row_id"],x["sample_id"],x["group"],x["decimal"],str(x["review"]).lower()]
                             for x in accepted])
    summary = grouped(accepted, labels)
    summary_bytes = csv_bytes(["group","n","sum","mean","median","min","max"],
                              [[g] + [s[k] for k in ("n","sum","mean","median","min","max")]
                               for g,s in summary.items()])
    quality = {
        "case_id": case["case_id"], "tool_version": VERSION,
        "tool_hashes": {name:sha(p.read_bytes()) for name,p in
                        (("chain.py",Path(__file__)),("chain_io.py",Path(chain_io.__file__)))},
        "source_sha256": plan["source"]["sha256"], "task_sha256": plan["task_sha256"],
        "case_sha256": plan["case_sha256"], "plan_sha256": sha(plan_raw),
        "ledger_sha256": sha(ledger_bytes), "included_sha256": sha(clean_bytes),
        "summary_sha256": sha(summary_bytes), "dispositions": dispositions,
        "source_count": len(ledger), "included_count": len(accepted), "review_count": review_count,
        "cleaning_basis": plan["clean"]["basis"], "analysis_basis": plan["analysis"]["basis"],
        "review_scope": "observed descriptive data; no inference or arbitrary script generation",
        "runtime": {"python": sys.version.split()[0], "sqlite": sqlite3.sqlite_version},
    }
    files = {FILE_MAP["ledger"]: ledger_bytes, FILE_MAP["clean"]: clean_bytes,
             FILE_MAP["summary"]: summary_bytes, FILE_MAP["query"]: (query+"\n").encode(),
             FILE_MAP["plan"]: plan_raw, FILE_MAP["quality"]: emit(quality)}
    blocked = {k:v for k,v in dispositions.items()
               if k in {"unresolved_repeat", "invalid_sample_key", "unmapped_group", "unresolved_precision",
                        "unresolved_value"}}
    empty = [label for label, s in summary.items() if not s["n"]]
    if blocked:
        return files, Stop("clean", f"unresolved decisions: {json.dumps(blocked, sort_keys=True)}")
    if empty:
        return files, Stop("analyze", f"required groups without accepted observations: {empty}")
    files[FILE_MAP["figure"]] = chart(summary, labels, plan["metric"], quality["included_sha256"])
    files[FILE_MAP["report"]] = report(summary, plan, ledger, dispositions, review_count, quality)
    fields = {
        "status": plan["delivery"]["status"],
        "sources": {k:quality[k] for k in ("source_sha256", "task_sha256","case_sha256","plan_sha256")}
                   | {"provenance": plan["source"]["provenance"]},
        "uncertainty": plan["uncertainty"],
        "change_log": [f"Applied approved data rules; source={len(ledger)}, included={len(accepted)}, review={review_count}.",
                       f"Recomputed group evidence and report from sha256:{quality['included_sha256']}."],
        "artifacts": FILE_MAP,
        "main_result": {
            "source_count": len(ledger), "included_count": len(accepted), "dispositions": dispositions,
            "groups": summary, "review_count": review_count, "included_sha256": quality["included_sha256"]
        },
    }
    resolved = {"case_id": case["case_id"]} | {k: fields[v] for k,v in plan["delivery"]["fields"].items()}
    try:
        guard(isinstance(case.get("output_contract"), dict) and "required" in case["output_contract"],
              "delivery", "case contract needs explicit required keys; adapt outside this narrow publisher")
        card = check_roles(case, case_raw, task_raw, role_path, plan["delivery"]["fields"], resolved, fields)
        if card is not None:
            quality["reviewed_role_card"] = card
            quality["reviewed_role_card_normalized_sha256"] = sha(emit(card))
            files[FILE_MAP["quality"]] = emit(quality)
        schema_check(resolved, case["output_contract"])
    except Stop as exc:
        return files, exc
    files["result.json"] = emit(resolved)
    files["COMPLETE.json"] = emit({"case_id": case["case_id"], "version": VERSION,
                                   "hashes": {k:sha(v) for k,v in files.items()}})
    return files, None


def verify_files(out,files):
    guard({p.name for p in out.iterdir()} == set(files), "verify", "actual artifact names differ")
    for name,data in files.items():
        guard(bare(out/name, max(len(data)+1,500_000), "verify") == data, "verify",
              f"{name}: differs from source replay")


def handle(args):
    run = args.command == "run"
    out = args.out
    if run:
        out.mkdir(exist_ok=False)
    else:
        guard(out.is_dir() and not out.is_symlink() and
              (out/"COMPLETE.json").is_file() and not (out/"FAILED.json").exists(),
              "verify", "no clean completion marker")
    try:
        files, failure = build(args.case, args.task, args.source, args.plan, args.roles)
    except Stop as ex:
        files, failure = {}, ex
    if run:
        written = []
        try:
            for name, data in files.items():
                with (out/name).open("xb") as stream:
                    stream.write(data)
                written.append(name)
        except OSError as exc:
            failure = Stop("write", f"output unavailable: {type(exc).__name__}")
        if failure is not None:
            with (out/"FAILED.json").open("xb") as stream:
                stream.write(emit({"status":"partial" if written else "failed", "failed_stage":failure.stage,
                                   "reason":failure.reason,"material":written}))
            raise failure
    else:
        guard(failure is None, "verify", f"independent source replay failed: {failure}")
        verify_files(out,files)
        if args.command == "publish":
            dest = args.dest
            guard(dest is not None, "delivery", "publish requires --dest")
            guard(not dest.is_symlink(), "delivery", "publish destination may not be a symlink")
            dest.mkdir(exist_ok=True)
            guard(not any(dest.iterdir()), "delivery", "publish needs a new or empty destination")
            # Whitelist only newly verified artifacts; result is written last.
            for name in FILE_MAP.values():
                with (dest/name).open("xb") as stream:
                    stream.write(files[name])
            with (dest/"result.json").open("xb") as stream:
                stream.write(files["result.json"])
            verify_files(dest,{k:v for k,v in files.items() if k!="COMPLETE.json"})
    summary = json.loads(files[FILE_MAP["quality"]])
    print(json.dumps({k:summary[k] for k in ("case_id","source_count","included_count","review_count")},
                     ensure_ascii=False))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("command", choices=("run","verify","publish"))
    for name in ("case","task","source","plan","out"):
        p.add_argument("--"+name, type=Path, required=True)
    p.add_argument("--dest",type=Path)
    p.add_argument("--roles", type=Path, help="separately frozen role evidence for noncanonical fields")
    try:
        handle(p.parse_args())
    except (Stop,OSError,ValueError,TypeError,KeyError,InvalidOperation) as exc:
        print(str(exc),file=sys.stderr)
        raise SystemExit(2) from None


if __name__ == "__main__":
    main()
