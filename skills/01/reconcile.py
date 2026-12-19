"""Re-open cleaning artifacts, reconcile row partitions, and surface mixed keys."""
from pathlib import Path
import csv, json, sys
from collections import Counter, defaultdict
from ledger import load, digest, write, number

def check(test,message):
    if not test:raise ValueError(message)

def reconcile_clean(source,out):
    out=Path(out)
    def read(n):return json.loads((out/n).read_text(encoding='utf-8-sig'))
    def rows(n):
        with (out/n).open(encoding='utf-8-sig',newline='') as fp:
            r=csv.DictReader(fp,strict=True)
            data=list(r);check(r.fieldnames==['record_no']+cols,'column drift: '+n)
            indexed={int(v.pop('record_no')):v for v in data}
            check(len(indexed)==len(data),'duplicate output record number: '+n)
            return indexed
    meta=read('import.json');plan=meta['plan'];check(digest(source)==meta['sha256'],'source changed')
    cols,raw=load(source,plan);events=read('decisions.json');q=read('quality.json')
    clean=rows('clean.csv');review=rows('review.csv')
    check(len(events)==len(raw)==q['n_input']==meta['observations'],'input count drift')
    check([e['record_no'] for e in events]==list(range(1,len(raw)+1)),'not one ordered decision per record')
    dec=Counter(e['decision'] for e in events);flags=Counter(f for e in events for f in e['flags'])
    check(dict(dec)==q['decisions'] and dict(flags)==q['nonexclusive_flags'],'quality counts disagree')
    check(not set(dec)-{'keep','review','linked_duplicate'},'unknown decision')
    check(len(clean)==dec['keep']==q['n_clean'] and len(review)==dec['review'],'output partition mismatch')
    clusters=defaultdict(list);by_metric=defaultdict(Counter);col_edits=Counter();used=set();linked=[];without_key=[]
    from clean import compile_units,norm,numeric_lexeme
    factors=compile_units(plan['rules'])
    value=plan['value'];unit=plan['unit'];metric=plan['metric']
    for original,event in zip(raw,events):
        n=event['record_no'];kind=event['decision'];before=event['before'];key=tuple(event.get('key',[]))
        check(before=={k:original[k] for k in cols},f'raw record changed: {n}')
        if key:clusters[key].append((n,kind))
        else:without_key.append(n)
        by_metric[str(event.get('rule'))][kind]+=1
        if kind=='review':
            check(n in review and review[n]=={k:'' if v is None else str(v) for k,v in before.items()},f'review differs: {n}')
            continue
        after=event['after'];check(bool(key) and key==tuple(after[k] for k in plan['keys']),'invalid key')
        rule=plan['rules'][after[metric]];check(rule['target']==after[unit],'incorrect unit')
        cv=event['conversion'];from decimal import localcontext
        original_number,problem=numeric_lexeme(before[value],rule)
        check(not problem and number(cv['as_read'])==original_number,'source number differs')
        check(factors[after[metric]].get(norm(before[unit]))==(number(cv['multiplier']),number(cv['offset'])),'conversion differs from plan')
        with localcontext() as ctx:
            ctx.prec=100
            expected=number(cv['as_read'])*number(cv['multiplier'])+number(cv['offset'])
        check(number(after[value])==expected==number(cv['computed']),'conversion mismatch')
        if kind=='linked_duplicate':
            ref=event['kept'];check(ref in clean and 1<=ref<=len(events),'invalid duplicate link')
            kept=events[ref-1];check(kept['decision']=='keep' and kept['key']==event['key'],'duplicate crosses keys')
            for col in cols:
                if col==value:check(number(kept['after'][col])==number(after[col]),'duplicate values differ')
                elif col not in plan.get('provenance_only',[]):check(kept['after'][col]==after[col],'duplicate attributes differ')
            linked.append([n,ref]);continue
        check(key not in used,'clean key not unique');used.add(key)
        check(n in clean and clean[n]=={k:'' if v is None else str(v) for k,v in after.items()},f'clean differs: {n}')
        col_edits.update(k for k in cols if before[k]!=after[k])
    check(dict(by_metric)==q['by_metric'],'metric counts disagree')
    mixed=[];repeated=[]
    for key,records in clusters.items():
        if len(records)<2:continue
        group={'key':list(key),'records':[{'record_no':i,'decision':v} for i,v in records]};repeated.append(group)
        if {'keep','review'}<={v for _,v in records}:mixed.append(group)
    return {'rows':len(raw),'decisions':dec,'blank_source_rates':{k:sum(v[k] is None or not str(v[k]).strip() for v in raw)/len(raw) for k in cols},'changed_kept_cells_by_column':dict(col_edits),'linked_records':linked,'incomplete_keys':without_key,'repeated_keys':repeated,'mixed_keys_for_review':mixed,'unresolved':bool(review),'scope':'File and ledger consistency only; a retained sibling does not resolve a questionable observation. No imputation or auto-deletion.'}

if __name__=='__main__':
    src,folder=map(Path,sys.argv[1:]);result=reconcile_clean(src,folder);write(folder,'reconciliation.json',result)
    print('records',result['rows'],'mixed keys',len(result['mixed_keys_for_review']),'review needed',result['unresolved'])
