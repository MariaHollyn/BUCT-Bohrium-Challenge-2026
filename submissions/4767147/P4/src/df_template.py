#!/usr/bin/env python3
"""Template profiling: masters, layouts, placeholders, theme, inheritance.

The profile is the single source of truth used by the planner and builder so
that every generated slide is based on a real layout of the given template
instead of on ad-hoc geometry.
"""
from __future__ import annotations

from pathlib import Path

from lxml import etree
from pptx import Presentation

from df_common import (
    clamp, contrast_ratio, emu_to_in, fallback_chain, font_available,
    installed_font_files, sha256_file,
)

NS = {
    "a": "http://schemas.openxmlformats.org/drawingml/2006/main",
    "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
}
A = f"{{{NS['a']}}}"
P = f"{{{NS['p']}}}"

# Placeholder type names as used by python-pptx enums (string form is stable).
TITLE_TYPES = {"TITLE", "CENTER_TITLE", "VERTICAL_TITLE"}
BODY_TYPES = {"BODY", "OBJECT", "SUBTITLE", "VERTICAL_BODY", "VERTICAL_OBJECT"}
PICTURE_TYPES = {"PICTURE"}
LATENT_TYPES = {"DATE", "FOOTER", "SLIDE_NUMBER"}

ROLE_REQUIREMENTS = {
    "cover": {"title": True, "want_types": ["title"], "name_hints": ["title slide", "cover", "封面"]},
    "outline": {"title": True, "body": True, "want_types": ["obj", "tx", "titleOnly"]},
    "section": {"title": True, "want_types": ["secHead"], "name_hints": ["section", "章节"]},
    "content": {"title": True, "body": True, "want_types": ["obj", "tx", "titleOnly"]},
    "data_figure": {"title": True, "figure_area": True, "want_types": ["picTx", "obj", "titleOnly"]},
    "data_table": {"title": True, "body": True, "want_types": ["obj", "tx", "titleOnly"]},
    "comparison": {"title": True, "two_content": True, "want_types": ["twoObj", "twoTxTwoObj", "titleOnly"]},
    "conclusion": {"title": True, "body": True, "want_types": ["obj", "tx", "titleOnly"]},
    "references": {"title": True, "body": True, "want_types": ["obj", "tx", "titleOnly"]},
    "appendix": {"title": True, "body": True, "want_types": ["obj", "tx"]},
}


def _local(tag: str) -> str:
    return tag.split("}")[-1] if "}" in tag else tag


def _ph_type(placeholder) -> str:
    value = str(placeholder.placeholder_format.type)
    return value.split(" ")[0]


def _ph_record(placeholder) -> dict:
    return {
        "idx": placeholder.placeholder_format.idx,
        "type": _ph_type(placeholder),
        "name": placeholder.name,
        "x_in": emu_to_in(placeholder.left),
        "y_in": emu_to_in(placeholder.top),
        "w_in": emu_to_in(placeholder.width),
        "h_in": emu_to_in(placeholder.height),
    }


def _explicit_geometry(placeholder) -> bool:
    sp_pr = placeholder._element.find(f"{P}spPr")
    return sp_pr is not None and sp_pr.find(f"{A}xfrm") is not None


def _txbody_insets(placeholder, defaults=(91440, 91440, 45720, 45720)) -> dict:
    left, right, top, bottom = defaults
    body_pr = placeholder._element.find(f".//{A}bodyPr")
    if body_pr is not None:
        left = int(body_pr.get("lIns", left))
        right = int(body_pr.get("rIns", right))
        top = int(body_pr.get("tIns", top))
        bottom = int(body_pr.get("bIns", bottom))
    return {"left": left, "right": right, "top": top, "bottom": bottom}


def _lvl_default_sz(lst_style_el, level: int) -> int | None:
    if lst_style_el is None:
        return None
    lvl = lst_style_el.find(f"{A}lvl{level + 1}pPr")
    if lvl is None:
        return None
    def_rpr = lvl.find(f"{A}defRPr")
    if def_rpr is None or def_rpr.get("sz") is None:
        return None
    return int(def_rpr.get("sz"))


def _master_styles(master) -> dict:
    """Effective sizes from p:txStyles (hundredths of a point)."""
    result = {"title": {}, "body": {}, "other": {}}
    tx_styles = master._element.find(f"{P}txStyles")
    if tx_styles is None:
        return result
    for kind, tag in (("title", "titleStyle"), ("body", "bodyStyle"), ("other", "otherStyle")):
        style = tx_styles.find(f"{P}{tag}")
        if style is None:
            continue
        for level in range(9):
            lvl = style.find(f"{A}lvl{level + 1}pPr")
            if lvl is None:
                continue
            info = {}
            def_rpr = lvl.find(f"{A}defRPr")
            if def_rpr is not None:
                if def_rpr.get("sz"):
                    info["size_pt"] = int(def_rpr.get("sz")) / 100.0
                if def_rpr.get("b"):
                    info["bold"] = def_rpr.get("b") in ("1", "true")
            spc_bef = lvl.find(f"{A}spcBef")
            if spc_bef is not None:
                pts = spc_bef.find(f"{A}spcPts")
                if pts is not None and pts.get("val"):
                    info["space_before_pt"] = int(pts.get("val")) / 100.0
            if lvl.get("marL"):
                info["marL_emu"] = int(lvl.get("marL"))
            if lvl.get("indent"):
                info["indent_emu"] = int(lvl.get("indent"))
            if info:
                result[kind][level] = info
    return result


def _theme_info(master) -> dict:
    theme_part = None
    for rel in master.part.rels.values():
        try:
            if "theme" in str(rel.target_part.partname):
                theme_part = rel.target_part
                break
        except AttributeError:
            continue
    if theme_part is None:
        return {"name": None, "fonts": {}, "colors": {}}
    root = etree.fromstring(theme_part.blob)
    theme_el = root.find(f"{A}theme")
    fonts = {}
    font_scheme = root.find(f".//{A}fontScheme")
    if font_scheme is not None:
        for group in ("majorFont", "minorFont"):
            group_el = font_scheme.find(f"{A}{group}")
            if group_el is None:
                continue
            prefix = "major" if group == "majorFont" else "minor"
            latin = group_el.find(f"{A}latin")
            ea = group_el.find(f"{A}ea")
            cs = group_el.find(f"{A}cs")
            fonts[prefix + "_latin"] = latin.get("typeface") if latin is not None else None
            fonts[prefix + "_ea"] = ea.get("typeface") if ea is not None else None
            fonts[prefix + "_cs"] = cs.get("typeface") if cs is not None else None
    colors = {}
    clr_scheme = root.find(f".//{A}clrScheme")
    if clr_scheme is not None:
        for child in clr_scheme:
            name = _local(child.tag)
            value = None
            for sub in child:
                value = sub.get("val") or sub.get("lastClr")
                if value:
                    break
            if value:
                colors[name] = value.upper()
    fmt = root.find(f".//{A}fmtScheme")
    return {
        "name": theme_el.get("name") if theme_el is not None else None,
        "fonts": fonts,
        "colors": colors,
        "has_fill_style_list": fmt is not None and fmt.find(f"{A}fillStyleLst") is not None,
    }


def _background_override(slide) -> bool:
    return slide._element.find(f"{P}cSld/{P}bg") is not None


def _show_master_shapes(slide_el) -> bool:
    value = slide_el.get("showMasterSp")
    return value is None or value in ("1", "true")


def _capabilities(layout, placeholders: list[dict]) -> dict:
    non_latent = [p for p in placeholders if p["type"] not in LATENT_TYPES]
    types = {p["type"] for p in non_latent}
    has_title = bool(types & TITLE_TYPES)
    has_body = bool(types & BODY_TYPES)
    has_picture = bool(types & PICTURE_TYPES)
    content_count = sum(1 for p in non_latent if p["type"] not in TITLE_TYPES)
    layout_type = (layout._element.get("type") or "").lower()
    name = (layout.name or "").lower()
    return {
        "has_title": has_title,
        "has_subtitle": "SUBTITLE" in types,
        "has_body": has_body,
        "has_picture": has_picture,
        "two_content": content_count >= 2,
        "content_count": content_count,
        "is_section": layout_type == "sechead" or "section" in name,
        "is_blank": content_count == 0,
        "is_title_only": has_title and content_count == 0,
    }


def _layout_type(layout) -> str:
    return (layout._element.get("type") or "").lower()


def _content_box(placeholders: list[dict], slide_w: float, slide_h: float, title_box: dict | None) -> dict:
    content = [p for p in placeholders if p["type"] not in LATENT_TYPES and p["type"] not in TITLE_TYPES
               and p["w_in"] > 0.2 and p["h_in"] > 0.2]
    if content:
        x0 = min(p["x_in"] for p in content)
        y0 = min(p["y_in"] for p in content)
        x1 = max(p["x_in"] + p["w_in"] for p in content)
        y1 = max(p["y_in"] + p["h_in"] for p in content)
        return {"x_in": round(x0, 4), "y_in": round(y0, 4),
                "w_in": round(x1 - x0, 4), "h_in": round(y1 - y0, 4)}
    top = (title_box["y_in"] + title_box["h_in"]) if title_box else slide_h * 0.18
    # Fallback layouts have no body placeholder to keep media clear of the footer.
    start = top + 0.10
    footer = min([p['y_in'] for p in placeholders if p['type'] in LATENT_TYPES and p['y_in'] > start] + [slide_h - 0.42])
    bottom = min(slide_h - 0.85, footer - 0.20)
    return {"x_in": round(slide_w * 0.06, 4), "y_in": round(top + 0.1, 4),
            "w_in": round(slide_w * 0.88, 4), "h_in": round(max(0.1, bottom - start), 4)}


def _score_layout(role: str, layout: dict) -> tuple[float, list[str]]:
    req = ROLE_REQUIREMENTS.get(role, {"title": True, "body": True})
    caps = layout["capabilities"]
    score = 0.0
    notes = []
    if req.get("title"):
        if caps["has_title"]:
            score += 25
            notes.append("has_title")
        else:
            score -= 30
            notes.append("missing_title")
    want_types = req.get("want_types", [])
    layout_type = layout["type"]
    if layout_type and layout_type in [w.lower() for w in want_types]:
        score += 35
        notes.append(f"type:{layout_type}")
    if req.get("body") and caps["has_body"]:
        score += 18
        notes.append("has_body")
    if req.get("two_content") and caps["two_content"]:
        score += 15
        notes.append("two_content")
    if req.get("figure_area"):
        if caps["has_picture"]:
            score += 30
            notes.append("has_picture_placeholder")
        elif caps["has_body"] or caps["has_title"]:
            score += 8
            notes.append("figure_via_content_box")
    if role == "cover" and caps["has_subtitle"]:
        score += 20
        notes.append("has_subtitle")
    if role == "cover" and layout_type == "title":
        score += 15
    if role == "section" and caps["is_section"]:
        score += 25
    if role in ("content", "outline", "conclusion", "references") and layout_type in ("obj", "tx"):
        score += 12
    if caps["is_blank"]:
        score -= 15
        notes.append("blank")
    for hint in req.get("name_hints", []):
        if hint and hint in layout["name"].lower():
            score += 10
            notes.append(f"name:{hint}")
    # Slight preference for earlier layouts when scores tie.
    score -= layout["global_index"] * 0.01
    return round(score, 3), notes


def profile_template(path: str | Path, detect_fonts: bool = True) -> dict:
    path = Path(path)
    prs = Presentation(str(path))
    slide_w = emu_to_in(prs.slide_width)
    slide_h = emu_to_in(prs.slide_height)
    font_files = installed_font_files() if detect_fonts else []

    masters = []
    layouts = []
    global_index = 0
    for m_index, master in enumerate(prs.slide_masters):
        theme = _theme_info(master)
        styles = _master_styles(master)
        master_ph = [_ph_record(p) for p in master.placeholders]
        masters.append({
            "index": m_index,
            "name": getattr(master, "name", None) or f"master-{m_index + 1}",
            "theme": theme,
            "styles": styles,
            "placeholders": master_ph,
            "show_master_shapes_default": _show_master_shapes(master._element),
        })
        for l_index, layout in enumerate(master.slide_layouts):
            placeholders = [_ph_record(p) for p in layout.placeholders]
            for record, ph in zip(placeholders, layout.placeholders):
                record["explicit_geometry"] = _explicit_geometry(ph)
                record["insets"] = _txbody_insets(ph)
            title_box = next((p for p in placeholders if p["type"] in TITLE_TYPES), None)
            caps = _capabilities(layout, placeholders)
            layouts.append({
                "global_index": global_index,
                "master_index": m_index,
                "local_index": l_index,
                "layout_id": f"m{m_index}l{l_index}",
                "name": layout.name,
                "type": _layout_type(layout),
                "show_master_shapes": _show_master_shapes(layout._element),
                "background_override": _background_override(layout),
                "placeholders": placeholders,
                "capabilities": caps,
                "title_box": title_box,
                "content_box": _content_box(placeholders, slide_w, slide_h, title_box),
                "latent_placeholders": [p for p in placeholders if p["type"] in LATENT_TYPES],
            })
            global_index += 1

    primary_theme = masters[0]["theme"] if masters else {"fonts": {}, "colors": {}}
    theme_fonts = primary_theme.get("fonts", {})
    font_report = {"installed_font_count": len(font_files), "theme": {}, "warnings": []}
    for key, family in theme_fonts.items():
        if not family:
            continue
        available = font_available(family, font_files)
        entry = {"family": family, "available": available, "fallback": fallback_chain(family)}
        font_report["theme"][key] = entry
        if available is False:
            font_report["warnings"].append(
                f"theme font {family!r} ({key}) not found in installed fonts; declared fallback: {entry['fallback']}"
            )

    colors = primary_theme.get("colors", {})
    contrast = {}
    for fg_key, bg_key in (("tx1", "bg1"), ("tx1", "bg2"), ("dk1", "lt1"), ("dk2", "lt2")):
        if fg_key in colors and bg_key in colors:
            contrast[f"{fg_key}_on_{bg_key}"] = contrast_ratio(colors[fg_key], colors[bg_key])

    role_map = {}
    for role in ROLE_REQUIREMENTS:
        scored = sorted(((_score_layout(role, item), item) for item in layouts),
                        key=lambda pair: pair[0][0], reverse=True)
        if not scored:
            continue
        best_score, best = scored[0]
        role_map[role] = {
            "layout_id": best["layout_id"],
            "layout_index": best["global_index"],
            "layout_name": best["name"],
            "layout_type": best["type"],
            "score": best_score[0],
            "reasons": best_score[1],
            "fallback": not best["capabilities"]["has_title"],
            "alternatives": [
                {"layout_id": cand["layout_id"], "name": cand["name"], "score": score[0]}
                for score, cand in scored[1:4]
            ],
        }

    warnings = []
    if not any(item["capabilities"]["has_title"] for item in layouts):
        warnings.append("template has no layout with a title placeholder; titles will be synthesized")
    if not any(item["capabilities"]["has_body"] for item in layouts):
        warnings.append("template has no body/content placeholder; body text will be synthesized")
    if not any(item["capabilities"]["has_picture"] for item in layouts):
        warnings.append("template has no picture placeholder; figures will use the content box")
    if len(prs.slides) > 0:
        warnings.append(f"template contains {len(prs.slides)} pre-existing slide(s); they will be removed before building")
    if slide_w <= 0 or slide_h <= 0:
        warnings.append("template has no usable slide size")
    warnings.extend(font_report["warnings"])

    return {
        "file": {"name": path.name, "size": path.stat().st_size, "sha256": sha256_file(path)},
        "slide_size": {"width_in": slide_w, "height_in": slide_h,
                       "aspect": round(slide_w / slide_h, 4) if slide_h else None},
        "slide_count_in_template": len(prs.slides),
        "masters": masters,
        "layouts": layouts,
        "theme": {"name": primary_theme.get("name"), "fonts": theme_fonts,
                  "colors": colors, "contrast": contrast},
        "fonts": font_report,
        "role_map": role_map,
        "warnings": warnings,
    }


def resolve_inherited_size(master_styles: dict, layout_placeholder_el, kind: str, level: int = 0) -> float:
    """Size in points: layout lstStyle override, then master style, then default."""
    layout_tx = layout_placeholder_el.find(f".//{A}txBody") if layout_placeholder_el is not None else None
    if layout_tx is not None:
        lst = layout_tx.find(f"{A}lstStyle")
        sz = _lvl_default_sz(lst, level)
        if sz:
            return sz / 100.0
    style = master_styles.get(kind, {}).get(level)
    if style and style.get("size_pt"):
        return float(style["size_pt"])
    defaults = {"title": 32.0, "body": 20.0, "other": 18.0}
    return defaults.get(kind, 18.0)


def type_ladder(profile: dict) -> dict:
    """Derive an explainable type ladder from the template's inherited sizes."""
    master_styles = profile["masters"][0]["styles"] if profile.get("masters") else {}
    base_title = float(master_styles.get("title", {}).get(0, {}).get("size_pt") or 32.0)
    base_body = float(master_styles.get("body", {}).get(0, {}).get("size_pt") or 20.0)
    return {
        "base_title_pt": base_title,
        "base_body_pt": base_body,
        "cover_title": round(clamp(base_title * 0.95, 28, 40), 1),
        "section_title": round(clamp(base_title * 0.85, 26, 36), 1),
        "content_title": round(clamp(base_title * 0.68, 22, 30), 1),
        "body_l1": round(clamp(base_body * 0.625, 14, 20), 1),
        "body_l2": round(clamp(base_body * 0.625 - 2, 12.5, 18), 1),
        "body_l3": round(clamp(base_body * 0.625 - 4, 11.5, 16), 1),
        "takeaway": round(clamp(base_body * 0.55, 13, 16), 1),
        "caption": round(clamp(base_body * 0.42, 10, 13), 1),
        "footnote": 10.0,
        "min_title": 22.0,
        "min_body": 14.0,
        "min_caption": 10.0,
    }


def summarize_template(profile: dict) -> list[str]:
    lines = [
        f"slide size: {profile['slide_size']['width_in']} x {profile['slide_size']['height_in']} in",
        f"masters: {len(profile['masters'])}, layouts: {len(profile['layouts'])}",
    ]
    for layout in profile["layouts"]:
        caps = layout["capabilities"]
        tags = [k for k in ("has_title", "has_body", "has_picture", "two_content", "is_section", "is_blank") if caps.get(k)]
        lines.append(f"  [{layout['layout_id']}] {layout['name']!r} type={layout['type'] or '-'} -> {', '.join(tags) or 'no content'}")
    return lines
