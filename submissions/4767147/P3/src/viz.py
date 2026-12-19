#!/usr/bin/env python3
"""Dependency-free SVG figures for the analysis pipeline.

Standard library only: SVG is text, so every figure stays editable, diffable
and inspectable without matplotlib. Each figure embeds its plotting data and a
digest as <metadata>, so a reader can recompute the drawn values from the
figure itself and check them against the tables in the report.

Charts fail loudly (ChartError) instead of drawing something misleading:
empty data, non-numeric values, mismatched lengths and all-NaN series are
errors that the pipeline records as a failed step with a reason.
"""
from __future__ import annotations

import json
import math
from xml.sax.saxutils import escape

PALETTE = ("#2b6cb0", "#c05621", "#2f855a", "#6b46c1", "#b83280", "#4a5568")

DEFAULT_W = 760
DEFAULT_H = 440
MARGIN = {"left": 74, "right": 24, "top": 52, "bottom": 78}


class ChartError(ValueError):
    """Raised when a chart cannot be drawn honestly from the given data."""


# --------------------------------------------------------------------------
# small numeric helpers
# --------------------------------------------------------------------------
def _finite(values) -> list[float]:
    out = []
    for v in values:
        if v is None:
            continue
        try:
            f = float(v)
        except (TypeError, ValueError):
            raise ChartError(f"non-numeric chart value: {v!r}")
        if math.isnan(f) or math.isinf(f):
            raise ChartError(f"non-finite chart value: {v!r}")
        out.append(f)
    return out


def _nice_ticks(lo: float, hi: float, target: int = 6) -> list[float]:
    if hi == lo:
        pad = abs(hi) * 0.1 or 1.0
        lo, hi = lo - pad, hi + pad
    span = hi - lo
    raw = span / max(1, target)
    mag = 10 ** math.floor(math.log10(raw)) if raw > 0 else 1.0
    for mult in (1, 2, 2.5, 5, 10):
        step = mult * mag
        if span / step <= target * 1.4:
            break
    start = math.floor(lo / step) * step
    ticks = []
    t = start
    # guard against pathological loops from floating point drift
    for _ in range(200):
        if t > hi + step * 0.5:
            break
        ticks.append(round(t, 12))
        t += step
    return ticks


def _fmt(value: float) -> str:
    if value == 0:
        return "0"
    a = abs(value)
    if a >= 1e5 or a < 1e-3:
        return f"{value:.2e}"
    if a >= 100:
        return f"{value:.0f}"
    if a >= 10:
        return f"{value:.1f}".rstrip("0").rstrip(".")
    return f"{value:.3g}"


def _fmt_int(v: float) -> str:
    return f"{v:.0f}" if abs(v - round(v)) < 1e-9 else _fmt(v)


def _clip_label(text: str, limit: int = 26) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "\u2026"


def _digest(payload) -> str:
    import hashlib

    blob = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


# --------------------------------------------------------------------------
# svg scaffolding
# --------------------------------------------------------------------------
def _svg_open(width: int, height: int, title: str, subtitle: str, meta: dict) -> list[str]:
    return [
        '<?xml version="1.0" encoding="UTF-8"?>',
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" role="img" aria-label="{escape(title)}">',
        f"<title>{escape(title)}</title>",
        f"<desc>{escape(subtitle)}</desc>",
        f'<metadata id="plot-data">{escape(json.dumps(meta, ensure_ascii=False, sort_keys=True))}</metadata>',
        '<rect x="0" y="0" width="100%" height="100%" fill="#ffffff"/>',
        f'<text x="{MARGIN["left"]}" y="26" font-family="Segoe UI, Arial, sans-serif" '
        f'font-size="15" font-weight="600" fill="#1a202c">{escape(title)}</text>',
    ]


def _svg_close() -> list[str]:
    return ["</svg>"]


def _axes(width: int, height: int, x_ticks: list[str], y_ticks: list[tuple[float, float]],
          y_label: str, x_label: str, y_min: float, y_max: float) -> list[str]:
    """y_ticks: [(pixel_y, value)]. x_ticks: labels evenly distributed."""
    left, right = MARGIN["left"], width - MARGIN["right"]
    top, bottom = MARGIN["top"], height - MARGIN["bottom"]
    out = [
        f'<line x1="{left}" y1="{bottom}" x2="{right}" y2="{bottom}" stroke="#4a5568" stroke-width="1"/>',
        f'<line x1="{left}" y1="{top}" x2="{left}" y2="{bottom}" stroke="#4a5568" stroke-width="1"/>',
    ]
    for py, value in y_ticks:
        out.append(f'<line x1="{left - 4}" y1="{py:.2f}" x2="{right}" y2="{py:.2f}" '
                   f'stroke="#e2e8f0" stroke-width="1"/>')
        out.append(f'<text x="{left - 8}" y="{py + 4:.2f}" text-anchor="end" font-size="11" '
                   f'font-family="Segoe UI, Arial, sans-serif" fill="#4a5568">{escape(_fmt(value))}</text>')
    for i, label in enumerate(x_ticks):
        cx = left + (i + 0.5) * (right - left) / max(1, len(x_ticks))
        out.append(f'<text x="{cx:.2f}" y="{bottom + 18}" text-anchor="middle" font-size="11" '
                   f'font-family="Segoe UI, Arial, sans-serif" fill="#4a5568">{escape(label)}</text>')
    out.append(f'<text x="{(left + right) / 2:.2f}" y="{height - 12}" text-anchor="middle" '
               f'font-size="12" font-family="Segoe UI, Arial, sans-serif" fill="#2d3748">{escape(x_label)}</text>')
    out.append(f'<text x="18" y="{(top + bottom) / 2:.2f}" text-anchor="middle" font-size="12" '
               f'font-family="Segoe UI, Arial, sans-serif" fill="#2d3748" '
               f'transform="rotate(-90 18 {(top + bottom) / 2:.2f})">{escape(y_label)}</text>')
    return out


def _scale(value: float, lo: float, hi: float, p0: float, p1: float) -> float:
    if hi == lo:
        return (p0 + p1) / 2
    return p0 + (value - lo) / (hi - lo) * (p1 - p0)


# --------------------------------------------------------------------------
# chart types
# --------------------------------------------------------------------------
def bar_chart(categories: list[str], series: list[dict], *, title: str, ylabel: str,
              xlabel: str = "", error_kind: str = "none", width: int = DEFAULT_W,
              height: int = DEFAULT_H, note: str = "") -> str:
    """Grouped bar chart.

    series: [{"name": str, "values": [float|None], "errors": [float|None]|None}]
    error_kind must name what the whiskers are ("sem", "ci95", "sd", ...).
    """
    if not categories:
        raise ChartError("bar chart needs at least one category")
    if not series:
        raise ChartError("bar chart needs at least one series")
    for s in series:
        vals = _finite(s.get("values", []))
        if len(s.get("values", [])) != len(categories):
            raise ChartError(f"series {s.get('name')!r} has {len(s.get('values', []))} values "
                             f"for {len(categories)} categories")
        if s.get("errors") is not None:
            if error_kind == "none":
                raise ChartError("errors were supplied but error_kind is 'none'")
            errs = _finite(s["errors"])
            if len(errs) not in (0, len(categories)):
                raise ChartError("error vector length does not match categories")
        if not vals:
            raise ChartError(f"series {s.get('name')!r} has no finite values")
    all_vals = []
    for s in series:
        all_vals.extend(_finite(s["values"]))
        if s.get("errors"):
            errs = _finite(s["errors"])
            all_vals.extend([v + e for v, e in zip(_finite(s["values"]), errs)])
            all_vals.extend([v - e for v, e in zip(_finite(s["values"]), errs)])
    lo, hi = min(0.0, min(all_vals)), max(0.0, max(all_vals))
    span = hi - lo or 1.0
    lo, hi = lo - span * 0.05, hi + span * 0.08
    ticks = _nice_ticks(lo, hi)
    ticks = [t for t in ticks if lo <= t <= hi] or [lo, hi]
    left, right = MARGIN["left"], width - MARGIN["right"]
    top, bottom = MARGIN["top"], height - MARGIN["bottom"]
    py = [(_scale(t, lo, hi, bottom, top), t) for t in ticks]
    meta = {"chart": "bar", "categories": categories, "series": series,
            "error_kind": error_kind, "ylabel": ylabel, "data_digest": _digest(
                {"categories": categories, "series": series, "error_kind": error_kind})}
    out = _svg_open(width, height, title, note or ylabel, meta)
    out += _axes(width, height, [_clip_label(c) for c in categories], py, ylabel, xlabel, lo, hi)
    n_cat = len(categories)
    band = (right - left) / n_cat
    group_w = band * 0.72
    bar_w = group_w / len(series)
    zero_y = _scale(0.0, lo, hi, bottom, top)
    for si, s in enumerate(series):
        color = PALETTE[si % len(PALETTE)]
        vals = s.get("values", [])
        errs = s.get("errors") or [None] * len(vals)
        for ci, (cat, v, e) in enumerate(zip(categories, vals, errs)):
            if v is None:
                continue
            v = float(v)
            x = left + ci * band + band * 0.14 + si * bar_w
            y = _scale(v, lo, hi, bottom, top)
            out.append(f'<rect x="{x:.2f}" y="{min(y, zero_y):.2f}" width="{bar_w * 0.9:.2f}" '
                       f'height="{abs(zero_y - y):.2f}" fill="{color}" opacity="0.85">'
                       f'<title>{escape(cat)} / {escape(s["name"])}: {_fmt(v)}</title></rect>')
            if e is not None and error_kind != "none":
                e = float(e)
                y_hi = _scale(v + e, lo, hi, bottom, top)
                y_lo = _scale(v - e, lo, hi, bottom, top)
                xm = x + bar_w * 0.45
                out.append(f'<line x1="{xm:.2f}" y1="{y_hi:.2f}" x2="{xm:.2f}" y2="{y_lo:.2f}" '
                           f'stroke="#1a202c" stroke-width="1.2"/>')
                for yy in (y_hi, y_lo):
                    out.append(f'<line x1="{xm - 4:.2f}" y1="{yy:.2f}" x2="{xm + 4:.2f}" y2="{yy:.2f}" '
                               f'stroke="#1a202c" stroke-width="1.2"/>')
    # legend
    for si, s in enumerate(series):
        lx = left + si * 170
        ly = height - 42
        out.append(f'<rect x="{lx}" y="{ly - 9}" width="12" height="12" fill="{PALETTE[si % len(PALETTE)]}" opacity="0.85"/>')
        out.append(f'<text x="{lx + 18}" y="{ly + 1}" font-size="11" font-family="Segoe UI, Arial, sans-serif" '
                   f'fill="#2d3748">{escape(_clip_label(s["name"], 22))}</text>')
    if error_kind != "none":
        out.append(f'<text x="{right}" y="{height - 42}" text-anchor="end" font-size="11" '
                   f'font-family="Segoe UI, Arial, sans-serif" fill="#4a5568">error bars: {escape(error_kind)}</text>')
    out += _svg_close()
    return "\n".join(out) + "\n"


def box_dot_chart(groups: dict[str, list[float]], *, title: str, ylabel: str,
                  width: int = DEFAULT_W, height: int = DEFAULT_H, note: str = "") -> str:
    """Per-group median/quartile box with all points drawn as dots (n small)."""
    if not groups:
        raise ChartError("box chart needs at least one group")
    clean: dict[str, list[float]] = {}
    for name, values in groups.items():
        vals = _finite(values)
        if not vals:
            raise ChartError(f"group {name!r} has no finite values")
        clean[name] = sorted(vals)
    allv = [v for vs in clean.values() for v in vs]
    lo, hi = min(allv), max(allv)
    if lo == hi:
        pad = abs(lo) * 0.1 or 1.0
        lo, hi = lo - pad, hi + pad
    span = hi - lo
    lo, hi = lo - span * 0.08, hi + span * 0.08
    ticks = [t for t in _nice_ticks(lo, hi) if lo <= t <= hi] or [lo, hi]
    left, right = MARGIN["left"], width - MARGIN["right"]
    top, bottom = MARGIN["top"], height - MARGIN["bottom"]
    py = [(_scale(t, lo, hi, bottom, top), t) for t in ticks]
    names = list(clean)
    meta = {"chart": "box_dot", "groups": clean, "ylabel": ylabel,
            "data_digest": _digest({"groups": clean})}
    out = _svg_open(width, height, title, note or ylabel, meta)
    out += _axes(width, height, [_clip_label(n) for n in names], py, ylabel, "", lo, hi)
    band = (right - left) / len(names)
    for gi, name in enumerate(names):
        vals = clean[name]
        cx = left + (gi + 0.5) * band
        n = len(vals)
        med = _quantile(vals, 0.5)
        q1, q3 = _quantile(vals, 0.25), _quantile(vals, 0.75)
        color = PALETTE[gi % len(PALETTE)]
        ymed = _scale(med, lo, hi, bottom, top)
        yq1, yq3 = _scale(q1, lo, hi, bottom, top), _scale(q3, lo, hi, bottom, top)
        out.append(f'<rect x="{cx - band * 0.16:.2f}" y="{yq3:.2f}" width="{band * 0.32:.2f}" '
                   f'height="{max(1.0, yq1 - yq3):.2f}" fill="{color}" opacity="0.16" stroke="{color}" stroke-width="1"/>')
        out.append(f'<line x1="{cx - band * 0.2:.2f}" y1="{ymed:.2f}" x2="{cx + band * 0.2:.2f}" y2="{ymed:.2f}" '
                   f'stroke="{color}" stroke-width="2.4"/>')
        for i, v in enumerate(vals):
            # deterministic horizontal jitter
            off = ((i * 37) % max(1, n) / max(1, n) - 0.5) * band * 0.28
            out.append(f'<circle cx="{cx + off:.2f}" cy="{_scale(v, lo, hi, bottom, top):.2f}" r="2.4" '
                       f'fill="{color}" opacity="0.7"><title>{escape(name)}: {_fmt(v)}</title></circle>')
        out.append(f'<text x="{cx:.2f}" y="{height - MARGIN["bottom"] + 34}" text-anchor="middle" '
                   f'font-size="10" font-family="Segoe UI, Arial, sans-serif" fill="#718096">'
                   f'n={n}, median={_fmt(med)}</text>')
    out += _svg_close()
    return "\n".join(out) + "\n"


def line_chart(x: list[float], y: list[float], *, title: str, xlabel: str, ylabel: str,
               fit: dict | None = None, width: int = DEFAULT_W, height: int = DEFAULT_H,
               note: str = "") -> str:
    """Observed points connected in x order, optionally with a fitted line."""
    xs, ys = _finite(x), _finite(y)
    if len(xs) != len(ys):
        raise ChartError(f"x and y length mismatch: {len(xs)} vs {len(ys)}")
    if len(xs) < 2:
        raise ChartError("line chart needs at least two points")
    order = sorted(range(len(xs)), key=lambda i: xs[i])
    xs = [xs[i] for i in order]
    ys = [ys[i] for i in order]
    yvals = list(ys)
    if fit and fit.get("slope") is not None:
        yvals += [fit["intercept"] + fit["slope"] * xs[0], fit["intercept"] + fit["slope"] * xs[-1]]
    lo_x, hi_x = min(xs), max(xs)
    if lo_x == hi_x:
        lo_x, hi_x = lo_x - 1, hi_x + 1
    lo_y, hi_y = min(yvals), max(yvals)
    if lo_y == hi_y:
        lo_y, hi_y = lo_y - 1, hi_y + 1
    pad = (hi_y - lo_y) * 0.08
    lo_y, hi_y = lo_y - pad, hi_y + pad
    yticks = [t for t in _nice_ticks(lo_y, hi_y) if lo_y <= t <= hi_y] or [lo_y, hi_y]
    left, right = MARGIN["left"], width - MARGIN["right"]
    top, bottom = MARGIN["top"], height - MARGIN["bottom"]
    py = [(_scale(t, lo_y, hi_y, bottom, top), t) for t in yticks]
    meta = {"chart": "line", "x": xs, "y": ys, "fit": fit, "xlabel": xlabel, "ylabel": ylabel,
            "data_digest": _digest({"x": xs, "y": ys, "fit": fit})}
    out = _svg_open(width, height, title, note or ylabel, meta)
    # x tick labels: 5 evenly spaced actual x values
    n_xt = min(5, len(xs))
    idx = sorted({round(i * (len(xs) - 1) / max(1, n_xt - 1)) for i in range(n_xt)})
    xt_labels = [_fmt(xs[i]) for i in idx]
    out += _axes(width, height, xt_labels, py, ylabel, xlabel, lo_y, hi_y)
    pts = " ".join(f"{_scale(xv, lo_x, hi_x, left, right):.2f},{_scale(yv, lo_y, hi_y, bottom, top):.2f}"
                   for xv, yv in zip(xs, ys))
    out.append(f'<polyline points="{pts}" fill="none" stroke="{PALETTE[0]}" stroke-width="1.6" opacity="0.75"/>')
    for xv, yv in zip(xs, ys):
        out.append(f'<circle cx="{_scale(xv, lo_x, hi_x, left, right):.2f}" '
                   f'cy="{_scale(yv, lo_y, hi_y, bottom, top):.2f}" r="3" fill="{PALETTE[0]}">'
                   f'<title>({_fmt(xv)}, {_fmt(yv)})</title></circle>')
    if fit and fit.get("slope") is not None:
        x0, x1 = lo_x, hi_x
        y0 = fit["intercept"] + fit["slope"] * x0
        y1 = fit["intercept"] + fit["slope"] * x1
        out.append(f'<line x1="{_scale(x0, lo_x, hi_x, left, right):.2f}" y1="{_scale(y0, lo_y, hi_y, bottom, top):.2f}" '
                   f'x2="{_scale(x1, lo_x, hi_x, left, right):.2f}" y2="{_scale(y1, lo_y, hi_y, bottom, top):.2f}" '
                   f'stroke="{PALETTE[1]}" stroke-width="2" stroke-dasharray="6 4"/>')
        label = f'fit: y = {_fmt(fit["intercept"])} + {_fmt(fit["slope"])}x'
        if fit.get("r2") is not None:
            label += f'  (R\u00b2={_fmt(fit["r2"])})'
        out.append(f'<text x="{right}" y="{top + 14}" text-anchor="end" font-size="11" '
                   f'font-family="Segoe UI, Arial, sans-serif" fill="{PALETTE[1]}">{escape(label)}</text>')
    out += _svg_close()
    return "\n".join(out) + "\n"


def histogram(values: list[float], *, bins: int = 10, title: str, xlabel: str, ylabel: str = "count",
              width: int = DEFAULT_W, height: int = DEFAULT_H, note: str = "") -> str:
    vals = _finite(values)
    if len(vals) < 2:
        raise ChartError("histogram needs at least two finite values")
    lo, hi = min(vals), max(vals)
    if lo == hi:
        lo, hi = lo - 0.5, hi + 0.5
    width_bin = (hi - lo) / bins
    counts = [0] * bins
    for v in vals:
        idx = min(bins - 1, int((v - lo) / width_bin))
        counts[idx] += 1
    labels = [f"{_fmt(lo + i * width_bin)}" for i in range(bins)]
    edges = [lo + i * width_bin for i in range(bins + 1)]
    meta = {"chart": "histogram", "bins": bins, "edges": edges, "counts": counts,
            "xlabel": xlabel, "data_digest": _digest({"edges": edges, "counts": counts})}
    top, bottom = MARGIN["top"], height - MARGIN["bottom"]
    left, right = MARGIN["left"], width - MARGIN["right"]
    ymax = max(counts) or 1
    yticks = [t for t in _nice_ticks(0, ymax, target=5) if 0 <= t <= ymax + 0.5]
    py = [(_scale(t, 0, ymax, bottom, top), t) for t in yticks]
    out = _svg_open(width, height, title, note or xlabel, meta)
    out += _axes(width, height, labels, py, ylabel, xlabel, 0, ymax)
    band = (right - left) / bins
    for i, c in enumerate(counts):
        y = _scale(c, 0, ymax, bottom, top)
        out.append(f'<rect x="{left + i * band + 1:.2f}" y="{y:.2f}" width="{band - 2:.2f}" '
                   f'height="{bottom - y:.2f}" fill="{PALETTE[0]}" opacity="0.75">'
                   f'<title>[{_fmt(edges[i])}, {_fmt(edges[i + 1])}): {c}</title></rect>')
    out += _svg_close()
    return "\n".join(out) + "\n"


def scatter_chart(x: list[float], y: list[float], *, title: str, xlabel: str, ylabel: str,
                  fit: dict | None = None, width: int = DEFAULT_W, height: int = DEFAULT_H,
                  note: str = "") -> str:
    xs, ys = _finite(x), _finite(y)
    if len(xs) != len(ys):
        raise ChartError(f"x and y length mismatch: {len(xs)} vs {len(ys)}")
    if len(xs) < 2:
        raise ChartError("scatter chart needs at least two points")
    lo_x, hi_x = min(xs), max(xs)
    lo_y, hi_y = min(ys), max(ys)
    if lo_x == hi_x:
        lo_x, hi_x = lo_x - 1, hi_x + 1
    if lo_y == hi_y:
        lo_y, hi_y = lo_y - 1, hi_y + 1
    padx, pady = (hi_x - lo_x) * 0.06, (hi_y - lo_y) * 0.08
    lo_x, hi_x = lo_x - padx, hi_x + padx
    lo_y, hi_y = lo_y - pady, hi_y + pady
    left, right = MARGIN["left"], width - MARGIN["right"]
    top, bottom = MARGIN["top"], height - MARGIN["bottom"]
    xticks = [t for t in _nice_ticks(lo_x, hi_x) if lo_x <= t <= hi_x] or [lo_x, hi_x]
    yticks = [t for t in _nice_ticks(lo_y, hi_y) if lo_y <= t <= hi_y] or [lo_y, hi_y]
    xlabels = [_fmt(t) for t in xticks]
    py = [(_scale(t, lo_y, hi_y, bottom, top), t) for t in yticks]
    meta = {"chart": "scatter", "x": xs, "y": ys, "fit": fit, "xlabel": xlabel, "ylabel": ylabel,
            "data_digest": _digest({"x": xs, "y": ys, "fit": fit})}
    out = _svg_open(width, height, title, note or ylabel, meta)
    out += _axes(width, height, xlabels, py, ylabel, xlabel, lo_y, hi_y)
    for xv, yv in zip(xs, ys):
        out.append(f'<circle cx="{_scale(xv, lo_x, hi_x, left, right):.2f}" '
                   f'cy="{_scale(yv, lo_y, hi_y, bottom, top):.2f}" r="3.2" fill="{PALETTE[0]}" opacity="0.6">'
                   f'<title>({_fmt(xv)}, {_fmt(yv)})</title></circle>')
    if fit and fit.get("slope") is not None:
        y0 = fit["intercept"] + fit["slope"] * lo_x
        y1 = fit["intercept"] + fit["slope"] * hi_x
        out.append(f'<line x1="{left}" y1="{_scale(y0, lo_y, hi_y, bottom, top):.2f}" x2="{right}" '
                   f'y2="{_scale(y1, lo_y, hi_y, bottom, top):.2f}" stroke="{PALETTE[1]}" '
                   f'stroke-width="2" stroke-dasharray="6 4"/>')
    out += _svg_close()
    return "\n".join(out) + "\n"


def _quantile(sorted_vals: list[float], q: float) -> float:
    """Linear-interpolation quantile (same convention as numpy's default)."""
    if not sorted_vals:
        raise ChartError("quantile of empty data")
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    pos = (len(sorted_vals) - 1) * q
    lo = math.floor(pos)
    hi = math.ceil(pos)
    if lo == hi:
        return sorted_vals[int(pos)]
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (pos - lo)
