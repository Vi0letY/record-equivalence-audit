"""Map already-accepted paper evidence to presentation roles, without paraphrasing."""
from __future__ import annotations
import argparse,json,re,subprocess
from io import BytesIO
import pymupdf as fitz
from pathlib import Path
from PIL import Image,ImageFont
from render_talk import bound,h

SECTIONS={"question":"RESEARCH QUESTION","method":"STUDY DESIGN","result":"OBSERVED RESULT","limitations":"WHAT THIS DOES NOT SHOW"}

def cols(s,font,width):
    # Preserve every non-space character, including math signs, units and punctuation.
    rows=[]
    for original in s.splitlines():
        words=re.findall(r'[\u3000-\u9fff]|[^\u3000-\u9fff\s]+|\s+',original)
        line=''
        for w in words:
            if w.isspace(): line += ' ' if line and not line.endswith(' ') else ''; continue
            if line and font.getlength((line+w).rstrip())>width:
                rows.append(line.rstrip());line=w
            else:
                line+=w
        rows.append(line.rstrip())
    return '\n'.join(rows)

def build(data,binding,pdf,root,fontpath,timing,narration=None):
    slides=data.get('slides')
    fp=h(pdf.read_bytes())
    if not isinstance(slides,list) or not slides or data.get('source_sha256')!=fp:
        raise ValueError('Exact original paper PDF is not bound to this map')
    if data.get('status') not in ('ready','pass','accepted','passed','verified','checks_passed'):
        raise ValueError('Upstream review did not accept the evidence map')
    if len(timing)!=len(slides) or any(type(s) is not int or s<1 for s in timing):
        raise ValueError('Explicit elapsed seconds missing for at least one page')
    if narration is not None and (narration.get('source_sha256')!=fp or
                                  list(narration.get('pages',{}))!=[str(i) for i in range(1,len(slides)+1)]):
        raise ValueError('Reviewed narrator script refers to the wrong paper or pages')
    fonts={sz:ImageFont.truetype(fontpath, sz*2) for sz in (12,18,25,34)}
    def wrap(s,sz,wi,maxrows):
        if not isinstance(s,str) or not s.strip():
            raise ValueError('Missing approved text')
        rendered=cols(s.strip(),fonts[sz],wi*72*2-9)
        if sum(1 for x in rendered.splitlines() if x)>maxrows:
            raise ValueError(f'{sz} pt text does not fit {maxrows} rows; hand review needed: {s[:55]}')
        return rendered
    result=[]
    for i,(s,seconds) in enumerate(zip(slides,timing),1):
        if s.get('page')!=i or s.get('role') not in SECTIONS:
            raise ValueError('Slides must be explicitly ordered and assigned a supported role')
        e={q['id']:q for q in s['evidence']}
        if len(e)!=len(s['evidence']) or any(q['pdf_sha256']!=fp for q in e.values()):
            raise ValueError('Evidence references a different document or has ambiguous IDs')
        raw=s['claims']
        if not raw:
            raise ValueError('Evidence-bearing slide is missing a claim')
        ids=[]
        for v in raw:
            if not v['evidence_ids'] or not all(x in e for x in v['evidence_ids']):
                raise ValueError('Claim missing its accepted evidence IDs')
            ids.extend(v['evidence_ids'])
        pages=sorted({e[x]['pdf_page'] for x in ids})
        f=s.get('figure')
        box=5.25 if f else 11.85
        source='Original paper  /  '+', '.join('p. '+str(p) for p in pages)
        if f: source += '  /  '+f['panel']
        context='\n'.join(x['text'] for x in raw[1:]) if len(raw)>1 else 'Evidence details in speaker notes.'
        lead=raw[0]['text']
        if s['role']=='result' and s.get('result') is not None:
            # Keep each measured condition and its count on one natural clause when it fits.
            lead=re.sub(r'(:) (?=[^:;]+: [0-9])', r'\1\n', lead,count=1)
            lead=re.sub(r'(;) (?=[^:;]+: [0-9])', r'\1\n', lead)
        page={'section':f'{i:02}  /  {SECTIONS[s["role"]]}','title':wrap(s['title'],34,11.85,1),
              'key_point':wrap(lead,25,box,3),'context':wrap(context,18,box,5),
              'source':wrap(source,12,10.95,1),'seconds':seconds,
              'notes':s['speaker_notes']+'\n\n'+'\n'.join(f'[{x}] p. {e[x]["pdf_page"]} · {e[x]["anchor"]} · {e[x]["excerpt"]}' for x in dict.fromkeys(ids))}
        if narration is not None:
            speech=narration['pages'][str(i)]
            if not isinstance(speech,str) or not speech.strip():
                raise ValueError('Reviewed narration must have actual spoken text on each slide')
            page['notes']=speech.strip()+'\n\n--- Paper evidence for the presenter (not read aloud) ---\n'+page['notes']
        if f:
            if not binding or any(binding[k]!=f[k] for k in ('panel','pdf_page','asset_key')) or binding['pdf_sha256']!=fp:
                raise ValueError('Media evidence binding does not match the reviewed paper and panel')
            media=bound(root,binding['file']).read_bytes()
            if h(media)!=binding['sha256']:
                raise ValueError('Approved panel media was replaced')
            with fitz.open(pdf) as source_pdf:
                p=source_pdf[binding['pdf_page']-1]
                rect=fitz.Rect(binding['crop_box_pt'])
                captions=p.search_for(f['caption_anchor'])
                # This reviewed crop convention requires one nearby caption below the plot.
                if len(captions)!=1 or rect.is_empty or not p.rect.contains(rect) or not 0<=captions[0].y0-rect.y1<=35:
                    raise ValueError('Crop box does not end immediately above the reviewed caption')
                dpi=binding['raster_dpi']
                if type(dpi) is not int or not 72<=dpi<=300:
                    raise ValueError('Source proof raster DPI is unsupported')
                reraster=p.get_pixmap(clip=rect,dpi=dpi,alpha=False,colorspace=fitz.csRGB)
            with Image.open(BytesIO(media)) as source_img:
                if source_img.mode!='RGB' or source_img.size!=(reraster.width,reraster.height) or source_img.tobytes()!=reraster.samples:
                    raise ValueError('Approved figure media does not pixel-match the exact paper crop')
            page['figure']={'file':binding['file'],'sha256':binding['sha256'],
                            'caption':wrap(f['panel']+' · Original paper, p. '+str(f['pdf_page']),12,6.2,1)}
        result.append(page)
    return {'duration_seconds':sum(timing),'source_sha256':fp,'slides':result}

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('--map',type=Path,required=True)
    ap.add_argument('--paper',type=Path,required=True)
    ap.add_argument('--binding',type=Path)
    ap.add_argument('--narration',type=Path)
    ap.add_argument('--source-root',type=Path,required=True)
    ap.add_argument('--font-file')
    ap.add_argument('--seconds',type=int,nargs='+',required=True)
    ap.add_argument('--plan',type=Path,required=True)
    x=ap.parse_args()
    fp=x.font_file or subprocess.check_output(['fc-match','-f','%{file}','Noto Sans CJK SC'],text=True).strip()
    parse=lambda p: json.loads(p.read_text(encoding='utf-8'))
    plan=build(parse(x.map),parse(x.binding) if x.binding else None,x.paper,x.source_root.resolve(),fp,x.seconds,parse(x.narration) if x.narration else None)
    with x.plan.open('x',encoding='utf-8') as f:
        json.dump(plan,f,ensure_ascii=False,indent=2);f.write('\n')

if __name__=='__main__':
    main()
