"""Materialize, then independently check, a contract-bound aggregate-table delivery."""
import argparse
import csv
import html
from pathlib import Path
import re
import sys
from collections import Counter
import ledger as L


def read(path):
    obj = L.loads(path.read_text(encoding='utf-8-sig'))
    L.js(obj)  # reject NaN and Infinity even in nested objects
    return obj


def write_csv(path, rows):
    with path.open('x', encoding='utf-8', newline='') as f:
        csv.writer(f).writerows(rows)


def table(path, rows, create):
    data = [[str(x) if x is not None else '' for x in r] for r in rows]
    if create:
        write_csv(path, data)
    actual = L.load_matrix(path)
    L.require(actual == data, 'view changed: ' + path.name)
    return [dict(zip(actual[0], r)) for r in actual[1:]]


def safe(text):
    return html.escape(str(text)).replace('|', '&#124;').replace('\n', ' ').replace('\r', ' ')


def views(folder, create=False):
    audit = folder / 'audit'
    q = L.verify(audit)
    plan, run = read(audit / 'plan.json'), read(audit / 'run.json')
    rows = L.load_lines(audit / 'ledger.jsonl')
    events = L.load_lines(audit / 'issues.jsonl')
    sources = {s['id']: s for s in run['sources']}
    labels = {s['id']: dict(zip(s['mapped'], s['header'])) for s in sources.values()}
    header = 'id source record lines clean_record key action group survivor reasons field raw_field metric raw normalized state output bound source_unit target factor codes evidence qc_evidence steps'.split()
    cells = [header]
    issues = [header]
    links = ['id source record lines clean_record key action group survivor reasons differences relations'.split()]
    for r in rows:
        prefix = [r['id'], r['source'], r['record'], ':'.join(map(str, r['lines'])), r['clean_record'],
                  L.js(r['key']), r['action'], r['group'], r['survivor'], L.js(r['reasons'])]
        links.append(prefix + [L.js(r.get('differences', [])), L.js(r['relations'])])
        for k,c in r['cells'].items():
            line = prefix + [k, labels[r['source']][k], c.get('metric', c.get('for_metric')), c['raw'],
                     c['token'], c['state'], c['value'], L.js(c['bound']) if 'bound' in c else '',
                     c.get('source_unit'), c.get('target'), c.get('factor'), L.js(c['codes']),
                     c['evidence'], c.get('qc_evidence'), L.js(c['steps'])]
            cells.append(line)
            if c['codes']:
                issues.append(line)
        if r['reasons']:
            line = prefix + [''] * (len(header)-len(prefix))
            line[header.index('codes')] = L.js(r['reasons'])
            line[header.index('evidence')] = plan['evidence'] + ' ' + L.js(plan.get('relations', []))
            issues.append(line)
    actual = table(folder / 'comparison.csv', cells, create)
    flagged = table(folder / 'problems.csv', issues, create)
    index = table(folder / 'rows.csv', links, create)
    L.require(len(actual) == len(rows) * len(plan['fields']), 'cell count')
    L.require(len(flagged) == q['issue_records'] and
              [(int(r['id']),r['field'] or None,L.loads(r['codes'])) for r in flagged] ==
              [(e['id'],e['field'],e['codes']) for e in events], 'event links')
    totals = Counter(r['action'] for r in index)
    L.require([len(index),totals['keep'],totals['hold'],totals['drop']] ==
              [q[s]['rows'] for s in ('input','kept','hold','drop')], 'row totals')
    dimensions = ['scope dimension name n missing missing_rate blank zero censored invalid unresolved warning flagged changed states'.split()]
    for scope,action in [('input',None),('kept','keep'),('hold','hold'),('drop','drop')]:
        for dim in ('fields','metrics'):
            for key, v in q[scope][dim].items():
                st = Counter(v['states'])
                n = v['n']
                rate = f"{v['missing']}/{n}" if n else 'NA'
                dimensions.append([scope,dim,key,n,v['missing'],rate,v['empty'],st['zero'],st['censored'],
                                   st['invalid'],st['unresolved'],st['warning'],v['flagged'],v['changed'],L.js(st)])
    counts = table(folder / 'denominators.csv', dimensions, create)
    report = ['# 汇总表复核 | ' + safe(q['case_id']), '',
              f"处理标记：{q['status']}。输入 {len(index)} 行 = 保留 {totals['keep']} + 等值移出 {totals['drop']} + 隔离 {totals['hold']}。",
              f"重复组 {q['duplicate_groups']}，其中冲突 {q['conflicting_groups']}。问题与变更 {len(flagged)} 条，涉及 {q['affected_rows']} 行，待核 {q['pending_cells']} 格。", '',
              '缺失分子合计缺报、未报告、不适用、未检出；分母是对应范围的字段或指标格数。空输出还可能为删失、无效或未决，均非零。软阈警告保留待核。', '',
              '|范围|维度|名称|缺失/格数|空输出|真零|删失|无效|未决|警告|有处置码|',
              '|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|']
    for c in counts:
        if c['scope'] in ('input','kept'):
            report.append('|' + '|'.join(safe(c[k]) for k in 'scope dimension name missing_rate blank zero censored invalid unresolved warning flagged'.split()) + '|')
    report += ['', '## 处置与依据', '', safe(plan['evidence']), '']
    for k,p in plan['profiles'].items():
        report.append(f"- {safe(k)}：目标单位 {safe(p['unit'])}；依据 {safe(p['evidence'])}；规则见 audit/plan.json。")
    for s in sources.values():
        report.append(f"- {safe(s['id'])}：{s['records']} 条，原字节 audit/{s['snapshot']}，SHA-256 `{s['sha256']}`。")
    report += ['', '## 优先回查（最多 12 项）', '']
    review = [x for x in flagged if x['state'] in L.UNCERTAIN or x['action']=='hold' or 'relation[' in x['reasons']]
    for x in review[:12]:
        report.append(f"- {safe(x['source'])} 记录 {x['record']} / 物理行 {x['lines']} / {safe(x['raw_field'] or '整行')}：{safe(x['codes'])}；{x['action']}。")
    if not review:
        report.append('未命中优先回查条件；仍需核实字典覆盖、空源与全缺列。')
    report += ['', '完整回链：rows.csv 按全局 id 对照源记录和输出序号；comparison.csv 查原文与候选结果；problems.csv 空字段名表示行级原因；denominators.csv 包括隔离及移出范围。',
               '本报告只核对转录数据和清洗质量，不作插补、实验推断或汇总量再估计。未解决的问题不得作为可用点值。']
    text = '\n'.join(report) + '\n'
    path = folder / 'report.md'
    if create:
        path.write_text(text, encoding='utf-8', newline='\n')
    L.require(text == path.read_text(encoding='utf-8'), 'report changed')
    return q


TYPES = {'string':str, 'integer':int, 'number':(int,float), 'boolean':bool,
         'object':dict, 'array':list, 'null':type(None), 'path':str, 'file':str}


def artifact(base, value):
    L.require(isinstance(value,str) and value.strip(), 'expected artifact filename')
    file = (base / value).resolve()
    L.require(file.is_relative_to(base.resolve()) and file.is_file() and file.stat().st_size,
              'missing, empty or outside delivery: ' + value)
    return value


def schema(contract):
    if isinstance(contract, list):
        props = {}
        for item in contract:
            if isinstance(item, str):
                name, rule = item, {}
            else:
                name, rule = item.get('name', item.get('field')), item
            L.require(name and name not in props, 'contract list: expected distinct name or field')
            props[name] = rule
        L.require(props, 'empty contract list')
        return {'type':'object','properties':props}
    L.require(isinstance(contract,dict) and contract, 'unrecognized contract; inspect original')
    if 'properties' in contract or 'required' in contract and isinstance(contract['required'], list):
        return contract
    for name in ('required_fields','fields'):
        if name in contract and isinstance(contract[name], (list,dict)):
            return schema(contract[name])
    return {'type':'object','properties':contract}


def check(value, rule, base, at, manual):
    if isinstance(rule,str):
        rule = {'type':rule} if rule in TYPES else {'description':rule}
    if isinstance(rule, list) and len(rule)==1:
        rule = {'type':'array','items':rule[0]}
    if not isinstance(rule,dict):
        manual.append(at + ': untyped')
        return
    if rule and not set(rule).intersection({'type','properties','required','description','items','name','field','enum','format'}):
        rule = schema(rule)
    unknown = set(rule)-set('type properties required description items name field enum format title additionalProperties'.split())
    if unknown:
        manual.append(at + ': manual constraints ' + ','.join(sorted(unknown)))
    typ = rule.get('type', 'object' if 'properties' in rule else None)
    kinds = typ if isinstance(typ,list) else [typ]
    if all(t in TYPES for t in kinds):
        L.require(any(isinstance(value,TYPES[t]) and not (t in ('number','integer') and type(value) is bool)
                      for t in kinds), at + ': expected ' + str(typ))
    else:
        manual.append(at + ': inspect type/meaning')
    if 'enum' in rule:
        L.require(any(type(value)==type(x) and x==value for x in rule['enum']), at + ': outside enum')
    if value is None:
        return
    if rule.get('format') in ('path','file') or typ in ('file','path') or re.search(r'(_path|_file)$', at):
        artifact(base, value)
    if isinstance(value,dict):
        props = rule.get('properties',{})
        required = set(props)
        if isinstance(rule.get('required'), list):
            required.update(rule['required'])
        L.require(required <= value.keys(), at + ': missing ' + str(sorted(required-value.keys())))
        if rule.get('additionalProperties') is False:
            allowed = set(props) | ({'case_id'} if at=='result' else set())
            L.require(not value.keys()-allowed, at + ': unexpected fields')
        for key in required:
            check(value[key], props.get(key,{}), base, at + '.' + key, manual)
    if isinstance(value,list) and 'items' in rule:
        for i,x in enumerate(value):
            check(x, rule['items'], base, f'{at}[{i}]', manual)


def bind(obj, q, base):
    if isinstance(obj, list):
        return [bind(x,q,base) for x in obj]
    if not isinstance(obj,dict):
        L.require(type(obj) not in (int,float), 'numeric literal: bind counts via $quality; other numbers require $literal with evidence')
        return obj
    if set(obj)=={'$literal','evidence'}:
        L.require(type(obj['$literal']) in (int,float) and isinstance(obj['evidence'],str) and obj['evidence'].strip(),
                  'non-QC numeric literal needs evidence')
        return obj['$literal']
    if set(obj)=={'$quality'}:
        L.require(isinstance(obj['$quality'],list) and obj['$quality'], 'quality path must be a nonempty list')
        value=q
        for key in obj['$quality']:
            value=value[key]
        return value
    if set(obj)=={'$file'}:
        return artifact(base,obj['$file'])
    L.require(not any(k.startswith('$') for k in obj), 'unknown binding instruction')
    return {k:bind(v,q,base) for k,v in obj.items()}


def preflight(case, path):
    plan = read(path)
    L.validate(plan)
    L.require(plan['case_id']==str(case['case_id']), 'case_id differs from plan')
    names = list(schema(case['output_contract']).get('properties',{}))
    for col,rule in plan['fields'].items():
        if rule['kind'] != 'number':
            continue
        selected = [rule['metric']] if 'metric' in rule else plan['profiles']
        for m in selected:
            p = plan['profiles'][m]
            L.require('unit_column' in rule or 'source_unit' in p or p.get('inline') or not p['unit'],
                      f'{col}/{m}: unit source not configured')
            L.require(not (p.get('tokens',{}).keys() & rule.get('tokens',{}).keys()),
                      f'{col}/{m}: duplicate token rules')
    counts = {}
    for s in plan['sources']:
        _, cols, rows = L.read_table((path.parent / s['path']).read_bytes(),s)
        L.require(set(cols)==set(plan['fields']), s['id'] + ': header mismatch')
        counts[s['id']] = len(rows)
    return dict(contract_fields=names, sources=counts, keys=plan['key'], profiles=list(plan['profiles']))


def complete(case, folder, template=None):
    q = views(folder)
    L.require(q['case_id']==str(case['case_id']), 'wrong case_id for audit')
    saved = folder / 'bindings.json'
    target = folder / 'result.json'
    if template is not None:
        L.require(not target.exists() and not saved.exists(), 'refusing to overwrite delivery')
    mapping = read(template or saved)
    result = bind(mapping,q,folder)
    L.require(isinstance(result,dict) and 'case_id' not in result, 'case_id supplied automatically')
    result = {'case_id':case['case_id'], **result}
    manual = []
    if '"$literal"' in L.js(mapping):
        manual.append('independently verify all numbers marked $literal')
    check(result,schema(case['output_contract']),folder,'result',manual)
    if template is not None:
        L.dump(saved, mapping)
        L.dump(target, result)
    actual = read(target)
    check(actual,schema(case['output_contract']),folder,'result',[])
    L.require(L.js(actual)==L.js(result), 'result differs from bindings and recomputed counts')
    return dict(case_id=case['case_id'], status='manual_review' if manual else 'checked',
                qc=q['status'], fields=list(actual), manual=manual, source_count=q['input']['rows'])


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    subs = p.add_subparsers(dest='cmd',required=True)
    for op, fields in [('preflight','case plan'), ('run','case plan folder'),
                       ('finish','case folder template'), ('verify','case folder')]:
        sub = subs.add_parser(op)
        for name in fields.split():
            sub.add_argument(name,type=Path)
    a=p.parse_args(argv)
    try:
        case=read(a.case)
        if a.cmd in ('run','preflight'):
            result=preflight(case,a.plan)
            if a.cmd=='run':
                a.folder.mkdir(parents=True,exist_ok=True)
                L.require(not any((a.folder / name).exists() for name in ('audit','result.json','bindings.json','report.md')),
                          'use a fresh delivery directory')
                L.build(a.plan,a.folder / 'audit')
                q=views(a.folder,True)
                result.update(qc=q['status'], rows={k:q[k]['rows'] for k in ('input','kept','hold','drop')},
                              issues=q['issue_records'], pending=q['pending_cells'])
        else:
            result=complete(case,a.folder,getattr(a,'template',None))
        print(L.js(result))
        return 0
    except (OSError,ValueError,ArithmeticError,TypeError,LookupError,AttributeError,csv.Error,re.error) as exc:
        print(L.js(dict(status='missing_material' if isinstance(exc,FileNotFoundError) else 'failed',
                        error=type(exc).__name__, reason=str(exc))),file=sys.stderr)
        return 2


if __name__=='__main__':
    raise SystemExit(main())
