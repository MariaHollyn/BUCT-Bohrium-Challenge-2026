"""Read tabular research data (CSV/TSV/TXT/JSON/JSONL/SQLite, optional XLSX)
and infer honest column types.

Design rules
------------
* Never silently coerce: every conversion that loses information is recorded
  as an issue with the raw cell, row index and the decision taken.
* Missing-value tokens are recognised in several languages, but only exact
  tokens (case-insensitive) - "NA" is missing, "Nanjing" is not.
* A column becomes numeric only if enough non-missing values parse; censored
  values ("<0.01") are kept as censored, not turned into 0.01.
* Datetime parsing is format-driven and never guesses day/month order when
  the value is ambiguous.
"""
from __future__ import annotations

import csv
import datetime as dt
import io
import json
import math
import os
import re
import sqlite3
import unicodedata

from .errors import InputError
from .util import is_finite_number, sha256_file, unique_in_order

MISSING_TOKENS = {
    "", "na", "n/a", "nan", "null", "none", "nil", "-", "--", "?", "missing",
    "缺失", "无", "空", "未测", "未检测", "未填", "不适用", "缺", "na/n",
}

TEXT_EXTS = {".csv", ".tsv", ".txt", ".json", ".jsonl", ".ndjson", ".psv"}
SQLITE_EXTS = {".db", ".sqlite", ".sqlite3", ".sqlite2"}
EXCEL_EXTS = {".xlsx", ".xlsm"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"}

NUMERIC_KINDS = {"numeric", "integer"}


class Issue(dict):
    """Dict subclass so issues serialise directly to JSON."""

    def __init__(self, code, message, *, severity="warning", column=None, row=None, raw=None, decision=None):
        super().__init__(code=code, message=message, severity=severity)
        if column is not None:
            self["column"] = column
        if row is not None:
            self["row"] = row
        if raw is not None:
            self["raw"] = raw
        if decision is not None:
            self["decision"] = decision


def is_missing(raw):
    if raw is None:
        return True
    if isinstance(raw, float):
        return raw != raw  # NaN
    if isinstance(raw, str):
        return raw.strip().lower() in MISSING_TOKENS
    return False


# Only these characters are folded: full-width digits, sign, decimal point and
# the ideographic comma used as a thousands separator.  Anything else (e.g.
# superscripts such as 2^2 -> "22" under NFKC) is deliberately left alone.
_FULLWIDTH = {ord("０") + i: ord("0") + i for i in range(10)}
_FULLWIDTH.update({ord("－"): "-", ord("＋"): "+", ord("．"): ".", ord("，"): ",",
                   ord("　"): " "})


def _fold(s):
    return s.translate(_FULLWIDTH)


_NUM_CLEAN = re.compile(r"^[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:[eE][+-]?\d+)?$")
_CENSORED = re.compile(r"^([<>≤≥])\s*([+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)$")
_UNIT_SUFFIX = re.compile(r"^\s*([+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)\s*([%‰]|[A-Za-zµμ]{1,6}(?:/[A-Za-zµμ]{1,6})?)\s*$")


def parse_number(raw):
    """Return (value, unit, censored_bound) or None.

    ``value`` is a float, ``censored_bound`` is '<', '>' or None.
    Percent values are NOT rescaled silently: unit '%' is returned so the
    caller can decide (we keep the number as written and document the unit).
    """
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        return (float(raw), None, None) if math.isfinite(raw) else None
    s = _fold(str(raw)).strip()
    if not s or s.lower() in MISSING_TOKENS:
        return None
    m = _CENSORED.match(s)
    if m:
        bound = "<" if m.group(1) in "<≤" else ">"
        v = float(m.group(2))
        return (v, None, bound) if math.isfinite(v) else None
    if _NUM_CLEAN.match(s):
        v = float(s.replace(",", ""))
        return (v, None, None) if math.isfinite(v) else None
    m = _UNIT_SUFFIX.match(s)
    if m:
        v = float(m.group(1))
        return (v, m.group(2), None) if math.isfinite(v) else None
    return None


def _norm_unit(unit):
    """Normalise unit spelling so 'mg/L' and 'mg l-1' count as different things."""
    u = str(unit).strip().replace("μ", "µ").replace(" ", "")
    return u


_DT_FORMATS = [
    "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d",
    "%Y/%m/%d %H:%M:%S", "%Y/%m/%d %H:%M", "%Y/%m/%d",
    "%Y年%m月%d日", "%Y年%m月%d日 %H:%M", "%Y%m%d",
    "%d.%m.%Y", "%d/%m/%Y", "%m/%d/%Y",
    "%H:%M:%S", "%H:%M",
]


def parse_datetime(raw):
    """Return datetime or None. Ambiguous day/month order is refused."""
    if raw is None or isinstance(raw, (int, float)):
        return None
    s = str(raw).strip()
    if not s or s.lower() in MISSING_TOKENS:
        return None
    try:
        d = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
        return d
    except ValueError:
        pass
    # refuse ambiguous d/m vs m/d when both parts <= 12
    m = re.match(r"^(\d{1,2})[./-](\d{1,2})[./-](\d{2,4})$", s)
    if m and int(m.group(1)) <= 12 and int(m.group(2)) <= 12 and m.group(1) != m.group(2):
        return None
    for fmt in _DT_FORMATS:
        try:
            return dt.datetime.strptime(s, fmt)
        except ValueError:
            continue
    return None


def _decode_bytes(data):
    for enc in ("utf-8-sig", "utf-8", "gb18030", "big5", "shift_jis", "cp1252", "latin-1"):
        try:
            text = data.decode(enc)
        except UnicodeDecodeError:
            continue
        # cp1252/latin-1 never fail; prefer them only as last resort
        if enc in ("cp1252", "latin-1") and "\ufffd" in text:
            continue
        return text, enc
    raise InputError("cannot decode input file", hint="pass a UTF-8 or GB18030 encoded file")


def _sniff_delimiter(sample):
    try:
        return csv.Sniffer().sniff(sample, delimiters=",\t;|").delimiter
    except csv.Error:
        counts = {d: sample.count(d) for d in ",\t;|"}
        best = max(counts, key=counts.get)
        return best if counts[best] else ","


class Column:
    """One column with typed values aligned to the table rows."""

    def __init__(self, name, kind, values, *, unit=None, n_missing=0, n_raw_distinct=0,
                 censored=None, meta=None):
        self.name = name
        self.kind = kind            # numeric | integer | datetime | categorical | boolean | empty | id
        self.values = values        # list aligned with rows; None for missing
        self.unit = unit
        self.n_missing = n_missing
        self.n_raw_distinct = n_raw_distinct
        self.censored = censored or []   # [{"row": i, "raw": "<0.01", "bound": "<", "value": 0.01}]
        self.meta = meta or {}

    @property
    def is_numeric(self):
        return self.kind in NUMERIC_KINDS

    def present(self):
        return [v for v in self.values if v is not None]

    def to_dict(self, *, levels=8):
        d = {
            "name": self.name, "kind": self.kind,
            "n_missing": self.n_missing, "n_distinct": self.n_raw_distinct,
        }
        if self.unit:
            d["unit"] = self.unit
        if self.censored:
            d["n_censored"] = len(self.censored)
            d["censored_examples"] = [c["raw"] for c in self.censored[:3]]
        vals = self.present()
        if self.is_numeric and vals:
            sv = sorted(vals)
            d["min"] = sv[0]
            d["max"] = sv[-1]
            d["median"] = sv[len(sv) // 2] if len(sv) % 2 else (sv[len(sv) // 2 - 1] + sv[len(sv) // 2]) / 2
        elif self.kind == "datetime" and vals:
            d["min"] = min(vals).isoformat()
            d["max"] = max(vals).isoformat()
        elif vals:
            d["levels"] = unique_in_order([str(v) for v in vals])[:levels]
        return d


class Table:
    """Loaded table plus provenance and issues."""

    def __init__(self, source, columns, rows, issues):
        self.source = source          # dict: path/id/format/encoding/sha256/table
        self.columns = columns        # ordered dict name -> Column
        self.rows = rows              # list of dict raw values (provenance)
        self.issues = issues          # list of Issue

    @property
    def n_rows(self):
        return len(self.rows)

    @property
    def n_cols(self):
        return len(self.columns)

    def col(self, name):
        if name not in self.columns:
            close = [c for c in self.columns if c.lower() == str(name).lower()]
            raise InputError(
                f"column not found: {name!r}",
                code="column_not_found",
                hint=("did you mean " + ", ".join(repr(c) for c in close[:3]) + "?") if close else
                     "available columns: " + ", ".join(repr(c) for c in list(self.columns)[:12]),
                detail={"requested": name, "available": list(self.columns)},
            )
        return self.columns[name]

    def column_names(self):
        return list(self.columns)

    def numeric_columns(self):
        return [c.name for c in self.columns.values() if c.is_numeric]

    def categorical_columns(self):
        return [c.name for c in self.columns.values() if c.kind in ("categorical", "boolean")]

    def datetime_columns(self):
        return [c.name for c in self.columns.values() if c.kind == "datetime"]

    def duplicate_row_count(self):
        seen = set()
        dup = 0
        for r in self.rows:
            key = tuple(sorted((k, str(v)) for k, v in r.items()))
            if key in seen:
                dup += 1
            else:
                seen.add(key)
        return dup

    def summary(self):
        return {
            "source": self.source,
            "n_rows": self.n_rows,
            "n_cols": self.n_cols,
            "n_duplicate_rows": self.duplicate_row_count(),
            "columns": [c.to_dict() for c in self.columns.values()],
            "n_issues": len(self.issues),
            "issues": self.issues[:40],
        }


def _load_rows(path, fmt, *, sqlite_table=None, max_rows=None, encoding=None):
    """Return (raw_rows, header, meta). raw_rows are lists of strings/objects."""
    meta = {"format": fmt, "encoding": None, "table": None, "n_tables": None, "truncated": False}
    low = path.lower()
    if fmt is None:
        ext = os.path.splitext(low)[1]
        if ext in SQLITE_EXTS:
            fmt = "sqlite"
        elif ext in EXCEL_EXTS:
            fmt = "xlsx"
        elif ext in (".jsonl", ".ndjson"):
            fmt = "jsonl"
        elif ext == ".json":
            fmt = "json"
        elif ext in (".tsv", ".psv"):
            fmt = "delimited"
        elif ext in (".csv", ".txt"):
            fmt = "delimited"
        else:
            fmt = "delimited"
    meta["format"] = fmt

    if fmt == "sqlite":
        from pathlib import Path
        con = sqlite3.connect(Path(path).resolve().as_uri()+'?mode=ro', uri=True)
        def quoted(value):
            return '"'+value.replace('"','""')+'"'
        try:
            tables = [r[0] for r in con.execute(
                "SELECT name FROM sqlite_master WHERE type IN ('table','view') "
                "AND name NOT LIKE 'sqlite_%' ORDER BY name")]
            meta["n_tables"] = len(tables)
            meta["tables"] = tables
            table = sqlite_table
            if table is None:
                if not tables:
                    raise InputError("SQLite file contains no user tables", code="no_sqlite_table")
                counts = []
                for t in tables:
                    n = con.execute('SELECT COUNT(*) FROM '+quoted(t)).fetchone()[0]
                    counts.append((n, t))
                counts.sort(reverse=True)
                table = counts[0][1]
                meta["table_choice"] = "largest table by row count" if len(tables) > 1 else "only table"
            elif table not in tables:
                raise InputError(f"SQLite table not found: {table!r}", code="no_sqlite_table",
                                 detail={"available": tables})
            meta["table"] = table
            cur = con.execute('SELECT * FROM '+quoted(table))
            header = [d[0] for d in cur.description]
            rows = [list(r) for r in cur.fetchall()]
        finally:
            con.close()

    elif fmt == "xlsx":
        try:
            from openpyxl import load_workbook  # optional dependency
        except ImportError:
            raise InputError("reading .xlsx needs openpyxl, which is not installed",
                             code="missing_optional_dependency",
                             hint="convert the sheet to CSV, or install openpyxl")
        wb = load_workbook(path, read_only=True, data_only=True)
        ws = wb[sqlite_table] if sqlite_table and sqlite_table in wb.sheetnames else wb[wb.sheetnames[0]]
        meta["table"] = ws.title
        it = ws.iter_rows(values_only=True)
        header = [str(h) if h is not None else f"col{i+1}" for i, h in enumerate(next(it))]
        rows = [list(r) for r in it]
        wb.close()

    elif fmt in ("json", "jsonl"):
        with open(path, "rb") as fh:
            text, enc = _decode_bytes(fh.read())
        meta["encoding"] = enc
        if fmt == "jsonl":
            records = [json.loads(line) for line in text.splitlines() if line.strip()]
        else:
            obj = json.loads(text)
            if isinstance(obj, dict):
                for key in ("data", "records", "rows", "items", "results", "table"):
                    if isinstance(obj.get(key), list):
                        obj = obj[key]
                        meta["json_root"] = key
                        break
                else:
                    obj = [obj]
            records = obj
        if not isinstance(records, list) or not records:
            raise InputError("JSON input has no record list", code="empty_input")
        if not all(isinstance(r, dict) for r in records):
            if isinstance(records[0], list):
                header = [f"col{i+1}" for i in range(len(records[0]))]
                rows = records
            else:
                header = ["value"]
                rows = [[r] for r in records]
        else:
            header = unique_in_order([k for r in records for k in r])
            rows = [[r.get(k) for k in header] for r in records]

    else:  # delimited text
        with open(path, "rb") as fh:
            data = fh.read()
        text, enc = _decode_bytes(data)
        if encoding:
            try:
                text = data.decode(encoding)
                enc = encoding
            except UnicodeDecodeError:
                pass
        meta["encoding"] = enc
        sample = text[:8192]
        delim = _sniff_delimiter(sample)
        meta["delimiter"] = delim
        rdr = csv.reader(io.StringIO(text), delimiter=delim)
        all_rows = [r for r in rdr if any(str(c).strip() for c in r)]
        if not all_rows:
            raise InputError("input file is empty", code="empty_input")
        header = [str(h).strip().lstrip("\ufeff") for h in all_rows[0]]
        rows = all_rows[1:]

    if max_rows is not None and len(rows) > max_rows:
        rows = rows[:max_rows]
        meta["truncated"] = True
    return rows, header, meta


def _dedupe_header(header):
    out = []
    seen = {}
    for h in header:
        name = str(h).strip() or "unnamed"
        if name in seen:
            seen[name] += 1
            name = f"{name}__{seen[name]}"
        else:
            seen[name] = 0
        out.append(name)
    return out


def _infer_column(name, raws, issues):
    n = len(raws)
    non_missing = [(i, r) for i, r in enumerate(raws) if not is_missing(r)]
    n_missing = n - len(non_missing)
    n_distinct = len({str(r) for _, r in non_missing})
    if not non_missing:
        return Column(name, "empty", [None] * n, n_missing=n_missing, n_raw_distinct=0)

    nums, dts, bools = [], [], []
    units, censored = set(), []
    for i, r in non_missing:
        pn = parse_number(r)
        if pn is None:
            nums.append(None)
        else:
            v, unit, bound = pn
            nums.append(v)
            if unit:
                units.add(unit)
            if bound:
                censored.append({"row": i, "raw": str(r), "bound": bound, "value": v})
        dts.append(parse_datetime(r))
        if isinstance(r, str) and r.strip().lower() in ("true", "false", "yes", "no", "是", "否"):
            bools.append(r.strip().lower() in ("true", "yes", "是"))
        elif isinstance(r, bool):
            bools.append(r)
        else:
            bools.append(None)

    n_nm = len(non_missing)
    n_num = sum(1 for v in nums if v is not None)
    n_dt = sum(1 for v in dts if v is not None)
    n_bool = sum(1 for v in bools if v is not None)
    # keep censored cells as missing in statistics but remember them
    cens_rows = {c["row"] for c in censored}

    kind, values, unit = None, None, None
    mixed_units = []
    if n_num >= 0.95 * n_nm and n_num > 0:
        kind = "numeric"
        norm = {}
        for u in units:
            norm.setdefault(_norm_unit(u), []).append(u)
        if len(norm) == 1:
            unit = next(iter(norm.values()))[0]
        elif len(norm) > 1:
            mixed_units = sorted(next(iter(v)) for v in norm.values())
            issues.append(Issue(
                "mixed_units",
                f"column {name!r} mixes units {mixed_units}; it is NOT plotted on one axis "
                "automatically (split the column or convert the units first)",
                column=name, decision="kept numeric, unit unset, chart refuses unless "
                                      "allow_mixed_units is set explicitly"))
        values = []
        for i, r in enumerate(raws):
            pn = parse_number(r) if not is_missing(r) else None
            if pn is None or i in cens_rows:
                values.append(None)
            else:
                values.append(float(pn[0]))
        present = [v for v in values if v is not None]
        if present and all(float(v).is_integer() for v in present):
            kind = "integer"
        if censored:
            issues.append(Issue(
                "censored_values", f"column {name!r} has {len(censored)} censored value(s) "
                f"e.g. {censored[0]['raw']!r}; excluded from statistics (not replaced by the bound)",
                column=name, raw=censored[0]["raw"],
                decision="kept in provenance, treated as missing for summaries"))
        if n_num < n_nm:
            bad = [str(r) for i, r in non_missing if i not in cens_rows and parse_number(r) is None][:3]
            issues.append(Issue("mixed_numeric", f"column {name!r}: {n_nm - n_num - len(censored)} "
                                f"value(s) did not parse as numbers e.g. {bad}; treated as missing",
                                column=name, decision="numeric column with missing cells"))
    elif n_dt >= 0.95 * n_nm and n_dt > 0 and not all(
            d.time() == dt.time(0, 0) for d in dts if d is not None):
        kind = "datetime"
        values = [parse_datetime(r) if not is_missing(r) else None for r in raws]
    elif n_dt >= 0.95 * n_nm and n_dt > 0:
        kind = "datetime"
        values = [parse_datetime(r) if not is_missing(r) else None for r in raws]
    elif n_bool == n_nm and n_distinct <= 2:
        kind = "boolean"
        values = [b if b is not None else None for b in bools]
    else:
        kind = "categorical"
        values = [None if is_missing(r) else str(r).strip() for r in raws]
        if n_distinct == n_nm and n > 20:
            kind = "id"
            issues.append(Issue("identifier_like", f"column {name!r} has {n_distinct} distinct "
                                f"values for {n} rows; treated as an identifier, not a category",
                                column=name, severity="info"))
    if kind == "datetime" and any(isinstance(r, (int, float)) for r in raws):
        pass
    col = Column(name, kind, values, unit=unit, n_missing=n_missing,
                 n_raw_distinct=n_distinct, censored=censored)
    if mixed_units:
        col.meta["mixed_units"] = mixed_units
    return col


def load_table(path, *, fmt=None, sqlite_table=None, max_rows=None, encoding=None, source_id=None):
    """Load one data file into a :class:`Table`."""
    if not os.path.exists(path):
        raise InputError(f"input file not found: {path}", code="file_not_found",
                         hint="check the path from case.json / the task statement")
    rows, header, meta = _load_rows(path, fmt, sqlite_table=sqlite_table,
                                   max_rows=max_rows, encoding=encoding)
    if not header or any(not str(h).strip() for h in header) or len(set(header))!=len(header):
        raise InputError('ambiguous or missing field names: resolve against source dictionary',code='ambiguous_header')
    header = _dedupe_header(header)
    issues = []
    width = len(header)

    clean_rows = []
    for r in rows:
        r = list(r)
        if len(r) != width:
            raise InputError(f'record {len(clean_rows)+1} has {len(r)} cells; expected {width}. Check CSV quoting against the source.',code='ragged_record')
        clean_rows.append(r)
    raw_by_name = {h: [r[i] if i < len(r) else None for r in clean_rows] for i, h in enumerate(header)}
    columns = {}
    for h in header:
        columns[h] = _infer_column(h, raw_by_name[h], issues)
    dict_rows = []
    for r in clean_rows:
        dict_rows.append({h: r[i] for i, h in enumerate(header)})
    source = {
        "id": source_id or os.path.basename(path),
        "path": path,
        "format": meta["format"],
        "encoding": meta.get("encoding"),
        "sha256": sha256_file(path),
        "bytes": os.path.getsize(path),
        "n_rows": len(dict_rows),
        "n_cols": len(columns),
    }
    for k in ("table", "n_tables", "tables", "table_choice", "delimiter", "truncated"):
        if meta.get(k) is not None:
            source[k] = meta[k]
    if meta.get("truncated"):
        issues.append(Issue("truncated_input", f"only first {max_rows} rows were read",
                            severity="warning", decision="max_rows limit"))
    return Table(source, columns, dict_rows, issues)


def find_data_files(directory, exts=None):
    exts = exts or (TEXT_EXTS | SQLITE_EXTS | EXCEL_EXTS)
    out = []
    for root, _dirs, files in os.walk(directory):
        for f in sorted(files):
            if os.path.splitext(f.lower())[1] in exts:
                out.append(os.path.join(root, f))
    return out


def is_image(path):
    return os.path.splitext(path.lower())[1] in IMAGE_EXTS
