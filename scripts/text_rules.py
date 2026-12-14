"""Literal extraction from versioned text. No fuzzy matching or executable input."""
import hashlib
import re
from decimal import Decimal, DecimalException, Inexact, localcontext

SCALARS = {"value", "unit", "fixed_unit", "target"}
LISTS = {"key", "numeric_missing", "protected"}
DECIMAL = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")


class Unresolved(ValueError):
    """Source no longer states one unambiguous, supported rule."""


def require(ok, reason):
    if not ok:
        raise Unresolved(reason)


def check_locator(locator, list_ok=False):
    allowed = {"before", "after", "inline"} | ({"sep"} if list_ok else set())
    if not isinstance(locator,dict) or set(locator)-allowed:
        raise ValueError("原文定位只接受 before、after、inline 和列表的 sep")
    for field in ("before","after","sep"):
        value = locator.get(field, "" if field!="sep" else None)
        if field=="sep" and field not in locator:
            continue
        if not isinstance(value,str) or "\n" in value or "\r" in value or (field!="after" and not value):
            raise ValueError(f"无效的原文定位 {field}")
    if type(locator.get("inline",False)) is not bool:
        raise ValueError("inline 应为布尔值")


def locate(lines, locator, field, log):
    before = locator["before"]
    after = locator.get("after", "")
    inline = locator.get("inline",False)
    hits = [(n,s) for n,s in lines if (before in s if inline else s.startswith(before))]
    if len(hits)!=1:
        log[field] = {"candidates":[dict(line=n,quote=s) for n,s in hits]}
        raise Unresolved(f"{field} 定位应唯一，命中 {len(hits)} 行")
    n,s = hits[0]
    log[field] = dict(line=n,quote=s)
    require(s.count(before)==1,f"{field} 在第 {n} 行重复出现")
    rest = s.partition(before)[2]
    if after:
        require(rest.count(after)==1 and (inline or rest.endswith(after)),
                f"{field} 第 {n} 行末尾或边界改变")
        rest = rest.partition(after)[0]
    require(bool(rest.strip()),f"{field} 第 {n} 行内容为空")
    log[field] = dict(line=n, quote=s, extracted=rest.strip())
    return rest.strip()


def select(spec, lines, order, report):
    if "select" not in spec:
        if order is not None:
            raise ValueError("提供工单时必须通过 select 读取版本")
        if spec.get("flat") is not True:
            raise ValueError("文本字典需明确版本定位，单一无分区材料可声明 flat")
        return lines
    if order is None or "flat" in spec:
        raise ValueError("版本定位需 --order 原始工单，且不可同时使用 flat")
    heading = spec.get("heading","## ")
    end = spec.get("heading_end","")
    if not isinstance(heading,str) or not heading or not isinstance(end,str):
        raise ValueError("标题前缀、后缀应为文本")
    check_locator(spec["select"])
    data = order.read_bytes()
    report.update(order=order.name,order_sha256=hashlib.sha256(data).hexdigest())
    version = locate(list(enumerate(data.decode("utf-8-sig").splitlines(),1)),
                     spec["select"], "selection", report)
    target = heading + version + end
    hits = [n for n,s in lines if s==target]
    if len(hits)!=1:
        report["heading_candidates"] = [dict(line=n, quote=target) for n in hits]
        raise Unresolved(f"版本标题 {target!r} 命中 {len(hits)} 次")
    start = hits[0]
    report.update(version=version,heading_line=start,heading=target)
    section = []
    for n,s in lines[start:]:
        if s.startswith(heading) or re.match(r"^#{1,6}\s",s):
            break
        section.append((n,s))
    return section


def number(s):
    require(len(s)<=100 and DECIMAL.fullmatch(s),f"原件数值不是支持的十进制表示 {s!r}")
    try:
        x=Decimal(s)
        require(abs(x.as_tuple().exponent)<=100,"原件数值超出范围")
        return x
    except DecimalException as e:
        raise Unresolved("原件数值超出范围") from e


def scales(equations,target):
    """Only one-step, exact proportional relations to the declared target."""
    result={target:"1"}
    def side(text):
        parts=text.split()
        require(len(parts)==2,"等式每侧须为数值、空格、单位")
        x=number(parts[0])
        require(x>0,"单位等式系数必须为正")
        return x,parts[1]
    for eq in equations:
        require(eq.count("=")==1,"单位关系须为单个等式")
        a,b=map(side,eq.split("="))
        if a[1]==target:
            a,b=b,a
        require(b[1]==target and a[1]!=target,"等式必须且只能有一侧为目标单位")
        try:
            with localcontext() as ctx:
                ctx.prec=1024
                ctx.traps[Inexact]=True
                factor=b[0]/a[0]
        except DecimalException as e:
            raise Unresolved("乘数不能精确表示为有限十进制") from e
        require(len(str(factor))<=100 and abs(factor.as_tuple().exponent)<=100,"单位乘数超出范围")
        if a[1] in result:
            require(Decimal(result[a[1]])==factor,f"单位 {a[1]} 出现多个矛盾的乘数")
        result[a[1]]=str(factor)
    return result


def resolve(config, data, name, order):
    rules = config.copy()
    spec = rules.pop("text_bindings")
    allowed={"fields","select","heading","heading_end","flat"}
    if not isinstance(spec,dict) or set(spec)-allowed or "bindings" in rules:
        raise ValueError("text_bindings 结构错误或与 JSON 绑定混用")
    locators=spec.get("fields")
    if not isinstance(locators,dict) or not locators or set(locators)-(SCALARS|LISTS|{"factors"}):
        raise ValueError("文本绑定字段名或结构错误")
    if "factors" in locators and "target" not in locators:
        raise ValueError("读取原文换算等式时须同时绑定 target")
    for field,loc in locators.items():
        check_locator(loc,field not in SCALARS)
    report=dict(kind="text", fields={},manual=sorted(set(rules)-set(locators)))
    try:
        section=select(spec,list(enumerate(data.decode("utf-8-sig").splitlines(),1)),order,report)
        found={}
        for field,loc in locators.items():
            value=locate(section,loc,field,report["fields"])
            if field not in SCALARS:
                value=[s.strip() for s in value.split(loc["sep"])] if "sep" in loc else [value]
                require(all(value),f"{field} 含空项")
            if field=="numeric_missing":
                for token in value:
                    number(token)
            found[field]=value
        if "factors" in found:
            found["factors"]=scales(found["factors"],found["target"])
        for field,value in found.items():
            if field in rules and rules[field]!=value:
                raise ValueError(f"配置与文字字典冲突 {field}")
            rules[field]=value
        for k,origin in (("key","key_source"),("factors","unit_source"),("numeric_missing","missing_source")):
            if k in found:
                ref=f"{name} L{report['fields'][k]['line']}"
                rules[origin]=ref
    except Unresolved as e:
        # A stale hand-written value must never replace a failed binding.
        report["unresolved"]=str(e)
        rules={}
    return rules,report
