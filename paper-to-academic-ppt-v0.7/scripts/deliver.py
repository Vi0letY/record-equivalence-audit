"""One scoped run: recheck the paper, prepare the approved talk, read actual deliverables."""
from __future__ import annotations
import argparse,json,subprocess,sys,shutil
from pathlib import Path
from render_talk import h

def main():
    p=argparse.ArgumentParser(description=__doc__)
    for label in ('paper','cards','draft','source-root','out'):
        p.add_argument('--'+label,type=Path,required=True)
    p.add_argument('--cards-sha256',required=True)
    p.add_argument('--binding',type=Path)
    p.add_argument('--binding-sha256')
    p.add_argument('--narration',type=Path)
    p.add_argument('--narration-sha256')
    p.add_argument('--font-file')
    p.add_argument('--soffice',default=shutil.which('soffice'))
    p.add_argument('--seconds',nargs='+',type=int,required=True)
    a=p.parse_args()
    if not a.soffice:
        p.error('LibreOffice not available; not starting a purported complete delivery')
    if h(a.cards.read_bytes())!=a.cards_sha256:
        p.error('Evidence cards differ from the separately reviewed, frozen copy')
    if bool(a.binding)!=bool(a.binding_sha256) or a.binding and h(a.binding.read_bytes())!=a.binding_sha256:
        p.error('Figure binding differs from its separately reviewed, frozen copy')
    if bool(a.narration)!=bool(a.narration_sha256) or a.narration and h(a.narration.read_bytes())!=a.narration_sha256:
        p.error('Speaker script differs from the manually reviewed copy')
    a.out.mkdir(exist_ok=False)
    base=Path(__file__).resolve().parent
    mp=a.out/'evidence-map.json'
    layout=a.out/'applied-plan.json'
    steps=[
        ('paper_claims.py',['--pdf',a.paper,'--cards',a.cards,'--plan',a.draft,'--report',mp]),
        ('plan_from_map.py',['--map',mp,'--paper',a.paper,'--source-root',a.source_root,'--seconds',*a.seconds,'--plan',layout]
                         +(['--font-file',a.font_file] if a.font_file else [])
                         +(['--binding',a.binding] if a.binding else [])
                         +(['--narration',a.narration] if a.narration else [])),
        ('render_talk.py',['--plan',layout,'--source-root',a.source_root,'--out',a.out/'slides','--soffice',a.soffice]),
    ]
    results={}
    try:
        for name,arguments in steps:
            r=subprocess.run([sys.executable,'-B',str(base/name),*map(str,arguments)],timeout=160)
            results[name]=r.returncode
            if r.returncode:
                break
    except subprocess.TimeoutExpired as e:
        results[name]='timeout'
    passed=len(results)==len(steps) and all(v==0 for v in results.values())
    (a.out/'result.json').write_text(json.dumps({'passed':passed,'steps':results,'source_sha256':h(a.paper.read_bytes()),'reviewed_cards_sha256':a.cards_sha256,
                      'reviewed_binding_sha256':a.binding_sha256,'reviewed_narration_sha256':a.narration_sha256,'seconds':sum(a.seconds)},indent=2)+'\n',encoding='utf-8')
    return 0 if passed else 2
if __name__=='__main__':
    raise SystemExit(main())
