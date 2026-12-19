"""Shared immutable import, lineage and replay utilities. Python 3.9+, stdlib."""
import csv, hashlib, json, platform, sqlite3, sys
from collections import Counter
from decimal import Decimal, InvalidOperation
from pathlib import Path

def digest(f):
    with Path(f).open('rb') as h:
        s=hashlib.sha256()
        for part in iter(lambda:h.read(1024*512),b''): s.update(part)
        return s.hexdigest()

def write(out,name,obj):
    p=out/name
    data=json.dumps(obj,ensure_ascii=False,indent=2,allow_nan=False)+'\n'
    p.write_text(data,encoding='utf-8')

def table(out,name,fields,rows):
    with (out/name).open('w',encoding='utf-8',newline='') as f:
        w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerows(rows)

def load(source,p):
    source=Path(source)
    if source.suffix.lower() in ('.sqlite','.sqlite3','.db','.db3') or p.get('kind')=='sqlite':
        con=sqlite3.connect(source.resolve().as_uri()+'?mode=ro',uri=True)
        try:
            con.execute('PRAGMA query_only=ON')
            names=[r[0] for r in con.execute("select name from sqlite_master where type='table' and name not like 'sqlite_%'")]
            t=p.get('table')
            if t not in names:raise ValueError('specify table from '+repr(names))
            cur=con.execute('SELECT * FROM "'+t.replace('"','""')+'"')
            cols=[v[0] for v in cur.description];raw=cur.fetchall()
        finally:con.close()
    else:
        with source.open(encoding=p.get('encoding','utf-8-sig'),newline='') as f:
            reader=csv.reader(f,delimiter=p.get('delimiter','\t' if source.suffix.lower()=='.tsv' else ','),strict=True)
            cols=next(reader,[]);raw=list(reader)
    if not cols or len(cols)!=len(set(cols)) or any(not c.strip() for c in cols):raise ValueError('empty/duplicate field name')
    if not raw: raise ValueError('no observations')
    if 'record_no' in cols: raise ValueError('rename reserved field record_no in work copy')
    rows=[]
    for no,row in enumerate(raw,1):
        if len(row)!=len(cols):raise ValueError(f'ragged record {no}')
        if any(isinstance(v,bytes) for v in row):raise ValueError('BLOB needs explicit decoding')
        rows.append(dict(zip(cols,row),record_no=no))
    return cols,rows

def number(v):
    try:d=Decimal(str(v).strip().replace('−','-'))
    except InvalidOperation:raise ValueError('invalid decimal') from None
    if not d.is_finite() or abs(d.adjusted())>1000: raise ValueError('unsupported number')
    return d

def require(cols,keys):
    miss=set(keys)-set(cols)
    if miss:raise ValueError('missing fields: '+str(sorted(miss)))

def reconcile(cols,rows,spec):
    other,reference=load(spec['file'],spec)
    fields=spec.get('map',{c:c for c in cols}); nums=set(spec.get('numeric',[]))
    if not fields or len(set(fields.values()))!=len(fields): raise ValueError('need unique comparison fields')
    require(cols,fields);require(other,fields.values());require(fields,nums)
    def counts(data,second):
        def norm(k,v):
            if v is None:return None
            if k in nums and str(v).strip():return number(v)
            return str(v)
        return Counter(tuple(norm(k,r[alias if second else k]) for k,alias in fields.items()) for r in data)
    a,b=counts(rows,False),counts(reference,True)
    def sample(diff):return [{'values':list(map(str,k)),'multiplicity':n} for k,n in list(diff.items())[:5]]
    return dict(mapping=fields,other_sha256=digest(spec['file']),n_primary=len(rows),n_other=len(reference),same_multiset=a==b,primary_only=sum((a-b).values()),other_only=sum((b-a).values()),examples_primary=sample(a-b),examples_other=sample(b-a))

def begin():
    if len(sys.argv)!=4: raise SystemExit('usage: python -B '+Path(sys.argv[0]).name+' SOURCE PLAN.json NEW_DIRECTORY')
    source,config,out=map(Path,sys.argv[1:]); p=json.loads(config.read_text(encoding='utf-8-sig'))
    out.mkdir(parents=True,exist_ok=False)
    cols,rows=load(source,p)
    write(out,'import.json',dict(source=source.name,sha256=digest(source),plan=p,python=platform.python_version(),fields=cols,observations=len(rows),duplicate_rows=len(rows)-len({tuple(r[c] for c in cols) for r in rows}),record_no='1-based data record in input read order, not a physical line or a primary key'))
    if p.get('compare'):
        info=reconcile(cols,rows,p['compare']);write(out,'compare.json',info)
        if not info['same_multiset'] and not p.get('difference_authorized_reason'):raise ValueError('sources disagree; see compare.json and establish precedence from work order')
    return p,cols,rows,out

def extract(cols,rows,p,out):
    group=p.get('group');x=p.get('x');y=p['y'];key=p.get('id');order=p.get('groups')
    require(cols,[k for k in [x,y,group,key] if k]);seen=set();ok=[];issues=[]
    if order is not None and (not group or not order or len(set(order))!=len(order)):raise ValueError('invalid groups; provide ordered unique strings')
    for r in rows:
        no=r['record_no'];g=str(r[group]).strip() if group and r[group] is not None else ('' if group else 'all')
        try:
            if key:
                value=r[key]
                if value is None or not str(value).strip() or value in seen:raise RuntimeError('missing/repeated unique ID, adjudicate before analysis: '+str(no))
                seen.add(value)
            if not g:raise ValueError('missing group')
            if order and g not in order:raise ValueError('outside planned groups')
            item={'record_no':no,'group':g}
            for alias,k in [('x',x),('y',y)]:
                if not k:continue
                raw=r[k]
                if raw is None or str(raw).strip() in p.get('missing',['']):raise ValueError(k+': missing')
                a=number(raw);lo,hi=p.get('bounds',{}).get(k,[None,None])
                if (lo is not None and a<number(lo)) or (hi is not None and a>number(hi)): raise ValueError(k+': outside declared bounds')
                v=float(a)
                if not -float('inf')<v<float('inf') or (v==0 and a!=0): raise ValueError('float range')
                item[alias]=v
            ok.append(item)
        except ValueError as e: issues.append({'record_no':no,'reason':str(e),'raw':r})
    write(out,'flow.json',{'n_input':len(rows),'n_used':len(ok),'excluded':issues,'rule':'complete requested fields; explicit bounds/groups only, no imputation or distribution trimming'})
    if issues and not p.get('exclusion_reason'):raise ValueError('review flow.json and document permitted exclusions')
    if not ok:raise ValueError('no eligible records')
    if order and set(order)!={r['group'] for r in ok}:raise ValueError('planned group missing after eligibility')
    table(out,'used.csv',list(ok[0]),ok);return ok
