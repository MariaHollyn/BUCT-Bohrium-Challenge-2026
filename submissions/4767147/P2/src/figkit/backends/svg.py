"""SVG backend (pure stdlib): vector output with editable text."""
from __future__ import annotations

import base64
import os
from xml.sax.saxutils import escape

from ..textmetrics import has_wide_chars

FONT_SANS = "DejaVu Sans, Arial, Helvetica, Liberation Sans, sans-serif"
FONT_CJK = "Microsoft YaHei, Noto Sans CJK SC, Source Han Sans SC, SimSun, sans-serif"


def _font_family(s, family):
    if family == "cjk" or has_wide_chars(s):
        return FONT_CJK
    return FONT_SANS


def _dash(d):
    return f' stroke-dasharray="{d}"' if d else ""


def _marker(el, it):
    x, y, s = it["x"], it["y"], it["size"] / 2.0
    fill = it["fill"] or "none"
    stroke = it["stroke"] or "none"
    common = f'fill="{fill}" stroke="{stroke}" stroke-width="{it["lw"]}"'
    shape = it["shape"]
    if shape == "circle":
        el.append(f'<circle cx="{x:.3f}" cy="{y:.3f}" r="{s:.3f}" {common}/>')
    elif shape == "square":
        el.append(f'<rect x="{x-s:.3f}" y="{y-s:.3f}" width="{2*s:.3f}" height="{2*s:.3f}" {common}/>')
    elif shape == "triangle":
        pts = f"{x:.3f},{y-s:.3f} {x-s:.3f},{y+s:.3f} {x+s:.3f},{y+s:.3f}"
        el.append(f'<polygon points="{pts}" {common}/>')
    elif shape == "diamond":
        pts = f"{x:.3f},{y-s:.3f} {x+s:.3f},{y:.3f} {x:.3f},{y+s:.3f} {x-s:.3f},{y:.3f}"
        el.append(f'<polygon points="{pts}" {common}/>')
    elif shape in ("plus", "x"):
        if shape == "plus":
            segs = [((x - s, y), (x + s, y)), ((x, y - s), (x, y + s))]
        else:
            segs = [((x - s, y - s), (x + s, y + s)), ((x - s, y + s), (x + s, y - s))]
        for (x0, y0), (x1, y1) in segs:
            el.append(f'<line x1="{x0:.3f}" y1="{y0:.3f}" x2="{x1:.3f}" y2="{y1:.3f}" '
                      f'stroke="{fill}" stroke-width="{max(it["lw"], 0.8):.2f}" '
                      f'stroke-linecap="round"/>')
    else:
        el.append(f'<circle cx="{x:.3f}" cy="{y:.3f}" r="{s:.3f}" {common}/>')


def render_svg(scene, path, *, embed_images=True):
    """Write ``scene`` as SVG. Returns facts about the written file."""
    facts = {"format": "svg", "n_text": 0, "n_items": 0, "fonts_referenced": set(),
             "embedded_images": 0, "unsupported": []}
    el = []
    el.append('<?xml version="1.0" encoding="UTF-8"?>')
    el.append(f'<svg xmlns="http://www.w3.org/2000/svg" '
              f'xmlns:xlink="http://www.w3.org/1999/xlink" '
              f'width="{scene.width_pt:.3f}pt" height="{scene.height_pt:.3f}pt" '
              f'viewBox="0 0 {scene.width_pt:.3f} {scene.height_pt:.3f}">')
    el.append(f'<rect x="0" y="0" width="{scene.width_pt:.3f}" height="{scene.height_pt:.3f}" '
              f'fill="{scene.background}"/>')
    for it in scene.items:
        op = it["op"]
        facts["n_items"] += 1
        if op == "text":
            facts["n_text"] += 1
            fam = _font_family(it["s"], it["family"])
            facts["fonts_referenced"].add("cjk" if fam == FONT_CJK else "sans")
            y = it["y"]
            if it["valign"] == "top":
                y += it["size"] * 0.8
            elif it["valign"] == "middle":
                y += it["size"] * 0.35
            elif it["valign"] == "bottom":
                y -= it["size"] * 0.2
            weight = ' font-weight="bold"' if it["weight"] == "bold" else ""
            rot = (f' transform="rotate({it["rotate"]:.3f} {it["x"]:.3f} {y:.3f})"'
                   if it["rotate"] else "")
            op_attr = f' opacity="{it["opacity"]}"' if it["opacity"] < 1 else ""
            el.append(f'<text x="{it["x"]:.3f}" y="{y:.3f}" font-family="{fam}" '
                      f'font-size="{it["size"]:.3f}" fill="{it["color"]}" '
                      f'text-anchor="{it["anchor"]}"{weight}{rot}{op_attr}>'
                      f'{escape(it["s"])}</text>')
        elif op == "line":
            pts = it["pts"]
            d = " ".join(f'{"M" if i == 0 else "L"}{x:.3f},{y:.3f}' for i, (x, y) in enumerate(pts))
            cap = ' stroke-linecap="round"' if it["cap"] == "round" else ""
            el.append(f'<path d="{d}" fill="none" stroke="{it["color"]}" '
                      f'stroke-width="{it["width"]:.3f}"{_dash(it["dash"])}{cap}/>')
        elif op == "rect":
            fill = it["fill"] or "none"
            stroke = f' stroke="{it["stroke"]}" stroke-width="{it["lw"]}"' if it["stroke"] else ""
            el.append(f'<rect x="{it["x"]:.3f}" y="{it["y"]:.3f}" width="{it["w"]:.3f}" '
                      f'height="{it["h"]:.3f}" fill="{fill}"{stroke}{_dash(it["dash"])}/>')
        elif op == "poly":
            d = " ".join(f'{"M" if i == 0 else "L"}{x:.3f},{y:.3f}' for i, (x, y) in enumerate(it["pts"]))
            if it["closed"]:
                d += " Z"
            fill = it["fill"] or "none"
            stroke = (f' stroke="{it["stroke"]}" stroke-width="{it["lw"]}"'
                      if it["stroke"] else "")
            el.append(f'<path d="{d}" fill="{fill}"{stroke}{_dash(it["dash"])}/>')
        elif op == "marker":
            _marker(el, it)
        elif op == "image":
            if not embed_images:
                facts["unsupported"].append("image (embedding disabled)")
                continue
            with open(it["path"], "rb") as fh:
                raw = fh.read()
            ext = os.path.splitext(it["path"])[1].lower()
            mime = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg",
                    "webp": "image/webp", "tif": "image/tiff", "tiff": "image/tiff",
                    "bmp": "image/bmp"}.get(ext.lstrip("."), "image/png")
            b64 = base64.b64encode(raw).decode("ascii")
            el.append(f'<image x="{it["x"]:.3f}" y="{it["y"]:.3f}" width="{it["w"]:.3f}" '
                      f'height="{it["h"]:.3f}" xlink:href="data:{mime};base64,{b64}"/>')
            facts["embedded_images"] += 1
    el.append("</svg>")
    text = "\n".join(el) + "\n"
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    facts["fonts_referenced"] = sorted(facts["fonts_referenced"])
    facts["bytes"] = len(text.encode("utf-8"))
    return facts
