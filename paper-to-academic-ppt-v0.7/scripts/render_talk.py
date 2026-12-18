"""Build an editable academic talk from approved claims; never infer new claims."""
from __future__ import annotations
import argparse, hashlib, json, re, shutil, subprocess, tempfile, unicodedata
from io import BytesIO
from pathlib import Path
from PIL import Image, ImageChops, ImageStat
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.util import Inches, Pt
from pptx.oxml.ns import qn
import pymupdf as fitz

FONTS = 'Noto Sans CJK SC'
INK = '162C32'
MUTED = '4E656B'
ACCENT = '155C58'
PAPER = 'F8F7F1'

def h(data):
    return hashlib.sha256(data).hexdigest()

def norm(s):
    return re.sub(r'\s+', '', unicodedata.normalize('NFC', s))

def bound(root, relative):
    p = (root / relative).resolve()
    if not p.is_relative_to(root) or not p.is_file():
        raise ValueError('Figure must be a regular file under the approved source folder')
    return p

def put(sl, slots, name, s, pos, size, color=INK, bold=False):
    if not isinstance(s, str) or not s.strip():
        raise ValueError(f'Missing {name}')
    sh = sl.shapes.add_textbox(*(Inches(v) for v in pos))
    sh.name = name
    tf = sh.text_frame
    tf.word_wrap = False
    for key in ('margin_left', 'margin_right', 'margin_top', 'margin_bottom'):
        setattr(tf, key, 0)
    for i, line in enumerate(s.split('\n')):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.space_after = Pt(5)
        r = p.add_run()
        r.text = line
        r.font.name = FONTS
        r.font.size = Pt(size)
        r.font.color.rgb = RGBColor.from_string(color)
        r.font.bold = bold
    x,y,w,hgt=pos
    slots.append(dict(name=name,text=s,box=[v*72 for v in (x,y,x+w,y+hgt)],min_pt=size-0.75))

def mark(sl, pos, color):
    sh = sl.shapes.add_shape(MSO_SHAPE.RECTANGLE, *(Inches(v) for v in pos))
    sh.fill.solid(); sh.fill.fore_color.rgb = RGBColor.from_string(color)
    sh.line.fill.background()
    style = sh._element.find(qn("p:style"))
    if style is not None:
        sh._element.remove(style)

def compose(plan, root, dest):
    rs = Presentation()
    rs.slide_width = Inches(13 + 1/3); rs.slide_height = Inches(7.5)
    specs = []
    secs = 0
    for i,page in enumerate(plan['slides'],1):
        sl = rs.slides.add_slide(rs.slide_layouts[6])
        sl.background.fill.solid()
        sl.background.fill.fore_color.rgb = RGBColor.from_string(PAPER)
        mark(sl,(.7,.55,.18,.25),ACCENT)
        mark(sl,(.72,6.7,11.9,.014),'A8B8B4')
        marks = []
        put(sl,marks,'Section',page['section'],(1,.49,8,.38),15,ACCENT,True)
        put(sl,marks,'Title',page['title'],(.72,1.04,11.9,.78),34,INK,True)
        text_width = 5.25 if 'figure' in page else 11.85
        put(sl,marks,'Key point',page['key_point'],(.75,2.16,text_width,1.78),25,INK,True)
        put(sl,marks,'Context',page['context'],(.75,4.15,text_width,2.16),18)
        put(sl,marks,'Source',page['source'],(.75,6.91,11.05,.34),12,MUTED)
        put(sl,marks,'Slide counter',f'{i:02d} / {len(plan["slides"]):02d}',(11.9,6.91,.8,.35),12,MUTED)
        notes = page['notes']
        dur = page['seconds']
        if type(dur) is not int or dur <= 0 or not isinstance(notes,str) or not notes.strip():
            raise ValueError('A timed, editable notes script is required for each slide')
        secs += dur
        notes = f'{dur} s\n{notes}'
        sl.notes_slide.notes_text_frame.text = notes
        spec = {'slots':marks,'notes':notes, 'fig':None}
        if 'figure' in page:
            f = page['figure']; raw = bound(root,f['file']).read_bytes()
            if h(raw) != f['sha256']:
                raise ValueError('Figure hash differs from approved extraction')
            with Image.open(BytesIO(raw)) as img:
                if img.mode != 'RGB' or img.format not in ('PNG','JPEG'):
                    raise ValueError('Deliver plain RGB lossless PNG or JPEG from reviewed extraction')
                iw,ih=img.size
            scale=min(6.2/iw,3.95/ih)
            w,ht=iw*scale,ih*scale
            x,y=6.35+(6.2-w)/2,2.05+(3.95-ht)/2
            sl.shapes.add_picture(BytesIO(raw), Inches(x), Inches(y), Inches(w), Inches(ht)).name = 'Evidence panel'
            put(sl,marks,'Panel caption',f['caption'],(6.36,6.16,6.2,.34),12,MUTED)
            spec['fig']={'file':f['file'],'sha256':f['sha256'],'box':[z*72 for z in (x,y,x+w,y+ht)]}
        specs.append(spec)
    if not specs or secs != plan['duration_seconds']:
        raise ValueError('Required slide timing must add up exactly')
    rs.save(dest)
    return specs

def rerender(deck, out, soffice):
    pdf = out / 'talk.pdf'
    with tempfile.TemporaryDirectory(dir=out) as d:
        profile = (Path(d)/'profile').resolve().as_uri()
        p = subprocess.run([soffice,f'-env:UserInstallation={profile}','--headless','--norestore','--convert-to','pdf:impress_pdf_Export','--outdir',str(out),str(deck)],capture_output=True,timeout=110)
    if p.returncode or not pdf.is_file() or pdf.stat().st_size==0:
        raise ValueError('No PDF from fresh LibreOffice render: '+p.stderr.decode(errors='replace')[-400:])
    return pdf

def audit(deck,pdf,specs,root):
    errors=[]
    rs=Presentation(deck)
    with fitz.open(pdf) as doc:
        if len(rs.slides)!=len(specs) or len(doc)!=len(specs):
            return ['Page count differs from the approved talk']
        for i,(s,p,e) in enumerate(zip(rs.slides,doc,specs),1):
            expected={o['name']:o['text'] for o in e['slots']}
            texts={o.name:o.text for o in s.shapes if o.has_text_frame and o.text.strip()}
            if texts!=expected:
                errors.append(f'{i}: named editable text does not equal the approved slide plan')
            if norm(s.notes_slide.notes_text_frame.text)!=norm(e['notes']):
                errors.append(f'{i}: speaker notes differ')
            spans=[sp for b in p.get_text('dict',flags=fitz.TEXTFLAGS_DICT & ~fitz.TEXT_PRESERVE_IMAGES)['blocks']
                   if b['type']==0 for ln in b['lines'] for sp in ln['spans'] if sp['text'].strip()]
            matched=[0]*len(spans)
            for slot in e['slots']:
                a,b,c,d=slot['box']
                which=[k for k,sp in enumerate(spans) if a-1.5<=sp['bbox'][0]<=c and b-1<=sp['origin'][1]<=d+2]
                if norm(''.join(spans[k]['text'] for k in which)) != norm(slot['text']):
                    errors.append(f'{i}: {slot["name"]} not read back in its PDF box')
                for k in which:
                    matched[k]+=1
                    q=spans[k]
                    if q['bbox'][2]>c+1.5 or q['bbox'][3]>d+2 or q['size']<slot['min_pt']:
                        errors.append(f'{i}: {slot["name"]} clipped or undersized')
            if any(k!=1 for k in matched):
                errors.append(f'{i}: unbound rendered text or ambiguous slot')
            actual=[shape.image.blob for shape in s.shapes if hasattr(shape,'image')]
            f=e['fig']
            display_images=p.get_image_info(xrefs=True)
            if f:
                raw=bound(root,f['file']).read_bytes()
                if len(actual)!=1 or h(actual[0])!=f['sha256'] or h(raw)!=f['sha256']:
                    errors.append(f'{i}: editable deck embeds different evidence image')
                with Image.open(BytesIO(raw)) as im:
                    target=im.convert('RGB'); sig=(target.size,target.tobytes())
                hits=0
                for item in display_images:
                    xr=item['xref']
                    if not xr or max(abs(a-b) for a,b in zip(item['bbox'],f['box']))>=1.5:
                        continue
                    with Image.open(BytesIO(doc.extract_image(xr)['image'])) as im:
                        t=im.convert('RGB')
                        if (t.size,t.tobytes())==sig: hits+=1
                if hits!=1 or len(display_images)!=1:
                    errors.append(f'{i}: PDF does not display the approved panel image at its approved box')
                else:
                    # PDF drawing/resource lists alone pass if a shape covers a valid image.
                    # Downsample actual page pixels to make this check tolerant to raster interpolation.
                    section=p.get_pixmap(clip=fitz.Rect(f['box']),matrix=fitz.Matrix(2,2),alpha=False)
                    visible=Image.frombytes('RGB',(section.width,section.height),section.samples)
                    lo=lambda v: v.resize((48,48),Image.Resampling.BOX)
                    delta=ImageChops.difference(lo(visible),lo(target))
                    mean=sum(ImageStat.Stat(delta).mean)/3
                    large=sum(max(rgb)>55 for rgb in zip(*(channel.tobytes() for channel in delta.split())))
                    if mean>5 or large>48:
                        errors.append(f'{i}: actual PDF pixels suggest the bound figure is obscured or altered')
            elif actual or display_images:
                errors.append(f'{i}: unapproved slide image')
    return errors

def main():
    pa=argparse.ArgumentParser()
    pa.add_argument('--plan',type=Path,required=True)
    pa.add_argument('--source-root',type=Path,required=True)
    pa.add_argument('--out',type=Path,required=True)
    pa.add_argument('--soffice',default=shutil.which('soffice'))
    a=pa.parse_args()
    if not a.soffice:
        pa.error('LibreOffice not available; do not treat PPTX creation as verified rendering')
    root,out=a.source_root.resolve(),a.out.resolve()
    plan=json.loads(a.plan.read_text(encoding='utf-8'))
    out.mkdir(exist_ok=False)
    deck=out/'talk.pptx'
    specs=compose(plan,root,deck)
    pdf=rerender(deck,out,a.soffice)
    issues=audit(deck,pdf,specs,root)
    (out/'readback.json').write_text(json.dumps({'passed':not issues,'errors':issues,'slides':len(specs),'plan_sha256':h(a.plan.read_bytes()),'pptx_sha256':h(deck.read_bytes()),'pdf_sha256':h(pdf.read_bytes())},ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    if issues:
        print('\n'.join(issues)); return 2
    with fitz.open(pdf) as d:
        for i,p in enumerate(d,1):
            p.get_pixmap().save(out/f'page-{i:02d}.png')
    return 0

if __name__=='__main__':
    raise SystemExit(main())
