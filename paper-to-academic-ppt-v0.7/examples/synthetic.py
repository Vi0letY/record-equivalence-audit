"""Synthetic case; never use as organizer data. Requires reportlab and python-pptx."""
import sys, json, hashlib, subprocess
from pathlib import Path
from reportlab.pdfgen.canvas import Canvas
from reportlab.lib.colors import HexColor as C
from pptx import Presentation
from pptx.util import Pt
from pptx.oxml.ns import qn
from lxml import etree as E
from copy import deepcopy

def make(d, files, variant=False):
    d=Path(d); d.mkdir(parents=True,exist_ok=False)
    case={'case_id':'SOLAR-LAB-B' if variant else 'SOLAR-LAB-A','min_pt':16,'language':'en',
          'output_contract':{'type':'object','properties':{k:{'type':t} for k,t in [
              ('case_id','string'),('main_result','string'),('page_evidence','array'),('notes','array'),('pdf','string'),('previews','array'),
              ('status','string'),('changes','array'),('versions','object'),('fonts','array'),('uncertainty','array'),('render_report','string')]}}}
    goals={'audience':'energy engineers','duration_seconds':180,'slide_count':5}
    if not variant:case.update(goals)
    task='For energy engineers, use the supplied new-slide template. Give 5 slides in 3 min. Cite the original graph in the speaker notes. No extrapolation.'
    (d/'case.json').write_text(json.dumps(case,indent=2));(d/'task.md').write_text(task)
    source=[
        ('question','Can a film cool a tile under a lamp?',
         'Does a reflective film lower surface temperature in a controlled lamp test?',
         'Ask why a rooftop measurement cannot be inferred from a lamp test. Introduce the comparison.',
         'The question is specific to the rig.'),
        ('method','Compare surfaces under equal light',
         'Matched tiles were exposed to 800 W per square metre for 30 minutes.',
         'Direct attention to the common exposure before comparing the surfaces.',
         'A single lighting condition was tested.'),
        ('result','The coated tile ended cooler',
         'After 30 minutes, the bare tile reached 42.7 °C and the coated tile reached 36.4 °C.',
         'Point out the separate endpoints. The cooler surface is the coated tile, not the lamp housing.',
         'Endpoint readings are not ambient air temperature.'),
        ('result','The indoor comparison held on repeat',
         'The coated tile was cooler in all 4 indoor repeats.',
         'Distinguish consistency from a formal significance test before leaving the lab context.',
         'Replicates were in the same room.'),
        ('limitations','Outdoor performance remains open',
         'Outdoor cooling and long-term film durability were not evaluated.',
         'Close with the field test that would answer the original roof question. Avoid predicting energy savings.',
         'There is no outdoor data.')]
    if variant:
        source[2]=('result','The coated tile ended cooler',
         'After 30 minutes, the bare tile reached 41.8 °C and the coated tile reached 36.9 °C.',source[2][3],source[2][4])
    cnv=Canvas(str(d/'paper.pdf'),pagesize=(720,440),invariant=True)
    for i,(role,title,fact,cue,u) in enumerate(source,1):
        cnv.setFillColor(C('#143448'));cnv.setFont('Helvetica-Bold',17);cnv.drawString(36,395,'Synthetic methods note / Thermal coatings')
        cnv.setFont('Helvetica',12);cnv.drawString(36,360,fact)
        if i==3:
            cnv.setFillColor(C('#EEF2F3'));cnv.rect(36,87,300,223,stroke=0,fill=1)
            cnv.setFillColor(C('#143448'));cnv.setFont('Helvetica-Bold',12);cnv.drawString(53,280,'Surface temperature (°C)')
            for (x,name,temp,col) in [(75,'Bare',41.8 if variant else 42.7,'#445D70'),(213,'Coated',36.9 if variant else 36.4,'#007563')]:
                cnv.setFillColor(C(col));cnv.rect(x,130,74,temp*2.5,fill=1,stroke=0)
                cnv.setFont('Helvetica-Bold',16);cnv.drawCentredString(x+37,137+temp*2.5,str(temp))
                cnv.setFont('Helvetica',12);cnv.drawCentredString(x+37,111,name)
            cnv.setFillColor(C('#143448'));cnv.drawString(36,62,'Fig. A. Endpoints of the controlled lamp test.')
        cnv.setFont('Helvetica',10);cnv.drawString(36,19,'Synthetic example only / Page '+str(i))
        cnv.showPage()
    cnv.save()
    prs=Presentation()
    # Create a real customised master with a rule, a label, and a palette; no sample slides.
    master=prs.slide_master
    def el(p,t,**attrs):return E.SubElement(p,qn(t),**attrs)
    sp=el(master._element.cSld.spTree,'p:sp')
    n=el(sp,'p:nvSpPr');el(n,'p:cNvPr',id='188',name='Lab identity');el(n,'p:cNvSpPr');el(n,'p:nvPr')
    spec=el(sp,'p:spPr');x=el(spec,'a:xfrm')
    el(x,'a:off',x='0',y=str(Pt(505)));el(x,'a:ext',cx=str(Pt(720)),cy=str(Pt(35)))
    el(el(spec,'a:prstGeom',prst='rect'),'a:avLst');el(el(spec,'a:solidFill'),'a:srgbClr',val='183B47' if not variant else '27386F')
    tx=el(sp,'p:txBody');el(tx,'a:bodyPr',anchor='ctr',lIns=str(Pt(32)));el(tx,'a:lstStyle')
    p=el(tx,'a:p');el(p,'a:pPr',algn='l');r=el(p,'a:r');f=el(r,'a:rPr',sz='1100',b='1')
    el(el(f,'a:solidFill'),'a:srgbClr',val='FFFFFF');el(r,'a:t').text='THERMAL LAB      /      FIELD NOTES                                      SYNTHETIC EXAMPLE'
    for idx in (1,3):
        layout=prs.slide_layouts[idx]
        layout.name=('Harbour' if not variant else 'Ocean')+(' / Claim' if idx==1 else ' / Comparison')
        for sh in layout.placeholders:
            j=sh.placeholder_format.idx
            if j not in (0,1,2):continue
            for k,v in zip(['left','top','width','height'],[(40,50,642,112),(40,175,633 if idx==1 else 286,295),(358,175,324,295)][j]):setattr(sh,k,Pt(v))
            ls=sh._element.txBody.find(qn('a:lstStyle'))
            if ls is None:ls=el(sh._element.txBody,'a:lstStyle')
            ls.clear()
            pp=el(ls,'a:lvl1pPr',algn='l',marL='0',indent='0');el(pp,'a:buNone')
            f=el(pp,'a:defRPr',sz=('3150' if j==0 else '2400'),b=('1' if j==0 else '0'))
            el(el(f,'a:solidFill'),'a:srgbClr',val='007563' if j==0 else '183B47');el(f,'a:latin',typeface='Liberation Sans')
    if variant:
        for index in [1,1,3,1,1]:
            sl=prs.slides.add_slide(prs.slide_layouts[index])
            sl.placeholders[0].text='Research title'
            sl.placeholders[1].text='Insert evidence'
    prs.save(d/'template.pptx')
    cli=[sys.executable,'-B',str(files/'scripts/story.py')]
    args=sum((['--'+k,str(d/f)] for k,f in [('case','case.json'),('task','task.md'),('paper','paper.pdf'),('template','template.pptx')]),[])
    subprocess.run(cli+['inspect',*args,'--out',str(d/'inventory.json'),'--skeleton',str(d/'outline.json')],check=True)
    inv=json.loads((d/'inventory.json').read_text())
    ledger={'case_id':case['case_id'],'sha256':inv['sha256'],**goals,'min_pt':16,'language':'en',
            'map':{'main_result':'deck','page_evidence':'sources'},'slides':[]}
    if variant:ledger['constraint_quotes']={'duration_seconds':'3 min','audience':'For energy engineers','slide_count':'5 slides'}
    for i,(role,title,fact,cue,u) in enumerate(source,1):
        layout=inv['layouts'][3 if i==3 else 1]
        row={'id':'claim-'+str(i),'role':role,'seconds':[25,40,55,30,30][i-1],
             'title':title,'fact':fact,'cue':cue,'owner':'this_study','uncertainty':u,
             'evidence_kind':{'question':'context','method':'procedure','result':'observed','limitations':'limitation'}[role],
             'locator':{'page':i,'anchor':fact[:9],'excerpt':fact},'layout':layout['layout'],'layout_xml':layout['xml'],'title_idx':0,'body_idx':1}
        if variant:
            ledger['mode']='replace_placeholders'
            row.update(seed_id=inv['seed_pages'][i-1]['slide_id'],seed_text=inv['seed_pages'][i-1]['slots'])
        if i==3:row['figure']={'label':'Fig. A.','idx':2,'xyxy_pt':[36,130,336,353],'locator':{'page':3,'anchor':'Fig. A.','excerpt':'Fig. A. Endpoints of the controlled lamp test.'}}
        ledger['slides'].append(row)
    (d/'ledger.json').write_text(json.dumps(ledger,indent=2,ensure_ascii=False))
    return cli,args,ledger

def run(d,files,out,variant=False):
    cli,args,ledger=make(d,files,variant)
    sha=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
    ledger_path=d/'ledger.json'
    common=[*args,'--ledger',str(ledger_path),'--ledger-sha256',sha(ledger_path)]
    review=d/'example-wording-review.json'
    subprocess.run(cli+['review-request',*common,'--out',str(review)],check=True)
    card=json.loads(review.read_text())
    # Frozen decisions for this synthetic example only. This is not a generic reviewer.
    card['reviewer']='synthetic example fixture'
    title=[
        ('neutral','Frames the question without asserting any result.'),
        ('supported','The source describes the common exposure.'),
        ('supported','The reported coated endpoint is lower; no claim about the whole interval.'),
        ('supported','The source confines lower temperatures on repeat to the indoor runs.'),
        ('supported','The source states that outdoor performance was not evaluated.'),
    ]
    cue=[
        ('neutral','Prompts an audience discussion about scope; no stated finding.'),
        ('neutral','Directs attention to the method without adding a result.'),
        ('supported','Refers to reported surfaces, not temperatures of the apparatus.'),
        ('neutral','An instruction about framing the comparison, not a significance claim.'),
        ('neutral','A question for further work, not a claim about savings.'),
    ]
    for i,rr in enumerate(card['rows']):
        for key,labels in [('title',title),('cue',cue)]:
            verdict,rationale=labels[i]
            rr['decisions'][key]=dict(verdict=verdict,rationale=rationale,
                                      locators=[ledger['slides'][i]['locator']] if verdict=='supported' else [])
    review.write_text(json.dumps(card,ensure_ascii=False,indent=2),encoding='utf-8')
    return subprocess.run(cli+['build',*common,'--out',str(out),'--review',str(review),'--review-sha256',sha(review)]).returncode

if __name__=='__main__':
    sys.exit(run(Path(sys.argv[1]),Path(sys.argv[2]),Path(sys.argv[3])))
