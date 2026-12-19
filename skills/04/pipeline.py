"""One frozen cohort feeds both the plot and the numbers; failures leave checkpoints."""
import csv,json,sys
from pathlib import Path
from ledger import begin,extract,write,digest
from infer import analyze
from plot import render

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
        lines=['# '+str(p.get('title',p['y'])),f"Source: {Path(sys.argv[1]).name}; used {len(data)}/{len(r)} records. See flow.json for all omissions.",f"Outcome: {p['y']}; unit: {p.get('unit','not specified')}. Method: {stats['method']}. Quantiles use linear interpolation. SD uses n−1.",'|Group|n|Mean|SD|Median|Q1|Q3|','|---|---:|---:|---:|---:|---:|---:|']
        for g,s in stats['by_group'].items():
            cells=[str(g).replace('|','&#124;')]+[format(s[k],'.7g') if s[k] is not None else 'NA' for k in ['n','mean','sd','median','q25','q75']];lines.append('|'+'|'.join(cells)+'|')
        lines+=['','![observations](figure.svg)',(o/'caption.txt').read_text(encoding='utf-8'),'','Design and inference (see statistics.json for full precision):','```json',json.dumps({k:v for k,v in stats.items() if k!='by_group'},ensure_ascii=False,indent=2),'```','Counts refer to records, not necessarily independent subjects. No causal claims.']
        (o/'report.md').write_text('\n'.join(lines)+'\n',encoding='utf-8');stages.append(stage)
        write(o,'checkpoints.json',dict(stages=stages,hashes={a.name:digest(a) for a in o.iterdir() if a.is_file()}))
    except Exception as e:
        write(o,'checkpoints.json',dict(stages=stages,failed=stage,error=str(e)));raise

if __name__=='__main__':run()
