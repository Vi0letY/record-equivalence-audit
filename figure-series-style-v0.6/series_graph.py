"""G01: locked explicit-edge flows and cross-revision object/edition audit.
This is an assembler for reviewed model outputs. It never calls a model or draws substitute objects.
"""
import argparse,base64,io,json,math,os,re,shutil,subprocess,tempfile,sys
from collections import Counter
from pathlib import Path
from xml.etree import ElementTree as ET
from PIL import Image
import series as core
from series import Q, HREF, PNG_URI, check, digest, read, text, j, write_json, elem, VALID_ID
from series_readback import pixels

PROFILE='g01-graph-v1'
AXIS={'lr':(0,1),'rl':(0,-1),'tb':(1,1),'bt':(1,-1)}
def fail(code,msg):
    raise core.LockError(code,msg)

def canonical(data):
    return digest(json.dumps(data,sort_keys=True,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode())

def match(got,want,where):
    check(isinstance(want,dict) and all(type(v)==int and v>=0 for v in want.values()) and
          {k:v for k,v in want.items() if v}==dict(got),'COUNT',f'{where}: actual {dict(got)} vs required {want}')

def pointer(doc,path):
    check(isinstance(path,str) and path.startswith('/'),'BINDING','Expected a local JSON pointer')
    for token in path[1:].split('/'):
        key=token.replace('~1','/').replace('~0','~')
        if isinstance(doc,list):
            check(key.isdecimal() and int(key)<len(doc),'BINDING',path)
            doc=doc[int(key)]
        else:
            check(isinstance(doc,dict) and key in doc,'BINDING',path)
            doc=doc[key]
    return doc

def resources(a):
    c,k,s,assets=core.get_resources(a,PROFILE)
    check(a.lock_sha256==digest(read(a.lock)) and k['style_sha256']==digest(read(a.style)) and
          k['approved_sha256']==digest(read(a.assets)),'FREEZE','Reviewed lock, style or registry changed')
    check(set(k['asset_pins'])==set(assets) and all(k['asset_pins'][r]==v['sha256'] for r,v in assets.items()),
          'PIN','Reconfirm the exact generated asset per role before use')
    # Same artwork saved with new PNG ancillary chunks is not a new object.
    seen_pixels=set()
    for role,obj in assets.items():
        with Image.open(io.BytesIO(obj['bytes'])) as pic:
            ident=(pic.size,digest(pic.convert('RGBA').tobytes()))
        check(ident not in seen_pixels,'ROLE',role+': same decoded artwork under distinct role names')
        seen_pixels.add(ident)
    check(s['icon']%2==0,'STYLE','Use an even icon dimension for integer anchor points')
    ids=set(); totals=Counter()
    for f in k['figures']:
        fid=f['id']
        check(VALID_ID.fullmatch(fid) and fid.lower() not in ids and text(f['title'],60) and len(f['title'])<=120 and
              f['orientation'] in AXIS and type(f['preview'])==bool and text(f['source_ref'],240) and
              core.get_pair(f['canvas'],240,2000),'FIGURE','Invalid identity, title, orientation or canvas')
        ids.add(fid.lower())
        nodes=f['nodes']
        check(isinstance(nodes,list) and 1<=len(nodes)<=32,'NODES',fid)
        idx={}; observed=Counter()
        for n in nodes:
            nid=n['id']
            check(VALID_ID.fullmatch(nid) and nid not in idx and n['role'] in assets and
                  core.get_pair(n['anchor'],0,2000) and text(n['source_ref'],240) and
                  type(n['lines'])==list and 1<=len(n['lines'])<=2 and all(text(x,42) for x in n['lines']),
                  'NODE',f'{fid}: unknown, duplicate or unbound node {nid}')
            idx[nid]=n; observed[n['role']]+=1
        totals.update(observed);match(observed,f['counts'],fid)
        edges=f['edges']
        check(isinstance(edges,list) and len(edges)<=96,'EDGES',fid)
        seen=set()
        for link in edges:
            check(type(link)==list and len(link)==2 and link[0] in idx and link[1] in idx and tuple(link) not in seen,
                  'EDGE',f'{fid}: unresolved or repeated edge {link}')
            seen.add(tuple(link))
            axis,sign=AXIS[f['orientation']]
            check((idx[link[1]]['anchor'][axis]-idx[link[0]]['anchor'][axis])*sign>0,'DIRECTION',f'{fid}: {link}')
    match(totals,k['series_counts'],'series')
    if 'object_counts' in c:match(totals,c['object_counts'],'case.json object_counts')
    if 'figure_ids' in c['output_contract']:
        check(c['output_contract']['figure_ids']==[f['id'] for f in k['figures']],'FIGURES','Figure list does not match case')
    # Optional work-order coordinates: compare typed values against JSON pointers
    # in the original case, not against the candidate manifest. No eval, no files.
    for src,target in k.get('case_bindings',{}).items():
        check(target.startswith(('/figures/','/series_counts','/asset_roles/','/asset_pins/')) and
              canonical(pointer(c,src))==canonical(pointer(k,target)), 'BINDING','Case and lock differ for '+src)
    return c,k,s,assets

def points(one,two,d,s,offset=0):
    i,sign=AXIS[d];p=list(one['anchor']);q=list(two['anchor'])
    def pad(n,side):
        return core.placement(s,len(n['lines'])-1)+8 if i==1 and side>0 else s['icon']//2
    p[i]+=sign*(pad(one,sign)+12);q[i]-=sign*(pad(two,-sign)+14)
    check((q[i]-p[i])*sign>=26,'EDGE_LENGTH',f"{one['id']} to {two['id']}: no room at given anchors")
    q[1-i]+=offset
    x,y=q[0]-p[0],q[1]-p[1];norm=math.hypot(x,y);x/=norm;y/=norm
    tip=[q,[round(q[0]-12*x-5*y,3),round(q[1]-12*y+5*x,3)],
           [round(q[0]-12*x+5*y,3),round(q[1]-12*y-5*x,3)]]
    return p,q,tip

def render(f,s,assets):
    root=ET.fromstring(core.graphic(f,s,assets))
    arrows=root.find("./"+Q('g')+"[@id='arrows']")
    arrows[:]=[] # The only permitted connections are listed explicitly, never inferred from node order.
    idx={n['id']:n for n in f['nodes']}
    for i,(u,v) in enumerate(f['edges']):
        # Distinct and ordered input ports preserve the count of converging arrows.
        cross=1-AXIS[f['orientation']][0]
        incoming=sorted([src for src,dst in f['edges'] if dst==v],key=lambda n:(idx[n]['anchor'][cross],n))
        offset=round((incoming.index(u)-(len(incoming)-1)/2)*20)
        check(abs(offset)<=s['icon']//2-8,'PORTS','Too many overlapping arrowheads; use a custom route')
        p,q,tri=points(idx[u],idx[v],f['orientation'],s,offset)
        edge=elem(arrows,'g',{'id':f'e-{i}','data-from':u,'data-to':v})
        elem(edge,'line',{'x1':p[0],'y1':p[1],'x2':q[0],'y2':q[1],'stroke':s['accent'],'stroke-width':2.5})
        elem(edge,'polygon',{'fill':s['accent'],'points':' '.join(f'{x},{y}' for x,y in tri)})
    for i,n in enumerate(root.find("./"+Q('g')+"[@id='nodes']")):
        n.set('data-node',n.get('id'));n.set('id',f'node-{i}')
        for pos,child in enumerate(n):child.set('id',f'slot-{i}-{pos}')
    return ET.tostring(root,encoding='utf-8',xml_declaration=True)

def bounds(path,exe):
    # Ask the same engine that produces the actual image for text/vector ink extents.
    with tempfile.TemporaryDirectory(prefix='g01-bounds-') as tmp:
        env={**os.environ,'HOME':tmp,'TMPDIR':tmp,'XDG_CONFIG_HOME':tmp,'XDG_DATA_HOME':tmp,'XDG_CACHE_HOME':tmp,'LC_ALL':'C'}
        res=subprocess.run([exe,str(path.resolve()),'--query-all'],capture_output=True,timeout=35,env=env)
        check(not res.returncode,'BOUNDS','Inkscape query failed')
        boxes={}
        for row in res.stdout.decode('utf-8').splitlines():
            fields=row.split(',')
            if len(fields)!=5:continue
            x,y,w,h=map(float,fields[1:])
            boxes[fields[0]]=(x,y,x+w,y+h)
        return boxes

def hits(p,q,rect,pad=5):
    # Slab clipping against a padded label or image.
    low,high=0.,1.
    for i in (0,1):
        v=q[i]-p[i];a,b=rect[i]-pad,rect[i+2]+pad
        if v==0:
            if p[i]<a or p[i]>b:return False
        else:
            x,y=sorted(((a-p[i])/v,(b-p[i])/v))
            low,high=max(low,x),min(high,y)
            if low>high:return False
    return True

def verify_page(path,f,s,assets,exe):
    raw=read(path)
    # Reject arbitrary SVG instructions before a renderer ever sees candidate markup.
    check(raw==render(f,s,assets),'SVG',f"{f['id']}: actual SVG differs from the frozen projection")
    # The generated page has a uniform opaque paper layer. Text and connectors
    # can have valid bounds yet disappear entirely if drawn in that exact RGB.
    # Judge only layers used by this page; do not rewrite approved colors.
    paper=s['paper'].casefold()
    for layer,key,used in [('title/primary labels','ink',True),
                           ('secondary labels','muted',any(len(n['lines'])==2 for n in f['nodes'])),
                           ('connectors','accent',bool(f['edges']))]:
        check(not used or s[key].casefold()!=paper,'INVISIBLE_LAYER',
              f"{f['id']}: {layer} has the same color as paper; review style before delivery")
    root=ET.fromstring(raw)
    bb=bounds(path,exe);width,height=f['canvas'];actual=[];boxes={}
    ttl=core.verify_title_ink(root.find(Q('text')),f,exe)
    check(ttl[3]<2*84,'HEADER',f['id']+': title on divider')
    groups=root.find("./"+Q('g')+"[@id='nodes']")
    check(len(groups)==len(f['nodes']),'NODES',f['id'])
    for i,(group,n) in enumerate(zip(groups,f['nodes'])):
        role=group.get('data-role')
        obj=group.find(Q('image')).get(HREF)
        check(obj.startswith(PNG_URI) and role==n['role'] and n['id']==group.get('data-node'),'ROLE',n['id'])
        sh=digest(base64.b64decode(obj[len(PNG_URI):],validate=True))
        check(sh==assets[role]['sha256'],'ASSET',n['id'])
        lines=[el.text for el in group.findall(Q('text'))]
        check(lines==n['lines'] and group.get('transform')=='translate({} {})'.format(*n['anchor']),'TEXT',n['id'])
        for k in range(len(lines)+1):
            slot=f'slot-{i}-{k}';cur=bb.get(slot)
            check(cur and 0<cur[0]<cur[2]<width and 86<cur[1]<cur[3]<height,'SLOT_CLIP',f"{f['id']}/{n['id']}: {slot} {cur}")
            for other,b in boxes.items():
                gap=0 if slot.rsplit('-',1)[0]==other.rsplit('-',1)[0] else 4
                check(cur[0]>=b[2]+gap or cur[2]<=b[0]-gap or cur[1]>=b[3]+gap or cur[3]<=b[1]-gap,
                      'COLLISION',f"{f['id']}: {slot} overlaps {other}")
            boxes[slot]=cur
        actual.append({**n,'asset_id':assets[role]['asset_id'],'version':assets[role]['version'],'sha256':sh})
    roles=Counter(item['role'] for item in actual);match(roles,f['counts'],f['id'])
    pairs=[];segs=[]
    for link in root.find("./"+Q('g')+"[@id='arrows']"):
        u,v=link.get('data-from'),link.get('data-to');pairs.append([u,v])
        line=link.find(Q('line'))
        p,q=tuple(float(line.get(t)) for t in ('x1','y1')),tuple(float(line.get(t)) for t in ('x2','y2'))
        axis,sign=AXIS[f['orientation']]
        check((q[axis]-p[axis])*sign>0,'DIRECTION',f"{f['id']}: {u}->{v}")
        for slot,b in boxes.items():check(not hits(p,q,b),'EDGE_OVER_OBJECT',f"{f['id']}: {u}->{v} touches {slot}")
        for a,b in segs:
            def cross(a,b,c):return (b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0])
            if not cross(a,b,p) and not cross(a,b,q):
                lo,hi=sorted((a[axis],b[axis]));le,ri=sorted((p[axis],q[axis]))
                check(max(lo,le)>=min(hi,ri),'EDGE_OVERLAP',f['id'])
            check(not (cross(a,b,p)*cross(a,b,q)<0 and cross(p,q,a)*cross(p,q,b)<0),'EDGE_CROSS',f['id'])
        segs.append((p,q))
    check(pairs==f['edges'],'EDGES',f['id'])
    return {'counts':dict(roles),'stages':actual,'edges':pairs,'canvas':f['canvas'],'title':f['title'],
            'orientation':f['orientation'],'source_ref':f['source_ref'],'title_ink_2x':ttl,
            'spec_sha256':canonical(f),'svg':{'name':path.name,'sha256':digest(raw)}}

def authorize(a,c,k,style,assets):
    # Admission is checked BEFORE exporting. Existing assets are immutable in all
    # three edition modes. An addition grant never licenses a role replacement.
    ch=k.get('change')
    if not ch:
        check(not a.previous,'REVISION','Previous edition supplied but change not approved')
        return None
    check(a.previous and a.previous.resolve()!=a.out.resolve(),'REVISION','Pass a prior edition outside this output')
    prev=a.previous/'series-map.json'
    check(not prev.is_symlink() and digest(read(prev))==ch['parent_sha256'],'PARENT','Wrong previous series map')
    old=j(prev)
    check(old['profile']==PROFILE and old['series_id']==k['series_id'],'REVISION','Mixed series')
    check(set(old['objects'])==set(old['asset_pins']),'PARENT','Inconsistent approved objects')
    for role,pin in old['asset_pins'].items():
        check(k['asset_pins'].get(role)==pin,'REVISION',role+': removed or substituted original asset')
        prior=old['objects'][role]
        for key in ('asset_id','version','source_ref','provenance','sha256'):
            check(prior[key]==assets[role][key],'IDENTITY',f'{role}: original {key} changed')
    before=set(old['figures']); now={f['id'] for f in k['figures']}
    add,replace,keys=map(set,(ch.get('add',[]),ch.get('replace',[]),ch.get('style_keys',[])))
    check(not before-now and add==now-before and replace<=before,'REVISION','Unexpected addition, omission or replacement')
    diffs={q for q in old['style'].keys()|style.keys() if old['style'].get(q)!=style.get(q)}
    check(diffs==keys,'STYLE_CHANGE','Changed style keys do not match the approved specification')
    if keys:
        check(not (add or replace) and 'version' in keys and len(keys)>1,'STYLE_CHANGE','Issue a separate versioned restyle')
    admitted={}
    grants=ch.get('new_roles',{})
    check(isinstance(grants,dict) and set(grants)==set(assets)-set(old['asset_pins']),
          'ROLE_GRANT','List exactly the newly approved roles; no renaming, omissions or implicit additions')
    for role,grant in grants.items():
        asset=assets[role]
        check(isinstance(grant,dict) and (set(grant)=={'case_pointer'} or
              (set(grant)=={'task_quote','approval_reviewed'} and grant['approval_reviewed'] is True)),'ROLE_GRANT',role+': cite one original work-order source')
        # Prefer structured source fields. An exact task quotation is a
        # locator for manual review, not proof of semantic approval.
        permitted=add|replace
        if 'case_pointer' in grant:
            source=pointer(c,grant['case_pointer'])
            check(isinstance(source,dict) and source.get('asset_id')==asset['asset_id']
                  and source.get('role')==role and any(q in source for q in ('approved','allowed'))
                  and all(source[q] is True for q in ('approved','allowed') if q in source)
                  and all(source[q]==asset[q] for q in
                  ('version','source_ref','sha256') if q in source),'ROLE_GRANT',role+': source does not match')
            if 'figure_ids' in source:
                targets=source['figure_ids']
                check(type(targets)==list and all(type(v)==str for v in targets),'ROLE_SCOPE',role+': invalid figure grant')
                permitted=permitted.intersection(targets)
            evidence=grant
        else:
            quote=grant.get('task_quote')
            check('approved_additions' not in c and isinstance(quote,str) and 1<=len(quote)<=400 and read(a.task).decode('utf-8-sig').count(quote)==1
                  and all(re.search(r'(?<![A-Za-z0-9_-])'+re.escape(val)+r'(?![A-Za-z0-9_-])',quote)
                          for val in (role,asset['asset_id'])),'ROLE_GRANT',role+': no unique task citation for role and asset')
            evidence={'quote_sha256':digest(quote.encode('utf-8')),'manual_semantics':True}
        planned=[[f['id'],n['id']] for f in k['figures'] for n in f['nodes'] if n['role']==role]
        check(planned and all(fid in permitted for fid,_ in planned),'ROLE_SCOPE',role+': unused or outside changed figures')
        admitted[role]={'evidence':evidence,'occurrences':planned,
                        **{q:asset[q] for q in ('asset_id','version','source_ref','sha256')}}
    return old,add,replace,keys,admitted

def check_revision(k,m,prior):
    if prior is None:return {'kind':'initial'}
    old,add,replace,keys,admitted=prior
    before,now=old['figures'],m['figures']
    for role,item in admitted.items():
        check(m['objects'][role]['occurrences']==item['occurrences'],'ROLE_SCOPE',role+': output placements differ')
    changed=[];stable=[]
    for fid,row in before.items():
        rec=now[fid]
        spec_changed=row['spec_sha256']!=rec['spec_sha256']
        check((fid in replace)==spec_changed,'SCOPE',f'{fid}: content differs from declared change')
        same_svg=row['svg']['sha256']==rec['svg']['sha256']
        same_pixels=row.get('png',{}).get('rgba')==rec.get('png',{}).get('rgba')
        if fid in replace or keys:
            check(not same_svg,'NO_EFFECT',fid+': unchanged editable output')
            if 'png' in row and 'png' in rec:
                check(not same_pixels,'NO_EFFECT',fid+': changed source but indistinguishable preview')
            changed.append(fid)
        else:
            check(same_svg and same_pixels,'DRIFT',fid+': unrelated member was changed')
            stable.append(fid)
    return {'kind':'restyle' if keys else 'members','parent_sha256':k['change']['parent_sha256'],
            **({'introduced':admitted} if admitted else {}),
            'added':sorted(add),'replaced':sorted(replace),'style_keys':sorted(keys),
            'changed':sorted(changed),'stable':sorted(stable)}

def metadata(c,k,m):
    r={'case_id':c['case_id'],'status':'ok','run_status':'ok','source':m['source'],
       'figures':m['figures'],'style':m['style'],'mapping':'series-map.json','style_file':'series-style.json',
       'asset_directory':'objects','changes':m['change'],'object_counts':m['counts'],'uncertainty':[
       'Structural checks against reviewed inputs; approval, generation trace, scientific meaning and visual style require separate verification.']}
    cc=c['output_contract']
    closed=isinstance(cc,dict) and cc.get('additionalProperties') is False and 'properties' in cc
    if closed:
        check(isinstance(cc['properties'],dict) and 'case_id' in cc['properties'] and
              'patternProperties' not in cc,'CONTRACT','Use a directly declared closed schema that includes case_id')
    fields=(cc.get('required') or cc.get('required_fields') or list(cc.get('properties',{})) or list(cc)) if isinstance(cc,dict) else cc
    check(type(fields)==list and all(isinstance(t,str) for t in fields),'CONTRACT','Read the actual field contract')
    if closed:
        required=cc.get('required',[])
        check(isinstance(required,list) and all(isinstance(x,str) and x in cc['properties'] for x in required),
              'CONTRACT','Closed schema has required fields outside declared properties')
        # Required aliases and available optional aliases may refer to real
        # canonical results. Do not invent absent optional values or inject
        # internal receipt fields rejected by the schema.
        fields=required+[t for t in cc['properties'] if t not in required and
                         k.get('aliases',{}).get(t) in r and k['aliases'][t] not in ('status','run_status')]
    missing=[]
    for t in fields:
        if t not in r:
            ref=k.get('aliases',{}).get(t)
            if ref in r and ref not in ('status','run_status'):r[t]=r[ref]
            else:r[t]=None;missing.append(t)
    if missing:
        r.update(status='partial',run_status='partial',unresolved=missing)
    elif isinstance(cc,dict) and 'properties' in cc:
        import jsonschema
        def safe(s):
            if isinstance(s,dict):
                check(not any(t in s for t in ('$ref','$dynamicRef','$recursiveRef')),'CONTRACT','External schema references unsupported')
                for v in s.values():safe(v)
            if isinstance(s,list):
                for v in s:safe(v)
        safe(cc)
        if closed:r={name:r[name] for name in cc['properties'] if name in r}
        jsonschema.validate(r,cc)
    return r,not missing

def row_for(a,f,s,assets,exe,building):
    fid=f['id'];svg=a.out/(fid+'.svg');png=a.out/(fid+'.png')
    check(not svg.is_symlink() and not png.is_symlink(),'OUTPUT',fid)
    if building:
        with svg.open('xb') as fp:fp.write(render(f,s,assets))
    check(exe,'RENDER','Inkscape missing; draft SVG only')
    row=verify_page(svg,f,s,assets,exe)
    if f['preview']:
        if building:core.export_png(svg,png,f['canvas'][0],exe)
        actual=read(png)
        sz=core.verify_png(actual,*f['canvas'])
        with tempfile.TemporaryDirectory(prefix='series-pair-') as tmp:
            ref=Path(tmp)/'check.png'
            core.export_png(svg,ref,f['canvas'][0],exe)
            sample=pixels(png)
            check(sample==pixels(ref),'PIXELS',fid+': stale or edited PNG')
        row['png']={'name':png.name,'pixels':sz,'rgba':sample[1],'sha256':digest(actual)}
    else:check(not png.exists(),'OUTPUT',fid+': unexpected preview')
    return row

def run(a):
    c,k,s,assets=resources(a)
    check(text(k['series_id']),'SERIES','Missing series identifier')
    m={'profile':PROFILE,'case_id':c['case_id'],'series_id':k['series_id'],'style':s,'asset_pins':k['asset_pins'],
       'source':{'case':k['case_sha256'],'task':k['task_sha256'],'style':k['style_sha256'],'registry':k['approved_sha256'],'lock':a.lock_sha256},
       'objects':{},'figures':{}}
    prior=authorize(a,c,k,s,assets)
    building=a.action=='build';obj=a.out/'objects'
    if building:a.out.mkdir(exist_ok=False);obj.mkdir()
    check(a.out.is_dir() and obj.is_dir() and not a.out.is_symlink() and not obj.is_symlink(),'OUTPUT','Use a standalone output folder')
    for role,z in assets.items():
        dest=obj/(role+'.png')
        check(not dest.is_symlink(),'OUTPUT','Linked object')
        if building:
            with dest.open('xb') as w:w.write(z['bytes'])
        check(digest(read(dest))==z['sha256'],'OBJECT_FILE',role)
        m['objects'][role]={**{key:val for key,val in z.items() if key not in ('file','bytes')},
                            'file':f'objects/{role}.png','occurrences':[]}
    reusable={'approved':{v['asset_id']:{**{key:v[key] for key in ('version','sha256','source_ref','provenance','review_note')},
                                               'file':role+'.png'} for role,v in assets.items()}}
    registry=obj/'approved.json'
    if building:write_json(registry,reusable)
    check(not registry.is_symlink() and j(registry)==reusable,'REGISTRY','Released object version table differs')
    m['approved_registry']='objects/approved.json'
    exe=shutil.which(a.inkscape);counts=Counter()
    for f in k['figures']:
        row=row_for(a,f,s,assets,exe,building);m['figures'][f['id']]=row
        for stage in row['stages']:
            counts[stage['role']]+=1
            m['objects'][stage['role']]['occurrences'].append([f['id'],stage['id']])
    match(counts,k['series_counts'],'actual embedded objects')
    m.update(counts=dict(counts),occurrences=sum(counts.values()),distinct_assets=len(counts),
             repeated_uses=sum(counts.values())-len(counts),edges=sum(len(z['edges']) for z in m['figures'].values()))
    m['change']=check_revision(k,m,prior)
    result,complete=metadata(c,k,m)
    outputs={'series-map.json':m,'series-style.json':s,'result.json':result}
    for name,content in outputs.items():
        path=a.out/name
        check(not path.is_symlink(),'OUTPUT',name)
        if building:write_json(path,content)
        else:check(j(path)==content,'READBACK',name+': receipt changed')
    expected=set(outputs)|{'objects'}
    for fid,row in m['figures'].items():expected|={fid+'.svg'}|({fid+'.png'} if 'png' in row else set())
    check(set(p.name for p in a.out.iterdir())==expected and set(p.name for p in obj.iterdir())==({'approved.json'}|{role+'.png' for role in assets}),
          'EXTRA','Unexpected file in the series output')
    check(complete,'CONTRACT','Missing fields: adapt result.json using the actual contract')
    return {q:m[q] for q in ['case_id','counts','occurrences','distinct_assets','repeated_uses','edges','change']}

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('action',choices=['build','verify'])
    for n in ('case','task','lock','style','assets','out'):p.add_argument('--'+n,type=Path,required=True)
    p.add_argument('--lock-sha256',required=True)
    p.add_argument('--previous',type=Path)
    p.add_argument('--inkscape',default='inkscape')
    a=p.parse_args()
    fresh=not a.out.exists() and a.action=='build'
    try:
        report={'ok':True,**run(a)}
    except Exception as e:
        report={'ok':False,'code':getattr(e,'code',type(e).__name__),'detail':str(e)[:450]}
        if fresh and a.out.is_dir() and not a.out.is_symlink() and not (a.out/'result.json').exists():
            write_json(a.out/'result.json',{'case_id':j(a.case).get('case_id'),'status':'partial','run_status':'partial',**report})
    print(json.dumps(report,ensure_ascii=True,sort_keys=True))
    return 0 if report['ok'] else 2

if __name__=='__main__':sys.exit(main())
