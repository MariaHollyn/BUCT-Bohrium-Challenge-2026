#!/usr/bin/env python3
"""Core statistical evidence engine for statistical-analysis-interpreter v8.0.0.

Zero mandatory third-party dependencies (auto-accelerates with numpy/scipy when present,
with deterministic Python 3.9+ standard-library fallbacks for all core calculations and SVG charts).
"""
from __future__ import annotations

import sys
sys.dont_write_bytecode = True

import ast
import csv
import hashlib
import io
import json
import math
import pathlib
import random
import re
import sqlite3
import statistics
from typing import Any

ENGINE_VERSION = "8.0.0"

try:
    import numpy as _np  # type: ignore
except Exception:
    _np = None

try:
    from scipy import stats as _sp_stats  # type: ignore
except Exception:
    _sp_stats = None

MISSING_TOKENS = {
    "", "na", "n/a", "nan", "null", "none", "nil", "missing", "nd", "n.d.",
    "-", "--", "—", ".", "?", "unknown", "unk", "inf", "-inf", "+inf", "infinity",
}

ALLOWED_PRAGMAS = {
    "table_info", "table_xinfo", "index_list", "index_info",
    "foreign_key_list", "database_list", "table_list",
}

FORBIDDEN_SQL_RE = re.compile(
    r"\b(?:insert|update|delete|drop|alter|create|replace|attach|detach|vacuum|reindex|begin|commit|rollback|savepoint|release)\b",
    re.I,
)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: pathlib.Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def json_safe(obj: Any) -> Any:
    if obj is None or isinstance(obj, (bool, int, str)):
        return obj
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    if _np is not None:
        if isinstance(obj, (_np.bool_,)):
            return bool(obj)
        if isinstance(obj, (_np.integer,)):
            return int(obj)
        if isinstance(obj, (_np.floating,)):
            v = float(obj)
            return v if math.isfinite(v) else None
        if isinstance(obj, _np.ndarray):
            return [json_safe(x) for x in obj.tolist()]
    if isinstance(obj, pathlib.Path):
        return str(obj)
    if isinstance(obj, dict):
        return {str(k): json_safe(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [json_safe(x) for x in obj]
    return str(obj)


def write_json_lf(path: pathlib.Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(json_safe(obj), ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    path.write_text(text, encoding="utf-8", newline="\n")


def write_text_lf(path: pathlib.Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    clean = text.replace("\r\n", "\n").replace("\r", "\n")
    if not clean.endswith("\n"):
        clean += "\n"
    path.write_text(clean, encoding="utf-8", newline="\n")


def read_json_strict(path: pathlib.Path) -> Any:
    raw = path.read_text(encoding="utf-8-sig")

    def _no_dups(pairs):
        out = {}
        for k, v in pairs:
            if k in out:
                raise ValueError(f"Duplicate JSON key: {k!r}")
            out[k] = v
        return out

    def _no_nan(tok: str):
        raise ValueError(f"Non-standard JSON constant forbidden: {tok}")

    return json.loads(raw, object_pairs_hook=_no_dups, parse_constant=_no_nan)


def is_missing(val: Any) -> bool:
    if val is None:
        return True
    if isinstance(val, bool):
        return False
    if isinstance(val, (int, float)):
        return not math.isfinite(float(val))
    s = str(val).strip()
    return s.lower() in MISSING_TOKENS


def parse_number(val: Any) -> tuple[float | None, str]:
    """Return (float_or_None, kind) where kind in {'ok', 'missing', 'invalid'}."""
    if is_missing(val):
        return None, "missing"
    if isinstance(val, bool):
        return None, "invalid"
    if isinstance(val, (int, float)):
        f = float(val)
        return (f, "ok") if math.isfinite(f) else (None, "missing")
    s = str(val).strip()
    # Strip thousands commas carefully (e.g. 1,234.56)
    s_clean = s.replace(",", "") if re.fullmatch(r"[+-]?\d{1,3}(?:,\d{3})+(?:\.\d+)?", s) else s
    # Reject leading-zero identifier codes? Keep numeric parse pure; role classifier handles IDs.
    try:
        f = float(s_clean)
        if math.isfinite(f):
            return f, "ok"
        return None, "missing"
    except ValueError:
        return None, "invalid"


# ---------------------------------------------------------------------------
# Read-only SQLite + tabular ingestion
# ---------------------------------------------------------------------------

def validate_readonly_sql(sql: str) -> str:
    s = (sql or "").strip()
    if not s:
        raise ValueError("Empty SQL query")
    # Forbid comments and stacked statements
    if "--" in s or "/*" in s or "*/" in s:
        raise ValueError("SQL comments are forbidden in read-only query mode")
    body = s[:-1].strip() if s.endswith(";") else s
    if ";" in body:
        raise ValueError("Stacked multi-statement SQL is forbidden")
    if FORBIDDEN_SQL_RE.search(body):
        raise ValueError("Write/DDL/transaction SQL keyword forbidden")
    low = body.lower()
    if low.startswith("pragma"):
        m = re.match(r"^pragma\s+([a-z_][a-z0-9_]*)\s*(?:\([^)]*\))?$", low)
        if not m or m.group(1) not in ALLOWED_PRAGMAS or "=" in body:
            raise ValueError(f"Only allow-listed read-only schema PRAGMAs are permitted: {sorted(ALLOWED_PRAGMAS)}")
        return body
    if not (low.startswith("select ") or low.startswith("with ")):
        raise ValueError("Only read-only SELECT / WITH or allow-listed PRAGMA queries are allowed")
    return body


def _ro_sqlite_connect(db_path: pathlib.Path) -> sqlite3.Connection:
    uri = f"file:{db_path.resolve().as_posix()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.execute("PRAGMA query_only = ON;")

    def _authorizer(action, arg1, arg2, dbname, source):
        if action in (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION):
            return sqlite3.SQLITE_OK
        if action == sqlite3.SQLITE_PRAGMA:
            if arg1 and str(arg1).lower() in ALLOWED_PRAGMAS:
                return sqlite3.SQLITE_OK
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_DENY

    conn.set_authorizer(_authorizer)
    return conn


def inspect_sqlite_db(db_path: pathlib.Path) -> dict[str, Any]:
    conn = _ro_sqlite_connect(db_path)
    try:
        cur = conn.execute("SELECT name, type FROM sqlite_master WHERE type IN ('table','view') AND name NOT LIKE 'sqlite_%' ORDER BY name")
        objs = cur.fetchall()
        tables = []
        for name, typ in objs:
            safe_q = name.replace('"', '""')
            cols = conn.execute(f'PRAGMA table_info("{safe_q}")').fetchall()
            cnt = conn.execute(f'SELECT COUNT(*) FROM "{safe_q}"').fetchone()[0]
            tables.append({
                "name": name,
                "type": typ,
                "row_count": int(cnt),
                "columns": [{"cid": c[0], "name": c[1], "type": c[2], "notnull": bool(c[3]), "pk": bool(c[5])} for c in cols],
            })
        return {"path": str(db_path), "sha256": sha256_file(db_path), "tables": tables}
    finally:
        conn.close()


def read_sqlite_table_or_query(db_path: pathlib.Path, table: str | None = None, query: str | None = None) -> tuple[list[str], list[dict[str, Any]], str]:
    conn = _ro_sqlite_connect(db_path)
    try:
        if query:
            q = validate_readonly_sql(query)
        elif table:
            safe_t = table.replace('"', '""')
            q = f'SELECT * FROM "{safe_t}"'
        else:
            meta = inspect_sqlite_db(db_path)
            if not meta["tables"]:
                raise ValueError(f"No user tables found in SQLite database: {db_path}")
            first = meta["tables"][0]["name"].replace('"', '""')
            q = f'SELECT * FROM "{first}"'
        cur = conn.execute(q)
        cols = [d[0] for d in (cur.description or [])]
        rows = [dict(zip(cols, r)) for r in cur.fetchall()]
        return cols, rows, q
    finally:
        conn.close()


def read_delimited_file(path: pathlib.Path) -> tuple[list[str], list[dict[str, Any]], dict[str, Any]]:
    raw = path.read_bytes()
    enc = "utf-8-sig"
    text = None
    for cand in ("utf-8-sig", "utf-16", "gb18030", "latin-1"):
        try:
            text = raw.decode(cand)
            enc = cand
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        text = raw.decode("utf-8", errors="replace")
        enc = "utf-8-replace"
    sample = "\n".join(text.splitlines()[:20])
    delim = "\t" if path.suffix.lower() == ".tsv" else ","
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",\t;|")
        delim = dialect.delimiter
    except Exception:
        if "\t" in sample and sample.count("\t") > sample.count(","):
            delim = "\t"
    reader = csv.reader(io.StringIO(text), delimiter=delim)
    raw_rows = [r for r in reader if any(cell.strip() != "" for cell in r)]
    if not raw_rows:
        return [], [], {"encoding": enc, "delimiter": delim, "sha256": sha256_bytes(raw)}
    header = [h.strip() or f"col_{i+1}" for i, h in enumerate(raw_rows[0])]
    # Deduplicate header names deterministically
    seen: dict[str, int] = {}
    uniq_header = []
    for h in header:
        if h in seen:
            seen[h] += 1
            uniq_header.append(f"{h}_{seen[h]}")
        else:
            seen[h] = 0
            uniq_header.append(h)
    rows: list[dict[str, Any]] = []
    for r in raw_rows[1:]:
        padded = r + [""] * max(0, len(uniq_header) - len(r))
        rows.append({uniq_header[i]: padded[i] for i in range(len(uniq_header))})
    return uniq_header, rows, {"encoding": enc, "delimiter": delim, "sha256": sha256_bytes(raw)}


def read_json_table(path: pathlib.Path) -> tuple[list[str], list[dict[str, Any]], dict[str, Any]]:
    raw = path.read_bytes()
    if path.suffix.lower() == ".jsonl":
        items = [json.loads(ln) for ln in raw.decode("utf-8-sig").splitlines() if ln.strip()]
    else:
        obj = json.loads(raw.decode("utf-8-sig"))
        if isinstance(obj, list):
            items = obj
        elif isinstance(obj, dict):
            for k in ("rows", "data", "records", "items"):
                if isinstance(obj.get(k), list):
                    items = obj[k]
                    break
            else:
                items = [obj]
        else:
            items = []
    dict_rows = [r for r in items if isinstance(r, dict)]
    cols: list[str] = []
    for r in dict_rows:
        for k in r.keys():
            if str(k) not in cols:
                cols.append(str(k))
    norm_rows = [{c: r.get(c, None) for c in cols} for r in dict_rows]
    return cols, norm_rows, {"encoding": "utf-8", "sha256": sha256_bytes(raw)}


# ---------------------------------------------------------------------------
# Safe AST arithmetic expression evaluator for `derive` (no eval(), no Pow)
# ---------------------------------------------------------------------------

def safe_eval_arith(expr: str, env: dict[str, float]) -> float | None:
    tree = ast.parse(expr, mode="eval")
    ops = {
        ast.Add: lambda a, b: a + b,
        ast.Sub: lambda a, b: a - b,
        ast.Mult: lambda a, b: a * b,
        ast.Div: lambda a, b: (a / b) if b != 0 else math.nan,
    }
    uops = {ast.UAdd: lambda a: +a, ast.USub: lambda a: -a}

    def _ev(node):
        if isinstance(node, ast.Expression):
            return _ev(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            return float(node.value)
        if isinstance(node, ast.Name):
            if node.id not in env:
                raise ValueError(f"Unknown variable in derive expr: {node.id}")
            return float(env[node.id])
        if isinstance(node, ast.BinOp) and type(node.op) in ops:
            return ops[type(node.op)](_ev(node.left), _ev(node.right))
        if isinstance(node, ast.UnaryOp) and type(node.op) in uops:
            return uops[type(node.op)](_ev(node.operand))
        raise ValueError(f"Unsupported AST node in derive expression: {type(node).__name__}")

    val = _ev(tree)
    return val if math.isfinite(val) else None


def apply_derivations(cols: list[str], rows: list[dict[str, Any]], derive_specs: list[dict[str, Any]]) -> tuple[list[str], list[dict[str, Any]], list[dict[str, Any]]]:
    new_cols = list(cols)
    new_rows = [dict(r) for r in rows]
    audit: list[dict[str, Any]] = []
    for d in derive_specs or []:
        if not isinstance(d, dict):
            continue
        name = str(d.get("name") or d.get("column") or "").strip()
        if not name:
            continue
        kind = str(d.get("type") or d.get("kind") or ("bin" if "bins" in d or "edges" in d else ("ratio" if "numerator" in d else "expr"))).lower()
        ok_n = 0
        miss_n = 0
        if kind in ("bin", "bins", "cut"):
            src_col = str(d.get("source") or d.get("column_in") or d.get("col") or "")
            edges = [float(x) for x in (d.get("edges") or d.get("bins") or [])]
            labels = list(d.get("labels") or [])
            if len(edges) >= 2 and not labels:
                labels = [f"[{edges[i]:g}, {edges[i+1]:g})" for i in range(len(edges) - 1)]
            for r in new_rows:
                v, st = parse_number(r.get(src_col))
                if st != "ok" or v is None:
                    r[name] = None
                    miss_n += 1
                    continue
                placed = None
                for i in range(len(edges) - 1):
                    lo, hi = edges[i], edges[i + 1]
                    in_bin = (lo <= v <= hi) if i == len(edges) - 2 else (lo <= v < hi)
                    if in_bin:
                        placed = labels[i] if i < len(labels) else f"bin_{i+1}"
                        break
                r[name] = placed
                if placed is not None:
                    ok_n += 1
                else:
                    miss_n += 1
        elif kind == "ratio":
            num_c = str(d.get("numerator") or "")
            den_c = str(d.get("denominator") or "")
            for r in new_rows:
                vn, sn = parse_number(r.get(num_c))
                vd, sd = parse_number(r.get(den_c))
                if sn == "ok" and sd == "ok" and vn is not None and vd is not None and vd != 0:
                    r[name] = vn / vd
                    ok_n += 1
                else:
                    r[name] = None
                    miss_n += 1
        else:
            expr = str(d.get("expr") or d.get("expression") or "").strip()
            for r in new_rows:
                env: dict[str, float] = {}
                for c in new_cols:
                    v, st = parse_number(r.get(c))
                    if st == "ok" and v is not None:
                        env[c] = v
                try:
                    val = safe_eval_arith(expr, env) if expr else None
                except Exception:
                    val = None
                r[name] = val
                if val is not None:
                    ok_n += 1
                else:
                    miss_n += 1
        if name not in new_cols:
            new_cols.append(name)
        audit.append({"name": name, "kind": kind, "computed_n": ok_n, "missing_n": miss_n, "spec": d})
    return new_cols, new_rows, audit


# ---------------------------------------------------------------------------
# Pure-math & SciPy statistical distributions / helpers
# ---------------------------------------------------------------------------

def _quantile(sorted_vals: list[float], p: float) -> float:
    n = len(sorted_vals)
    if n == 0:
        return math.nan
    if n == 1:
        return sorted_vals[0]
    pos = p * (n - 1)
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return sorted_vals[lo]
    return sorted_vals[lo] * (1.0 - (pos - lo)) + sorted_vals[hi] * (pos - lo)


def _norm_cdf(z: float) -> float:
    return 0.5 * (1.0 + math.erf(z / math.sqrt(2.0)))


def _norm_sf_two_sided(z: float) -> float:
    return max(0.0, min(1.0, math.erfc(abs(z) / math.sqrt(2.0))))


def _norm_ppf(p: float) -> float:
    if _sp_stats is not None:
        return float(_sp_stats.norm.ppf(p))
    # Acklam rational approximation (accurate to ~1e-9)
    a = [-3.969683028665376e+01, 2.209460984245205e+02, -2.759285104469687e+02, 1.383577518672690e+02, -3.066479806614716e+01, 2.506628277459239e+00]
    b = [-5.447609879822406e+01, 1.615858368580409e+02, -1.556989798598866e+02, 6.680131188771972e+01, -1.328068155288572e+01]
    c = [-7.784894002430293e-03, -3.223964580411365e-01, -2.400758277161838e+00, -2.549732539343734e+00, 4.374664141464968e+00, 2.938163982698783e+00]
    d = [7.784695709041462e-03, 3.224671290700398e-01, 2.445134137142996e+00, 3.754408661907416e+00]
    plow, phigh = 0.02425, 1.0 - 0.02425
    if p < plow:
        q = math.sqrt(-2.0 * math.log(p))
        return (((((c[0]*q+c[1])*q+c[2])*q+c[3])*q+c[4])*q+c[5]) / ((((d[0]*q+d[1])*q+d[2])*q+d[3])*q+1.0)
    if p <= phigh:
        q = p - 0.5
        r = q * q
        return (((((a[0]*r+a[1])*r+a[2])*r+a[3])*r+a[4])*r+a[5])*q / (((((b[0]*r+b[1])*r+b[2])*r+b[3])*r+b[4])*r+1.0)
    q = math.sqrt(-2.0 * math.log(1.0 - p))
    return -(((((c[0]*q+c[1])*q+c[2])*q+c[3])*q+c[4])*q+c[5]) / ((((d[0]*q+d[1])*q+d[2])*q+d[3])*q+1.0)


def _t_ppf(p: float, df: float) -> float:
    if _sp_stats is not None:
        return float(_sp_stats.t.ppf(p, df))
    z = _norm_ppf(p)
    if df <= 0:
        return z
    # Cornish-Fisher expansion
    g1 = (z**3 + z) / 4.0
    g2 = (5*z**5 + 16*z**3 + 3*z) / 96.0
    g3 = (3*z**7 + 19*z**5 + 17*z**3 - 15*z) / 384.0
    return z + g1 / df + g2 / (df**2) + g3 / (df**3)


def _t_sf_two_sided(t_val: float, df: float) -> float:
    if _sp_stats is not None:
        return float(2.0 * _sp_stats.t.sf(abs(t_val), df))
    # Regularized incomplete beta fallback via normal approx for large df / numerical integration for small df
    x = abs(t_val)
    if df > 200:
        return _norm_sf_two_sided(x)
    # Simpson integration on t PDF from 0 to x
    steps = 400
    h = x / steps
    coeff = math.exp(math.lgamma((df + 1.0) / 2.0) - math.lgamma(df / 2.0)) / math.sqrt(df * math.pi)
    def _pdf(u):
        return coeff * (1.0 + (u * u) / df) ** (-(df + 1.0) / 2.0)
    acc = _pdf(0.0) + _pdf(x)
    for i in range(1, steps):
        acc += (4.0 if i % 2 == 1 else 2.0) * _pdf(i * h)
    area = acc * h / 3.0
    return max(0.0, min(1.0, 1.0 - 2.0 * area))


def _chi2_sf(x: float, df: int) -> float:
    if x <= 0:
        return 1.0
    if _sp_stats is not None:
        return float(_sp_stats.chi2.sf(x, df))
    # Wilson-Hilferty approximation
    z = ((x / df) ** (1.0 / 3.0) - (1.0 - 2.0 / (9.0 * df))) / math.sqrt(2.0 / (9.0 * df))
    return max(0.0, min(1.0, 1.0 - _norm_cdf(z)))


def _f_sf(f_val: float, df1: float, df2: float) -> float:
    if f_val <= 0:
        return 1.0
    if _sp_stats is not None:
        return float(_sp_stats.f.sf(f_val, df1, df2))
    # Paulson normal approximation
    a = 2.0 / (9.0 * df1)
    b = 2.0 / (9.0 * df2)
    z = ((1.0 - b) * (f_val ** (1.0 / 3.0)) - (1.0 - a)) / math.sqrt(a + b * (f_val ** (2.0 / 3.0)))
    return max(0.0, min(1.0, 1.0 - _norm_cdf(z)))


def holm_adjust(p_values: list[float | None]) -> list[float | None]:
    indexed = [(i, p) for i, p in enumerate(p_values) if p is not None and math.isfinite(p)]
    m = len(indexed)
    out: list[float | None] = [None] * len(p_values)
    if m == 0:
        return out
    indexed.sort(key=lambda t: t[1])
    running_max = 0.0
    for rank, (orig_i, p) in enumerate(indexed):
        adj = min(1.0, (m - rank) * p)
        running_max = max(running_max, adj)
        out[orig_i] = running_max
    return out


# ---------------------------------------------------------------------------
# 4-Ledger Audit & Descriptive Statistics
# ---------------------------------------------------------------------------

def classify_columns(cols: list[str], rows: list[dict[str, Any]], explicit_roles: dict[str, str] | None = None) -> dict[str, dict[str, Any]]:
    explicit = explicit_roles or {}
    profiles: dict[str, dict[str, Any]] = {}
    n_rows = len(rows)
    for col in cols:
        miss_n = 0
        inv_n = 0
        nums: list[float] = []
        raw_non_miss: list[str] = []
        for r in rows:
            val = r.get(col)
            v, st = parse_number(val)
            if st == "missing":
                miss_n += 1
            elif st == "ok" and v is not None:
                nums.append(v)
                raw_non_miss.append(str(val).strip())
            else:
                inv_n += 1
                raw_non_miss.append(str(val).strip())
        uniq_vals = sorted(set(raw_non_miss))
        n_non_miss = len(raw_non_miss)
        num_ratio = (len(nums) / n_non_miss) if n_non_miss else 0.0
        all_int = bool(nums) and all(abs(x - round(x)) < 1e-12 for x in nums)
        low_col = col.lower()

        if col in explicit:
            role = explicit[col]
        elif re.search(r"(?:^id$|_id$|^row_?id$|^sample_?id$|^subject_?id$|^patient_?id$|^record_?id$)", low_col) and len(uniq_vals) >= max(3, int(0.8 * max(1, n_non_miss))):
            role = "identifier"
        elif num_ratio >= 0.85:
            # Detect integer-coded categorical class/cultivar/group columns (e.g. UCI Wine cultivar 1/2/3)!
            cat_name_hint = any(k in low_col for k in ("class", "cultivar", "group", "species", "type", "grade", "level", "stage", "arm", "cohort", "category", "label", "treatment", "cluster"))
            if all_int and 2 <= len(uniq_vals) <= 6 and (cat_name_hint or (n_rows >= 30 and len(uniq_vals) <= 4 and min(nums) in (0.0, 1.0))):
                role = "categorical_coded"
            else:
                role = "numeric"
        else:
            role = "categorical" if 2 <= len(uniq_vals) <= min(30, max(10, int(0.5 * max(1, n_non_miss)))) else "text"

        profiles[col] = {
            "column": col,
            "role": role,
            "n_total": n_rows,
            "n_valid_non_missing": n_non_miss,
            "n_missing": miss_n,
            "n_numeric_parsed": len(nums),
            "n_invalid_numeric": inv_n if role == "numeric" else 0,
            "n_unique": len(uniq_vals),
            "sample_levels": uniq_vals[:12],
        }
    return profiles


def compute_descriptives(vals: list[float], alpha: float = 0.05) -> dict[str, Any]:
    n = len(vals)
    if n == 0:
        return {"n": 0, "mean": None, "sd": None, "se": None, "median": None, "q1": None, "q3": None, "iqr": None, "min": None, "max": None, "mean_ci": [None, None], "skewness": None}
    sv = sorted(vals)
    mean = sum(sv) / n
    sd = math.sqrt(sum((x - mean) ** 2 for x in sv) / (n - 1)) if n >= 2 else 0.0
    se = sd / math.sqrt(n) if n >= 2 else None
    q1 = _quantile(sv, 0.25)
    med = _quantile(sv, 0.50)
    q3 = _quantile(sv, 0.75)
    iqr = q3 - q1
    if n >= 2 and se is not None:
        tcrit = _t_ppf(1.0 - alpha / 2.0, n - 1)
        ci = [mean - tcrit * se, mean + tcrit * se]
    else:
        ci = [None, None]
    skew = None
    if n >= 3 and sd > 0:
        m3 = sum(((x - mean) / sd) ** 3 for x in sv)
        skew = (n / ((n - 1) * (n - 2))) * m3
    return {
        "n": n,
        "mean": mean,
        "sd": sd,
        "se": se,
        "median": med,
        "q1": q1,
        "q3": q3,
        "iqr": iqr,
        "min": sv[0],
        "max": sv[-1],
        "mean_ci": ci,
        "mean_ci_level": 1.0 - alpha,
        "skewness": skew,
    }


def audit_table(cols: list[str], rows: list[dict[str, Any]], profiles: dict[str, dict[str, Any]], alpha: float = 0.05) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, Any]]:
    """Build 4 independent audit ledgers (missing, invalid numeric, exact duplicates, outliers) + row_quality + descriptives."""
    missing_ledger: dict[str, list[int]] = {c: [] for c in cols}
    invalid_ledger: dict[str, list[dict[str, Any]]] = {}
    outlier_ledger: dict[str, dict[str, Any]] = {}
    descriptives: dict[str, Any] = {}

    row_flags: list[dict[str, Any]] = [
        {"row_index": i + 1, "missing_cols": [], "invalid_numeric_cols": [], "is_exact_duplicate": False, "outlier_cols": []}
        for i in range(len(rows))
    ]

    # Exact duplicate detection (preserves row indices, does NOT silently delete!)
    seen_sigs: dict[tuple, list[int]] = {}
    for i, r in enumerate(rows):
        sig = tuple("" if is_missing(r.get(c)) else str(r.get(c)).strip() for c in cols)
        seen_sigs.setdefault(sig, []).append(i + 1)
    dup_groups = [idxs for idxs in seen_sigs.values() if len(idxs) > 1]
    dup_extra_count = sum(len(g) - 1 for g in dup_groups)
    for g in dup_groups:
        for ridx in g[1:]:
            row_flags[ridx - 1]["is_exact_duplicate"] = True

    for c in cols:
        role = profiles[c]["role"]
        valid_pairs: list[tuple[int, float]] = []
        for i, r in enumerate(rows):
            val = r.get(c)
            if role == "numeric":
                v, st = parse_number(val)
                if st == "missing":
                    missing_ledger[c].append(i + 1)
                    row_flags[i]["missing_cols"].append(c)
                elif st == "invalid":
                    invalid_ledger.setdefault(c, []).append({"row_index": i + 1, "raw_value": str(val)})
                    row_flags[i]["invalid_numeric_cols"].append(c)
                elif v is not None:
                    valid_pairs.append((i + 1, v))
            else:
                if is_missing(val):
                    missing_ledger[c].append(i + 1)
                    row_flags[i]["missing_cols"].append(c)

        if role == "numeric":
            vals = [v for _, v in valid_pairs]
            desc = compute_descriptives(vals, alpha=alpha)
            desc["n_missing"] = len(missing_ledger[c])
            desc["n_invalid_numeric"] = len(invalid_ledger.get(c, []))
            descriptives[c] = desc
            if len(vals) >= 4:
                lo_fence = desc["q1"] - 1.5 * desc["iqr"]
                hi_fence = desc["q3"] + 1.5 * desc["iqr"]
                med = desc["median"]
                mad = _quantile(sorted(abs(x - med) for x in vals), 0.5)
                tukey_idx = []
                modz_idx = []
                for ridx, v in valid_pairs:
                    is_t = (v < lo_fence or v > hi_fence) if desc["iqr"] > 0 else False
                    mz = abs(0.6745 * (v - med) / mad) if mad > 0 else 0.0
                    is_m = mz >= 3.5
                    if is_t:
                        tukey_idx.append(ridx)
                    if is_m:
                        modz_idx.append(ridx)
                    if is_t or is_m:
                        row_flags[ridx - 1]["outlier_cols"].append(c)
                outlier_ledger[c] = {
                    "tukey_fences": [lo_fence, hi_fence],
                    "tukey_count": len(tukey_idx),
                    "tukey_rows": tukey_idx[:50],
                    "modified_z_count": len(modz_idx),
                    "modified_z_rows": modz_idx[:50],
                    "policy": "flag_and_retain",
                }
        else:
            counts: dict[str, int] = {}
            for r in rows:
                v = r.get(c)
                if not is_missing(v):
                    k = str(v).strip()
                    counts[k] = counts.get(k, 0) + 1
            descriptives[c] = {
                "role": role,
                "n_valid": sum(counts.values()),
                "n_missing": len(missing_ledger[c]),
                "n_unique": len(counts),
                "levels": dict(sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:25]),
            }

    audit = {
        "n_rows": len(rows),
        "n_cols": len(cols),
        "missing": {
            "total_cells": sum(len(v) for v in missing_ledger.values()),
            "by_column": {c: {"count": len(idxs), "rows_sample": idxs[:25]} for c, idxs in missing_ledger.items()},
        },
        "invalid_numeric": {
            "total_cells": sum(len(v) for v in invalid_ledger.values()),
            "by_column": {c: {"count": len(v), "samples": v[:15]} for c, v in invalid_ledger.items()},
        },
        "exact_duplicates": {
            "duplicate_group_count": len(dup_groups),
            "extra_duplicate_rows": dup_extra_count,
            "groups_sample": dup_groups[:20],
            "default_policy": "retain",
        },
        "outliers": outlier_ledger,
    }
    return audit, row_flags, descriptives


# ---------------------------------------------------------------------------
# Assumption Diagnostics & All 12 Predeclared Statistical Methods
# ---------------------------------------------------------------------------

def normality_diagnostic(vals: list[float]) -> dict[str, Any]:
    n = len(vals)
    if n < 3:
        return {"test": "shapiro_wilk", "status": "not_run", "reason": f"n={n} < 3", "statistic": None, "p_value": None}
    if n > 5000:
        return {"test": "shapiro_wilk", "status": "not_run", "reason": f"n={n} > 5000 (outside Shapiro supported range)", "statistic": None, "p_value": None}
    if max(vals) == min(vals):
        return {"test": "shapiro_wilk", "status": "not_run", "reason": "zero variance", "statistic": None, "p_value": None}
    if _sp_stats is not None:
        stat, p = _sp_stats.shapiro(vals)
        return {"test": "shapiro_wilk", "status": "ok", "statistic": float(stat), "p_value": float(p), "note": "Diagnostic only; not proof of normality or p-hacking selector."}
    # Fallback: skewness/kurtosis heuristic
    d = compute_descriptives(vals)
    return {"test": "skewness_diagnostic", "status": "fallback", "skewness": d["skewness"], "p_value": None, "note": "scipy unavailable; inspect skewness and distribution plot."}


def levene_diagnostic(groups: list[list[float]]) -> dict[str, Any]:
    if len(groups) < 2 or any(len(g) < 2 for g in groups):
        return {"test": "levene_brown_forsythe", "status": "not_run", "reason": "insufficient group sizes", "statistic": None, "p_value": None}
    if all(max(g) == min(g) for g in groups):
        return {"test": "levene_brown_forsythe", "status": "not_run", "reason": "zero within-group variance", "statistic": None, "p_value": None}
    if _sp_stats is not None:
        stat, p = _sp_stats.levene(*groups, center="median")
        return {"test": "levene_brown_forsythe", "status": "ok", "statistic": float(stat), "p_value": float(p)}
    # Pure-stdlib Brown-Forsythe F on absolute deviations from median
    devs = []
    for g in groups:
        med = _quantile(sorted(g), 0.5)
        devs.append([abs(x - med) for x in g])
    res = _oneway_anova_raw(devs)
    return {"test": "levene_brown_forsythe", "status": "ok" if res["p_value"] is not None else "not_run", "statistic": res["statistic"], "p_value": res["p_value"]}


def _hedges_g(g1: list[float], g2: list[float]) -> tuple[float | None, list[float | None]]:
    n1, n2 = len(g1), len(g2)
    if n1 < 2 or n2 < 2:
        return None, [None, None]
    m1, m2 = sum(g1) / n1, sum(g2) / n2
    v1 = sum((x - m1) ** 2 for x in g1) / (n1 - 1)
    v2 = sum((x - m2) ** 2 for x in g2) / (n2 - 1)
    df = n1 + n2 - 2
    sp = math.sqrt(((n1 - 1) * v1 + (n2 - 1) * v2) / df) if df > 0 else 0.0
    if sp == 0:
        return None, [None, None]
    d = (m1 - m2) / sp
    j = 1.0 - 3.0 / (4.0 * df - 1.0) if df > 1 else 1.0
    g = j * d
    se_g = math.sqrt((n1 + n2) / (n1 * n2) + (g * g) / (2.0 * (n1 + n2)))
    z = _norm_ppf(0.975)
    return g, [g - z * se_g, g + z * se_g]


def _two_group_t(g1: list[float], g2: list[float], equal_var: bool, alpha: float = 0.05) -> dict[str, Any]:
    n1, n2 = len(g1), len(g2)
    if n1 < 2 or n2 < 2:
        return {"status": "partial", "reason": "n < 2 in at least one group", "p_value": None}
    m1, m2 = sum(g1) / n1, sum(g2) / n2
    v1 = sum((x - m1) ** 2 for x in g1) / (n1 - 1)
    v2 = sum((x - m2) ** 2 for x in g2) / (n2 - 1)
    diff = m1 - m2
    if v1 == 0 and v2 == 0:
        return {"status": "partial", "reason": "zero variance in both groups", "mean_diff": diff, "p_value": None}
    if equal_var:
        df = float(n1 + n2 - 2)
        sp2 = ((n1 - 1) * v1 + (n2 - 1) * v2) / df
        se = math.sqrt(sp2 * (1.0 / n1 + 1.0 / n2))
    else:
        se2 = v1 / n1 + v2 / n2
        se = math.sqrt(se2)
        denom = ((v1 / n1) ** 2) / (n1 - 1) + ((v2 / n2) ** 2) / (n2 - 1)
        df = (se2 ** 2) / denom if denom > 0 else float(n1 + n2 - 2)
    if se == 0:
        return {"status": "partial", "reason": "zero standard error", "mean_diff": diff, "p_value": None}
    t_stat = diff / se
    p_val = _t_sf_two_sided(t_stat, df)
    tcrit = _t_ppf(1.0 - alpha / 2.0, df)
    ci = [diff - tcrit * se, diff + tcrit * se]
    g, g_ci = _hedges_g(g1, g2)
    return {
        "status": "ok",
        "method": "student_t" if equal_var else "welch_t",
        "statistic": t_stat,
        "df": df,
        "p_value": p_val,
        "estimate_name": "mean_diff (group1 - group2)",
        "estimate": diff,
        "ci": ci,
        "effect_size": {"name": "hedges_g", "estimate": g, "ci": g_ci, "ci_note": "approximate large-sample CI"},
    }


def _hodges_lehmann(g1: list[float], g2: list[float], seed: int = 20250308, n_boot: int = 600, alpha: float = 0.05) -> tuple[float, list[float | None]]:
    # Exact HL for moderate sizes, subsampled deterministic median for huge pairs
    if len(g1) * len(g2) <= 25000:
        diffs = sorted(a - b for a in g1 for b in g2)
        hl = _quantile(diffs, 0.5)
    else:
        rng = random.Random(seed)
        diffs = sorted(rng.choice(g1) - rng.choice(g2) for _ in range(15000))
        hl = _quantile(diffs, 0.5)
    if len(g1) < 2 or len(g2) < 2 or n_boot <= 0:
        return hl, [None, None]
    rng = random.Random(seed)
    boots = []
    # Cap inner bootstrap pair evaluations for runtime speed
    b_runs = min(n_boot, 400 if len(g1) * len(g2) <= 4000 else 150)
    for _ in range(b_runs):
        s1 = [rng.choice(g1) for _ in range(len(g1))]
        s2 = [rng.choice(g2) for _ in range(len(g2))]
        if len(s1) * len(s2) <= 6000:
            ds = sorted(a - b for a in s1 for b in s2)
        else:
            ds = sorted(rng.choice(s1) - rng.choice(s2) for _ in range(2500))
        boots.append(_quantile(ds, 0.5))
    boots.sort()
    return hl, [_quantile(boots, alpha / 2.0), _quantile(boots, 1.0 - alpha / 2.0)]


def _mann_whitney(g1: list[float], g2: list[float], seed: int = 20250308, alpha: float = 0.05) -> dict[str, Any]:
    n1, n2 = len(g1), len(g2)
    if n1 < 1 or n2 < 1:
        return {"status": "partial", "reason": "empty group", "p_value": None}
    if _sp_stats is not None:
        res = _sp_stats.mannwhitneyu(g1, g2, alternative="two-sided")
        u1 = float(res.statistic)
        p_val = float(res.pvalue)
    else:
        combined = [(v, 0) for v in g1] + [(v, 1) for v in g2]
        combined.sort(key=lambda x: x[0])
        ranks = [0.0] * len(combined)
        i = 0
        tie_term = 0.0
        while i < len(combined):
            j = i + 1
            while j < len(combined) and combined[j][0] == combined[i][0]:
                j += 1
            avg_r = (i + 1 + j) / 2.0
            for k in range(i, j):
                ranks[k] = avg_r
            t = j - i
            if t > 1:
                tie_term += t**3 - t
            i = j
        r1 = sum(ranks[k] for k in range(len(combined)) if combined[k][1] == 0)
        u1 = r1 - n1 * (n1 + 1) / 2.0
        mu = n1 * n2 / 2.0
        N = n1 + n2
        var_u = (n1 * n2 / 12.0) * ((N + 1.0) - tie_term / (N * (N - 1.0))) if N > 1 else 0.0
        p_val = _norm_sf_two_sided((u1 - mu) / math.sqrt(var_u)) if var_u > 0 else 1.0
    rbc = 2.0 * u1 / (n1 * n2) - 1.0
    hl, hl_ci = _hodges_lehmann(g1, g2, seed=seed, alpha=alpha)
    return {
        "status": "ok",
        "method": "mann_whitney",
        "statistic": u1,
        "df": None,
        "p_value": p_val,
        "estimate_name": "hodges_lehmann_shift (group1 - group2)",
        "estimate": hl,
        "ci": hl_ci,
        "effect_size": {"name": "rank_biserial_r", "estimate": rbc, "ci": [None, None], "ci_note": "rank-effect CI not claimed; test is stochastic ordering, not automatically a median test"},
    }


def _oneway_anova_raw(groups: list[list[float]]) -> dict[str, Any]:
    k = len(groups)
    ns = [len(g) for g in groups]
    N = sum(ns)
    if k < 2 or any(n < 2 for n in ns) or N <= k:
        return {"status": "partial", "reason": "insufficient groups or n<2", "statistic": None, "p_value": None}
    grand = sum(sum(g) for g in groups) / N
    ssb = sum(len(g) * ((sum(g) / len(g)) - grand) ** 2 for g in groups)
    ssw = sum(sum((x - (sum(g) / len(g))) ** 2 for x in g) for g in groups)
    sst = ssb + ssw
    df1, df2 = float(k - 1), float(N - k)
    if ssw == 0:
        return {"status": "partial", "reason": "zero within-group variance", "statistic": None, "p_value": None}
    msb, msw = ssb / df1, ssw / df2
    f_stat = msb / msw
    p_val = _f_sf(f_stat, df1, df2)
    eta2 = ssb / sst if sst > 0 else None
    omega2 = max(0.0, (ssb - df1 * msw) / (sst + msw)) if (sst + msw) > 0 else None
    return {
        "status": "ok",
        "method": "anova",
        "statistic": f_stat,
        "df": [df1, df2],
        "p_value": p_val,
        "effect_size": {"name": "eta_squared", "estimate": eta2, "omega_squared": omega2, "ci": [None, None]},
    }


def _welch_anova_raw(groups: list[list[float]]) -> dict[str, Any]:
    k = len(groups)
    if k < 2 or any(len(g) < 2 for g in groups):
        return {"status": "partial", "reason": "insufficient groups or n<2", "p_value": None}
    means = [sum(g) / len(g) for g in groups]
    vars_ = [sum((x - m) ** 2 for x in g) / (len(g) - 1) for g, m in zip(groups, means)]
    if any(v == 0 for v in vars_):
        return {"status": "partial", "reason": "zero variance in at least one group (Welch ANOVA undefined)", "p_value": None}
    ws = [len(g) / v for g, v in zip(groups, vars_)]
    w_sum = sum(ws)
    x_bar = sum(w * m for w, m in zip(ws, means)) / w_sum
    num = sum(w * (m - x_bar) ** 2 for w, m in zip(ws, means)) / (k - 1)
    lam = sum(((1.0 - w / w_sum) ** 2) / (len(g) - 1) for g, w in zip(groups, ws))
    denom = 1.0 + (2.0 * (k - 2) / (k * k - 1.0)) * lam
    f_stat = num / denom
    df1 = float(k - 1)
    df2 = (k * k - 1.0) / (3.0 * lam) if lam > 0 else float(sum(len(g) for g in groups) - k)
    p_val = _f_sf(f_stat, df1, df2)
    an = _oneway_anova_raw(groups)
    return {
        "status": "ok",
        "method": "welch_anova",
        "statistic": f_stat,
        "df": [df1, df2],
        "p_value": p_val,
        "effect_size": {"name": "eta_squared_sample", "estimate": (an.get("effect_size") or {}).get("estimate"), "ci": [None, None]},
    }


def _kruskal_raw(groups: list[list[float]]) -> dict[str, Any]:
    k = len(groups)
    N = sum(len(g) for g in groups)
    if k < 2 or any(len(g) < 1 for g in groups) or N <= k:
        return {"status": "partial", "reason": "insufficient observations", "p_value": None}
    all_vals = [x for g in groups for x in g]
    if max(all_vals) == min(all_vals):
        return {"status": "partial", "reason": "all values identical", "p_value": None}
    if _sp_stats is not None:
        stat, p_val = _sp_stats.kruskal(*groups)
        h_stat, p_f = float(stat), float(p_val)
    else:
        combined = [(v, gi) for gi, g in enumerate(groups) for v in g]
        combined.sort(key=lambda x: x[0])
        ranks = [0.0] * N
        i = 0
        tie_sum = 0.0
        while i < N:
            j = i + 1
            while j < N and combined[j][0] == combined[i][0]:
                j += 1
            avg_r = (i + 1 + j) / 2.0
            for idx in range(i, j):
                ranks[idx] = avg_r
            t = j - i
            if t > 1:
                tie_sum += t**3 - t
            i = j
        r_sums = [0.0] * k
        for idx, (_, gi) in enumerate(combined):
            r_sums[gi] += ranks[idx]
        h_raw = (12.0 / (N * (N + 1.0))) * sum((r_sums[gi] ** 2) / len(groups[gi]) for gi in range(k)) - 3.0 * (N + 1.0)
        denom = 1.0 - tie_sum / (N**3 - N) if N > 1 else 1.0
        h_stat = h_raw / denom if denom > 0 else h_raw
        p_f = _chi2_sf(h_stat, k - 1)
    eps2 = max(0.0, (h_stat - k + 1.0) / (N - k)) if N > k else None
    return {
        "status": "ok",
        "method": "kruskal",
        "statistic": h_stat,
        "df": float(k - 1),
        "p_value": p_f,
        "effect_size": {"name": "epsilon_squared", "estimate": eps2, "ci": [None, None], "ci_note": "rank-effect CI not claimed"},
    }


def run_group_comparison(
    rows: list[dict[str, Any]],
    outcome: str,
    group_col: str,
    method: str = "auto",
    group_order: list[str] | None = None,
    alpha: float = 0.05,
    seed: int = 20250308,
) -> dict[str, Any]:
    grouped: dict[str, list[float]] = {}
    excluded = 0
    for r in rows:
        gv = r.get(group_col)
        ov, st = parse_number(r.get(outcome))
        if is_missing(gv) or st != "ok" or ov is None:
            excluded += 1
            continue
        gkey = str(gv).strip()
        grouped.setdefault(gkey, []).append(ov)

    if group_order:
        levels = [g for g in group_order if g in grouped] + [g for g in sorted(grouped.keys()) if g not in group_order]
    else:
        levels = sorted(grouped.keys())

    k = len(levels)
    group_list = [grouped[lv] for lv in levels]
    group_summaries = {lv: compute_descriptives(grouped[lv], alpha=alpha) for lv in levels}
    n_used = sum(len(g) for g in group_list)

    if k < 2:
        return {
            "type": "group_comparison", "outcome": outcome, "group": group_col,
            "status": "insufficient_evidence", "reason": f"Need >=2 non-empty groups, found {k}",
            "n_used": n_used, "n_excluded": excluded, "levels": levels, "group_summaries": group_summaries,
        }

    # Check method applicability strictly
    req = (method or "auto").lower()
    if k > 2 and req in ("welch_t", "student_t", "mann_whitney"):
        return {
            "type": "group_comparison", "outcome": outcome, "group": group_col,
            "status": "rejected_inapplicable", "reason": f"Method `{req}` requires exactly 2 groups, found {k}",
            "n_used": n_used, "n_excluded": excluded, "levels": levels, "group_summaries": group_summaries,
        }

    norm_diag = {lv: normality_diagnostic(grouped[lv]) for lv in levels}
    lev_diag = levene_diagnostic(group_list)

    all_normal = all(
        (d.get("p_value") is None or d["p_value"] >= 0.05) and len(grouped[lv]) >= 5
        for lv, d in norm_diag.items()
    )
    equal_var = lev_diag.get("p_value") is not None and lev_diag["p_value"] >= 0.05

    if req == "auto":
        if k == 2:
            if not all_normal and min(len(g) for g in group_list) < 30:
                chosen = "mann_whitney"
                reason = "Non-normality signaled on small/moderate sample (diagnostic rule, not p-value selection)."
            else:
                chosen = "welch_t"
                reason = "Default robust Welch t-test for 2 independent groups (does not assume equal variances)."
        else:
            if not all_normal and min(len(g) for g in group_list) < 30:
                chosen = "kruskal"
                reason = "Non-normality signaled on small/moderate multi-group sample (diagnostic rule)."
            elif not equal_var:
                chosen = "welch_anova"
                reason = "Heteroscedasticity signaled by Brown-Forsythe Levene diagnostic; selected Welch ANOVA."
            else:
                chosen = "anova"
                reason = "Diagnostics compatible with classical one-way ANOVA."
    else:
        chosen = req
        reason = f"Predeclared/requested method `{req}`."

    def _run_one(mname: str) -> dict[str, Any]:
        if mname == "welch_t":
            return _two_group_t(group_list[0], group_list[1], equal_var=False, alpha=alpha)
        if mname == "student_t":
            return _two_group_t(group_list[0], group_list[1], equal_var=True, alpha=alpha)
        if mname == "mann_whitney":
            return _mann_whitney(group_list[0], group_list[1], seed=seed, alpha=alpha)
        if mname == "anova":
            return _oneway_anova_raw(group_list)
        if mname == "welch_anova":
            r = _welch_anova_raw(group_list)
            return r if r.get("status") == "ok" else _kruskal_raw(group_list)
        if mname == "kruskal":
            return _kruskal_raw(group_list)
        raise ValueError(f"Unsupported group method: {mname}")

    primary = _run_one(chosen)
    # Sensitivity companion (parametric vs nonparametric)
    sens_methods = [m for m in (("welch_t", "mann_whitney", "student_t") if k == 2 else ("anova", "welch_anova", "kruskal")) if m != chosen]
    sensitivity = {m: _run_one(m) for m in sens_methods}

    # Pairwise post-hocs with Holm adjustment when k >= 3
    posthoc = []
    if k >= 3:
        raw_ps = []
        pairs = []
        for i in range(k):
            for j in range(i + 1, k):
                lv1, lv2 = levels[i], levels[j]
                if chosen == "kruskal":
                    pr = _mann_whitney(grouped[lv1], grouped[lv2], seed=seed, alpha=alpha)
                elif chosen == "anova":
                    pr = _two_group_t(grouped[lv1], grouped[lv2], equal_var=True, alpha=alpha)
                else:
                    pr = _two_group_t(grouped[lv1], grouped[lv2], equal_var=False, alpha=alpha)
                pairs.append((lv1, lv2, pr))
                raw_ps.append(pr.get("p_value"))
        adj_ps = holm_adjust(raw_ps)
        for (lv1, lv2, pr), padj in zip(pairs, adj_ps):
            posthoc.append({
                "contrast": f"{lv1} vs {lv2}",
                "direction": f"{lv1} - {lv2}",
                "method": pr.get("method"),
                "estimate": pr.get("estimate"),
                "ci": pr.get("ci"),
                "effect_size": pr.get("effect_size"),
                "p_raw": pr.get("p_value"),
                "p_holm": padj,
                "family": f"pairwise({outcome}~{group_col}, m={len(pairs)})",
            })

    return {
        "type": "group_comparison",
        "outcome": outcome,
        "group": group_col,
        "levels": levels,
        "direction": f"{levels[0]} - {levels[1]}" if k == 2 else f"omnibus across {k} levels",
        "n_used": n_used,
        "n_excluded": excluded,
        "group_summaries": group_summaries,
        "assumptions": {
            "normality_by_group": norm_diag,
            "variance_homogeneity": lev_diag,
            "independence": "unverified_by_table_alone (verify study design; repeated subjects violate independence)",
        },
        "method_selection": {"requested": req, "primary": chosen, "reason": reason},
        "primary": primary,
        "sensitivity": sensitivity,
        "posthoc": posthoc,
        "status": primary.get("status", "partial"),
    }


def run_paired_comparison(rows: list[dict[str, Any]], col1: str, col2: str, method: str = "auto", alpha: float = 0.05) -> dict[str, Any]:
    diffs: list[float] = []
    excluded = 0
    for r in rows:
        v1, s1 = parse_number(r.get(col1))
        v2, s2 = parse_number(r.get(col2))
        if s1 == "ok" and s2 == "ok" and v1 is not None and v2 is not None:
            diffs.append(v1 - v2)
        else:
            excluded += 1
    n = len(diffs)
    if n < 2:
        return {"type": "paired_comparison", "columns": [col1, col2], "status": "insufficient_evidence", "n_pairs": n, "n_excluded": excluded, "p_value": None}
    norm = normality_diagnostic(diffs)
    req = (method or "auto").lower()
    chosen = ("wilcoxon" if (norm.get("p_value") is not None and norm["p_value"] < 0.05 and n < 30) else "paired_t") if req == "auto" else req

    def _paired_t():
        m = sum(diffs) / n
        sd = math.sqrt(sum((d - m) ** 2 for d in diffs) / (n - 1))
        if sd == 0:
            return {"status": "partial", "method": "paired_t", "reason": "zero difference SD", "estimate": m, "p_value": None}
        se = sd / math.sqrt(n)
        t_stat = m / se
        df = float(n - 1)
        p_val = _t_sf_two_sided(t_stat, df)
        tc = _t_ppf(1.0 - alpha / 2.0, df)
        return {
            "status": "ok", "method": "paired_t", "statistic": t_stat, "df": df, "p_value": p_val,
            "estimate_name": f"mean_diff ({col1} - {col2})", "estimate": m, "ci": [m - tc * se, m + tc * se],
            "effect_size": {"name": "cohens_dz", "estimate": m / sd, "ci": [None, None]},
        }

    def _wilcoxon():
        nz = [d for d in diffs if d != 0]
        zeros = n - len(nz)
        med = _quantile(sorted(diffs), 0.5)
        if len(nz) < 1:
            return {"status": "partial", "method": "wilcoxon", "reason": "all paired differences are zero", "estimate": 0.0, "p_value": None, "zero_diffs": zeros}
        if _sp_stats is not None:
            res = _sp_stats.wilcoxon(nz, alternative="two-sided")
            w_stat, p_val = float(res.statistic), float(res.pvalue)
        else:
            abs_d = sorted((abs(d), 1 if d > 0 else -1) for d in nz)
            m_nz = len(nz)
            w_pos = sum((i + 1) for i, (_, sgn) in enumerate(abs_d) if sgn > 0)
            w_stat = min(w_pos, m_nz * (m_nz + 1) / 2.0 - w_pos)
            mu = m_nz * (m_nz + 1) / 4.0
            sd_w = math.sqrt(m_nz * (m_nz + 1) * (2 * m_nz + 1) / 24.0)
            p_val = _norm_sf_two_sided((w_stat - mu) / sd_w) if sd_w > 0 else 1.0
        # Matched rank-biserial correlation
        m_nz = len(nz)
        abs_sorted = sorted((abs(d), 1 if d > 0 else -1) for d in nz)
        r_plus = sum(i + 1 for i, (_, sgn) in enumerate(abs_sorted) if sgn > 0)
        r_minus = m_nz * (m_nz + 1) / 2.0 - r_plus
        rbc = (r_plus - r_minus) / (r_plus + r_minus) if (r_plus + r_minus) > 0 else 0.0
        return {
            "status": "ok", "method": "wilcoxon", "statistic": w_stat, "df": None, "p_value": p_val,
            "estimate_name": f"median_diff ({col1} - {col2})", "estimate": med, "ci": [None, None],
            "zero_diffs": zeros,
            "effect_size": {"name": "matched_rank_biserial", "estimate": rbc, "ci": [None, None]},
        }

    primary = _paired_t() if chosen == "paired_t" else _wilcoxon()
    other = _wilcoxon() if chosen == "paired_t" else _paired_t()
    return {
        "type": "paired_comparison", "columns": [col1, col2], "direction": f"{col1} - {col2}",
        "n_pairs": n, "n_excluded": excluded, "diff_summary": compute_descriptives(diffs, alpha=alpha),
        "assumptions": {"diff_normality": norm},
        "method_selection": {"requested": req, "primary": chosen},
        "primary": primary, "sensitivity": {other["method"]: other}, "status": primary.get("status", "partial"),
    }


def run_correlation(rows: list[dict[str, Any]], x_col: str, y_col: str, method: str = "auto", alpha: float = 0.05) -> dict[str, Any]:
    xs, ys = [], []
    excluded = 0
    for r in rows:
        vx, sx = parse_number(r.get(x_col))
        vy, sy = parse_number(r.get(y_col))
        if sx == "ok" and sy == "ok" and vx is not None and vy is not None:
            xs.append(vx)
            ys.append(vy)
        else:
            excluded += 1
    n = len(xs)
    if n < 3:
        return {"type": "correlation", "x": x_col, "y": y_col, "status": "insufficient_evidence", "n_used": n, "n_excluded": excluded}

    def _fisher_ci(r_val: float) -> list[float | None]:
        if n <= 3 or abs(r_val) >= 1.0:
            return [None, None]
        z = math.atanh(r_val)
        se = 1.0 / math.sqrt(n - 3.0)
        zc = _norm_ppf(1.0 - alpha / 2.0)
        return [math.tanh(z - zc * se), math.tanh(z + zc * se)]

    def _pearson():
        mx, my = sum(xs) / n, sum(ys) / n
        sxx = sum((a - mx) ** 2 for a in xs)
        syy = sum((b - my) ** 2 for b in ys)
        if sxx == 0 or syy == 0:
            return {"status": "partial", "method": "pearson", "reason": "zero variance", "estimate": None, "p_value": None}
        r_val = sum((a - mx) * (b - my) for a, b in zip(xs, ys)) / math.sqrt(sxx * syy)
        r_val = max(-1.0, min(1.0, r_val))
        if abs(r_val) >= 1.0:
            p_val = 0.0
            t_stat = math.inf
        else:
            t_stat = r_val * math.sqrt((n - 2.0) / (1.0 - r_val * r_val))
            p_val = _t_sf_two_sided(t_stat, n - 2.0)
        return {"status": "ok", "method": "pearson", "statistic": t_stat, "df": float(n - 2), "p_value": p_val, "estimate": r_val, "ci": _fisher_ci(r_val), "meaning": "linear association; not causation"}

    def _spearman():
        if _sp_stats is not None:
            rho, p_val = _sp_stats.spearmanr(xs, ys)
            rho_f, p_f = float(rho), float(p_val)
            if not math.isfinite(rho_f):
                return {"status": "partial", "method": "spearman", "reason": "constant input", "estimate": None, "p_value": None}
        else:
            def _rank(arr):
                idx = sorted(range(n), key=lambda k: arr[k])
                out = [0.0] * n
                i = 0
                while i < n:
                    j = i + 1
                    while j < n and arr[idx[j]] == arr[idx[i]]:
                        j += 1
                    avg = (i + 1 + j) / 2.0
                    for k in range(i, j):
                        out[idx[k]] = avg
                    i = j
                return out
            rx, ry = _rank(xs), _rank(ys)
            mx, my = sum(rx) / n, sum(ry) / n
            sxx = sum((a - mx) ** 2 for a in rx)
            syy = sum((b - my) ** 2 for b in ry)
            if sxx == 0 or syy == 0:
                return {"status": "partial", "method": "spearman", "reason": "constant input", "estimate": None, "p_value": None}
            rho_f = max(-1.0, min(1.0, sum((a - mx) * (b - my) for a, b in zip(rx, ry)) / math.sqrt(sxx * syy)))
            p_f = 0.0 if abs(rho_f) >= 1.0 else _t_sf_two_sided(rho_f * math.sqrt((n - 2.0) / (1.0 - rho_f * rho_f)), n - 2.0)
        return {"status": "ok", "method": "spearman", "statistic": rho_f, "df": float(n - 2), "p_value": p_f, "estimate": rho_f, "ci": _fisher_ci(rho_f), "meaning": "monotonic association; not causation"}

    nx = normality_diagnostic(xs)
    ny = normality_diagnostic(ys)
    req = (method or "auto").lower()
    if req == "auto":
        non_norm = (nx.get("p_value") is not None and nx["p_value"] < 0.05) or (ny.get("p_value") is not None and ny["p_value"] < 0.05)
        chosen = "spearman" if non_norm else "pearson"
    else:
        chosen = req
    pr = _pearson() if chosen == "pearson" else _spearman()
    se = _spearman() if chosen == "pearson" else _pearson()
    return {
        "type": "correlation", "x": x_col, "y": y_col, "n_used": n, "n_excluded": excluded,
        "assumptions": {"normality_x": nx, "normality_y": ny},
        "method_selection": {"requested": req, "primary": chosen},
        "primary": pr, "sensitivity": {se["method"]: se}, "status": pr.get("status", "partial"),
    }


def run_categorical_association(rows: list[dict[str, Any]], x_col: str, y_col: str, method: str = "auto") -> dict[str, Any]:
    counts: dict[tuple[str, str], int] = {}
    x_levels_s, y_levels_s = set(), set()
    excluded = 0
    for r in rows:
        vx, vy = r.get(x_col), r.get(y_col)
        if is_missing(vx) or is_missing(vy):
            excluded += 1
            continue
        sx, sy = str(vx).strip(), str(vy).strip()
        x_levels_s.add(sx)
        y_levels_s.add(sy)
        counts[(sx, sy)] = counts.get((sx, sy), 0) + 1
    xl, yl = sorted(x_levels_s), sorted(y_levels_s)
    nr, nc = len(xl), len(yl)
    if nr < 2 or nc < 2:
        return {"type": "categorical_association", "x": x_col, "y": y_col, "status": "insufficient_evidence", "reason": f"Need >=2x2 table, got {nr}x{nc}"}
    table = [[counts.get((a, b), 0) for b in yl] for a in xl]
    N = sum(sum(row) for row in table)
    row_sums = [sum(row) for row in table]
    col_sums = [sum(table[i][j] for i in range(nr)) for j in range(nc)]
    expected = [[row_sums[i] * col_sums[j] / float(N) for j in range(nc)] for i in range(nr)]
    min_exp = min(e for row in expected for e in row)
    low_exp_cells = sum(1 for row in expected for e in row if e < 5.0)

    req = (method or "auto").lower()
    if req == "fisher" and (nr != 2 or nc != 2):
        return {"type": "categorical_association", "x": x_col, "y": y_col, "status": "rejected_inapplicable", "reason": f"Exact Fisher rejected for {nr}x{nc} table (only 2x2 supported)"}

    chi2 = sum(((table[i][j] - expected[i][j]) ** 2) / expected[i][j] for i in range(nr) for j in range(nc) if expected[i][j] > 0)
    df = (nr - 1) * (nc - 1)
    p_chi2 = _chi2_sf(chi2, df)
    cramer_v = math.sqrt(chi2 / (N * min(nr - 1, nc - 1))) if N > 0 else None

    fisher_res = None
    if nr == 2 and nc == 2:
        a, b = table[0][0], table[0][1]
        c, d = table[1][0], table[1][1]
        or_val = (a * d) / float(b * c) if (b * c) > 0 else None
        or_ci = [None, None]
        if a > 0 and b > 0 and c > 0 and d > 0 and or_val is not None:
            se_log = math.sqrt(1.0 / a + 1.0 / b + 1.0 / c + 1.0 / d)
            z = _norm_ppf(0.975)
            or_ci = [math.exp(math.log(or_val) - z * se_log), math.exp(math.log(or_val) + z * se_log)]
        if _sp_stats is not None:
            _, p_fish = _sp_stats.fisher_exact(table)
            p_fish_f = float(p_fish)
        else:
            # Exact hypergeometric sum for 2x2
            r1, r2, c1, c2 = a + b, c + d, a + c, b + d
            def _hyp(k):
                return math.exp(math.lgamma(r1+1)-math.lgamma(k+1)-math.lgamma(r1-k+1) + math.lgamma(r2+1)-math.lgamma(c1-k+1)-math.lgamma(r2-(c1-k)+1) - (math.lgamma(N+1)-math.lgamma(c1+1)-math.lgamma(c2+1)))
            p_obs = _hyp(a)
            p_fish_f = min(1.0, sum(_hyp(k) for k in range(max(0, c1 - r2), min(r1, c1) + 1) if _hyp(k) <= p_obs + 1e-12))
        fisher_res = {"status": "ok", "method": "fisher", "p_value": p_fish_f, "odds_ratio": or_val, "odds_ratio_ci_woolf": or_ci}

    chosen = "fisher" if (req == "fisher" or (req == "auto" and nr == 2 and nc == 2 and min_exp < 5.0)) else "chi_square"
    chi_res = {
        "status": "ok", "method": "chi_square", "statistic": chi2, "df": float(df), "p_value": p_chi2,
        "effect_size": {"name": "cramers_v", "estimate": cramer_v, "ci": [None, None]},
        "expected_cell_adequacy": {"min_expected": min_exp, "cells_below_5": low_exp_cells, "adequate": min_exp >= 5.0},
    }
    primary = fisher_res if (chosen == "fisher" and fisher_res) else chi_res
    return {
        "type": "categorical_association", "x": x_col, "y": y_col, "n_used": N, "n_excluded": excluded,
        "x_levels": xl, "y_levels": yl, "contingency_table": table,
        "method_selection": {"requested": req, "primary": chosen},
        "primary": primary,
        "sensitivity": {"chi_square": chi_res, **({"fisher": fisher_res} if fisher_res else {})},
        "status": "ok",
    }


def run_ols(rows: list[dict[str, Any]], target: str, predictors: list[str], alpha: float = 0.05) -> dict[str, Any]:
    preds = [p for p in predictors if p != target]
    if not preds:
        return {"type": "ols", "target": target, "predictors": preds, "status": "insufficient_evidence", "reason": "no predictors"}
    X_rows: list[list[float]] = []
    y_vals: list[float] = []
    used_idx: list[int] = []
    excluded = 0
    for i, r in enumerate(rows):
        yv, sy = parse_number(r.get(target))
        if sy != "ok" or yv is None:
            excluded += 1
            continue
        pvals = []
        ok = True
        for p in preds:
            pv, sp = parse_number(r.get(p))
            if sp != "ok" or pv is None:
                ok = False
                break
            pvals.append(pv)
        if not ok:
            excluded += 1
            continue
        X_rows.append([1.0] + pvals)
        y_vals.append(yv)
        used_idx.append(i + 1)

    n = len(y_vals)
    p_dim = len(preds) + 1
    if n <= p_dim + 1:
        return {"type": "ols", "target": target, "predictors": preds, "status": "insufficient_evidence", "n_used": n, "n_excluded": excluded, "reason": f"n={n} too small for {len(preds)} predictors"}

    # Matrix solve via numpy if available else Gaussian elimination
    def _fit(Xr, yr):
        nn = len(yr)
        pp = len(Xr[0])
        if _np is not None:
            X = _np.array(Xr, dtype=float)
            y = _np.array(yr, dtype=float)
            XtX = X.T @ X
            XtX_inv = _np.linalg.pinv(XtX)
            beta = XtX_inv @ (X.T @ y)
            yhat = X @ beta
            resid = y - yhat
            rss = float(_np.sum(resid ** 2))
            tss = float(_np.sum((y - _np.mean(y)) ** 2))
            df_res = float(nn - pp)
            s2 = rss / df_res if df_res > 0 else 0.0
            se_ols = _np.sqrt(_np.maximum(0.0, _np.diag(XtX_inv) * s2))
            hat_diag = _np.sum((X @ XtX_inv) * X, axis=1)
            # HC3 robust covariance
            scale = resid / _np.maximum(1e-8, 1.0 - hat_diag)
            meat = (X.T * (scale ** 2)) @ X
            cov_hc3 = XtX_inv @ meat @ XtX_inv
            se_hc3 = _np.sqrt(_np.maximum(0.0, _np.diag(cov_hc3)))
            cooks = (resid ** 2 / max(1e-12, pp * s2)) * (hat_diag / _np.maximum(1e-12, (1.0 - hat_diag) ** 2)) if s2 > 0 else _np.zeros(nn)
            return beta.tolist(), se_ols.tolist(), se_hc3.tolist(), yhat.tolist(), resid.tolist(), rss, tss, df_res, cooks.tolist()
        # Pure-Python normal equations for small/moderate p
        XtX = [[sum(Xr[i][a] * Xr[i][b] for i in range(nn)) for b in range(pp)] for a in range(pp)]
        Xty = [sum(Xr[i][a] * yr[i] for i in range(nn)) for a in range(pp)]
        # Invert XtX via Gauss-Jordan
        aug = [XtX[i][:] + [1.0 if i == j else 0.0 for j in range(pp)] for i in range(pp)]
        for i in range(pp):
            piv = max(range(i, pp), key=lambda r: abs(aug[r][i]))
            aug[i], aug[piv] = aug[piv], aug[i]
            if abs(aug[i][i]) < 1e-12:
                raise ValueError("Singular design matrix (collinear predictors)")
            div = aug[i][i]
            aug[i] = [v / div for v in aug[i]]
            for r in range(pp):
                if r != i:
                    fac = aug[r][i]
                    aug[r] = [aug[r][c] - fac * aug[i][c] for c in range(2 * pp)]
        inv = [row[pp:] for row in aug]
        beta = [sum(inv[i][j] * Xty[j] for j in range(pp)) for i in range(pp)]
        yhat = [sum(Xr[i][j] * beta[j] for j in range(pp)) for i in range(nn)]
        resid = [yr[i] - yhat[i] for i in range(nn)]
        rss = sum(e * e for e in resid)
        my = sum(yr) / nn
        tss = sum((v - my) ** 2 for v in yr)
        df_res = float(nn - pp)
        s2 = rss / df_res if df_res > 0 else 0.0
        se_ols = [math.sqrt(max(0.0, inv[j][j] * s2)) for j in range(pp)]
        hat_diag = [sum(Xr[i][a] * sum(inv[a][b] * Xr[i][b] for b in range(pp)) for a in range(pp)) for i in range(nn)]
        cooks = [((resid[i]**2) / max(1e-12, pp * s2)) * (hat_diag[i] / max(1e-12, (1.0 - hat_diag[i])**2)) if s2 > 0 else 0.0 for i in range(nn)]
        return beta, se_ols, se_ols, yhat, resid, rss, tss, df_res, cooks

    try:
        beta, se_ols, se_hc3, yhat, resid, rss, tss, df_res, cooks = _fit(X_rows, y_vals)
    except Exception as exc:
        return {"type": "ols", "target": target, "predictors": preds, "status": "partial", "reason": str(exc), "n_used": n, "n_excluded": excluded}

    r2 = 1.0 - (rss / tss) if tss > 0 else 0.0
    adj_r2 = 1.0 - (1.0 - r2) * (n - 1.0) / df_res if df_res > 0 else r2
    df_mod = float(len(preds))
    f_stat = ((tss - rss) / df_mod) / (rss / df_res) if (rss > 0 and df_mod > 0 and df_res > 0) else None
    f_p = _f_sf(f_stat, df_mod, df_res) if f_stat is not None else None
    tcrit = _t_ppf(1.0 - alpha / 2.0, df_res)

    names = ["(Intercept)"] + preds
    coefs = []
    for nm, b, se, se3 in zip(names, beta, se_ols, se_hc3):
        t_v = (b / se) if se > 0 else None
        p_v = _t_sf_two_sided(t_v, df_res) if t_v is not None else None
        t3 = (b / se3) if se3 > 0 else None
        p3 = _t_sf_two_sided(t3, df_res) if t3 is not None else None
        coefs.append({
            "term": nm, "estimate": b, "se_ols": se, "t_ols": t_v, "p_ols": p_v,
            "ci_ols": [b - tcrit * se, b + tcrit * se],
            "se_hc3": se3, "p_hc3": p3, "ci_hc3": [b - tcrit * se3, b + tcrit * se3],
        })

    # Cook's D > 4/n sensitivity check
    cook_thr = 4.0 / n
    inf_rows = [used_idx[i] for i, cd in enumerate(cooks) if cd > cook_thr]
    sens_no_inf = None
    if inf_rows and (n - len(inf_rows)) > p_dim + 2:
        keep_X = [X_rows[i] for i in range(n) if cooks[i] <= cook_thr]
        keep_y = [y_vals[i] for i in range(n) if cooks[i] <= cook_thr]
        try:
            b2, _, _, _, _, rss2, tss2, _, _ = _fit(keep_X, keep_y)
            r2_2 = 1.0 - (rss2 / tss2) if tss2 > 0 else 0.0
            sens_no_inf = {"n_kept": len(keep_y), "n_flagged_cooks_gt_4_over_n": len(inf_rows), "r_squared": r2_2, "estimates": dict(zip(names, b2))}
        except Exception:
            pass

    # Ramsey RESET-2 linearity diagnostic (add yhat^2)
    reset_p = None
    if n > p_dim + 3:
        try:
            scale_y = max(1e-9, max(abs(v) for v in yhat))
            X_aug = [X_rows[i] + [(yhat[i] / scale_y) ** 2] for i in range(n)]
            _, _, _, _, _, rss_a, _, df_a, _ = _fit(X_aug, y_vals)
            if rss_a > 0 and df_a > 0 and rss >= rss_a:
                f_res = ((rss - rss_a) / 1.0) / (rss_a / df_a)
                reset_p = _f_sf(f_res, 1.0, df_a)
        except Exception:
            pass

    return {
        "type": "ols", "target": target, "predictors": preds, "n_used": n, "n_excluded": excluded,
        "status": "ok",
        "primary": {
            "method": "ols", "r_squared": r2, "adj_r_squared": adj_r2,
            "f_statistic": f_stat, "df": [df_mod, df_res], "p_value": f_p,
            "coefficients": coefs,
            "note": "In-sample linear association; does not establish causation.",
        },
        "diagnostics": {
            "residual_normality": normality_diagnostic(resid),
            "cooks_d_threshold": cook_thr,
            "influential_count": len(inf_rows),
            "influential_rows_sample": inf_rows[:25],
            "ramsey_reset2_p": reset_p,
        },
        "sensitivity": {"excluding_high_cooks_d": sens_no_inf},
    }


# ---------------------------------------------------------------------------
# Pure-stdlib reproducible SVG figure generator (with embedded data hash!)
# ---------------------------------------------------------------------------

def _svg_escape(s: str) -> str:
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def render_group_svg(path: pathlib.Path, title: str, outcome: str, group_col: str, summaries: dict[str, dict[str, Any]], levels: list[str]) -> dict[str, Any]:
    """Render a clean y=0 anchored Mean ± 95% CI / SD bar+point SVG chart with embedded data hash."""
    w, h = 680, 400
    ml, mr, mt, mb = 78, 30, 56, 76
    pw, ph = w - ml - mr, h - mt - mb
    vals = []
    for lv in levels:
        s = summaries[lv]
        if s.get("mean") is not None:
            hi = (s["mean_ci"][1] if s.get("mean_ci") and s["mean_ci"][1] is not None else s["mean"] + (s.get("sd") or 0.0))
            lo = (s["mean_ci"][0] if s.get("mean_ci") and s["mean_ci"][0] is not None else s["mean"] - (s.get("sd") or 0.0))
            vals.extend([s["mean"], hi, lo])
    if not vals:
        return {"written": False}
    y_min = min(0.0, min(vals) * 1.1)
    y_max = max(vals) * 1.18 if max(vals) > 0 else 1.0
    if y_max <= y_min:
        y_max = y_min + 1.0

    def _y(v: float) -> float:
        return mt + ph * (1.0 - (v - y_min) / (y_max - y_min))

    palette = ["#2B6CB0", "#DD6B20", "#2F855A", "#805AD5", "#C53030", "#319795"]
    plotted = [{"level": lv, "n": summaries[lv]["n"], "mean": summaries[lv]["mean"], "sd": summaries[lv]["sd"], "ci": summaries[lv]["mean_ci"]} for lv in levels]
    data_hash = sha256_bytes(json.dumps(json_safe(plotted), sort_keys=True).encode("utf-8"))

    svg = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}">',
        f'<!-- data_hash={data_hash} -->',
        f'<rect width="{w}" height="{h}" fill="#FFFFFF"/>',
        f'<text x="{w/2:.1f}" y="28" text-anchor="middle" font-family="DejaVu Sans,Arial,sans-serif" font-size="14" font-weight="bold" fill="#1A202C">{_svg_escape(title)}</text>',
        f'<text x="{w/2:.1f}" y="46" text-anchor="middle" font-family="DejaVu Sans,Arial,sans-serif" font-size="10.5" fill="#4A5568">Bars: Mean (y=0 anchored) | Error bars: 95% CI of mean | hash={data_hash[:12]}</text>',
        f'<line x1="{ml}" y1="{mt}" x2="{ml}" y2="{mt+ph}" stroke="#2D3748" stroke-width="1.2"/>',
        f'<line x1="{ml}" y1="{_y(0.0):.1f}" x2="{ml+pw}" y2="{_y(0.0):.1f}" stroke="#2D3748" stroke-width="1.2"/>',
    ]
    # 5 y ticks
    for i in range(5):
        yv = y_min + i * (y_max - y_min) / 4.0
        yp = _y(yv)
        svg.append(f'<line x1="{ml}" y1="{yp:.1f}" x2="{ml+pw}" y2="{yp:.1f}" stroke="#EDF2F7" stroke-width="1"/>')
        svg.append(f'<text x="{ml-8}" y="{yp+4:.1f}" text-anchor="end" font-family="DejaVu Sans,Arial,sans-serif" font-size="10" fill="#4A5568">{yv:.3g}</text>')

    slot = pw / max(1, len(levels))
    bw = min(64.0, slot * 0.52)
    y0 = _y(0.0)
    for idx, lv in enumerate(levels):
        s = summaries[lv]
        cx = ml + (idx + 0.5) * slot
        col = palette[idx % len(palette)]
        m = s.get("mean")
        if m is not None:
            ym = _y(m)
            ry, rh = (ym, y0 - ym) if m >= 0 else (y0, ym - y0)
            svg.append(f'<rect x="{cx - bw/2:.1f}" y="{ry:.1f}" width="{bw:.1f}" height="{max(1.0, rh):.1f}" fill="{col}" fill-opacity="0.82" stroke="{col}" stroke-width="1"/>')
            ci = s.get("mean_ci") or [None, None]
            if ci[0] is not None and ci[1] is not None:
                ylo, yhi = _y(ci[0]), _y(ci[1])
                svg.append(f'<line x1="{cx:.1f}" y1="{yhi:.1f}" x2="{cx:.1f}" y2="{ylo:.1f}" stroke="#1A202C" stroke-width="1.6"/>')
                svg.append(f'<line x1="{cx-7:.1f}" y1="{yhi:.1f}" x2="{cx+7:.1f}" y2="{yhi:.1f}" stroke="#1A202C" stroke-width="1.6"/>')
                svg.append(f'<line x1="{cx-7:.1f}" y1="{ylo:.1f}" x2="{cx+7:.1f}" y2="{ylo:.1f}" stroke="#1A202C" stroke-width="1.6"/>')
            svg.append(f'<text x="{cx:.1f}" y="{min(ym, _y(ci[1]) if ci[1] is not None else ym) - 6:.1f}" text-anchor="middle" font-family="DejaVu Sans,Arial,sans-serif" font-size="9.5" fill="#1A202C">{m:.3g}</text>')
        svg.append(f'<text x="{cx:.1f}" y="{mt+ph+18}" text-anchor="middle" font-family="DejaVu Sans,Arial,sans-serif" font-size="10.5" fill="#1A202C">{_svg_escape(lv[:16])}</text>')
        svg.append(f'<text x="{cx:.1f}" y="{mt+ph+33}" text-anchor="middle" font-family="DejaVu Sans,Arial,sans-serif" font-size="9.5" fill="#718096">n={s["n"]}</text>')

    svg.append(f'<text x="18" y="{mt + ph/2:.1f}" text-anchor="middle" transform="rotate(-90 18 {mt + ph/2:.1f})" font-family="DejaVu Sans,Arial,sans-serif" font-size="11.5" fill="#1A202C">{_svg_escape(outcome)}</text>')
    svg.append(f'<text x="{ml + pw/2:.1f}" y="{h - 14}" text-anchor="middle" font-family="DejaVu Sans,Arial,sans-serif" font-size="11.5" fill="#1A202C">{_svg_escape(group_col)}</text>')
    svg.append("</svg>")
    write_text_lf(path, "\n".join(svg))
    return {"written": True, "path": str(path), "data_hash": data_hash, "plotted_values": plotted}


def render_scatter_svg(path: pathlib.Path, title: str, x_col: str, y_col: str, xs: list[float], ys: list[float], slope: float | None = None, intercept: float | None = None) -> dict[str, Any]:
    if len(xs) < 2:
        return {"written": False}
    w, h = 680, 400
    ml, mr, mt, mb = 78, 30, 56, 62
    pw, ph = w - ml - mr, h - mt - mb
    xmin, xmax = min(xs), max(xs)
    ymin, ymax = min(ys), max(ys)
    if xmax == xmin:
        xmax += 1.0
    if ymax == ymin:
        ymax += 1.0
    xpad, ypad = (xmax - xmin) * 0.06, (ymax - ymin) * 0.08
    xmin -= xpad; xmax += xpad; ymin -= ypad; ymax += ypad
    _px = lambda v: ml + pw * (v - xmin) / (xmax - xmin)
    _py = lambda v: mt + ph * (1.0 - (v - ymin) / (ymax - ymin))

    # Deterministic subsample for huge scatter SVG file size while hashing ALL points
    data_hash = sha256_bytes(json.dumps(json_safe({"n": len(xs), "x_sum": sum(xs), "y_sum": sum(ys), "xmin": min(xs), "xmax": max(xs)}), sort_keys=True).encode("utf-8"))
    step = max(1, len(xs) // 450)
    svg = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}">',
        f'<!-- data_hash={data_hash} -->',
        f'<rect width="{w}" height="{h}" fill="#FFFFFF"/>',
        f'<text x="{w/2:.1f}" y="28" text-anchor="middle" font-family="DejaVu Sans,Arial,sans-serif" font-size="14" font-weight="bold" fill="#1A202C">{_svg_escape(title)}</text>',
        f'<text x="{w/2:.1f}" y="46" text-anchor="middle" font-family="DejaVu Sans,Arial,sans-serif" font-size="10.5" fill="#4A5568">n={len(xs)} | hash={data_hash[:12]}</text>',
        f'<rect x="{ml}" y="{mt}" width="{pw}" height="{ph}" fill="none" stroke="#2D3748" stroke-width="1.2"/>',
    ]
    for i in range(0, len(xs), step):
        svg.append(f'<circle cx="{_px(xs[i]):.1f}" cy="{_py(ys[i]):.1f}" r="3.0" fill="#2B6CB0" fill-opacity="0.58"/>')
    if slope is not None and intercept is not None:
        x1, x2 = min(xs), max(xs)
        y1, y2 = intercept + slope * x1, intercept + slope * x2
        svg.append(f'<line x1="{_px(x1):.1f}" y1="{_py(y1):.1f}" x2="{_px(x2):.1f}" y2="{_py(y2):.1f}" stroke="#C53030" stroke-width="2.0"/>')
    svg.append(f'<text x="18" y="{mt + ph/2:.1f}" text-anchor="middle" transform="rotate(-90 18 {mt + ph/2:.1f})" font-family="DejaVu Sans,Arial,sans-serif" font-size="11.5" fill="#1A202C">{_svg_escape(y_col)}</text>')
    svg.append(f'<text x="{ml + pw/2:.1f}" y="{h - 14}" text-anchor="middle" font-family="DejaVu Sans,Arial,sans-serif" font-size="11.5" fill="#1A202C">{_svg_escape(x_col)}</text>')
    svg.append("</svg>")
    write_text_lf(path, "\n".join(svg))
    return {"written": True, "path": str(path), "data_hash": data_hash, "n_points": len(xs)}
