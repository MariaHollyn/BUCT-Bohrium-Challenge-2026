"""Read-only last-mile check. No filling-in or fabrication of contract fields."""
import json, sys
from pathlib import Path

def load(p):
    def unique(pairs):
        obj = dict(pairs)
        if len(obj) != len(pairs):
            raise ValueError('duplicate JSON keys: '+str(p))
        return obj
    def invalid(value):
        raise ValueError('invalid JSON number '+value)
    return json.loads(Path(p).read_text(encoding='utf-8-sig'), object_pairs_hook=unique, parse_constant=invalid)

def check(case, result, out, files=()):
    errors, notes = [], []
    if not isinstance(result, dict):
        return ['result must be an object'], notes
    if case.get('case_id') is None or result.get('case_id') != case['case_id'] or type(result.get('case_id')) != type(case['case_id']):
        errors.append('missing/mismatched case_id')
    spec = case.get('output_contract')
    types = {'string':str,'object':dict,'array':list,'boolean':bool,'number':(float,int),'integer':int,'null':type(None)}
    def walk(v, schema, path):
        if not isinstance(schema,dict): return
        t = schema.get('type')
        if isinstance(t,str) and t in types and (not isinstance(v,types[t]) or (t in ('integer','number') and isinstance(v,bool))):
            errors.append(path+': expected '+t); return
        if 'enum' in schema and v not in schema['enum']: errors.append(path+': unexpected value')
        if isinstance(v,list):
            for i,item in enumerate(v): walk(item,schema.get('items'),f'{path}[{i}]')
        if not isinstance(v,dict): return
        props = schema.get('properties',{})
        for key in ('required','required_fields','required_keys','fields'):
            names=schema.get(key,[])
            if isinstance(names,dict): names=list(names)
            if isinstance(names,list):
                for k in names:
                    if isinstance(k,dict): k=k.get('name',k.get('key'))
                    if isinstance(k,str) and k not in v: errors.append(path+'.'+k+': missing')
        if isinstance(props,dict):
            for k,rule in props.items():
                if k in v: walk(v[k],rule,path+'.'+k)
    if isinstance(spec,list): spec={'required':spec}
    if isinstance(spec,dict):
        if not set(spec).intersection(('properties','required','fields','required_keys','required_fields','type')):
            notes.append('Nonstandard contract; verify possible omissions manually: '+str(sorted(set(spec)-set(result))))
        walk(result,spec,'result')
    else: notes.append('No machine-readable contract; compare to task manually')
    root=Path(out).resolve()
    for name in files:
        f=(root/name).resolve()
        if root not in f.parents or not f.is_file() or not f.stat().st_size: errors.append('missing, outside, or empty: '+str(name))
    return sorted(set(errors)), notes

if __name__=='__main__':
    a=sys.argv[1:]; c=Path(a[0] if a else '/input/case.json'); out=Path(a[1] if len(a)>1 else '/app/output')
    e,n=check(load(c),load(out/'result.json'),out,a[2:]);print(json.dumps({'errors':e,'manual_review':n,'scope':'common JSON shapes and named artifacts only; verify science and actual render separately'},ensure_ascii=False));sys.exit(bool(e))
