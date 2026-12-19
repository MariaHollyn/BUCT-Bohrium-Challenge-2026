"""Write a Scene to disk in the requested formats and verify the files."""
from __future__ import annotations

import os
import xml.etree.ElementTree as ET

from .backends import render_pdf, render_raster, render_svg, PdfTextError, RasterUnavailable
from .backends.pdf import verify_pdf

MIN_FONT_PT = 6.0
MIN_LINEWIDTH_PT = 0.25


def _verify_svg(path, scene):
    facts = {"ok": False, "problems": []}
    try:
        tree = ET.parse(path)
        root = tree.getroot()
        facts["n_text_elements"] = sum(1 for el in root.iter() if el.tag.endswith("text"))
        facts["width_attr"] = root.get("width")
        facts["height_attr"] = root.get("height")
        facts["viewbox"] = root.get("viewBox")
        with open(path, encoding="utf-8") as fh:
            body = fh.read()
        # self-contained check: only namespace URIs and data: URIs may appear
        stripped = body.replace('xmlns="http://www.w3.org/2000/svg"', "")
        stripped = stripped.replace('xmlns:xlink="http://www.w3.org/1999/xlink"', "")
        stripped = stripped.replace("http://www.w3.org/1999/xlink", "")
        for marker in ("http://", "https://", 'href="file:'):
            if marker in stripped:
                facts["problems"].append(f"external reference {marker!r} (not self-contained)")
    except ET.ParseError as exc:
        facts["problems"].append(f"XML parse error: {exc}")
    facts["ok"] = not facts["problems"]
    return facts


def _verify_raster(path, dpi):
    facts = {"ok": False, "problems": []}
    try:
        from PIL import Image
    except ImportError:
        facts["problems"].append("Pillow not available to verify")
        return facts
    try:
        with Image.open(path) as im:
            facts["px"] = list(im.size)
            facts["mode"] = im.mode
            # TIFF stores dpi as rationals (Fraction), so force floats here
            facts["dpi_meta"] = [round(float(v), 2) for v in (im.info.get("dpi") or (0, 0))]
            if abs(facts["dpi_meta"][0] - dpi) > 1.5:
                facts["problems"].append(f"dpi metadata {facts['dpi_meta']} != requested {dpi}")
            facts["format"] = im.format
    except OSError as exc:
        facts["problems"].append(f"cannot reopen image: {exc}")
    facts["ok"] = not facts["problems"]
    return facts


def export_figure(scene, outdir, stem, formats, dpi=300, *, title=None,
                  style=None, want_backends=None):
    """Write every format that the environment supports; never fail silently.

    Returns a dict with per-format facts, failures with reasons and the
    quality checks that apply to the whole figure.
    """
    os.makedirs(outdir, exist_ok=True)
    out = {"stem": stem, "formats_requested": list(formats), "files": {},
           "failures": [], "checks": []}
    for fmt in formats:
        fmt = fmt.lower()
        ext = {"tiff": "tif"}.get(fmt, fmt)
        path = os.path.join(outdir, f"{stem}.{ext}")
        try:
            if fmt == "svg":
                facts = render_svg(scene, path)
                facts.update(_verify_svg(path, scene))
            elif fmt == "pdf":
                facts = render_pdf(scene, path, title=title)
                facts.update(verify_pdf(path))
            elif fmt in ("png", "tif", "tiff"):
                facts = render_raster(scene, path, dpi=dpi)
                facts.update(_verify_raster(path, dpi))
            else:
                raise ValueError(f"unsupported format {fmt!r}")
        except PdfTextError as exc:
            out["failures"].append({"format": fmt, "code": "pdf_non_latin_text",
                                    "reason": str(exc),
                                    "mitigation": "SVG keeps text editable and PNG renders CJK "
                                                  "with the system font; use one of those."})
            continue
        except RasterUnavailable as exc:
            out["failures"].append({"format": fmt, "code": "raster_unavailable",
                                    "reason": str(exc),
                                    "mitigation": "SVG/PDF output is unaffected."})
            continue
        except (OSError, ValueError) as exc:
            out["failures"].append({"format": fmt, "code": "export_failed", "reason": str(exc),
                                    "mitigation": "check that the output directory is writable "
                                                  "and the format name is correct"})
            continue
        facts["path"] = path
        facts["bytes"] = facts.get("bytes") or os.path.getsize(path)
        out["files"][fmt] = facts
    # ---------------------------------------------------------- figure checks
    texts = scene.text_items()
    min_font = min([t["size"] for t in texts] or [0])
    min_lw = min([it["width"] for it in scene.items if it["op"] == "line"] or [0])
    outside = []
    for t in texts:
        # rotated text (axis labels) occupies its height horizontally
        w = t["height"] if abs(t["rotate"]) >= 45 else t["width"]
        x0 = t["x"] - (w if t["anchor"] == "end" else w / 2 if t["anchor"] == "middle" else 0)
        if x0 < -0.5 or x0 + w > scene.width_pt + 0.5:
            outside.append(t["s"][:30])
    out["checks"].append({"id": "min_font_size", "status": "pass" if min_font >= MIN_FONT_PT else "warn",
                          "detail": f"smallest text {min_font:.1f}pt (journals usually require >= {MIN_FONT_PT}pt)"})
    out["checks"].append({"id": "min_line_width", "status": "pass" if min_lw >= MIN_LINEWIDTH_PT else "warn",
                          "detail": f"thinnest line {min_lw:.2f}pt"})
    out["checks"].append({"id": "text_inside_canvas", "status": "pass" if not outside else "warn",
                          "detail": "all text fits" if not outside else f"text may overflow: {outside[:3]}"})
    if any(fmt in ("png", "tif", "tiff") for fmt in out["files"]):
        out["checks"].append({"id": "raster_dpi", "status": "pass" if dpi >= 300 else "warn",
                              "detail": f"raster dpi = {dpi}"})
    if "pdf" not in out["files"] and "svg" not in out["files"] and formats:
        out["checks"].append({"id": "vector_output", "status": "warn",
                              "detail": "no vector format was written"})
    return out
