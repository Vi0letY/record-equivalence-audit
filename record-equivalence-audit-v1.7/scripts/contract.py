"""Check a declared, limited JSON contract. Never infer a hidden case schema."""
import argparse
import json
from pathlib import Path
from decimal import Decimal
from audit import unique_object, present

TYPES = {"object": (dict,), "array": (list,), "string": (str,), "integer": (int,),
         "number": (int, Decimal), "boolean": (bool,), "null": (type(None),)}


def reject(value):
    raise ValueError(f"非法 JSON 常量 {value}")


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique_object,
                      parse_constant=reject, parse_float=Decimal)


def equal(a, b):
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(equal(a[k], b[k]) for k in a)
    if isinstance(a, list):
        return len(a) == len(b) and all(equal(x, y) for x, y in zip(a, b))
    return a == b


def check(spec, value, path="$", active=True):
    allowed = {"type", "required", "properties", "additionalProperties", "items",
               "enum", "description", "title"}
    if not isinstance(spec, dict) or set(spec) - allowed:
        raise ValueError(f"{path} 契约含未支持的结构或约束，须按原件另行核对")
    if "type" in spec:
        t = spec["type"]
        kinds = [t] if isinstance(t, str) else t
        if not isinstance(kinds, list) or not kinds or any(
                not isinstance(k, str) or k not in TYPES for k in kinds):
            raise ValueError(f"{path} 未知类型声明")
        if active and not any(type(value) in TYPES[k] for k in kinds):
            raise ValueError(f"{path} 类型不符合 {kinds}")
    if "enum" in spec:
        options = spec["enum"]
        if not isinstance(options, list) or not options:
            raise ValueError(f"{path} 枚举声明无效")
        if active and not any(equal(value, x) for x in options):
            raise ValueError(f"{path} 不在允许的枚举内")
    props, req = spec.get("properties", {}), spec.get("required", [])
    extra = spec.get("additionalProperties", True)
    if (not isinstance(props, dict) or not isinstance(req, list) or type(extra) is not bool
            or not all(present(k) for k in req) or len(set(req)) != len(req)):
        raise ValueError(f"{path} 字段声明有误")
    obj = active and isinstance(value, dict)
    if active and "type" not in spec:
        if ("properties" in spec or "required" in spec or "additionalProperties" in spec) and not obj:
            raise ValueError(f"{path} 需要对象")
        if "items" in spec and not isinstance(value, list):
            raise ValueError(f"{path} 需要数组")
    if obj:
        missing = set(req) - value.keys()
        if missing:
            raise ValueError(f"{path} 缺少字段 {sorted(missing)}")
        if not extra and value.keys() - props.keys():
            raise ValueError(f"{path} 出现契约外字段")
    for k, sub in props.items():
        exists = obj and k in value
        check(sub, value[k] if exists else None, f"{path}.{k}", exists)
    if "items" in spec:
        if active and isinstance(value, list) and value:
            for i, item in enumerate(value):
                check(spec["items"], item, f"{path}[{i}]")
        else:
            check(spec["items"], None, path + "[]", False)


def validate(case, data):
    if not isinstance(case, dict) or not present(case.get("case_id")):
        raise ValueError("缺少真实 case_id 或格式不支持")
    if not isinstance(data, dict) or case["case_id"] != data.get("case_id"):
        raise ValueError("交付 case_id 与原件不符")
    spec = case.get("output_contract")
    if isinstance(spec, list):
        spec = {"required": spec}
    if not isinstance(spec, dict) or not (spec.get("required") or spec.get("properties")):
        raise ValueError("缺少可核验的 output_contract 字段声明，须人工核对原件")
    check(spec, data)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case", type=Path)
    parser.add_argument("delivery", type=Path)
    args = parser.parse_args()
    try:
        validate(read(args.case), read(args.delivery))
    except (ValueError, OSError) as e:
        parser.error(str(e))
    print("Declared fields checked. Content and evidence still need review.")
