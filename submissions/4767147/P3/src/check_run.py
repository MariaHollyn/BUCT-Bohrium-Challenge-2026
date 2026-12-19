"""Read a finished analysis independently. No execution of recorded code or SQL."""
import csv, json, math, statistics, hashlib, sys
from pathlib import Path
from xml.etree import ElementTree as ET


def check(condition, error):
    if not condition:
        raise ValueError(error)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify(folder, source=None):
    root = Path(folder).resolve()
    def read(name):
        return json.loads((root/name).read_bytes())
    def table(name):
        with (root/name).open(encoding='utf-8-sig',newline='') as f:
            return list(csv.DictReader(f,strict=True))
    result = read('result.json')
    check(result['status'] in ('ok','partial') and 'summary' in result, 'no report to verify')
    if source is not None:
        check(digest(Path(source))==result['source']['sha256'],'input fingerprint mismatch')
    raw = [json.loads(x) for x in (root/'raw.jsonl').read_text(encoding='utf8').splitlines()]
    audit, clean, summary = map(table,('audit.csv','clean.csv','summary.csv'))
    groups = read('numbers.json')
    q = read('quality.json')
    check(len(raw)==len(audit)==q['total']==q['kept']+q['excluded'],'row partition mismatch')
    check([int(r['row']) for r in audit]==list(range(1,len(raw)+1)), 'invalid source order')
    retained = [int(r['row']) for r in audit if r['keep']=='True']
    check(retained==[int(r['row']) for r in clean] and len(retained)==q['kept'],'retained rows mismatch')
    check(len(result['summary'])==len(groups)==len(summary),'group count mismatch')
    graph = json.loads(ET.parse(root/'means.svg').find('.//{*}metadata').text)
    means = graph['series'][0]['values']
    check(len(means)==len(groups),'plot series length mismatch')
    checked=[]
    report=(root/'report.md').read_text(encoding='utf8')
    for j, item in enumerate(result['summary']):
        ref=item['id']; data=groups[ref]; ids=data['rows']
        check(ids==[int(r['row']) for r in clean if r['group']==item['group']],ref+': group membership')
        check(all(type(i) is int and 1<=i<=len(raw) for i in ids),ref+': source indices')
        checked.extend(ids)
        values=[float(raw[i-1][data['column']]) for i in ids]
        expected={'mean':statistics.fmean(values),'median':statistics.median(values),
                  'sum':math.fsum(values),'n':len(values),'sd':statistics.stdev(values) if len(values)>1 else None}
        def same(a,b):
            return a in (None,'') if b is None else math.isclose(float(a),b,rel_tol=1e-10,abs_tol=1e-12)
        for field,want in expected.items():
            check(all(same(rec[field],want) for rec in (data['metrics'],item,summary[j])),ref+': '+field)
        check(same(means[j],expected['mean']),ref+': graph mean')
        if graph.get('error_kind')=='sample SD':
            check(same(graph['series'][0]['errors'][j],expected['sd']),ref+': graph uncertainty')
        lines=[line for line in report.splitlines() if line.startswith('| '+ref+' |')]
        check(len(lines)==1 and f"| {item['n']} | {item['mean']} |" in lines[0],ref+': report mean')
    check(sorted(checked)==retained,'group coverage mismatch')
    for record in result['evidence']:
        path=(root/record['path']).resolve()
        check(root in path.parents and digest(path)==record['sha256'],'artifact mismatch: '+record['path'])
    seal=read('ledger_seal.json'); entries=(root/'run_ledger.jsonl').read_bytes().splitlines(keepends=True)
    check(json.loads(entries[-1])['body']==seal and len(entries)==seal['event_count'],'event count or seal mismatch')
    check(hashlib.sha256(b''.join(entries[:-1])).hexdigest()==seal['ledger_sha256'],'event digest mismatch')
    check(digest(root/'result.json')==seal['result_file_sha256'],'result digest mismatch')
    return {'status':'verified','groups':len(groups),'records':len(retained),'means':means,'run_status':result['status']}


if __name__=='__main__':
    try:
        print(json.dumps(verify(*sys.argv[1:]),ensure_ascii=False))
    except (OSError,ValueError,KeyError,IndexError,TypeError,ET.ParseError) as exc:
        print(json.dumps({'status':'check_failed','error':str(exc)},ensure_ascii=False),file=sys.stderr)
        sys.exit(2)
