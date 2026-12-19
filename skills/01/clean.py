"""Work-order driven aggregate transcription repair; no imputation."""
from collections import Counter,defaultdict
from decimal import localcontext,Inexact
import unicodedata
from ledger import begin,number,require,write,table

def norm(v):return unicodedata.normalize('NFKC',str(v) if v is not None else '').strip().replace('−','-').replace('μ','µ')

def numeric_lexeme(value,rule):
    # No general NFKC for numeric values: superscripts and circled digits can be footnotes.
    import re
    raw='' if value is None else str(value).strip()
    token=raw.translate(str.maketrans('０１２３４５６７８９．，＋－Ｅｅ−','0123456789.,+-Ee-'))
    if not raw or raw in {str(m).strip() for m in rule.get('missing',[])}:return None,'missing'
    if token.startswith(('<','>','≤','≥','＜','＞')):return None,'censored'
    if rule.get('decimal_comma') and ',' in token and '.' not in token:token=token.replace(',','.')
    if not re.fullmatch(r'[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[Ee][+-]?[0-9]+)?',token):
        return None,'invalid_numeric'
    try:parsed=number(token)
    except ValueError:return None,'invalid_numeric'
    if any(parsed==number(mark) for mark in rule.get('numeric_missing',[])):return None,'missing'
    return parsed,None

def compile_units(rules):
    """Compile each metric separately. Identical aliases must agree as affine maps."""
    compiled={}
    for metric,rule in rules.items():
        factors={};names={}
        for symbol,spec in rule['units'].items():
            key=norm(symbol)
            if isinstance(spec,list):
                if len(spec)!=2:raise ValueError(f'{metric}: expected [factor, offset] for {symbol!r}')
                a,b=map(number,spec)
            else:a,b=number(spec),number(0)
            if not a:raise ValueError(f'{metric}: zero unit scale for {symbol!r}')
            if key in factors and factors[key]!=(a,b):
                raise ValueError(f'{metric}: conflicting unit rules for {names[key]!r} and {symbol!r}')
            if key not in factors:
                factors[key]=(a,b);names[key]=symbol
        compiled[metric]=factors
    return compiled

def run(plan,cols,rows,out):
    keys=plan['keys']; metric,value,unit=(plan[k] for k in ('metric','value','unit'))
    if not keys or metric not in keys or set(keys)&{value,unit} or len({metric,value,unit})!=3:raise ValueError('need distinct roles and an aggregate key including metric')
    require(cols,keys+[metric,value,unit]); rules=plan['rules']; log=[];groups=defaultdict(list)
    conversions=compile_units(rules)
    for row in rows:
        original={k:row[k] for k in cols};item=original.copy(); no=row['record_no']
        event={'record_no':no,'before':original,'flags':[],'decision':'review'};log.append(event)
        for k in keys:
            s=norm(item[k]);item[k]=plan.get('aliases',{}).get(k,{}).get(s,s)
            if item[k]!=original[k]:event['flags'].append('normalized:'+k)
        if not all(item[k] for k in keys): event['flags'].append('incomplete_key');continue
        rule=rules.get(item[metric]);event['key']=[item[k] for k in keys]
        if not rule:event['flags'].append('unknown_metric');continue
        u=norm(item[unit]);event['rule']=item[metric]
        raw,issue=numeric_lexeme(item[value],rule)
        if issue:event['flags'].append(issue)
        conv=conversions[item[metric]]
        if u not in conv:event['flags'].append('unknown_unit')
        if issue or u not in conv:continue
        a,b=conv[u]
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
    issues=[]
    for e in log:
        cols_affected={}
        for flag in e['flags']:
            if ':' in flag:fields=[flag.split(':',1)[1]]
            elif flag=='unknown_unit':fields=[unit]
            elif flag=='unknown_metric':fields=[metric]
            elif flag in ('equivalent_key','key_conflict','incomplete_key'):fields=keys
            else:fields=[value]
            for field in fields:cols_affected.setdefault(field,[]).append(flag)
        for field,reasons in cols_affected.items():
            issues.append(dict(record_no=e['record_no'],field=field,original=e['before'][field],
                delivered=e['after'][field] if e['decision']=='keep' else None,
                action=e['decision'],flags=';'.join(reasons)))
    table(out,'field_issues.csv',['record_no','field','original','delivered','action','flags'],issues)
    rates=[]
    for field in cols:
        bucket=[x for x in issues if x['field']==field]
        rates.append(dict(field=field,n_input=len(rows),flagged_records=len(bucket),flagged_fraction=len(bucket)/len(rows),
            review=sum(x['action']=='review' for x in bucket),kept=sum(x['action']=='keep' for x in bucket),
            linked=sum(x['action']=='linked_duplicate' for x in bucket)))
    table(out,'field_summary.csv',['field','n_input','flagged_records','flagged_fraction','review','kept','linked'],rates)
    write(out,'quality.json',dict(n_input=len(rows),n_clean=len(resolved),decisions=counts,nonexclusive_flags=flags,by_metric={str(m):dict(Counter(e['decision'] for e in log if e.get('rule')==m)) for m in sorted({e.get('rule') for e in log},key=str)},blank_raw_by_field={k:sum(not norm(r[k]) for r in rows) for k in cols},unit_qc_basis=rules,scope='transcribed aggregate cells, not individuals'))

if __name__=='__main__':
    import sys
    from reconcile import reconcile_clean
    plan, cols, rows, out = begin()
    run(plan, cols, rows, out)
    audit = reconcile_clean(sys.argv[1], out)
    write(out, 'reconciliation.json', audit)
    print('records:',audit['rows'],'unresolved:',audit['unresolved'],'mixed keys:',len(audit['mixed_keys_for_review']))
