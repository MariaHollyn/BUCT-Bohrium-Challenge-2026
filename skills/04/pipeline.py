"""One frozen cohort feeds both the plot and the numbers; failures leave checkpoints."""
import csv,json,sys
from pathlib import Path
from ledger import begin,extract,write,digest
from infer import analyze
from plot import render

def audit_disk(o):
    import math,statistics
    from collections import defaultdict
    from xml.etree import ElementTree as ET
    with (o/'used.csv').open(encoding='utf8',newline='') as fp:used=list(csv.DictReader(fp))
    raw=json.loads((o/'statistics.json').read_text(encoding='utf8'))['by_group']
    flow=json.loads((o/'flow.json').read_text(encoding='utf8'))
    included=[int(x['record_no']) for x in used];excluded=[x['record_no'] for x in flow['excluded']]
    if len(used)!=flow['n_used'] or sorted(included+excluded)!=list(range(1,flow['n_input']+1)):
        raise ValueError('eligibility partition diverges')
    nodes=ET.parse(o/'figure.svg');ids=[n.get('id') for n in nodes.iter() if n.get('id')]
    if sorted(ids)!=sorted('r'+str(x) for x in included):raise ValueError('actual SVG marks diverge')
    groups=defaultdict(list)
    for r in used:groups[r['group']].append(float(r['y']))
    if set(groups)!=set(raw):raise ValueError('group labels diverge')
    for g,vals in groups.items():
        expected=dict(n=len(vals),mean=math.fsum(vals)/len(vals),median=statistics.median(vals),min=min(vals),max=max(vals))
        if len(vals)>1:expected['sd']=statistics.stdev(vals)
        for k,v in expected.items():
            if not math.isclose(raw[g][k],v,rel_tol=1e-11,abs_tol=1e-13):raise ValueError('recalculation differs: '+g+' '+k)
    return {'n_used':len(included),'n_excluded':len(excluded),'svg_marks':len(ids),'groups_checked':len(groups),'scope':'partition, SVG IDs, group n, mean, median, min, max, SD when n>1'}

def run():
    p,c,r,o=begin();stages=['import'];stage='eligibility'
    try:
        data=extract(c,r,p,o);stages.append(stage);stage='inference'
        result=analyze(data,p);write(o,'statistics.json',result);stages.append(stage);stage='plot'
        render(data,p,o);stages.append(stage);stage='reconcile'
        stats=json.loads((o/'statistics.json').read_text(encoding='utf-8'))
        scale=json.loads((o/'scale.json').read_text(encoding='utf-8'))
        with (o/'points.csv').open(encoding='utf-8',newline='') as f:points=list(csv.DictReader(f))
        data_map={str(a['record_no']):(a['group'],a['y'],a.get('x')) for a in data}
        plot_map={a['record_no']:(a['group'],float(a['y']),float(a['x']) if 'x' in a else None) for a in points}
        if data_map!=plot_map or len(points)!=len(data) or scale['counts']!={g:s['n'] for g,s in stats['by_group'].items()}:raise ValueError('data, figure, and statistics diverge')
        audit=audit_disk(o);write(o,'audit.json',audit)
        lines=['# '+str(p.get('title',p['y'])),f"Source: {Path(sys.argv[1]).name}; used {len(data)}/{len(r)} records. See flow.json for all omissions.",f"Outcome: {p['y']}; unit: {p.get('unit','not specified')}. Method: {stats['method']}. Quantiles use linear interpolation. SD uses n−1.",'|Group|n|Mean|SD|Median|Q1|Q3|','|---|---:|---:|---:|---:|---:|---:|']
        lines.insert(-2,'')
        for g,s in stats['by_group'].items():
            cells=[str(g).replace('|','&#124;')]+[format(s[k],'.7g') if s[k] is not None else 'NA' for k in ['n','mean','sd','median','q25','q75']];lines.append('|'+'|'.join(cells)+'|')
        lines+=['','![observations](figure.svg)',(o/'caption.txt').read_text(encoding='utf-8'),'','Design and inference (see statistics.json for full precision):','```json',json.dumps({k:v for k,v in stats.items() if k!='by_group'},ensure_ascii=False,indent=2),'```','Counts refer to records, not necessarily independent subjects. No causal claims.']
        (o/'report.md').write_text('\n'.join(lines)+'\n',encoding='utf-8');stages.append(stage)
        write(o,'checkpoints.json',dict(stages=stages,hashes={a.name:digest(a) for a in o.iterdir() if a.is_file()}))
    except Exception as e:
        write(o,'checkpoints.json',dict(stages=stages,failed=stage,error=str(e)));raise

if __name__=='__main__':run()
