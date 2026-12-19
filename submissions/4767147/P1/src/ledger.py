"""Reconcile transcribed aggregate tables. Python 3.10+, standard library only."""
import argparse
import csv
import datetime as dt
from decimal import Decimal, localcontext
import hashlib
import io
import json
from pathlib import Path
import platform
import re
import sys
import unicodedata
from collections import Counter, defaultdict


VERSION = '1.0'
ABSENT = {'missing', 'not_reported', 'not_applicable', 'not_detected'}
MARKS = ABSENT | {'censored', 'invalid'}
POINTS = {'number', 'zero', 'warning'}
UNCERTAIN = {'invalid', 'warning', 'unresolved'}
TRANSFORMS = {'strip', 'spaces', 'digits', 'minus', 'casefold', 'upper', 'nfc'}
DIGITS = str.maketrans('０１２３４５６７８９．＋－，', '0123456789.+-,')
NUMBER = r'[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?'


def require(test, why):
    if not test:
        raise ValueError(why)


def unique(items):
    result = {}
    for key, value in items:
        require(key not in result, f'duplicate JSON key: {key}')
        result[key] = value
    return result


def loads(s):
    return json.loads(s, object_pairs_hook=unique)


def js(obj):
    return json.dumps(obj, ensure_ascii=False, allow_nan=False, separators=(',', ':'))


def digest(data):
    return hashlib.sha256(data).hexdigest()


def dec(token):
    require(isinstance(token, str) and len(token) <= 512 and re.fullmatch(NUMBER, token),
            f'expected a decimal string: {str(token)[:64]!r}')
    value = Decimal(token)
    require(abs(value.as_tuple().exponent) <= 512, 'decimal exponent exceeds supported range')
    return value


def decimal_text(x):
    return format(x, 'f')


def spec(obj, keys, where, required=''):
    require(isinstance(obj, dict), f'{where}: expected object')
    extra = obj.keys() - set(keys.split())
    absent = set(required.split()) - obj.keys()
    require(not extra and not absent, f'{where}: unknown {sorted(extra)}, missing {sorted(absent)}')
    for k in ('evidence', 'id', 'case_id', 'path', 'metric', 'metric_by', 'unit_column', 'format'):
        if k in obj:
            require(isinstance(obj[k], str) and obj[k].strip(), f'{where}: empty {k}')
    for k in ('aliases', 'tokens', 'rename'):
        if k in obj:
            require(isinstance(obj[k], dict) and all(isinstance(v, str) for v in obj[k].values()),
                    f'{where}: {k} requires a string map')
    require(set(obj.get('tokens', {}).values()) <= MARKS, f'{where}: unknown token class')
    require(not (obj.get('tokens', {}).keys() & obj.get('aliases', {}).keys()),
            f'{where}: token/alias collision')
    for k in ('whole', 'inline', 'required', 'censor'):
        if k in obj:
            require(type(obj[k]) is bool, f'{where}: {k} must be boolean')


def names(items, context, allow_empty=False):
    require(isinstance(items, list) and (items or allow_empty) and
            all(isinstance(x, str) and x.strip() for x in items) and len(set(items)) == len(items),
            f'{context}: expected distinct nonblank names')
    return set(items)


def validate(plan):
    spec(plan, 'case_id sources evidence key dedup exclude fields profiles relations repairs', 'plan',
         'case_id sources evidence key dedup fields profiles')
    require(isinstance(plan['sources'], list) and plan['sources'], 'missing sources')
    for source in plan['sources']:
        spec(source, 'id path encoding delimiter rename', 'source', 'id path')
    names([s['id'] for s in plan['sources']], 'source ids')
    fields, profiles = plan['fields'], plan['profiles']
    require(isinstance(fields, dict) and isinstance(profiles, dict), 'expected fields/profiles maps')
    cols = names(list(fields), 'fields')
    names(list(profiles), 'profiles', True)
    keys = names(plan['key'], 'key', True)
    exclude = names(plan.get('exclude', []), 'exclude', True)
    require(keys <= cols and exclude <= cols - keys, 'key/exclude conflict or undeclared column')
    require(plan['dedup'] in ('collapse', 'hold', 'retain') and (keys or plan['dedup'] == 'retain'),
            'dedup requires key or explicit retain')
    unit_bindings = []
    for col, rule in fields.items():
        kind = rule.get('kind')
        specific = {'text': 'aliases allowed pattern', 'unit': 'aliases', 'date': 'format',
                    'number': 'metric metric_by unit_column'}
        require(kind in specific, f'{col}: unknown kind')
        spec(rule, 'kind evidence normalize tokens required ' + specific[kind], col, 'kind evidence')
        transforms = names(rule.get('normalize', []), col, True)
        require(transforms <= TRANSFORMS, f'{col}: unknown transform')
        if 'allowed' in rule:
            names(rule['allowed'], col)
        if 'pattern' in rule:
            re.compile(rule['pattern'])
        if kind == 'date':
            fmt = rule.get('format', '')
            require(all(t in fmt for t in ('%Y', '%m', '%d')) and '%' not in
                    re.sub('%[Ymd]', '', fmt), f'{col}: supply year/month/day only')
        if kind == 'number':
            require(('metric' in rule) != ('metric_by' in rule), f'{col}: choose metric or metric_by')
            if 'metric_by' in rule:
                require(fields[rule['metric_by']]['kind'] == 'text', f'{col}: metric_by requires text')
            else:
                require(rule['metric'] in profiles, f'{col}: undeclared profile')
            if 'unit_column' in rule:
                unit_bindings.append(rule['unit_column'])
            require(col not in exclude, 'never exclude numeric content from comparisons')
    require(names(unit_bindings, 'unit bindings', True) ==
            {k for k, v in fields.items() if v['kind'] == 'unit'}, 'bind every unit column exactly once')
    for metric, p in profiles.items():
        spec(p, 'evidence unit factors source_unit inline tokens decimal group whole low high warn_low '
             'warn_high censor', metric, 'evidence unit factors')
        target, factors = p['unit'], p['factors']
        require(isinstance(target, str) and isinstance(factors, dict) and target in factors,
                f'{metric}: missing target unit')
        require(all(dec(f) > 0 for f in factors.values()) and dec(factors[target]) == 1,
                f'{metric}: positive factors and identity target required')
        if 'source_unit' in p:
            require(p['source_unit'] in factors, f'{metric}: source_unit not in factors')
        radix, sep = p.get('decimal', '.'), p.get('group', '')
        require(radix in ('.', ',') and sep in ('', '.', ',', ' ', '\u00a0', '\u202f', "'") and
                radix != sep, f'{metric}: ambiguous separators')
        bounds = [dec(p[t]) for t in ('low', 'warn_low', 'warn_high', 'high') if t in p]
        require(bounds == sorted(bounds), f'{metric}: inconsistent bounds')
    require(isinstance(plan.get('repairs', []), list), 'repairs must be a list')
    seen = set()
    for fix in plan.get('repairs', []):
        attrs = 'source record field raw decoded evidence'
        spec(fix, attrs, 'repair', attrs)
        key = fix['source'], fix['record'], fix['field']
        require(key not in seen and fix['source'] in {s['id'] for s in plan['sources']} and
                type(fix['record']) is int and fix['record'] >= 1 and fields[fix['field']]['kind'] == 'number'
                and all(isinstance(fix[k], str) for k in ('raw', 'decoded')), 'invalid repair locator')
        seen.add(key)
    require(isinstance(plan.get('relations', []), list), 'relations must be a list')
    for rel in plan.get('relations', []):
        spec(rel, 'left op right evidence action', 'relation', 'left op right evidence action')
        require(all(fields[rel[t]]['kind'] == 'number' for t in ('left', 'right')) and
                rel['op'] in ('<', '<=', '=', '>=', '>') and rel['action'] in ('warn', 'hold'),
                'invalid relation')


def read_table(data, src):
    delim = src.get('delimiter', ',')
    require(delim in (',', ';', '\t', '|'), 'unsupported delimiter')
    text = data.decode(src.get('encoding', 'utf-8-sig'), errors='strict')
    require('\x00' not in text, 'NUL in source; check encoding or damage')
    reader = csv.reader(io.StringIO(text, newline=''), delimiter=delim, strict=True)
    header = next(reader, [])
    names(header, 'empty source or invalid header')
    rename = src.get('rename', {})
    require(rename.keys() <= set(header), 'rename source not in header')
    cols = [rename.get(h, h) for h in header]
    names(cols, 'renamed header')
    rows = []
    previous = reader.line_num
    for record, values in enumerate(reader, 1):
        require(len(values) == len(cols), f'{src["id"]} record {record}, ends at line {reader.line_num}: '
                f'{len(cols)} columns expected; got {len(values)}')
        rows.append((dict(zip(cols, values)), dict(source=src['id'], record=record,
                     lines=[previous + 1, reader.line_num])))
        previous = reader.line_num
    return header, cols, rows


def normalize(token, rule, steps):
    for name in rule.get('normalize', []):
        value = {'strip': str.strip, 'spaces': lambda s: ' '.join(s.split()),
                 'digits': lambda s: s.translate(DIGITS), 'minus': lambda s: s.replace('−', '-'),
                 'casefold': str.casefold, 'upper': str.upper,
                 'nfc': lambda s: unicodedata.normalize('NFC', s)}[name](token)
        if value != token:
            steps.append([name, value])
            token = value
    return token


def finish(cell, state, value='', code=None):
    cell.update(state=state, value=value)
    if code:
        cell['codes'].append(code)
    if cell['raw'] != value and not cell['codes']:
        cell['codes'].append('format')
    cell['steps'].append([state, value])
    return cell


def tokenize(cell, *rules):
    text = cell['token']
    if not text.strip():
        finish(cell, 'missing', code='blank')
        return None
    for rule in rules:
        if text in rule.get('tokens', {}):
            cls = rule['tokens'][text]
            finish(cell, cls, code='token_' + cls)
            return None
        if text in rule.get('aliases', {}):
            text = rule['aliases'][text]
            cell['steps'].append(['alias', text])
            cell['codes'].append('alias')
            break
    if any(c in text for c in ('\ufffd', '\ufeff', '\u200b')) or not text.strip():
        finish(cell, 'unresolved', code='suspect_encoding')
        return None
    return text


def simple(cell, rule):
    text = tokenize(cell, rule)
    if text is None:
        return
    if rule['kind'] == 'date':
        try:
            iso = dt.datetime.strptime(text, rule['format']).date().isoformat()
        except ValueError:
            return finish(cell, 'invalid', code='date_syntax')
        return finish(cell, 'date', iso)
    if ('allowed' in rule and text not in rule['allowed']) or ('pattern' in rule and
            not re.fullmatch(rule['pattern'], text)):
        return finish(cell, 'invalid', code='domain')
    return finish(cell, 'text', text)


def parse_measure(text, p):
    # Consume a complete locale-aware number; never delete punctuation indiscriminately.
    radix = re.escape(p.get('decimal', '.'))
    sep = re.escape(p.get('group', ''))
    integer = rf'(?:[0-9]{{1,3}}(?:{sep}[0-9]{{3}})+|[0-9]+)' if sep else '[0-9]+'
    mantissa = rf'(?:{integer}(?:{radix}[0-9]*)?|{radix}[0-9]+)'
    pattern = rf'(<=|>=|<|>|≤|≥)?\s*([+-]?{mantissa}(?:[eE][+-]?[0-9]+)?)(.*)'
    m = re.fullmatch(pattern, text)
    require(m, 'numeric syntax')
    op, token, suffix = m.groups()
    require(not op or p.get('censor', False), 'censor not authorized')
    require(not suffix or p.get('inline', False), 'unexpected trailing characters')
    if sep:
        token = token.replace(p['group'], '')
    return op, dec(token.replace(p.get('decimal', '.'), '.')), suffix.strip()


def repair_glyph(cell, text, p, fix):
    require(cell['raw'] == fix['raw'], 'repair raw mismatch')
    require(text is not None and not re.match(r'\s*[<>≤≥]', text), 'protected token or bound')
    try:
        parse_measure(text, p)
    except (ValueError, ArithmeticError):
        pass
    else:
        raise ValueError('protected numeric value')
    decoded = fix['decoded']
    # Only punctuation/spacing faults. Do not change signs, digits, letters or units.
    signature = lambda s: re.sub(r'[.,·，．\s]', '', s)
    require(signature(text) == signature(decoded) and decoded not in p.get('tokens', {}),
            'protected digits, sign or unit')
    op, _, suffix = parse_measure(decoded, p)
    require(not op and not suffix, 'protected bound or unit')
    cell['steps'].append(['storage_repair', decoded, fix['evidence']])
    cell['codes'].append('storage_repair')
    return decoded


def measure(cell, rule, row, profiles, fix):
    metric = rule.get('metric') or row[rule['metric_by']]['value']
    cell['metric'] = metric
    unit_cell = row.get(rule.get('unit_column'))
    if unit_cell is not None:
        unit_cell['for_metric'] = metric
    p = profiles.get(metric)
    if p is None:
        require(not fix, 'protected unknown metric')
        if unit_cell is not None:
            finish(unit_cell, 'unresolved', code='unknown_metric')
        tokenize(cell, rule)
        if 'state' not in cell:
            finish(cell, 'unresolved', code='unknown_metric')
        else:
            cell['codes'].append('unknown_metric')
        return
    cell.update(target=p['unit'], qc_evidence=p['evidence'])
    text = tokenize(cell, p, rule)
    if fix:
        require(fix['decoded'] not in rule.get('tokens', {}), 'protected field token')
        text = repair_glyph(cell, text, p, fix)
    parsed = None
    suffix = ''
    if text is not None:
        try:
            op, x, suffix = parsed = parse_measure(text, p)
            cell['steps'].append(['parse', op, str(x), suffix])
        except (ValueError, ArithmeticError):
            finish(cell, 'invalid', code='number_syntax')

    # An explicit unit column is authoritative; no implicit fallback for blanks.
    if unit_cell is not None:
        unit = tokenize(unit_cell, unit_cell.pop('_rule'))
    else:
        unit = p.get('source_unit')
        if unit is None and not suffix and p['unit'] == '':
            unit = ''
    factors = p['factors']
    failure = None
    if suffix and suffix not in factors:
        failure = 'unknown_inline_unit'
    elif suffix and unit is None and unit_cell is None:
        unit = suffix
    elif unit not in factors:
        failure = 'unit_missing' if unit is None else 'unit_unknown'
    elif suffix and dec(factors[unit]) != dec(factors[suffix]):
        failure = 'unit_conflict'
    cell['source_unit'] = unit
    if failure:
        if unit_cell is not None and 'state' not in unit_cell:
            finish(unit_cell, 'unresolved', code=failure)
        if parsed:
            finish(cell, 'unresolved', code=failure)
        elif failure != 'unit_missing':
            cell['codes'].append(failure)
        return
    if unit_cell is not None:
        finish(unit_cell, 'unit', p['unit'], 'unit_map' if unit != p['unit'] else None)
    if not parsed:
        return
    factor = dec(factors[unit])
    with localcontext() as ctx:
        ctx.prec = len(x.as_tuple().digits) + len(factor.as_tuple().digits) + 2
        y = x if factor == 1 else x * factor
    cell.update(factor=factors[unit], candidate=decimal_text(y))
    cell['steps'].append(['scale', unit, factors[unit], p['unit'], decimal_text(y)])
    if unit != p['unit']:
        cell['codes'].append('unit_convert')
    if op:
        cell['bound'] = [op, decimal_text(y)]
        return finish(cell, 'censored', code='limit')
    if p.get('whole') and y != y.to_integral_value():
        cell['codes'].append('not_whole')
    if ('low' in p and y < dec(p['low'])) or ('high' in p and y > dec(p['high'])):
        cell['codes'].append('out_of_bounds')
    if {'not_whole', 'out_of_bounds'}.intersection(cell['codes']):
        return finish(cell, 'invalid')
    if ('warn_low' in p and y < dec(p['warn_low'])) or ('warn_high' in p and y > dec(p['warn_high'])):
        return finish(cell, 'warning', decimal_text(y), 'review_range')
    return finish(cell, 'number' if y else 'zero', decimal_text(y))


def canonical(c):
    if c['state'] in POINTS:
        return ('point', Decimal(c['value']), c['target'])
    if 'bound' in c:
        return ('bound', c['bound'][0], Decimal(c['bound'][1]), c['target'])
    if not c['value']:
        return (c['state'], c['raw'], c.get('source_unit'))
    return (c['state'], c['value'])


def assess(plan, records):
    fields = plan['fields']
    groups = defaultdict(list)
    repairs = {(f['source'], f['record'], f['field']): f for f in plan.get('repairs', [])}
    rows = []
    for i, (raw, loc) in enumerate(records, 1):
        cells = {}
        for col, rule in fields.items():
            c = cells[col] = dict(raw=raw[col], steps=[], codes=[], evidence=rule['evidence'])
            c['token'] = normalize(raw[col], rule, c['steps'])
            if rule['kind'] == 'unit':
                c['_rule'] = rule
            elif rule['kind'] != 'number':
                simple(c, rule)
        for col, rule in fields.items():
            if rule['kind'] == 'number':
                fix = repairs.pop((loc['source'], loc['record'], col), None)
                measure(cells[col], rule, cells, plan['profiles'], fix)
        row = dict(id=i, **loc, cells=cells, key=[cells[k]['value'] for k in plan['key']],
                   action='keep', reasons=[], relations=[], group=None, survivor=None)
        rows.append(row)
        for col, c in cells.items():
            c.pop('_rule', None)
            if not c['value'] and (col in plan['key'] or fields[col].get('required')):
                row['reasons'].append(('key:' if col in plan['key'] else 'required:') + col)
                row['action'] = 'hold'
        for n, r in enumerate(plan.get('relations', [])):
            left, right = cells[r['left']], cells[r['right']]
            if left['state'] not in POINTS or right['state'] not in POINTS:
                status = 'not_evaluable'
            elif left['target'] != right['target']:
                status = 'unit_mismatch'
            else:
                x, y = Decimal(left['value']), Decimal(right['value'])
                passed = {'<': x < y, '<=': x <= y, '=': x == y, '>=': x >= y, '>': x > y}[r['op']]
                status = 'pass' if passed else 'fail'
            row['relations'].append(status)
            if status != 'pass':
                row['reasons'].append(f'relation[{n}]:{status}')
                if status in ('fail', 'unit_mismatch') and r['action'] == 'hold':
                    row['action'] = 'hold'
        if plan['key'] and all(row['key']):
            groups[tuple(canonical(cells[k]) for k in plan['key'])].append(row)

    require(not repairs, 'repair locator missing from input')
    comparison = [k for k in fields if k not in plan.get('exclude', [])]
    for members in groups.values():
        if len(members) < 2:
            continue
        differences = [k for k in comparison if len({canonical(m['cells'][k]) for m in members}) > 1]
        invalid_group = any(m['action'] == 'hold' for m in members)
        first = members[0]['id']
        for pos, m in enumerate(members):
            m.update(group=first, differences=differences)
            if differences or invalid_group or plan['dedup'] == 'hold':
                m['action'] = 'hold'
                reason = 'conflicting_key' if differences else 'duplicate_held'
            elif plan['dedup'] == 'collapse':
                m.update(survivor=first, action='drop' if pos else 'keep')
                reason = 'equivalent_duplicate' if pos else 'representative'
            else:
                reason = 'duplicate_retained'
            m['reasons'].append(reason)
    return rows


def json_lines(path, records):
    with path.open('x', encoding='utf-8', newline='\n') as out:
        for item in records:
            out.write(js(item) + '\n')


def events(rows):
    for row in rows:
        link = {k: row[k] for k in ('id', 'source', 'record', 'action')}
        for col, cell in row['cells'].items():
            if cell['codes']:
                yield dict(**link, field=col, **cell)
        if row['reasons']:
            yield dict(**link, field=None, key=row['key'], group=row['group'],
                       codes=row['reasons'], survivor=row['survivor'], differences=row.get('differences', []))


def matrix(plan, rows, kind):
    yield list(plan['fields'])
    for row in rows:
        if row['action'] == 'keep':
            yield [row['cells'][k][kind] for k in plan['fields']]


def export(plan, rows, out):
    n = 0
    for r in rows:
        if r['action'] == 'keep':
            n += 1
            r['clean_record'] = n
        else:
            r['clean_record'] = None
    json_lines(out / 'ledger.jsonl', rows)
    json_lines(out / 'issues.jsonl', events(rows))
    json_lines(out / 'quarantine.jsonl', (r for r in rows if r['action'] == 'hold'))
    for name, kind in [('clean', 'value'), ('states', 'state')]:
        with (out / (name + '.csv')).open('x', encoding='utf-8', newline='') as f:
            csv.writer(f).writerows(matrix(plan, rows, kind))


def load_lines(path):
    with path.open(encoding='utf-8') as f:
        return [loads(line) for line in f]


def load_matrix(path):
    with path.open(encoding='utf-8', newline='') as f:
        return list(csv.reader(f, strict=True))


def counts(entries):
    states = Counter(c['state'] for c in entries)
    n = len(entries)
    missing = sum(states[t] for t in ABSENT)
    return dict(n=n, states=dict(states), missing=missing, missing_fraction=[missing, n] if n else None,
                empty=sum(c['value'] == '' for c in entries), changed=sum(c['raw'] != c['value'] for c in entries),
                flagged=sum(bool(c['codes']) for c in entries),
                codes=dict(Counter(code for c in entries for code in c['codes'])),
                pending=sum(c['state'] in UNCERTAIN or 'unknown_metric' in c['codes'] for c in entries))


def summarize(plan, rows, issues):
    report = {}
    for scope in ('input', 'kept', 'hold', 'drop'):
        subset = [r for r in rows if scope == 'input' or r['action'] == ('keep' if scope == 'kept' else scope)]
        cols = {col: counts([r['cells'][col] for r in subset]) for col in plan['fields']}
        metrics = defaultdict(list)
        for r in subset:
            for c in r['cells'].values():
                if 'metric' in c:
                    metrics[c['metric']].append(c)
        report[scope] = dict(rows=len(subset), fields=cols,
                             metrics={m: counts(cs) for m, cs in metrics.items()})
    groups = {r['group'] for r in rows if r['group'] is not None}
    conflicts = {r['group'] for r in rows if 'conflicting_key' in r['reasons']}
    flags = Counter(code for e in issues for code in e['codes'])
    by_source = {s['id']: dict(Counter(r['action'] for r in rows if r['source'] == s['id']))
                 for s in plan['sources']}
    pending = sum(v['pending'] for v in report['input']['fields'].values())
    empty = [k for k, v in report['input']['fields'].items() if v['n'] and v['missing'] == v['n']]
    review = bool(not rows or report['hold']['rows'] or pending or empty or
                  any(not v for v in by_source.values()) or any(k.startswith('relation[') for k in flags))
    return dict(case_id=plan['case_id'], status='review' if review else 'processed', **report,
                sources=by_source, all_missing_fields=empty, pending_cells=pending,
                duplicate_groups=len(groups), conflicting_groups=len(conflicts),
                group_members=sum(r['group'] is not None for r in rows),
                issue_records=len(issues), affected_rows=len({e['id'] for e in issues}),
                issue_counts=dict(flags))


def reconcile(plan, records, out, replay=False):
    rows = load_lines(out / 'ledger.jsonl')
    require(len(rows) == len(records), 'input/ledger count mismatch')
    n = 0
    for i, (r, (raw, loc)) in enumerate(zip(rows, records), 1):
        require(r['id'] == i and all(r[k] == v for k, v in loc.items()) and
                {k: c['raw'] for k, c in r['cells'].items()} == raw, f'lineage mismatch row {i}')
        require(r['action'] in ('keep', 'hold', 'drop'), 'invalid disposition')
        n += int(r['action'] == 'keep')
        require(r['clean_record'] == (n if r['action'] == 'keep' else None), 'clean record index mismatch')
    if replay:
        for a, b in zip(rows, assess(plan, records)):
            require(a == dict(b, clean_record=a['clean_record']), f'replay mismatch at {a["id"]}')
    clean = load_matrix(out / 'clean.csv')
    states = load_matrix(out / 'states.csv')
    require(clean == list(matrix(plan, rows, 'value')) and states == list(matrix(plan, rows, 'state')),
            'clean values or states disagree with ledger')
    issues = load_lines(out / 'issues.jsonl')
    require(issues == list(events(rows)), 'issue record mismatch')
    require(load_lines(out / 'quarantine.jsonl') == [r for r in rows if r['action'] == 'hold'], 'hold mismatch')
    report = summarize(plan, rows, issues)
    require(sum(report[t]['rows'] for t in ('kept', 'drop', 'hold')) == len(records), 'row partition')
    kept = report['kept']
    field_issues = Counter(e['field'] for e in issues if e['field'] is not None)
    for i, k in enumerate(clean[0]):
        require(kept['fields'][k]['empty'] == sum(r[i] == '' for r in clean[1:]) and
                kept['fields'][k]['states'] == Counter(r[i] for r in states[1:]) and
                report['input']['fields'][k]['flagged'] == field_issues[k], f'column mismatch {k}')
    metric_positions = Counter()
    metric_states = defaultdict(Counter)
    field_pos = {k: i for i, k in enumerate(clean[0])}
    for rr, ss in zip(clean[1:], states[1:]):
        for k, rule in plan['fields'].items():
            if rule['kind'] == 'number':
                metric = rule.get('metric') or rr[field_pos[rule['metric_by']]]
                j = field_pos[k]
                metric_positions[metric] += 1
                metric_states[metric][ss[j]] += 1
                require(bool(rr[j]) == (ss[j] in POINTS), f'point/blank mismatch: {k}')
    require({m: v['n'] for m, v in kept['metrics'].items()} == metric_positions and
            all(v['states'] == metric_states[m] for m, v in kept['metrics'].items()), 'metric mismatch')
    require(sum(v['n'] for v in report['input']['metrics'].values()) ==
            len(records) * sum(r['kind'] == 'number' for r in plan['fields'].values()), 'metric partition')
    return report


def get_data(plan, base, out, replay=False):
    records, sources = [], []
    for i, src in enumerate(plan['sources']):
        snap = f'raw-{i+1:03d}.bin'
        data = ((out / snap) if replay else base / src['path']).read_bytes()
        header, cols, rows = read_table(data, src)
        expected = plan['fields'].keys()
        require(set(cols) == expected, f'{src["id"]} unconfigured {set(cols)-expected}, absent {expected-set(cols)}')
        if not replay:
            (out / snap).write_bytes(data)
        sources.append(dict(id=src['id'], snapshot=snap, sha256=digest(data), header=header,
                            mapped=cols, records=len(rows)))
        records.extend(rows)
    return records, sources


def dump(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + '\n',
                    encoding='utf-8', newline='\n')


def hashes(out):
    return {p.name: digest(p.read_bytes()) for p in sorted(out.iterdir()) if p.is_file() and p.name != 'run.json'}


def build(plan_path, out):
    plan_bytes = plan_path.read_bytes()
    plan = loads(plan_bytes.decode('utf-8-sig'))
    validate(plan)
    out.mkdir(parents=True, exist_ok=False)
    (out / 'plan.json').write_bytes(plan_bytes)
    (out / 'ledger.py').write_bytes(Path(__file__).read_bytes())
    records, sources = get_data(plan, plan_path.parent, out)
    export(plan, assess(plan, records), out)
    report = reconcile(plan, records, out)
    dump(out / 'quality.json', report)
    manifest = dict(version=VERSION, python=platform.python_version(), case_id=plan['case_id'],
                    finished_utc=dt.datetime.now(dt.timezone.utc).isoformat(), seed=None,
                    sources=sources, checks='lineage, rows, fields, metrics, issues, hold', sha256=hashes(out))
    dump(out / 'run.json', manifest)
    return report


def verify(out):
    manifest = loads((out / 'run.json').read_text(encoding='utf-8'))
    plan = loads((out / 'plan.json').read_text(encoding='utf-8-sig'))
    validate(plan)
    records, sources = get_data(plan, None, out, replay=True)
    require(sources == manifest['sources'] and plan['case_id'] == manifest['case_id'], 'snapshot mismatch')
    report = reconcile(plan, records, out, replay=True)
    require(report == loads((out / 'quality.json').read_text(encoding='utf-8')), 'report mismatch')
    require(hashes(out) == manifest['sha256'] and digest(Path(__file__).read_bytes()) ==
            manifest['sha256']['ledger.py'], 'file set, bytes or engine changed')
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='action', required=True)
    scan = sub.add_parser('inspect')
    scan.add_argument('path', type=Path)
    scan.add_argument('--encoding', default='utf-8-sig')
    scan.add_argument('--delimiter', default=',', choices=[',', ';', '|', 'tab'])
    make = sub.add_parser('run')
    make.add_argument('plan', type=Path)
    make.add_argument('out', type=Path)
    check = sub.add_parser('verify')
    check.add_argument('out', type=Path)
    args = parser.parse_args(argv)
    try:
        if args.action == 'inspect':
            data = args.path.read_bytes()
            hdr, _, rows = read_table(data, dict(id='inspect', encoding=args.encoding,
                                      delimiter='\t' if args.delimiter == 'tab' else args.delimiter))
            summary = {}
            for k in hdr:
                freq = Counter(r[k] for r, loc in rows)
                summary[k] = dict(distinct=len(freq), blank=sum(n for t, n in freq.items() if not t.strip()),
                                  common=freq.most_common(5), rare=freq.most_common()[:-4:-1])
            print(js(dict(sha256=digest(data), records=len(rows), fields=summary)))
        else:
            r = build(args.plan, args.out) if args.action == 'run' else verify(args.out)
            print(js(dict(case_id=r['case_id'], status=r['status'], action=args.action,
                          counts={k: r[k]['rows'] for k in ('input', 'kept', 'drop', 'hold')},
                          issues=r['issue_records'], pending=r['pending_cells'])))
        return 0
    except (ValueError, ArithmeticError, KeyError, TypeError, OSError, csv.Error, LookupError,
            AttributeError, re.error) as exc:
        status = 'missing_material' if isinstance(exc, FileNotFoundError) else 'failed'
        print(js(dict(status=status, error=type(exc).__name__, reason=str(exc))), file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
