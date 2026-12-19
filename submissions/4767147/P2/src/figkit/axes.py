"""Scales, tick locators/formatters and the axes frame drawing."""
from __future__ import annotations

import datetime as dt
import math

from .textmetrics import text_height, text_width

EPOCH = dt.datetime(1970, 1, 1)


def _secs(d):
    return (d - EPOCH).total_seconds()


def _from_secs(s):
    return EPOCH + dt.timedelta(seconds=s)


def nice_ticks(lo, hi, target=5):
    """Classic 1/2/5 x 10^k ticks covering [lo, hi]."""
    if lo == hi:
        d = abs(lo) * 0.1 or 1.0
        lo, hi = lo - d, hi + d
    if hi < lo:
        lo, hi = hi, lo
    raw = (hi - lo) / max(1, target)
    mag = 10 ** math.floor(math.log10(raw))
    step = mag
    for mult in (1, 2, 2.5, 5, 10):
        step = mult * mag
        if (hi - lo) / step <= target * 1.6:
            break
    start = math.ceil(lo / step - 1e-9) * step
    ticks = []
    for i in range(256):
        v = start + i * step
        if v > hi + step * 1e-9:
            break
        if ticks and v <= ticks[-1]:
            raise ValueError('tick precision exhausted; rescale the source values')
        ticks.append(v)
    return ticks, step


def log_ticks(lo, hi):
    """Major ticks at decades (with 2/5 when the span is narrow), minors 2..9."""
    lo = max(lo, 1e-300)
    e0, e1 = math.floor(math.log10(lo)), math.ceil(math.log10(hi))
    major, minor = [], []
    for e in range(int(e0), int(e1) + 1):
        base = 10.0 ** e
        for m in (1, 2, 5):
            v = m * base
            if lo <= v <= hi:
                major.append(v)
        for m in range(2, 10):
            v = m * base
            if lo <= v <= hi:
                minor.append(v)
    if len(major) > 8:
        major = [10.0 ** e for e in range(int(e0), int(e1) + 1)]
    return sorted(set(major)), sorted(set(minor))


_TIME_STEPS = [
    (1, "s", "%H:%M:%S"), (5, "s", "%H:%M:%S"), (15, "s", "%H:%M:%S"), (30, "s", "%H:%M:%S"),
    (60, "s", "%H:%M"), (300, "s", "%H:%M"), (900, "s", "%H:%M"), (1800, "s", "%H:%M"),
    (3600, "s", "%m-%d %H:%M"), (3 * 3600, "s", "%m-%d %H:%M"), (6 * 3600, "s", "%m-%d %H:%M"),
    (12 * 3600, "s", "%m-%d %H:%M"), (86400, "s", "%m-%d"), (2 * 86400, "s", "%m-%d"),
    (7 * 86400, "s", "%m-%d"), (14 * 86400, "s", "%Y-%m-%d"), (None, "month", "%Y-%m"),
    (None, "3month", "%Y-%m"), (None, "year", "%Y"),
]
_MONTH_SECONDS = {"month": 30.44 * 86400, "3month": 91.31 * 86400, "year": 365.25 * 86400}


def datetime_ticks(lo, hi, target=5):
    """Return (tick datetimes, unit label, formatted labels)."""
    span = (hi - lo).total_seconds()
    if span <= 0:
        return [lo], "s", [lo.strftime("%Y-%m-%d")]
    ideal = span / max(1, target)
    chosen = _TIME_STEPS[-1]
    for step in _TIME_STEPS:
        secs = step[0] if step[0] is not None else _MONTH_SECONDS[step[1]]
        if secs >= ideal:
            chosen = step
            break
    secs, unit, fmt = chosen
    ticks = []
    if unit in _MONTH_SECONDS:
        step_m = {"month": 1, "3month": 3, "year": 12}[unit]
        y, m = lo.year, lo.month
        if unit == "year":
            m = 1
        d = dt.datetime(y, m, 1)
        while d < lo:
            m += step_m
            y += (m - 1) // 12
            m = (m - 1) % 12 + 1
            d = dt.datetime(y, m, 1)
        while d <= hi:
            ticks.append(d)
            m += step_m
            y += (m - 1) // 12
            m = (m - 1) % 12 + 1
            d = dt.datetime(y, m, 1)
    else:
        t = math.floor(_secs(lo) / secs) * secs
        while t <= _secs(hi) + 1e-6:
            if t >= _secs(lo) - 1e-6:
                ticks.append(_from_secs(t))
            t += secs
    labels = [d.strftime(fmt) for d in ticks]
    if fmt == "%Y-%m":
        seen = set()
        for i, lab in enumerate(labels):
            if lab in seen:
                labels[i] = ticks[i].strftime("%Y-%m")
            seen.add(lab)
    return ticks, unit, labels


class Scale:
    """Maps data values to a normalised position in [0, 1]."""

    def __init__(self, kind, lo, hi, *, log=False):
        self.kind = kind          # numeric | datetime
        self.log = bool(log)
        if self.log and (lo is None or hi is None or lo <= 0 or hi <= 0):
            raise ValueError("a log scale needs strictly positive limits")
        if lo == hi:
            pad = abs(lo) * 0.05 or 1.0
            lo, hi = lo - pad, hi + pad
        self.lo, self.hi = lo, hi

    def _num(self, v):
        if self.kind == "datetime":
            return _secs(v) if isinstance(v, dt.datetime) else float(v)
        return float(v)

    def fwd(self, v):
        a, b, x = self._num(self.lo), self._num(self.hi), self._num(v)
        if self.log:
            la, lb, lx = math.log10(a), math.log10(b), math.log10(x)
            return (lx - la) / (lb - la)
        return (x - a) / (b - a)

    def inv(self, p):
        a, b = self._num(self.lo), self._num(self.hi)
        if self.log:
            v = 10 ** (math.log10(a) + p * (math.log10(b) - math.log10(a)))
        else:
            v = a + p * (b - a)
        return _from_secs(v) if self.kind == "datetime" else v


class BandScale:
    """Positions for categorical levels (centre of each band)."""

    def __init__(self, levels, padding=0.25):
        self.levels = list(levels)
        self.padding = padding
        self.index = {lv: i for i, lv in enumerate(self.levels)}

    def width(self):
        n = max(1, len(self.levels))
        return 1.0 / (n + self.padding * (n - 1))

    def step(self):
        return self.width() * (1 + self.padding)

    def center(self, level):
        return self.index[level] * self.step() + self.width() / 2

    def band(self):
        return self.width()


def format_axis_values(ticks, step=None, log=False):
    """Return (labels, offset_exponent) using a shared x10^k offset."""
    if not ticks:
        return [], 0
    if log:
        labels = []
        for v in ticks:
            if v >= 1e4 or v < 1e-2:
                e = math.floor(math.log10(v))
                m = v / 10 ** e
                labels.append(f"1e{e}" if abs(m - 1) < 1e-9 else f"{m:g}e{e}")
            else:
                labels.append(f"{v:g}")
        return labels, 0
    max_abs = max(abs(v) for v in ticks)
    exp = 0
    if max_abs >= 1e4 or (0 < max_abs < 1e-2):
        exp = int(math.floor(math.log10(max_abs)))
    scaled = [v / 10 ** exp for v in ticks]
    step_s = step / 10 ** exp if step else None
    if step_s and step_s > 0:
        dec = min(6, max(0, int(math.ceil(-math.log10(step_s) - 1e-9))))
    else:
        dec = 0
    for precision in range(dec, 18):
        raw = [f'{v:.{precision}f}' for v in scaled]
        labels = [s.rstrip('0').rstrip('.') if '.' in s else s for s in raw]
        labels = ['0' if s == '-0' else s for s in labels]
        if len(set(labels)) == len(labels) and all(
                abs(float(s) - v) <= abs(step_s or 1) * 1e-8 for s,v in zip(labels,scaled)):
            return labels, exp
    raise ValueError('cannot label ticks accurately; change axis scaling')


class Axis:
    """One axis of a panel: scale, ticks, labels."""

    def __init__(self, kind, lo, hi=None, *, log=False, label="", unit="", ordinal=False):
        self.kind = kind
        self.scale = Scale(kind, lo, hi, log=log) if kind != "band" else None
        self.band = BandScale(lo) if kind == "band" else None
        self.log = log
        self.label = label
        self.unit = unit
        self.ordinal = ordinal
        self.ticks = []
        self.tick_labels = []
        self.minor = []
        self.offset_exp = 0
        self.tick_size = 7.0
        self.label_size = 8.0

    def prepare(self, extent_pt=120.0, target=5):
        if self.kind == "band":
            self.ticks = list(self.band.levels)
            self.tick_labels = list(self.band.levels)
            return
        lo, hi = self.scale.lo, self.scale.hi
        if self.kind == "datetime":
            self.ticks, _unit, self.tick_labels = datetime_ticks(lo, hi, target=target)
            return
        if self.log:
            self.ticks, self.minor = log_ticks(lo, hi)
            self.tick_labels, self.offset_exp = format_axis_values(self.ticks, log=True)
        else:
            self.ticks, step = nice_ticks(lo, hi, target=target)
            self.tick_labels, self.offset_exp = format_axis_values(self.ticks, step)

    def pos(self, v):
        if self.kind == "band":
            return self.band.center(v)
        return self.scale.fwd(v)

    def max_tick_width(self):
        return max([text_width(t, self.tick_size) for t in self.tick_labels] or [0.0])

    def tick_label_height(self):
        return text_height(self.tick_size)

    def axis_label_text(self):
        if not self.label:
            return ""
        return f"{self.label} ({self.unit})" if self.unit else self.label

    def offset_text(self):
        return f"x10^{self.offset_exp}" if self.offset_exp else ""


def draw_frame(scene, rect, xaxis, yaxis, style, *, grid=True, x_tick_labels=True,
               y_tick_labels=True, top_right_frame=False, spine_color="#333333"):
    """Draw the axes frame, ticks and tick labels inside ``rect`` (x, y, w, h)."""
    x, y, w, h = rect
    tick_len = style.get("tick_len", 3.0)
    lw = style.get("axes_lw", 0.7)
    grid_color = style.get("grid_color", "#DDDDDD")
    tick_color = style.get("tick_color", "#333333")
    label_color = style.get("text_color", "#1a1a1a")

    if grid:
        for t in xaxis.ticks:
            if xaxis.kind == "band":
                continue
            px = x + xaxis.pos(t) * w
            scene.line([(px, y), (px, y + h)], width=0.4, color=grid_color)
        for t in yaxis.ticks:
            if yaxis.kind == "band":
                continue
            py = y + h - yaxis.pos(t) * h
            scene.line([(x, py), (x + w, py)], width=0.4, color=grid_color)

    scene.line([(x, y), (x, y + h)], width=lw, color=spine_color)
    scene.line([(x, y + h), (x + w, y + h)], width=lw, color=spine_color)
    if top_right_frame:
        scene.line([(x, y), (x + w, y)], width=lw, color=spine_color)
        scene.line([(x + w, y), (x + w, y + h)], width=lw, color=spine_color)

    for t, lab in zip(xaxis.ticks, xaxis.tick_labels):
        px = x + xaxis.pos(t) * w
        scene.line([(px, y + h), (px, y + h + tick_len)], width=lw, color=tick_color)
        if x_tick_labels:
            if xaxis.kind == "band" and xaxis.max_tick_width() > xaxis.band.step() * w - 3:
                raise ValueError('category labels overlap; widen the figure or use shorter labels and a key')
            else:
                scene.text(px, y + h + tick_len + 1.5, lab, size=xaxis.tick_size,
                           anchor="middle", valign="top", color=label_color)
    if xaxis.minor:
        for t in xaxis.minor:
            px = x + xaxis.scale.fwd(t) * w
            scene.line([(px, y + h), (px, y + h + tick_len * 0.55)], width=lw * 0.8,
                       color=tick_color)
    if x_tick_labels and xaxis.axis_label_text():
        scene.text(x + w / 2, y + h + tick_len + 1.5 + xaxis.tick_label_height() + 2.0,
                   xaxis.axis_label_text(), size=xaxis.label_size, anchor="middle",
                   valign="top", color=label_color)
    if xaxis.offset_text():
        scene.text(x + w, y + h + tick_len + 1.5 + xaxis.tick_label_height() + 1.0,
                   xaxis.offset_text(), size=xaxis.tick_size * 0.9, anchor="end",
                   valign="top", color=label_color)

    for t, lab in zip(yaxis.ticks, yaxis.tick_labels):
        py = y + h - yaxis.pos(t) * h
        scene.line([(x - tick_len, py), (x, py)], width=lw, color=tick_color)
        if y_tick_labels:
            scene.text(x - tick_len - 1.5, py, lab, size=yaxis.tick_size, anchor="end",
                       valign="middle", color=label_color)
    if yaxis.minor:
        for t in yaxis.minor:
            py = y + h - yaxis.scale.fwd(t) * h
            scene.line([(x - tick_len * 0.55, py), (x, py)], width=lw * 0.8, color=tick_color)
    if y_tick_labels and yaxis.axis_label_text():
        scene.text(x - tick_len - 1.5 - yaxis.max_tick_width() - 4.0 - 0.55 * text_height(yaxis.label_size), y + h / 2,
                   yaxis.axis_label_text(), size=yaxis.label_size, anchor="middle",
                   valign="middle", rotate=-90, color=label_color)
    if yaxis.offset_text():
        scene.text(x - tick_len - 1.5 - yaxis.max_tick_width(), y - 1.0,
                   yaxis.offset_text(), size=yaxis.tick_size * 0.9, anchor="end",
                   valign="bottom", color=label_color)


def margins_for(xaxis, yaxis, *, x_tick_labels=True, y_tick_labels=True, style=None):
    """Space needed around a panel for its ticks and labels, in points."""
    style = style or {}
    tick_len = style.get("tick_len", 3.0)
    left = 0.0
    if y_tick_labels:
        left = tick_len + 1.5 + yaxis.max_tick_width() + 2.0
        if yaxis.axis_label_text():
            left += text_height(yaxis.label_size) + 3.0
    bottom = 0.0
    if x_tick_labels:
        bottom = tick_len + 1.5 + xaxis.tick_label_height() + 2.0
        if xaxis.axis_label_text():
            bottom += text_height(xaxis.label_size)
        if xaxis.kind == "band" and any(len(t) > 6 for t in xaxis.tick_labels):
            bottom += text_height(xaxis.tick_size) * 0.8
    top = text_height(xaxis.tick_size) * 0.6
    right = 4.0
    return {"left": left, "bottom": bottom, "top": top, "right": right}
