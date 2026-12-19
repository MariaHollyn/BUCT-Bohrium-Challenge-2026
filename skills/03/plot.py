"""Deterministic per-record SVG with a point ledger. No fabricated uncertainty."""
from collections import Counter
import math
from html import escape
from ledger import begin,extract,write,table

def render(data,p,out):
    kind=p.get('plot','scatter' if p.get('x') else 'strip')
    if kind not in ('scatter','strip','line') or (kind!='strip' and not p.get('x')):raise ValueError('need strip, or scatter/line with numeric x')
    groups=p.get('groups') or sorted({r['group'] for r in data});n=len(groups)
    if n>6:raise ValueError('facet >6 groups rather than recycle symbols')
    colors=['#0072B2','#D55E00','#00805F','#98478E','#775100','#343C53']
    marks=['<circle r="4.2"/>','<path d="M0 -5 L5 4 H-5Z"/>','<rect x="-4" y="-4" width="8" height="8"/>','<path d="M0 -6 L5 0 0 6 -5 0Z"/>','<path d="M-5 -2 H-2 V-5 H2 V-2 H5 V2 H2 V5 H-2 V2 H-5Z"/>','<path d="M-5 -4 H5 L0 5Z"/>']
    def axis(values,field):
        lo,hi=min(values),max(values);pad=(hi-lo)*.06 if lo!=hi else max(1,abs(lo)*.05)
        a,b=map(float,p.get('limits',{}).get(field,[lo-pad,hi+pad]))
        if not (a<=lo<=hi<=b and a<b and math.isfinite(b-a)):raise ValueError('limits clip observations or invalid scale')
        return a,b
    low,high=axis([r['y'] for r in data],'y');left,right=(0,n) if kind=='strip' else axis([r['x'] for r in data],'x')
    w,h=1010,630;gx,gy,gw,gh=118,70,628,457
    def xp(x):return gx+(x-left)/(right-left)*gw
    def yp(y):return gy+gh-(y-low)/(high-low)*gh
    def label(k):return str(k or 'group')
    xname=label(p.get('group') if kind=='strip' else p.get('x'));yname=label(p['y'])
    if p.get('unit'):yname+=' ('+p['unit']+')'
    if kind!='strip' and p.get('x_unit'):xname+=' ('+p['x_unit']+')'
    title=p.get('title',yname+' by '+xname)
    svg=[f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" font-family="DejaVu Sans, sans-serif" font-size="16" fill="#172B40">','<rect width="100%" height="100%" fill="white"/>']
    def text(x,y,t,align='middle',extra=''):
        svg.append(f'<text x="{x}" y="{y}" text-anchor="{align}" {extra}>{escape(str(t))}</text>')
    def marker(i,x,y,tag=''):
        svg.append(f'<g transform="translate({x:.5f} {y:.5f})" fill="{colors[i]}" opacity="0.8" {tag}>{marks[i]}</g>')
    text(gx,37,title,'start','font-size="22" font-weight="bold"')
    def ticks(a,b):
        vals=[a+(b-a)*j/5 for j in range(6)]
        if len(set(vals))<6:raise ValueError('axis precision exhausted; rescale from source decimals')
        for digits in range(5,18):
            strings=[format(v,'.'+str(digits)+'g') for v in vals]
            if len(set(strings))==len(vals):return strings
        raise ValueError('cannot label axis uniquely')
    yt=ticks(low,high);xt=ticks(left,right)
    for j in range(6):
        v=low+(high-low)*j/5;py=yp(v);svg.append(f'<path d="M{gx} {py}h{gw}" stroke="#DCE4E9"/>');text(gx-10,py+5,yt[j],'end')
        if kind!='strip':
            v=left+(right-left)*j/5;text(xp(v),gy+gh+26,xt[j])
    svg.append(f'<path d="M{gx} {gy}v{gh}h{gw}" fill="none" stroke="#33465B"/>')
    text(0,0,yname,extra='transform="translate(22 300) rotate(-90)"');text(gx+gw/2,594,xname)
    points=[];counts=Counter(r['group'] for r in data)
    for i,g in enumerate(groups):
        marker(i,782,96+i*46);text(796,101+i*46,f'{g} (n={counts[g]})','start')
        if kind=='strip':text(xp(i+.5),gy+gh+26,g)
        subset=[r for r in data if r['group']==g]
        if kind=='line':
            if len({r['x'] for r in subset})!=len(subset):raise ValueError('ambiguous repeated x; group by trajectory or pre-aggregate explicitly')
            subset.sort(key=lambda r:r['x']);coords=' '.join(f"{xp(r['x'])},{yp(r['y'])}" for r in subset)
            svg.append(f'<polyline fill="none" stroke="{colors[i]}" stroke-width="2" points="{coords}"/>')
        for r in subset:
            a=i+.5+((r['record_no']*.61803398875)%1-.5)*.45 if kind=='strip' else r['x'];x=xp(a);y=yp(r['y'])
            marker(i,x,y,f'id="r{r["record_no"]}"');points.append(dict(r,px=x,py=y,color=colors[i],shape=i))
    stacks={}
    for row in points:
        key=(row['px'],row['py']);stacks.setdefault(key,[]).append(row)
    clusters=[]
    for (cx,cy),rows in stacks.items():
        if len(rows)<2:continue
        desc=', '.join(str(a['record_no'])+':'+a['group'] for a in rows)
        svg.append(f'<circle cx="{cx:.5f}" cy="{cy:.5f}" r="7" fill="none" stroke="#233547" stroke-width="1.1"><title>{escape(desc)}</title></circle>')
        clusters.append(dict(px=cx,py=cy,records=[a['record_no'] for a in rows],groups=dict(Counter(a['group'] for a in rows))))
    write(out,'coincident.json',clusters)
    if clusters:
        text(774,425,'Rings: shared position','start','font-size="14"')
        text(774,446,str(len(clusters))+' shared locations','start','font-size="14"')
    svg.append('</svg>');(out/'figure.svg').write_text('\n'.join(svg),encoding='utf-8');table(out,'points.csv',list(points[0]),points)
    write(out,'scale.json',dict(kind=kind,linear=True,x=[left,right],y=[low,high],pixel_box=[gx,gy,gw,gh],counts=counts,coincident_marks=len(points)-len({(r['px'],r['py']) for r in points})))
    caption=f'{title}. {kind}; x: {xname}; y: {yname}. Each mark is one included record. '+('; '.join(f'{g}: n={counts[g]}' for g in groups))+'. '+{'strip':'Horizontal displacement for visibility only.','line':'Lines connect observations in ascending x within group.','scatter':'Coincident marks may overlap.'}[kind]+' No fitted relationship or uncertainty interval implied.'
    if clusters:caption+=' Rings denote shared coordinates, not significance. See coincident.json for record ids and counts by group.'
    (out/'caption.txt').write_text(caption+'\n',encoding='utf-8')

if __name__=='__main__':
    p,c,r,o=begin();render(extract(c,r,p,o),p,o)
