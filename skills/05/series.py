"""Apply an explicit, id-based edit plan to a static SVG; no silent broad replacements."""
import copy,hashlib,json,sys,math,re
from pathlib import Path
from xml.etree import ElementTree as ET
NS='{http://www.w3.org/2000/svg}'
ET.register_namespace('',NS[1:-1]);ET.register_namespace('xlink','http://www.w3.org/1999/xlink')
def name(n):return n.tag.split('}')[-1]
def digest(n):return hashlib.sha256(ET.tostring(n,encoding='utf-8')).hexdigest()
def read_svg(f):
    data=Path(f).read_bytes()
    if b'<!DOCTYPE' in data.upper() or b'<!ENTITY' in data.upper():raise ValueError('use self contained static SVG')
    tree=ET.fromstring(data)
    if name(tree)!='svg':raise ValueError('not an SVG')
    ids={}
    for e in tree.iter():
        if name(e) in ('script','foreignObject','animate','set','animateTransform'):raise ValueError('nonstatic element')
        if 'id' in e.attrib:
            if e.get('id') in ids:raise ValueError('duplicate id')
            ids[e.get('id')]=e
        for k,v in e.attrib.items():
            if k.split('}')[-1].lower().startswith('on'):raise ValueError('event handlers not supported')
            if k.endswith('href') and not v.startswith(('#','data:image/png;base64,','data:image/jpeg;base64,')):raise ValueError('external dependency: embed approved asset first')
    return tree,ids

def style(e,changes):
    allowed={'fill','stroke','stroke-width','font-family','font-size','font-weight','stroke-linecap','stroke-linejoin','color'}
    if not changes or set(changes)-allowed:raise ValueError('unapproved styling field')
    current=e.get('style','')
    if '!' in current:raise ValueError('resolve important CSS before editing')
    decls=[d for d in current.split(';') if d.strip() and d.split(':',1)[0].strip() not in changes]
    for k,v in changes.items():
        if re.search(r'[;{}]|url\s*\(',str(v),re.I):raise ValueError('invalid local style')
        e.set(k,str(v));decls.append(k+':'+str(v))
    e.set('style',';'.join(decls))

def clean_id(s):
    if not re.fullmatch('[a-zA-Z0-9_-]+',s):raise ValueError('use simple unique output stems')
    return s

def symbol_digest(symbol):
    # Normalize attribute order and indentation only, not geometry or text glyphs.
    def record(n):
        return [n.tag,sorted(n.attrib.items()),n.text if (n.text or '').strip() else '',
                [[record(c),c.tail if (c.tail or '').strip() else ''] for c in n]]
    return hashlib.sha256(json.dumps(record(symbol),ensure_ascii=False).encode('utf8')).hexdigest()

def series(plan,out,base):
    assets={};instances=[]
    rules=plan['roles']; inventory=[];seen=set()
    if not plan['figures']:raise ValueError('no figures')
    for spec in plan['figures']:
        stem=clean_id(spec['name']);src=base/spec['file'];tree,ids=read_svg(src)
        if stem in seen:raise ValueError('duplicate output')
        seen.add(stem);count={};changes=[];before=copy.deepcopy(tree)
        for id_,role in spec['mapping'].items():
            e=ids[id_];rule=rules[role];count[role]=count.get(role,0)+1
            if name(e) in ('svg','defs','style','marker'):raise ValueError('do not restyle root or definitions')
            if rule.get('tag') and name(e)!=rule['tag']:raise ValueError('unexpected graphical primitive '+id_)
            old=dict(e.attrib);ref=rule.get('asset_ref')
            if ref:
                if name(e)!='use' or not ref.startswith('#') or ref[1:] not in ids:raise ValueError('need existing symbol and use')
                if name(ids[ref[1:]])!='symbol':raise ValueError('reference is not a symbol')
                signature=symbol_digest(ids[ref[1:]])
                if rule.get('symbol_sha256') and signature!=rule['symbol_sha256']:
                    raise ValueError('asset differs from approved source: '+role)
                if assets.setdefault(role,signature)!=signature:
                    raise ValueError('inconsistent symbol for role '+role+' in '+stem)
                instances.append(dict(panel=stem,object_id=id_,role=role,symbol=ref,symbol_sha256=signature))
                for k in ['href','{http://www.w3.org/1999/xlink}href']:
                    if k in e.attrib:e.set(k,ref)
                e.set('href',ref)
            if rule.get('style'):style(e,rule['style'])
            changes.append(dict(object=id_,role=role,source=rule.get('source'),old=old,applied=dict(e.attrib),asset=ref))
        if not changes or count!=spec['counts']:raise ValueError('role cardinality does not match plan')
        for old,new in zip(before.iter(),tree.iter()):
            if old.tag!=new.tag or old.text!=new.text:raise ValueError('unexpected structural change')
            for k in ['d','points','x','y','x1','x2','y1','y2','transform','viewBox','marker-start','marker-end','width','height']:
                if old.get(k)!=new.get(k):raise ValueError('changed geometry')
        path=out/(stem+'.svg');ET.ElementTree(tree).write(path,encoding='utf-8',xml_declaration=True)
        check,new_ids=read_svg(path)
        if set(ids)!=set(new_ids):raise ValueError('id inventory changed')
        inventory.append(dict(figure=stem,source_sha256=hashlib.sha256(src.read_bytes()).hexdigest(),mapped_counts=count,source_elements=sum(1 for e in before.iter()),changes=changes))
    return {'roles':rules,'role_assets':assets,'asset_instances':instances,'figures':inventory,'scope':'logical mappings and XML invariants, not visual equivalence'}

def main(mode):
    cfg=Path(sys.argv[1]);plan=json.loads(cfg.read_text(encoding='utf-8-sig'));out=Path(sys.argv[2]);out.mkdir(parents=True,exist_ok=False)
    result=series(plan,out,cfg.parent)
    (out/('mapping.json' if mode=='series' else 'labels-check.json')).write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')

if __name__=='__main__':main('series')
