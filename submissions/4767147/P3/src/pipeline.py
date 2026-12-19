#!/usr/bin/env python3
"""One measured variable per run. See SKILL.md for the case-level contract."""
from __future__ import annotations

import argparse
import csv
import json
import math
import re
import shutil
import sqlite3
import sys
from collections import Counter, defaultdict
from contextlib import closing, contextmanager
from pathlib import Path
from xml.etree import ElementTree as ET

import ledger
import stats
import viz


def dump(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, allow_nan=False, indent=2) + '\n',
                    encoding='utf-8')


def table(path, fields, rows):
    with path.open('w', encoding='utf-8', newline='') as f:
        writer = csv.DictWriter(f, fields, extrasaction='ignore')
        writer.writeheader()
        writer.writerows(rows)


def error(exc):
    reason = exc.strerror if isinstance(exc, OSError) else str(exc)
    return {'type': type(exc).__name__, 'reason': reason}


@contextmanager
def step(log, sid, name):
    cid = log.begin_call(sid, name)
    facts = {}
    try:
        yield facts
    except Exception as exc:
        facts['error'] = error(exc)
        raise
    finally:
        state = 'failed' if 'error' in facts else facts.pop('status', 'ok')
        log.end_call(sid, cid, state, **facts)
        log.step(sid, name, state)


def sql_rows(path, query, source):
    # Static snapshots only. immutable avoids creating sidecars beside a read-only input.
    for suffix in ('-wal', '-journal'):
        side = Path(str(path) + suffix)
        if side.exists() and side.stat().st_size:
            raise ValueError('uncheckpointed database; request a consistent static backup')
    uri = path.resolve().as_uri() + '?mode=ro&immutable=1'
    with closing(sqlite3.connect(uri, uri=True)) as db:
        db.execute('PRAGMA query_only=ON')
        db.execute('PRAGMA trusted_schema=OFF')
        source['sqlite'] = sqlite3.sqlite_version
        source['schema'] = db.execute("SELECT name,sql FROM sqlite_master WHERE type IN "
                                      "('table','view') ORDER BY name").fetchall()
        allowed = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION,
                   sqlite3.SQLITE_RECURSIVE}
        db.set_authorizer(lambda op, *_: sqlite3.SQLITE_OK if op in allowed else sqlite3.SQLITE_DENY)
        cursor = db.execute(query)
        if not cursor.description:
            raise ValueError('expected one SELECT query')
        return [x[0] for x in cursor.description], list(cursor)


def load(a, source):
    source.update(ledger.file_facts(a.input))
    if not a.input.is_file():
        raise FileNotFoundError(2, 'input file not found')
    if a.table is not None or a.sql is not None:
        query = a.sql if a.sql is not None else 'SELECT * FROM "' + a.table.replace('"', '""') + '"'
        source.update(kind='sqlite', query=query, locator='1-based query result ordinal')
        names, rows = sql_rows(a.input, query, source)
    else:
        source.update(kind='csv', encoding=a.encoding, locator='1-based logical record after header')
        with a.input.open(encoding=a.encoding, newline='') as f:
            reader = csv.reader(f, strict=True)
            names, rows = next(reader, []), list(reader)
    source.update(columns=names, records=len(rows))
    if not names or len(set(names)) != len(names) or not all(c.strip() for c in names):
        raise ValueError('empty or duplicate header; use distinct column names or SQL aliases')
    with (a.out / 'raw.jsonl').open('w', encoding='utf-8') as f:
        for i, row in enumerate(rows, 1):
            if len(row) != len(names):
                raise ValueError(f'record {i}: expected {len(names)} cells, got {len(row)}')
            f.write(json.dumps(dict(zip(names, row)), ensure_ascii=False, allow_nan=False) + '\n')
    if not rows:
        raise ValueError('empty table or query result')
    if ledger.sha256_file(a.input) != source['sha256']:
        raise ValueError('input changed during read')
    return names, rows


def clean(a, names, rows):
    for col in [a.value, a.group, *a.key]:
        if col is not None and col not in names:
            raise ValueError(f'unknown column: {col!r}; check source.columns')
    if a.value == a.group:
        raise ValueError('measurement and grouping columns must differ')
    missing = {'', *a.missing}
    audit, seen, keys = [], {}, {}
    groups = defaultdict(list)
    for i, cells in enumerate(rows, 1):
        row = dict(zip(names, cells))
        flags, reasons = [], []
        def text(col):
            return '' if row[col] is None else str(row[col]).strip()
        label = text(a.group) if a.group else 'all'
        if a.group and label in missing:
            reasons.append('missing_group')
        raw = text(a.value)
        value = None
        if raw in missing:
            reasons.append('missing_value')
        else:
            try:
                if not re.fullmatch(r'[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?',raw):
                    raise ValueError('unexpected numeric syntax')
                value = float(raw)
                if not math.isfinite(value):
                    raise ValueError
            except ValueError:
                value = None
                reasons.append('invalid_number')
        first = seen.setdefault(tuple(cells), i)
        if first != i:
            flags.append('exact_repeat')
            if a.deduplicate:
                reasons.append('drop_repeat')
        key = tuple(text(k) for k in a.key)
        if key:
            if any(k in missing for k in key):
                flags.append('missing_key')
            elif keys.setdefault(key, first) != first:
                flags.append('key_conflict')
        record = dict(row=i, group=label, value=value, keep=not reasons,
                      repeats=first if first != i else '', flags=flags, reasons=reasons)
        audit.append(record)
        if not reasons:
            groups[label].append(record)
    bounds = {}
    for label, members in groups.items():
        b = stats.iqr_bounds([r['value'] for r in members])
        bounds[label] = b
        for r in members:
            if not b['lower'] <= r['value'] <= b['upper']:
                r['flags'].append('outside_iqr')
    counts = Counter(tag for r in audit for tag in r['flags'] + r['reasons'])
    kept = [r for r in audit if r['keep']]
    for r in audit:
        for field in ('flags', 'reasons'):
            r[field] = ';'.join(r[field])
    table(a.out / 'audit.csv', 'row group value keep repeats flags reasons'.split(), audit)
    table(a.out / 'clean.csv', 'row group value flags'.split(), kept)
    quality = dict(total=len(rows), kept=len(kept), excluded=len(rows) - len(kept),
                   issues=dict(counts), bounds=bounds)
    dump(a.out / 'quality.json', quality)
    return groups, quality


def analyse(a, groups, result):
    data = {g: [m['value'] for m in members] for g, members in groups.items()}
    if not data:
        raise ValueError('no eligible rows; inspect audit.csv and the measurement definition')
    summaries, numbers = [], {}
    for i, (g, vals) in enumerate(data.items(), 1):
        metrics = stats.describe(vals, include_diagnostics=False)
        metrics['sum'] = math.fsum(vals)
        ref = f'G{i}'
        summaries.append(dict(id=ref, group=g, **metrics))
        numbers[ref] = dict(group=g, column=a.value, unit=a.unit, source='raw.jsonl',
                            rows=[m['row'] for m in groups[g]], metrics=metrics)
    result['summary'] = summaries
    table(a.out / 'summary.csv', list(summaries[0]), summaries)
    dump(a.out / 'numbers.json', numbers)
    if not a.test:
        return
    try:
        if not a.independent:
            raise stats.StatsError('independent sampling not confirmed')
        if len(data) < 2 or min(map(len, data.values())) < 2:
            raise stats.StatsError('need at least two groups with n >= 2 each')
        if len({x for vals in data.values() for x in vals}) == 1:
            raise stats.StatsError('all observations tied; no group test')
        if a.test == 'welch':
            test = stats.welch_t(*data.values()) if len(data) == 2 else stats.welch_anova(data)
        else:
            test = stats.mann_whitney(*data.values()) if len(data) == 2 else stats.kruskal_wallis(data)
        result['inference'] = dict(test, order=list(data), source='numbers.json',
                                   normality={g: stats.normality_shapiro(v) for g, v in data.items()})
        result['uncertainty'].append('Single unadjusted test; check sampling, distribution and small-n limitations.')
    except stats.StatsError as exc:
        result['status'] = 'partial'
        result['uncertainty'].append(str(exc))
        result['inference'] = {'status': 'not_estimable', 'reason': str(exc)}
    dump(a.out / 'inference.json', result['inference'])


def report(a, result):
    q = result['quality']
    rows = result['summary']
    measure = f'{a.value} ({a.unit})' if a.unit else a.value
    categories = [r['group'] for r in rows]
    series = [{'name': 'mean', 'values': [r['mean'] for r in rows]}]
    show_sd = all(r['sd'] is not None for r in rows)
    if show_sd:
        series[0]['errors'] = [r['sd'] for r in rows]
    svg = viz.bar_chart(categories, series, title='Mean by group' if a.group else 'Overall mean',
                        ylabel=measure, xlabel=a.group or '', width=max(760, 120 + 165 * len(rows)),
                        error_kind='sample SD' if show_sd else 'none')
    ET.fromstring(svg)
    (a.out / 'means.svg').write_text(svg, encoding='utf-8')
    lines = [f'# {measure}', '', f"{q['kept']} of {q['total']} records retained, {q['excluded']} excluded.",
             'Issue counts (can overlap): ' + json.dumps(q['issues']), '',
             '| Ref | Group | n | Mean | Sample SD | Median |', '|---|---|---:|---:|---:|---:|']
    for r in rows:
        group = r['group'].replace('|', r'\|').replace('\n', ' ')
        sd = r['sd'] if r['sd'] is not None else 'undefined'
        lines.append(f"| {r['id']} | {group} | {r['n']} | {r['mean']} | {sd} | {r['median']} |")
    lines += ['', '![Group means](means.svg)',
              'Whiskers: +/- one sample SD, not CI.' if show_sd else 'No whiskers: at least one n < 2.',
              '', 'Refs: numbers.json -> raw.jsonl (1-based). Decisions: audit.csv; rules: rules.json.']
    if 'inference' in result:
        lines += ['', 'Test (group order as above):', '```json', json.dumps(result['inference']), '```']
    lines += ['', *result['uncertainty']]
    (a.out / 'report.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')


def run(a):
    a.out.mkdir(parents=True, exist_ok=False)
    log = ledger.Ledger(a.out)
    result = dict(case_id=a.case_id, run_id=log.run_id, status='ok', source={'path': a.input.name},
                  uncertainty=['No imputation or automatic unit conversion. IQR flags are not exclusions.'],
                  changes={})
    try:
        with step(log, 's01', 'freeze rules and code'):
            rules = {k: v for k, v in vars(a).items() if k not in ('out', 'input')}
            rules.update(missing_policy='NULL, stripped empty or exact token; omit missing group/value',
                         repeat_policy='all raw columns; keep first only if deduplicate',
                         outlier_policy='within retained group, outside Q1/Q3 +/- 1.5 IQR; flag only')
            dump(a.out / 'rules.json', rules)
            result['changes']['rules'] = 'rules.json'
            (a.out / 'code').mkdir()
            for name in ('ledger.py', 'stats.py', 'viz.py', 'pipeline.py', 'check_run.py'):
                shutil.copyfile(Path(__file__).with_name(name), a.out / 'code' / name)
        with step(log, 's02', 'read snapshot') as facts:
            names, rows = load(a, result['source'])
            facts.update(records=len(rows), columns=len(names))
        with step(log, 's03', 'audit and clean') as facts:
            groups, quality = clean(a, names, rows)
            result['changes']['row_decisions'] = 'audit.csv'
            result['quality'] = quality
            facts.update(kept=quality['kept'], excluded=quality['excluded'])
            if quality['issues']:
                result['uncertainty'].append('Review flagged records and overlapping exclusions in audit.csv.')
        with step(log, 's04', 'compute') as facts:
            analyse(a, groups, result)
            facts.update(groups=len(groups), status=result['status'])
        with step(log, 's05', 'render'):
            report(a, result)
    except Exception as exc:
        result.update(status='failed', error=error(exc))
        result['uncertainty'].append('Incomplete run; inspect failed step and retained artifacts before retrying.')
    result['steps'] = log.verify()['step_statuses']
    for sid in ('s01','s02','s03','s04','s05'):
        if sid not in result['steps']:
            log.step(sid,'not executed','skipped',reason='prior step failed')
            result['steps'][sid]='skipped'
    evidence = []
    for p in sorted(a.out.rglob('*')):
        if p.is_file() and p.name != ledger.LEDGER_NAME:
            evidence.append(log.artifact('s06', p)['body']['artifact'])
    result['evidence'] = evidence
    path = a.out / ledger.RESULT_NAME
    dump(path, result)
    log.seal(result, {'result_file_sha256': ledger.sha256_file(path)})
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input', required=True, type=Path)
    parser.add_argument('--out', required=True, type=Path, help='new directory, never overwritten')
    parser.add_argument('--case-id', required=True)
    parser.add_argument('--value', required=True, help='exact measurement column')
    parser.add_argument('--group')
    parser.add_argument('--unit', default='')
    parser.add_argument('--key', action='append', default=[], help='audit key component; repeatable')
    parser.add_argument('--missing', action='append', default=[], help='additional exact missing token')
    parser.add_argument('--deduplicate', action='store_true', help='drop subsequent exact row repeats')
    parser.add_argument('--encoding', default='utf-8-sig')
    parser.add_argument('--test', choices=('welch', 'rank'))
    parser.add_argument('--independent', action='store_true', help='sampling design supports independence')
    group = parser.add_mutually_exclusive_group()
    group.add_argument('--table', help='read a single SQLite table')
    group.add_argument('--sql', help='read one SQLite SELECT, preferably with stable ORDER BY')
    try:
        result = run(parser.parse_args(argv))
    except OSError as exc:
        print(json.dumps(error(exc)), file=sys.stderr)
        return 2
    print(json.dumps({k: result[k] for k in ('case_id', 'status', 'steps', 'error') if k in result}))
    return {'ok': 0, 'partial': 1, 'failed': 2}[result['status']]


if __name__ == '__main__':
    sys.exit(main())
