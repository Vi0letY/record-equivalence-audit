"""Strict work-order binding, read-only input and exact decimal values."""
from contextlib import closing
import csv
from decimal import Decimal, InvalidOperation, localcontext
from fractions import Fraction
import hashlib
import io
import json
import math
from pathlib import Path
import re
import sqlite3
import stat

MAX_ROWS = 10000
MAX_INPUT = 64_000_000
CHANNELS = {"status", "sources", "uncertainty", "change_log", "artifacts", "main_result"}
NUM = re.compile(r"[+-]?(?:[0-9]{1,24}(?:\.[0-9]{1,18})?|\.[0-9]{1,18})(?:[eE][+-]?[0-9]{1,2})?")
ROW_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}")


class Stop(Exception):
    def __init__(self, stage, reason):
        self.stage = stage
        self.reason = reason
        super().__init__(f"{stage}: {reason}")


def guard(test, stage, reason):
    if not test:
        raise Stop(stage, reason)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def emit(data):
    return (json.dumps(data, ensure_ascii=False, allow_nan=False, sort_keys=True,
                       indent=2) + "\n").encode("utf-8")


def csv_bytes(header, rows):
    s = io.StringIO(newline="")
    w = csv.writer(s, lineterminator="\n")
    w.writerow(header)
    w.writerows(rows)
    return s.getvalue().encode("utf-8")


def bare(path, limit=MAX_INPUT, stage="import"):
    try:
        mode = path.lstat().st_mode
        guard(stat.S_ISREG(mode), stage, f"{path.name}: expected regular file, not symlink")
        with path.open("rb") as stream:
            data = stream.read(limit + 1)
    except OSError as exc:
        raise Stop(stage, f"{path.name}: {type(exc).__name__}") from None
    guard(len(data) <= limit, stage, f"{path.name}: file exceeds {limit} bytes")
    return data


def read_json(data, name):
    def pair_list(pairs):
        obj = {}
        for key, value in pairs:
            guard(key not in obj, "binding", f"{name}: duplicated JSON key {key!r}")
            obj[key] = value
        return obj

    def invalid(token):
        raise Stop("binding", f"{name}: invalid JSON constant {token}")

    try:
        return json.loads(data.decode("utf-8-sig"), object_pairs_hook=pair_list, parse_constant=invalid)
    except (ValueError, UnicodeError) as exc:
        raise Stop("binding", f"{name}: {type(exc).__name__}") from None


def words(x, limit=512):
    return isinstance(x, str) and 0 < len(x) <= limit and x == x.strip() and all(c.isprintable() for c in x)


def obj_of(obj, keys, optional=(), path="plan"):
    need = set(keys)
    guard(isinstance(obj, dict) and need <= obj.keys() <= need | set(optional),
          "binding", f"{path}: required fields {sorted(need)}, optional fields {sorted(optional)}")


def as_decimal(s):
    if not isinstance(s, str) or not NUM.fullmatch(s):
        return None
    try:
        d = Decimal(s)
        if abs(d.as_tuple().exponent) <= 42 and d.is_finite() and (not d or abs(d.adjusted()) <= 26):
            return d
    except (InvalidOperation, ValueError):
        pass
    return None


def canonical_interval(obj, name):
    if obj is None:
        return None
    guard(isinstance(obj, list) and len(obj) == 2, "binding", f"{name}: two numbers or null")
    a, b = (as_decimal(x) for x in obj)
    guard(a is not None and b is not None and a <= b, "binding", f"{name}: malformed interval")
    return a, b


def exact(value):
    """Display finite decimal exactly, else a reduced rational."""
    f = Fraction(value)
    if f.denominator == 1:
        return str(f.numerator)
    d, twos, fives = f.denominator, 0, 0
    while d % 2 == 0:
        d //= 2
        twos += 1
    while d % 5 == 0:
        d //= 5
        fives += 1
    if d != 1:
        return f"{f.numerator}/{f.denominator}"
    digits = max(twos, fives)
    n = abs(f.numerator) * (2 ** (digits - twos)) * (5 ** (digits - fives))
    s = str(n).rjust(digits + 1, "0")
    return ("-" if f.numerator < 0 else "") + s[:-digits] + "." + s[-digits:]


def display(value, digits=4):
    f = Fraction(value)
    with localcontext() as ctx:
        ctx.prec = 96
        rendered = format(Decimal(f.numerator) / Decimal(f.denominator), f".{digits}f")
    return rendered.rstrip("0").rstrip(".") if "." in rendered else rendered


def validate_plan(case_raw, task_raw, plan_raw):
    case = read_json(case_raw, "case")
    plan = read_json(plan_raw, "plan")
    guard(isinstance(case, dict) and words(case.get("case_id"), 128), "binding", "case has no original case_id")
    obj_of(plan, ("case_id", "case_sha256", "task_sha256", "source", "columns", "metric",
                  "groups", "clean", "analysis", "uncertainty", "delivery"))
    guard(plan["case_id"] == case["case_id"] and plan["case_sha256"] == sha(case_raw)
          and plan["task_sha256"] == sha(task_raw), "binding", "case/task do not match frozen plan")
    src = plan["source"]
    obj_of(src, ("format", "sha256", "provenance"), ("table", "real_policy"), "source")
    guard(src["format"] in ("csv", "sqlite") and isinstance(src["sha256"], str)
          and bool(re.fullmatch(r"[0-9a-f]{64}", src["sha256"])) and words(src["provenance"]),
          "binding", "source format, hash, or provenance invalid")
    guard((src["format"] == "sqlite") == ("table" in src) and
          (src["format"] != "sqlite" or words(src["table"], 128)),
          "binding", "SQLite needs an explicit ordinary table; CSV does not")
    if "real_policy" in src:
        rp = src["real_policy"]
        obj_of(rp, ("decimal_places", "basis"), path="source.real_policy")
        guard(src["format"] == "sqlite" and type(rp["decimal_places"]) is int
              and 0 <= rp["decimal_places"] <= 18 and words(rp["basis"]),
              "binding", "REAL policy requires declared decimal places and reviewed basis")
    cols = plan["columns"]
    obj_of(cols, ("row", "sample", "group", "value"), path="columns")
    guard(all(words(x, 128) for x in cols.values()) and len(set(cols.values())) >= 3 and
          cols["group"] not in (cols["sample"], cols["row"], cols["value"]) and
          cols["value"] not in (cols["sample"], cols["row"]),
          "binding", "distinct source columns needed except row and sample may coincide")
    m = plan["metric"]
    obj_of(m, ("label", "unit"), path="metric")
    guard(words(m["label"], 64) and words(m["unit"], 90), "binding", "metric and actual unit/unspecified explicitly required")
    groups = plan["groups"]
    guard(isinstance(groups, list) and 1 <= len(groups) <= 16, "binding", "specify 1–16 approved group labels")
    mapped, labels = {}, set()
    for g in groups:
        obj_of(g, ("storage", "raw", "label", "include"), path="group")
        guard(g["storage"] in ("text", "integer") and words(g["raw"], 128)
              and words(g["label"], 30) and g["label"][0].isalnum() and type(g["include"]) is bool
              and g["label"] not in labels and (g["storage"], g["raw"]) not in mapped,
              "binding", "invalid or duplicate typed group key/label")
        if g["storage"] == "integer":
            guard(re.fullmatch(r"(0|-?[1-9][0-9]{0,18})", g["raw"]) and
                  -2**63 <= int(g["raw"]) <= 2**63-1 and src["format"] == "sqlite",
                  "binding", "INTEGER group must be canonical SQLite int64; CSV group is text")
        labels.add(g["label"])
        mapped[g["storage"], g["raw"]] = g
    guard(any(g["include"] for g in groups), "binding", "no included groups")
    clean = plan["clean"]
    obj_of(clean, ("missing_text", "missing_numeric", "null_policy", "invalid_policy",
                   "valid_range", "review_range", "duplicate", "basis"), path="clean")
    guard(clean["null_policy"] in ("missing", "review") and clean["invalid_policy"] in ("exclude", "review"),
          "binding", "declared treatment for NULL and malformed measurements required")
    guard(isinstance(clean["missing_text"], list) and len(clean["missing_text"]) <= 30 and
          all(isinstance(s, str) and len(s) <= 80 and all(c.isprintable() for c in s) for s in clean["missing_text"]),
          "binding", "missing_text must give exact strings")
    guard(isinstance(clean["missing_numeric"], list) and len(clean["missing_numeric"]) <= 30
          and all(as_decimal(s) is not None for s in clean["missing_numeric"]),
          "binding", "missing_numeric must give unambiguous exact numbers")
    valid = canonical_interval(clean["valid_range"], "valid_range")
    review = canonical_interval(clean["review_range"], "review_range")
    guard(not (valid and review) or valid[0] <= review[0] <= review[1] <= valid[1],
          "binding", "review interval must lie within the valid interval")
    guard(clean["duplicate"] in ("identical_keep_first", "reject") and words(clean["basis"]),
          "binding", "approved cleaning basis and duplicate policy required")
    a = plan["analysis"]
    obj_of(a, ("method", "basis"), path="analysis")
    guard(a["method"] == "group_descriptive" and words(a["basis"]), "binding",
          "this entry handles group descriptives, not inference or regression")
    guard(isinstance(plan["uncertainty"], list) and 1 <= len(plan["uncertainty"]) <= 20
          and all(words(s) for s in plan["uncertainty"]), "binding", "state actual limitations")
    de = plan["delivery"]
    obj_of(de, ("status", "fields"), path="delivery")
    guard(de["status"] in ("ok", "complete", "completed", "success") and
          isinstance(de["fields"], dict) and len(de["fields"]) <= 30 and
          all(words(k, 128) and k != "case_id" and isinstance(v, str) and v in CHANNELS for k, v in de["fields"].items()) and
          all(k not in CHANNELS or k == v for k, v in de["fields"].items()),
          "binding", "delivery fields must be independently mapped without swapping canonical semantics")
    return case, plan, mapped, valid, review


def sql_ident(name):
    return '"' + name.replace('"', '""') + '"'


def no_sidecars(path):
    for suffix in ("-wal", "-journal", "-shm"):
        p = Path(str(path) + suffix)
        guard(not p.exists() and not p.is_symlink(), "import", "SQLite sidecar present; need sealed snapshot")


def load_source(path, plan):
    src, cols = plan["source"], plan["columns"]
    binding = src["sha256"]
    raw = bare(path)
    guard(sha(raw) == binding, "import", "source bytes differ from frozen plan")
    fields = [cols[k] for k in ("row", "sample", "group", "value")]
    if src["format"] == "csv":
        try:
            reader = csv.reader(io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
            header = next(reader, [])
            guard(len(header) == len(set(header)) and all(k in header for k in fields), "import",
                  "CSV headers duplicated or approved field absent")
            positions = [header.index(k) for k in fields]
            rows = []
            for rec_no, line in enumerate(reader, 2):
                guard(len(line) == len(header), "import", f"CSV logical record {rec_no}: bad field count")
                guard(len(rows) < MAX_ROWS, "import", f"over {MAX_ROWS} source rows")
                rows.append(tuple(line[i] for i in positions))
        except (csv.Error, UnicodeError) as exc:
            raise Stop("import", f"invalid CSV input: {type(exc).__name__}") from None
        return rows, f"CSV UTF-8；按明确列名 {fields!r} 读取。未自动改变源字符串。"
    p = path.resolve(strict=True)
    no_sidecars(p)
    table = sql_ident(src["table"])
    select = f'SELECT {", ".join(sql_ident(x) for x in fields)} FROM main.{table} LIMIT {MAX_ROWS + 1}'
    try:
        with closing(sqlite3.connect(p.as_uri() + "?mode=ro&immutable=1", uri=True)) as c:
            c.execute("PRAGMA query_only=ON")
            c.execute("PRAGMA trusted_schema=OFF")
            guard(c.execute("PRAGMA trusted_schema").fetchone() == (0,), "import", "SQLite trusted_schema unavailable")
            meta = c.execute("PRAGMA main.table_list").fetchall()
            guard(any(row[1] == src["table"] and row[2] == "table" for row in meta), "import",
                  "approved table must be an ordinary table (not view/virtual table)")
            existing = {row[1] for row in c.execute(f"PRAGMA main.table_xinfo({table})") if row[6] == 0}
            guard(set(fields) <= existing, "import", "source does not contain all approved ordinary columns")
            rows = c.execute(select).fetchall()
    except sqlite3.Error as exc:
        raise Stop("import", f"read-only query failed: {type(exc).__name__}") from None
    no_sidecars(p)
    guard(sha(bare(path)) == binding, "import", "source bytes changed during query")
    guard(len(rows) <= MAX_ROWS, "import", f"over {MAX_ROWS} source rows")
    return rows, select + ";"


def typed(v):
    if v is None:
        return ("null", None)
    if isinstance(v, str):
        return ("text", v)
    if isinstance(v, int):
        return ("integer", str(v))
    if isinstance(v, float):
        return ("real", v.hex())
    return ("blob_hex", v.hex())


def recover(v, rp):
    if not math.isfinite(v) or abs(v) > 1e26:
        return None
    with localcontext() as ctx:
        ctx.prec = 96
        step = Decimal(1).scaleb(-rp["decimal_places"])
        d = Decimal.from_float(v).quantize(step)
        if float(d) != v or float(d - step) == v or float(d + step) == v:
            return None
        return d


def schema_check(obj, schema, label="result"):
    """Only this checked subset may certify a result; unusual contracts fail partial."""
    accepted = {"type", "required", "properties", "items", "additionalProperties", "enum", "const",
                "description", "title", "minItems", "maxItems", "minLength", "maxLength", "minimum",
                "maximum", "$schema", "examples", "default"}
    guard(type(schema) is dict and set(schema) <= accepted, "delivery", f"{label}: unsupported contract keyword")
    names = {"object": (dict,), "array": (list,), "number": (int, float), "integer": (int,),
             "boolean": (bool,), "string": (str,), "null": (type(None),)}
    if "type" in schema:
        t = schema["type"]
        guard(isinstance(t, str) and t in names, "delivery", f"{label}: unsupported contract type")
        guard(type(obj) in names[t], "delivery", f"{label}: actual JSON type not {t}")
    if "enum" in schema:
        guard(isinstance(schema["enum"], list) and any(type(obj) is type(x) and obj == x for x in schema["enum"]),
              "delivery", f"{label}: disallowed value")
    if "const" in schema:
        guard(type(obj) is type(schema["const"]) and obj == schema["const"], "delivery", f"{label}: incorrect constant")
    if "properties" in schema or "required" in schema or "additionalProperties" in schema:
        fields, req, more = schema.get("properties", {}), schema.get("required", []), schema.get("additionalProperties", True)
        guard(isinstance(fields, dict) and isinstance(req, list) and all(type(k) is str for k in req) and
              len(set(req)) == len(req) and type(more) is bool and type(obj) is dict,
              "delivery", f"{label}: unsupported object contract")
        guard(set(req) <= set(obj), "delivery", f"{label}: missing keys {sorted(set(req)-set(obj))}")
        guard(more or set(obj) <= set(fields), "delivery", f"{label}: additional keys not permitted")
        for key in fields.keys() & obj.keys():
            schema_check(obj[key], fields[key], f"{label}.{key}")
    if "items" in schema:
        guard(type(obj) is list and isinstance(schema["items"], dict), "delivery", f"{label}: unsupported array contract")
        for i, x in enumerate(obj):
            schema_check(x, schema["items"], f"{label}[{i}]")
    for key, ty, low in (("minItems",list,True),("maxItems",list,False),
                         ("minLength",str,True),("maxLength",str,False)):
        if key in schema:
            n = schema[key]
            guard(type(obj) is ty and type(n) is int and n >= 0 and (len(obj)>=n if low else len(obj)<=n),
                  "delivery", f"{label}: {key} unmet")
    for key, low in (("minimum",True),("maximum",False)):
        if key in schema:
            n = schema[key]
            guard(type(obj) in (int,float) and type(n) in (int,float) and (obj>=n if low else obj<=n),
                  "delivery", f"{label}: {key} unmet")
