"""Column/table profiling: what the data actually look like, and what could
go wrong if they were plotted naively."""
from __future__ import annotations

from .stats import iqr_bounds, median
from .util import unique_in_order


def _severity_warnings(table):
    out = []
    n = table.n_rows
    for col in table.columns.values():
        miss_frac = col.n_missing / n if n else 0
        if col.kind == "empty":
            out.append({"code": "empty_column", "severity": "warning", "column": col.name,
                        "message": f"column {col.name!r} has no usable value"})
            continue
        if miss_frac >= 0.5 and col.n_missing:
            out.append({"code": "mostly_missing", "severity": "warning", "column": col.name,
                        "message": f"column {col.name!r}: {col.n_missing}/{n} values missing"})
        elif col.n_missing:
            out.append({"code": "some_missing", "severity": "info", "column": col.name,
                        "message": f"column {col.name!r}: {col.n_missing}/{n} values missing"})
        if col.is_numeric:
            vals = col.present()
            if len(vals) < 3:
                out.append({"code": "low_n", "severity": "warning", "column": col.name,
                            "message": f"column {col.name!r}: only {len(vals)} numeric values; "
                                       "no error bars or tests will be drawn"})
            if len(vals) > 1 and min(vals) == max(vals):
                out.append({"code": "constant", "severity": "warning", "column": col.name,
                            "message": f"column {col.name!r} is constant ({vals[0]})"})
            b = iqr_bounds(vals)
            if b and b["n_outliers"]:
                out.append({"code": "outliers", "severity": "info", "column": col.name,
                            "message": f"column {col.name!r}: {b['n_outliers']} value(s) outside "
                                       f"1.5xIQR [{b['low']:.4g}, {b['high']:.4g}]; kept, not dropped"})
        elif col.kind in ("categorical", "boolean"):
            levels = unique_in_order([str(v) for v in col.present()])
            if len(levels) > 8:
                out.append({"code": "many_categories", "severity": "warning", "column": col.name,
                            "message": f"column {col.name!r}: {len(levels)} categories; a single "
                                       "colour legend would be unreadable - facet or top-k with "
                                       "an explicit 'Other' bucket is recommended"})
            counts = {}
            for v in col.present():
                counts[str(v)] = counts.get(str(v), 0) + 1
            small = [k for k, c in counts.items() if c < 3]
            if small and len(counts) > 1:
                out.append({"code": "small_groups", "severity": "warning", "column": col.name,
                            "message": f"column {col.name!r}: {len(small)} group(s) with n<3 "
                                       f"(e.g. {small[:3]}); group comparisons will be flagged"})
        elif col.kind == "datetime":
            vals = col.present()
            if len(set(vals)) < 2:
                out.append({"code": "constant_time", "severity": "warning", "column": col.name,
                            "message": f"column {col.name!r} has a single timestamp"})
    if n < 10:
        out.append({"code": "tiny_table", "severity": "warning",
                    "message": f"only {n} rows; distributional summaries are unreliable"})
    return out


def profile_table(table):
    """Return a JSON-able profile used for chart recommendation and reports."""
    cols = []
    for c in table.columns.values():
        d = c.to_dict()
        vals = c.present()
        if c.is_numeric and len(vals) >= 3:
            d["n_present"] = len(vals)
            d["iqr"] = iqr_bounds(vals)
        elif c.kind in ("categorical", "boolean", "id"):
            counts = {}
            for v in vals:
                counts[str(v)] = counts.get(str(v), 0) + 1
            top = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:8]
            d["n_levels"] = len(counts)
            d["top_levels"] = [{"level": k, "n": v} for k, v in top]
            d["min_group_n"] = min(counts.values()) if counts else 0
        elif c.kind == "datetime" and vals:
            d["span_days"] = (max(vals) - min(vals)).total_seconds() / 86400
        cols.append(d)
    cats = [c for c in table.columns.values() if c.kind in ("categorical", "boolean")]
    nums = [c for c in table.columns.values() if c.is_numeric]
    dts = [c for c in table.columns.values() if c.kind == "datetime"]
    return {
        "n_rows": table.n_rows,
        "n_cols": table.n_cols,
        "n_duplicate_rows": table.duplicate_row_count(),
        "n_numeric": len(nums),
        "n_categorical": len(cats),
        "n_datetime": len(dts),
        "columns": cols,
        "warnings": _severity_warnings(table),
        "issues": table.issues,
        "shapes": {
            "long": bool(cats and nums),
            "wide": bool(len(nums) >= 2 and not cats),
            "time_series": bool(dts and nums),
            "matrix_like": bool(len(nums) >= 3),
        },
    }
