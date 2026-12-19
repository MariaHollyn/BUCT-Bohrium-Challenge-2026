"""Figure assembly: journal layout, panels, shared legend, colour bars, captions."""
from __future__ import annotations

import math

from .canvas import Scene
from .charts import DEFAULT_STYLE, render_panel
from .palette import categorical, diverging, sequential, grayscale
from .textmetrics import text_height, text_width

JOURNAL_WIDTHS_IN = {"single": 3.5, "1.5": 4.5, "double": 7.0}
IN_TO_PT = 72.0


def _wrap(text, size, max_width):
    """Greedy word wrap; CJK text may break between any two wide chars."""
    if not text:
        return []
    lines, cur = [], ""
    for token in text.split(" "):
        candidate = (cur + " " + token) if cur else token
        if text_width(candidate, size) <= max_width:
            cur = candidate
            continue
        if cur:
            lines.append(cur)
        # long token: hard-break by character
        while text_width(token, size) > max_width and len(token) > 1:
            k = len(token)
            while k > 1 and text_width(token[:k], size) > max_width:
                k -= 1
            lines.append(token[:k])
            token = token[k:]
        cur = token
    if cur:
        lines.append(cur)
    return lines


def _norm_panels(spec):
    if spec.get("panels"):
        return list(spec["panels"])
    panel = {k:v for k,v in spec.items() if k not in ('id','title','export','caption_text','number')}
    if "id" not in panel:
        panel["id"] = "A"
    return [panel]


def build_figure(spec, table, style=None):
    """Render one figure spec into a Scene plus an audit record."""
    style = {**DEFAULT_STYLE, **(style or {})}
    export = spec.get("export") or {}
    journal = export.get("journal", "single")
    width_in = export.get("width_in") or JOURNAL_WIDTHS_IN.get(journal, 3.5)
    if journal not in JOURNAL_WIDTHS_IN and not export.get("width_in"):
        width_in = JOURNAL_WIDTHS_IN["single"]
    panels_spec = _norm_panels(spec)
    n = len(panels_spec)
    ncols = spec.get("ncols") or (2 if n > 1 and width_in >= 5.0 else 1)
    ncols = min(ncols, n)
    nrows = math.ceil(n / ncols)
    height_in = export.get("height_in")
    if not height_in:
        height_in = (2.5 if nrows == 1 else 2.3 * nrows) * (1.0 if width_in >= 5 else 0.92)
    if spec.get("caption_on_figure"):
        height_in += 0.55
    W, H = width_in * IN_TO_PT, height_in * IN_TO_PT

    pad = 7.0
    top = pad + (text_height(9) if spec.get("title") else 0)
    # reserve space for legend / colour bars
    legend_entries = []
    colorbars = []
    panels = []
    # first pass in a scratch scene to collect legends/colorbars and encoded data
    scratch = Scene(W, H)
    cell_w = (W - 2 * pad) / ncols
    cell_h = (H - top - pad) / nrows
    for i, pspec in enumerate(panels_spec):
        r, c = divmod(i, ncols)
        rect = (pad + c * cell_w, top + r * cell_h, cell_w - 6, cell_h - 6)
        out = render_panel(scratch, rect, pspec, table, style)
        for e in out.legend:
            if e.get("label") and e["label"] not in [x["label"] for x in legend_entries]:
                legend_entries.append(e)
        if out.colorbar:
            colorbars.append(out.colorbar)
        panels.append(out)

    legend_right = bool(legend_entries) and width_in >= 4.2
    legend_bottom = bool(legend_entries) and not legend_right
    legend_w = 0.0
    if legend_right:
        legend_w = max(text_width(e["label"], style["legend_size"]) for e in legend_entries) + 24
    cbar_w = 0.0
    if colorbars:
        cbar_w = 44.0
    avail_w = W - 2 * pad - legend_w - cbar_w
    slot = max([text_width(e['label'],style['legend_size'])+24 for e in legend_entries] or [1])
    per_row = max(1,int(avail_w // slot))
    key_h = (text_height(style['legend_size'])+3) * math.ceil(len(legend_entries)/per_row)
    avail_h = H - top - pad - (key_h+4 if legend_bottom else 0.0)
    if avail_w/ncols<88 or avail_h/nrows<80 or (legend_bottom and slot>avail_w):
        raise ValueError('not enough space for readable panels and legend; enlarge export')
    cell_w = avail_w / ncols
    cell_h = avail_h / nrows

    scene = Scene(W, H)
    panels = []
    panel_rects = []
    for i, pspec in enumerate(panels_spec):
        r, c = divmod(i, ncols)
        rect = (pad + c * cell_w + 3, top + r * cell_h + 3, cell_w - 8, cell_h - 8)
        same_col_above = any(j // ncols == c and j < i and
                             _axis_key(panels_spec[j]) == _axis_key(pspec) for j in range(i))
        same_row_left = any(j // ncols == r and j < i and
                            _axis_key(panels_spec[j], y=True) == _axis_key(pspec, y=True)
                            for j in range(i))
        out = render_panel(scene, rect, pspec, table, style)
        # panel letter
        if pspec.get("id"):
            scene.text(rect[0], rect[1], str(pspec["id"]), size=9, weight="bold",
                       anchor="start", valign="top", color=style["text_color"])
        panels.append(out)
        panel_rects.append(rect)

    # legend
    legend_rect = None
    if legend_entries:
        if legend_right:
            lx = W - pad - legend_w - cbar_w + 6
            ly = top + 2
            for e in legend_entries:
                _legend_entry(scene, lx, ly, e, style)
                ly += text_height(style["legend_size"]) + 3.5
            legend_rect = (lx - 6, top, legend_w, ly - top)
            if colorbars:
                _colorbar(scene, W - pad - cbar_w + 2, top + 4, 16.0,
                          min(H * 0.55, 150.0), colorbars[0], style)
                cbar_w_used = cbar_w
        else:
            lx = pad
            ly = H - pad - key_h
            for k, e in enumerate(legend_entries):
                row, col = divmod(k, per_row)
                _legend_entry(scene, lx + col * slot, ly + row * (text_height(style["legend_size"]) + 3),
                              e, style)
            legend_rect = (lx, ly, avail_w, key_h)
            if colorbars:
                _colorbar(scene, W-pad-cbar_w+2, top+4,16,min(avail_h*0.7,150),colorbars[0],style)
    elif colorbars:
        _colorbar(scene, W - pad - cbar_w + 10, top + 4, 16.0, min(H * 0.55, 150.0),
                  colorbars[0], style)
    if colorbars and legend_entries and legend_right:
        pass

    if spec.get("title"):
        scene.text(W / 2, pad * 0.5, spec["title"], size=9, weight="bold",
                   anchor="middle", valign="top", color=style["text_color"])

    caption_lines = []
    if spec.get("caption_on_figure") and spec.get("caption_text"):
        size = 6.8
        lines = _wrap(spec["caption_text"], size, W - 2 * pad)
        y = H - pad - (len(lines) - 1) * (size * 1.25) - size
        for line in lines:
            scene.text(pad, y, line, size=size, anchor="start", valign="baseline",
                       color=style["text_color"])
            y += size * 1.25
        caption_lines = lines
    record = {
        "figure_id": spec.get("id", "fig1"),
        "size_in": [width_in, height_in],
        "size_pt": [W, H],
        "journal_width": journal,
        "ncols": ncols, "nrows": nrows,
        "n_panels": n,
        "panels": panels,
        "legend_entries": legend_entries,
        "legend_rect": legend_rect,
        "colorbars": colorbars,
        "panel_rects": panel_rects,
        "caption_lines": caption_lines,
        "n_items": scene.n_items(),
    }
    return scene, record


def _axis_key(pspec, y=False):
    return (pspec.get("y") if y else pspec.get("x"), pspec.get("chart"))


def _legend_entry(scene, x, y, entry, style):
    size = style["legend_size"]
    color = entry.get("color", "#000000")
    marker = entry.get("marker", "square")
    if entry.get("linestyle") is not None or entry.get("kind") == "line":
        scene.line([(x, y + size * 0.35), (x + 10, y + size * 0.35)], width=1.0,
                   color=color, dash=entry.get("linestyle"))
    else:
        scene.marker(x + 4, y + size * 0.35, shape=marker, size=4.0, fill=color, stroke=None)
    scene.text(x + 12, y + size * 0.35, entry["label"], size=size, anchor="start",
               valign="middle", color=style["text_color"])


def _colorbar(scene, x, y, w, h, cbar, style):
    fn = {"sequential": sequential, "diverging": diverging,
          "grayscale": grayscale}.get(cbar.get("cmap", "sequential"), sequential)
    steps = 48
    for i in range(steps):
        t = 1 - i / (steps - 1)
        scene.rect(x, y + i * h / steps, w, h / steps + 0.4, fill=fn(t))
    scene.rect(x, y, w, h, fill=None, stroke="#333333", lw=0.6)
    vmin, vmax = cbar["vmin"], cbar["vmax"]
    ticks = cbar.get("ticks") or [vmin, (vmin + vmax) / 2, vmax]
    for t in ticks:
        p = (t - vmin) / (vmax - vmin) if vmax > vmin else 0.5
        yy = y + h - p * h
        scene.line([(x + w, yy), (x + w + 2, yy)], width=0.6, color="#333333")
        scene.text(x + w + 3.5, yy, _fmt_tick(t), size=style["tick_size"] - 0.5,
                   anchor="start", valign="middle", color=style["text_color"])
    label = cbar.get("label") or ""
    if cbar.get("unit"):
        label = f"{label} ({cbar['unit']})" if label else f"({cbar['unit']})"
    if label:
        scene.text(x + w / 2, y - 3, label, size=style["tick_size"], anchor="middle",
                   valign="bottom", color=style["text_color"])


def _fmt_tick(v):
    if v is None:
        return ""
    if abs(v) >= 1e4 or (v and abs(v) < 1e-2):
        return f"{v:.2g}"
    s = f"{v:.3f}".rstrip("0").rstrip(".")
    return s if s not in ("-0", "") else "0"


def summary_facts(record):
    """Small JSON-safe facts extracted from a figure record."""
    return {
        "figure_id": record["figure_id"],
        "size_in": record["size_in"],
        "n_panels": record["n_panels"],
        "charts": [p.encoded.get("chart") for p in record["panels"]],
        "n_legend_entries": len(record["legend_entries"]),
        "n_colorbars": len(record["colorbars"]),
        "n_items": record["n_items"],
    }
