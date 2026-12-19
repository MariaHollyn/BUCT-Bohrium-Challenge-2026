"""Work-order driven aggregate transcription repair; no imputation."""
from collections import Counter,defaultdict
from decimal import localcontext,Inexact
import unicodedata
from ledger import begin,number,require,write,table

def norm(v):return unicodedata.normalize('NFKC',str(v) if v is not None else '').strip().replace('−','-').replace('μ','µ')

def run(plan,cols,rows,out):
    keys=plan['keys']; metric,value,unit=(plan[k] for k in ('metric','value','unit'))
    if not keys or metric not in keys or set(keys)&{value,unit} or len({metric,value,unit})!=3:raise ValueError('need distinct roles and an aggregate key including metric')
    require(cols,keys+[metric,value,unit]); rules=plan['rules']; log=[];groups=defaultdict(list)
    for row in rows:
        original={k:row[k] for k in cols};item=original.copy(); no=row['record_no']
        event={'record_no':no,'before':original,'flags':[],'decision':'review'};log.append(event)
        for k in keys:
            s=norm(item[k]);item[k]=plan.get('aliases',{}).get(k,{}).get(s,s)
            if item[k]!=original[k]:event['flags'].append('normalized:'+k)
        if not all(item[k] for k in keys): event['flags'].append('incomplete_key');continue
        rule=rules.get(item[metric]);event['key']=[item[k] for k in keys]
        if not rule:event['flags'].append('unknown_metric');continue
        text=norm(item[value]);u=norm(item[unit]);event['rule']=item[metric]
        if not text or text in {norm(m) for m in rule.get('missing',[])}:event['flags'].append('missing');continue
        if text.startswith(('<','>','≤','≥')):event['flags'].append('censored');continue
        conv={norm(k):v for k,v in rule['units'].items()}
        if u not in conv:event['flags'].append('unknown_unit');continue
        try:
            if rule.get('decimal_comma') and ',' in text and '.' not in text:text=text.replace(',','.')
            raw=number(text)
        except ValueError:event['flags'].append('invalid_numeric');continue
        coeff=conv[u]; a,b=coeff if isinstance(coeff,list) else (coeff,0)
        with localcontext() as ctx:
            ctx.prec=80;ctx.traps[Inexact]=True
            new=raw*number(a)+number(b)
        event['conversion']={'multiplier':str(a),'offset':str(b),'as_read':str(raw),'computed':str(new),'target':rule['target']}
        lo,hi=rule.get('bounds',[None,None]);
        if (lo is not None and new<number(lo)) or (hi is not None and new>number(hi)):
            event['flags'].append('qc_range');continue
        item[value]=format(new,'f');item[unit]=rule['target']
        for k in [value,unit]:
            if item[k]!=original[k]:event['flags'].append('converted:'+k)
        event['after']=item;groups[tuple(event['key'])].append((event,new))
    resolved=[]
    for members in groups.values():
        def signature(e,n):return (n,tuple((k,v) for k,v in e['after'].items() if k!=value and k not in plan.get('provenance_only',[])))
        if len(members)>1:
            equal=len({signature(e,n) for e,n in members})==1
            for e,n in members:e['flags'].append('equivalent_key' if equal else 'key_conflict')
            if not equal or plan.get('duplicates')!='first_equivalent': continue
            for e,n in members[1:]:e.update(decision='linked_duplicate',kept=members[0][0]['record_no'])
        e=members[0][0];e['decision']='keep';resolved.append(dict(e['after'],record_no=e['record_no']))
    assert len({tuple(r[k] for k in keys) for r in resolved})==len(resolved)
    counts=Counter(e['decision'] for e in log);flags=Counter(v for e in log for v in e['flags'])
    assert sum(counts.values())==len(rows) and counts['keep']==len(resolved)
    table(out,'clean.csv',['record_no']+cols,resolved);table(out,'review.csv',['record_no']+cols,[dict(e['before'],record_no=e['record_no']) for e in log if e['decision']=='review'])
    write(out,'decisions.json',log)
    write(out,'quality.json',dict(n_input=len(rows),n_clean=len(resolved),decisions=counts,nonexclusive_flags=flags,by_metric={str(m):dict(Counter(e['decision'] for e in log if e.get('rule')==m)) for m in sorted({e.get('rule') for e in log},key=str)},blank_raw_by_field={k:sum(not norm(r[k]) for r in rows) for k in cols},unit_qc_basis=rules,scope='transcribed aggregate cells, not individuals'))

if __name__=='__main__':
    import sys
    from reconcile import reconcile_clean
    plan, cols, rows, out = begin()
    run(plan, cols, rows, out)
    audit = reconcile_clean(sys.argv[1], out)
    write(out, 'reconciliation.json', audit)
    print('records:',audit['rows'],'unresolved:',audit['unresolved'],'mixed keys:',len(audit['mixed_keys_for_review']))
