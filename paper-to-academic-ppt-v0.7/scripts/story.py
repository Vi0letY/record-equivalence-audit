"""v0.7: bind a reviewed scientific talk to actual source, case and layout placeholders.
A lexical and mechanical gate; author judgements remain explicit in the evidence ledger.
"""
from pathlib import Path
from io import BytesIO
from zipfile import ZipFile
import argparse, os, json, re, shutil, subprocess, sys, math, platform
import pptx
from pptx import Presentation
import pymupdf as fitz
from PIL import Image, ImageChops, ImageStat
from paper_claims import parse, digest, norm, string, locate, extract, need, Review
from render_talk import rerender
import scope_review

ROLES = ['question','method','result','limitations']
GOALS = ('audience','duration_seconds','slide_count')
ZOOM = 2

def dump(p,o):
    tmp=p.with_suffix('.tmp')
    tmp.write_text(json.dumps(o,ensure_ascii=False,indent=2),encoding='utf-8')
    os.replace(tmp,p)

def fieldset(contract):
    if isinstance(contract,list) and all(isinstance(k,str) for k in contract):
        return contract
    if isinstance(contract,dict):
        if isinstance(contract.get('properties'),dict):
            return list(contract['properties'])
        for key in ('fields','required_fields','required'):
            if key in contract and isinstance(contract[key],list):
                return [m if isinstance(m,str) else m['name'] for m in contract[key]]
        return list(contract)
    raise ValueError('Read literal output_contract and map its fields before completion')

def snapshot(a):
    files={k:getattr(a,k).read_bytes() for k in ('case','task','paper','template')}
    c=parse(files['case'])
    need(c.get('case_id') not in (None,''),'case_id','Missing case_id')
    task=files['task'].decode('utf-8-sig')
    need(task.strip(),'missing_task','Empty task.md')
    hashes={k:digest(b) for k,b in files.items()}
    return files,c,task,hashes

def basis(files):
    # The template is an editable pptx; no macro, embedded active content, or linked picture.
    with ZipFile(BytesIO(files['template'])) as z:
        need(not any(k.lower().endswith('vbaproject.bin') or k.startswith(('ppt/embeddings/','ppt/activeX/')) for k in z.namelist()),
             'unsafe_template','Unsupported active content; use a clean local template')
        for k in z.namelist():
            if k.endswith('.rels'):
                from lxml import etree as xml
                for r in xml.fromstring(z.read(k),parser=xml.XMLParser(resolve_entities=False,no_network=True)):
                    need(r.get('TargetMode')!='External' or r.get('Type','').endswith('/hyperlink'),
                         'linked_object','External media are unsupported')
    return Presentation(BytesIO(files['template']))

def layouts(prs):
    return [l for m in prs.slide_masters for l in m.slide_layouts]

def slots(layout):
    return [{'idx':s.placeholder_format.idx,'type':s.placeholder_format.type.name,
             'name':s.name,'pt':[round(x/12700,1) if x is not None else None for x in [s.left,s.top,s.width,s.height]]}
            for s in layout.placeholders]

def inventory(a):
    files,c,task,hashes=snapshot(a)
    prs=basis(files)
    return {'case_id':c['case_id'],'sha256':hashes,
            'paper_pages':{str(i):p for i,p in enumerate(extract(files['paper']),1)},
            'case_constraints':{k:c.get(k) for k in GOALS},
            'output_contract':c.get('output_contract'),'template_slides':len(prs.slides),
            'seed_pages':[{'slide_id':s.slide_id,'layout':s.slide_layout.name,
                           'slots':{str(z.placeholder_format.idx):z.text for z in s.placeholders if z.has_text_frame}}
                          for s in prs.slides],
            'layouts':[{'layout':l.name,'xml':str(l.part.partname),'master':str(l.slide_master.part.partname),'slots':slots(l)} for l in layouts(prs)]}

def skeleton(inv,number):
    """Non-answer scaffold. Deliberately leave attestations, claims and layout choices unset."""
    metadata=inv['case_constraints']
    n=metadata.get('slide_count') or number or inv['template_slides']
    need(type(n)==int and 4<=n<=120,'pages','Supply --count from the task for a new, 4–120 page outline')
    j=dict(case_id=inv['case_id'],sha256=inv['sha256'],**metadata,
           language=None,constraint_quotes={},min_pt=None,map={},slides=[])
    j['slide_count']=n
    for i in range(n):
        row=dict(id='claim-'+str(i+1),role=None,seconds=None,title=None,cue=None,owner=None,
                 evidence_kind=None,uncertainty=None,locator={'page':None,'anchor':None,'excerpt':None},
                 fact=None,layout=None,layout_xml=None,title_idx=None,body_idx=None)
        if inv['template_slides']==n:
            seed=inv['seed_pages'][i]
            row.update(seed_id=seed['slide_id'],seed_text=seed['slots'],layout=seed['layout'])
        j['slides'].append(row)
    return j

def validate_targets(c,t,j):
    for k in GOALS:
        v=j[k]
        if k=='audience': string(v,k)
        else: need(type(v)==int and v>0,'constraint',f'Expected positive integer {k}')
        if k in c:
            need(c[k]==v,'constraint',f'{k} differs from case.json')
        else:
            # Require a literal work-order extract if constraints are in prose.
            src=j['constraint_quotes'][k]
            need(src in t and src.strip() and (str(v) in src if k=='audience' else
                 re.search(r'(?<![0-9.])'+str(v)+r'(?![0-9.])',src) or
                 (k=='duration_seconds' and v%60==0 and re.search(r'(?<![0-9.])'+str(v//60)+r'\s*(?:分钟|min)',src,re.I))),
                 'constraint',f'{k} requires literal task.md evidence; normalize time explicitly')
    rows=j['slides']
    need(len(rows)==j['slide_count'] and len(rows)>=4,'slide_count','Wrong number of pages; at least four roles required')
    need(all(type(r['seconds'])==int and r['seconds']>0 for r in rows)
         and sum(r['seconds'] for r in rows)==j['duration_seconds'],'duration','Check the sum of speaker times')
    roles=[r['role'] for r in rows]
    need(set(roles)==set(ROLES) and roles==sorted(roles,key=ROLES.index),'arc','Missing or unordered question, method, result, limitations')
    need(len({r['id'] for r in rows})==len(rows) and len({norm(r['cue']) for r in rows})==len(rows),
         'duplicate','Give each slide an independent evidence identifier and speaker cue')
    need(10<=j['min_pt']<=44 and not isinstance(j['min_pt'],bool) and j['min_pt']>=c.get('min_pt',10),'font','Respect the font floor')
    if 'language' in c: need(j['language']==c['language'],'constraint','Language differs from case.json')

def exact_fact(r,pages,d):
    cid=string(r['id'],'id')
    proof=locate(pages,r['locator'],d,cid)
    fact=string(r['fact'],cid,360)
    # Don't drop a leading minus, unit, qualifier or boundary inside the approved quote.
    need(fact==proof['excerpt'],'fact',cid+': visible evidence sentence must equal the reviewed literal source sentence')
    lines=pages[proof['pdf_page']-1]
    lo,hi=proof['extracted_lines']
    block=norm(' '.join(lines[lo-1:hi]))
    start=block.index(fact); end=start+len(fact)
    before=block[:start].rstrip(); after=block[end:].lstrip()
    need((not before or before[-1] in '.?!。？！') and (not after or fact[-1] in '.?!。？！'),
         'fragment',cid+': use a complete sentence, not a truncated value or conditional clause')
    if r['role']=='result':
        need(r['owner']=='this_study' and r['evidence_kind']=='observed','attribution',cid+': not approved as a primary measurement')
    else:
        need(r['owner'] in ('this_study','prior_work') and r['evidence_kind'] in ('context','procedure','limitation','observed'),
             'attribution',cid+': review source ownership and evidence class')
    title=string(r['title'],cid,120)
    cue=string(r['cue'],cid,640)
    need(cue not in [fact,title] and fact not in cue and cue not in fact and title!=fact,'cue',cid+': write a distinct transition or cue')
    # High-risk numbers belong in the verbatim fact, not in paraphrases.
    need(not any(ch.isnumeric() and (ch.isascii() or not '\u4e00'<=ch<='\u9fff') for ch in title+cue),
         'unbound_numeric',cid+': place all scientific numeric statements in the checked quote')
    return {**proof,'title':title,'fact':fact,'cue':cue,'owner':r['owner'],'evidence_kind':r['evidence_kind'],
            'role':r['role'],'seconds':r['seconds'],'uncertainty':string(r['uncertainty'],cid)}

def bind_caption(page,rect,cap,label,cid):
    """Check the actual quoted lines, not just a label near some picture."""
    quote=cap['excerpt']
    tail=quote[len(label):]
    need(tail and any(ch.isalnum() for ch in tail) and not
         (label[-1].isalnum() and (tail[0].isalnum() or re.match(r'^[.．-]\d',tail))),
         'caption',cid+': use the complete figure identifier and a caption with content')
    lines=[]; matches=[]
    for block in page.get_text('dict',flags=fitz.TEXTFLAGS_TEXT)['blocks']:
        group=[]
        for line in block.get('lines',[]):
            text=norm(''.join(s['text'] for s in line['spans']))
            if not text:continue
            box=fitz.Rect(line['bbox'])
            visible=(line['dir']==(1,0) and page.rect.contains(box) and
                     all(s.get('alpha',0)>0 and s.get('char_flags',0)&24
                         for s in line['spans'] if s['text'].strip()))
            lines.append((box,text,visible))
            group.append(len(lines)-1)
        # Never join across PDF blocks or take a substring from a longer caption.
        if norm(' '.join(lines[i][1] for i in group))==quote:
            matches.append(group)
    need(len(matches)==1,'caption',cid+': no unique full caption block; review the source layout')
    ids=matches[0]
    boxes=[lines[i][0] for i in ids]
    def overlap(a,b):return min(a.x1,b.x1)-max(a.x0,b.x0)
    need(-1<=boxes[0].y0-rect.y1<=30,'caption',cid+': the quoted caption is not below this crop')
    images=[fitz.Rect(b) for kind,b in page.get_bboxlog() if kind in ('fill-image','ignore-text')]
    for k,(idx,b) in enumerate(zip(ids,boxes)):
        need(lines[idx][2] and not any(b.intersects(i) for i in images),
             'caption',cid+': scanned, hidden or non-horizontal caption; inspect visually')
        need(overlap(b,rect)>=.5*min(b.width,rect.width),'caption',cid+': figure and caption do not align')
        if k:
            a=boxes[k-1]
            need(.4*a.height<=b.y0-a.y0<=1.8*max(a.height,b.height) and overlap(a,b)>0,
                 'caption',cid+': discontinuous caption lines')
        need(not any(j not in ids and rect.y1-1<=(other.y0+other.y1)/2<=b.y1
                     for j,(other,_,_) in enumerate(lines)),
             'caption',cid+': other text or another column competes with this caption')
    return [list(b) for b in boxes]

def crop(page,fig,cid,pages,d,pageno):
    label=string(fig['label'],cid,100)
    cap=locate(pages,fig['locator'],d,cid+'-figure')
    need(cap['pdf_page']==pageno and cap['excerpt'].startswith(label) and page.rotation==0,
         'figure_page',cid+': caption, uncropped source page and evidence must agree')
    rect=fitz.Rect(fig['xyxy_pt'])
    need(not rect.is_empty and page.rect.contains(rect) and rect.width>=30 and rect.height>=20,'crop',cid)
    cap["caption_lines_pt"]=bind_caption(page,rect,cap,label,cid)
    pm=page.get_pixmap(matrix=fitz.Matrix(ZOOM,ZOOM),clip=rect,alpha=False,colorspace=fitz.csRGB)
    buf=pm.tobytes('png')
    need(max(ImageStat.Stat(Image.open(BytesIO(buf))).stddev)>4,'empty_crop',cid)
    return buf,{'label':label,'source':cap,'crop_pt':list(rect),'rgb_png_sha256':digest(buf),'size':[pm.width,pm.height]}

def ph(page,index,types,cid):
    found=[s for s in page.placeholders if s.placeholder_format.idx==index and s.placeholder_format.type.name in types]
    need(len(found)==1,'placeholder',cid+': no unique suitable native placeholder '+str(index))
    s=found[0]
    need(all(isinstance(x,int) for x in (s.left,s.top,s.width,s.height)) and s.width>0 and s.height>0,
         'placeholder',cid+': unresolved placeholder geometry')
    return s

def box(shape):
    return [v/12700 for v in (shape.left,shape.top,shape.left+shape.width,shape.top+shape.height)]

# Content-only errors tied to one planned slide. Keep global/structural failures atomic.
LOCAL_REVIEW_CODES=frozenset({
    'contract_shape','locator_page_missing','locator_anchor_mismatch',
    'locator_excerpt_missing','locator_excerpt_ambiguous','fact','fragment',
    'attribution','cue','unbound_numeric',
})

def review_pages(j,pages,sha,review_rows,review_error):
    reviewed=[]
    occupied={row['id'] for row in j['slides']}
    for i,row in enumerate(j['slides'],1):
        try:
            if isinstance(row.get('fact'),str) and len(norm(row['fact']))>360:
                # Specific reason for the public wording bound; exact_fact still enforces it.
                raise Review('fact_length','Choose a shorter complete, source-bound sentence.')
            verified=exact_fact(row,pages,sha)
            reviewed.append(scope_review.apply(j,row,i,verified,pages,sha,review_rows,review_error))
        except Review as ex:
            if ex.code not in LOCAL_REVIEW_CODES and ex.code!='fact_length':
                raise
            # Do not echo rejected prose, coordinates, or maliciously long claim IDs.
            label=f'pending-review-{i}'
            while label in occupied:label+='-r'
            occupied.add(label)
            reviewed.append({
                'id':label,
                'role':row['role'],'seconds':row['seconds'],
                'title':'REVIEW REQUIRED' if str(j.get('language','')).lower() not in ('zh','zh-cn','zh-hans') else '本页待核',
                'fact':'Evidence not verified. This slide is not ready to present.' if str(j.get('language','')).lower() not in ('zh','zh-cn','zh-hans') else '证据未核实，本页不可作为正式内容使用。',
                'cue':'Verified evidence is required before presenting this page.' if str(j.get('language','')).lower() not in ('zh','zh-cn','zh-hans') else '核实原文与证据后方可讲解本页。',
                'uncertainty':'Page content withheld. Timing is planned only.',
                'withheld_claim':{'error':ex.code,'detail':'Review this numbered slide using the original inputs; unverified claim omitted.'},
            })
    return reviewed

def compose(prs,files,j,pages,sha,out,reviewed):
    seeded=bool(len(prs.slides))
    if seeded:
        need(len(prs.slides)==len(j['slides']) and j.get('mode')=='replace_placeholders',
             'starting_deck','Existing pages require explicit per-slide replacement bindings. Never delete sample or extra slides.')
    else:
        need(j.get('mode','new_slides')=='new_slides','starting_deck','This deck has no starting slides')
    cards=[]
    with fitz.open(stream=files['paper'],filetype='pdf') as doc:
        for i,r in enumerate(j['slides'],1):
            e={**reviewed[i-1]}
            cid=e['id']
            choices=[l for l in layouts(prs) if l.name==r['layout'] and str(l.part.partname)==r['layout_xml']]
            need(len(choices)==1,'layout',cid+': choose by both layout name and XML part')
            layout=choices[0]
            if seeded:
                page=prs.slides[i-1]
                need(page.slide_layout==layout and page.slide_id==r['seed_id'],'seed_layout',cid)
                expected={str(z.placeholder_format.idx):z.text for z in page.placeholders if z.has_text_frame}
                need(r['seed_text']==expected,'seed_text',cid+': starting text changed')
                need(all(z.is_placeholder and z.has_text_frame and
                         (not z.text.strip() or z.placeholder_format.idx in (r['title_idx'],r['body_idx'])) for z in page.shapes),
                     'seed_extras',cid+': do not retain unreviewed content or overwrite unsupported elements')
                need(not page.has_notes_slide or not page.notes_slide.notes_text_frame.text.strip(),
                     'seed_notes',cid+': do not overwrite existing speaker notes')
            else:
                page=prs.slides.add_slide(layout)
            e.update({'slide':i,'layout':layout.name,'layout_xml':str(layout.part.partname),'master_xml':str(layout.slide_master.part.partname),
                      'title_idx':r['title_idx'],'body_idx':r['body_idx'],'slide_id':page.slide_id})
            if seeded and 'withheld_claim' not in e:e['replaced_text']=r['seed_text']
            title=ph(page,r['title_idx'],('TITLE','CENTER_TITLE'),cid)
            body=ph(page,r['body_idx'],('BODY','OBJECT','SUBTITLE'),cid)
            title.text=e['title']; body.text=e['fact']
            e['bounds']={'title':box(title),'fact':box(body)}
            source=f"PDF p.{e['pdf_page']}" if 'withheld_claim' not in e else 'No source claim verified'
            if r.get('figure') and 'withheld_claim' not in e:
                fig=r['figure']
                need(fig['idx'] not in (r['title_idx'],r['body_idx']),'figure_slot',cid)
                dest=ph(page,fig['idx'],('OBJECT','PICTURE'),cid)
                try:
                    buf,proof=crop(doc[e['pdf_page']-1],fig,cid,pages,sha,e['pdf_page'])
                except Review as ex:
                    # A valid text draft is still usable. Do not embed a doubtful figure.
                    e['withheld_figure']={'error':ex.code,'detail':str(ex),'requested_label':fig.get('label')}
                    source+=' | Figure omitted: review required'
                else:
                    sw,sh=proof['size']; scale=min(dest.width/sw,dest.height/sh)
                    w,h=int(sw*scale),int(sh*scale)
                    pic=page.shapes.add_picture(BytesIO(buf),dest.left+(dest.width-w)//2,dest.top+(dest.height-h)//2,w,h)
                    pic.name='Source '+proof['label']
                    proof.update({'rect':box(pic),'name':pic.name,'slot_idx':fig['idx']})
                    e['figure']=proof
                    source+=' | '+proof['label']
            e['notes']=e['cue']+'\n'+source+f" | {e['seconds']} s"
            page.notes_slide.notes_text_frame.text=e['notes']
            cards.append(e)
    dump(out/'evidence-map.json',cards)
    prs.save(out/'talk.pptx')
    return cards

def flatten(s):
    return ''.join(norm(s).split())

def rgb_sprite(page,area,shape):
    # Render only the visible region; an embedded but hidden image is not evidence.
    pix=page.get_pixmap(matrix=fitz.Matrix(2,2),clip=fitz.Rect(area),alpha=False,colorspace=fitz.csRGB)
    return Image.frombytes('RGB',(pix.width,pix.height),pix.samples).resize(shape)

def check(out,files,cards,j):
    prs=Presentation(out/'talk.pptx')
    rendered=[]
    with ZipFile(BytesIO(files['template'])) as orig, ZipFile(out/'talk.pptx') as live:
        from lxml import etree
        for name in orig.namelist():
            if name.startswith(('ppt/slideLayouts/','ppt/slideMasters/','ppt/theme/','ppt/media/')):
                x,y=orig.read(name),live.read(name)
                if name.endswith(('.xml','.rels')):
                    def canonical(b):
                        tree=etree.fromstring(b,parser=etree.XMLParser(resolve_entities=False,no_network=True))
                        if name.endswith('.rels'):tree[:]=sorted(tree,key=lambda n:n.get('Id'))
                        return etree.tostring(tree,method='c14n')
                    x,y=canonical(x),canonical(y)
                need(x==y,'inheritance','Changed template part '+name)
    with fitz.open(out/'talk.pdf') as pdf:
        need(len(prs.slides)==len(pdf)==len(cards),'page_count','Rendered or editable page count mismatch')
        original=basis(files)
        need((prs.slide_width,prs.slide_height)==(original.slide_width,original.slide_height),'dimensions','Page ratio changed')
        for page,sl,e in zip(pdf,prs.slides,cards):
            cid=e['id']
            need(sl.slide_id==e['slide_id'] and str(sl.slide_layout.part.partname)==e['layout_xml'] and sl.slide_layout.name==e['layout'] and
                 str(sl.slide_layout.slide_master.part.partname)==e['master_xml'],'master',cid)
            need(sl.notes_slide.notes_text_frame.text==e['notes'],'speaker_notes',cid)
            need(abs(page.rect.width-prs.slide_width/12700)<1 and abs(page.rect.height-prs.slide_height/12700)<1,'dimensions',cid)
            spans=[s for b in page.get_text('dict',flags=fitz.TEXTFLAGS_TEXT)['blocks'] for line in b.get('lines',[]) for s in line['spans'] if s['text'].strip()]
            placed={}; report={'slide':e['slide'],'text':{}}
            for key,index in [('title',e['title_idx']),('fact',e['body_idx'])]:
                sh=sl.placeholders[index]
                need(sh.text==e[key] and box(sh)==e['bounds'][key],'editable',cid+': '+key)
                rect=fitz.Rect(box(sh))
                hits=[s for s in spans if fitz.Rect(s['bbox']).intersects(rect)]
                visible=flatten(' '.join(s['text'] for s in hits))
                need(flatten(e[key])==visible.lstrip('•◦▪'),'render_text',cid+': missing/cropped '+key)
                bound=fitz.Rect(hits[0]['bbox'])
                for s in hits[1:]:bound.include_rect(s['bbox'])
                need(page.rect.contains(bound) and (rect+(-3,-5,3,5)).contains(bound),'overflow',cid+': '+key)
                minsize=min(s['size'] for s in hits)
                need(minsize+.1>=j['min_pt'],'font_floor',cid+': '+key)
                fonts=sorted({s['font'] for s in hits})
                if j.get('allowed_fonts'):
                    need(all(f in j['allowed_fonts'] for f in fonts),'font_family',cid+': unexpected rendered font '+repr(fonts))
                report['text'][key]={'fonts':fonts,'min_pt':round(minsize,2),'bounds_pt':[round(x,2) for x in bound]}
                need(not any(bound.intersects(b) for b in placed.values()),'overlap',cid)
                placed[key]=bound
            if 'figure' in e:
                f=e['figure']; boxf=fitz.Rect(f['rect'])
                pics=[s for s in sl.shapes if s.name==f['name']]
                need(len(pics)==1 and digest(pics[0].image.blob)==f['rgb_png_sha256'] and box(pics[0])==f['rect'],
                     'picture_readback',cid)
                need(page.rect.contains(boxf) and not any(boxf.intersects(b) for b in placed.values()),'figure_overlap',cid)
                ref=Image.open(BytesIO(pics[0].image.blob)).convert('RGB')
                canvas=(128,128)
                target=ref.resize(canvas)
                ma=max(ImageStat.Stat(ImageChops.difference(target,rgb_sprite(page,boxf,canvas))).mean)
                ink=max(ImageStat.Stat(target).stddev)
                need(ma<=min(12,ink*.3),'figure_visibility',cid+': inspect exported image')
                report['figure_mean_abs_error']=round(ma,3)
            page.get_pixmap(matrix=fitz.Matrix(1.5,1.5),alpha=False).save(out/f"slide-{e['slide']:02}.png")
            rendered.append(report)
    dump(out/'render.json',rendered)
    return rendered

def fulfill(c,r,j):
    # A reported result is not arbitrary user-supplied JSON. Only map values we generated.
    available={k for k,v in r.items() if v is not None}-{'contract_unresolved'}
    mapping=j.get('map',{})
    need('contract_unresolved' not in mapping and 'error' not in mapping,'contract','Choose only output field aliases')
    missing=[]
    for key in fieldset(c['output_contract']):
        src=mapping.get(key,key)
        if src not in available or (key in available and key!=src) or key in ('error','detail','contract_unresolved'):
            missing.append(key)
            r.setdefault(key,None)
        else:
            r[key]=r[src]
    if missing:
        r['contract_unresolved']=missing
        raise ValueError('Bind the remaining required fields to verified values: '+repr(missing))
    schema=c.get('output_contract')
    if isinstance(schema,dict) and 'properties' in schema:
        import jsonschema
        def safe(q):
            if isinstance(q,dict):
                if any(x in q for x in ('$ref','$dynamicRef','$recursiveRef')):raise ValueError('Inspect schema references offline')
                for p in q.values():safe(p)
            if isinstance(q,list):
                for p in q:safe(p)
        safe(schema)
        jsonschema.validate(r,schema)

def build(a):
    out=a.out
    out.mkdir(parents=True,exist_ok=False)
    r={'status':'partial','case_id':None,'changes':[],'uncertainty':['Audience fit and evidence ownership require editorial review. Timing is planned, not measured.']}
    dest=out/'result.json'
    dump(dest,r)
    try:
        files,c,task,sha=snapshot(a)
        r.update(case_id=c['case_id'],input_sha256=sha)
        try:
            for name in fieldset(c['output_contract']):
                r.setdefault(name,None)
        except Exception:
            pass
        dump(dest,r)
        ledger=a.ledger.read_bytes()
        need(digest(ledger)==a.ledger_sha256,'ledger','Reviewed ledger hash changed')
        j=parse(ledger)
        need(j['sha256']==sha and j['case_id']==c['case_id'],'inputs','Evidence ledger belongs to a different batch')
        validate_targets(c,task,j)
        r.update(ledger_sha256=digest(ledger),**{k:j[k] for k in GOALS})
        if j.get('language'):r['language']=j['language']
        r['versions']={'skill':'0.7','python':platform.python_version(),'python_pptx':pptx.__version__,'pymupdf':fitz.VersionBind}
        r['changes'].append('Bound case, paper, task, editable layout template and reviewed ledger.')
        dump(dest,r)
        pages=extract(files['paper'])
        review_meta,review_rows,review_error=scope_review.load(a.review,a.review_sha256)
        if review_meta is not None:r['wording_review']=review_meta
        reviewed=review_pages(j,pages,sha['paper'],review_rows,review_error)
        claim_issues=[dict(slide=i,kind='claim',**entry['withheld_claim']) for i,entry in enumerate(reviewed,1) if 'withheld_claim' in entry]
        if claim_issues:
            r['review_items']=claim_issues
            r['uncertainty'].extend(f"Slide {x['slide']}: claim withheld; {x['error']}" for x in claim_issues)
            dump(dest,r)
        need(len(claim_issues)<len(reviewed),'all_pages_withheld','No page passed claim validation; no placeholder-only deck produced.')
        cards=compose(basis(files),files,j,pages,sha['paper'],out,reviewed)
        r.update(deck='talk.pptx',evidence_map='evidence-map.json',sources=cards,notes=[e['notes'] for e in cards],
                 uncertainty=r['uncertainty']+[str(e['slide'])+': '+e['uncertainty'] for e in cards])
        figure_issues=[dict(slide=e['slide'],kind='figure',**e['withheld_figure']) for e in cards if 'withheld_figure' in e]
        wording_issues=[dict(slide=e['slide'],kind='wording',**issue)
                        for e in cards for issue in e.get('withheld_wording',[])]
        # Keep previous mechanical diagnostics primary if a structural or evidence fault also exists.
        issues=sorted(claim_issues+figure_issues,key=lambda e:e['slide'])+wording_issues
        if issues:
            r['review_items']=issues
            r['uncertainty'].extend(f"Slide {x['slide']}: figure omitted; {x['detail']}" for x in figure_issues)
            r['changes'].append('Draft only. Unverified claims, figures or wording are withheld pending source review.')
        r['changes'].append('Filled native placeholders and notes; no source slide was removed. Figure crops are images, not editable data charts.')
        dump(dest,r)
        need(a.soffice,'missing_renderer','A draft exists but LibreOffice was not found')
        r['versions']['office']=subprocess.run([a.soffice,'--version'],capture_output=True,text=True,timeout=15,check=True).stdout.strip()
        rerender(out/'talk.pptx',out,a.soffice)
        r['pdf']='talk.pdf'
        report=check(out,files,cards,j)
        r.update(previews=[f"slide-{i:02}.png" for i in range(1,len(cards)+1)],render_report='render.json',
                 fonts=sorted({f for p in report for o in p['text'].values() for f in o['fonts']}))
        r['artifact_sha256']={x.name:digest(x.read_bytes()) for x in sorted(out.iterdir()) if x.is_file() and x!=dest}
        r['changes'].append('Reopened PPTX and independently rendered PDF; inspected native content, notes, master, layout, font size and figure region.')
        if issues:
            fulfill(c,r,j)
            raise Review(issues[0]['error'],issues[0]['detail'])
        r.update(status='ok',scope='mechanical checks passed, separate wording review recorded; no automatic semantic certification')
        fulfill(c,r,j)
        dump(dest,r)
        return 0
    except Exception as ex:
        r.update(status='partial' if (out/'talk.pptx').exists() else 'blocked',error=getattr(ex,'code',type(ex).__name__),detail=str(ex)[:600])
        if isinstance(locals().get('j'),dict) and isinstance(j.get('map'),dict):
            for k,v in j['map'].items():
                if v=='status' and r.get(k)=='ok':r[k]=r['status']
        dump(dest,r)
        print(r['error'],r['detail'],file=sys.stderr)
        return 2

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('mode',choices=['inspect','review-request','build'])
    for k in ('case','task','paper','template','out'):p.add_argument('--'+k,type=Path,required=True)
    p.add_argument('--skeleton',type=Path,help='Optional new outline JSON (inspect only)')
    p.add_argument('--count',type=int,help='Task slide count when not given in case.json')
    p.add_argument('--ledger',type=Path)
    p.add_argument('--ledger-sha256')
    p.add_argument('--review',type=Path,help='Frozen title/cue review JSON for build')
    p.add_argument('--review-sha256',help='SHA-256 received from the reviewer for build')
    p.add_argument('--soffice',default=shutil.which('soffice'))
    a=p.parse_args()
    if a.mode=='inspect':
        if a.out.exists():p.error('Use a new inventory path')
        inv=inventory(a)
        dump(a.out,inv)
        if a.skeleton:
            if a.skeleton.exists():p.error('Use a new skeleton path')
            dump(a.skeleton,skeleton(inv,a.count))
        return 0
    if not (a.ledger and a.ledger_sha256):p.error('Provide a reviewed ledger and its independent SHA256')
    if a.mode=='review-request':
        if a.out.exists():p.error('Use a new review request path')
        _,c,task,sha=snapshot(a)
        raw=a.ledger.read_bytes()
        need(digest(raw)==a.ledger_sha256,'ledger','Reviewed ledger hash changed')
        j=parse(raw)
        need(j['sha256']==sha and j['case_id']==c['case_id'],'inputs','Evidence ledger belongs to a different batch')
        validate_targets(c,task,j)
        dump(a.out,scope_review.request(j))
        return 0
    if bool(a.review)!=bool(a.review_sha256):p.error('Provide both the review and its frozen SHA-256, or neither for a draft')
    return build(a)

if __name__=='__main__':sys.exit(main())
