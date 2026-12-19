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

def labels(plan,out,base):
    source=base/plan['file'];tree,ids=read_svg(source);changes=[];targets=set();boxes=[];flags=[]
    if not plan['edits']:raise ValueError('no label edits')
    parents={child:par for par in tree.iter() for child in par}
    viewport=tree.get('viewBox');bounds=None
    if viewport:
        bounds=list(map(float,viewport.replace(',',' ').split()))
        if len(bounds)!=4 or not all(map(math.isfinite,bounds)) or min(bounds[2:])<=0:raise ValueError('invalid viewBox')
    else:flags.append('missing viewBox: confirm page coordinates manually')
    protected_boxes=plan.get('protected_boxes',{})
    for edit in plan['edits']:
        k=edit['id'];node=ids[k]
        if name(node)!='text' or k in targets:raise ValueError('target must be a unique SVG text')
        if any(name(child)!='tspan' or list(child) for child in node):raise ValueError('resolve nested rich text separately')
        targets.add(k);old=''.join(node.itertext())
        if old!=edit['before']:raise ValueError('source mismatch: '+k)
        lines=edit['lines'];x,y,w,h=map(float,edit['box']);size=float(edit['font_size']);gap=float(edit.get('line_height',size*1.23))
        if not lines or not all(isinstance(v,str) and v.strip() for v in lines) or min(size,gap,w,h)<=0 or not all(map(math.isfinite,[x,y,w,h,size,gap])):raise ValueError('invalid line or box')
        if '\n'.join(lines)!=edit['approved']:raise ValueError('does not match approved text')
        if node.get('transform') or any(a in node.attrib for a in ('textLength','rotate','dx','dy')):raise ValueError('manual transformed label')
        ancestor=parents.get(node)
        while ancestor is not None:
            if ancestor.get('transform') or (ancestor is not tree and name(ancestor)=='svg'):
                raise ValueError('resolve parent transform or nested viewport: '+k)
            ancestor=parents.get(ancestor)
        if bounds:
            x0,y0,vw,vh=bounds
            if x<x0 or y<y0 or x+w>x0+vw or y+h>y0+vh:flags.append('outside viewBox '+k)
        for region,rectangle in protected_boxes.items():
            a,b,c,d=map(float,rectangle)
            if not all(map(math.isfinite,[a,b,c,d])) or min(c,d)<=0:raise ValueError('invalid protected region '+region)
            if min(a+c,x+w)>max(a,x) and min(b+d,y+h)>max(b,y):flags.append('protected overlap '+k+' '+region)
        for a,b,c,d,other in boxes:
            if min(a+c,x+w)>max(a,x) and min(b+d,y+h)>max(b,y):flags.append('box overlap '+k+' '+other)
        boxes.append((x,y,w,h,k))
        if (len(lines)-1)*gap+size>h:flags.append('height '+k)
        if any(sum(1 if ord(t)>255 else .59 for t in line)*size>w for line in lines):flags.append('estimated width '+k)
        for child in list(node):node.remove(child)
        node.text=None;node.set('x',str(x+w/2));node.set('y',str(y+size));node.set('text-anchor','middle')
        if any(v in node.get('style','') for v in ['text-anchor','dominant-baseline']):flags.append('CSS anchor '+k)
        style(node,{'font-size':str(size)+'px','font-family':edit.get('font',plan['font'])})
        for i,line in enumerate(lines):ET.SubElement(node,NS+'tspan',x=str(x+w/2),y=str(y+size+gap*i)).text=line
        changes.append(dict(id=k,source=old,approved=edit['approved'],version=plan['version'],box=edit['box']))
    path=out/'labels.svg';ET.ElementTree(tree).write(path,encoding='utf-8',xml_declaration=True)
    rendered,new=read_svg(path)
    for change in changes:
        actual='\n'.join(''.join(t.itertext()) for t in new[change['id']]);change['serialized_text']=actual
        if actual!=change['approved']:raise ValueError('round-trip text differs')
    original,_=read_svg(source)
    def protected(root):
        for n in root.iter():
            if n.get('id') in targets:
                tail=n.tail;k=n.get('id');n.clear();n.set('id',k);n.tail=tail
        return digest(root)
    if protected(original)!=protected(rendered):raise ValueError('protected structure changed')
    return dict(labels=changes,review=flags,view_box=bounds,regions=list(protected_boxes),protected_xml_equal=True,scope='XML text and layout estimates only; inspect rasterized result')

def main(mode):
    cfg=Path(sys.argv[1]);plan=json.loads(cfg.read_text(encoding='utf-8-sig'));out=Path(sys.argv[2]);out.mkdir(parents=True,exist_ok=False)
    result=labels(plan,out,cfg.parent)
    (out/('mapping.json' if mode=='series' else 'labels-check.json')).write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')

if __name__=='__main__':main('labels')
