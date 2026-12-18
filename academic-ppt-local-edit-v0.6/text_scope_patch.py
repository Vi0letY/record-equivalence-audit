import argparse, hashlib, io, json, os, posixpath, re, sys, zipfile
from pathlib import Path
from lxml import etree as E
P='http://schemas.openxmlformats.org/presentationml/2006/main'
A='http://schemas.openxmlformats.org/drawingml/2006/main'
R='http://schemas.openxmlformats.org/officeDocument/2006/relationships'
N=dict(p=P,a=A,r=R)
NS=lambda uri,local:f'{{{uri}}}{local}'
def h(data):return hashlib.sha256(data).hexdigest()
def read(z):return {name:z.read(name) for name in z.namelist() if not name.endswith('/')}
def parse(b):return E.fromstring(b,E.XMLParser(resolve_entities=False,no_network=True,remove_blank_text=False,huge_tree=False))
def rels(parts,owner):
    path=posixpath.join(posixpath.dirname(owner),'_rels',posixpath.basename(owner)+'.rels')
    return parse(parts[path]) if path in parts else []
def follow(owner,rel):
    t=rel.get('Target','')
    if rel.get('TargetMode')=='External' or not t or any(x in t for x in (':','\\','%','?','#')):raise ValueError('external or unsupported target')
    result=posixpath.normpath(t.lstrip('/') if t.startswith('/') else posixpath.join(posixpath.dirname(owner),t))
    if not result.startswith('ppt/') or result.startswith('../'):raise ValueError('non-PPT relationship')
    return result
def slides(parts):
    owner='ppt/presentation.xml'
    table={r.get('Id'):r for r in rels(parts,owner)}
    result=[]
    for x in parse(parts[owner]).xpath('./p:sldIdLst/p:sldId',namespaces=N):
        rel=table[x.get(NS(R,'id'))]
        if not rel.get('Type','').endswith('/slide'):raise ValueError('non-slide link')
        result.append((x.get('id'),follow(owner,rel)))
    return result
def note_part(parts,slide):
    rel=[r for r in rels(parts,slide) if r.get('Type','').endswith('/notesSlide')]
    if len(rel)!=1:raise ValueError('one notes relationship required')
    return follow(slide,rel[0])
def shp(tree,shape_id=None,notes=False):
    sp=tree.xpath('./p:cSld/p:spTree/p:sp',namespaces=N)
    if notes:
        sp=[s for s in sp if s.xpath('./p:nvSpPr/p:nvPr/p:ph[@type="body"]',namespaces=N)]
    else:
        sp=[s for s in sp if s.xpath('./p:nvSpPr/p:cNvPr[@id=$sid]',namespaces=N,sid=str(shape_id))]
    if len(sp)!=1:raise ValueError('one authorized editable shape required')
    return sp[0]
def paragraphs(shape):
    return shape.xpath('./p:txBody/a:p',namespaces=N)
def plain_p(p):
    runs=[c for c in p if c.tag in (NS(A,'r'),NS(A,'br'),NS(A,'fld'))]
    texts=[]
    for c in runs:
        if c.tag!=NS(A,'r'): return None
        t=c.find(NS(A,'t'))
        if t is None:return None
        texts.append(t)
    return texts
def replace(tree,req):
    notes=req['part']=='notes'
    s=shp(tree,req.get('shape_id'),notes)
    i=req['paragraph']
    if type(i)!=int or not 1<=i<=len(paragraphs(s)):raise ValueError('invalid paragraph index')
    p=paragraphs(s)[i-1];texts=plain_p(p)
    if not texts:raise ValueError('fields, breaks, or non-native text unsupported')
    before=req['before'];after=req['after']
    if not isinstance(before,str) or not isinstance(after,str) or before==after or not before.strip() or not after.strip() or not all(ord(x)>=32 for x in before+after):raise ValueError('require exact nonempty native text, no line breaks')
    if ''.join(t.text or '' for t in texts)!=before:raise ValueError('original paragraph does not match work order')
    if len(texts)>1:
        common=0
        while common<min(len(before),len(after)) and before[common]==after[common]:common+=1
        end=0
        while end<min(len(before)-common,len(after)-common) and before[-1-end]==after[-1-end]:end+=1
        stop=len(before)-end
        offset=0; matches=[]
        for t in texts:
            size=len(t.text or '')
            if offset<=common and stop<=offset+size:
                matches.append((t,offset))
            offset+=size
        if len(matches)!=1:raise ValueError('change spans formatting runs or touches an ambiguous boundary')
        t,off=matches[0];v=t.text or ''
        t.text=v[:common-off]+after[common:len(after)-end if end else len(after)]+v[stop-off:]
    else:texts[0].text=after
    return before,after
def target(parts,req,ordered):
    if req.get('part') not in {'slide','notes'}:raise ValueError('only native slide or speaker body')
    if not isinstance(req.get('source'),str) or not req['source'].strip():raise ValueError('original work-order evidence locator required')
    if req['part']=='slide' and not str(req.get('shape_id','')).isdigit():raise ValueError('editable shape id required')
    sid=str(req['slide_id']); marks=[p for k,p in ordered if k==sid]
    if len(marks)!=1:raise ValueError('exact slide id required')
    return marks[0] if req['part']=='slide' else note_part(parts,marks[0])
def plan_patch(parts,plan):
    if not isinstance(plan.get('case_id'),str) or not plan['case_id'].strip():raise ValueError('case_id must be declared')
    ordered=slides(parts); edits=plan['edits']
    if not isinstance(edits,list) or not 1<=len(edits)<=40:raise ValueError('1 to 40 authorized changes required')
    layouts={path for _,path in ordered}
    trees={};seen=set();changes=[]
    for edit in edits:
        loc=target(parts,edit,ordered);key=loc,edit.get('shape_id') if edit['part']=='slide' else None,edit['paragraph']
        skey=loc,str(key[1]),key[2]
        if skey in seen:raise ValueError('duplicate change location; combine explicitly in work order')
        seen.add(skey)
        if edit['part']=='notes' and sum(1 for _,p in ordered for r in rels(parts,p)
                if r.get('Type','').endswith('/notesSlide') and follow(p,r)==loc)!=1:
            raise ValueError('shared notes object would affect unauthorized pages')
        if loc not in trees:trees[loc]=parse(parts[loc])
        before,after=replace(trees[loc],edit)
        changes.append(dict(slide_id=str(edit['slide_id']),part=edit['part'],shape_id=edit.get('shape_id'),
                           paragraph=edit['paragraph'],before=before,after=after,source=edit['source']))
    return {k:E.tostring(t,encoding='UTF-8',xml_declaration=True,standalone=True) for k,t in trees.items()},changes
def openzip(data):
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        ns=z.namelist()
        if len(ns)!=len(set(ns)) or any(n.startswith('/') or '..' in Path(n).parts or '\\' in n for n in ns):raise ValueError('unsafe or duplicate part')
        if sum(x.file_size for x in z.infolist())>256_000_000:raise ValueError('unsupported package size')
        if any('vbaproject' in n.lower() for n in ns):raise ValueError('macro-enabled files unsupported')
        return read(z)
def catalog(parts):
    out=[]
    for k,path in slides(parts):
        z=parse(parts[path]); sp=z.xpath('./p:cSld/p:spTree/p:sp',namespaces=N); shape=[]
        for o in sp:
            info=o.xpath('./p:nvSpPr/p:cNvPr',namespaces=N)[0]
            shape.append(dict(id=info.get('id'),name=info.get('name'),paragraphs=[''.join(t.text or '' for t in (plain_p(p) or [])) for p in paragraphs(o)]))
        try:
            n=shp(parse(parts[note_part(parts,path)]),notes=True)
            notes=[''.join(t.text or '' for t in (plain_p(p) or [])) for p in paragraphs(n)]
        except (KeyError,ValueError):notes=None
        out.append(dict(slide_id=k,editable_shapes=shape,speaker_body=notes))
    return out
def cli():
    a=argparse.ArgumentParser();a.add_argument('mode',choices=['inspect','patch','audit']);a.add_argument('original',type=Path)
    a.add_argument('--order',type=Path);a.add_argument('--out',type=Path);a.add_argument('--actual',type=Path);q=a.parse_args()
    raw=q.original.read_bytes(); parts=openzip(raw)
    if q.mode=='inspect':return {'original_sha256':h(raw),'slides':catalog(parts)}
    if not q.order:raise ValueError('--order required')
    order_raw=q.order.read_bytes(); order=json.loads(order_raw)
    if order.get('original_sha256')!=h(raw):raise ValueError('original SHA-256 differs from frozen work order')
    edits,changes=plan_patch(parts,order); expected={**parts,**edits}
    if q.mode=='patch':
        if not q.out:raise ValueError('--out required')
        with q.out.open('xb') as f:
            with zipfile.ZipFile(f,'w',compression=zipfile.ZIP_DEFLATED) as z:
                for n,b in expected.items():z.writestr(zipfile.ZipInfo(n),b,compress_type=zipfile.ZIP_DEFLATED)
        actual=q.out.read_bytes()
    else:
        if not q.actual:raise ValueError('--actual required')
        actual=q.actual.read_bytes()
    got=openzip(actual)
    if set(expected)!=set(got):raise ValueError('package part inventory changed')
    unjustified=sorted(n for n,v in expected.items() if got[n]!=v)
    if unjustified:raise ValueError('actual file differs from frozen allowed edit: '+', '.join(unjustified[:8]))
    return {'case_id':order['case_id'],'status':'structural_pass','original_sha256':h(raw),'output_sha256':h(actual),
            'order_sha256':h(order_raw),'changed_parts':sorted(edits),'changes':changes,
            'uncertainty':['Visible layout/fit and renderer checks are separate.','Only native text in ordinary slide shapes and speaker body supported.']}
if __name__=='__main__':
    try:print(json.dumps(cli(),ensure_ascii=False))
    except (ValueError,KeyError,TypeError,IndexError,OSError,zipfile.BadZipFile,E.XMLSyntaxError) as e:
        print(json.dumps({'status':'blocked','reason':str(e)},ensure_ascii=False));sys.exit(2)
