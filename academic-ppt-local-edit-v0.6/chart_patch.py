"""Copy-on-write of one value in a native single-series column chart in PPTX.

No ZIP extraction, no Excel automation, no renderer invocation, no in-place
writes. The work order must be frozen independently from the candidate output.
"""
import argparse
from decimal import Decimal, InvalidOperation
import hashlib
import io
import json
import posixpath as pp
from pathlib import Path
import re
import sys
import unicodedata
import xml.etree.ElementTree as E
from zipfile import BadZipFile, ZipFile, ZIP_DEFLATED

P="http://schemas.openxmlformats.org/presentationml/2006/main"
A="http://schemas.openxmlformats.org/drawingml/2006/main"
C="http://schemas.openxmlformats.org/drawingml/2006/chart"
R="http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG="http://schemas.openxmlformats.org/package/2006/relationships"
CT="http://schemas.openxmlformats.org/package/2006/content-types"
X="http://schemas.openxmlformats.org/spreadsheetml/2006/main"
for prefix,uri in (("p",P),("a",A),("c",C),("r",R),("pr",PKG),("ct",CT),("x",X)):
    E.register_namespace(prefix,uri)
NS=dict(p=P,a=A,c=C,r=R,pr=PKG,ct=CT,x=X)
RID=f"{{{R}}}id"
CHART_MIME="application/vnd.openxmlformats-officedocument.drawingml.chart+xml"
XLSX_MIME="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
NAME=re.compile(r"[A-Za-z0-9_.\-\[\]]+(?:/[A-Za-z0-9_.\-\[\]]+)*\Z")
DEC=re.compile(r"[+-]?[0-9]{1,13}(?:\.[0-9]{1,12})?\Z")
FORM=re.compile(r"(?:'([A-Za-z0-9_ .-]{1,31})'|([A-Za-z0-9_.-]{1,31}))!\$([AB])\$(\d{1,4})(?::\$\3\$(\d{1,4}))?\Z")


class Fault(ValueError):
    def __init__(self,code,detail):
        super().__init__(detail); self.code=code


def require(cond,code,info):
    if not cond:raise Fault(code,info)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def digest(path):
    require(path.is_file() and path.stat().st_size<=35_000_000,"PACKAGE","PPTX is missing or exceeds the supported size")
    return sha(path.read_bytes())


def xml(blob):
    upper=blob.upper()
    require(b"<!DOCTYPE" not in upper and b"<!ENTITY" not in upper,"UNSUPPORTED","Unexpected DTD or entity declaration")
    return E.fromstring(blob)


def encode(node):
    return E.tostring(node,encoding="utf-8",xml_declaration=True)


def encode_types(node):
    # LibreOffice's OPC loader in the pinned runtime requires default namespace
    # spelling for Content_Types.xml. Keep unrelated XML serializers untouched.
    require(node.tag==f"{{{CT}}}Types" and not node.attrib,"UNSUPPORTED","Nonstandard content types")
    out=E.Element("Types",{"xmlns":CT})
    for child in node:
        kind=child.tag.removeprefix("{"+CT+"}")
        valid={"Default":{"Extension","ContentType"},"Override":{"PartName","ContentType"}}
        require(kind in valid and set(child.attrib)==valid[kind] and not len(child),
                "UNSUPPORTED","Complex content type declaration")
        E.SubElement(out,kind,child.attrib)
    return encode(out)


def one(node,path,code="UNSUPPORTED"):
    matched=node.findall(path,NS)
    require(len(matched)==1,code,f"Need exactly one {path}")
    return matched[0]


def zipbytes(data,nested=False):
    require(len(data)<(8_000_000 if nested else 35_000_000),"PACKAGE","Compressed package exceeds size limit")
    out={}; lower=set()
    with ZipFile(io.BytesIO(data)) as z:
        meta=z.infolist()
        require(0<len(meta)<=4000 and sum(f.file_size for f in meta)<95_000_000,"PACKAGE","Package exceeds read bounds")
        for f in meta:
            n=f.filename
            if f.is_dir():continue
            require(NAME.fullmatch(n) and not any(t in {".",".."} for t in n.split("/"))
                    and n.lower() not in lower and not (f.flag_bits&1)
                    and (f.external_attr>>16)&0o170000!=0o120000,
                    "PACKAGE","Unsafe/ambiguous ZIP member")
            l=n.lower()
            require(not any(t in l for t in ("vbaproject","vbasignature","/activex/","/externallinks/",
                        "/connections.xml","_xmlsignatures/","/customui/","/oleobject")),
                    "UNSUPPORTED","No macros, active/linked content, signed packages or OLE objects")
            lower.add(l);out[n]=z.read(f)
    cfg=xml(out["[Content_Types].xml"])
    require(all(not re.search("macroenabled|activex|vba|oleobject",e.get("ContentType",""),re.I) for e in cfg),
            "UNSUPPORTED","Unsupported content type")
    for n,v in out.items():
        if n.endswith(".rels"):
            for rel in xml(v):
                trans=rel.get("Type","")
                require(rel.get("TargetMode") in (None,"Internal")
                        and not trans.endswith(("/externalLink","/oleObject","/control")),
                        "UNSUPPORTED","External links and controls are out of scope")
    return out


def serialize_zip(items):
    result=io.BytesIO()
    with ZipFile(result,"w",compression=ZIP_DEFLATED) as z:
        for n,b in items.items():
            z.writestr(n,b)
    return result.getvalue()


def relationship_file(owner):
    return pp.join(pp.dirname(owner),"_rels",pp.basename(owner)+".rels")


def resolve(owner,destination):
    require(isinstance(destination,str) and not any(c in destination for c in "%#:?\\")
            and not destination.startswith("//"),"UNSUPPORTED","Not a simple package-local target")
    full=pp.normpath(destination[1:] if destination.startswith("/") else pp.join(pp.dirname(owner),destination))
    require(NAME.fullmatch(full) and not full.startswith("../") and full not in {".",".."},
            "UNSUPPORTED","Relationship escapes the package")
    return full


def rels(parts,owner):
    node=xml(parts[relationship_file(owner)])
    require(node.tag==f"{{{PKG}}}Relationships","PACKAGE","Expected internal relationships")
    m={}
    for e in node:
        rid=e.get("Id")
        require(e.tag==f"{{{PKG}}}Relationship" and rid and rid not in m,"PACKAGE","Ambiguous relationship")
        m[rid]=e
    return node,m


def pick(parts,owner,rid,kind):
    _,m=rels(parts,owner)
    e=m.get(rid)
    require(e is not None and e.get("Type")==R+"/"+kind,"UNSUPPORTED",f"{owner} does not have an unambiguous {kind} relation")
    p=resolve(owner,e.get("Target"))
    require(p in parts,"PACKAGE",f"Missing linked part: {p}")
    return p


def all_slides(parts):
    owner="ppt/presentation.xml"
    root=xml(parts[owner]);records=[]
    bounds=one(root,"p:sldSz")
    canvas=[int(bounds.get(k)) for k in ("cx","cy")]
    require(min(canvas)>0,"PACKAGE","Invalid slide dimensions")
    ids=set(); seen=set()
    for order, el in enumerate(one(root,"p:sldIdLst").findall("p:sldId",NS),1):
        sid=el.get("id"); name=pick(parts,owner,el.get(RID),"slide")
        require(sid and sid.isdecimal() and sid not in ids and name not in seen,"UNSUPPORTED","Ambiguous slide list")
        ids.add(sid); seen.add(name)
        slide=xml(parts[name]);groups=one(slide,"p:cSld/p:spTree")
        sites=[]
        for frame in groups.findall("p:graphicFrame",NS):
            ref=frame.findall("a:graphic/a:graphicData/c:chart",NS)
            if not ref:continue
            require(len(ref)==1,"UNSUPPORTED","Multiple chart refs in a graphic frame")
            ident=one(frame,"p:nvGraphicFramePr/p:cNvPr")
            rid=ref[0].get(RID)
            chart=pick(parts,name,rid,"chart")
            trans=one(frame,"p:xfrm")
            require(not trans.get("rot") and not trans.get("flipV") and not trans.get("flipH"),
                    "UNSUPPORTED","Rotated/reflected chart frames are out of scope")
            off,ext=one(trans,"a:off"),one(trans,"a:ext")
            xy=[int(off.get(v)) for v in ("x","y")]+[int(ext.get(v)) for v in ("cx","cy")]
            require(all(x>=0 for x in xy[:2]) and min(xy[2:])>0
                    and xy[0]+xy[2]<=canvas[0] and xy[1]+xy[3]<=canvas[1],
                    "UNSUPPORTED","Chart frame outside slide")
            sites.append({"shape_id":ident.get("id"),"shape_name":ident.get("name"),"rid":rid,"chart":chart,"frame_emu":xy})
        require(len(slide.findall(".//c:chart",NS))==len(sites),"UNSUPPORTED","Nested/grouped or fallback chart frame")
        require(len(set(s["shape_id"] for s in sites))==len(sites),
                "UNSUPPORTED","Ambiguous chart object IDs")
        records.append({"slide_id":sid,"page":order,"part":name,"charts":sites})
    require(records,"PACKAGE","No slides")
    return records,canvas


def reject_complex(node,tagset):
    require(not any(e.tag.split("}")[-1] in tagset or any(k.split("}")[-1]=="Ignorable" for k in e.attrib)
                    for e in node.iter()),"UNSUPPORTED","Complex Excel/chart markup outside the supported profile")


def order_number(raw):
    """Map decimal digits at the reviewed-input boundary only, never in a file under audit."""
    # Avoid NFKC: a superscript, subscript or circled numeral is not a decimal digit.
    return "".join(str(unicodedata.decimal(ch)) if ch.isdecimal() else ch for ch in raw)


def decimal(s):
    require(isinstance(s,str) and DEC.fullmatch(s),"DATA","Expected a plain decimal with ASCII digits and ASCII point in stored data")
    d=Decimal(s)
    require(len(d.as_tuple().digits)<=15,"DATA","Too many significant digits for editable Excel snapshot")
    return d


def addresses(ref):
    m=FORM.fullmatch(ref or "")
    require(m,"UNSUPPORTED","Only simple same-sheet A/B reference ranges are supported")
    gu,un,col,first,last=m.groups()
    a,b=int(first),int(last or first)
    require(0<a<=b and b-a<100,"UNSUPPORTED","Invalid/unbounded chart data range")
    return gu or un,[f"{col}{i}" for i in range(a,b+1)]


def pt_values(cache):
    require(all(e.tag.split("}")[-1] in {"formatCode","ptCount","pt"} for e in cache),
            "UNSUPPORTED","Unexpected chart cache markup")
    declared=one(cache,"c:ptCount").get("val")
    pts=cache.findall("c:pt",NS)
    require(declared==str(len(pts)) and [i.get("idx") for i in pts]==list(map(str,range(len(pts)))),
            "UNSUPPORTED","Non-contiguous cache, missing/reordered points")
    return [one(n,"c:v") for n in pts]


def workbook_number(raw, cache, coordinate, aliases):
    """Recognize only the exact 16g XLSX serialization of the approved cache.

    Some chart writers emit a short decimal in a chart and a 16-digit binary64
    round-trip in the workbook. Only the latter is eligible; the chart, scope,
    user text and final corrected cell still use the ordinary decimal contract.
    Do not apply epsilon, precision rounding or any Unicode folding to the XML.
    """
    try:
        return decimal(raw)
    except Fault:
        if not (isinstance(raw,str) and re.fullmatch(r"-?[0-9]{1,13}\.[0-9]{1,20}",raw)
                and len(Decimal(raw).as_tuple().digits)==16
                and sys.float_info.radix==2 and sys.float_info.mant_dig==53
                and raw==format(float(cache),".16g")
                and float(raw).hex()==float(cache).hex()):
            raise
        aliases.append(dict(cell=coordinate,cache=str(cache),workbook=raw,
                            binary64=float(raw).hex(),rule="same-binary64-16g"))
        return cache


def read_chart(parts,chart):
    chart_rel,cr=rels(parts,chart)
    root=xml(parts[chart])
    reject_complex(root,{"extLst","AlternateContent","numLit","strLit","multiLvlStrRef","pivotSource","dLbl"})
    plot=one(root,"c:chart/c:plotArea")
    bar=one(plot,"c:barChart")
    require(all(e.tag.split("}")[-1] in {"layout","barChart","catAx","valAx","spPr"} for e in plot)
            and one(bar,"c:barDir").get("val")=="col"
            and one(bar,"c:grouping").get("val")=="clustered",
            "UNSUPPORTED","Only simple single-chart clustered columns are supported")
    ser=one(bar,"c:ser")
    require(one(ser,"c:idx").get("val")=="0" and one(ser,"c:order").get("val")=="0",
            "UNSUPPORTED","Expected one native series")
    external=one(root,"c:externalData")
    book_rid=external.get(RID)
    require(set(cr)=={book_rid},"UNSUPPORTED","Chart has non-workbook dependencies")
    book=pick(parts,chart,book_rid,"package")
    require(book.endswith(".xlsx"),"UNSUPPORTED","Expected one clean embedded Excel workbook")
    wb=zipbytes(parts[book],nested=True)
    w_root=xml(wb["xl/workbook.xml"])
    reject_complex(w_root,{"definedNames","externalReferences","pivotCaches","workbookProtection","extLst","AlternateContent"})
    sh=one(w_root,"x:sheets/x:sheet")
    require(sh.get("state") in (None,"visible"),"UNSUPPORTED","Hidden workbook sheet")
    sheet=pick(wb,"xl/workbook.xml",sh.get(RID),"worksheet")
    sheet_root=xml(wb[sheet])
    reject_complex(sheet_root,{"f","mergeCells","sheetProtection","tableParts","drawing","legacyDrawing",
                               "extLst","AlternateContent","oleObjects","controls"})
    shared=[]
    _,wr=rels(wb,"xl/workbook.xml")
    share_rids=[rid for rid,e in wr.items() if e.get("Type")==R+"/sharedStrings"]
    if share_rids:
        require(len(share_rids)==1,"UNSUPPORTED","Multiple shared string tables")
        shared=[one(si,"x:t").text for si in xml(wb[pick(wb,"xl/workbook.xml",share_rids[0],"sharedStrings")])
                .findall("x:si",NS)]
    cells={}
    for cell in sheet_root.findall("x:sheetData/x:row/x:c",NS):
        k=cell.get("r")
        require(k and k not in cells,"UNSUPPORTED","Duplicate workbook cells")
        cells[k]=cell
    aliases=[]
    def val(cell,k,coordinate,cache):
        typecode=cell.get("t","n")
        if k=="num":
            require(typecode=="n","UNSUPPORTED","Numeric cells must be plain literals")
            return workbook_number(one(cell,"x:v").text,cache,coordinate,aliases)
        if typecode=="s":
            n=one(cell,"x:v").text
            require(n and n.isdecimal() and int(n)<len(shared),"UNSUPPORTED","Invalid shared-string address")
            return shared[int(n)]
        if typecode=="inlineStr":return one(cell,"x:is/x:t").text
        if typecode=="str":return one(cell,"x:v").text
        raise Fault("UNSUPPORTED","Expected plain workbook strings")
    field_info={}
    for field, typ in (("tx","str"),("cat","str"),("val","num")):
        ref=one(ser,f"c:{field}/c:{typ}Ref")
        sheet_name,refs=addresses(one(ref,"c:f").text)
        require(sheet_name==sh.get("name"),"UNSUPPORTED","Formula targets a different/missing sheet")
        elements=pt_values(one(ref,f"c:{typ}Cache"))
        require(len(elements)==len(refs),"UNSUPPORTED","Cache/range length mismatch")
        require(all(k in cells for k in refs),"WORKBOOK","Expected referenced cell is missing")
        got=[decimal(e.text) if typ=="num" else e.text for e in elements]
        actual=[val(cells[k],typ,k,cache) for k,cache in zip(refs,got)]
        require(got==actual,"DATA_DIVERGENCE",
                f"{chart} {field}: chart cache does not match embedded workbook {sheet_name} {refs}")
        field_info[field]=(refs,elements,actual)
    catkeys,_,cats=field_info["cat"]; keys,points,vals=field_info["val"]; header,_,series=field_info["tx"]
    require(header==["B1"] and all(a=="A"+b[1:] for a,b in zip(catkeys,keys)) and len(catkeys)==len(keys)
            and keys==[f"B{n}" for n in range(2,2+len(keys))] and keys and len(set(cats))==len(cats)
            and all(isinstance(v,str) and v.strip() for v in cats+series),
            "UNSUPPORTED","Expected one series B, categories A, distinct non-empty labels and contiguous rows")
    return {"workbook_serializations":aliases,"root":root,"rels":chart_rel,"book_rid":book_rid,"book":book,"wb":wb,"sheet":sheet,
            "sheetname":sh.get("name"),"sheet_root":sheet_root,"keys":keys,"chart_vals":points,
            "sheet_vals":[one(cells[k],"x:v") for k in keys],"values":vals,"cats":cats,"series":series[0]}


def load(path):
    require(path.is_file() and path.stat().st_size<=35_000_000,"PACKAGE","Source/output file missing or large")
    return zipbytes(path.read_bytes())


def find_target(records,plan):
    found=[(s,c) for s in records if s["slide_id"]==plan["slide_id"] for c in s["charts"] if c["shape_id"]==plan["shape_id"]]
    require(len(found)==1,"LOCK","Original slide ID and chart shape ID do not uniquely match")
    slide,site=found[0]
    require(sum(x["rid"]==site["rid"] for x in slide["charts"])==1,
            "UNSUPPORTED","One relationship is used by multiple chart frames on the same slide")
    return slide,site


def unchanged_chart(before,after,pos):
    before["chart_vals"][pos].text="0"; after["chart_vals"][pos].text="0"
    before["sheet_vals"][pos].text="0"; after["sheet_vals"][pos].text="0"
    require(encode(before["root"])==encode(after["root"]),"SCOPE","Cloned chart changed besides the agreed cache cell")
    require(before["sheet"]==after["sheet"] and encode(before["sheet_root"])==encode(after["sheet_root"])
            and {k:v for k,v in before["wb"].items() if k!=before["sheet"]}
              =={k:v for k,v in after["wb"].items() if k!=after["sheet"]},
            "SCOPE","Embedded workbook changed beyond the agreed cell")


def target_value(parts,site,plan,which):
    chart=read_chart(parts,site["chart"])
    require(chart["series"]==plan["series"] and chart["sheetname"]==plan["sheet"]
            and plan["cell"] in chart["keys"],"LOCK","Sheet, chart series or cell changed from approved target")
    pos=chart["keys"].index(plan["cell"])
    require(chart["cats"][pos]==plan["category"] and chart["values"][pos]==decimal(plan[which]),
            "VALUE",f"{which}: approved category/value differs")
    if which=="new":
        require(chart["sheet_vals"][pos].text==chart["chart_vals"][pos].text==plan["new"],
                "VALUE","Corrected cell and cache must use the approved decimal spelling")
    return chart,pos


def clone_paths(src,site,chart,slide_id):
    for rev in range(1,101):
        suf=f"isolated-s{slide_id}-f{site['shape_id']}-v{rev}"
        a=pp.join(pp.dirname(site["chart"]),suf+".xml")
        b=pp.join(pp.dirname(chart["book"]),suf+".xlsx")
        if not ({a,b,relationship_file(a)} & src.keys()):return a,b
    raise Fault("UNSUPPORTED","Exceeded supported versions on this object")


def types_table(parts):
    root=xml(parts["[Content_Types].xml"])
    require(root.tag==f"{{{CT}}}Types","PACKAGE","Missing content types")
    result={}
    for e in root:
        kind=e.tag.split("}")[-1]
        k=e.get("PartName" if kind=="Override" else "Extension")
        require(kind in {"Default","Override"} and k and (kind,k) not in result,"PACKAGE","Conflicting content types")
        result[(kind,k)]=e.get("ContentType")
    return result


def read_plan(path, source_hash):
    def ordered(pairs):
        o={}
        for k,v in pairs:
            require(k not in o,"LOCK","Duplicate work order key")
            o[k]=v
        return o
    p=json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=ordered)
    keys={"source_sha256","slide_id","shape_id","sheet","cell","category","series","old","new"}
    require(isinstance(p,dict) and set(p)==keys and
            all(isinstance(v,str) and 0<len(v)<=200 for v in p.values()),"LOCK","Incomplete or ambiguous reviewed work order")
    require(p["source_sha256"]==source_hash and all(re.fullmatch(r"\d{1,12}",p[k]) for k in ("slide_id","shape_id")),
            "LOCK","Work order does not bind the exact original deck and IDs")
    spelling={}
    for field in ("old","new"):
        raw=p[field]
        p[field]=order_number(raw)
        if p[field]!=raw:
            spelling[field]=raw
    if spelling:
        p["order_spelling"]=spelling
    require(decimal(p["old"])!=decimal(p["new"]),"LOCK","No approved value change")
    return p


def patch(parts,plan):
    slides,_=all_slides(parts); slide,site=find_target(slides,plan)
    chart,i=target_value(parts,site,plan,"old")
    new_chart,new_book=clone_paths(parts,site,chart,slide["slide_id"])
    out=parts.copy()
    chart["chart_vals"][i].text=plan["new"]
    chart["sheet_vals"][i].text=plan["new"]
    chart["wb"][chart["sheet"]]=encode(chart["sheet_root"])
    out[new_book]=serialize_zip(chart["wb"])
    chart["rels"].find(f"pr:Relationship[@Id='{chart['book_rid']}']",NS).set("Target","/"+new_book)
    out[new_chart]=encode(chart["root"])
    out[relationship_file(new_chart)]=encode(chart["rels"])
    rt,rm=rels(parts,slide["part"])
    rm[site["rid"]].set("Target","/"+new_chart)
    out[relationship_file(slide["part"])]=encode(rt)
    types=xml(parts["[Content_Types].xml"])
    E.SubElement(types,f"{{{CT}}}Override",{"PartName":"/"+new_chart,"ContentType":CHART_MIME})
    tm=types_table(parts)
    if tm.get(("Default","xlsx"))!=XLSX_MIME:
        E.SubElement(types,f"{{{CT}}}Override",{"PartName":"/"+new_book,"ContentType":XLSX_MIME})
    out["[Content_Types].xml"]=encode_types(types)
    return out


def audit(before,after,plan):
    rs,canvas=all_slides(before); ts,cv=all_slides(after)
    require(canvas==cv and [(q["slide_id"],q["part"]) for q in rs]==[(q["slide_id"],q["part"]) for q in ts],
            "SCOPE","Slide order, count, identities or canvas changed")
    source,slot=find_target(rs,plan); output,actual=find_target(ts,plan)
    wanted,ip=target_value(before,slot,plan,"old")
    current,iq=target_value(after,actual,plan,"new")
    require(iq==ip,"SCOPE","Patched cache and range position shifted")
    for p,q in zip(rs,ts):
        if p["slide_id"]==plan["slide_id"]:continue
        for original,other in zip(p["charts"],q["charts"],strict=True):
            require(original==other,"COLLATERAL",f"Unexpected chart reroute on slide {p['page']}")
            a=original["chart"]
            require(before[a]==after[a],"COLLATERAL",f"Shared chart changed on protected slide {p['page']}")
            b_rel=relationship_file(a)
            if b_rel in before:
                require(before[b_rel]==after.get(b_rel),"COLLATERAL","Protected chart workbook relation changed")
                for e in xml(before[b_rel]):
                    b=resolve(a,e.get("Target"))
                    require(before.get(b)==after.get(b),"COLLATERAL","Protected chart dependency changed")
    new_chart,new_book=clone_paths(before,slot,wanted,source["slide_id"])
    require(actual["chart"]==new_chart and current["book"]==new_book,"SCOPE","Expected an isolated editable copy")
    require(actual|{"chart":slot["chart"]}==slot,"SCOPE","Target chart identity/frame changed")
    unchanged_chart(wanted,current,ip)
    require(set(after)-set(before)=={new_chart,new_book,relationship_file(new_chart)},
            "SCOPE","Unexpected additions to copied PPTX")
    sp=relationship_file(source["part"])
    changed=[k for k in before if before[k]!=after.get(k)]
    require(set(changed)=={"[Content_Types].xml",sp},"SCOPE","Unexpected modified or missing original PPTX parts")
    _,sr=rels(before,source["part"]);_,tr=rels(after,output["part"])
    require(sr.keys()==tr.keys() and all(tr[k].attrib==(
        v.attrib|{"Target":"/"+new_chart} if k==slot["rid"] else v.attrib) for k,v in sr.items()),
        "SCOPE","Another slide dependency changed")
    require(current["book_rid"]==wanted["book_rid"] and
            current["rels"][0].attrib==wanted["rels"][0].attrib|{"Target":"/"+new_book},
            "SCOPE","Book relationship metadata changed")
    base_types=types_table(before)
    new_types=base_types|{("Override","/"+new_chart):CHART_MIME}
    if base_types.get(("Default","xlsx"))!=XLSX_MIME:new_types[("Override","/"+new_book)]=XLSX_MIME
    require(types_table(after)==new_types,"SCOPE","Unexpected container content-type changes")
    return {**({"order_spelling":plan["order_spelling"]} if "order_spelling" in plan else {}),
            "ok":True,"verified_by":"package readback against reviewed work order",
            "source_workbook_serializations":wanted["workbook_serializations"],
            "final_workbook_serializations":current["workbook_serializations"],
            "target_page":source["page"],"slide_id":source["slide_id"],"shape_id":slot["shape_id"],
            "frame_emu":slot["frame_emu"],"canvas_emu":canvas,"pages":len(rs),"cell":plan["cell"],
            "old":plan["old"],"new":plan["new"],"series":plan["series"],"category":plan["category"],
            "changed_original_parts":sorted(changed),"added_parts":sorted({new_chart,new_book,relationship_file(new_chart)}),
            "unchanged_slide_xml":len(rs),"asset_paths":{"original":slot["chart"],"isolated":new_chart},
            "limit":"Protected OOXML parts read back. Render and inspect separately; no official score or source science certified."}


def inspect(parts):
    slides,canvas=all_slides(parts)
    for s in slides:
        for c in s["charts"]:
            info=read_chart(parts,c["chart"])
            c.update(workbook_serializations=info["workbook_serializations"],sheet=info["sheetname"],series=info["series"],categories=info["cats"],
                     values=[str(x) for x in info["values"]],cells=info["keys"],embedded_workbook=info["book"])
    return {"ok":True,"canvas_emu":canvas,"slides":slides}


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("action",choices=["inspect","patch","audit"])
    ap.add_argument("--source",required=True,type=Path)
    ap.add_argument("--order",type=Path)
    ap.add_argument("--output",type=Path)
    args=ap.parse_args()
    try:
        require(args.source.is_file() and args.source.stat().st_size<=35_000_000,"PACKAGE","Source file missing or large")
        input_bytes=args.source.read_bytes()
        source_hash=sha(input_bytes)
        before=zipbytes(input_bytes)
        if args.action=="inspect": report=inspect(before)|{"source_sha256":source_hash}
        else:
            require(args.order and args.output and args.output.suffix.lower()==".pptx","INPUT","Need reviewed --order and .pptx --output")
            require(args.output.resolve()!=args.source.resolve(),"INPUT","Never overwrite the original")
            plan=read_plan(args.order,source_hash)
            if args.action=="patch":
                out=patch(before,plan)
                report=audit(before,out,plan)
                b=serialize_zip(out)
                with args.output.open("xb") as f:f.write(b)
            else:
                report=audit(before,load(args.output),plan)
    except (OSError,ValueError,TypeError,KeyError,IndexError,BadZipFile,E.ParseError,InvalidOperation) as exc:
        report={"ok":False,"code":getattr(exc,"code","INVALID"),"detail":str(exc)}
    print(json.dumps(report,ensure_ascii=True))
    return 0 if report["ok"] else 2


if __name__=="__main__":
    sys.exit(main())
