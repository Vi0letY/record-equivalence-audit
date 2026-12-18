#!/usr/bin/env python3
"""Replay a declared mean-contrast plan; never guess study design or erase rows."""
import argparse,csv,hashlib,itertools,json,math,re,sqlite3,statistics,sys
from collections import Counter,defaultdict
from pathlib import Path
from decimal import Decimal, InvalidOperation, localcontext
from fractions import Fraction as Q
import scipy
from html import escape
from scipy import stats
def sha(p): return hashlib.sha256(p.read_bytes()).hexdigest()
def finite(v):
    try:
        a=float(v)
        if math.isfinite(a): return a
    except (TypeError,ValueError): pass
    raise ValueError("not a finite number")
def exact(value, places=None):
    """Original decimal tokens stay exact. Direct floats mean their round-trip text only."""
    if isinstance(value,Q): return value
    if isinstance(value,bool): raise ValueError('boolean is not a number')
    try:
        token=str(value).strip()
        if len(token)>256 or not re.fullmatch(r'[+-]?(?:[0-9]+(?:[.][0-9]*)?|[.][0-9]+)(?:[eE][+-]?[0-9]+)?', token):
            raise ValueError('invalid decimal')
        d=Decimal(token)
        if not d.is_finite() or abs(d.as_tuple().exponent)>160 or d.adjusted()>120:
            raise ValueError('unsupported decimal magnitude')
        val=Q(d)
    except InvalidOperation as exc: raise ValueError('invalid decimal') from exc
    if isinstance(value,float) and places is not None:
        # Accept a grid point only if exactly one rounds back to this stored REAL.
        # Nearest centre and adjacent candidates suffice by monotone IEEE rounding.
        scale=10**places
        i=round(Q.from_float(value)*scale)
        if float(Q(i,scale))!=value or any(float(Q(i+j,scale))==value for j in (-1,1)):
            raise ValueError('SQLite REAL has no unique declared grid preimage')
        return Q(i,scale)
    return val

def decimal_text(q):
    """Lossless for a finite decimal difference; not used to round for inference."""
    with localcontext() as ctx:
        ctx.prec=360
        return format(Decimal(q.numerator)/Decimal(q.denominator),'f')

def save(p,o):
    def numeric(v):
        if isinstance(v,Q): return finite(v)
        raise TypeError('unsupported JSON object')
    p.write_text(json.dumps(o,ensure_ascii=False,indent=2,allow_nan=False,default=numeric)+"\n",encoding='utf8')
def read(data, plan):
    if plan['source_type']=='csv':
        with data.open(encoding='utf-8-sig',newline='') as f:
            r=csv.reader(f); cols=next(r)
            if len(set(cols))!=len(cols):raise ValueError('duplicate input header')
            records=[]
            for idx,row in enumerate(r,2):
                if len(row)!=len(cols): raise ValueError(f'invalid CSV width at record {idx}')
                records.append(dict(zip(cols,row)))
            return cols,records
    if plan['source_type']!='sqlite': raise ValueError('source_type requires csv or sqlite')
    name=plan['table']
    if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*',name): raise ValueError('use named SQLite table, no custom query')
    if any(Path(str(data.resolve())+suffix).exists() for suffix in ("-wal", "-journal")):
        raise ValueError('use a frozen standalone SQLite snapshot without a side journal')
    with sqlite3.connect(data.resolve().as_uri()+"?mode=ro&immutable=1",uri=True) as c:
        if not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(name,)).fetchone():
            raise ValueError('requested table does not exist')
        cols=[x[0] for x in c.execute(f'SELECT * FROM "{name}" LIMIT 0').description]
        keys=plan['record_key']
        if not set(keys)<=set(cols):raise ValueError('record_key not found')
        # A WITHOUT ROWID table also works. Equal *entire* rows are interchangeable.
        sort_cols=keys+[k for k in cols if k not in keys]
        quoted=['"'+k.replace('"','""')+'"' for k in sort_cols]
        order=', '.join(f'typeof({k}), {k} COLLATE BINARY' for k in quoted)
        cur=c.execute(f'SELECT * FROM "{name}" ORDER BY {order}')
        return cols,[dict(zip(cols,row)) for row in cur]
def quant(v,n):
    a=sorted(v); h=(len(a)-1)*Q(n); lo=math.floor(h); hi=math.ceil(h)
    return a[lo]+(a[hi]-a[lo])*(h-lo)
def describe(v):
    if not v: return {'n':0}
    return dict(n=len(v),mean=statistics.mean(v),sd=statistics.stdev(v) if len(v)>1 else None,
                median=statistics.median(v),p25=quant(v,.25),p75=quant(v,.75),min=min(v),max=max(v))
def compare(x,y,paired,confidence):
    """Keep raw differences and centring rational; use SciPy for distribution tails."""
    if paired and len(x)!=len(y):
        return {'status':'not_estimable','reason':'unmatched_pairs'}
    if min(len(x),len(y))<3:
        return {'status':'not_estimable','reason':'fewer_than_three_usable_observations'}
    x=list(map(exact,x)); y=list(map(exact,y))
    if paired:
        d=[a-b for a,b in zip(x,y)]
        effect=statistics.mean(d); df=len(d)-1
        variance=statistics.variance(d); se2=variance/len(d)
        label='paired_mean_difference'; standardized='Cohen_dz_uncorrected'
    else:
        effect=statistics.mean(x)-statistics.mean(y)
        v1=statistics.variance(x); v2=statistics.variance(y)
        a=v1/len(x); b=v2/len(y); se2=a+b
        if se2: df=float(se2**2/(a*a/(len(x)-1)+b*b/(len(y)-1)))
        variance=((len(x)-1)*v1+(len(y)-1)*v2)/(len(x)+len(y)-2)
        label='Welch_mean_difference'; standardized='Cohen_d_pooled_descriptive_uncorrected'
    base=dict(method=label,raw_difference=float(effect),exact_difference_ratio=str(effect),
              se_squared_ratio=str(se2))
    if not se2:
        return dict(base,status='not_estimable',reason='zero_standard_error')
    # Use Decimal sqrt only on the positive exact rational. Never classify small
    # but genuine dispersion as zero via an epsilon or a rounded subtraction.
    with localcontext() as ctx:
        ctx.prec=60
        def dec(q): return Decimal(q.numerator)/Decimal(q.denominator)
        spread=dec(se2).sqrt()
        se=float(spread); t=float(dec(effect)/spread)
        raw=float(dec(effect)/dec(variance).sqrt())
        if not all(map(math.isfinite,(se,t,raw))) or not se or (effect and not t):
            return dict(base,status='not_estimable',reason='outside_numeric_range')
        p=2*float(stats.t.sf(abs(t),df))
        cut=float(stats.t.isf((1-confidence)/2,df))
        if not (0<p<=1 and math.isfinite(cut)):
            return dict(base,status='not_estimable',reason='outside_distribution_range',standard_error=se)
        half=Decimal(str(cut))*spread
        low,high=dec(effect)-half,dec(effect)+half
        interval={}
        if float(low)==float(high):
            # The float endpoints would falsely imply zero uncertainty.
            ctx.prec=360
            low,high=dec(effect)-half,dec(effect)+half
            interval=dict(ci_low_text=str(low),ci_high_text=str(high),
                          interval_note='Binary64 endpoints coincide; use text endpoints or centre + margin, not a zero-width interval.')
        return dict(base,status='ok',standard_error=se,statistic=t,df=df,p=p,
                    ci_low=float(low),ci_high=float(high),margin=float(half),confidence=confidence,
                    interval_scope='pointwise_not_multiplicity_adjusted',standardized_effect=raw,
                    standardized_method=standardized,**interval)

def welch_omnibus(groups):
    if len(groups)<3:return {'status':'not_estimable','reason':'at_least_three_declared_groups'}
    groups=[list(map(exact,x)) for x in groups]
    if any(len(x)<3 or statistics.variance(x)<=0 for x in groups):
        return {'status':'not_estimable','reason':'group_n_lt_3_or_zero_variance'}
    k=len(groups)
    means=[statistics.mean(x) for x in groups]
    weights=[len(x)/statistics.variance(x) for x in groups]
    w=sum(weights); center=sum(a*b for a,b in zip(weights,means))/w
    adjust=sum((1-a/w)**2/(len(x)-1) for a,x in zip(weights,groups))
    f=float((sum(a*(b-center)**2 for a,b in zip(weights,means))/(k-1))/(1+2*(k-2)*adjust/(k*k-1)))
    df2=float((k*k-1)/(3*adjust))
    p=float(stats.f.sf(f,k-1,df2))
    if not 0<p<=1:return {'status':'not_estimable','reason':'outside_distribution_range'}
    return {'status':'ok','method':'Welch_oneway_ANOVA','statistic':f,'df1':k-1,'df2':df2,'p':p}

def plot_svg(data, unit, output):
    vals=[v for a in data.values() for v in a]
    if not vals:return False
    lo=min(vals); hi=max(vals); span=hi-lo if hi>lo else Q(1)
    height=90+len(data)*57
    def xx(v):return 180+float((v-lo)/span)*500
    el=[f'<svg xmlns="http://www.w3.org/2000/svg" width="760" height="{height}" viewBox="0 0 760 {height}">','<rect width="100%" height="100%" fill="white"/>','<g fill="#172637" font-family="sans-serif" font-size="14">']
    for idx,(g,a) in enumerate(data.items()):
        y=42+57*idx
        el.append(f'<text x="18" y="{y+5}">{escape(g[:32])} (n={len(a)})</text>')
        if not a: continue
        q1=xx(quant(a,.25));q3=xx(quant(a,.75));mid=xx(statistics.median(a))
        el.extend([f'<line x1="{xx(min(a)):.4f}" x2="{xx(max(a)):.4f}" y1="{y}" y2="{y}" stroke="#64748b"/>',
                   f'<rect x="{q1:.4f}" y="{y-11}" width="{max(0.8,q3-q1):.4f}" height="22" fill="#b8dbec" stroke="#245973"/>',
                   f'<line x1="{mid:.4f}" x2="{mid:.4f}" y1="{y-12}" y2="{y+12}" stroke="#113c53" stroke-width="2"/>'])
    y=height-58
    labels=[f'{float(lo+i*span/5):.5g}' for i in range(6)]
    offset=len(set(labels))!=6
    if offset:
        labels=[f'{float(i*span/5):.5g}' for i in range(6)]
        if len(set(labels))!=6 or len(decimal_text(lo))>36:return False
    for i in range(6):
        x=180+i*100;v=labels[i]
        el.extend([f'<line x1="{x}" x2="{x}" y1="{y}" y2="{y+6}" stroke="#586778"/>',
                   f'<text x="{x}" y="{y+25}" text-anchor="middle">{v}</text>'])
    if offset:
        el.append(f'<text x="430" y="16" text-anchor="middle">Axis offset: add {decimal_text(lo)} {escape(unit)} to ticks</text>')
    el.append(f'<text x="430" y="{height-9}" text-anchor="middle">Measurement ({escape(unit)}) · min / Q1 / median / Q3 / max</text></g></svg>')
    output.write_text(''.join(el),encoding='utf8')
    return True
def summarize(out,r):
    m=r['main_result']; q=r['quality']
    lines=['# Statistical readback',f"- Status: {r['status']}",f"- Unit: {m['unit']}",f"- Rows: {q['total_records']}; {json.dumps(q['record_status_counts'],ensure_ascii=False)}", '']
    o=m.get('omnibus')
    if o:
        if o['status']=='ok':lines.append(f"- {o['method']}: F({o['df1']}, {o['df2']:.6g})={o['statistic']:.6g}, p={o['p']:.6g}")
        else:lines.append(f"- Omnibus not estimable: {o['reason']}")
    for c in m['contrasts']:
        desc=f"{c['group_a']} − {c['group_b']} (n={c['n_a']}/{c['n_b']})"
        if c['status']=='ok':
            extra=f", Holm p={c['holm_p']:.6g}" if 'holm_p'in c else ''
            ci=f"[{c['ci_low']:.6g}, {c['ci_high']:.6g}]"
            if f"{c['ci_low']:.6g}"==f"{c['ci_high']:.6g}":
                ci=f"centre {c['exact_difference_ratio']} ± {c['margin']:.6g}"
            lines.append(f"- {desc}: mean difference={c['raw_difference']:.6g} {c['unit']}; {100*c['confidence']:.6g}% pointwise CI {ci}, {c['method']} p={c['p']:.6g}{extra}.")
        else:
            point=f", observed mean difference={c['raw_difference']:.6g} {c['unit']}" if 'raw_difference' in c else ''
            lines.append(f"- {desc}: not estimable ({c['reason']}){point}.")
    lines+=['','## Limits']+[f'- {x}' for x in r['uncertainty']]
    (out/'report.md').write_text('\n'.join(lines)+'\n',encoding='utf8')
def execute(plan_p,data,case_id,out):
    p=json.loads(plan_p.read_text(encoding='utf-8-sig'),parse_float=Decimal)
    required=('design','value','group','unit','record_key','groups','missing_numeric','duplicate_policy','source_type')
    if any(k not in p for k in required):raise ValueError('explicit contract required for '+','.join(k for k in required if k not in p))
    if p['design'] not in ('independent','paired'): raise ValueError('design must be explicit: independent or paired')
    unit=p['unit']
    if not isinstance(unit,str) or not unit.strip():raise ValueError('explicit unit required; use dimensionless if appropriate')
    gs=p['groups']
    if not isinstance(gs,list) or any(not isinstance(g,str) or not g for g in gs) or len(gs)!=len(set(gs)) or not 2<=len(gs)<=10:raise ValueError('groups require 2 to 10 unique labels')
    if p['design']=='paired' and (len(gs)!=2 or not p.get('pair_key')):raise ValueError('paired requires exactly two groups and explicit pair_key')
    if p.get('omnibus') not in (None,'welch_anova') or (p.get('omnibus') and p['design']!='independent'):raise ValueError('unsupported omnibus design')
    if p['duplicate_policy'] not in ('reject','drop_exact'):raise ValueError('duplicate_policy must be explicit')
    if p['design']=='independent' and p.get('pair_key'): raise ValueError('pair_key conflicts with independent design')
    keys=p['record_key']
    if not isinstance(keys,list) or not keys or not all(isinstance(k,str) for k in keys):raise ValueError('explicit record_key columns required')
    if not isinstance(p['missing_numeric'],list):raise ValueError('missing_numeric must be a list')
    if p.get('diagnostics','none') not in ('none','shapiro'):
        raise ValueError('diagnostics must be none or shapiro')
    tests=p.get('contrasts',list(map(list,itertools.combinations(gs,2))))
    if not isinstance(tests,list) or any(not isinstance(t,list) or len(t)!=2 or not all(isinstance(g,str) and g in gs for g in t) or t[0]==t[1] for t in tests):
        raise ValueError('contrasts must specify ordered pairs of declared groups')
    if len({frozenset(t) for t in tests})!=len(tests):
        raise ValueError('duplicate contrast')
    if not tests and not p.get('omnibus'):
        raise ValueError('specify at least one comparison or the omnibus test')
    if p['design']=='paired' and tests!=[gs]:
        raise ValueError('paired contrast must follow declared group order')
    places=p.get('real_places')
    if places is not None and (type(places)!=int or not 0<=places<=24 or p['source_type']!='sqlite'):
        raise ValueError('real_places must be integer 0..24 for SQLite')
    sentinel={exact(x) for x in p['missing_numeric']}; missing_text={str(x).strip() for x in p.get('missing_text',[])}
    confidence=finite(p.get('confidence',0.95))
    if not 0.5<confidence<1:raise ValueError('unsupported confidence')
    cols,rs=read(data,p); col=p['value']; grp=p['group']; pair=p.get('pair_key'); needed={col,grp,*keys}|({pair} if pair else set())
    if not needed<=set(cols): raise ValueError('columns absent: '+','.join(sorted(needed-set(cols))))
    records=defaultdict(list); ledger=[]; errors=Counter(); rows=defaultdict(list); pairs=defaultdict(dict)
    def label(v):return '' if v is None else str(v).strip()
    def storage(v):
        return {int:'integer',float:'real',str:'text',bytes:'blob',type(None):'null'}[type(v)]
    def typed_identifier(v):
        kind=storage(v)
        value=v if kind not in ('blob','real') else (v.hex() if kind=='blob' or not math.isfinite(v) else v)
        rec={'storage_class':kind,'raw':value}
        if kind=='real':rec['stored_hex']=v.hex()
        return rec
    mixed_identifiers={}
    if p['source_type']=='sqlite':
        identity_columns=list(dict.fromkeys(keys+([pair] if pair else [])))
        class_counts={k:Counter() for k in identity_columns}
        for r in rs:
            if label(r[grp]) in gs:
                for k in identity_columns:
                    if label(r[k]):
                        class_counts[k][storage(r[k])]+=1
        mixed_identifiers={k:dict(sorted(counts.items())) for k,counts in class_counts.items() if len(counts)>1}
    for idx,r in enumerate(rs,1): records[tuple(label(r[k]) for k in keys)].append((idx,r))
    for key,group in records.items():
        conflict=len(group)>1 and any(row!=group[0][1] for _,row in group[1:])
        for j,(idx,r) in enumerate(group):
            g=label(r[grp]); v=r[col]; labelv=label(v); pair_value=label(r[pair]) if pair else None; state='included'; z=None
            if mixed_identifiers and g in gs:state='unresolved_identifier_storage'
            elif not all(key):state='unresolved_record_key'
            elif conflict or (len(group)>1 and p['duplicate_policy']=='reject'):state='unresolved_duplicate'
            elif j>0:state='exact_duplicate_removed'
            elif g not in gs:state='outside_declared_group'
            elif v is None or labelv=='' or labelv in missing_text:state='missing_value'
            else:
                try:
                    if isinstance(v,float) and pair and places is None:
                        state='unresolved_paired_real_precision'
                    else:
                        z=exact(v,places)
                        if z in sentinel:state='missing_value';z=None
                except ValueError:
                    state='unresolved_real_precision' if isinstance(v,float) else 'unresolved_invalid_number'
            q=dict(input_record=idx,record_key=list(key),group=g,pair=pair_value,raw=v,numeric=z,status=state,outlier_flag=False)
            if mixed_identifiers and g in gs:
                q['identifier_storage']={k:typed_identifier(r[k]) for k in mixed_identifiers}
            if isinstance(v,float):
                q['stored_hex']=v.hex()
                if not math.isfinite(v):q['raw']=v.hex()
            if z is not None:q['decimal_value']=decimal_text(z)
            ledger.append(q)
            if state=='included':
                rows[g].append(q)
                if pair:
                    if not pair_value or g in pairs[pair_value]: errors['unresolved_pair_identity']+=1
                    else:pairs[pair_value][g]=q
            else:errors[state]+=1
    if pair:
        for pair_members in pairs.values():
            if set(pair_members)!=set(gs):
                for row in pair_members.values():row['status']='incomplete_pair';errors['incomplete_pair']+=1
    for g,group in rows.items():
        used=[r for r in group if r['status']=='included']; vals=[r['numeric'] for r in used]
        if len(vals)>=4 and p.get('outlier_rule')=='tukey_flag_only':
            l=quant(vals,.25); h=quant(vals,.75)
            width=Q(3,2)*(h-l)
            for q in used:q['outlier_flag']=not l-width<=q['numeric']<=h+width
    data_by_group={g:[r['numeric'] for r in rows[g] if r['status']=='included'] for g in gs}
    order=data_by_group
    if pair:
        complete=[d for _,d in sorted(pairs.items()) if set(d)==set(gs)]
        order={g:[d[g]['numeric'] for d in complete] for g in gs}
    blocked=any(n for k,n in errors.items() if k.startswith('unresolved_'))
    blocked_reason='unresolved_identifier_storage' if mixed_identifiers else 'unresolved_records'
    def diagnostics(v):
        if mixed_identifiers:return {'status':'not_run','reason':blocked_reason}
        if len(v)<3 or len(v)>5000 or min(v)==max(v):return {'status':'unavailable','reason':'sample size or constant sample'}
        if blocked or p.get('diagnostics','none')!='shapiro':
            return {'status':'not_run','reason':'unresolved_records' if blocked else 'not_requested'}
        low=min(v); rng=max(v)-low
        check=stats.shapiro([float((z-low)/rng) for z in v])
        return {'status':'diagnostic_only','n':len(v),'shapiro_W':float(check.statistic),'shapiro_p':float(check.pvalue)}
    ds={'paired_differences':diagnostics([a-b for a,b in zip(order[gs[0]],order[gs[1]])])} if pair else {g:diagnostics(order[g]) for g in gs}
    comp=[]
    for a,b in tests:
        x,y=order[a],order[b]; result={'status':'not_estimable','reason':blocked_reason} if blocked else compare(x,y,bool(pair),confidence)
        comp.append(dict(group_a=a,group_b=b,n_a=len(x),n_b=len(y),unit=unit,**result))
    if len(comp)>1 and all(r['status']=='ok' for r in comp):
        prev=0
        for i,r in enumerate(sorted(comp,key=lambda x:x['p'])):
            prev=max(prev,min(1.0,(len(comp)-i)*r['p']));r['holm_p']=prev
    uncertainty=['Associational estimates; no causal or practical claim is inferred.','Independence/pairing is supplied by the work order, not inferred from sample values.','Pointwise intervals are not simultaneous confidence intervals.']
    if p.get('diagnostics')=='shapiro':uncertainty.append('Shapiro-Wilk is diagnostic only, not an automatic method selector.')
    if any(isinstance(row[col],float) for row in rs):
        uncertainty.append('SQLite REAL snapshot: original measurement text cannot be recovered; numeric treatment uses '+
            ('a unique declared decimal grid.' if places is not None else 'round-trip decimal text only for independent groups. Paired REAL requires a declared decimal grid.'))
    if blocked:uncertainty.append('Unresolved rows block inference, not the preserved row audit.')
    if mixed_identifiers:
        uncertainty.append('SQLite observation or pairing identifiers use mixed storage classes in the declared cohort. No coercion, pairing, inference or chart was performed. Resolve identifier semantics against the data dictionary; the row audit preserves the original storage evidence.')
    if any(r['status']!='ok' for r in comp):uncertainty.append('One or more contrasts are not estimable under the declared plan.')
    if pair and errors['incomplete_pair']:uncertainty.append('Inference uses complete pairs; incomplete pairs remain in the row audit.')
    omnibus=None
    if p.get('omnibus'):
        omnibus={'status':'not_estimable','reason':blocked_reason} if blocked else welch_omnibus(list(order.values()))
        if omnibus['status']!='ok':uncertainty.append('Requested omnibus is not estimable under the declared plan.')
    cleaned=sorted(ledger,key=lambda r:r['input_record'])
    save(out/'records.json',cleaned)
    result=dict(case_id=case_id,status='partial' if blocked or any(r['status']!='ok' for r in comp) or (omnibus and omnibus['status']!='ok') else 'ok',
                main_result=dict(unit=unit,descriptives={g:({'status':'withheld','reason':blocked_reason} if mixed_identifiers else describe(v)) for g,v in data_by_group.items()},contrasts=comp,distribution_diagnostics=ds,omnibus=omnibus),
                quality=dict(total_records=len(rs),record_status_counts=dict(Counter(r['status'] for r in cleaned)),issue_counts=dict(errors),
                             outliers_retained=sum(r['outlier_flag'] for r in cleaned)),
                sources=[dict(file=data.name,sha256=sha(data)),dict(file=plan_p.name,sha256=sha(plan_p))],
                uncertainty=uncertainty,artifacts={'row_audit':'records.json'},change_log=['Original file unchanged. Records retained in audit; exclusions are explicit.'],
                environment={'python':sys.version.split()[0],'scipy':scipy.__version__})
    result['artifacts']['report']='report.md'
    result['quality']['audit_order']='CSV record order' if p['source_type']=='csv' else 'SQLite: declared key, then remaining columns; storage class, then BINARY value'
    result['quality']['diagnostics']=p.get('diagnostics','none')
    result['quality']['calculation']='Rational centring and sample variance on decimal inputs; distribution functions and reported numbers approximate.'
    if mixed_identifiers:
        result['quality']['identifier_storage_conflicts']=mixed_identifiers
    if pair and not blocked:
        links=[dict(pair=d[gs[0]]['pair'],first_record=d[gs[0]]['input_record'],second_record=d[gs[1]]['input_record'],
                    difference=decimal_text(d[gs[0]]['numeric']-d[gs[1]]['numeric'])) for d in complete]
        save(out/'pairs.json',links)
        result['artifacts']['pair_differences']='pairs.json'
    if p.get('plot')=='group_box_range' and not mixed_identifiers:
        if plot_svg(data_by_group,unit,out/'groups.svg'):
            result['artifacts']['group_plot']='groups.svg'
            result['quality']['group_plot_scope']='same included observations as the descriptives; min/max whiskers'
        else:
            result['status']='partial'
            uncertainty.append('No usable rows or axis labels cannot fit; no plot generated.')
    summarize(out,result)
    save(out/'result.json',result)
def main():
    ap=argparse.ArgumentParser();ap.add_argument('--plan',type=Path,required=True);ap.add_argument('--data',type=Path,required=True)
    ap.add_argument('--case-id',required=True);ap.add_argument('--out',type=Path,required=True);a=ap.parse_args()
    a.out.mkdir(parents=True)
    try:execute(a.plan,a.data,a.case_id,a.out)
    except (ValueError,KeyError,TypeError,ArithmeticError,sqlite3.Error,csv.Error,OSError,StopIteration) as e:
        save(a.out/'result.json',dict(case_id=a.case_id,status='partial',reason=str(e),uncertainty=['No analysis performed with unresolved inputs.']))
        return 2
    return 0
if __name__=='__main__':raise SystemExit(main())
