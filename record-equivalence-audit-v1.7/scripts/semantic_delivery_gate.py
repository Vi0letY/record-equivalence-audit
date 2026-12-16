"""Check actual single-table CSV/TSV against independently declared column meanings."""
import argparse
import csv
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import io
import json
from pathlib import Path
import re

DEC=re.compile(r'[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]{1,5})?')
ROW=re.compile(r'[1-9][0-9]{0,11}')
MODES={"normalized_value","normalized_unit","status","source_raw"}
MAX_BYTES=24*1024*1024

def fail(message):
    raise ValueError(message)

def read(p,max_size=MAX_BYTES):
    with p.open("rb") as f:r=f.read(max_size+1)
    if len(r)>max_size: fail(f"file exceeds supported size: {p.name}")
    return r

def unique(pairs):
    obj={}
    for key,val in pairs:
        if key in obj: fail(f"duplicate JSON key: {key}")
        obj[key]=val
    return obj

def invalid(n):fail(f"invalid JSON value: {n}")

def load(raw):
    return json.loads(raw.decode("utf-8-sig"),object_pairs_hook=unique,parse_constant=invalid)

def decimal(s):
    if not isinstance(s,str) or len(s)>144 or not DEC.fullmatch(s):fail("not a supported finite decimal representation")
    try:d=Decimal(s)
    except InvalidOperation:fail("invalid decimal")
    if not d.is_finite():fail("non-finite decimal")
    return d

def verify(core_raw,table_raw,spec_raw):
    core,spec=load(core_raw),load(spec_raw)
    expected_keys={"case_id","approved_result_sha256","basis","header","delimiter","identity","order","columns"}
    if not isinstance(spec,dict) or set(spec)!=expected_keys:fail("malformed independent specification")
    if not isinstance(core,dict) or core.get("case_id")!=spec["case_id"] or not isinstance(spec["case_id"],str) or not spec["case_id"]:fail("case identity mismatches or missing")
    if not isinstance(spec["basis"],str) or not spec["basis"].strip():fail("missing independent work-order basis")
    if sha256(core_raw).hexdigest()!=spec["approved_result_sha256"]:fail("approved upstream result bytes differ")
    header=spec["header"]
    if not isinstance(header,list) or any(not isinstance(x,str) or not x or x.strip()!=x for x in header) or len(header)!=len(set(header)):fail("invalid exact header")
    ident=spec["identity"]
    if not isinstance(ident,dict) or set(ident)!={"row","metric"} or any(v not in header for v in ident.values()) or len(set(ident.values()))!=2:fail("two distinct identity columns are required")
    if spec["delimiter"] not in (",","\t",";") or spec["order"] not in ("upstream","any"):fail("unsupported delivery dialect or order policy")
    cols=spec["columns"]
    if not isinstance(cols,list) or any(not isinstance(q,dict) for q in cols):fail("columns must be independently declared")
    names=[q.get("column") for q in cols]
    if len(set(names))!=len(names) or set(names)!=set(header)-set(ident.values()):fail("every output column must have one semantic role")
    if not any(q.get("meaning")=="normalized_value" for q in cols):fail("normalized_value meaning must be included")
    for q in cols:
        meaning=q.get("meaning")
        if meaning not in MODES or set(q)-{"column","meaning","null_token","source_column","compare","labels"}:fail("unsupported semantic role/options")
        if "labels" in q and (meaning!="status" or not isinstance(q["labels"],dict) or any(not isinstance(x,str) for x in q["labels"].values()) or len(set(q["labels"].values()))!=len(q["labels"])):fail("status labels must be an injective string map")
        if ("source_column" in q)!=(meaning=="source_raw") or ("source_column" in q and (not isinstance(q["source_column"],str) or not q["source_column"])):fail("raw evidence requires a literal source column")
        if "compare" in q and (meaning!="normalized_value" or q["compare"] not in ("exact_text","exact_decimal")):fail("comparison mode not allowed")
        if not isinstance(q.get("null_token",""),str):fail("invalid null token")
    rec=core.get("records")
    if not isinstance(rec,list) or len(rec)>150000:fail("unsupported upstream records")
    record={}
    for row in rec:
        if not isinstance(row,dict) or type(row.get("row")) is not int or row["row"]<=0 or not isinstance(row.get("metric"),str) or not row["metric"]:fail("invalid upstream record identity")
        k=(row["row"],row["metric"])
        if k in record:fail("duplicate identity in approved upstream")
        record[k]=row
    stream=csv.reader(io.StringIO(table_raw.decode("utf-8-sig"),newline=""),delimiter=spec["delimiter"],strict=True)
    if next(stream,None)!=header:fail("header or column order differs from independent work order")
    positions={k:i for i,k in enumerate(header)}
    seen={}
    for line,cells in enumerate(stream,2):
        if len(cells)!=len(header):fail(f"line {line}: wrong number of columns")
        row_text=cells[positions[ident["row"]]]
        if not ROW.fullmatch(row_text):fail(f"line {line}: invalid source row identity")
        key=(int(row_text),cells[positions[ident["metric"]]])
        if key not in record or key in seen:fail(f"line {line}: wrong, foreign or duplicate source identity {key!r}")
        seen[key]=True
        r=record[key]
        for q in cols:
            meaning=q["meaning"];col=q["column"];got=cells[positions[col]]
            origin={"normalized_value":"value","normalized_unit":"unit","status":"status","source_raw":"raw"}[meaning]
            if origin not in r:fail(f"line {line}: approved records lack required {meaning}")
            want=r[origin]
            if meaning=="source_raw":
                if not isinstance(want,dict) or q["source_column"] not in want:fail(f"line {line}: named source column not found")
                want=want[q["source_column"]]
            if meaning=="status" and "labels" in q:
                if not isinstance(want,str) or want not in q["labels"]:fail(f"line {line}: unmapped upstream status label")
                want=q["labels"][want]
            token=q.get("null_token","")
            if want is None: good=got==token
            else:
                if not isinstance(want,str):fail(f"line {line}: expected a string for {meaning}")
                if want==token and meaning in ("normalized_value","normalized_unit"):fail(f"line {line}: null collides with a real {meaning}")
                if meaning=="normalized_value" and q.get("compare","exact_text")=="exact_decimal":
                    agreed=decimal(want)
                    if DEC.fullmatch(token) and decimal(token)==agreed:
                        fail(f"line {line}: numeric null token equals a legitimate decimal value")
                    good=got!=token and decimal(got)==agreed
                else:good=got==want
            if not good:fail(f"line {line}: {col!r} does not match independently declared {meaning} for {key!r}")
    if set(seen)!=set(record):fail("delivery omits identities present in approved upstream")
    if spec["order"]=="upstream" and list(seen)!=list(record):fail("record order differs from independent work order")
    return {"ok":True,"case_id":spec["case_id"],"verified_rows":len(seen),
            "delivery_sha256":sha256(table_raw).hexdigest(),"spec_sha256":sha256(spec_raw).hexdigest()}

def main():
    p=argparse.ArgumentParser(description=__doc__)
    for s in ("result","delivery","spec"):p.add_argument("--"+s,type=Path,required=True)
    a=p.parse_args()
    try:r=verify(read(a.result),read(a.delivery),read(a.spec,262144))
    except (OSError,ValueError,TypeError,KeyError,csv.Error) as e:
        print(json.dumps({"ok":False,"error":str(e)},ensure_ascii=False));return 2
    print(json.dumps(r,ensure_ascii=False));return 0

if __name__=="__main__":raise SystemExit(main())

