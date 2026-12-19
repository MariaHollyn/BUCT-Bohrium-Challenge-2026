"""Raster backend (Pillow): PNG/TIFF at a real dpi, with optional supersampling."""
from __future__ import annotations

import os

from ..textmetrics import discover_fonts


class RasterUnavailable(RuntimeError):
    pass


def render_raster(scene, path, *, dpi=300, fmt=None, supersample=None, font_paths=None):
    """Render to PNG/TIFF. Returns facts incl. pixel size and missing-glyph notes."""
    try:
        from PIL import Image, ImageDraw
    except ImportError as exc:  # pragma: no cover - depends on environment
        raise RasterUnavailable(
            "raster export needs Pillow; SVG/PDF output is unaffected") from exc

    fmt = (fmt or os.path.splitext(path)[1].lstrip(".")).lower()
    fmt = {"tiff": "tif"}.get(fmt, fmt)
    if fmt not in ("png", "tif"):
        raise ValueError(f"raster backend cannot write {fmt!r}")

    scale = dpi / 72.0
    if supersample is None:
        # supersampling is a quality nicety; skip it for big canvases so a
        # constrained machine does not run out of memory
        supersample = 1
    ss = max(1, int(supersample))
    W = int(round(scene.width_pt * scale * ss))
    H = int(round(scene.height_pt * scale * ss))
    try:
        img = Image.new("RGB", (W, H), scene.background)
        draw = ImageDraw.Draw(img)
        return _draw_items(scene, img, draw, W, H, scale, ss, dpi, fmt, path, font_paths)
    except MemoryError as exc:
        raise RasterUnavailable(
            f"not enough memory for a {fmt.upper()} at dpi={dpi}; "
            "lower --dpi or keep the vector formats") from exc
    except OSError:
        raise


def _draw_items(scene, img, draw, W, H, scale, ss, dpi, fmt, path, font_paths):
    from PIL import Image, ImageFont, ImageDraw

    fonts = discover_fonts()
    if font_paths:
        for key, val in font_paths.items():
            setattr(fonts, key, val)
    cache = {}
    facts = {"format": fmt, "dpi": dpi, "px": [W // ss, H // ss],
             "supersample": ss, "n_text": 0, "missing_glyphs": [],
             "font_files": fonts.as_dict()}

    def get_font(size_pt, bold, text):
        px = max(1, int(round(size_pt * scale * ss)))
        path = fonts.for_text(text, bold=bold)
        if path is None:
            return ImageFont.load_default()
        key = (path, px)
        if key not in cache:
            try:
                cache[key] = ImageFont.truetype(path, px)
            except OSError:
                cache[key] = ImageFont.load_default()
        return cache[key]

    for it in scene.items:
        op = it["op"]
        if op == "text":
            facts["n_text"] += 1
            if not fonts.covers(it["s"]):
                facts["missing_glyphs"].append(it["s"][:24])
            font = get_font(it["size"], it["weight"] == "bold", it["s"])
            x, y = it["x"] * scale * ss, it["y"] * scale * ss
            anchor = {"start": "l", "middle": "m", "end": "r"}[it["anchor"]]
            anchor += {"baseline": "s", "top": "a", "middle": "m", "bottom": "d"}[it["valign"]]
            if it["rotate"]:
                # rotate a small tile instead of a full-canvas layer
                bx,by,ex,ey=font.getbbox(it['s'],anchor='mm')
                tw,th=2*max(abs(bx),abs(ex))+8,2*max(abs(by),abs(ey))+8
                tile = Image.new("RGBA", (tw, th), (0, 0, 0, 0))
                ImageDraw.Draw(tile).text((tw / 2, th / 2), it["s"], font=font,
                                               fill=it["color"], anchor="mm")
                tile = tile.rotate(-it["rotate"], resample=Image.BICUBIC, expand=True)
                img.paste(tile, (int(x - tile.width / 2), int(y - tile.height / 2)), tile)
            else:
                draw.text((x, y), it["s"], font=font, fill=it["color"], anchor=anchor)
        elif op == "line":
            pts = [(x * scale * ss, y * scale * ss) for x, y in it["pts"]]
            w = max(1, int(round(it["width"] * scale * ss)))
            if it["dash"]:
                _dashed_polyline(draw, pts, it["dash"], w, it["color"], scale * ss)
            else:
                draw.line(pts, fill=it["color"], width=w, joint="curve")
        elif op == "rect":
            xy = [it["x"] * scale * ss, it["y"] * scale * ss,
                  (it["x"] + it["w"]) * scale * ss, (it["y"] + it["h"]) * scale * ss]
            width = max(1, int(round(it["lw"] * scale * ss))) if it["stroke"] else 0
            if it["fill"] or it["stroke"]:
                draw.rectangle(xy, fill=it["fill"], outline=it["stroke"], width=width)
        elif op == "poly":
            pts = [(x * scale * ss, y * scale * ss) for x, y in it["pts"]]
            if it["fill"]:
                draw.polygon(pts, fill=it["fill"])
            if it["stroke"]:
                w = max(1, int(round(it["lw"] * scale * ss)))
                seq = pts + ([pts[0]] if it["closed"] else [])
                draw.line(seq, fill=it["stroke"], width=w, joint="curve")
        elif op == "marker":
            _draw_marker(draw, it, scale * ss)
        elif op == "image":
            try:
                im = Image.open(it["path"]).convert("RGB")
            except OSError:
                continue
            w = max(1, int(round(it["w"] * scale * ss)))
            h = max(1, int(round(it["h"] * scale * ss)))
            im = im.resize((w, h), Image.LANCZOS)
            img.paste(im, (int(round(it["x"] * scale * ss)), int(round(it["y"] * scale * ss))))
            im.close()

    if ss > 1:
        img = img.resize((W // ss, H // ss), Image.LANCZOS)
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    save_kw = {"dpi": (dpi, dpi)}
    if fmt == "png":
        img.save(path, format="PNG", **save_kw)
    else:
        img.save(path, format="TIFF", compression="tiff_lzw", **save_kw)
    facts["bytes"] = os.path.getsize(path)
    return facts


def _dashed_polyline(draw, pts, dash, width, color, scale):
    pattern = [max(1.0, d * scale) for d in dash]
    idx, remaining, on = 0, pattern[0], True
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        dx, dy = x1 - x0, y1 - y0
        seg = (dx * dx + dy * dy) ** 0.5
        if seg == 0:
            continue
        ux, uy = dx / seg, dy / seg
        pos = 0.0
        while pos < seg:
            step = min(remaining, seg - pos)
            if on:
                draw.line([(x0 + ux * pos, y0 + uy * pos),
                           (x0 + ux * (pos + step), y0 + uy * (pos + step))],
                          fill=color, width=width)
            pos += step
            remaining -= step
            if remaining <= 1e-6:
                idx = (idx + 1) % len(pattern)
                remaining = pattern[idx]
                on = not on


def _draw_marker(draw, it, scale):
    x, y = it["x"] * scale, it["y"] * scale
    r = max(1.0, it["size"] / 2.0 * scale)
    fill, stroke = it["fill"], it["stroke"]
    if fill=='none':fill=None
    lw = max(1, int(round(it["lw"] * scale)))
    shape = it["shape"]
    if shape == "circle":
        draw.ellipse([x - r, y - r, x + r, y + r], fill=fill, outline=stroke, width=lw)
    elif shape == "square":
        draw.rectangle([x - r, y - r, x + r, y + r], fill=fill, outline=stroke, width=lw)
    elif shape == "triangle":
        draw.polygon([(x, y - r), (x - r, y + r), (x + r, y + r)], fill=fill, outline=stroke)
    elif shape == "diamond":
        draw.polygon([(x, y - r), (x + r, y), (x, y + r), (x - r, y)], fill=fill, outline=stroke)
    elif shape == "plus":
        draw.line([(x - r, y), (x + r, y)], fill=fill, width=lw)
        draw.line([(x, y - r), (x, y + r)], fill=fill, width=lw)
    elif shape == "x":
        draw.line([(x - r, y - r), (x + r, y + r)], fill=fill, width=lw)
        draw.line([(x - r, y + r), (x + r, y - r)], fill=fill, width=lw)
    else:
        draw.ellipse([x - r, y - r, x + r, y + r], fill=fill, outline=stroke, width=lw)
