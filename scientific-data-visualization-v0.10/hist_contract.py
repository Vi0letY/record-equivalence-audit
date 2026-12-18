"""Small, fail-closed validator for the stated histogram result-object schema."""
import math

ANNOTATIONS={"title","description","$schema","examples","default","$comment"}
WORDS={"type","required","properties","additionalProperties","items","contains","minItems","maxItems","uniqueItems","const","enum","minLength"}

def require(cond,msg):
    if not cond:raise ValueError(msg)

def equal(a,b):
    if type(a) is not type(b):
        if type(a) in (int,float) and type(b) in (int,float):return a==b
        return False
    if isinstance(a,list):return len(a)==len(b) and all(equal(x,y) for x,y in zip(a,b))
    if isinstance(a,dict):return set(a)==set(b) and all(equal(a[k],b[k]) for k in a)
    return a==b

def inspect(s,path="output_contract"):
    require(isinstance(s,dict),f"{path} is not the supported schema object")
    require(not (set(s)-WORDS-ANNOTATIONS),f"{path}: unsupported schema keywords, review instead of claiming complete")
    if "type" in s:
        t=s["type"] if isinstance(s["type"],list) else [s["type"]]
        require(t and all(isinstance(x,str) and x in ("object","array","string","boolean","integer","number","null") for x in t)
                and len(t)==len(set(t)),f"{path}: unsupported type")
    for n in ("minItems","maxItems","minLength"):
        if n in s: require(type(s[n]) is int and s[n]>=0,f"{path}.{n}: invalid limit")
    if "enum" in s: require(isinstance(s["enum"],list) and s["enum"],f"{path}.enum: invalid")
    if "required" in s:
        k=s["required"]
        require(isinstance(k,list) and all(isinstance(x,str) for x in k) and len(k)==len(set(k)),f"{path}.required invalid")
    if "properties" in s:
        require(isinstance(s["properties"],dict),f"{path}.properties invalid")
        for k,v in s["properties"].items():inspect(v,f"{path}.{k}")
    for k in ("additionalProperties","items","contains"):
        if k in s:
            if k=="additionalProperties" and type(s[k]) is bool:continue
            inspect(s[k],f"{path}.{k}")
    if "uniqueItems" in s: require(type(s["uniqueItems"]) is bool,f"{path}.uniqueItems invalid")

def matches(x,s,path):
    names={"object":lambda y:isinstance(y,dict),"array":lambda y:isinstance(y,list),
           "string":lambda y:isinstance(y,str),"boolean":lambda y:type(y) is bool,
           "integer":lambda y:type(y) is int or type(y) is float and math.isfinite(y) and y.is_integer(),
           "number":lambda y:type(y) is int or type(y) is float and math.isfinite(y),
           "null":lambda y:y is None}
    if "type" in s:
        t=s["type"] if isinstance(s["type"],list) else [s["type"]]
        require(any(names[j](x) for j in t),f"{path}: wrong type")
    if "const" in s:require(equal(x,s["const"]),f"{path}: value differs from fixed contract")
    if "enum" in s:require(any(equal(x,b) for b in s["enum"]),f"{path}: value outside allowed enum")
    if isinstance(x,str):require(len(x)>=s.get("minLength",0),f"{path}: required text is too short")
    if isinstance(x,dict):
        missing=set(s.get("required",[]))-set(x)
        require(not missing,f"{path}: missing fields {', '.join(sorted(missing))}")
        props=s.get("properties",{})
        for k,v in x.items():
            if k in props: matches(v,props[k],f"{path}.{k}")
            elif s.get("additionalProperties",True) is False:raise ValueError(f"{path}.{k}: unexpected field")
            elif isinstance(s.get("additionalProperties"),dict):matches(v,s["additionalProperties"],f"{path}.{k}")
    if isinstance(x,list):
        require(s.get("minItems",0)<=len(x)<=s.get("maxItems",len(x)),f"{path}: invalid array length")
        if s.get("uniqueItems"):require(all(not equal(y,z) for i,y in enumerate(x) for z in x[i+1:]),f"{path}: duplicate entries")
        if "items" in s:
            for i,y in enumerate(x):matches(y,s["items"],f"{path}[{i}]")
        if "contains" in s:
            for y in x:
                try:matches(y,s["contains"],path)
                except ValueError:continue
                break
            else:raise ValueError(f"{path}: required artifact or value not present")

def check(result,contract):
    inspect(contract)
    require(contract.get("type")=="object" and isinstance(contract.get("required"),list),
            "use an explicit case result-object contract; review other forms manually")
    matches(result,contract,"result")
