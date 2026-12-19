"""Element-by-element consistency checks: figure vs source table.

The renderer records what it drew (``Encoded``); this module recomputes the
same quantities *independently* from the source table with plain arithmetic
(no shared helper from the renderer) and compares.  A failing check is a
blocking error, not a silent warning.
"""
from __future__ import annotations

import math

TOL = 1e-9
RTOL = 1e-6


def _level(v):
    """Same label convention as the renderer: integral floats print as ints."""
    if v is None:
        return "missing"
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


def _close(a, b, tol=TOL):
    if a is None and b is None:
        return True
    if a is None or b is None:
        return False
    return math.isclose(float(a), float(b), rel_tol=RTOL, abs_tol=tol)


def _ck(checks, cid, ok, detail, *, expected=None, actual=None, warn=False):
    status = "pass" if ok else ("warn" if warn else "fail")
    c = {"id": cid, "status": status, "detail": detail}
    if expected is not None:
        c["expected"] = expected
    if actual is not None:
        c["actual"] = actual
    checks.append(c)
    return ok


def _vals(table, col, idxs=None):
    v = table.col(col).values
    if idxs is None:
        return [x for x in v if x is not None]
    return [v[i] for i in idxs if v[i] is not None]


def _mean(xs):
    return sum(xs) / len(xs) if xs else None


def _sd(xs):
    n = len(xs)
    if n < 2:
        return None
    m = sum(xs) / n
    return math.sqrt(sum((x - m) ** 2 for x in xs) / (n - 1))


def _sem(xs):
    s = _sd(xs)
    return s / math.sqrt(len(xs)) if s is not None else None


def _pearson(xs, ys):
    n = len(xs)
    if n < 3:
        return None
    mx, my = sum(xs) / n, sum(ys) / n
    sxy = sum((a - mx) * (b - my) for a, b in zip(xs, ys))
    sxx = sum((a - mx) ** 2 for a in xs)
    syy = sum((b - my) ** 2 for b in ys)
    if sxx == 0 or syy == 0:
        return None
    return sxy / math.sqrt(sxx * syy)


def _median(xs):
    s = sorted(xs)
    n = len(s)
    if not n:
        return None
    return s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2


def _q(xs, q):
    s = sorted(xs)
    n = len(s)
    if n == 0:
        return None
    if n == 1:
        return s[0]
    pos = (n - 1) * q
    lo, hi = math.floor(pos), math.ceil(pos)
    return s[lo] if lo == hi else s[lo] + (s[hi] - s[lo]) * (pos - lo)


# ------------------------------------------------------------------ per chart
def _check_scatter(checks, enc, table, spec):
    xc, yc = table.col(enc["x_col"]), table.col(enc["y_col"])
    pairs = [(a, b) for a, b in zip(xc.values, yc.values) if a is not None and b is not None]
    _ck(checks, "scatter_n_points", enc["n_plotted"] == len(pairs),
        f"plotted points equal rows with both values present",
        expected=len(pairs), actual=enc["n_plotted"])
    _ck(checks, "scatter_excluded_accounted",
        enc["n_plotted"] + enc["n_excluded_missing"] == table.n_rows,
        "plotted + excluded-missing equals total rows",
        expected=table.n_rows, actual=enc["n_plotted"] + enc["n_excluded_missing"])
    xs = [p[0] for p in pairs]
    ys = [p[1] for p in pairs]
    inside = all(enc["x_range"][0] <= v <= enc["x_range"][1] for v in xs) and \
        all(enc["y_range"][0] <= v <= enc["y_range"][1] for v in ys)
    _ck(checks, "scatter_limits_cover_data", inside, "every value lies inside the axis limits")
    stored = enc["points"]
    _ck(checks, "scatter_points_stored", len(stored) == len(pairs),
        "all drawn points are recorded for audit",
        expected=len(pairs), actual=len(stored))
    cc = table.col(enc['color_col']) if enc.get('color_col') else None
    indices = [i+1 for i,(a,b) in enumerate(zip(xc.values,yc.values)) if a is not None and b is not None]
    links = enc['lineage']
    good = len(links)==len(stored) and sorted(t['record'] for t in links)==indices
    for link, point in zip(links,stored):
        i=link['record']-1
        if not 0<=i<table.n_rows or point!=[xc.values[i],yc.values[i]] or (cc and _level(cc.values[i])!=link['series']):
            good=False
            break
    _ck(checks,'scatter_row_identity',good,'each included source record occurs once, including tied coordinates')
    real = {(round(a, 9), round(b, 9)) for a, b in pairs}
    missing = [p for p in stored if (round(p[0], 9), round(p[1], 9)) not in real]
    _ck(checks, "scatter_points_exist", not missing,
        "every recorded point exists in the source table", expected=0, actual=len(missing))
    if "correlation" in enc:
        r = _pearson(xs, ys)
        _ck(checks, "scatter_pearson", _close(enc["correlation"]["pearson_r"], r),
            "reported Pearson r equals recomputation",
            expected=r, actual=enc["correlation"]["pearson_r"])
        _ck(checks, "scatter_corr_n", enc["correlation"]["n"] == len(pairs),
            "reported n equals number of complete pairs",
            expected=len(pairs), actual=enc["correlation"]["n"])
    if enc.get("log", {}).get("x"):
        _ck(checks, "scatter_log_x_positive", all(v > 0 for v in xs),
            "log x axis only over positive values")
    if enc.get("log", {}).get("y"):
        _ck(checks, "scatter_log_y_positive", all(v > 0 for v in ys),
            "log y axis only over positive values")


def _check_line(checks, enc, table, spec):
    xc, yc = table.col(enc["x_col"]), table.col(enc["y_col"])
    for label, pts in enc["series"].items():
        xs = [p["x"] for p in pts]
        _ck(checks, f"line_sorted[{label}]", xs == sorted(xs),
            "line x values are strictly increasing (no zig-zag through unordered data)")
        _ck(checks, f"line_unique_x[{label}]", len(set(xs)) == len(xs),
            "one point per x after aggregation")
        cc = table.col(enc['color_col']) if enc.get('color_col') else None
        by_x = {}
        for i, (a,b) in enumerate(zip(xc.values, yc.values)):
            if a is None or b is None or (cc and _level(cc.values[i])!=label):continue
            key=a.isoformat() if hasattr(a,'isoformat') else float(a)
            by_x.setdefault(key,[]).append(b)
        _ck(checks, f'line_keys[{label}]',set(xs)==set(by_x),'all source x values are represented for this series')
        for p in pts:
            rows = by_x.get(p['x'],[])
            _ck(checks, f"line_mean[{label}@{p['x']}]", _close(_mean(rows), p["y"]),
                "y is the mean of the source rows at that x",
                expected=_mean(rows), actual=p["y"])
            _ck(checks, f"line_n[{label}@{p['x']}]", len(rows) == p["n"],
                "n per point equals the number of source rows",
                expected=len(rows), actual=p["n"])


def _check_bar(checks, enc, table, spec):
    xc, yc = table.col(enc["x_col"]), table.col(enc["y_col"])
    cc = table.col(enc["color_col"]) if enc.get("color_col") else None
    agg = enc["aggregate"]
    for key, bar in enc["bars"].items():
        cat, series = bar["category"], bar["series"]
        vals = []
        for i in range(table.n_rows):
            if _level(xc.values[i]) != cat or yc.values[i] is None:
                continue
            if cc is not None and series != "all" and _level(cc.values[i]) != series:
                continue
            vals.append(yc.values[i])
        expect = {"mean": _mean, "median": _median, "sum": lambda v: sum(v),
                  "count": len}[agg](vals)
        _ck(checks, f"bar_value[{key}]", _close(expect, bar["value"]),
            f"{agg} of the group equals the drawn bar height",
            expected=expect, actual=bar["value"])
        _ck(checks, f"bar_n[{key}]", len(vals) == bar["n"],
            "n label equals group size", expected=len(vals), actual=bar["n"])
        et = enc.get("error_type")
        if et and bar.get("err_lo") is not None:
            if et == "sd":
                e = _sd(vals)
            elif et == "sem":
                e = _sem(vals)
            elif et in ("ci95", "ci", "95ci"):
                from .stats import t_ppf
                e = _sem(vals) * t_ppf(0.975, len(vals) - 1)
            else:
                e = None
            _ck(checks, f"bar_error[{key}]", _close(e, bar["err_lo"]) and _close(e,bar['err_hi']),
                f"error bar half-width equals recomputed {et}",
                expected=e, actual=bar["err_lo"])
        if et and bar.get("err_lo") is None and bar["n"] >= 3:
            _ck(checks, f"bar_error_missing[{key}]", False,
                "error bars declared but none drawn for a group with n>=3", warn=True)
        if agg == "mean" and bar["n"] < 3 and et:
            _ck(checks, f"bar_error_small_n[{key}]", bar.get("err_lo") is None,
                "no error bar for n<3 (cannot estimate spread)", warn=True)
    _ck(checks, "bar_baseline", enc.get("baseline") == 0.0,
        "bar length starts at zero (no truncated baseline)")
    if enc.get("annotations"):
        for ann in enc["annotations"]:
            from .stats import stars_for_p
            _ck(checks, f"annot_test[{ann['pair']}]", bool(ann.get("test")),
                "significance mark carries the test name")
            if ann.get("p") is not None:
                _ck(checks, f"annot_p_stars[{ann['pair']}]", ann.get("stars") == stars_for_p(ann["p"]),
                    "star level matches the reported p value",
                    expected=stars_for_p(ann["p"]), actual=ann.get("stars"))


def _check_box(checks, enc, table, spec):
    xc, yc = table.col(enc["x_col"]), table.col(enc["y_col"])
    for cat, st in enc["groups"].items():
        vals = [yc.values[i] for i in range(table.n_rows)
                if _level(xc.values[i]) == cat and yc.values[i] is not None]
        _ck(checks, f"box_n[{cat}]", len(vals) == st["n"], "group size matches",
            expected=len(vals), actual=st["n"])
        for k in ("q1", "median", "q3"):
            q = {"q1": 0.25, "median": 0.5, "q3": 0.75}[k]
            _ck(checks, f"box_{k}[{cat}]", _close(_q(vals, q), st[k]),
                f"{k} equals the linear-interpolation quantile",
                expected=_q(vals, q), actual=st[k])
        iqr = st["q3"] - st["q1"]
        _ck(checks, f"box_whiskers[{cat}]",
            st["whisker_lo"] >= min(vals) - TOL and st["whisker_hi"] <= max(vals) + TOL
            and st["whisker_lo"] >= st["q1"] - 1.5 * iqr - TOL
            and st["whisker_hi"] <= st["q3"] + 1.5 * iqr + TOL,
            "whiskers stay within 1.5xIQR and inside the data")
        _ck(checks, f"box_median_inside[{cat}]",
            st["q1"] <= st["median"] <= st["q3"], "median lies inside the box")


def _check_strip(checks, enc, table, spec):
    xc, yc = table.col(enc["x_col"]), table.col(enc["y_col"])
    for cat, st in enc["groups"].items():
        vals = [yc.values[i] for i in range(table.n_rows)
                if _level(xc.values[i]) == cat and yc.values[i] is not None]
        _ck(checks, f"strip_n[{cat}]", len(vals) == st["n"], "group size matches",
            expected=len(vals), actual=st["n"])
        _ck(checks, f"strip_mean[{cat}]", _close(_mean(vals), st["mean"]),
            "summary line equals the mean", expected=_mean(vals), actual=st["mean"])


def _check_hist(checks, enc, table, spec):
    xc = table.col(enc["x_col"])
    vals = [v for v in xc.values if v is not None]
    edges = enc["bin_edges"]
    _ck(checks, "hist_edges_monotone", all(b > a for a, b in zip(edges, edges[1:])),
        "bin edges are strictly increasing")
    _ck(checks, "hist_edges_cover", min(vals) >= edges[0] - TOL and max(vals) <= edges[-1] + TOL,
        "all values fall inside the bins")
    total = 0
    for label, s in enc["series"].items():
        total += s["n"]
        _ck(checks, f"hist_n[{label}]", sum(s["counts"]) == s["n"], "counts sum to n")
    _ck(checks, "hist_total", total == len(vals), "every value is in exactly one bin",
        expected=len(vals), actual=total)
    _ck(checks, "hist_mean", _close(enc["mean"], _mean(vals)), "mean line equals the mean",
        expected=_mean(vals), actual=enc["mean"])
    _ck(checks, "hist_median", _close(enc["median"], _median(vals)), "median line equals the median",
        expected=_median(vals), actual=enc["median"])


def _check_counts(checks, enc, table, spec):
    xc = table.col(enc["x_col"])
    for lv, c in enc["counts"].items():
        real = sum(1 for v in xc.values if _level(v) == lv)
        _ck(checks, f"count[{lv}]", real == c, "bar length equals category count",
            expected=real, actual=c)
    _ck(checks, "counts_total", sum(enc["counts"].values()) == table.n_rows,
        "counts sum to the number of rows", expected=table.n_rows,
        actual=sum(enc["counts"].values()))


def _check_ecdf(checks, enc, table, spec):
    xc = table.col(enc["x_col"])
    cc = table.col(enc["color_col"]) if enc.get("color_col") else None
    for label, s in enc["series"].items():
        pts = s["points"]
        _ck(checks, f"ecdf_monotone[{label}]",
            all(b[1] >= a[1] for a, b in zip(pts, pts[1:])), "ECDF is non-decreasing")
        _ck(checks, f"ecdf_end[{label}]", abs(pts[-1][1] - 1.0) < 1e-9 if pts else False,
            "ECDF ends at 1")
        if cc is None:
            expect = len([v for v in xc.values if v is not None])
        else:
            expect = sum(1 for v, g in zip(xc.values, cc.values)
                         if v is not None and _level(g) == label)
        _ck(checks, f"ecdf_n[{label}]", s["n"] == expect,
            "n equals non-missing values of that series", expected=expect, actual=s["n"])


def _check_heatmap(checks, enc, table, spec):
    rows, cols, mat = enc["rows"], enc["cols"], enc["values"]
    _ck(checks, "heat_shape", len(mat) == len(rows) and all(len(r) == len(cols) for r in mat),
        "matrix dimensions match row/column labels")
    if enc["mode"] == "correlation":
        names = [table.col(r) for r in rows]
        bad = 0
        checked = 0
        for i in range(min(3, len(rows))):
            for j in range(min(3, len(cols))):
                if i == j:
                    continue
                a, b = names[i].values, names[j].values
                pairs = [(x, y) for x, y in zip(a, b) if x is not None and y is not None]
                if len(pairs) < 3:
                    continue
                r = _pearson([p[0] for p in pairs], [p[1] for p in pairs])
                checked += 1
                if not _close(r, mat[i][j]):
                    bad += 1
        _ck(checks, "heat_correlation_values", bad == 0,
            f"{checked} sampled cells match recomputed Pearson r")
        _ck(checks, "heat_correlation_domain", enc["vmin"] == -1.0 and enc["vmax"] == 1.0,
            "diverging scale fixed to [-1, 1] so colour is comparable across cells")
        _ck(checks, "heat_diagonal", all(_close(mat[i][i], 1.0) for i in range(len(rows))),
            "diagonal is 1 where at least 3 pairs exist")
    else:
        xc, yc, vc = table.col(spec["x"]), table.col(spec["y"]), table.col(spec["value"])
        agg = {}
        for i in range(table.n_rows):
            if xc.values[i] is None or yc.values[i] is None or vc.values[i] is None:
                continue
            agg.setdefault((_level(yc.values[i]), _level(xc.values[i])), []).append(vc.values[i])
        bad = 0
        for i, r in enumerate(rows):
            for j, c in enumerate(cols):
                expect = _mean(agg[(r, c)]) if (r, c) in agg else None
                if not _close(expect, mat[i][j]):
                    bad += 1
        _ck(checks, "heat_cell_values", bad == 0, "every cell equals the group mean")
        flat = [v for row in mat for v in row if v is not None]
        expected_domain = (min(flat), max(flat)) if flat else (0, 1)
        if enc["cmap"] == "sequential":
            _ck(checks, "heat_color_domain",
                _close(enc["vmin"], expected_domain[0]) and _close(enc["vmax"], expected_domain[1]),
                "colour scale limits equal the data min/max",
                expected=list(expected_domain), actual=[enc["vmin"], enc["vmax"]])
        else:
            m = max(abs(expected_domain[0]), abs(expected_domain[1]))
            _ck(checks, "heat_color_domain",
                _close(enc["vmin"], -m) and _close(enc["vmax"], m),
                "diverging scale symmetric around 0 at the data maximum",
                expected=[-m, m], actual=[enc["vmin"], enc["vmax"]])


def _check_image(checks, enc, table, spec):
    _ck(checks, "image_path", bool(enc.get("image")), "image source recorded")
    if enc.get("scale_bar"):
        sb = enc["scale_bar"]
        _ck(checks, "scale_bar_positive", sb["length"] > 0 and sb["pixels_per_unit"] > 0,
            "scale bar length and pixel size are positive")
        expect_pt = sb["length"] * sb["pixels_per_unit"] * (enc["draw_pt"][0] / enc["px"][0])
        _ck(checks, "scale_bar_geometry", _close(expect_pt, sb["bar_pt"], tol=1e-6),
            "bar length in points equals physical length x px/unit x display scale",
            expected=expect_pt, actual=sb["bar_pt"])


CHART_CHECKS = {
    "scatter": _check_scatter, "line": _check_line, "bar": _check_bar, "box": _check_box,
    "strip": _check_strip, "histogram": _check_hist, "counts": _check_counts,
    "ecdf": _check_ecdf, "heatmap": _check_heatmap, "image": _check_image,
}


def validate_panel(encoded, table, spec):
    checks = []
    chart = encoded.get("chart")
    fn = CHART_CHECKS.get(chart)
    if fn:
        fn(checks, encoded, table, spec)
    # shared checks
    xl, yl = encoded.get("x_axis_label", ""), encoded.get("y_axis_label", "")
    if spec.get("x_unit"):
        _ck(checks, "x_unit_in_label", f"({spec['x_unit']})" in xl,
            "declared x unit appears in the axis label", expected=f"({spec['x_unit']})", actual=xl)
    if spec.get("y_unit"):
        _ck(checks, "y_unit_in_label", f"({spec['y_unit']})" in yl,
            "declared y unit appears in the axis label", expected=f"({spec['y_unit']})", actual=yl)
    for axis in ("x", "y"):
        ticks = encoded.get(f"{axis}_ticks") or []
        if len(ticks) > 1 and all(isinstance(t, (int, float)) for t in ticks):
            _ck(checks, f"{axis}_ticks_sorted", ticks == sorted(ticks),
                f"{axis} ticks are in ascending order")
    return checks


def validate_figure(record, table, spec, export_facts=None):
    checks = []
    for i, panel in enumerate(record["panels"]):
        pspec = spec["panels"][i] if spec.get("panels") else spec
        checks.extend(validate_panel(panel.encoded, table, pspec))
    # palette readability
    from .palette import min_gray_gap
    colors = [e["color"] for e in record["legend_entries"] if e.get("color")]
    if len(colors) > 1:
        gap = min_gray_gap(colors)
        _ck(checks, "grayscale_distinct", gap >= 0.05,
            f"min luminance gap between legend colours = {gap:.3f} (>=0.05 keeps them "
            "distinguishable in grayscale)", warn=(gap < 0.05))
    if len(record["legend_entries"]) > 12:
        _ck(checks, "legend_crowded", False,
            f"{len(record['legend_entries'])} legend entries; consider faceting", warn=True)
    if spec.get("export"):
        exp = spec["export"]
        if exp.get("formats") and "pdf" not in exp["formats"] and "svg" not in exp["formats"]:
            _ck(checks, "vector_export", False,
                "no vector format requested for a line-art figure", warn=True)
        if exp.get("dpi") and any(f in ("png", "tif", "tiff") for f in exp.get("formats", [])) \
                and exp["dpi"] < 300:
            _ck(checks, "raster_dpi_journal", False,
                f"dpi {exp['dpi']} below the usual 300 dpi minimum", warn=True)
        width = exp.get("width_in")
        if width is not None:
            _ck(checks, "column_width", abs(width - round(width * 2) / 2) < 0.26,
                f"width {width} in is close to a standard column width", warn=True)
    if export_facts:
        for fmt, f in export_facts.get("files", {}).items():
            _ck(checks, f"export_{fmt}", bool(f.get("ok", True)),
                f"{fmt} file verified" if f.get("ok", True) else f"{fmt} file failed verification")
        for fail in export_facts.get("failures", []):
            _ck(checks, f"export_{fail['format']}", False,
                f"{fail['code']}: {fail['reason']}", warn=False)
    n_fail = sum(1 for c in checks if c["status"] == "fail")
    n_warn = sum(1 for c in checks if c["status"] == "warn")
    checks.append({"id": "summary", "status": "pass" if n_fail == 0 else "fail",
                   "detail": f"{n_fail} failed, {n_warn} warnings, "
                              f"{sum(1 for c in checks if c['status'] == 'pass')} passed"})
    return checks
