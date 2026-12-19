"""Panel renderers.

Every renderer draws into a Scene and returns an ``Encoded`` record: the
numbers that were actually put on the page (bar heights, error endpoints,
colour limits, tick values, point counts...).  ``validate.py`` recomputes the
same numbers from the source table and compares - that is what makes the
figure auditable element by element.

Rules shared by all charts
--------------------------
* rows missing x or y are excluded and counted, never imputed;
* categories keep first-appearance order (or an explicit ordinal order);
* error bars are drawn only from real data (computed sd/sem/ci95 or a column)
  and the definition is recorded for the caption;
* significance marks are drawn only when the spec supplies them together
  with a test name, p value or star level, and n per group.
"""
from __future__ import annotations

import datetime as dt
import math

from .axes import Axis, draw_frame, margins_for
from .canvas import Scene
from .palette import categorical
from .stats import (ci95, ecdf, fd_bins, mean, median, ols, pearson, sem, spearman,
                    stdev)
from .textmetrics import text_height, text_width
from .util import fmt_num, quantile, unique_in_order

DEFAULT_STYLE = {
    "font_size": 8.0, "tick_size": 7.0, "label_size": 8.0, "legend_size": 7.0,
    "text_color": "#1a1a1a", "tick_color": "#333333", "grid_color": "#DDDDDD",
    "axes_lw": 0.7, "tick_len": 3.0, "marker_size": 4.0, "line_width": 1.0,
    "bar_gap": 0.12, "error_cap": 2.5, "alpha_large": 0.45,
}
MAX_LEGEND_CATS = 9


def _level(v):
    """Stable, compact string label for a category value."""
    if v is None:
        return "missing"
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


def _jsonable(v):
    """Make a value JSON-safe (datetime -> ISO string, tuples -> lists)."""
    if isinstance(v, dt.datetime):
        return v.isoformat()
    if isinstance(v, (list, tuple)):
        return [_jsonable(x) for x in v]
    if isinstance(v, dict):
        return {str(k): _jsonable(x) for k, x in v.items()}
    return v


def _norm_cat(s):
    """Compare category labels numerically when possible ('1' == '1.0')."""
    try:
        return ("num", float(s))
    except (TypeError, ValueError):
        return ("str", str(s))


class PanelOut:
    def __init__(self, encoded, legend=None, colorbar=None, notes=None):
        self.encoded = encoded
        self.legend = legend or []
        self.colorbar = colorbar
        self.notes = notes or []


# ------------------------------------------------------------------ helpers
def _rows(table, spec):
    return table.rows


def _pairs(table, xcol, ycol):
    """Rows where both columns are present, as (x, y) typed pairs + exclusion count."""
    xs, ys = xcol.values, ycol.values
    pairs = [(x, y) for x, y in zip(xs, ys) if x is not None and y is not None]
    excluded = len(xs) - len(pairs)
    return pairs, excluded


def _series_groups(table, color_col, rows_idx=None, max_series=MAX_LEGEND_CATS):
    """Group row indices by colour column, first-appearance order.

    Beyond ``max_series`` levels the remaining rows go to an explicit 'Other'
    bucket (recorded), never silently dropped.
    """
    if color_col is None:
        return [("all", list(rows_idx if rows_idx is not None else range(table.n_rows)))]
    levels = []
    groups = {}
    for i, v in enumerate(color_col.values):
        if rows_idx is not None and i not in rows_idx:
            continue
        key = _level(v)
        if key not in groups:
            levels.append(key)
            groups[key] = []
        groups[key].append(i)
    out = [(lv, groups[lv]) for lv in levels[:max_series]]
    rest = [i for lv in levels[max_series:] for i in groups[lv]]
    if rest:
        raise ValueError('too many series for a reliable key; facet panels or supply an approved grouping')
    return out


def _extent(values, *, pad=0.05, include_zero=False, log=False):
    vals = [v for v in values if v is not None]
    if not vals:
        return (0.0, 1.0)
    lo, hi = min(vals), max(vals)
    if include_zero and not log:
        lo, hi = min(lo, 0.0), max(hi, 0.0)
    if log:
        lo = max(lo, 1e-12)
        if lo == hi:
            hi = lo * 10
        return (lo / (10 ** (0.03 * math.log10(hi / lo))), hi * (10 ** (0.03 * math.log10(hi / lo))))
    if lo == hi:
        d = abs(lo) * 0.1 or 1.0
        return (lo - d, hi + d)
    span = hi - lo
    return (lo - span * pad, hi + span * pad)


def _axis_pair(xcol, ycol, spec, *, xlog=False, ylog=False, xpad=0.05, ypad=0.05,
               y_include_zero=False, force_band=False):
    for col in (xcol, ycol):
        if col is not None and col.meta.get("mixed_units") and not spec.get("allow_mixed_units"):
            raise ValueError(
                f"column {col.name!r} mixes units {col.meta['mixed_units']}; convert or split "
                "first, or pass allow_mixed_units=true to plot the raw numbers without a unit")
    if force_band and xcol.kind not in ("categorical", "boolean", "id", "empty"):
        levels = unique_in_order([_level(v) for v in xcol.values if v is not None])
        if len(levels) > 12:
            raise ValueError(
                f"column {xcol.name!r} has {len(levels)} distinct numeric values; a categorical "
                "chart needs a grouping variable - use a scatter or histogram, or aggregate first")
        xa = Axis("band", levels, label=spec.get("x_label", xcol.name),
                  unit=spec.get("x_unit", ""))
    elif xcol.kind in ("categorical", "boolean", "id"):
        levels = unique_in_order([_level(v) for v in xcol.values if v is not None])
        if spec.get("top_k"):
            counts = {}
            for v in xcol.values:
                if v is not None:
                    counts[_level(v)] = counts.get(_level(v), 0) + 1
            keep = [k for k, _ in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))][:spec["top_k"]]
            order = [lv for lv in levels if lv in keep]
            levels = order or levels[:spec["top_k"]]
        xa = Axis("band", levels, label=spec.get("x_label", xcol.name), unit=spec.get("x_unit", ""))
    elif xcol.kind == "datetime":
        vals = [v for v in xcol.values if v is not None]
        lo, hi = min(vals), max(vals)
        if lo == hi:
            lo, hi = lo - dt.timedelta(days=1), hi + dt.timedelta(days=1)
        span = (hi - lo).total_seconds()
        xa = Axis("datetime", lo - dt.timedelta(seconds=span * 0.03),
                  hi + dt.timedelta(seconds=span * 0.03),
                  label=spec.get("x_label", xcol.name), unit=spec.get("x_unit", ""))
    else:
        vals = [v for v in xcol.values if v is not None]
        if xlog and any(v <= 0 for v in vals):
            raise ValueError("log x requested but the data contain non-positive values")
        lo, hi = _extent(vals, pad=xpad, log=xlog)
        xa = Axis("numeric", lo, hi, log=xlog, label=spec.get("x_label", xcol.name),
                  unit=spec.get("x_unit", xcol.unit or ""))
    if ycol is None:
        ya = Axis("numeric", 0, 1, label=spec.get("y_label", ""), unit=spec.get("y_unit", ""))
    elif ycol.kind in ("categorical", "boolean", "id"):
        levels = unique_in_order([_level(v) for v in ycol.values if v is not None])
        ya = Axis("band", levels, label=spec.get("y_label", ycol.name), unit=spec.get("y_unit", ""))
    elif ycol.kind == "datetime":
        vals = [v for v in ycol.values if v is not None]
        lo, hi = min(vals), max(vals)
        if lo == hi:
            lo, hi = lo - dt.timedelta(days=1), hi + dt.timedelta(days=1)
        span = (hi - lo).total_seconds()
        ya = Axis("datetime", lo - dt.timedelta(seconds=span * 0.03),
                  hi + dt.timedelta(seconds=span * 0.03),
                  label=spec.get("y_label", ycol.name), unit=spec.get("y_unit", ""))
    else:
        vals = [v for v in ycol.values if v is not None]
        if ylog and any(v <= 0 for v in vals):
            raise ValueError("log y requested but the data contain non-positive values")
        lo, hi = _extent(vals, pad=ypad, include_zero=y_include_zero, log=ylog)
        ya = Axis("numeric", lo, hi, log=ylog, label=spec.get("y_label", ycol.name),
                  unit=spec.get("y_unit", ycol.unit or ""))
    return xa, ya


def _error_stats(vals, err_spec):
    """Return (lo, hi, label) half-widths around the mean, or None.

    ``err_spec`` = {"type": "sd"|"sem"|"ci95"|"column", "column": name}.
    """
    if not err_spec:
        return None
    et = str(err_spec.get("type", "")).lower()
    m = mean(vals)
    if m is None:
        return None
    if et == "sd":
        s = stdev(vals)
        return (s, s, "SD") if s is not None else None
    if et == "sem":
        s = sem(vals)
        return (s, s, "SEM") if s is not None else None
    if et in ("ci95", "ci", "95ci"):
        s = ci95(vals)
        return (s, s, "95% CI") if s is not None else None
    return None


def _draw_errorbar(scene, x, y, lo_err, hi_err, up, cap, width=0.7, color="#1a1a1a"):
    if lo_err is None and hi_err is None:
        return
    lo_err = lo_err or 0.0
    hi_err = hi_err or 0.0
    scene.line([(x, y - lo_err), (x, y + hi_err)], width=width, color=color)
    for yy in (y - lo_err, y + hi_err):
        scene.line([(x - cap, yy), (x + cap, yy)], width=width, color=color)


def _finish_panel(scene, rect, xa, ya, style, *, grid=True, top_right=False,
                  x_tick_labels=True, y_tick_labels=True):
    """Prepare axes, reserve margins, draw the frame; return the plotting rect."""
    x, y, w, h = rect
    xa.prepare(extent_pt=w, target=max(3, int(w / 42)))
    ya.prepare(extent_pt=h, target=max(3, int(h / 34)))
    m = margins_for(xa, ya, x_tick_labels=x_tick_labels, y_tick_labels=y_tick_labels, style=style)
    plot = (x + m["left"], y + m["top"], max(w - m["left"] - m["right"], 10.0),
            max(h - m["bottom"] - m["top"], 10.0))
    draw_frame(scene, plot, xa, ya, style, grid=grid, x_tick_labels=x_tick_labels,
               y_tick_labels=y_tick_labels, top_right_frame=top_right)
    return plot


def _tx(plot, xa, v):
    return plot[0] + xa.pos(v) * plot[2]


def _ty(plot, ya, v):
    return plot[1] + plot[3] - ya.pos(v) * plot[3]


def _panel_title(scene, rect, spec, style, n_title=None):
    x, y, w, _h = rect
    if spec.get("title"):
        scene.text(x + w / 2, y, spec["title"], size=style["font_size"],
                   anchor="middle", valign="top", color=style["text_color"])


# ------------------------------------------------------------------ charts
def chart_scatter(scene, rect, spec, table, style):
    xc, yc = table.col(spec["x"]), table.col(spec["y"])
    cc = table.col(spec["color"]) if spec.get("color") else None
    xlog, ylog = bool(spec.get("log", {}).get("x")), bool(spec.get("log", {}).get("y"))
    xa, ya = _axis_pair(xc, yc, spec, xlog=xlog, ylog=ylog)
    plot = _finish_panel(scene, rect, xa, ya, style, top_right=True)
    groups = _series_groups(table, cc)
    colors = categorical(len(groups))
    legend = []
    all_pairs = []
    lineage = []
    n_excluded = 0
    notes = []
    for gi, (label, idxs) in enumerate(groups):
        kept = [i for i in idxs if xc.values[i] is not None and yc.values[i] is not None]
        pairs = [(xc.values[i],yc.values[i]) for i in kept]
        n_excluded += len(idxs) - len(pairs)
        all_pairs.extend(pairs)
        if not pairs:
            continue
        alpha = 1.0 if len(all_pairs) < 400 else style["alpha_large"]
        shape = ["circle", "square", "triangle", "diamond", "plus", "x"][gi % 6] if len(groups) > 1 else "circle"
        for i, (xv, yv) in zip(kept, pairs):
            lineage.append({'record': i+1, 'series':label, 'color':colors[gi], 'marker':shape,
                            'pt': [round(_tx(plot,xa,xv),5),round(_ty(plot,ya,yv),5)]})
            scene.marker(_tx(plot, xa, xv), _ty(plot, ya, yv), shape=shape,
                         size=style["marker_size"], fill=colors[gi], opacity=alpha)
        legend.append({"label": label if cc else None, "color": colors[gi], "marker": shape})
    if len(all_pairs) > 2000:
        notes.append(f"{len(all_pairs)} points drawn; consider 2D density if overplotting hides structure")
    enc = {"chart": "scatter", "n_plotted": len(all_pairs), "n_excluded_missing": n_excluded,
           "x_col": xc.name, "y_col": yc.name, "color_col": cc.name if cc else None,
           "x_range": [xa.scale.lo, xa.scale.hi], "y_range": [ya.scale.lo, ya.scale.hi],
           "points": [[float(a), float(b)] for a, b in all_pairs],
           "n_points_stored": len(all_pairs), "lineage":lineage, "plot_pt":list(plot),
           "x_ticks": _jsonable(xa.ticks), "y_ticks": _jsonable(ya.ticks),
           "x_axis_label": xa.axis_label_text(), "y_axis_label": ya.axis_label_text(),
           "log": {"x": xlog, "y": ylog}}
    if spec.get('regression') and (xlog or ylog):
        raise ValueError('linear fit on transformed axes requires an explicit model')
    if spec.get("regression"):
        xs = [p[0] for p in all_pairs]
        ys = [p[1] for p in all_pairs]
        fit = ols(xs, ys)
        if fit:
            x0, x1 = xa.scale.lo, xa.scale.hi
            scene.line([(_tx(plot, xa, x0), _ty(plot, ya, fit["intercept"] + fit["slope"] * x0)),
                        (_tx(plot, xa, x1), _ty(plot, ya, fit["intercept"] + fit["slope"] * x1))],
                       width=style["line_width"], color="#555555", dash=[4, 2])
            r = pearson(xs, ys)
            enc["regression"] = {"slope": fit["slope"], "intercept": fit["intercept"],
                                 "r2": fit["r2"], "n": fit["n"], "pearson_r": r}
            scene.text(plot[0] + 3, plot[1] + 3,
                       f"r = {fmt_num(r, 3)}, R2 = {fmt_num(fit['r2'], 3)}, n = {fit['n']}",
                       size=style["tick_size"], anchor="start", valign="top",
                       color=style["text_color"])
    if spec.get("correlation_annotation"):
        xs = [p[0] for p in all_pairs]
        ys = [p[1] for p in all_pairs]
        r = pearson(xs, ys)
        rho = spearman(xs, ys)
        enc["correlation"] = {"pearson_r": r, "spearman_rho": rho, "n": len(all_pairs)}
        scene.text(plot[0] + 3, plot[1] + (13 if spec.get("regression") else 3),
                   f"r = {fmt_num(r, 3)}, rho = {fmt_num(rho, 3)}, n = {len(all_pairs)}",
                   size=style["tick_size"], anchor="start", valign="top",
                   color=style["text_color"])
    return PanelOut(enc, legend, None, notes)


def chart_line(scene, rect, spec, table, style):
    xc, yc = table.col(spec["x"]), table.col(spec["y"])
    cc = table.col(spec["color"]) if spec.get("color") else None
    xlog, ylog = bool(spec.get("log", {}).get("x")), bool(spec.get("log", {}).get("y"))
    xa, ya = _axis_pair(xc, yc, spec, xlog=xlog, ylog=ylog)
    plot = _finish_panel(scene, rect, xa, ya, style, top_right=True)
    groups = _series_groups(table, cc)
    colors = categorical(len(groups))
    legend = []
    series_enc = {}
    n_excluded = 0
    for gi, (label, idxs) in enumerate(groups):
        pts = [(xc.values[i], yc.values[i]) for i in idxs
               if xc.values[i] is not None and yc.values[i] is not None]
        n_excluded += len(idxs) - len(pts)
        if not pts:
            continue
        agg = {}
        for xv, yv in pts:
            agg.setdefault(xv, []).append(yv)
        if any(len(group)>1 for group in agg.values()) and spec.get('aggregate')!='mean':
            raise ValueError('repeated x requires a trajectory key or explicit aggregate=mean')
        xs = sorted(agg)
        ys = [mean(agg[x]) for x in xs]
        ns = [len(agg[x]) for x in xs]
        dash = [4, 2] if gi % 2 else None
        dev = [(_tx(plot, xa, x), _ty(plot, ya, y)) for x, y in zip(xs, ys)]
        # break the line where the x gap is much larger than the typical gap
        if len(xs) >= 3:
            gaps = [(xs[i + 1] - xs[i]).total_seconds() if isinstance(xs[0], dt.datetime)
                    else (xs[i + 1] - xs[i]) for i in range(len(xs) - 1)]
            med = sorted(gaps)[len(gaps) // 2]
            thr = med * 3
            run = [dev[0]]
            for i in range(1, len(dev)):
                if gaps[i - 1] > thr:
                    if len(run) > 1:
                        scene.line(run, width=style["line_width"], color=colors[gi], dash=dash)
                    run = [dev[i]]
                else:
                    run.append(dev[i])
            if len(run) > 1:
                scene.line(run, width=style["line_width"], color=colors[gi], dash=dash)
        elif len(dev) > 1:
            scene.line(dev, width=style["line_width"], color=colors[gi], dash=dash)
        if len(xs) <= 60:
            shape = ["circle", "square", "triangle", "diamond"][gi % 4]
            for (px, py) in dev:
                scene.marker(px, py, shape=shape, size=style["marker_size"] * 0.8,
                             fill=colors[gi])
        series_enc[label] = [{"x": x.isoformat() if isinstance(x, dt.datetime) else float(x),
                              "y": float(y), "n": k} for x, y, k in zip(xs, ys, ns)]
        legend.append({"label": label if cc else None, "color": colors[gi], "marker": "circle",
                       "linestyle": dash})
    enc = {"chart": "line", "n_plotted": sum(len(v) for v in series_enc.values()),
           "n_excluded_missing": n_excluded, "x_col": xc.name, "y_col": yc.name,
           "color_col": cc.name if cc else None, "series": series_enc,
           "aggregation": "mean of repeated x values (n kept per point)",
           "x_ticks": _jsonable(xa.ticks), "y_ticks": _jsonable(ya.ticks),
           "x_axis_label": xa.axis_label_text(), "y_axis_label": ya.axis_label_text(),
           "log": {"x": xlog, "y": ylog},
           "x_kind": xa.kind}
    return PanelOut(enc, legend, None, [])


def chart_bar(scene, rect, spec, table, style):
    xc, yc = table.col(spec["x"]), table.col(spec["y"])
    cc = table.col(spec["color"]) if spec.get("color") else None
    agg = spec.get("aggregate", "mean")
    ylog = bool(spec.get("log", {}).get("y"))
    if ylog:
        raise ValueError("bar charts must not use a log y axis: bar length is only "
                         "proportional to value on a linear scale starting at 0")
    xa, ya = _axis_pair(xc, yc, spec, y_include_zero=True, force_band=True)
    if ya.kind == "band":
        raise ValueError("bar chart needs a numeric y column")
    if agg not in ('mean','median','count','sum'):
        raise ValueError('unknown aggregation')
    if spec.get('error') and (agg!='mean' or spec['error'].get('type') not in ('sd','sem','ci95')):
        raise ValueError('error bars require a mean and sd, sem, or ci95')
    groups = _series_groups(table, cc)
    if cc and spec.get('annotations'):
        raise ValueError('annotate only unambiguous single-series contrasts')
    limits = [0.0]
    for label, idxs in groups:
        for cat in xa.band.levels:
            vals = [yc.values[i] for i in idxs if _level(xc.values[i]) == cat and yc.values[i] is not None]
            if not vals: continue
            v = {'mean':mean,'median':median,'count':len,'sum':sum}[agg](vals)
            e = _error_stats(vals,spec.get('error')) if len(vals)>=3 else None
            limits.extend([v-(e[0] if e else 0),v+(e[1] if e else 0)])
    span = max(limits)-min(limits) or 1
    ya.scale.lo=min(limits) - (0.05*span if min(limits)<0 else 0)
    ya.scale.hi=max(limits) + span*(0.16+0.23*len(spec.get('annotations') or []))
    plot = _finish_panel(scene, rect, xa, ya, style, top_right=False,
                         y_tick_labels=True)
    colors = categorical(len(groups))
    band = xa.band.band() * plot[2]
    legend = []
    bars_enc = {}
    n_excluded = 0
    err_label = None
    err_type = None
    for gi, (glabel, idxs) in enumerate(groups):
        for cat in xa.ticks:
            vals = [yc.values[i] for i in idxs
                    if _level(xc.values[i]) == cat and yc.values[i] is not None]
            n_excluded += len([i for i in idxs if _level(xc.values[i]) == cat
                               and yc.values[i] is None])
            if not vals:
                continue
            value = {"mean": mean, "median": median, "sum": sum, "count": len}[agg](vals)
            total_w = band * (1 - style["bar_gap"])
            group_w = total_w / max(1, len(groups))
            x0 = _tx(plot, xa, cat) - total_w / 2 + (gi+0.04) * group_w
            x1 = x0 + group_w * 0.92
            y0 = _ty(plot, ya, 0.0)
            y1 = _ty(plot, ya, value)
            scene.rect(x0, min(y0, y1), x1 - x0, abs(y1 - y0), fill=colors[gi])
            err = _error_stats(vals, spec.get("error")) if spec.get("error") else None
            if err and len(vals) >= 3:
                lo_err, hi_err, err_label = err
                unit_pt = plot[3] / abs(ya.scale.hi - ya.scale.lo)
                _draw_errorbar(scene, (x0 + x1) / 2, y1, lo_err * unit_pt,
                               hi_err * unit_pt, True, style["error_cap"], color="#1a1a1a")
                err_type = spec["error"].get("type")
            key = cat if len(groups) == 1 else f"{cat}|{glabel}"
            bars_enc[key] = {"category": cat, "series": glabel, "value": float(value),
                             "source_records":[i+1 for i in idxs if _level(xc.values[i])==cat and yc.values[i] is not None],
                             "rect_pt":[x0,min(y0,y1),x1-x0,abs(y0-y1)],
                             "n": len(vals), "err_lo": (err[0] if err and len(vals) >= 3 else None),
                             "err_hi": (err[1] if err and len(vals) >= 3 else None)}
            if spec.get("show_n", True):
                ytop = min(y0,_ty(plot,ya,value+(err[1] if err and len(vals)>=3 else 0)))
                scene.text((x0 + x1) / 2, ytop - 1.0,
                           f"n={len(vals)}", size=style["tick_size"] - 1, anchor="middle",
                           valign="bottom", color=style["tick_color"])
        legend.append({"label": glabel if cc else None, "color": colors[gi], "marker": "square"})
    # baseline at zero emphasised
    scene.line([(plot[0], _ty(plot, ya, 0.0)), (plot[0] + plot[2], _ty(plot, ya, 0.0))],
               width=style["axes_lw"], color="#333333")
    enc = {"chart": "bar", "aggregate": agg, "bars": bars_enc,
           "n_excluded_missing": n_excluded, "x_col": xc.name, "y_col": yc.name,
           "color_col": cc.name if cc else None, "categories": list(xa.ticks),
           "error_type": err_type, "error_label": err_label,
           "baseline": 0.0, "x_ticks": _jsonable(xa.ticks), "y_ticks": _jsonable(ya.ticks),
           "x_axis_label": xa.axis_label_text(), "y_axis_label": ya.axis_label_text()}
    if spec.get("annotations"):
        enc["annotations"] = _draw_significance(scene, plot, xa, ya, spec, bars_enc, style)
    return PanelOut(enc, legend, None, [])


def _draw_significance(scene, plot, xa, ya, spec, bars_enc, style):
    """Brackets for *provided* tests only. Star level must agree with p."""
    from .stats import stars_for_p
    drawn = []
    ymax = max((b["value"] + (b["err_hi"] or 0) for b in bars_enc.values()), default=0.0)
    span = abs(ya.scale.hi - ya.scale.lo) or 1.0
    step = 12.0
    for k, ann in enumerate(spec.get("annotations") or []):
        if ann.get("kind") not in (None, "significance"):
            continue
        pairs = ann.get("pairs") or []
        p = ann.get("p")
        if isinstance(p,bool) or not isinstance(p,(float,int)) or not 0<=p<=1 or not ann.get('source') or len(pairs)!=1:
            raise ValueError('each comparison needs one pair, a verified p value and a source locator')
        stars = ann.get("stars") or stars_for_p(p)
        expected = stars_for_p(p) if p is not None else None
        if p is not None and ann.get("stars") and ann["stars"] != expected:
            raise ValueError(f"annotation stars {ann['stars']!r} disagree with p={p} "
                             f"(expected {expected!r})")
        if not ann.get("test"):
            raise ValueError("significance annotation without a test name is not allowed")
        for (a, b) in pairs:
            ka = next((key for key, v in bars_enc.items()
                       if _norm_cat(v["category"]) == _norm_cat(a)), None)
            kb = next((key for key, v in bars_enc.items()
                       if _norm_cat(v["category"]) == _norm_cat(b)), None)
            if ka is None or kb is None:
                raise ValueError(f"significance pair refers to unknown categories: {a!r}, {b!r}")
            if ka==kb or any((ann.get('n') or {}).get(bars_enc[key]['category']) != bars_enc[key]['n'] for key in (ka,kb)):
                raise ValueError('annotation n or pair does not match source')
            pa, pb = _tx(plot, xa, bars_enc[ka]["category"]), _tx(plot, xa, bars_enc[kb]["category"])
            ytop = _ty(plot,ya,max(0,ymax)) - 3 - step * (k + 1)
            if ytop < plot[1]+10:raise ValueError('increase chart height to fit the contrast')
            scene.line([(pa, ytop + 3), (pa, ytop), (pb, ytop), (pb, ytop + 3)],
                       width=0.6, color="#1a1a1a")
            scene.text((pa + pb) / 2, ytop - 1, stars or "", size=style["tick_size"],
                       anchor="middle", valign="bottom", color="#1a1a1a")
            drawn.append({"pair": [_level(a), _level(b)], "stars": stars, "p": p,
                          "test": ann.get("test"), "n": ann.get("n")})
    return drawn


def chart_box(scene, rect, spec, table, style):
    xc, yc = table.col(spec["x"]), table.col(spec["y"])
    if not yc.is_numeric:
        raise ValueError("box plot needs a numeric y column")
    xa, ya = _axis_pair(xc, yc, spec, force_band=True)
    plot = _finish_panel(scene, rect, xa, ya, style, top_right=False)
    band = xa.band.band() if xa.kind == "band" else 0.2
    bw = band * plot[2] * 0.55
    stats_enc = {}
    fliers_shown = 0
    for cat in xa.ticks:
        vals = [yc.values[i] for i in range(table.n_rows)
                if _level(xc.values[i]) == cat and yc.values[i] is not None]
        if not vals:
            continue
        sv = sorted(vals)
        q1, med, q3 = quantile(sv, 0.25), quantile(sv, 0.5), quantile(sv, 0.75)
        iqr = q3 - q1
        lo_w = min([v for v in sv if v >= q1 - 1.5 * iqr], default=q1)
        hi_w = max([v for v in sv if v <= q3 + 1.5 * iqr], default=q3)
        fliers = [v for v in sv if v < lo_w or v > hi_w]
        px = _tx(plot, xa, cat)
        scene.rect(px - bw / 2, _ty(plot, ya, q3), bw, _ty(plot, ya, q1) - _ty(plot, ya, q3),
                   fill="#FFFFFF", stroke="#1a1a1a", lw=0.8)
        scene.line([(px - bw / 2, _ty(plot, ya, med)), (px + bw / 2, _ty(plot, ya, med))],
                   width=1.2, color="#1a1a1a")
        scene.line([(px, _ty(plot, ya, q3)), (px, _ty(plot, ya, hi_w))], width=0.8, color="#1a1a1a")
        scene.line([(px, _ty(plot, ya, q1)), (px, _ty(plot, ya, lo_w))], width=0.8, color="#1a1a1a")
        scene.line([(px - bw / 4, _ty(plot, ya, hi_w)), (px + bw / 4, _ty(plot, ya, hi_w))],
                   width=0.8, color="#1a1a1a")
        scene.line([(px - bw / 4, _ty(plot, ya, lo_w)), (px + bw / 4, _ty(plot, ya, lo_w))],
                   width=0.8, color="#1a1a1a")
        for v in fliers[:60]:
            scene.marker(px, _ty(plot, ya, v), shape="circle", size=2.4, fill="none",
                         stroke="#555555", lw=0.5)
        fliers_shown += min(len(fliers), 60)
        stats_enc[cat] = {"q1": q1, "median": med, "q3": q3, "whisker_lo": lo_w,
                               "whisker_hi": hi_w, "n": len(vals), "n_fliers": len(fliers)}
    enc = {"chart": "box", "x_col": xc.name, "y_col": yc.name, "groups": stats_enc,
           "whisker_rule": "1.5 x IQR", "fliers_shown": fliers_shown,
           "x_ticks": _jsonable(xa.ticks), "y_ticks": _jsonable(ya.ticks),
           "x_axis_label": xa.axis_label_text(), "y_axis_label": ya.axis_label_text()}
    return PanelOut(enc, [], None, [])


def _jitter(i, amplitude):
    r = (math.sin(i * 12.9898 + 78.233) * 43758.5453) % 1.0
    return (r - 0.5) * amplitude


def chart_strip(scene, rect, spec, table, style):
    xc, yc = table.col(spec["x"]), table.col(spec["y"])
    if not yc.is_numeric:
        raise ValueError("strip plot needs a numeric y column")
    xa, ya = _axis_pair(xc, yc, spec, force_band=True)
    plot = _finish_panel(scene, rect, xa, ya, style, top_right=False)
    band = xa.band.band() if xa.kind == "band" else 0.2
    colors = categorical(max(1, len(xa.ticks)))
    enc_groups = {}
    for gi, cat in enumerate(xa.ticks):
        vals = [(i, yc.values[i]) for i in range(table.n_rows)
                if _level(xc.values[i]) == cat and yc.values[i] is not None]
        if not vals:
            continue
        n = len(vals)
        amp = min(band * 0.6, 0.06 + 0.02 * math.sqrt(n))
        for k, (i, v) in enumerate(vals):
            scene.marker(_tx(plot, xa, cat) + _jitter(k, amp) * plot[2],
                         _ty(plot, ya, v), shape="circle", size=2.8,
                         fill=colors[gi], opacity=0.75)
        m = mean([v for _, v in vals])
        med = median([v for _, v in vals])
        scene.line([(_tx(plot, xa, cat) - band * plot[2] * 0.25, _ty(plot, ya, m)),
                    (_tx(plot, xa, cat) + band * plot[2] * 0.25, _ty(plot, ya, m))],
                   width=1.4, color="#1a1a1a")
        enc_groups[cat] = {"n": n, "mean": m, "median": med,
                                "points": [[float(i), float(v)] for i, v in vals[:400]],
                                "n_points_stored": min(n, 400)}
    enc = {"chart": "strip", "x_col": xc.name, "y_col": yc.name, "groups": enc_groups,
           "summary_marker": "mean (thick horizontal line)",
           "jitter": "deterministic sine hash, horizontal only, does not encode data",
           "x_ticks": _jsonable(xa.ticks), "y_ticks": _jsonable(ya.ticks),
           "x_axis_label": xa.axis_label_text(), "y_axis_label": ya.axis_label_text()}
    return PanelOut(enc, [], None, [])


def chart_histogram(scene, rect, spec, table, style):
    xc = table.col(spec["x"])
    if not xc.is_numeric:
        raise ValueError("histogram needs a numeric x column")
    cc = table.col(spec["color"]) if spec.get("color") else None
    vals_all = [v for v in xc.values if v is not None]
    if spec.get("bins"):
        nbins = int(spec["bins"])
    else:
        nbins = fd_bins(vals_all)
    lo, hi = min(vals_all), max(vals_all)
    if lo == hi:
        lo, hi = lo - 0.5, hi + 0.5
    width = (hi - lo) / nbins
    edges = [lo + i * width for i in range(nbins + 1)]
    counts_all = [0] * nbins
    for v in vals_all:
        k = min(nbins - 1, max(0, int((v - lo) / width)))
        counts_all[k] += 1
    ymax = max(counts_all) * 1.15 if counts_all else 1
    xa = Axis("numeric", lo, hi, label=spec.get("x_label", xc.name),
              unit=spec.get("x_unit", xc.unit or ""))
    ya = Axis("numeric", 0, ymax, label=spec.get("y_label", "Count"), unit=spec.get("y_unit", ""))
    plot = _finish_panel(scene, rect, xa, ya, style, top_right=False)
    groups = _series_groups(table, cc) if cc else [("all", list(range(table.n_rows)))]
    colors = categorical(len(groups))
    alpha = 0.55 if len(groups) > 1 else 1.0
    series_enc = {}
    legend = []
    for gi, (label, idxs) in enumerate(groups):
        counts = [0] * nbins
        for i in idxs:
            v = xc.values[i]
            if v is None:
                continue
            k = min(nbins - 1, max(0, int((v - lo) / width)))
            counts[k] += 1
        for k in range(nbins):
            if counts[k] == 0:
                continue
            x0 = _tx(plot, xa, edges[k])
            x1 = _tx(plot, xa, edges[k + 1])
            y0 = _ty(plot, ya, 0)
            y1 = _ty(plot, ya, counts[k])
            scene.rect(x0, y1, max(x1 - x0 - 0.3, 0.5), y0 - y1, fill=colors[gi],
                       stroke="#FFFFFF", lw=0.4)
        series_enc[label] = {"counts": counts, "n": sum(counts)}
        legend.append({"label": label if cc else None, "color": colors[gi], "marker": "square"})
    m, med = mean(vals_all), median(vals_all)
    for v, lab in ((m, "mean"), (med, "median")):
        if v is None:
            continue
        scene.line([(_tx(plot, xa, v), plot[1]), (_tx(plot, xa, v), plot[1] + plot[3])],
                   width=0.7, color="#333333", dash=[3, 2])
        scene.text(_tx(plot, xa, v) + 2, plot[1] + 2, f"{lab} {fmt_num(v, 4)}",
                   size=style["tick_size"] - 0.5, anchor="start", valign="top",
                   color=style["text_color"])
    enc = {"chart": "histogram", "x_col": xc.name, "color_col": cc.name if cc else None,
           "bin_edges": edges, "bin_width": width, "series": series_enc,
           "total_n": len(vals_all), "n_excluded_missing": len(xc.values) - len(vals_all),
           "mean": m, "median": med, "x_ticks": _jsonable(xa.ticks), "y_ticks": _jsonable(ya.ticks),
           "x_axis_label": xa.axis_label_text(), "y_axis_label": ya.axis_label_text()}
    return PanelOut(enc, legend, None, [])


def chart_ecdf(scene, rect, spec, table, style):
    xc = table.col(spec["x"])
    if not xc.is_numeric:
        raise ValueError("ECDF needs a numeric x column")
    cc = table.col(spec["color"]) if spec.get("color") else None
    vals = [v for v in xc.values if v is not None]
    xa = Axis("numeric", min(vals), max(vals), label=spec.get("x_label", xc.name),
              unit=spec.get("x_unit", xc.unit or ""))
    ya = Axis("numeric", 0, 1, label="Cumulative proportion", unit="")
    plot = _finish_panel(scene, rect, xa, ya, style, top_right=False)
    groups = _series_groups(table, cc) if cc else [("all", list(range(table.n_rows)))]
    colors = categorical(len(groups))
    legend = []
    series_enc = {}
    for gi, (label, idxs) in enumerate(groups):
        vs = [xc.values[i] for i in idxs if xc.values[i] is not None]
        pts = ecdf(vs)
        if not pts:
            continue
        dev = [(plot[0], _ty(plot, ya, 0))] + [(_tx(plot, xa, x), _ty(plot, ya, p)) for x, p in pts]
        scene.line(dev, width=style["line_width"], color=colors[gi],
                   dash=[4, 2] if gi % 2 else None)
        series_enc[label] = {"n": len(vs), "points": [[float(x), float(p)] for x, p in pts[:600]]}
        legend.append({"label": label if cc else None, "color": colors[gi], "marker": "circle"})
    enc = {"chart": "ecdf", "x_col": xc.name, "color_col": cc.name if cc else None,
           "series": series_enc,
           "x_ticks": _jsonable(xa.ticks), "y_ticks": _jsonable(ya.ticks),
           "x_axis_label": xa.axis_label_text(), "y_axis_label": ya.axis_label_text()}
    return PanelOut(enc, legend, None, [])


def chart_counts(scene, rect, spec, table, style):
    xc = table.col(spec["x"])
    counts = {}
    for v in xc.values:
        key = _level(v)
        counts[key] = counts.get(key, 0) + 1
    levels = list(counts)
    ordinal = bool(spec.get("ordinal")) and xc.meta.get("ordinal_order")
    if not ordinal:
        levels.sort(key=lambda k: (-counts[k], k))
    if spec.get("top_k") and len(levels) > spec["top_k"]:
        levels = levels[:spec["top_k"]]
    horizontal = len(levels) > 5 or any(len(lv) > 8 for lv in levels) or spec.get("horizontal", True)
    xa = Axis("numeric", 0, max(counts[lv] for lv in levels) * 1.12,
              label=spec.get("y_label", "Count") if horizontal else spec.get("x_label", xc.name))
    ya = Axis("band", levels, label=spec.get("x_label", xc.name) if horizontal else spec.get("y_label", "Count"))
    plot = _finish_panel(scene, rect, xa, ya, style, top_right=False)
    band = ya.band.band()
    colors = categorical(1)
    enc_counts = {}
    for lv in levels:
        c = counts[lv]
        y0 = plot[1] + plot[3] - (ya.pos(lv) + band / 2) * plot[3]
        x1 = plot[0] + xa.scale.fwd(c) * plot[2]
        scene.rect(plot[0], y0 + band * plot[3] * 0.1, x1 - plot[0], band * plot[3] * 0.8, fill=colors[0])
        scene.text(x1 + 1.5, y0 + band * plot[3] * 0.5, str(c), size=style["tick_size"],
                   anchor="start", valign="middle", color=style["text_color"])
        enc_counts[lv] = c
    enc = {"chart": "counts", "x_col": xc.name, "counts": enc_counts,
           "order": "data (ordinal)" if ordinal else "descending count",
           "x_ticks": _jsonable(xa.ticks), "y_ticks": _jsonable(ya.ticks),
           "x_axis_label": xa.axis_label_text(), "y_axis_label": ya.axis_label_text()}
    return PanelOut(enc, [], None, [])


def chart_heatmap(scene, rect, spec, table, style):
    """Correlation matrix (numeric) or cat x cat aggregated matrix."""
    excluded = []
    num_cols = []
    for c in table.columns.values():
        if not c.is_numeric or len(c.present()) < 3:
            continue
        # a nominal code (class/group 1..k) has no meaningful Pearson r
        if c.kind == "integer" and len(set(c.present())) <= 12:
            excluded.append(c.name)
            continue
        num_cols.append(c)
    num_cols = num_cols[:10]
    if len(num_cols) >= 3 and not spec.get("x"):
        rows = [c.name for c in num_cols]
        cols = list(rows)
        matrix = []
        ns = []
        for r in num_cols:
            row, nrow = [], []
            for c in num_cols:
                pairs = [(a, b) for a, b in zip(r.values, c.values)
                         if a is not None and b is not None]
                n = len(pairs)
                nrow.append(n)
                row.append(pearson([p[0] for p in pairs], [p[1] for p in pairs]) if n >= 3 else None)
            matrix.append(row)
            ns.append(nrow)
        vmin, vmax = -1.0, 1.0
        cmap = "diverging"
        cbar_label, cbar_unit = "Pearson r", ""
        annotate = True
        mode = "correlation"
    else:
        if not spec.get("x") or not spec.get("y") or not spec.get("value"):
            raise ValueError("heatmap needs x, y and value columns, or >=3 numeric columns")
        xc, yc, vc = table.col(spec["x"]), table.col(spec["y"]), table.col(spec["value"])
        rows = unique_in_order([_level(v) for v in yc.values if v is not None])
        cols = unique_in_order([_level(v) for v in xc.values if v is not None])
        agg = {}
        for i in range(table.n_rows):
            if xc.values[i] is None or yc.values[i] is None or vc.values[i] is None:
                continue
            agg.setdefault((_level(yc.values[i]), _level(xc.values[i])), []).append(vc.values[i])
        matrix = [[mean(agg[(r, c)]) if (r, c) in agg else None for c in cols] for r in rows]
        ns = [[len(agg[(r, c)]) if (r, c) in agg else 0 for c in cols] for r in rows]
        flat = [v for row in matrix for v in row if v is not None]
        vmin, vmax = (min(flat), max(flat)) if flat else (0, 1)
        if spec.get("diverging") or (vmin < 0 < vmax):
            cmap = "diverging"
            m = max(abs(vmin), abs(vmax))
            vmin, vmax = -m, m
        else:
            cmap = "sequential"
        cbar_label, cbar_unit = spec.get("value_label", vc.name), spec.get("value_unit", vc.unit or "")
        annotate = len(rows) * len(cols) <= 144
        mode = "matrix"
    xa = Axis("band", cols, label=spec.get("x_label", ""))
    ya = Axis("band", rows, label=spec.get("y_label", ""))
    plot = _finish_panel(scene, rect, xa, ya, style, grid=False, top_right=True)
    cw, ch = plot[2] / max(1, len(cols)), plot[3] / max(1, len(rows))
    from .palette import diverging, sequential
    fn = diverging if cmap == "diverging" else sequential
    for i, r in enumerate(rows):
        for j, c in enumerate(cols):
            v = matrix[i][j]
            y0 = plot[1] + i * ch
            x0 = plot[0] + j * cw
            if v is None:
                scene.rect(x0, y0, cw, ch, fill="#F2F2F2", stroke="#FFFFFF", lw=0.5)
                continue
            t = (v - vmin) / (vmax - vmin) if vmax > vmin else 0.5
            fill = fn(t)
            scene.rect(x0, y0, cw, ch, fill=fill, stroke="#FFFFFF", lw=0.5)
            if annotate:
                from .palette import is_light
                txt = fmt_num(v, 3)
                scene.text(x0 + cw / 2, y0 + ch / 2, txt, size=min(style["tick_size"], 6.4),
                           anchor="middle", valign="middle",
                           color="#111111" if is_light(fill) else "#FFFFFF")
    colorbar = {"label": cbar_label, "unit": cbar_unit, "vmin": vmin, "vmax": vmax,
                "cmap": cmap, "ticks": [vmin, (vmin + vmax) / 2, vmax] if vmax > vmin else [vmin]}
    enc = {"chart": "heatmap", "mode": mode, "rows": rows, "cols": cols,
           "excluded_from_matrix": excluded,
           "values": matrix, "n_per_cell": ns, "vmin": vmin, "vmax": vmax, "cmap": cmap,
           "annotated": annotate, "x_axis_label": xa.axis_label_text(),
           "y_axis_label": ya.axis_label_text(),
           "x_ticks": _jsonable(xa.ticks), "y_ticks": _jsonable(ya.ticks)}
    return PanelOut(enc, [], colorbar, [])


def chart_image(scene, rect, spec, table, style):
    """Image panel with a real scale bar and optional intensity colour bar."""
    path = spec["image"]
    scale_len = spec.get("scale_bar", {}).get("length")
    scale_unit = spec.get("scale_bar", {}).get("unit", "um")
    px_per_unit = spec.get("scale_bar", {}).get("pixels_per_unit")
    try:
        from PIL import Image
        im = Image.open(path)
        iw, ih = im.size
        im.close()
    except ImportError:
        raise ValueError("image panels need Pillow to read the image size")
    except OSError as exc:
        raise ValueError(f"cannot read image {path!r}: {exc}")
    aspect = ih / iw if iw else 1
    x, y, w, h = rect
    draw_h = min(h - 14, w * aspect)
    draw_w = draw_h / aspect if aspect else w
    x0 = x + (w - draw_w) / 2
    y0 = y + 2
    scene.image(x0, y0, draw_w, draw_h, path)
    enc = {"chart": "image", "image": path, "px": [iw, ih], "draw_pt": [draw_w, draw_h]}
    if scale_len and px_per_unit:
        bar_pt = scale_len * px_per_unit * (draw_w / iw)
        by = y0 + draw_h - 6
        scene.line([(x0 + 4, by), (x0 + 4 + bar_pt, by)], width=2.0, color="#FFFFFF")
        scene.line([(x0 + 4, by - 1.5), (x0 + 4, by + 1.5)], width=1.0, color="#FFFFFF")
        scene.line([(x0 + 4 + bar_pt, by - 1.5), (x0 + 4 + bar_pt, by + 1.5)], width=1.0, color="#FFFFFF")
        scene.text(x0 + 4 + bar_pt / 2, by - 2, f"{scale_len:g} {scale_unit}",
                   size=style["tick_size"], anchor="middle", valign="bottom",
                   color="#FFFFFF")
        enc["scale_bar"] = {"length": scale_len, "unit": scale_unit,
                            "pixels_per_unit": px_per_unit, "bar_pt": bar_pt}
    else:
        enc["scale_bar"] = None
    if spec.get("colorbar"):
        colorbar = {"label": spec.get("value_label", "Intensity"), "unit": "",
                    "vmin": spec.get("vmin", 0), "vmax": spec.get("vmax", 255),
                    "cmap": spec.get("cmap", "grayscale"), "ticks": None}
        enc["colorbar"] = colorbar
        return PanelOut(enc, [], colorbar, [])
    return PanelOut(enc, [], None, [])


CHART_FUNCS = {
    "scatter": chart_scatter,
    "line": chart_line,
    "bar": chart_bar,
    "box": chart_box,
    "strip": chart_strip,
    "histogram": chart_histogram,
    "ecdf": chart_ecdf,
    "counts": chart_counts,
    "heatmap": chart_heatmap,
    "image": chart_image,
}


def render_panel(scene, rect, spec, table, style=None):
    style = {**DEFAULT_STYLE, **(style or {})}
    chart = spec.get("chart")
    if chart not in CHART_FUNCS:
        raise ValueError(f"unknown chart type {chart!r}; supported: {sorted(CHART_FUNCS)}")
    out = CHART_FUNCS[chart](scene, rect, spec, table, style)
    out.encoded["panel_id"] = spec.get("id")
    out.encoded["chart_title"] = spec.get("title")
    return out
