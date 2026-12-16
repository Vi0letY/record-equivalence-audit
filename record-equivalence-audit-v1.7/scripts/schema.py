"""Resolve explicit JSON paths and check column roles without guessing corrections."""
import json
from decimal import Decimal

BINDABLE = {
    "key", "value", "unit", "fixed_unit", "target", "factors", "normalize",
    "key_missing", "numeric_missing", "protected", "protected_match", "rounding"
}


def path_value(doc, path):
    if not isinstance(path, list) or not path:
        raise ValueError("字典定位必须为非空路径数组")
    current = doc
    for part in path:
        if isinstance(current, dict) and isinstance(part, str) and part in current:
            current = current[part]
        elif isinstance(current, list) and type(part) is int and 0 <= part < len(current):
            current = current[part]
        else:
            raise ValueError(f"字典路径不存在或类型错误 {path!r}")
    return current


def bind(config, dictionary, dictionary_name):
    """Copy from a separate source. No eval, fuzzy lookup, or silent override."""
    if not isinstance(config, dict):
        raise ValueError("配置应为 JSON 对象")
    rules = config.copy()
    paths = rules.pop("bindings", {})
    if not isinstance(paths, dict) or set(paths) - BINDABLE:
        raise ValueError("bindings 中含未知字段或结构错误")
    if paths and dictionary is None:
        raise ValueError("配置有 bindings，须提供 --dictionary 原始字典")
    for field, path in paths.items():
        value = path_value(dictionary, path)
        if field == "factors" and isinstance(value, dict):
            value = {k: str(v) if isinstance(v, Decimal) else v for k,v in value.items()}
        if field == "numeric_missing" and isinstance(value, list):
            value = [str(v) if isinstance(v, Decimal) else v for v in value]
        if field in rules and rules[field] != value:
            raise ValueError(f"配置与原始字典冲突 {field}，请复核 {path!r}")
        rules[field] = value
    for field, origin in (("key","key_source"), ("factors","unit_source"),
                          ("numeric_missing","missing_source")):
        if field in paths and origin not in rules:
            rules[origin] = dictionary_name + " " + json.dumps(paths[field], ensure_ascii=False)
    return rules, paths


def inspect(header, c, paths):
    signatures = [(name,"key") for name in c.get("key",[])]
    for role in ("value","unit"):
        if c.get(role):
            signatures.append((c[role],role))
    step = c.get("rounding",{}).get("step_column")
    if isinstance(step,str) and step.strip():
        signatures.append((step,"step"))
    issues = []
    def issue(code, role, col, message):
        issues.append(dict(code=code,role=role,column=col,reason=message))

    used = {}
    for name,role in signatures:
        if name not in header:
            issue("MISSING_COLUMN",role,name,f"表头缺少 {role} 列 {name}")
        if name in used:
            previous = used[name]
            # A unit may legitimately partition a reported group, but never use
            # a measurement as its own key or as its own precision or unit.
            if {previous,role} != {"key","unit"}:
                block = "key" if previous=="key" else role
                issue("ROLE_COLLISION",block,name,f"同一列 {name} 同时用于 {previous} 和 {role}，需复核")
        used[name] = role

    if c.get("fixed_unit"):
        ignored = c.get("unrelated_units",{})
        # Column names are a warning signal, never a basis for converting values.
        for col in header:
            token = col.strip().casefold()
            unit_labels = {"unit","units","u","单位","计量单位","测量单位","量纲"}
            if (token in unit_labels or token.endswith(("_unit","_units","单位"))) and col not in ignored:
                issue("UNIT_AMBIGUITY","unit",col,f"固定单位与疑似逐行单位列 {col} 并存，须核对字典")
    if not c.get("key") or not c.get("key_source","").strip():
        issue("KEY_UNSPECIFIED","key",None,"缺少明确主键或主键依据")
    if not c.get("value","").strip():
        issue("VALUE_UNSPECIFIED","value",None,"未指定数值列")
    if not ((c.get("unit","").strip() or c.get("fixed_unit","").strip())
            and c.get("target","").strip() and c.get("unit_source","").strip() and c.get("factors")):
        issue("UNIT_UNSPECIFIED","unit",None,"单位配置或依据不完整")
    return dict(header=header, roles=[dict(column=n,role=r) for n,r in signatures],
                bindings=paths, issues=issues, unused_columns=[n for n in header if n not in used])
