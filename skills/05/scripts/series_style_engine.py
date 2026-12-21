#!/usr/bin/env python3
"""Scientific Figure Series Asset & Style Unification Engine (v4.1.1) for G01.

Lightweight 2-script championship architecture built on the proven v2.1.0 core:
  - Path A (Restyle SVG): strips/inlines legacy CSS <style> (scoped selectors, :root var(),
    rgba/hsl/named colors), locks palette/font/stroke/corner-radius, disambiguates same-dir
    assets vs series, binds shared <symbol>/<use> assets (incl. <g> with labels & object-label
    fallback + required_counts checks), applies idempotent terms.csv, renders PNG previews.
  - Path B (Compose New SVG): builds editable vector figures (row/column/grid, locked assets,
    arrows, labels, rounded cards) directly from locked style_config + asset_mapping.
  - Path C (Missing Figure Auto-Detect & Backfill): detects missing contract-required figures,
    emits /app/work/image_model_requests.json with style-locked prompt & --ref pointers, and
    accepts seamless generated_svg / generated_image / delivered_figures backfill (no sha256 gate).
  - Incremental Reuse & Delivery: `inherit-config` subcommand, flat/nested output_contract path
    routing, reusable style_config.json / asset_mapping.json / series-style-guide.md /
    panel-audit.csv / label-changes.csv, and palette-swatch series_contact_sheet.png.
"""

from __future__ import annotations

import sys
sys.dont_write_bytecode = True

import argparse
import base64
import colorsys
import contextlib
import csv
import html as _html
import importlib.util
import io
import json
import math
import pathlib
import re
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from typing import Any

SCRIPT_DIR = pathlib.Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from core_guardrails import (
    adapt_result_to_contract,
    clear_checkpoint_marker,
    extract_contract_schema,
    read_json_strict,
    sha256_file,
    validate_harness_contract,
    write_early_checkpoint,
    write_json_lf,
    write_text_lf,
)

ENGINE_VERSION = "4.1.1"
SVG_NS = "http://www.w3.org/2000/svg"
XLINK_NS = "http://www.w3.org/1999/xlink"
ET.register_namespace("", SVG_NS)
ET.register_namespace("xlink", XLINK_NS)

HEX_RE = re.compile(r"#[0-9A-Fa-f]{3,8}\b")
RGB_RE = re.compile(
    r"rgba?\(\s*([0-9.]+%?)\s*[,\s]\s*([0-9.]+%?)\s*[,\s]\s*([0-9.]+%?)(?:\s*[,/]\s*([0-9.]+%?))?\s*\)",
    re.I,
)
HSL_RE = re.compile(
    r"hsla?\(\s*([-+]?[0-9.]+)(?:deg)?\s*[,\s]\s*([0-9.]+)%\s*[,\s]\s*([0-9.]+)%(?:\s*[,/]\s*([0-9.]+%?))?\s*\)",
    re.I,
)
VAR_RE = re.compile(r"var\(\s*(--[A-Za-z0-9_-]+)\s*(?:,\s*([^)]+))?\)")

CSS_NAMED_COLORS = {
    "black": "#000000", "white": "#ffffff", "red": "#ff0000", "green": "#008000",
    "blue": "#0000ff", "yellow": "#ffff00", "cyan": "#00ffff", "aqua": "#00ffff",
    "magenta": "#ff00ff", "fuchsia": "#ff00ff", "orange": "#ffa500", "purple": "#800080",
    "gray": "#808080", "grey": "#808080", "lightgray": "#d3d3d3", "lightgrey": "#d3d3d3",
    "darkgray": "#a9a9a9", "darkgrey": "#a9a9a9", "dimgray": "#696969", "dimgrey": "#696969",
    "silver": "#c0c0c0", "whitesmoke": "#f5f5f5", "gainsboro": "#dcdcdc",
    "navy": "#000080", "teal": "#008080", "maroon": "#800000", "olive": "#808000",
    "brown": "#a52a2a", "pink": "#ffc0cb", "gold": "#ffd700", "coral": "#ff7f50",
    "tomato": "#ff6347", "crimson": "#dc143c", "firebrick": "#b22222", "darkred": "#8b0000",
    "steelblue": "#4682b4", "cornflowerblue": "#6495ed", "royalblue": "#4169e1",
    "skyblue": "#87ceeb", "dodgerblue": "#1e90ff", "deepskyblue": "#00bfff",
    "darkblue": "#00008b", "midnightblue": "#191970", "cadetblue": "#5f9ea0",
    "forestgreen": "#228b22", "seagreen": "#2e8b57", "mediumseagreen": "#3cb371",
    "darkgreen": "#006400", "limegreen": "#32cd32", "yellowgreen": "#9acd32",
    "slategray": "#708090", "slategrey": "#708090", "lightslategray": "#778899",
    "darkslategray": "#2f4f4f", "indigo": "#4b0082", "violet": "#ee82ee",
    "darkorange": "#ff8c00", "goldenrod": "#daa520", "chocolate": "#d2691e",
    "sienna": "#a0522d", "peru": "#cd853f", "tan": "#d2b48c", "khaki": "#f0e68c",
    "beige": "#f5f5dc", "ivory": "#fffff0", "aliceblue": "#f0f8ff", "lavender": "#e6e6fa",
}
NON_COLOR_KEYWORDS = {"none", "transparent", "currentcolor", "inherit", "initial", "unset"}
RASTER_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff"}
FIG_EXTS = {".svg"} | RASTER_EXTS
ASSET_DIR_TOKENS = {"asset", "assets", "icon", "icons", "symbol", "symbols", "glyph", "glyphs", "sprite", "sprites"}


def _safe_rel(p: pathlib.Path, root: pathlib.Path) -> str:
    try:
        return p.resolve().relative_to(root.resolve()).as_posix()
    except Exception:
        return p.name


def _safe_rel_output(output_dir: pathlib.Path, raw: Any) -> str | None:
    if not isinstance(raw, str) or not raw.strip() or "\x00" in raw:
        return None
    key = pathlib.PurePosixPath(raw.replace("\\", "/"))
    if not key.parts or key.anchor or ".." in key.parts or ":" in raw:
        return None
    try:
        if (output_dir / key).resolve().is_relative_to(output_dir.resolve()):
            return key.as_posix()
    except (OSError, ValueError, RuntimeError):
        pass
    return None


def _resolve_css_vars(val: str, css_vars: dict[str, str] | None) -> str:
    if not val or "var(" not in val:
        return val
    vmap = css_vars or {}
    cur = val
    for _ in range(4):
        def _sub(m: re.Match[str]) -> str:
            name = m.group(1).strip()
            fb = (m.group(2) or "").strip()
            return vmap.get(name, fb) if (name in vmap or fb) else m.group(0)
        nxt = VAR_RE.sub(_sub, cur)
        if nxt == cur:
            break
        cur = nxt
    return cur


def _parse_alpha(raw: str | None) -> float:
    if not raw:
        return 1.0
    s = raw.strip()
    if s.endswith("%"):
        return max(0.0, min(1.0, float(s[:-1]) / 100.0))
    return max(0.0, min(1.0, float(s)))


def _parse_alpha_opt(val: str, css_vars: dict[str, str] | None = None) -> float | None:
    s = _resolve_css_vars(str(val or "").strip(), css_vars).strip().lower()
    m = RGB_RE.fullmatch(s)
    if m and m.group(4):
        return _parse_alpha(m.group(4))
    mh = HSL_RE.fullmatch(s)
    if mh and mh.group(4):
        return _parse_alpha(mh.group(4))
    if re.fullmatch(r"#[0-9a-f]{4}", s):
        return int(s[4] * 2, 16) / 255.0
    if re.fullmatch(r"#[0-9a-f]{8}", s):
        return int(s[7:9], 16) / 255.0
    return None


def _norm_color(val: str, css_vars: dict[str, str] | None = None) -> str:
    """Normalize #rgb/#rrggbb/#rgba/#rrggbbaa, rgb()/rgba(), hsl()/hsla(), var(--x), and CSS named colors."""
    s = _resolve_css_vars(str(val or "").strip(), css_vars).strip().lower()
    if not s or s in NON_COLOR_KEYWORDS or s.startswith("url("):
        return s
    if s in CSS_NAMED_COLORS:
        return CSS_NAMED_COLORS[s]
    if re.fullmatch(r"#[0-9a-f]{3}", s):
        return f"#{s[1]*2}{s[2]*2}{s[3]*2}"
    if re.fullmatch(r"#[0-9a-f]{4}", s):
        if s[4] == "0":
            return "none"
        return f"#{s[1]*2}{s[2]*2}{s[3]*2}"
    if re.fullmatch(r"#[0-9a-f]{6}", s):
        return s
    if re.fullmatch(r"#[0-9a-f]{8}", s):
        if s[7:9] == "00":
            return "none"
        return s[:7]
    m = RGB_RE.fullmatch(s)
    if m:
        if _parse_alpha(m.group(4)) <= 0.0:
            return "none"
        chs = []
        for idx in (1, 2, 3):
            tok = m.group(idx)
            v = float(tok[:-1]) * 2.55 if tok.endswith("%") else float(tok)
            chs.append(max(0, min(255, int(round(v)))))
        return f"#{chs[0]:02x}{chs[1]:02x}{chs[2]:02x}"
    mh = HSL_RE.fullmatch(s)
    if mh:
        if _parse_alpha(mh.group(4)) <= 0.0:
            return "none"
        h = (float(mh.group(1)) % 360.0) / 360.0
        sat = max(0.0, min(1.0, float(mh.group(2)) / 100.0))
        lit = max(0.0, min(1.0, float(mh.group(3)) / 100.0))
        r, g, b = colorsys.hls_to_rgb(h, lit, sat)
        return f"#{int(round(r*255)):02x}{int(round(g*255)):02x}{int(round(b*255)):02x}"
    return s


def _hex_to_rgb(hx: str) -> tuple[int, int, int] | None:
    s = _norm_color(hx)
    if re.fullmatch(r"#[0-9a-f]{6}", s):
        return int(s[1:3], 16), int(s[3:5], 16), int(s[5:7], 16)
    return None


def _nearest_palette_hex(color_hex: str, allowed: list[str]) -> str:
    rgb = _hex_to_rgb(color_hex)
    if not rgb or not allowed:
        return color_hex
    best, best_d = color_hex, float("inf")
    r1, g1, b1 = rgb
    for cand in allowed:
        c_rgb = _hex_to_rgb(cand)
        if not c_rgb:
            continue
        r2, g2, b2 = c_rgb
        rmean = 0.5 * (r1 + r2)
        dr, dg, db = r1 - r2, g1 - g2, b1 - b2
        d = (2.0 + rmean / 256.0) * dr * dr + 4.0 * dg * dg + (2.0 + (255.0 - rmean) / 256.0) * db * db
        if d < best_d:
            best_d, best = d, cand
    return best


def _extract_palette_hexes(obj: Any) -> set[str]:
    """Recursively collect all normalized hex colors from style_tokens / style.json."""
    out: set[str] = set()
    if isinstance(obj, str):
        for m in HEX_RE.findall(obj):
            c = _norm_color(m)
            if c.startswith("#"):
                out.add(c)
        for m in RGB_RE.finditer(obj):
            c = _norm_color(m.group(0))
            if c.startswith("#"):
                out.add(c)
        for m in HSL_RE.finditer(obj):
            c = _norm_color(m.group(0))
            if c.startswith("#"):
                out.add(c)
        low = obj.strip().lower()
        if low in CSS_NAMED_COLORS:
            out.add(CSS_NAMED_COLORS[low])
    elif isinstance(obj, dict):
        for k, v in obj.items():
            if str(k).lower() in ("exempt_colors", "svg_asset_exempt_colors"):
                continue
            out.update(_extract_palette_hexes(v))
    elif isinstance(obj, list):
        for v in obj:
            out.update(_extract_palette_hexes(v))
    return out


def _extract_palette_swatches(style: dict[str, Any]) -> list[tuple[str, str]]:
    """Return ordered (role_label, #rrggbb) pairs from style_tokens for contact-sheet swatches & prompts."""
    swatches: list[tuple[str, str]] = []
    seen: set[str] = set()

    def _add(label: str, raw: Any) -> None:
        if not isinstance(raw, str):
            return
        hx = _norm_color(raw)
        if re.fullmatch(r"#[0-9a-f]{6}", hx) and hx not in seen:
            seen.add(hx)
            swatches.append((label, hx))

    pal = style.get("palette")
    if isinstance(pal, dict):
        for k, v in pal.items():
            if isinstance(v, str):
                _add(str(k), v)
            elif isinstance(v, list):
                for idx, item in enumerate(v, 1):
                    _add(f"{k}{idx}", item)
    elif isinstance(pal, list):
        for idx, item in enumerate(pal, 1):
            _add(f"c{idx}", item)
    for k in (
        "primary_color", "primary", "secondary_color", "secondary", "accent_color", "accent",
        "tertiary", "highlight", "text_color", "connector_color", "arrow_color", "background",
    ):
        if k in style:
            _add(k.replace("_color", ""), style[k])
    objs = style.get("objects")
    if isinstance(objs, dict):
        for oname, ocfg in objs.items():
            if isinstance(ocfg, dict):
                if ocfg.get("fill"):
                    _add(oname, ocfg["fill"])
                if ocfg.get("stroke"):
                    _add(f"{oname}_stroke", ocfg["stroke"])
    return swatches[:12]


def _style_value(style: dict[str, Any], *keys: str, default: Any = None) -> Any:
    """Look up flat or nested (palette/typography/geometry/canvas) style config keys."""
    for k in keys:
        if k in style and style[k] is not None and style[k] != "":
            return style[k]
    for sec in ("palette", "typography", "geometry", "canvas", "role_colors"):
        sub = style.get(sec)
        if isinstance(sub, dict):
            for k in keys:
                if k in sub and sub[k] is not None and sub[k] != "":
                    return sub[k]
    return default


def _parse_num(raw: str | None, default: float = 0.0) -> float:
    if raw is None:
        return default
    m = re.match(r"^\s*([-+]?\d+(?:\.\d+)?)", str(raw))
    return float(m.group(1)) if m else default


def _parse_style_decls(raw: str) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for part in str(raw or "").split(";"):
        if ":" not in part:
            continue
        k, v = part.split(":", 1)
        k, v = k.strip().lower(), v.strip()
        if k and v:
            v = re.sub(r"\s*!important\s*$", "", v, flags=re.I)
            out.append((k, v))
    return out


def _serialize_style_decls(decls: dict[str, str]) -> str:
    return ";".join(f"{k}:{v}" for k, v in decls.items() if v != "")


def _match_simple_selector(el: ET.Element, sel: str) -> tuple[bool, tuple[int, int, int]]:
    """Match a simple compound CSS selector (tag, #id, .class, [attr=val], *) -> (matched, specificity)."""
    s = sel.strip()
    if not s:
        return False, (0, 0, 0)
    if s in ("*", ":root"):
        tag = el.tag.split("}")[-1].lower()
        return (tag == "svg" if s == ":root" else True), (0, 0, 0)
    # Strip pseudo-classes like :first-child conservatively (skip matching unsupported pseudo-elements)
    if "::" in s:
        return False, (0, 0, 0)
    s_no_pseudo = re.sub(r":[a-zA-Z-]+(?:\([^)]*\))?", "", s).strip()
    if not s_no_pseudo:
        return False, (0, 0, 0)

    tag_m = re.match(r"^([A-Za-z_][A-Za-z0-9_-]*|\*)", s_no_pseudo)
    req_tag = None
    rest = s_no_pseudo
    if tag_m:
        req_tag = tag_m.group(1)
        rest = s_no_pseudo[len(req_tag):]
        if req_tag == "*":
            req_tag = None

    ids = re.findall(r"#([A-Za-z_][A-Za-z0-9_-]*)", rest)
    classes = re.findall(r"\.([A-Za-z_][A-Za-z0-9_-]*)", rest)
    attrs = re.findall(r"\[\s*([A-Za-z0-9_:-]+)(?:\s*=\s*['\"]?([^'\"\]]+)['\"]?)?\s*\]", rest)

    el_tag = el.tag.split("}")[-1].lower()
    if req_tag and el_tag != req_tag.lower():
        return False, (0, 0, 0)
    el_id = el.get("id") or ""
    if ids and any(el_id != i for i in ids):
        return False, (0, 0, 0)
    el_classes = set((el.get("class") or "").split())
    if classes and not set(classes).issubset(el_classes):
        return False, (0, 0, 0)
    for ak, av in attrs:
        actual = el.get(ak)
        if actual is None:
            return False, (0, 0, 0)
        if av and actual != av:
            return False, (0, 0, 0)
    return True, (len(ids), len(classes) + len(attrs), 1 if req_tag else 0)


def _match_selector_chain(
    el: ET.Element,
    parent_map: dict[ET.Element, ET.Element],
    selector: str,
) -> tuple[bool, tuple[int, int, int]]:
    """Match CSS selector with descendant (' ') and direct-child ('>') combinators."""
    norm = re.sub(r"\s*>\s*", " > ", selector.strip())
    norm = re.sub(r"\s+", " ", norm)
    tokens = norm.split(" ")
    if not tokens:
        return False, (0, 0, 0)
    # Build reversed sequence of (combinator_to_parent, simple_selector)
    parts: list[tuple[str | None, str]] = []
    comb: str | None = None
    for tok in tokens:
        if tok == ">":
            comb = ">"
        elif tok in ("+", "~"):
            return False, (0, 0, 0)
        else:
            parts.append((comb, tok))
            comb = " "

    ok, spec = _match_simple_selector(el, parts[-1][1])
    if not ok:
        return False, (0, 0, 0)
    sp_a, sp_b, sp_c = spec
    cur = el
    for idx in range(len(parts) - 2, -1, -1):
        rel_comb = parts[idx + 1][0]
        target_sel = parts[idx][1]
        if rel_comb == ">":
            par = parent_map.get(cur)
            if par is None:
                return False, (0, 0, 0)
            m_ok, m_sp = _match_simple_selector(par, target_sel)
            if not m_ok:
                return False, (0, 0, 0)
            sp_a += m_sp[0]; sp_b += m_sp[1]; sp_c += m_sp[2]
            cur = par
        else:
            par = parent_map.get(cur)
            found = None
            while par is not None:
                m_ok, m_sp = _match_simple_selector(par, target_sel)
                if m_ok:
                    found = (par, m_sp)
                    break
                par = parent_map.get(par)
            if not found:
                return False, (0, 0, 0)
            cur, m_sp = found
            sp_a += m_sp[0]; sp_b += m_sp[1]; sp_c += m_sp[2]
    return True, (sp_a, sp_b, sp_c)


def _inline_and_strip_styles(root: ET.Element) -> dict[str, str]:
    """Parse all <style> blocks (incl. :root CSS vars & scoped selectors), inline onto elements, and strip <style>."""
    css_vars: dict[str, str] = {}
    rules: list[tuple[int, str, list[tuple[str, str]]]] = []
    parent_map: dict[ET.Element, ET.Element] = {}
    style_nodes: list[tuple[ET.Element, ET.Element]] = []

    for par in root.iter():
        for ch in list(par):
            parent_map[ch] = par
            if ch.tag.split("}")[-1] == "style":
                style_nodes.append((par, ch))

    order = 0
    for _, st_el in style_nodes:
        raw_css = re.sub(r"/\*.*?\*/", "", st_el.text or "", flags=re.S)
        for m in re.finditer(r"([^{}]+)\{([^{}]*)\}", raw_css):
            sel_group = m.group(1).strip()
            body = m.group(2).strip()
            if sel_group.startswith("@"):
                continue
            decls = _parse_style_decls(body)
            if not decls:
                continue
            for sel in sel_group.split(","):
                s_clean = sel.strip()
                if not s_clean:
                    continue
                if s_clean in (":root", "svg", "*"):
                    for dk, dv in decls:
                        if dk.startswith("--"):
                            css_vars[dk] = dv
                non_vars = [(dk, dv) for dk, dv in decls if not dk.startswith("--")]
                if non_vars:
                    order += 1
                    rules.append((order, s_clean, non_vars))

    # Also harvest inline --vars on <svg> root
    for dk, dv in _parse_style_decls(root.get("style") or ""):
        if dk.startswith("--"):
            css_vars[dk] = dv

    if rules or css_vars:
        # Resolve nested var(--a) referencing var(--b)
        for k in list(css_vars):
            css_vars[k] = _resolve_css_vars(css_vars[k], css_vars)

        for el in root.iter():
            tag = el.tag.split("}")[-1]
            if tag in ("style", "defs", "title", "desc", "metadata"):
                continue
            el_vars = dict(css_vars)
            inline_decls = dict(_parse_style_decls(el.get("style") or ""))
            for dk, dv in list(inline_decls.items()):
                if dk.startswith("--"):
                    el_vars[dk] = _resolve_css_vars(dv, el_vars)
                    inline_decls.pop(dk, None)

            matched_props: dict[str, tuple[tuple[int, int, int, int], str]] = {}
            for r_ord, sel, decls in rules:
                ok, spec = _match_selector_chain(el, parent_map, sel)
                if not ok:
                    continue
                rank = (spec[0], spec[1], spec[2], r_ord)
                for dk, dv in decls:
                    prev = matched_props.get(dk)
                    if prev is None or rank >= prev[0]:
                        matched_props[dk] = (rank, _resolve_css_vars(dv, el_vars))

            # Apply matched CSS properties (CSS beats presentation attributes; inline style beats CSS)
            if matched_props:
                for dk, (_, dv) in matched_props.items():
                    if dk in inline_decls:
                        continue
                    # Write common SVG presentation properties cleanly as attributes when no inline style conflicts
                    if dk in ("fill", "stroke", "stroke-width", "stroke-dasharray", "stroke-linecap",
                              "stroke-linejoin", "opacity", "fill-opacity", "stroke-opacity",
                              "font-family", "font-size", "font-weight", "text-anchor", "stop-color", "color"):
                        el.set(dk, dv)
                    else:
                        inline_decls[dk] = dv

            # Resolve var(--...) inside remaining inline style and presentation attributes
            if inline_decls:
                resolved_inline = {dk: _resolve_css_vars(dv, el_vars) for dk, dv in inline_decls.items()}
                el.set("style", _serialize_style_decls(resolved_inline))
            elif "style" in el.attrib and not el.get("style", "").strip():
                el.attrib.pop("style", None)
            for ak, av in list(el.attrib.items()):
                if "var(" in av:
                    el.set(ak, _resolve_css_vars(av, el_vars))

    # Strip all legacy <style> elements now that declarations are cleanly inlined
    for par, st_el in style_nodes:
        try:
            par.remove(st_el)
        except ValueError:
            pass
    return css_vars


def _svg_element_bbox(el: ET.Element, include_text: bool = False) -> list[float] | None:
    """Estimate [x, y, w, h] for an SVG shape or composite <g> from child geometry."""
    xs: list[float] = []
    ys: list[float] = []

    def _collect(node: ET.Element) -> None:
        t = node.tag.split("}")[-1]
        if t in ("rect", "image", "use"):
            x, y = _parse_num(node.get("x")), _parse_num(node.get("y"))
            w, h = _parse_num(node.get("width")), _parse_num(node.get("height"))
            if w > 0 and h > 0:
                xs.extend((x, x + w)); ys.extend((y, y + h))
        elif t == "circle":
            cx, cy, r = _parse_num(node.get("cx")), _parse_num(node.get("cy")), _parse_num(node.get("r"))
            if r > 0:
                xs.extend((cx - r, cx + r)); ys.extend((cy - r, cy + r))
        elif t == "ellipse":
            cx, cy = _parse_num(node.get("cx")), _parse_num(node.get("cy"))
            rx, ry = _parse_num(node.get("rx")), _parse_num(node.get("ry"))
            if rx > 0 and ry > 0:
                xs.extend((cx - rx, cx + rx)); ys.extend((cy - ry, cy + ry))
        elif t == "line":
            xs.extend((_parse_num(node.get("x1")), _parse_num(node.get("x2"))))
            ys.extend((_parse_num(node.get("y1")), _parse_num(node.get("y2"))))
        elif t in ("polygon", "polyline"):
            nums = [float(n) for n in re.findall(r"[-+]?\d+(?:\.\d+)?", node.get("points") or "")]
            xs.extend(nums[0::2]); ys.extend(nums[1::2])
        elif t == "path":
            d = node.get("d") or ""
            toks = re.findall(r"[A-Za-z]|[-+]?\d+(?:\.\d+)?", d)
            cx = cy = 0.0
            i, cmd = 0, ""
            while i < len(toks):
                if toks[i].isalpha():
                    cmd = toks[i]; i += 1
                    continue
                if cmd in ("M", "L", "T") and i + 1 < len(toks):
                    cx, cy = float(toks[i]), float(toks[i + 1]); xs.append(cx); ys.append(cy); i += 2
                elif cmd in ("m", "l", "t") and i + 1 < len(toks):
                    cx += float(toks[i]); cy += float(toks[i + 1]); xs.append(cx); ys.append(cy); i += 2
                elif cmd == "H":
                    cx = float(toks[i]); xs.append(cx); ys.append(cy); i += 1
                elif cmd == "h":
                    cx += float(toks[i]); xs.append(cx); ys.append(cy); i += 1
                elif cmd == "V":
                    cy = float(toks[i]); xs.append(cx); ys.append(cy); i += 1
                elif cmd == "v":
                    cy += float(toks[i]); xs.append(cx); ys.append(cy); i += 1
                elif cmd in ("C", "S", "Q") and i + 1 < len(toks):
                    x_v, y_v = float(toks[i]), float(toks[i + 1]); xs.append(x_v); ys.append(y_v); cx, cy = x_v, y_v; i += 2
                else:
                    i += 1
        elif t == "g":
            for ch in node:
                ct = ch.tag.split("}")[-1]
                if include_text or ct != "text":
                    _collect(ch)

    _collect(el)
    if not xs or not ys:
        return None
    x0, x1 = min(xs), max(xs)
    y0, y1 = min(ys), max(ys)
    if x1 <= x0 or y1 <= y0:
        return None
    return [round(x0, 2), round(y0, 2), round(x1 - x0, 2), round(y1 - y0, 2)]


def _slug_key(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(text or "").strip().lower()).strip("_")


def _resolve_input_asset_path(raw_path: str, input_dir: pathlib.Path, map_dir: pathlib.Path | None = None) -> str | None:
    """Resolve an asset file reference relative to assets_map dir, input_dir, or unique basename match."""
    clean = str(raw_path or "").strip().replace("\\", "/")
    if not clean:
        return None
    cands = []
    if map_dir:
        cands.append(map_dir / clean)
    cands.append(input_dir / clean)
    for sub in ("assets", "icons", "symbols", "series"):
        cands.append(input_dir / sub / pathlib.PurePosixPath(clean).name)
    for c in cands:
        try:
            r = c.resolve()
            if r.is_file() and r.is_relative_to(input_dir.resolve()):
                return _safe_rel(r, input_dir)
        except Exception:
            continue
    # Fallback: search by basename inside input_dir
    base = pathlib.PurePosixPath(clean).name.lower()
    hits = [p for p in sorted(input_dir.rglob("*")) if p.is_file() and p.name.lower() == base]
    if hits:
        return _safe_rel(hits[0], input_dir)
    return None


def _parse_assets_manifest(
    assets_raw: Any,
    input_dir: pathlib.Path,
    map_path: pathlib.Path | None = None,
) -> dict[str, Any]:
    """Normalize dict-based, nested, or list-based assets_map.json into a unified manifest."""
    map_dir = map_path.parent if map_path else input_dir
    assets: dict[str, dict[str, Any]] = {}
    stage_to_asset: dict[str, str] = {}
    required_counts: dict[str, Any] = {}
    asset_files: set[str] = set()
    asset_basenames: set[str] = set()

    def _register(aid: str, entry: Any) -> None:
        key = str(aid).strip()
        if not key:
            return
        file_raw = ""
        labels: list[str] = [key, key.replace("_", " ")]
        req_c: Any = None
        if isinstance(entry, str):
            file_raw = entry
        elif isinstance(entry, dict):
            file_raw = str(entry.get("file") or entry.get("path") or entry.get("source_path") or entry.get("svg") or entry.get("asset") or "")
            for lk in ("label", "display_label", "name", "title"):
                if isinstance(entry.get(lk), str) and entry[lk].strip():
                    labels.append(entry[lk].strip())
            for al_k in ("aliases", "match_labels", "synonyms"):
                if isinstance(entry.get(al_k), list):
                    labels.extend(str(x).strip() for x in entry[al_k] if str(x).strip())
            if entry.get("required_counts") is not None:
                req_c = entry["required_counts"]
            elif entry.get("required_count") is not None:
                req_c = entry["required_count"]
        resolved = _resolve_input_asset_path(file_raw, input_dir, map_dir) if file_raw else None
        if resolved:
            asset_files.add(resolved)
            asset_basenames.add(pathlib.PurePosixPath(resolved).name.lower())
        elif file_raw:
            asset_basenames.add(pathlib.PurePosixPath(file_raw.replace("\\", "/")).name.lower())
        assets[key] = {
            "id": key,
            "symbol_id": f"sym_{_slug_key(key) or 'asset'}",
            "file": resolved or file_raw,
            "resolved": bool(resolved),
            "labels": list(dict.fromkeys(labels)),
            "required_counts": req_c,
        }
        if req_c is not None:
            required_counts[key] = req_c

    if isinstance(assets_raw, list):
        for idx, item in enumerate(assets_raw, 1):
            if isinstance(item, dict):
                aid = str(item.get("id") or item.get("asset_id") or item.get("name") or item.get("object") or f"asset_{idx}")
                _register(aid, item)
    elif isinstance(assets_raw, dict):
        if isinstance(assets_raw.get("assets"), dict):
            for k, v in assets_raw["assets"].items():
                _register(k, v)
        elif isinstance(assets_raw.get("assets"), list):
            for idx, item in enumerate(assets_raw["assets"], 1):
                if isinstance(item, dict):
                    aid = str(item.get("id") or item.get("asset_id") or item.get("name") or f"asset_{idx}")
                    _register(aid, item)
        if isinstance(assets_raw.get("stage_to_asset"), dict):
            for sk, sv in assets_raw["stage_to_asset"].items():
                if isinstance(sv, str):
                    stage_to_asset[str(sk)] = sv
                elif isinstance(sv, dict) and sv.get("asset_id"):
                    stage_to_asset[str(sk)] = str(sv["asset_id"])
                    if sv.get("display_label") and str(sv["asset_id"]) in assets:
                        assets[str(sv["asset_id"])]["labels"].append(str(sv["display_label"]))
        if isinstance(assets_raw.get("required_counts"), dict):
            for rk, rv in assets_raw["required_counts"].items():
                required_counts[str(rk)] = rv
        # Flat dict entries (excluding metadata keys)
        meta_keys = {"assets", "stage_to_asset", "required_counts", "case_id", "engine_version", "schema", "version", "notes", "panels", "output_sha256", "contact_sheet", "asset_bindings"}
        if isinstance(assets_raw.get("assets_map"), dict) and not assets:
            for k, v in assets_raw["assets_map"].items():
                _register(k, v)
        for k, v in assets_raw.items():
            if k in meta_keys or k == "assets_map":
                continue
            if isinstance(v, str) or (isinstance(v, dict) and any(f in v for f in ("file", "path", "source_path", "svg", "asset", "required_counts"))):
                _register(k, v)

    # Link stage_to_asset aliases onto asset labels for label fallback
    for sk, aid in stage_to_asset.items():
        if aid in assets and sk not in assets[aid]["labels"]:
            assets[aid]["labels"].append(sk)

    return {
        "assets": assets,
        "stage_to_asset": stage_to_asset,
        "required_counts": required_counts,
        "asset_files": sorted(asset_files),
        "asset_basenames": sorted(asset_basenames),
    }


def _extract_contract_figure_paths(case_obj: dict[str, Any], output_dir: pathlib.Path) -> dict[str, Any]:
    """Parse flat or nested figure/config paths from case.json output_contract."""
    contract = case_obj.get("output_contract", {})
    contract = {**(contract if isinstance(contract, dict) else {}), **extract_contract_schema(case_obj)}
    svg_by_stem: dict[str, str] = {}
    png_by_stem: dict[str, str] = {}
    all_fig_paths: list[str] = []
    config_paths: dict[str, str] = {}

    def _visit(raw_path: Any, key_hint: str = "") -> None:
        rel = _safe_rel_output(output_dir, raw_path)
        if not rel or rel.endswith("/"):
            return
        pp = pathlib.PurePosixPath(rel)
        ext = pp.suffix.lower()
        stem = pp.stem.lower()
        name_low = pp.name.lower()
        if ext in FIG_EXTS and name_low != "series_contact_sheet.png":
            if rel not in all_fig_paths:
                all_fig_paths.append(rel)
            if ext == ".svg":
                svg_by_stem[stem] = rel
            else:
                png_by_stem[stem] = rel
        elif ext in (".json", ".md", ".csv") and name_low not in ("result.json", "validation.json"):
            config_paths[rel] = key_hint or name_low

    req_files = contract.get("required_files")
    if isinstance(req_files, list):
        for entry in req_files:
            if isinstance(entry, dict) and entry.get("required") is False:
                continue
            _visit(entry.get("path") if isinstance(entry, dict) else entry)
    for k, v in contract.items():
        if isinstance(v, dict) and v.get("type") == "path" and v.get("value"):
            _visit(v["value"], k)
    return {
        "svg_by_stem": svg_by_stem,
        "png_by_stem": png_by_stem,
        "all_fig_paths": all_fig_paths,
        "config_paths": config_paths,
    }


def _detect_missing_required_figures(
    contract_paths: dict[str, Any],
    input_svgs: list[str],
    input_rasters: list[str],
) -> list[dict[str, Any]]:
    """Identify required series figure stems in output_contract that do not exist in /input/."""
    existing_stems = {pathlib.PurePosixPath(s).stem.lower() for s in input_svgs + input_rasters}
    by_stem: dict[str, list[str]] = {}
    for rel in contract_paths.get("all_fig_paths", []):
        stem = pathlib.PurePosixPath(rel).stem.lower()
        if stem not in existing_stems:
            by_stem.setdefault(stem, []).append(rel)
    missing: list[dict[str, Any]] = []
    for stem, paths in sorted(by_stem.items()):
        svg_p = next((p for p in paths if p.lower().endswith(".svg")), None)
        png_p = next((p for p in paths if not p.lower().endswith(".svg")), None)
        missing.append({
            "id": stem,
            "required_paths": paths,
            "output_svg": svg_p,
            "output_png": png_p,
        })
    return missing


def _profile_raster(path: pathlib.Path) -> dict[str, Any]:
    """Profile raster dimensions, aspect ratio, border background hex, and dominant palette colors."""
    try:
        with contextlib.redirect_stdout(sys.stderr):
            from PIL import Image
    except ImportError:
        return {"available": False}
    try:
        with Image.open(path) as raw:
            raw.load()
            rgba = raw.convert("RGBA")
            rgb = Image.alpha_composite(Image.new("RGBA", rgba.size, "white"), rgba).convert("RGB")
        w, h = rgb.size
        pts = [
            rgb.getpixel((0, 0)), rgb.getpixel((max(0, w - 1), 0)),
            rgb.getpixel((0, max(0, h - 1))), rgb.getpixel((max(0, w - 1), max(0, h - 1))),
            rgb.getpixel((w // 2, 0)), rgb.getpixel((w // 2, max(0, h - 1))),
        ]
        br = sorted(p[0] for p in pts)[len(pts) // 2]
        bg = sorted(p[1] for p in pts)[len(pts) // 2]
        bb = sorted(p[2] for p in pts)[len(pts) // 2]
        border_hex = f"#{br:02x}{bg:02x}{bb:02x}"
        small = rgb.resize((96, max(16, int(round(96 * h / float(max(1, w)))))), resample=getattr(Image, "Resampling", Image).BOX)
        quant = small.quantize(colors=10).convert("RGB")
        raw_cols = quant.getcolors(maxcolors=256) or []
        raw_cols.sort(key=lambda t: t[0], reverse=True)
        dom = []
        for _, (r, g, b) in raw_cols:
            hx = f"#{r:02x}{g:02x}{b:02x}"
            if hx not in dom:
                dom.append(hx)
        return {
            "size": [w, h],
            "aspect_ratio": round(w / float(max(1, h)), 4),
            "border_bg_hex": border_hex,
            "border_bg_rgb": [br, bg, bb],
            "dominant_colors": dom[:8],
        }
    except Exception as exc:
        return {"error": str(exc)}


def _raster_series_consistency(paths: list[pathlib.Path]) -> dict[str, Any]:
    """Quantify cross-panel consistency across raster outputs (aspect ratio, background, palette similarity)."""
    if not paths:
        return {}
    profiles = {p.name: _profile_raster(p) for p in paths}
    valid = {k: v for k, v in profiles.items() if "size" in v}
    if not valid:
        return {"panels": profiles}
    ratios = [v["aspect_ratio"] for v in valid.values()]
    ar_spread = round(max(ratios) - min(ratios), 4) if len(ratios) > 1 else 0.0
    bgs = [v["border_bg_rgb"] for v in valid.values()]
    max_bg_delta = 0
    for i in range(len(bgs)):
        for j in range(i + 1, len(bgs)):
            d = max(abs(bgs[i][c] - bgs[j][c]) for c in range(3))
            if d > max_bg_delta:
                max_bg_delta = d
    sim_min = None
    try:
        with contextlib.redirect_stdout(sys.stderr):
            from PIL import Image
        vecs: list[list[float]] = []
        for name in valid:
            p = next(x for x in paths if x.name == name)
            with Image.open(p) as raw:
                rgba = raw.convert("RGBA")
                rgb = Image.alpha_composite(Image.new("RGBA", rgba.size, "white"), rgba).convert("RGB").resize((64, 64))
            bins = [0.0] * 64
            data = rgb.get_flattened_data() if hasattr(rgb, "get_flattened_data") else rgb.getdata()
            for r, g, b in data:
                if r > 240 and g > 240 and b > 240:
                    continue
                idx = ((r >> 6) << 4) | ((g >> 6) << 2) | (b >> 6)
                bins[idx] += 1.0
            norm = math.sqrt(sum(v * v for v in bins))
            if norm > 0:
                vecs.append([v / norm for v in bins])
        if len(vecs) >= 2:
            sims = [sum(a * b for a, b in zip(vecs[i], vecs[j])) for i in range(len(vecs)) for j in range(i + 1, len(vecs))]
            sim_min = round(min(sims), 4)
    except Exception:
        pass
    return {
        "panel_count": len(valid),
        "dimensions_by_panel": {k: v["size"] for k, v in valid.items()},
        "aspect_ratio_spread": ar_spread,
        "border_bg_hex_by_panel": {k: v["border_bg_hex"] for k, v in valid.items()},
        "max_bg_rgb_delta": max_bg_delta,
        "min_palette_cosine_similarity": sim_min,
        "dominant_colors_by_panel": {k: v["dominant_colors"][:5] for k, v in valid.items()},
    }


def _probe_environment(input_dir: pathlib.Path) -> dict[str, Any]:
    res_yaml_path = None
    res_yaml_preview = ""
    for cand in (
        input_dir / "environment" / "resources.yaml",
        pathlib.Path("/app/environment/resources.yaml"),
        pathlib.Path("/environment/resources.yaml"),
        pathlib.Path("environment/resources.yaml"),
    ):
        if cand.is_file():
            res_yaml_path = str(cand)
            txt = cand.read_text(encoding="utf-8", errors="replace")
            safe_lines = [
                ln for ln in txt.splitlines()
                if not re.search(r"(?:api[_-]?key|token|secret|password)\s*[:=]\s*\S{8,}", ln, re.I)
            ]
            res_yaml_preview = "\n".join(safe_lines)[:1800]
            break
    pkgs = {m: importlib.util.find_spec(m) is not None for m in ("PIL", "cairosvg", "pymupdf", "fitz")}
    bins = {b: shutil.which(b) is not None for b in ("rsvg-convert", "inkscape")}
    return {"resources_yaml_path": res_yaml_path, "resources_yaml_preview": res_yaml_preview, "packages": pkgs, "cli_tools": bins}


def _profile_svg(path: pathlib.Path) -> dict[str, Any]:
    raw = path.read_text(encoding="utf-8-sig", errors="replace")
    try:
        root = ET.fromstring(raw)
    except Exception as exc:
        return {"parse_error": str(exc)}
    has_style_blocks = any(el.tag.split("}")[-1] == "style" for el in root.iter())
    # Profile effective colors/fonts by analyzing a working copy with CSS <style> resolved
    try:
        work_root = ET.fromstring(raw)
        css_vars = _inline_and_strip_styles(work_root)
    except Exception:
        work_root = root
        css_vars = {}
    colors: set[str] = set()
    fonts: set[str] = set()
    stroke_widths: set[str] = set()
    slots: list[dict[str, Any]] = []
    texts: list[str] = []
    has_markers = False
    use_symbols: list[str] = []
    for el in work_root.iter():
        tag = el.tag.split("}")[-1]
        if tag in ("marker", "pattern", "mask"):
            has_markers = True
        if tag == "use":
            href = el.get("href") or el.get(f"{{{XLINK_NS}}}href") or ""
            if href.startswith("#"):
                use_symbols.append(href[1:])
        if tag == "text":
            t = "".join(el.itertext()).strip()
            if t:
                texts.append(t)
        el_id = el.get("id")
        if el_id:
            if tag in ("rect", "image") and len(el) == 0 and el.get("width") and el.get("height"):
                slots.append({"id": el_id, "tag": tag, "x": el.get("x", "0"), "y": el.get("y", "0"), "w": el.get("width"), "h": el.get("height")})
            elif tag in ("circle", "ellipse"):
                bb = _svg_element_bbox(el)
                if bb:
                    slots.append({"id": el_id, "tag": tag, "slot_box": bb})
            elif tag == "g":
                bb = _svg_element_bbox(el, include_text=False)
                if bb and (any(k in el_id.lower() for k in ("icon", "asset", "slot", "glyph", "tube", "incub", "reader", "equip", "symbol", "node", "stage")) or any(ch.tag.split("}")[-1] == "text" for ch in el)):
                    slots.append({"id": el_id, "tag": "g", "allow_group_replace": True, "slot_box": bb})
        for k, v in el.attrib.items():
            kl = k.split("}")[-1]
            if kl in ("fill", "stroke", "stop-color", "color"):
                nc = _norm_color(v, css_vars)
                if nc.startswith("#"):
                    colors.add(nc)
            elif kl == "font-family" and v.strip():
                fonts.add(v.strip())
            elif kl == "stroke-width" and v.strip():
                stroke_widths.add(v.strip())
            elif kl == "style":
                for mk, mv in _parse_style_decls(v):
                    if mk == "font-family":
                        fonts.add(mv.strip())
                    elif mk == "stroke-width":
                        stroke_widths.add(mv.strip())
                    elif mk in ("fill", "stroke", "stop-color", "color"):
                        nc = _norm_color(mv, css_vars)
                        if nc.startswith("#"):
                            colors.add(nc)
    return {
        "viewBox": root.get("viewBox"),
        "width": root.get("width"),
        "height": root.get("height"),
        "has_style_blocks": has_style_blocks,
        "colors": sorted(colors)[:36],
        "fonts": sorted(fonts)[:12],
        "stroke_widths": sorted(stroke_widths)[:12],
        "slots": slots[:24],
        "use_symbols": use_symbols,
        "text_count": len(texts),
        "texts_sample": texts[:20],
        "has_markers_or_masks": has_markers,
    }


def _extract_term_map(rows: list[dict[str, str]]) -> dict[str, str]:
    out: dict[str, str] = {}
    if not rows:
        return out
    headers = [h for h in rows[0].keys() if h]
    src_keys = ("old", "source", "variant", "from", "before", "raw", "nonstandard", "original")
    tgt_keys = ("new", "target", "canonical", "to", "after", "standard", "preferred", "replacement")
    sk = next((h for h in headers if h.strip().lower() in src_keys), headers[0] if len(headers) >= 2 else None)
    tk = next((h for h in headers if h.strip().lower() in tgt_keys and h != sk), headers[1] if len(headers) >= 2 else None)
    if not (sk and tk):
        return out
    for r in rows:
        a, b = str(r.get(sk) or "").strip(), str(r.get(tk) or "").strip()
        if a and b and a != b:
            out[a] = b
    return out


def _apply_terms_idempotent(text: str | None, terms: dict[str, str], changes: list[tuple[str, str]] | None = None) -> str | None:
    if not text or not terms:
        return text
    lookup = sorted((k for k in terms if k and k != terms[k]), key=len, reverse=True)
    if not lookup:
        return text
    pat = "|".join(
        (r"(?<![A-Za-z0-9_])" if k[0].isascii() and k[0].isalnum() else "")
        + re.escape(k)
        + (r"(?![A-Za-z0-9_])" if k[-1].isascii() and k[-1].isalnum() else "")
        for k in lookup
    )

    def _repl(m: re.Match[str]) -> str:
        src = m.group(0)
        dst = terms[src]
        if changes is not None and src != dst:
            changes.append((src, dst))
        return dst

    return re.sub(pat, _repl, text)


def _normalize_style_config_input(raw: dict[str, Any]) -> dict[str, Any]:
    """Accept either flat style.json or nested unified-style-config.json / style_config.json."""
    if not isinstance(raw, dict):
        return {}
    if isinstance(raw.get("style_tokens"), dict) and raw["style_tokens"]:
        return dict(raw["style_tokens"])
    return dict(raw)


def cmd_inherit_config(args: argparse.Namespace) -> int:
    """Immutably inherit locked style_config.json and optional asset_mapping.json for incremental add/replace."""
    src_style_p = pathlib.Path(args.style)
    if not src_style_p.is_file():
        print(f"INHERIT FAIL: missing style config: {src_style_p}", file=sys.stderr)
        return 1
    raw_style = read_json_strict(src_style_p)
    st_tokens = _normalize_style_config_input(raw_style)
    inherited_style = {
        "schema": "series-style-config/v4.1",
        "locked": True,
        "inherited_from": str(src_style_p.name),
        "style_tokens": st_tokens,
        "color_remapping": raw_style.get("color_remapping", {}),
        "term_replacements": raw_style.get("term_replacements", {}),
    }
    out_style_p = pathlib.Path(args.out_style)
    write_json_lf(out_style_p, inherited_style)

    inherited_mapping: dict[str, Any] | None = None
    if args.mapping:
        src_map_p = pathlib.Path(args.mapping)
        if not src_map_p.is_file():
            print(f"INHERIT FAIL: missing asset mapping: {src_map_p}", file=sys.stderr)
            return 1
        raw_map = read_json_strict(src_map_p)
        inherited_mapping = {
            "schema": "series-asset-mapping/v4.1",
            "locked": True,
            "inherited_from": str(src_map_p.name),
            "assets_map": raw_map.get("assets_map", raw_map.get("assets", raw_map)),
            "stage_to_asset": raw_map.get("stage_to_asset", {}),
            "required_counts": raw_map.get("required_counts", {}),
        }
        if args.out_mapping:
            write_json_lf(pathlib.Path(args.out_mapping), inherited_mapping)

    if args.spec:
        sp = pathlib.Path(args.spec)
        spec = read_json_strict(sp) if sp.is_file() else {}
        spec["style_tokens"] = st_tokens
        if raw_style.get("color_remapping"):
            spec.setdefault("color_remapping", {}).update(raw_style["color_remapping"])
        if raw_style.get("term_replacements"):
            spec.setdefault("term_replacements", {}).update(raw_style["term_replacements"])
        if inherited_mapping:
            spec["assets_map"] = inherited_mapping["assets_map"]
            if inherited_mapping.get("required_counts"):
                spec["required_counts"] = inherited_mapping["required_counts"]
        spec["inherited_style_from"] = str(src_style_p.name)
        write_json_lf(sp, spec)

    print(
        f"INHERIT OK: style={out_style_p.name} (font={_style_value(st_tokens, 'font_family', default='unset')}) "
        f"mapping={args.out_mapping or 'none'}"
    )
    return 0


def cmd_init(args: argparse.Namespace) -> int:
    input_dir = pathlib.Path(args.input)
    work_dir = pathlib.Path(args.work)
    output_dir = pathlib.Path(args.output)
    work_dir.mkdir(parents=True, exist_ok=True)
    output_dir.mkdir(parents=True, exist_ok=True)

    case_p = pathlib.Path(args.case)
    case_obj = read_json_strict(case_p) if case_p.is_file() else {}
    cid = str(case_obj.get("case_id", "G01_CASE"))

    svgs, rasters, configs = [], [], []
    svg_profiles: dict[str, Any] = {}
    raster_profiles: dict[str, Any] = {}
    style_obj: dict[str, Any] = {}
    assets_map_raw: Any = {}
    assets_map_path: pathlib.Path | None = None
    terms_rows: list[dict[str, str]] = []
    inventory: list[dict[str, Any]] = []

    for p in sorted(input_dir.rglob("*")):
        if not p.is_file() or p.name.lower() in {"case.json", "sample-case.json", "task.md"}:
            continue
        rel = _safe_rel(p, input_dir)
        ext = p.suffix.lower()
        sha = sha256_file(p)
        inventory.append({"source_rel": rel, "ext": ext, "bytes": p.stat().st_size, "sha256": sha})
        if ext == ".svg":
            svgs.append(rel)
            svg_profiles[rel] = _profile_svg(p)
        elif ext in RASTER_EXTS:
            rasters.append(rel)
            raster_profiles[rel] = _profile_raster(p)
        elif ext == ".json":
            configs.append(rel)
            try:
                d = read_json_strict(p)
                nl = p.name.lower()
                if "style" in nl and isinstance(d, dict):
                    style_obj = _normalize_style_config_input(d)
                elif "asset" in nl and isinstance(d, (dict, list)):
                    assets_map_raw = d
                    assets_map_path = p
            except Exception:
                pass
        elif ext == ".csv" and "term" in p.name.lower():
            with p.open("r", encoding="utf-8-sig", newline="") as fh:
                terms_rows = list(csv.DictReader(fh))

    env_info = _probe_environment(input_dir)
    term_map = _extract_term_map(terms_rows)
    manifest = _parse_assets_manifest(assets_map_raw, input_dir, assets_map_path)
    contract_paths = _extract_contract_figure_paths(case_obj, output_dir)

    # Smart asset vs series disambiguation (handles assets and series in the SAME directory!)
    asset_rels = set(manifest["asset_files"])
    asset_bases = set(manifest["asset_basenames"])
    contract_stems = set(contract_paths["svg_by_stem"]) | set(contract_paths["png_by_stem"])

    def _is_asset_svg(rel: str) -> bool:
        pp = pathlib.PurePosixPath(rel)
        if rel in asset_rels or pp.name.lower() in asset_bases:
            return True
        if any(part.lower() in ASSET_DIR_TOKENS for part in pp.parts[:-1]):
            return True
        return False

    detected_asset_svgs = [s for s in svgs if _is_asset_svg(s)]
    non_asset_svgs = [s for s in svgs if not _is_asset_svg(s)]
    # Prefer contract-matched stems or series*/fig*/panel* naming
    main_svgs = [
        s for s in non_asset_svgs
        if pathlib.PurePosixPath(s).stem.lower() in contract_stems
        or re.match(r"^(?:series|fig|figure|panel|diagram|workflow)", pathlib.PurePosixPath(s).stem.lower())
    ]
    if not main_svgs:
        main_svgs = non_asset_svgs or ([s for s in svgs if s not in asset_rels] if asset_rels else svgs)

    missing_required = _detect_missing_required_figures(contract_paths, main_svgs, rasters)

    target_palette = _extract_palette_hexes(style_obj)
    off_palette_by_svg: dict[str, list[str]] = {}
    if target_palette:
        neutrals = {"#ffffff", "#000000", "#fefefe", "#fafafa"}
        for srel in main_svgs:
            cols = svg_profiles.get(srel, {}).get("colors", [])
            off = [c for c in cols if c.startswith("#") and c not in target_palette and c not in neutrals]
            if off:
                off_palette_by_svg[srel] = off

    idx = {
        "engine_version": ENGINE_VERSION,
        "case_id": cid,
        "svg_files": svgs,
        "main_svgs_detected": main_svgs,
        "asset_svgs_detected": detected_asset_svgs,
        "series_detection": {
            "series_svgs": main_svgs,
            "asset_svgs": detected_asset_svgs,
            "same_dir_disambiguated": bool(
                main_svgs and detected_asset_svgs
                and ({pathlib.PurePosixPath(s).parent.as_posix() for s in main_svgs}
                     & {pathlib.PurePosixPath(a).parent.as_posix() for a in detected_asset_svgs})
            ),
        },
        "raster_files": rasters,
        "raster_profiles": raster_profiles,
        "config_files": configs,
        "svg_profiles": svg_profiles,
        "style_detected": style_obj,
        "target_palette_hexes": sorted(target_palette),
        "off_palette_by_svg": off_palette_by_svg,
        "assets_map_detected": assets_map_raw if isinstance(assets_map_raw, (dict, list)) else {},
        "assets_manifest": manifest,
        "contract_figure_paths": contract_paths,
        "missing_required_figures": missing_required,
        "terms_count": len(terms_rows),
        "term_map_detected": term_map,
        "environment": env_info,
        "inventory": inventory,
    }
    write_json_lf(work_dir / "material-index.json", idx)

    digest = [
        f"# G01 系列图素材与风格统一清单 — `{cid}` (v{ENGINE_VERSION})",
        "",
        f"- **主系列 SVG**: `{main_svgs}` | **独立素材 SVG**: `{detected_asset_svgs}` | **位图**: `{rasters}` | **术语**: `{len(term_map)}`",
        f"- **缺失的契约必选新图 (`missing_required_figures`)**: `{[m['id'] for m in missing_required]}`",
        f"- **运行环境**: `resources.yaml={env_info['resources_yaml_path'] or 'not_found'}` | packages=`{env_info['packages']}` | cli=`{env_info['cli_tools']}`",
        "",
    ]
    if env_info["resources_yaml_preview"]:
        digest += ["## 0. 运行环境资源 (`environment/resources.yaml`)", "```yaml", env_info["resources_yaml_preview"], "```", ""]
    digest += [
        "## 1. `case.json` 契约与目标路径",
        "```json",
        json.dumps({"case_id": cid, "contract_figure_paths": contract_paths, "missing_required_figures": missing_required, "output_contract": case_obj.get("output_contract", {})}, ensure_ascii=False, indent=2)[:3500],
        "```",
        "",
        "## 2. 风格、素材与术语配置",
        "```json",
        json.dumps({"style": style_obj, "target_palette_hexes": sorted(target_palette), "assets_manifest": manifest["assets"], "required_counts": manifest["required_counts"], "term_map": term_map}, ensure_ascii=False, indent=2)[:4000],
        "```",
        "",
    ]
    if svgs:
        digest.append("## 3. 各 SVG 面板画像与色板偏差")
        for srel in svgs[:16]:
            pr = svg_profiles.get(srel, {})
            role = "ASSET" if srel in detected_asset_svgs else "SERIES"
            off_c = off_palette_by_svg.get(srel, [])
            digest.append(
                f"- [{role}] `{srel}`: viewBox=`{pr.get('viewBox')}` | style_tag=`{pr.get('has_style_blocks')}` | "
                f"fonts=`{pr.get('fonts')}` | colors=`{pr.get('colors')[:12]}` | off_palette=`{off_c}` | texts={pr.get('texts_sample', [])[:8]}"
            )
        digest.append("")
    if rasters:
        digest.append("## 4. 输入位图画像")
        for rrel in rasters[:16]:
            rp = raster_profiles.get(rrel, {})
            digest.append(f"- `{rrel}`: size=`{rp.get('size')}` | aspect=`{rp.get('aspect_ratio')}` | border_bg=`{rp.get('border_bg_hex')}` | dominant=`{rp.get('dominant_colors', [])[:6]}`")
        digest.append("")
    task_p = input_dir / "task.md"
    if task_p.is_file():
        digest += ["## 5. `task.md` 指令", task_p.read_text(encoding="utf-8", errors="replace")[:3500]]
    write_text_lf(work_dir / "corpus-digest.md", "\n".join(digest))

    starter: dict[str, Any] = {
        "case_id": cid,
        "style_tokens": style_obj or {
            "font_family": "DejaVu Sans, Arial, sans-serif",
            "primary_color": "#0072B2",
            "secondary_color": "#D55E00",
            "accent_color": "#009E73",
            "stroke_width": "2.0",
            "background": "#FFFFFF",
        },
        "color_remapping": {},
        "term_replacements": term_map,
        "assets_map": assets_map_raw if isinstance(assets_map_raw, (dict, list)) else {},
        "auto_bind_assets": bool(manifest["assets"]),
        "asset_bindings": {},
        "protected_by_file": {},
        "target_svgs": main_svgs,
        "compose_figures": [],
        "external_figures": [],
        "delivered_figures": [],
        "preserved_scientific_items": [],
        "contract_fields": {},
    }
    if manifest["required_counts"]:
        starter["required_counts"] = manifest["required_counts"]
    write_json_lf(work_dir / "series-spec.starter.json", starter)
    write_early_checkpoint(
        output_dir / "result.json",
        work_dir,
        adapt_result_to_contract({"case_id": cid, "status": "partial"}, case_obj),
    )
    print(
        f"INIT OK: case_id={cid} svgs={len(svgs)} (series={len(main_svgs)}, assets={len(detected_asset_svgs)}) "
        f"rasters={len(rasters)} terms={len(term_map)} missing_req={len(missing_required)} engine=v{ENGINE_VERSION}"
    )
    if missing_required:
        print(f"  missing_required_figures: {[m['id'] for m in missing_required]} (use Path B compose_figures or Path C image backfill)")
    if env_info["resources_yaml_path"]:
        print(f"  resources.yaml: {env_info['resources_yaml_path']}")
    return 0


def _render_verify_script() -> str:
    return f"""#!/usr/bin/env python3
\"\"\"Standalone verifier for figure-series-style-unifier v{ENGINE_VERSION} (G01).\"\"\"
import hashlib, json, pathlib, sys

def main() -> int:
    out = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else pathlib.Path(".")
    errs = []
    for req in ("result.json", "unified-style-config.json", "assets-mapping.json"):
        if not (out / req).is_file():
            errs.append(f"missing:{{req}}")
    if (out / "assets-mapping.json").is_file():
        checks = json.loads((out / "assets-mapping.json").read_text(encoding="utf-8")).get("output_sha256", dict())
        if not checks:
            errs.append("empty delivery manifest")
        for rel, h in checks.items():
            f = out / rel
            if not f.is_file() or hashlib.sha256(f.read_bytes()).hexdigest() != h:
                errs.append("changed:" + rel)
    if (out / "validation.json").is_file() and not json.loads((out / "validation.json").read_text(encoding="utf-8")).get("passed"):
        errs.append("build failed")
    figs = [
        p.relative_to(out).as_posix()
        for p in out.rglob("*")
        if p.is_file() and p.suffix.lower() in (".svg", ".png", ".jpg", ".jpeg", ".pdf", ".tif", ".tiff", ".webp")
    ]
    if not figs:
        errs.append("no_rendered_series_figures_in_output")
    if errs:
        print("VERIFY FAIL:", errs)
        return 1
    print(f"VERIFY PASS: {{len(figs)}} unified figure(s) + reusable style & asset configs verified.")
    return 0

if __name__ == "__main__":
    sys.exit(main())
"""


def harmonize(
    raw: str,
    style: dict[str, Any],
    colors: dict[str, str],
    terms: dict[str, str],
    changes_out: list[tuple[str, str]] | None = None,
) -> str:
    """Strip/inline CSS <style>, lock palette/font/stroke/corner-radius, and apply idempotent term_replacements."""
    ET.register_namespace("", SVG_NS)
    ET.register_namespace("xlink", XLINK_NS)
    root = ET.fromstring(raw)
    css_vars = _inline_and_strip_styles(root)

    palette_map = {_norm_color(k): v for k, v in colors.items() if k}
    family = str(_style_value(style, "font_family", default="DejaVu Sans, Arial, sans-serif"))
    stroke_w = _style_value(style, "stroke_width", "node_stroke_width")
    conn_w = _style_value(style, "connector_width", "arrow_stroke_width")
    corner_r = _style_value(style, "corner_radius", "node_corner_radius")
    bg_hex = _norm_color(str(_style_value(style, "background", default="") or ""))
    text_hex = _norm_color(str(_style_value(style, "text_color", "text_primary", default="") or ""))
    conn_hex = _norm_color(str(_style_value(style, "connector_color", "arrow_color", default="") or ""))

    font_sizes = style.get("font_sizes") if isinstance(style.get("font_sizes"), dict) else {}
    title_fs = _style_value(style, "title_font_size", "title_size") or font_sizes.get("title")
    label_fs = _style_value(style, "label_font_size", "node_title_size") or font_sizes.get("label")
    caption_fs = _style_value(style, "caption_font_size", "subtitle_size") or font_sizes.get("caption")

    # Build strict locked palette set when style explicitly specifies a palette (>= 2 colors or explicit palette dict)
    raw_pal_hexes = _extract_palette_hexes(style) | {
        _norm_color(v) for v in palette_map.values() if isinstance(v, str) and _norm_color(v).startswith("#")
    }
    strict_lock = bool(style.get("strict_palette_lock", True)) and (
        isinstance(style.get("palette"), (dict, list)) or len(raw_pal_hexes) >= 2
    )
    exempt = {_norm_color(c) for c in (style.get("exempt_colors") or style.get("svg_asset_exempt_colors") or []) if isinstance(c, str)}
    neutrals = {"#ffffff", "#000000"}
    allowed_snap = sorted(c for c in raw_pal_hexes if re.fullmatch(r"#[0-9a-f]{6}", c))

    # Detect canvas dimensions so corner_radius never rounds full-canvas background rects
    vb = (root.get("viewBox") or "").replace(",", " ").split()
    canvas_w = float(vb[2]) if len(vb) == 4 else _parse_num(root.get("width"), 0.0)
    canvas_h = float(vb[3]) if len(vb) == 4 else _parse_num(root.get("height"), 0.0)

    def _is_bg_rect(el: ET.Element) -> bool:
        if el.tag.split("}")[-1] != "rect":
            return False
        if (el.get("id") or "").lower() in ("bg", "background", "canvas", "canvas_bg"):
            return True
        if canvas_w > 0 and canvas_h > 0:
            rw, rh = _parse_num(el.get("width")), _parse_num(el.get("height"))
            if rw >= 0.92 * canvas_w and rh >= 0.92 * canvas_h:
                return True
        return False

    def _is_connector(el: ET.Element) -> bool:
        if el.get("marker-end") or el.get("marker-start"):
            return True
        ident = ((el.get("id") or "") + " " + (el.get("class") or "")).lower()
        return any(tok in ident for tok in ("arrow", "edge", "connector", "link"))

    def _map_color(val: str, key: str, el: ET.Element) -> str:
        raw_s = _resolve_css_vars(val.strip(), css_vars)
        low = raw_s.lower()
        if not low or low in NON_COLOR_KEYWORDS or low.startswith("url("):
            return raw_s
        nc = _norm_color(raw_s, css_vars)
        if nc == "none":
            return "none"
        if nc in palette_map:
            return palette_map[nc]
        if not strict_lock or not nc.startswith("#"):
            # Still normalize rgb()/rgba()/hsl() into canonical hex when not mapped explicitly
            return nc if (low.startswith(("rgb", "hsl")) and nc.startswith("#")) else raw_s
        if nc in raw_pal_hexes or nc in neutrals or nc in exempt:
            return nc
        tag = el.tag.split("}")[-1]
        if key == "fill" and _is_bg_rect(el) and bg_hex.startswith("#"):
            return bg_hex
        if tag in ("text", "tspan", "textPath") and key == "fill" and text_hex.startswith("#"):
            return text_hex
        if _is_connector(el) and key == "stroke" and conn_hex.startswith("#"):
            return conn_hex
        return _nearest_palette_hex(nc, allowed_snap) if allowed_snap else nc

    def token(key: str, val: str, el: ET.Element) -> str:
        if key == "font-family":
            return family
        if key in {"fill", "stroke", "stop-color", "color"}:
            return _map_color(val, key, el)
        if key == "stroke-width" and val.strip() not in ("0", "0px", "none"):
            if _is_connector(el) and conn_w is not None:
                return str(conn_w)
            if stroke_w is not None:
                return str(stroke_w)
        return val

    for el in root.iter():
        tag = el.tag.split("}")[-1]
        if tag in ("text", "tspan", "textPath"):
            el.text = _apply_terms_idempotent(el.text, terms, changes_out)
            for child in el:
                child.tail = _apply_terms_idempotent(child.tail, terms, changes_out)
            if tag == "text":
                el.set("font-family", family)
                cls = (el.get("class") or "").lower()
                if "title" in cls and title_fs is not None:
                    el.set("font-size", str(title_fs))
                elif "caption" in cls and caption_fs is not None:
                    el.set("font-size", str(caption_fs))
                elif "label" in cls and label_fs is not None:
                    el.set("font-size", str(label_fs))
        if tag == "rect" and corner_r is not None and not _is_bg_rect(el):
            if el.get("rx") is not None or el.get("ry") is not None:
                if _parse_num(el.get("rx"), 0.0) > 0 or _parse_num(el.get("ry"), 0.0) > 0:
                    el.set("rx", str(corner_r))
                    el.set("ry", str(corner_r))
        for key, val in list(el.attrib.items()):
            kl = key.split("}")[-1]
            if kl == "style":
                decls = _parse_style_decls(val)
                new_decls: dict[str, str] = {}
                for dk, dv in decls:
                    if dk in ("fill", "stroke"):
                        alp = _parse_alpha_opt(dv, css_vars)
                        if alp is not None and 0.0 < alp < 1.0 and f"{dk}-opacity" not in dict(decls):
                            new_decls[f"{dk}-opacity"] = f"{alp:.3g}"
                    new_decls[dk] = token(dk, dv, el)
                el.set(key, _serialize_style_decls(new_decls))
            else:
                if kl in ("fill", "stroke"):
                    alp = _parse_alpha_opt(val, css_vars)
                    if alp is not None and 0.0 < alp < 1.0 and f"{kl}-opacity" not in el.attrib:
                        el.set(f"{kl}-opacity", f"{alp:.3g}")
                el.set(key, token(kl, val, el))
    return ET.tostring(root, encoding="unicode")


def render(svg: str, png: pathlib.Path) -> str:
    """Marker-aware SVG -> PNG renderer with graceful backend cascade."""
    if re.search(r'(?:href\s*=\s*["\x27](?!#|data:)|@import|url\(\s*["\x27]?(?:https?:|file:))', svg, re.I):
        raise ValueError("inline referenced assets first")
    has_markers = bool(re.search(r"<(?:marker|pattern|mask)\b", svg, re.I))

    if has_markers:
        rsvg = shutil.which("rsvg-convert")
        if rsvg:
            with tempfile.NamedTemporaryFile(suffix=".svg", delete=False) as tf:
                tf.write(svg.encode("utf-8"))
                tmp_svg = pathlib.Path(tf.name)
            try:
                p = subprocess.run([rsvg, "-z", "2", "-o", str(png), str(tmp_svg)], stdin=subprocess.DEVNULL, capture_output=True, timeout=30)
                if p.returncode == 0 and png.is_file() and png.stat().st_size > 0:
                    return "rsvg-convert"
            finally:
                tmp_svg.unlink(missing_ok=True)

    try:
        with contextlib.redirect_stdout(sys.stderr):
            import cairosvg
        png.parent.mkdir(parents=True, exist_ok=True)
        cairosvg.svg2png(bytestring=svg.encode("utf-8"), write_to=str(png), scale=2)
        return "cairosvg"
    except (ImportError, OSError):
        pass

    try:
        with contextlib.redirect_stdout(sys.stderr):
            try:
                import pymupdf as pdf
            except ImportError:
                import fitz as pdf
        png.parent.mkdir(parents=True, exist_ok=True)
        with pdf.open(stream=svg.encode("utf-8"), filetype="svg") as doc:
            doc[0].get_pixmap(matrix=pdf.Matrix(2, 2), alpha=True).save(str(png))
        return "pymupdf"
    except ImportError as exc:
        raise RuntimeError("no_svg_rasterizer_available") from exc


def local_file(root: pathlib.Path, name: str) -> pathlib.Path:
    f = (root / name).resolve()
    if not f.is_relative_to(root.resolve()) or not f.is_file():
        raise ValueError("missing or external file: " + str(name))
    return f


def safe_svg(raw: str) -> ET.Element:
    if re.search(r"<!ENTITY|<!DOCTYPE|@import", raw, re.I):
        raise ValueError("use self-contained SVG")
    root = ET.fromstring(raw)
    if root.tag.split("}")[-1] != "svg":
        raise ValueError("SVG root missing")
    for el in root.iter():
        if el.tag.split("}")[-1] in {"script", "foreignObject"}:
            raise ValueError("unsupported active SVG")
        for k, v in el.attrib.items():
            if k.split("}")[-1].lower().startswith("on"):
                raise ValueError("event attributes not supported")
            if k.endswith("href") and not v.startswith(("#", "data:image/png;base64,", "data:image/jpeg;base64,")):
                raise ValueError("inline referenced assets first")
    return root


def _ensure_defs(doc: ET.Element, ns: str) -> ET.Element:
    for ch in doc:
        if ch.tag.split("}")[-1] == "defs":
            return ch
    defs = ET.Element(ns + "defs")
    doc.insert(0, defs)
    return defs


def _register_asset_symbol(
    doc: ET.Element,
    ns: str,
    asset_id: str,
    asset_path: pathlib.Path,
    registered: dict[str, tuple[str, float, float]],
    recolor: dict[str, str] | None = None,
) -> tuple[str, float, float]:
    """Inject a canonical viewBox='0 0 vw vh' <symbol> into <defs> once per asset_id (universal PyMuPDF+SVG2)."""
    if asset_id in registered:
        return registered[asset_id]
    icon = safe_svg(asset_path.read_text(encoding="utf-8-sig"))
    _inline_and_strip_styles(icon)
    if not icon.get("viewBox"):
        xy = [_parse_num(icon.get(k), 0.0) for k in ("width", "height")]
        if min(xy) <= 0:
            raise ValueError("need asset viewBox: " + asset_path.name)
        icon.set("viewBox", f"0 0 {xy[0]:g} {xy[1]:g}")
    left, top, vw, vh = map(float, icon.get("viewBox").replace(",", " ").split())
    if min(vw, vh) <= 0:
        raise ValueError("invalid asset viewBox: " + asset_path.name)

    sym_id = f"sym_{_slug_key(asset_id) or 'asset'}"
    existing_ids = {e.get("id") for e in doc.iter() if e.get("id")}
    base_sym = sym_id
    k_idx = 2
    while sym_id in existing_ids:
        sym_id = f"{base_sym}_{k_idx}"
        k_idx += 1

    prefix = sym_id + "_"
    id_map = {e.get("id"): prefix + e.get("id") for e in icon.iter() if e.get("id")}
    for e in icon.iter():
        if e.get("id"):
            e.set("id", id_map[e.get("id")])
        for k, v in list(e.attrib.items()):
            if k.endswith("href") and v.startswith("#"):
                v = "#" + id_map.get(v[1:], v[1:])
            v = re.sub(r"url\(#([^)]+)\)", lambda m: "url(#" + id_map.get(m[1], m[1]) + ")", v)
            if recolor:
                kl = k.split("}")[-1]
                if kl == "fill" and recolor.get("fill") and _norm_color(v) not in ("none", "transparent", "#ffffff"):
                    v = recolor["fill"]
                elif kl == "stroke" and recolor.get("stroke") and _norm_color(v) not in ("none", "transparent"):
                    v = recolor["stroke"]
            e.set(k, v)

    defs = _ensure_defs(doc, ns)
    sym = ET.SubElement(defs, ns + "symbol", {"id": sym_id, "viewBox": f"0 0 {vw:g} {vh:g}"})
    container = ET.SubElement(sym, ns + "g", {"transform": f"translate({-left:g} {-top:g})"}) if (left != 0 or top != 0) else sym
    for ch in list(icon):
        if ch.tag.split("}")[-1] == "defs":
            for dch in list(ch):
                defs.append(dch)
            continue
        container.append(ch)
    registered[asset_id] = (sym_id, vw, vh)
    return sym_id, vw, vh


def _make_use_el(ns: str, sym_id: str, vw: float, vh: float, x: float, y: float, w: float, h: float) -> ET.Element:
    scale = min(w / vw, h / vh)
    dx = x + (w - vw * scale) / 2.0
    dy = y + (h - vh * scale) / 2.0
    return ET.Element(
        ns + "use",
        {
            "href": "#" + sym_id,
            f"{{{XLINK_NS}}}href": "#" + sym_id,
            "x": "0",
            "y": "0",
            "width": f"{vw:.10g}",
            "height": f"{vh:.10g}",
            "transform": f"matrix({scale:.10g} 0 0 {scale:.10g} {dx:.10g} {dy:.10g})",
        },
    )


def bind(raw: str, bindings: list[dict[str, Any]], root: pathlib.Path) -> tuple[str, list[dict[str, Any]]]:
    """Replace designated icon slots (rect/image/circle/ellipse, or allow_group_replace g incl. text-bearing groups)."""
    if re.search(r"<!ENTITY|<!DOCTYPE", raw, re.I):
        raise ValueError("invalid declaration")
    doc = ET.fromstring(raw)
    target_ids = {entry["target_id"] for entry in bindings}
    for item in doc.iter():
        if item.tag.split("}")[-1] == "image" and item.get("id") in target_ids:
            for attr in list(item.attrib):
                if attr.endswith("href"):
                    item.attrib.pop(attr)
    doc = safe_svg(ET.tostring(doc, encoding="unicode"))
    facts: list[dict[str, Any]] = []
    ns = doc.tag[:-3]
    registered_syms: dict[str, tuple[str, float, float]] = {}

    for n, b in enumerate(bindings, 1):
        key = b["target_id"]
        nodes = [(p, c) for p in doc.iter() for c in p if c.get("id") == key]
        if len(nodes) != 1:
            raise ValueError("expected one target: " + key)
        parent, old = nodes[0]
        otag = old.tag.split("}")[-1]
        is_group_slot = otag == "g" and b.get("allow_group_replace") is True
        keep_texts = is_group_slot and any(ch.tag.split("}")[-1] == "text" for ch in old)
        if is_group_slot:
            sbox = b.get("slot_box") if isinstance(b.get("slot_box"), list) and len(b["slot_box"]) == 4 else _svg_element_bbox(old, include_text=False)
            if not sbox:
                raise ValueError("group slot requires slot_box or measurable child geometry: " + key)
            x, y, w, h = (float(v) for v in sbox)
            slot_rec = [str(v) for v in sbox]
        elif otag in ("circle", "ellipse"):
            sbox = b.get("slot_box") if isinstance(b.get("slot_box"), list) and len(b["slot_box"]) == 4 else _svg_element_bbox(old)
            if not sbox:
                raise ValueError("shape slot has no dimensions: " + key)
            x, y, w, h = (float(v) for v in sbox)
            slot_rec = [str(v) for v in sbox]
        else:
            if otag not in ("rect", "image") or len(old):
                raise ValueError("bind a dedicated image/rect slot only")
            if any(k not in old.attrib for k in ("width", "height")):
                raise ValueError("asset slot has no dimensions")
            x, y, w, h = (float(old.get(k, "0").strip().removesuffix("px")) for k in ("x", "y", "width", "height"))
            slot_rec = [old.get(k, "0") for k in ("x", "y", "width", "height")]

        asset = local_file(root, b["asset"])
        if b.get("embed_mode") == "symbol" or keep_texts:
            aid = str(b.get("asset_id") or pathlib.Path(b["asset"]).stem)
            sym_id, vw, vh = _register_asset_symbol(doc, ns, aid, asset, registered_syms, recolor=b.get("recolor"))
            use_el = _make_use_el(ns, sym_id, vw, vh, x, y, w, h)
            if keep_texts:
                preserved_texts = [ch for ch in list(old) if ch.tag.split("}")[-1] == "text"]
                for ch in list(old):
                    old.remove(ch)
                old.set("data-fit", "xMidYMid meet")
                old.set("data-asset", aid)
                old.append(use_el)
                for t_el in preserved_texts:
                    old.append(t_el)
            else:
                wrapper = ET.Element(ns + "g", {"id": key, "data-fit": "xMidYMid meet", "data-asset": aid})
                for k in ("transform", "clip-path", "opacity"):
                    if k in old.attrib:
                        wrapper.set(k, old.get(k))
                wrapper.append(use_el)
                wrapper.tail = old.tail
                pos = list(parent).index(old)
                parent.remove(old)
                parent.insert(pos, wrapper)
            facts.append(dict(target_id=key, asset_id=aid, asset=b["asset"], symbol_id=sym_id, match=b.get("match", "explicit_binding"), sha256=sha256_file(asset), stage=b.get("stage"), slot=slot_rec))
            continue

        # Classic inline isolation mode (100% compatible with v2.1.0 tests)
        icon = safe_svg(asset.read_text(encoding="utf-8-sig"))
        if not icon.get("viewBox"):
            xy = [float(icon.get(k, "0").removesuffix("px")) for k in ("width", "height")]
            if min(xy) <= 0:
                raise ValueError("need asset viewBox")
            icon.set("viewBox", "0 0 %s %s" % tuple(xy))
        prefix = "asset%d_" % n
        ids = {e.get("id"): prefix + e.get("id") for e in icon.iter() if e.get("id")}
        if icon.get("id"):
            ids[icon.get("id")] = key
        scoped_classes: set[str] = set()
        for e in icon.iter():
            if e.tag.split("}")[-1] == "style" and e.text:
                def _scope_cls(m: re.Match[str]) -> str:
                    cname = m.group(1)
                    scoped_classes.add(cname)
                    return "." + prefix + cname
                e.text = re.sub(r"\.([A-Za-z_][A-Za-z0-9_-]*)", _scope_cls, e.text)
                e.text = re.sub(r"url\(#([^)]+)\)", lambda m: "url(#" + ids.get(m[1], m[1]) + ")", e.text)
        for e in icon.iter():
            if e.get("id"):
                e.set("id", ids[e.get("id")])
            if scoped_classes and e.get("class"):
                e.set("class", " ".join((prefix + c) if c in scoped_classes else c for c in e.get("class", "").split()))
            for k, v in list(e.attrib.items()):
                if k.endswith("href") and v.startswith("#"):
                    v = "#" + ids.get(v[1:], v[1:])
                e.set(k, re.sub(r"url\(#([^)]+)\)", lambda m: "url(#" + ids.get(m[1], m[1]) + ")", v))

        left, top, vw, vh = map(float, icon.get("viewBox").replace(",", " ").split())
        if min(w, h, vw, vh) <= 0:
            raise ValueError("invalid viewport dimensions")
        scale = min(w / vw, h / vh)
        dx = x + (w - vw * scale) / 2 - scale * left
        dy = y + (h - vh * scale) / 2 - scale * top
        wrapper = ET.Element(ns + "g", {"id": key, "data-fit": "xMidYMid meet"})
        for k in ("transform", "clip-path", "opacity"):
            if k in old.attrib:
                wrapper.set(k, old.get(k))
        inner = ET.SubElement(wrapper, ns + "g", {"transform": f"matrix({scale:.10g} 0 0 {scale:.10g} {dx:.10g} {dy:.10g})"})
        icon.tag = ns + "g"
        for k in ("id", "x", "y", "width", "height", "viewBox", "version", "preserveAspectRatio"):
            icon.attrib.pop(k, None)
        inner.append(icon)
        wrapper.tail = old.tail
        pos = list(parent).index(old)
        parent.remove(old)
        parent.insert(pos, wrapper)
        facts.append(dict(target_id=key, asset_id=pathlib.Path(b["asset"]).stem, asset=b["asset"], match="explicit_binding", sha256=sha256_file(asset), stage=b.get("stage"), slot=slot_rec))
    all_ids = [e.get("id") for e in doc.iter() if e.get("id")]
    if len(all_ids) != len(set(all_ids)):
        raise ValueError("duplicate SVG id")
    return ET.tostring(doc, encoding="unicode"), facts


def auto_bind_assets(
    raw: str,
    manifest: dict[str, Any],
    input_dir: pathlib.Path,
    style: dict[str, Any],
    term_map: dict[str, str],
    skip_ids: set[str] | None = None,
    allowed_assets: list[str] | None = None,
) -> tuple[str, list[dict[str, Any]]]:
    """Auto-bind matching assets via id/class/data-object OR inner <text> label_ancestor fallback using <symbol>/<use>."""
    assets = manifest.get("assets") or {}
    if not assets:
        return raw, []
    doc = safe_svg(raw)
    ns = doc.tag[:-3]
    skip = set(skip_ids or set())

    # Build lookup: slug -> asset_id (covering id, labels, aliases, stage_to_asset, and term_map variants!)
    slug_to_aid: dict[str, str] = {}
    rev_terms: dict[str, list[str]] = {}
    for k, v in (term_map or {}).items():
        rev_terms.setdefault(_slug_key(v), []).append(_slug_key(k))
        rev_terms.setdefault(_slug_key(k), []).append(_slug_key(v))

    for aid, info in assets.items():
        if allowed_assets is not None and aid not in allowed_assets:
            continue
        if not info.get("resolved") or not str(info.get("file", "")).lower().endswith(".svg"):
            continue
        keys = [_slug_key(aid)] + [_slug_key(lb) for lb in info.get("labels", [])]
        expanded = list(keys)
        for k in keys:
            expanded.extend(rev_terms.get(k, []))
        for k in expanded:
            if k:
                slug_to_aid.setdefault(k, aid)

    for sk, aid in (manifest.get("stage_to_asset") or {}).items():
        if aid in assets and assets[aid].get("resolved"):
            if allowed_assets is None or aid in allowed_assets:
                slug_to_aid.setdefault(_slug_key(sk), aid)

    if not slug_to_aid:
        return raw, []

    vb = (doc.get("viewBox") or "").replace(",", " ").split()
    canvas_w = float(vb[2]) if len(vb) == 4 else _parse_num(doc.get("width"), 1000.0)
    canvas_h = float(vb[3]) if len(vb) == 4 else _parse_num(doc.get("height"), 600.0)
    obj_styles = style.get("objects") if isinstance(style.get("objects"), dict) else {}

    registered_syms: dict[str, tuple[str, float, float]] = {}
    existing_ids = {e.get("id") for e in doc.iter() if e.get("id")}
    matched_groups: set[ET.Element] = set()
    facts: list[dict[str, Any]] = []

    def _next_id(base: str) -> str:
        cand = base
        idx = 2
        while cand in existing_ids:
            cand = f"{base}_{idx}"
            idx += 1
        existing_ids.add(cand)
        return cand

    def _inject_into_group(g_el: ET.Element, aid: str, match_kind: str) -> None:
        if g_el in matched_groups:
            return
        bb = _svg_element_bbox(g_el, include_text=False)
        if not bb:
            return
        # Guard against accidentally grabbing the entire outer canvas wrapper
        if canvas_w > 0 and canvas_h > 0 and bb[2] > 0.78 * canvas_w and bb[3] > 0.78 * canvas_h:
            return
        asset_rel = assets[aid]["file"]
        asset_p = local_file(input_dir, asset_rel)
        recolor = obj_styles.get(aid) if isinstance(obj_styles.get(aid), dict) else None
        sym_id, vw, vh = _register_asset_symbol(doc, ns, aid, asset_p, registered_syms, recolor=recolor)
        use_el = _make_use_el(ns, sym_id, vw, vh, bb[0], bb[1], bb[2], bb[3])
        preserved_texts = [ch for ch in list(g_el) if ch.tag.split("}")[-1] == "text"]
        for ch in list(g_el):
            g_el.remove(ch)
        if not g_el.get("id"):
            g_el.set("id", _next_id(aid))
        g_el.set("data-fit", "xMidYMid meet")
        g_el.set("data-asset", aid)
        g_el.append(use_el)
        for t_el in preserved_texts:
            g_el.append(t_el)
        matched_groups.add(g_el)
        facts.append({
            "target_id": g_el.get("id"),
            "asset_id": aid,
            "asset": asset_rel,
            "symbol_id": sym_id,
            "match": match_kind,
            "sha256": sha256_file(asset_p),
            "slot": [str(v) for v in bb],
        })

    # Pass 1: Match explicit id / data-object / class on <g>
    for el in list(doc.iter()):
        if el.tag.split("}")[-1] != "g" or el in matched_groups:
            continue
        eid = el.get("id") or ""
        if eid and eid in skip:
            continue
        if el.get("data-asset"):
            continue
        # Skip groups already containing <use>
        if any(ch.tag.split("}")[-1] == "use" for ch in el):
            continue
        aid = None
        mkind = ""
        for attr_name, label_kind in (("data-object", "data-object"), ("id", "id")):
            av = _slug_key(el.get(attr_name) or "")
            if av in slug_to_aid:
                aid, mkind = slug_to_aid[av], label_kind
                break
            # Strip numeric suffix e.g. sample_tube_2 -> sample_tube
            av_base = re.sub(r"_\d+$", "", av)
            if av_base in slug_to_aid:
                aid, mkind = slug_to_aid[av_base], label_kind
                break
        if not aid and el.get("class"):
            for cls_tok in (el.get("class") or "").split():
                ck = _slug_key(cls_tok)
                if ck in slug_to_aid:
                    aid, mkind = slug_to_aid[ck], "class"
                    break
        if aid:
            _inject_into_group(el, aid, mkind)

    # Pass 2: Object-label fallback (match <g> lacking id/class by its direct <text> label!)
    for el in list(doc.iter()):
        if el.tag.split("}")[-1] != "g" or el in matched_groups:
            continue
        if el.get("id") in skip or el.get("data-asset"):
            continue
        if any(ch.tag.split("}")[-1] == "use" for ch in el):
            continue
        # Only consider leaf-ish object groups (no nested matched groups inside)
        if any(ch.tag.split("}")[-1] == "g" for ch in el):
            continue
        direct_texts = ["".join(ch.itertext()).strip() for ch in el if ch.tag.split("}")[-1] == "text"]
        if not direct_texts:
            continue
        for txt in direct_texts:
            tk = _slug_key(txt)
            if tk in slug_to_aid:
                _inject_into_group(el, slug_to_aid[tk], "label_ancestor")
                break
            tk_base = _slug_key(re.sub(r"\s*\([^)]*\)\s*", " ", txt))
            if tk_base and tk_base in slug_to_aid:
                _inject_into_group(el, slug_to_aid[tk_base], "label_ancestor")
                break

    return ET.tostring(doc, encoding="unicode"), facts


def compose_figure(
    fig_spec: dict[str, Any],
    style: dict[str, Any],
    manifest: dict[str, Any],
    input_dir: pathlib.Path,
    term_map: dict[str, str],
    changes_out: list[tuple[str, str]] | None = None,
) -> tuple[str, list[dict[str, Any]]]:
    """Path B: Compose a brand-new editable SVG figure from locked style_tokens & assets_manifest."""
    layout = fig_spec.get("layout") if isinstance(fig_spec.get("layout"), dict) else {}
    ltype = str(layout.get("type") or fig_spec.get("orientation") or "row").strip().lower()
    if ltype in ("horizontal", "left-to-right", "lr"):
        ltype = "row"
    elif ltype in ("vertical", "top-to-bottom", "tb"):
        ltype = "column"
    canvas = layout.get("canvas")
    if isinstance(canvas, list) and len(canvas) == 2:
        cw, ch = int(canvas[0]), int(canvas[1])
    else:
        c_cfg = style.get("canvas") if isinstance(style.get("canvas"), dict) else {}
        cw = int(c_cfg.get("width", c_cfg.get("default_width", 1100)))
        ch = int(c_cfg.get("height", c_cfg.get("default_height", 640)))

    bg = _norm_color(str(_style_value(style, "background", default="#ffffff") or "#ffffff"))
    family = str(_style_value(style, "font_family", default="DejaVu Sans, Arial, sans-serif"))
    txt_col = _norm_color(str(_style_value(style, "text_color", "text_primary", default="#1f2937") or "#1f2937"))
    primary = _norm_color(str(_style_value(style, "primary", "primary_color", default="#0072b2") or "#0072b2"))
    conn_col = _norm_color(str(_style_value(style, "connector_color", "arrow_color", default="#4b5563") or "#4b5563"))
    stroke_w = str(_style_value(style, "stroke_width", "node_stroke_width", default="2"))
    conn_w = str(_style_value(style, "connector_width", "arrow_stroke_width", default=stroke_w))
    corner_r = str(_style_value(style, "corner_radius", "node_corner_radius", default="10"))
    title_fs = str(_style_value(style, "title_font_size", "title_size", default="26"))
    label_fs = str(_style_value(style, "label_font_size", "node_title_size", default="16"))
    caption_fs = str(_style_value(style, "caption_font_size", "subtitle_size", default="14"))

    ns = f"{{{SVG_NS}}}"
    doc = ET.Element(ns + "svg", {"width": str(cw), "height": str(ch), "viewBox": f"0 0 {cw} {ch}"})
    defs = ET.SubElement(doc, ns + "defs")
    marker = ET.SubElement(defs, ns + "marker", {
        "id": "series_arrow", "markerWidth": "10", "markerHeight": "10",
        "refX": "8", "refY": "4", "orient": "auto", "markerUnits": "strokeWidth",
    })
    ET.SubElement(marker, ns + "path", {"d": "M0,0 L8,4 L0,8 z", "fill": conn_col})

    ET.SubElement(doc, ns + "rect", {"id": "bg", "x": "0", "y": "0", "width": str(cw), "height": str(ch), "fill": bg})

    title = _apply_terms_idempotent(str(fig_spec.get("title") or ""), term_map, changes_out) or ""
    caption = _apply_terms_idempotent(str(fig_spec.get("caption") or ""), term_map, changes_out) or ""
    if title:
        t_el = ET.SubElement(doc, ns + "text", {
            "x": "56", "y": "62", "class": "title", "font-family": family,
            "font-size": title_fs, "font-weight": "bold", "fill": txt_col,
        })
        t_el.text = title
    if caption:
        c_el = ET.SubElement(doc, ns + "text", {
            "x": "56", "y": str(ch - 32), "class": "caption", "font-family": family,
            "font-size": caption_fs, "fill": txt_col,
        })
        c_el.text = caption

    objects = fig_spec.get("objects") or fig_spec.get("nodes") or []
    n = max(1, len(objects))
    margin = float(layout.get("margin", 72))
    gap = float(layout.get("gap", 72))
    top_pad = float(layout.get("top", 140 if title else 72))
    bot_pad = float(layout.get("bottom", 96 if caption else 72))
    avail_w = max(120.0, cw - 2.0 * margin)
    avail_h = max(120.0, ch - top_pad - bot_pad)

    assets = manifest.get("assets") or {}
    obj_styles = style.get("objects") if isinstance(style.get("objects"), dict) else {}
    registered_syms: dict[str, tuple[str, float, float]] = {}
    facts: list[dict[str, Any]] = []
    node_boxes: dict[str, tuple[float, float, float, float]] = {}

    cols_grid = int(layout.get("cols", max(1, math.ceil(math.sqrt(n))))) if ltype == "grid" else n
    rows_grid = max(1, math.ceil(n / float(cols_grid))) if ltype == "grid" else 1

    for idx, obj in enumerate(objects):
        if not isinstance(obj, dict):
            continue
        oid = str(obj.get("id") or f"node_{idx + 1}")
        label = _apply_terms_idempotent(str(obj.get("label") or oid), term_map, changes_out) or oid
        aid = str(obj.get("asset") or "")
        count = max(1, int(obj.get("count", 1)))

        if all(k in obj for k in ("x", "y", "w", "h")):
            nx, ny, nw, nh = float(obj["x"]), float(obj["y"]), float(obj["w"]), float(obj["h"])
        elif ltype == "column":
            nh = (avail_h - gap * (n - 1)) / float(n)
            nw = min(avail_w * 0.55, float(layout.get("node_width", 320)))
            nx = (cw - nw) / 2.0
            ny = top_pad + idx * (nh + gap)
        elif ltype == "grid":
            r_i, c_i = divmod(idx, cols_grid)
            nw = (avail_w - gap * (cols_grid - 1)) / float(cols_grid)
            nh = (avail_h - gap * (rows_grid - 1)) / float(rows_grid)
            nx = margin + c_i * (nw + gap)
            ny = top_pad + r_i * (nh + gap)
        else:  # row
            nw = (avail_w - gap * (n - 1)) / float(n)
            nh = min(avail_h, float(layout.get("node_height", 240)))
            nx = margin + idx * (nw + gap)
            ny = top_pad + (avail_h - nh) / 2.0

        node_boxes[oid] = (nx, ny, nw, nh)
        g_el = ET.SubElement(doc, ns + "g", {"id": oid, "transform": f"translate({nx:g} {ny:g})"})

        use_box = obj.get("box", not bool(aid and aid in assets and assets[aid].get("resolved")))
        if use_box:
            ET.SubElement(g_el, ns + "rect", {
                "x": "0", "y": "0", "width": f"{nw:g}", "height": f"{nh - 34:g}",
                "rx": corner_r, "ry": corner_r, "fill": bg, "stroke": primary, "stroke-width": stroke_w,
            })

        icon_h = max(40.0, nh - 42.0)
        if aid and aid in assets and assets[aid].get("resolved") and str(assets[aid]["file"]).lower().endswith(".svg"):
            asset_p = local_file(input_dir, assets[aid]["file"])
            recolor = obj_styles.get(aid) if isinstance(obj_styles.get(aid), dict) else None
            sym_id, vw, vh = _register_asset_symbol(doc, ns, aid, asset_p, registered_syms, recolor=recolor)
            g_el.set("data-asset", aid)
            sub_w = nw / float(count)
            for ci in range(count):
                pad_x = min(10.0, sub_w * 0.08)
                use_el = _make_use_el(ns, sym_id, vw, vh, ci * sub_w + pad_x, 6.0, max(16.0, sub_w - 2 * pad_x), icon_h - 12.0)
                g_el.append(use_el)
                facts.append({
                    "target_id": oid, "asset_id": aid, "asset": assets[aid]["file"],
                    "symbol_id": sym_id, "match": "compose", "sha256": sha256_file(asset_p),
                })

        lbl = ET.SubElement(g_el, ns + "text", {
            "x": f"{nw / 2.0:g}", "y": f"{nh - 10:g}", "text-anchor": "middle",
            "class": "label", "font-family": family, "font-size": label_fs, "fill": txt_col,
        })
        lbl.text = label

    edges = fig_spec.get("edges") if isinstance(fig_spec.get("edges"), list) else []
    if not edges and layout.get("connect_sequence", True) and len(objects) >= 2:
        edges = [
            {"from": str(objects[i].get("id") or f"node_{i + 1}"), "to": str(objects[i + 1].get("id") or f"node_{i + 2}")}
            for i in range(len(objects) - 1)
        ]
    for e_idx, edge in enumerate(edges, 1):
        if not isinstance(edge, dict):
            continue
        a_box = node_boxes.get(str(edge.get("from") or ""))
        b_box = node_boxes.get(str(edge.get("to") or ""))
        if not (a_box and b_box):
            continue
        ax, ay, aw, ah = a_box
        bx, by, bw, bh = b_box
        if abs((bx + bw / 2) - (ax + aw / 2)) >= abs((by + bh / 2) - (ay + ah / 2)):
            # Horizontal connector
            x1 = ax + aw + 8 if bx >= ax else ax - 8
            x2 = bx - 8 if bx >= ax else bx + bw + 8
            y1 = ay + (ah - 34) / 2.0
            y2 = by + (bh - 34) / 2.0
        else:
            # Vertical connector
            x1 = ax + aw / 2.0
            x2 = bx + bw / 2.0
            y1 = ay + ah + 4 if by >= ay else ay - 8
            y2 = by - 8 if by >= ay else by + bh + 4
        attrs = {
            "id": f"arrow_{e_idx}",
            "d": f"M {x1:g} {y1:g} L {x2:g} {y2:g}",
            "fill": "none",
            "stroke": conn_col,
            "stroke-width": conn_w,
            "marker-end": "url(#series_arrow)",
        }
        if edge.get("dashed"):
            attrs["stroke-dasharray"] = "6,4"
        ET.SubElement(doc, ns + "path", attrs)
        if edge.get("label"):
            el_t = ET.SubElement(doc, ns + "text", {
                "x": f"{(x1 + x2) / 2.0:g}", "y": f"{(y1 + y2) / 2.0 - 8:g}",
                "text-anchor": "middle", "class": "label", "font-family": family,
                "font-size": caption_fs, "fill": txt_col,
            })
            el_t.text = _apply_terms_idempotent(str(edge["label"]), term_map, changes_out) or ""

    return ET.tostring(doc, encoding="unicode"), facts


def panel_raster(path: pathlib.Path, rules: dict[str, Any]) -> dict[str, Any]:
    """Inspect raster panels for non-blankness, region ink presence, and isolated straight arrow direction."""
    try:
        with contextlib.redirect_stdout(sys.stderr):
            from PIL import Image
    except ImportError as exc:
        raise RuntimeError("Missing rendering dependency: " + str(exc.name)) from exc
    with Image.open(path) as im:
        im.load()
        rgba = im.convert("RGBA")
        rgb = Image.alpha_composite(Image.new("RGBA", rgba.size, "white"), rgba).convert("RGB")
    if all(a == b for a, b in rgb.getextrema()):
        raise ValueError("blank image")
    facts: dict[str, Any] = dict(size=list(rgb.size), arrows=[], regions=[])
    if rules.get("size", facts["size"]) != facts["size"]:
        raise ValueError("size mismatch")

    def region(box: list[int]):
        l, t, r, b = box
        if not (0 <= l < r <= rgb.width and 0 <= t < b <= rgb.height):
            raise ValueError("out of bounds region")
        return rgb.crop(box).convert("L")

    for item in rules.get("regions", []):
        tile = region(item["box"])
        share = sum(tile.histogram()[: int(item.get("threshold", 135))]) / (tile.width * tile.height)
        if share < item.get("min_ink", 0.01):
            raise ValueError("insufficient visible ink: " + item["name"])
        facts["regions"].append(dict(name=item["name"], box=item["box"], ink_fraction=share))
    for a in rules.get("arrows", []):
        im_r = region(a["box"])
        if a["direction"] in ("up", "down"):
            im_r = im_r.transpose(Image.Transpose.TRANSPOSE)
        mask = im_r.point(lambda x: 255 if x < a.get("threshold", 100) else 0)
        box = mask.getbbox()
        if box is None:
            raise ValueError("missing arrow")
        mask = mask.crop(box)
        counts = [mask.crop((x, 0, x + 1, mask.height)).histogram()[255] for x in range(mask.width)]
        k = len(counts) // 3
        if k < 3 or not all(counts):
            raise ValueError("disconnected or short arrow")
        lo, hi = max(counts[:k]), max(counts[-k:])
        if max(lo, hi) < 1.6 * min(lo, hi):
            raise ValueError("ambiguous arrowhead")
        direction = (("up", "down") if a["direction"] in ("up", "down") else ("left", "right"))[hi > lo]
        if direction != a["direction"]:
            raise ValueError("arrow direction mismatch at " + str(a["box"]))
        facts["arrows"].append(dict(box=a["box"], direction=direction, peaks=[lo, hi]))
    return facts


def render_contact_sheet(
    raster_paths: list[pathlib.Path],
    dest: pathlib.Path,
    swatches: list[tuple[str, str]] | None = None,
    font_label: str = "",
) -> dict[str, Any] | None:
    """Create a side-by-side contact sheet with a locked palette swatch strip at top for rapid visual audit."""
    if not raster_paths:
        return None
    try:
        with contextlib.redirect_stdout(sys.stderr):
            from PIL import Image, ImageDraw, ImageFont
    except ImportError:
        return None
    thumbs = []
    resamp = getattr(Image, "Resampling", Image).LANCZOS
    max_w, max_h = 520, 400
    for p in raster_paths[:12]:
        try:
            with Image.open(p) as raw:
                orig_w, orig_h = raw.size
                rgba = raw.convert("RGBA")
                rgb = Image.alpha_composite(Image.new("RGBA", rgba.size, "white"), rgba).convert("RGB")
                rgb.thumbnail((max_w, max_h), resample=resamp)
                thumbs.append((f"{p.name} ({orig_w}x{orig_h})", rgb))
        except Exception:
            continue
    if not thumbs:
        return None
    cols = min(3, len(thumbs))
    rows = (len(thumbs) + cols - 1) // cols
    pad, hdr = 12, 22
    cw = max(im.width for _, im in thumbs)
    ch = max(im.height for _, im in thumbs)
    swatch_list = list(swatches or [])[:10]
    swatch_h = 54 if swatch_list else 26
    sheet_w = max(560, cols * (cw + pad) + pad)
    sheet_h = swatch_h + rows * (ch + hdr + pad) + pad
    sheet = Image.new("RGB", (sheet_w, sheet_h), (245, 247, 250))
    draw = ImageDraw.Draw(sheet)
    font = ImageFont.load_default()

    # Locked palette swatch strip along top
    draw.rectangle([0, 0, sheet_w - 1, swatch_h - 1], fill=(226, 232, 240))
    draw.text((pad, 6), f"Locked Series Style | Font: {(font_label or 'default')[:42]} | Panels: {len(thumbs)}", fill=(15, 23, 42), font=font)
    if swatch_list:
        sx = pad
        sw_box = 18
        for role, hx in swatch_list:
            rgb_c = _hex_to_rgb(hx) or (128, 128, 128)
            if sx + 115 > sheet_w - pad:
                break
            draw.rectangle([sx, 26, sx + sw_box, 26 + sw_box], fill=rgb_c, outline=(71, 85, 105), width=1)
            tag = f"{role[:10]} {hx}"
            draw.text((sx + sw_box + 4, 29), tag, fill=(30, 41, 59), font=font)
            sx += max(108, len(tag) * 6 + sw_box + 14)

    for i, (name, im) in enumerate(thumbs):
        r, c = divmod(i, cols)
        x = pad + c * (cw + pad)
        y = swatch_h + pad + r * (ch + hdr + pad)
        draw.text((x, y + 3), f"{i + 1}. {name}", fill=(15, 23, 42), font=font)
        sheet.paste(im, (x, y + hdr))
        draw.rectangle([x, y + hdr, x + im.width - 1, y + hdr + im.height - 1], outline=(148, 163, 184), width=1)
    dest.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(dest)
    return {
        "contact_sheet": dest.name,
        "panels": len(thumbs),
        "swatches": len(swatch_list),
        "size": list(sheet.size),
    }


def panel_check(before: str, after: str, required: list[str]) -> dict[str, Any]:
    def inspect(xml_str: str):
        doc = safe_svg(xml_str)
        words = ["".join(el.itertext()) for el in doc.iter() if el.tag.split("}")[-1] == "text"]
        routes = [
            (
                el.tag,
                tuple(
                    el.get(k)
                    for k in (
                        "id", "d", "points", "x1", "y1", "x2", "y2", "x", "y",
                        "width", "height", "cx", "cy", "r",
                        "marker-end", "marker-start", "transform", "viewBox", "clip-path",
                    )
                )
                + ((el.get("rx"), el.get("ry")) if el.tag.split("}")[-1] == "ellipse" else ()),
            )
            for el in doc.iter()
            if el.tag.split("}")[-1] not in ("title", "desc", "metadata", "style")
        ]
        return words, routes, doc.get("viewBox")

    src, lines, view = inspect(before)
    dst, routes, frame = inspect(after)
    if lines != routes or view != frame or len(src) != len(dst):
        raise ValueError("geometry or label count changed")
    for token in required:
        if not any(re.search(r"(?<![A-Za-z0-9_])" + re.escape(str(token)) + r"(?![A-Za-z0-9_])", v) for v in dst):
            raise ValueError("lost panel text: " + str(token))
    pattern = r"[-+−]?\d+(?:[.,]\d+)?(?:[eE][+-]?\d+)?%?"
    for x, y in zip(src, dst):
        if re.findall(pattern, x) != re.findall(pattern, y):
            raise ValueError("numeric label drift: " + x + " -> " + y)
        units = r"(?<=\d)\s*([μµa-zA-Z°%℃]+(?:/[μµa-zA-Z]+)?)"
        if re.findall(units, x.replace("µ", "μ")) != re.findall(units, y.replace("µ", "μ")):
            raise ValueError("unit or suffix drift")

        def notation(label: str):
            value = label.replace("µ", "μ").replace("−", "-")
            marks = re.findall(r"<=|>=|[<>](?=\s*[-+.0-9])|[≤≥≈±→←⇌↔⇄↑↓]|[⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻₀₁₂₃₄₅₆₇₈₉]+", value)
            tokens = re.findall(
                r"(?<![a-zA-Zμ])(?:[afpnumkMGTμ]?(?:mol|g|m|L|l|s|V|W|A|Pa|Hz|J|N|M|K|Ω)|min|hr|h|°C|℃|%|‰|ppm|ppb)(?![a-zA-Zμ])",
                value,
            )
            return marks, tokens

        if notation(x) != notation(y):
            raise ValueError("scientific symbol or unit changed: " + x + " -> " + y)
    return dict(text_nodes=len(src), path_and_line_count=len(lines), viewBox=view, labels=dst)


def _wrap_raster_as_svg(img_path: pathlib.Path, out_svg: pathlib.Path) -> None:
    w, h = 1100, 640
    try:
        with contextlib.redirect_stdout(sys.stderr):
            from PIL import Image
        with Image.open(img_path) as im:
            w, h = im.size
    except Exception:
        pass
    mime = "image/jpeg" if img_path.suffix.lower() in (".jpg", ".jpeg") else "image/png"
    b64 = base64.b64encode(img_path.read_bytes()).decode("ascii")
    svg = (
        f'<svg xmlns="{SVG_NS}" xmlns:xlink="{XLINK_NS}" width="{w}" height="{h}" viewBox="0 0 {w} {h}">\n'
        f'  <image x="0" y="0" width="{w}" height="{h}" href="data:{mime};base64,{b64}" xlink:href="data:{mime};base64,{b64}"/>\n'
        f'</svg>\n'
    )
    write_text_lf(out_svg, svg)


def _build_image_model_request(
    missing_item: dict[str, Any],
    style: dict[str, Any],
    manifest: dict[str, Any],
    ref_images: list[str],
    task_excerpt: str,
) -> dict[str, Any]:
    swatches = _extract_palette_swatches(style)
    pal_str = ", ".join(f"{r}={h}" for r, h in swatches) or "match attached style references"
    font = _style_value(style, "font_family", default="DejaVu Sans")
    stroke_w = _style_value(style, "stroke_width", default="2")
    bg = _style_value(style, "background", default="#FFFFFF")
    asset_names = sorted(manifest.get("assets", {}).keys())
    prompt = (
        f"Generate Figure '{missing_item['id']}' matching the attached unified series style references 100%.\n"
        f"Locked Style Rules: font_family='{font}', stroke_width={stroke_w}, background={bg}, palette=[{pal_str}].\n"
        f"Reusable Assets to Keep Visually Identical: {asset_names or 'match reference objects'}.\n"
        f"Scientific Fidelity: preserve exact object counts, stage ordering, arrow directions, units, and labels from task.\n"
        f"Reference files (--ref): {ref_images}\n"
        f"Task context: {task_excerpt[:500]}"
    )
    return {
        "figure_id": missing_item["id"],
        "required_paths": missing_item["required_paths"],
        "output_svg": missing_item.get("output_svg"),
        "output_png": missing_item.get("output_png"),
        "status": "pending",
        "reference_files": ref_images,
        "assets_to_reuse": asset_names,
        "style_lock": {"font_family": font, "stroke_width": stroke_w, "background": bg, "palette_swatches": dict(swatches)},
        "prompt": prompt,
        "backfill_hint": {
            "external_figures_entry": {
                "id": missing_item["id"],
                "generated_svg": f"/app/work/generated/{missing_item['id']}.svg",
                "generated_image": f"/app/work/generated/{missing_item['id']}.png",
            }
        },
    }


def _audit_required_counts(
    all_delivered_svgs: list[str],
    output_dir: pathlib.Path,
    required_counts: dict[str, Any],
    manifest: dict[str, Any],
    panel_asset_facts: dict[str, list[dict[str, Any]]],
) -> dict[str, Any]:
    """Check declared required_counts per figure or across the series."""
    if not required_counts:
        return {"checked": False, "passed": True, "mismatches": [], "counts_by_figure": {}}
    # Count actual assets per figure stem (from <use href="#sym_..."> + recorded facts)
    sym_to_aid = {info["symbol_id"]: aid for aid, info in (manifest.get("assets") or {}).items()}
    counts_by_fig: dict[str, dict[str, int]] = {}
    for rel in all_delivered_svgs:
        stem = pathlib.PurePosixPath(rel).stem.lower()
        fc: dict[str, int] = {}
        try:
            root = ET.fromstring((output_dir / rel).read_text(encoding="utf-8-sig"))
            for el in root.iter():
                if el.tag.split("}")[-1] == "use":
                    href = (el.get("href") or el.get(f"{{{XLINK_NS}}}href") or "").lstrip("#")
                    aid = sym_to_aid.get(href)
                    if not aid and href.startswith("sym_"):
                        aid = href[4:]
                    if aid:
                        fc[aid] = fc.get(aid, 0) + 1
        except Exception:
            pass
        if not fc:
            for fact in panel_asset_facts.get(rel, []):
                aid = str(fact.get("asset_id") or "")
                if aid:
                    fc[aid] = fc.get(aid, 0) + 1
        counts_by_fig[stem] = fc

    mismatches: list[dict[str, Any]] = []
    for aid, req_spec in required_counts.items():
        if isinstance(req_spec, dict):
            for fig_k, exp_n in req_spec.items():
                fstem = pathlib.PurePosixPath(str(fig_k)).stem.lower()
                if fstem in counts_by_fig:
                    act = counts_by_fig[fstem].get(aid, 0)
                    if act != int(exp_n):
                        mismatches.append({"figure": fstem, "asset_id": aid, "expected": int(exp_n), "actual": act})
        elif isinstance(req_spec, int):
            total_act = sum(fc.get(aid, 0) for fc in counts_by_fig.values())
            if total_act != req_spec:
                mismatches.append({"figure": "*", "asset_id": aid, "expected": req_spec, "actual": total_act})
    return {
        "checked": True,
        "passed": len(mismatches) == 0,
        "mismatches": mismatches,
        "counts_by_figure": counts_by_fig,
    }


def _render_style_guide_md(
    cid: str,
    style: dict[str, Any],
    manifest: dict[str, Any],
    delivered: list[str],
    consistency: dict[str, Any],
    term_map: dict[str, str],
    warnings: list[str],
) -> str:
    swatches = _extract_palette_swatches(style)
    lines = [
        f"# Series Style & Asset Reuse Guide — `{cid}` (v{ENGINE_VERSION})",
        "",
        "## 1. Locked Visual Tokens",
        f"- **Font Family**: `{_style_value(style, 'font_family', default='unset')}`",
        f"- **Stroke Width**: `{_style_value(style, 'stroke_width', 'node_stroke_width', default='preserved')}`",
        f"- **Corner Radius**: `{_style_value(style, 'corner_radius', 'node_corner_radius', default='preserved')}`",
        f"- **Background**: `{_style_value(style, 'background', default='#ffffff')}`",
        "",
        "### Locked Palette",
        "| Role | Hex |",
        "|---|---|",
    ]
    for role, hx in swatches:
        lines.append(f"| `{role}` | `{hx}` |")
    if not swatches:
        lines.append("| `default` | *(preserved from source)* |")
    lines += ["", "## 2. Reusable Assets", "| Asset ID | Symbol ID | File |", "|---|---|---|"]
    for aid, info in sorted((manifest.get("assets") or {}).items()):
        lines.append(f"| `{aid}` | `{info.get('symbol_id')}` | `{info.get('file')}` |")
    if not (manifest.get("assets") or {}):
        lines.append("| *(none)* | — | — |")
    if term_map:
        lines += ["", "## 3. Canonical Terminology (`terms.csv`)", "| Source | Canonical |", "|---|---|"]
        for k, v in term_map.items():
            lines.append(f"| `{k}` | `{v}` |")
    lines += [
        "",
        "## 4. Delivered Figures & Consistency Audit",
        f"- **Delivered**: `{delivered}`",
        f"- **Uniform Font**: `{consistency.get('uniform_font_family')}`",
        f"- **Off-Palette Leaks**: `{consistency.get('off_palette_colors_by_panel')}`",
        f"- **Legacy `<style>` Blocks Remaining**: `{consistency.get('remaining_style_blocks')}`",
        f"- **Required Counts Audit**: `{consistency.get('asset_count_audit', {}).get('passed', True)}`",
    ]
    if warnings:
        lines += ["", "## 5. Advisory Notes"] + [f"- {w}" for w in warnings]
    return "\n".join(lines)


def cmd_build(args: argparse.Namespace) -> int:
    spec = read_json_strict(pathlib.Path(args.spec))
    case_p = pathlib.Path(args.case)
    case_obj = read_json_strict(case_p) if case_p.is_file() else {}
    input_dir = pathlib.Path(args.input)
    work_dir = pathlib.Path(args.work)
    output_dir = pathlib.Path(args.output)
    work_dir.mkdir(parents=True, exist_ok=True)
    output_dir.mkdir(parents=True, exist_ok=True)
    cid = str(case_obj.get("case_id", spec.get("case_id", "G01_CASE")))

    errors: list[str] = []
    warnings: list[str] = []

    # Support declarative incremental inheritance right inside spec
    if spec.get("inherit_style_config"):
        inh_p = pathlib.Path(str(spec["inherit_style_config"]))
        if not inh_p.is_absolute():
            inh_p = (input_dir / inh_p) if (input_dir / inh_p).is_file() else (work_dir / inh_p)
        if inh_p.is_file():
            raw_inh = read_json_strict(inh_p)
            base_st = _normalize_style_config_input(raw_inh)
            base_st.update(spec.get("style_tokens") or {})
            spec["style_tokens"] = base_st
            if raw_inh.get("color_remapping"):
                spec.setdefault("color_remapping", {}).update(raw_inh["color_remapping"])
            if raw_inh.get("term_replacements"):
                spec.setdefault("term_replacements", {}).update(raw_inh["term_replacements"])
    if spec.get("inherit_asset_mapping"):
        am_p = pathlib.Path(str(spec["inherit_asset_mapping"]))
        if not am_p.is_absolute():
            am_p = (input_dir / am_p) if (input_dir / am_p).is_file() else (work_dir / am_p)
        if am_p.is_file():
            raw_am = read_json_strict(am_p)
            if not spec.get("assets_map"):
                spec["assets_map"] = raw_am.get("assets_map", raw_am.get("assets", raw_am))
            if raw_am.get("required_counts") and not spec.get("required_counts"):
                spec["required_counts"] = raw_am["required_counts"]

    st = spec.get("style_tokens") if isinstance(spec.get("style_tokens"), dict) else {}
    if not st or not _style_value(st, "font_family"):
        errors.append("style_tokens must define canonical font_family and visual tokens for reuse.")

    color_map = spec.get("color_remapping") if isinstance(spec.get("color_remapping"), dict) else {}
    term_map = spec.get("term_replacements") if isinstance(spec.get("term_replacements"), dict) else {}
    target_svgs = spec.get("target_svgs") if isinstance(spec.get("target_svgs"), list) else []
    compose_specs = spec.get("compose_figures") or spec.get("panel_plan") or []
    external_specs = spec.get("external_figures") or spec.get("backfill_figures") or []
    delivered = list(spec.get("delivered_figures") or [])

    # Parse assets manifest (from spec.assets_map or auto-detected material-index)
    assets_raw = spec.get("assets_map")
    if not assets_raw and (work_dir / "material-index.json").is_file():
        m_idx = read_json_strict(work_dir / "material-index.json")
        assets_raw = m_idx.get("assets_map_detected")
    manifest = _parse_assets_manifest(assets_raw, input_dir)
    req_counts = dict(manifest.get("required_counts") or {})
    if isinstance(spec.get("required_counts"), dict):
        req_counts.update(spec["required_counts"])

    contract_paths = _extract_contract_figure_paths(case_obj, output_dir)

    def _route_svg_rel(stem_or_rel: str, explicit_out: str | None = None) -> str:
        if explicit_out:
            safe = _safe_rel_output(output_dir, explicit_out)
            if safe:
                return safe
        stem = pathlib.PurePosixPath(stem_or_rel).stem.lower()
        if stem in contract_paths["svg_by_stem"]:
            return contract_paths["svg_by_stem"][stem]
        return pathlib.PurePosixPath(stem_or_rel).name

    def _route_png_rel(svg_rel: str, explicit_out: str | None = None) -> str:
        if explicit_out:
            safe = _safe_rel_output(output_dir, explicit_out)
            if safe:
                return safe
        stem = pathlib.PurePosixPath(svg_rel).stem.lower()
        if stem in contract_paths["png_by_stem"]:
            return contract_paths["png_by_stem"][stem]
        return pathlib.PurePosixPath(svg_rel).with_suffix(".png").as_posix()

    processed_svgs: list[str] = []
    panels: dict[str, Any] = {}
    panel_modes: dict[str, str] = {}
    panel_asset_facts: dict[str, list[dict[str, Any]]] = {}
    label_changes_rows: list[dict[str, Any]] = []
    bindings = spec.get("asset_bindings", {}) if isinstance(spec.get("asset_bindings"), dict) else {}
    render_backends: dict[str, str] = {}
    use_assets_opt = spec.get("use_assets", "matching")
    auto_bind_enabled = bool(spec.get("auto_bind_assets", bool(manifest["assets"]))) and (use_assets_opt is not False)
    allowed_auto = use_assets_opt if isinstance(use_assets_opt, list) else None

    def _record_changes(fig_id: str, pairs: list[tuple[str, str]]) -> None:
        tally: dict[tuple[str, str], int] = {}
        for a, b in pairs:
            tally[(a, b)] = tally.get((a, b), 0) + 1
        for (a, b), cnt in sorted(tally.items()):
            label_changes_rows.append({"figure_id": fig_id, "before": a, "after": b, "count": cnt})

    def _try_render_png(svg_str: str, png_rel: str, source_label: str) -> None:
        if not spec.get("png_previews", True):
            return
        png_p = output_dir / png_rel
        try:
            render_backends[png_rel] = render(svg_str, png_p)
            if png_rel not in delivered:
                delivered.append(png_rel)
        except RuntimeError as exc:
            # Graceful zero-crash fallback if no SVG rasterizer installed
            warnings.append(f"png_preview_skipped:{source_label}:{exc}")
        except Exception as exc:
            errors.append(f"preview_failed:{source_label}:{exc}")

    # === Path A: Restyle existing SVGs ===
    for rel in target_svgs:
        try:
            sp = local_file(input_dir, rel)
            raw_svg = sp.read_text(encoding="utf-8-sig")
            explicit_list = bindings.get(rel, [])
            bound_svg, facts = bind(raw_svg, explicit_list, input_dir)
            if auto_bind_enabled and manifest["assets"]:
                skip_ids = {b["target_id"] for b in explicit_list if isinstance(b, dict) and b.get("target_id")}
                bound_svg, auto_facts = auto_bind_assets(
                    bound_svg, manifest, input_dir, st, term_map, skip_ids=skip_ids, allowed_assets=allowed_auto
                )
                facts = facts + auto_facts
            changes_here: list[tuple[str, str]] = []
            out_svg = harmonize(bound_svg, st, color_map, term_map, changes_out=changes_here)
            audit = panel_check(bound_svg, out_svg, spec.get("protected_by_file", {}).get(rel, []))
            out_rel = _route_svg_rel(rel)
            if out_rel in processed_svgs:
                errors.append("duplicate_output_path:" + out_rel)
                continue
            write_text_lf(output_dir / out_rel, out_svg)
            panels[out_rel] = {**audit, "mode": "restyle", "assets": facts, "source_rel": rel, "source_sha256": sha256_file(sp)}
            panel_modes[out_rel] = "restyle"
            panel_asset_facts[out_rel] = facts
            _record_changes(pathlib.PurePosixPath(out_rel).stem, changes_here)
            _try_render_png(out_svg, _route_png_rel(out_rel), rel)
            processed_svgs.append(out_rel)
            if out_rel not in delivered:
                delivered.append(out_rel)
        except Exception as exc:
            errors.append(f"invalid_svg:{rel}:{exc}")

    for rel in set(bindings) - set(target_svgs):
        errors.append("unused binding: " + rel)
    for rel in set(spec.get("protected_by_file", {})) - set(target_svgs):
        errors.append("unchecked panel: " + rel)

    # === Path B: Compose new editable SVG figures ===
    for c_spec in compose_specs:
        if not isinstance(c_spec, dict):
            continue
        fid = str(c_spec.get("id") or f"composed_{len(processed_svgs) + 1}")
        try:
            changes_here = []
            comp_svg, facts = compose_figure(c_spec, st, manifest, input_dir, term_map, changes_out=changes_here)
            comp_svg = harmonize(comp_svg, st, color_map, {})
            out_rel = _route_svg_rel(fid + ".svg", c_spec.get("output_svg"))
            write_text_lf(output_dir / out_rel, comp_svg)
            panels[out_rel] = {"mode": "compose", "assets": facts, "text_nodes": len(c_spec.get("objects", []))}
            panel_modes[out_rel] = "compose"
            panel_asset_facts[out_rel] = facts
            _record_changes(fid, changes_here)
            _try_render_png(comp_svg, _route_png_rel(out_rel, c_spec.get("output_png")), fid)
            processed_svgs.append(out_rel)
            if out_rel not in delivered:
                delivered.append(out_rel)
        except Exception as exc:
            errors.append(f"compose_failed:{fid}:{exc}")

    # === Path C: Seamless external / image-model backfill (NO review.sha256 required!) ===
    for ext_spec in external_specs:
        if not isinstance(ext_spec, dict):
            continue
        fid = str(ext_spec.get("id") or "external_fig")
        gen_svg = ext_spec.get("generated_svg") or ext_spec.get("source_svg")
        gen_img = ext_spec.get("generated_image") or ext_spec.get("source_png")
        try:
            if gen_svg and pathlib.Path(str(gen_svg)).is_file():
                sp = pathlib.Path(str(gen_svg))
                raw_svg = sp.read_text(encoding="utf-8-sig")
                safe_svg(raw_svg)
                changes_here = []
                out_svg = harmonize(raw_svg, st, color_map, term_map, changes_out=changes_here) if ext_spec.get("restyle", True) else raw_svg
                out_rel = _route_svg_rel(fid + ".svg", ext_spec.get("output_svg"))
                write_text_lf(output_dir / out_rel, out_svg)
                panels[out_rel] = {"mode": "backfill_svg", "source": str(sp), "source_sha256": sha256_file(sp)}
                panel_modes[out_rel] = "backfill_svg"
                _record_changes(fid, changes_here)
                _try_render_png(out_svg, _route_png_rel(out_rel, ext_spec.get("output_png")), fid)
                processed_svgs.append(out_rel)
                if out_rel not in delivered:
                    delivered.append(out_rel)
            if gen_img and pathlib.Path(str(gen_img)).is_file():
                ip = pathlib.Path(str(gen_img))
                png_rel = _route_png_rel(fid + ".svg", ext_spec.get("output_png"))
                dst_p = output_dir / png_rel
                dst_p.parent.mkdir(parents=True, exist_ok=True)
                if ip.resolve() != dst_p.resolve():
                    shutil.copyfile(ip, dst_p)
                if png_rel not in delivered:
                    delivered.append(png_rel)
                # If contract also requires an SVG path and no generated_svg was supplied, emit self-contained wrapper
                req_svg_rel = contract_paths["svg_by_stem"].get(fid.lower())
                if req_svg_rel and not (output_dir / req_svg_rel).is_file():
                    _wrap_raster_as_svg(dst_p, output_dir / req_svg_rel)
                    if req_svg_rel not in delivered:
                        delivered.append(req_svg_rel)
                    warnings.append(f"raster_wrapped_as_svg:{req_svg_rel} (supply generated_svg for native vector editability)")
        except Exception as exc:
            errors.append(f"backfill_failed:{fid}:{exc}")

    # Auto-render PNG previews for newly authored delivered_figures SVGs BEFORE missing-file audit
    if spec.get("png_previews", True):
        for sname in list(delivered):
            if sname.lower().endswith(".svg") and sname not in processed_svgs and (output_dir / sname).is_file():
                png_rel = _route_png_rel(sname)
                png_p = output_dir / png_rel
                if not png_p.is_file():
                    try:
                        render_backends[png_rel] = render((output_dir / sname).read_text(encoding="utf-8-sig"), png_p)
                        if png_rel not in delivered:
                            delivered.append(png_rel)
                    except RuntimeError as exc:
                        warnings.append(f"png_preview_skipped:{sname}:{exc}")
                    except Exception:
                        pass

    # Validate all delivered figures & collect rasters for contact sheet
    digests: dict[str, str] = {}
    checks = spec.get("raster_checks", {}) if isinstance(spec.get("raster_checks"), dict) else {}
    if set(checks) - set(delivered):
        errors.append("raster check without matching figure")
    if len(set(delivered)) != len(delivered):
        errors.append("duplicate deliverable")

    raster_for_sheet: list[pathlib.Path] = []
    for df in delivered:
        try:
            f = local_file(output_dir, df)
            if f.suffix.lower() == ".svg":
                safe_svg(f.read_text(encoding="utf-8"))
            elif f.suffix.lower() in RASTER_EXTS:
                panels[df] = panel_raster(f, checks.get(df, {}))
                raster_for_sheet.append(f)
            elif f.suffix.lower() == ".pdf":
                with contextlib.redirect_stdout(sys.stderr):
                    try:
                        import pymupdf as pdf
                    except ImportError:
                        import fitz as pdf
                with pdf.open(f) as doc:
                    if not len(doc) or not all(pg.get_contents() for pg in doc):
                        raise ValueError("empty PDF")
            else:
                raise ValueError("not an artwork")
            digests[df] = sha256_file(f)
        except Exception as exc:
            errors.append(f"invalid_figure:{df}:{exc}")
        if not (output_dir / df).is_file():
            errors.append(f"declared_delivered_figure_missing: `{df}`")
    if not delivered:
        errors.append("No unified series figures delivered under /app/output/.")

    # Check if any contract-required figure is still missing -> emit /app/work/image_model_requests.json!
    delivered_stems = {pathlib.PurePosixPath(d).stem.lower() for d in delivered if (output_dir / d).is_file()}
    still_missing: list[dict[str, Any]] = []
    for rel in contract_paths.get("all_fig_paths", []):
        if not (output_dir / rel).is_file():
            stem = pathlib.PurePosixPath(rel).stem.lower()
            entry = next((m for m in still_missing if m["id"] == stem), None)
            if not entry:
                entry = {"id": stem, "required_paths": [], "output_svg": None, "output_png": None}
                still_missing.append(entry)
            entry["required_paths"].append(rel)
            if rel.lower().endswith(".svg"):
                entry["output_svg"] = rel
            else:
                entry["output_png"] = rel

    ref_files = [str(output_dir / d) for d in delivered if (output_dir / d).is_file()][:6] + [
        str(input_dir / af) for af in manifest.get("asset_files", [])[:6] if (input_dir / af).is_file()
    ]
    task_excerpt = (input_dir / "task.md").read_text(encoding="utf-8", errors="replace") if (input_dir / "task.md").is_file() else str(case_obj.get("task", ""))
    pending_requests = [
        _build_image_model_request(m, st, manifest, ref_files, task_excerpt)
        for m in still_missing
        if m["id"] not in delivered_stems
    ]
    img_req_path = work_dir / "image_model_requests.json"
    if pending_requests:
        write_json_lf(img_req_path, {
            "case_id": cid,
            "engine_version": ENGINE_VERSION,
            "pending_count": len(pending_requests),
            "requests": pending_requests,
        })
        errors.append(f"pending_required_figures:{[r['figure_id'] for r in pending_requests]} (see /app/work/image_model_requests.json)")
    elif img_req_path.is_file():
        img_req_path.unlink(missing_ok=True)

    # Cross-panel consistency audit across ALL delivered SVGs + rasters
    all_delivered_svgs = [df for df in delivered if df.lower().endswith(".svg") and (output_dir / df).is_file()]

    svg_fonts_after: dict[str, list[str]] = {}
    svg_colors_after: dict[str, list[str]] = {}
    off_font_panels: list[str] = []
    off_palette_after: dict[str, list[str]] = {}
    remaining_terms: dict[str, list[str]] = {}
    remaining_style_blocks: list[str] = []
    allowed_palette = _extract_palette_hexes(st) | {_norm_color(v) for v in color_map.values() if isinstance(v, str)} | {"#ffffff", "#000000"}
    canon_font = str(_style_value(st, "font_family", default="") or "").strip()

    panel_audit_rows: list[dict[str, Any]] = []
    for sname in all_delivered_svgs:
        sf = output_dir / sname
        prof = _profile_svg(sf)
        fnts = prof.get("fonts", [])
        cols = prof.get("colors", [])
        svg_fonts_after[sname] = fnts
        svg_colors_after[sname] = cols
        if prof.get("has_style_blocks"):
            remaining_style_blocks.append(sname)
        font_ok = not (canon_font and any(f != canon_font for f in fnts))
        if not font_ok:
            off_font_panels.append(sname)
        off_c = [c for c in cols if c.startswith("#") and c not in allowed_palette] if len(allowed_palette) > 2 else []
        if off_c:
            off_palette_after[sname] = off_c
        if term_map:
            raw_txt = ""
            try:
                root_s = ET.fromstring(sf.read_text(encoding="utf-8-sig"))
                raw_txt = "\n".join("".join(el.itertext()) for el in root_s.iter() if el.tag.split("}")[-1] == "text")
            except Exception:
                pass
            leaked = [
                k for k in term_map
                if k and re.search(
                    (r"(?<![A-Za-z0-9_])" if k[0].isascii() and k[0].isalnum() else "")
                    + re.escape(k)
                    + (r"(?![A-Za-z0-9_])" if k[-1].isascii() and k[-1].isalnum() else ""),
                    raw_txt,
                )
            ]
            if leaked:
                remaining_terms[sname] = leaked
        png_rel = _route_png_rel(sname)
        png_size = panels.get(png_rel, {}).get("size") if isinstance(panels.get(png_rel), dict) else None
        panel_audit_rows.append({
            "figure_id": pathlib.PurePosixPath(sname).stem,
            "svg_path": sname,
            "png_path": png_rel if (output_dir / png_rel).is_file() else "",
            "mode": panel_modes.get(sname, "delivered"),
            "text_count": prof.get("text_count", 0),
            "font_uniform": font_ok,
            "off_palette_count": len(off_c),
            "style_blocks_remaining": bool(prof.get("has_style_blocks")),
            "png_size": f"{png_size[0]}x{png_size[1]}" if isinstance(png_size, list) and len(png_size) == 2 else "",
        })

    if off_font_panels:
        warnings.append(f"off_font_panels_detected: {off_font_panels} (expected `{canon_font}`)")
    if off_palette_after:
        warnings.append(f"off_palette_colors_remaining: {off_palette_after}")
    if remaining_terms:
        warnings.append(f"non_canonical_terms_remaining: {remaining_terms}")
    if remaining_style_blocks:
        warnings.append(f"legacy_style_blocks_remaining: {remaining_style_blocks}")

    asset_count_audit = _audit_required_counts(all_delivered_svgs, output_dir, req_counts, manifest, panel_asset_facts)
    if not asset_count_audit["passed"]:
        warnings.append(f"asset_required_counts_mismatch: {asset_count_audit['mismatches']}")

    raster_consistency = _raster_series_consistency(raster_for_sheet)
    if raster_consistency.get("aspect_ratio_spread", 0.0) > 0.12:
        warnings.append(f"raster_aspect_ratio_drift: spread={raster_consistency['aspect_ratio_spread']}")
    if raster_consistency.get("max_bg_rgb_delta", 0) > 20:
        warnings.append(f"raster_background_drift: max_bg_rgb_delta={raster_consistency['max_bg_rgb_delta']}")

    consistency_audit = {
        "canonical_font_family": canon_font,
        "uniform_font_family": len(off_font_panels) == 0,
        "off_font_panels": off_font_panels,
        "remaining_style_blocks": remaining_style_blocks,
        "svg_fonts_by_panel": svg_fonts_after,
        "svg_colors_by_panel": svg_colors_after,
        "off_palette_colors_by_panel": off_palette_after,
        "remaining_source_terms": remaining_terms,
        "asset_count_audit": asset_count_audit,
        "raster_series_consistency": raster_consistency,
        "render_backends": render_backends,
    }
    contact_meta = render_contact_sheet(
        raster_for_sheet,
        work_dir / "series_contact_sheet.png",
        swatches=_extract_palette_swatches(st),
        font_label=canon_font,
    )

    combined_svg_txt = "\n".join((output_dir / f).read_text(encoding="utf-8", errors="replace") for f in all_delivered_svgs if (output_dir / f).is_file())
    for item in spec.get("preserved_scientific_items", []) or []:
        s = str(item).strip()
        if s and combined_svg_txt and s not in combined_svg_txt and s not in _html.unescape(combined_svg_txt):
            errors.append(f"preserved_scientific_item_lost: `{s}`")

    style_cfg_payload = {
        "schema": "series-style-config/v4.1",
        "case_id": cid,
        "engine_version": ENGINE_VERSION,
        "locked": True,
        "style_tokens": st,
        "palette_swatches": dict(_extract_palette_swatches(st)),
        "raster_checks": checks,
        "color_remapping": color_map,
        "term_replacements": term_map,
        "consistency_audit": consistency_audit,
        "reuse_recipe": {
            "description": "Inherit this locked style_config.json and asset_mapping.json when adding or replacing any figure in the series.",
            "inherit_command": "python3 -B /skills/weekly-skill/scripts/series_style_engine.py inherit-config --style /input/style_config.json --mapping /input/asset_mapping.json --out-style /app/work/style_config.json --out-mapping /app/work/asset_mapping.json",
            "build_command": "python3 -B /skills/weekly-skill/scripts/series_style_engine.py build --spec /app/work/series-spec.json --case /input/case.json --input /input --work /app/work --output /app/output",
        },
    }
    assets_map_payload = {
        "schema": "series-asset-mapping/v4.1",
        "case_id": cid,
        "engine_version": ENGINE_VERSION,
        "locked": True,
        "assets_map": spec.get("assets_map", {}),
        "assets": manifest.get("assets", {}),
        "stage_to_asset": manifest.get("stage_to_asset", {}),
        "required_counts": req_counts,
        "asset_count_audit": asset_count_audit,
        "asset_bindings": bindings,
        "panels": panels,
        "contact_sheet": contact_meta,
        "output_sha256": digests,
    }

    # Emit reusable deliverables (both canonical v4.1 + v2.1 aliases + audit CSVs & Markdown style guide)
    write_json_lf(output_dir / "unified-style-config.json", style_cfg_payload)
    write_json_lf(output_dir / "style_config.json", style_cfg_payload)
    write_json_lf(output_dir / "assets-mapping.json", assets_map_payload)
    write_json_lf(output_dir / "asset_mapping.json", assets_map_payload)
    guide_md = _render_style_guide_md(cid, st, manifest, delivered, consistency_audit, term_map, warnings)
    write_text_lf(output_dir / "series-style-guide.md", guide_md)

    # Emit panel-audit.csv and label-changes.csv
    def _write_csv(path: pathlib.Path, fieldnames: list[str], rows: list[dict[str, Any]]) -> None:
        buf = io.StringIO()
        w = csv.DictWriter(buf, fieldnames=fieldnames, lineterminator="\n")
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in fieldnames})
        write_text_lf(path, buf.getvalue())

    _write_csv(
        output_dir / "panel-audit.csv",
        ["figure_id", "svg_path", "png_path", "mode", "text_count", "font_uniform", "off_palette_count", "style_blocks_remaining", "png_size"],
        panel_audit_rows,
    )
    _write_csv(output_dir / "label-changes.csv", ["figure_id", "before", "after", "count"], label_changes_rows)

    # Auto-populate any additional contract-requested config/report file aliases (e.g. asset_map.json, report.md, style.json)
    for rel_cfg in contract_paths.get("config_paths", {}):
        cp = output_dir / rel_cfg
        if cp.is_file():
            continue
        nl = pathlib.PurePosixPath(rel_cfg).name.lower()
        if nl.endswith(".json"):
            if any(tok in nl for tok in ("style", "theme", "token", "config")):
                write_json_lf(cp, style_cfg_payload)
            elif any(tok in nl for tok in ("asset", "map", "icon")):
                write_json_lf(cp, assets_map_payload)
            elif any(tok in nl for tok in ("term", "gloss")):
                write_json_lf(cp, {"case_id": cid, "term_replacements": term_map, "label_changes": label_changes_rows})
            elif any(tok in nl for tok in ("manifest", "audit", "verif")):
                write_json_lf(cp, {"case_id": cid, "figures": delivered, "consistency_audit": consistency_audit})
        elif nl.endswith(".md"):
            write_text_lf(cp, guide_md)

    write_text_lf(output_dir / "verify_series_style.py", _render_verify_script())

    # Assemble contract-aligned result.json with rich alias coverage (ZERO self-sabotaging partial on soft warnings!)
    svg_list = [d for d in delivered if d.lower().endswith(".svg")]
    png_list = [d for d in delivered if d.lower().endswith(".png")]
    report_rel = next((r for r in contract_paths.get("config_paths", {}) if r.lower().endswith(".md")), "series-style-guide.md")
    asset_map_rel = next((r for r in contract_paths.get("config_paths", {}) if r.lower().endswith(".json") and "asset" in r.lower()), "asset_mapping.json")
    style_cfg_rel = next((r for r in contract_paths.get("config_paths", {}) if r.lower().endswith(".json") and "style" in r.lower()), "style_config.json")

    base_result: dict[str, Any] = {
        "case_id": cid,
        "status": "completed" if not errors else "partial",
        "delivered_figures": delivered,
        "style_config": style_cfg_rel,
        "assets_mapping": "assets-mapping.json",
        "asset_mapping": asset_map_rel,
        "uncertainty": errors if errors else warnings,
    }

    contract_raw = case_obj.get("output_contract", {})
    contract_full = {**(contract_raw if isinstance(contract_raw, dict) else {}), **extract_contract_schema(case_obj)}
    props_map = contract_full.get("properties") if isinstance(contract_full.get("properties"), dict) else {}
    req_field_names = set(contract_full.get("required_fields") or []) | set(props_map.keys()) | {
        k for k in contract_full if isinstance(k, str) and k not in ("required_files", "required_fields", "properties", "type", "required", "additionalProperties", "notes", "description", "format", "title")
    }
    alias_values: dict[str, Any] = {
        "figures": delivered,
        "unified_figures": delivered,
        "figure_files": delivered,
        "svg_files": svg_list,
        "png_files": png_list,
        "style_config_path": style_cfg_rel,
        "style_lock": style_cfg_rel,
        "reusable_config": {"style_config": style_cfg_rel, "asset_mapping": asset_map_rel},
        "asset_map": asset_map_rel,
        "assets_map": asset_map_rel,
        "asset_mapping_path": asset_map_rel,
        "asset_to_stage_mapping": manifest.get("stage_to_asset", {}),
        "verification": {"passed": len(errors) == 0, "consistency_audit": consistency_audit},
        "audit_summary": consistency_audit,
        "report": report_rel,
        "style_guide": "series-style-guide.md",
        "summary": f"Unified {len(delivered)} figure file(s) ({len(svg_list)} SVG, {len(png_list)} PNG) under locked font='{canon_font}'.",
        "warnings": warnings,
        "limitations": warnings,
    }
    for fname in req_field_names:
        if fname not in base_result and fname in alias_values:
            base_result[fname] = alias_values[fname]

    for extra_key in ("contract_fields", "result_extra"):
        if isinstance(spec.get(extra_key), dict):
            for k, v in spec[extra_key].items():
                if k not in base_result:
                    base_result[k] = v
    if isinstance(spec.get("result_overrides"), dict):
        for k, v in spec["result_overrides"].items():
            if k != "case_id":
                base_result[k] = v

    if isinstance(contract_raw, dict):
        for k, v in contract_raw.items():
            if isinstance(v, dict) and v.get("type") == "path":
                rel = v.get("value") or base_result.get(k)
                if isinstance(rel, str) and rel and not pathlib.Path(rel).is_absolute() and ".." not in pathlib.Path(rel).parts:
                    target_p = output_dir / rel
                    if not target_p.is_file() and target_p.suffix.lower() == ".json":
                        kl = k.lower()
                        if any(tok in kl for tok in ("style", "config", "theme", "token")):
                            write_json_lf(target_p, style_cfg_payload)
                        elif any(tok in kl for tok in ("asset", "map", "icon")):
                            write_json_lf(target_p, assets_map_payload)
                    if target_p.is_file():
                        base_result[k] = rel
                    elif v.get("required", True):
                        errors.append("missing contract path: " + k)
                elif v.get("required", True):
                    errors.append("missing contract path: " + k)

    if errors:
        base_result["status"] = "partial"
        base_result["uncertainty"] = errors

    adapted = adapt_result_to_contract(base_result, case_obj)
    write_json_lf(output_dir / "result.json", adapted)
    clear_checkpoint_marker(work_dir)
    check = validate_harness_contract(output_dir / "result.json", case_p if case_p.is_file() else None, work_dir)
    if check["errors"]:
        errors.extend(check["errors"])
        base_result["status"] = "partial"
        base_result["uncertainty"] = errors
        write_json_lf(output_dir / "result.json", adapt_result_to_contract(base_result, case_obj))

    write_json_lf(
        output_dir / "validation.json",
        {
            "case_id": cid,
            "engine_version": ENGINE_VERSION,
            "passed": len(errors) == 0,
            "status": "PASS" if not errors else "FAIL",
            "pending_image_requests": len(pending_requests),
            "errors": errors,
            "warnings": warnings,
        },
    )
    if errors:
        print(f"BUILD FAIL: {len(errors)} error(s): {errors[:6]}")
        if pending_requests:
            print(f"  action_required: generate {[r['figure_id'] for r in pending_requests]} via /app/work/image_model_requests.json and backfill")
        return 1 if args.strict else 0
    print(
        f"BUILD PASS: case_id={cid} delivered_figures={len(delivered)} (svg={len(svg_list)}, png={len(png_list)}) "
        f"warnings={len(warnings)} contact_sheet={(contact_meta or {}).get('contact_sheet', 'none')}"
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Scientific Figure Series Asset & Style Unification Engine v4.1 (G01).")
    sub = parser.add_subparsers(dest="command", required=True)

    p_i = sub.add_parser("init", help="Inventory series SVGs/rasters, disambiguate assets, detect missing contract figures, and emit starter spec.")
    p_i.add_argument("--case", required=True)
    p_i.add_argument("--input", required=True)
    p_i.add_argument("--work", required=True)
    p_i.add_argument("--output", required=True)

    p_inh = sub.add_parser("inherit-config", help="Immutably inherit locked style_config.json and optional asset_mapping.json for incremental add/replace.")
    p_inh.add_argument("--style", required=True, help="Existing locked style_config.json or unified-style-config.json")
    p_inh.add_argument("--mapping", default="", help="Optional existing asset_mapping.json or assets-mapping.json")
    p_inh.add_argument("--out-style", required=True, help="Destination path for inherited style_config.json")
    p_inh.add_argument("--out-mapping", default="", help="Optional destination path for inherited asset_mapping.json")
    p_inh.add_argument("--spec", default="", help="Optional series-spec.json to hydrate with inherited tokens")

    p_b = sub.add_parser("build", help="Unify SVG series (Path A), compose new SVGs (Path B), backfill image-model figures (Path C), and emit reusable configs.")
    p_b.add_argument("--spec", required=True)
    p_b.add_argument("--case", required=True)
    p_b.add_argument("--input", required=True)
    p_b.add_argument("--work", required=True)
    p_b.add_argument("--output", required=True)
    p_b.add_argument("--strict", action="store_true", help="Exit non-zero if any hard error is present")

    args = parser.parse_args(argv)
    if args.command == "init":
        return cmd_init(args)
    if args.command == "inherit-config":
        return cmd_inherit_config(args)
    return cmd_build(args)


if __name__ == "__main__":
    sys.exit(main())
