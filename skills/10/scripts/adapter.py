"""Native template migration. Account for each source slide, shape, and speaker note."""

import sys

sys.dont_write_bytecode = True
from copy import deepcopy
from functools import partial
import hashlib, io, re
from evidence import source
import native_deck as nd

REL = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
_A_NS = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
_P_NS = "{http://schemas.openxmlformats.org/presentationml/2006/main}"


def _theme_color_map(slide):
    """Extract master theme <a:clrScheme> RGB map and <p:clrMap> aliases without external deps."""
    colors = {
        "dk1": (0, 0, 0),
        "lt1": (255, 255, 255),
        "dk2": (31, 73, 125),
        "lt2": (238, 236, 225),
    }
    try:
        master = slide.slide_layout.slide_master
        for rel in master.part.rels.values():
            if not rel.is_external and rel.reltype.endswith("/theme"):
                from xml.etree import ElementTree as ET
                theme_root = ET.fromstring(rel.target_part.blob)
                scheme = theme_root.find(f".//{_A_NS}clrScheme")
                if scheme is not None:
                    for child in scheme:
                        key = child.tag.split("}")[-1]
                        srgb = child.find(f"{_A_NS}srgbClr")
                        sys_c = child.find(f"{_A_NS}sysClr")
                        hx = None
                        if srgb is not None and srgb.get("val"):
                            hx = srgb.get("val")
                        elif sys_c is not None and sys_c.get("lastClr"):
                            hx = sys_c.get("lastClr")
                        if hx and len(hx) == 6:
                            colors[key] = (int(hx[0:2], 16), int(hx[2:4], 16), int(hx[4:6], 16))
                break
        cmap = master._element.find(f"{_P_NS}clrMap")
        if cmap is not None:
            for alias, target in cmap.attrib.items():
                if target in colors:
                    colors[alias] = colors[target]
        layout_ov = slide.slide_layout._element.find(f".//{_P_NS}clrMapOvr/{_A_NS}overrideClrMapping")
        if layout_ov is not None:
            for alias, target in layout_ov.attrib.items():
                if target in colors:
                    colors[alias] = colors[target]
    except Exception:
        pass
    colors.setdefault("bg1", colors["lt1"])
    colors.setdefault("tx1", colors["dk1"])
    colors.setdefault("bg2", colors["lt2"])
    colors.setdefault("tx2", colors["dk2"])
    return colors


def _apply_color_mods(rgb, el):
    r, g, b = rgb
    for child in el:
        tag = child.tag.split("}")[-1]
        val_s = child.get("val")
        if not val_s:
            continue
        try:
            f = int(val_s) / 100000.0
        except ValueError:
            continue
        if tag == "lumMod":
            r, g, b = r * f, g * f, b * f
        elif tag == "lumOff":
            r, g, b = r + 255.0 * f, g + 255.0 * f, b + 255.0 * f
        elif tag == "tint":
            r, g, b = r * f + 255.0 * (1.0 - f), g * f + 255.0 * (1.0 - f), b * f + 255.0 * (1.0 - f)
        elif tag == "shade":
            r, g, b = r * f, g * f, b * f
    return (max(0, min(255, round(r))), max(0, min(255, round(g))), max(0, min(255, round(b))))


def _extract_fill_rgb(container_el, theme_map):
    if container_el is None:
        return None
    if container_el.find(f"{_A_NS}noFill") is not None:
        return None
    sf = container_el.find(f"{_A_NS}solidFill")
    if sf is not None:
        srgb = sf.find(f"{_A_NS}srgbClr")
        if srgb is not None and srgb.get("val") and len(srgb.get("val")) == 6:
            hx = srgb.get("val")
            return _apply_color_mods((int(hx[0:2], 16), int(hx[2:4], 16), int(hx[4:6], 16)), srgb)
        sc = sf.find(f"{_A_NS}schemeClr")
        if sc is not None and sc.get("val") in theme_map:
            return _apply_color_mods(theme_map[sc.get("val")], sc)
    gf = container_el.find(f"{_A_NS}gradFill")
    if gf is not None:
        stops = []
        for gs in gf.findall(f".//{_A_NS}gs"):
            srgb = gs.find(f"{_A_NS}srgbClr")
            sc = gs.find(f"{_A_NS}schemeClr")
            if srgb is not None and srgb.get("val") and len(srgb.get("val")) == 6:
                hx = srgb.get("val")
                stops.append(_apply_color_mods((int(hx[0:2], 16), int(hx[2:4], 16), int(hx[4:6], 16)), srgb))
            elif sc is not None and sc.get("val") in theme_map:
                stops.append(_apply_color_mods(theme_map[sc.get("val")], sc))
        if stops:
            return tuple(round(sum(c[i] for c in stops) / len(stops)) for i in range(3))
    return None


def _resolve_slide_bg_rgb(slide, theme_map):
    """Resolve explicit slide/layout/master solid or gradient background RGB.
    Returns None when an opaque picture/pattern background (<a:blipFill>/<a:pattFill>) is active
    so contrast adaptation never blindly flips text over an unknown photographic backdrop."""
    for layer in (slide, slide.slide_layout, slide.slide_layout.slide_master):
        cSld = layer._element.find(f"{_P_NS}cSld")
        if cSld is None:
            continue
        bg = cSld.find(f"{_P_NS}bg")
        if bg is None:
            continue
        bgPr = bg.find(f"{_P_NS}bgPr")
        if bgPr is not None:
            if bgPr.find(f"{_A_NS}blipFill") is not None or bgPr.find(f"{_A_NS}pattFill") is not None:
                return None
            rgb = _extract_fill_rgb(bgPr, theme_map)
            if rgb is not None:
                return rgb
        bgRef = bg.find(f"{_P_NS}bgRef")
        if bgRef is not None:
            srgb = bgRef.find(f"{_A_NS}srgbClr")
            if srgb is not None and srgb.get("val") and len(srgb.get("val")) == 6:
                hx = srgb.get("val")
                return _apply_color_mods((int(hx[0:2], 16), int(hx[2:4], 16), int(hx[4:6], 16)), srgb)
            sc = bgRef.find(f"{_A_NS}schemeClr")
            if sc is not None and sc.get("val") in theme_map:
                return _apply_color_mods(theme_map[sc.get("val")], sc)
    return theme_map.get("bg1", (255, 255, 255))


def _extract_shape_own_bg(slide, shape, theme_map):
    """Extract a shape's own effective background fill (spPr -> p:style/fillRef -> layout placeholder spPr).
    Returns ('image', None) if the shape carries its own picture/pattern fill, else (source, rgb_or_None)."""
    spPr = shape._element.find(f"{_P_NS}spPr")
    if spPr is not None:
        if spPr.find(f"{_A_NS}noFill") is not None:
            return None, None
        if spPr.find(f"{_A_NS}blipFill") is not None or spPr.find(f"{_A_NS}pattFill") is not None:
            return "image_fill", None
        own_rgb = _extract_fill_rgb(spPr, theme_map)
        if own_rgb is not None:
            return "shape_fill", own_rgb
    style_el = shape._element.find(f"{_P_NS}style")
    if style_el is not None:
        fill_ref = style_el.find(f"{_A_NS}fillRef")
        if fill_ref is not None and str(fill_ref.get("idx", "0")) not in ("0", ""):
            srgb = fill_ref.find(f"{_A_NS}srgbClr")
            if srgb is not None and srgb.get("val") and len(srgb.get("val")) == 6:
                hx = srgb.get("val")
                return "style_fill", _apply_color_mods((int(hx[0:2], 16), int(hx[2:4], 16), int(hx[4:6], 16)), srgb)
            sc = fill_ref.find(f"{_A_NS}schemeClr")
            if sc is not None and sc.get("val") in theme_map:
                return "style_fill", _apply_color_mods(theme_map[sc.get("val")], sc)
    if getattr(shape, "is_placeholder", False):
        try:
            pidx = shape.placeholder_format.idx
            for ph in slide.slide_layout.placeholders:
                if ph.placeholder_format.idx == pidx:
                    ph_sp = ph._element.find(f"{_P_NS}spPr")
                    if ph_sp is not None:
                        if ph_sp.find(f"{_A_NS}blipFill") is not None:
                            return "image_fill", None
                        ph_rgb = _extract_fill_rgb(ph_sp, theme_map)
                        if ph_rgb is not None:
                            return "layout_placeholder_fill", ph_rgb
                    break
        except Exception:
            pass
    return None, None


def _find_enclosing_card_bg(slide, container_shapes, target_shape, theme_map):
    """If a transparent textbox sits on top of an earlier filled card/rectangle (in the same slide or group),
    return that card's fill RGB so dark text on a white card over a dark master is never inverted."""
    try:
        tx, ty, tw, th = nd.bounds(target_shape)
    except Exception:
        return None, None
    if tw <= 0 or th <= 0:
        return None, None
    t_area = float(tw * th)
    found_src, found_rgb = None, None
    for cand in container_shapes:
        if cand is target_shape or getattr(cand, "shape_id", None) == getattr(target_shape, "shape_id", None):
            break
        if getattr(cand, "shape_type", None) == 6:
            continue
        try:
            cx, cy, cw, ch = nd.bounds(cand)
        except Exception:
            continue
        if cw <= 0 or ch <= 0:
            continue
        ox = max(0, min(tx + tw, cx + cw) - max(tx, cx))
        oy = max(0, min(ty + th, cy + ch) - max(ty, cy))
        if (ox * oy) / t_area < 0.70:
            continue
        src, rgb = _extract_shape_own_bg(slide, cand, theme_map)
        if src == "image_fill":
            found_src, found_rgb = "enclosing_image_fill", None
        elif rgb is not None:
            found_src, found_rgb = "enclosing_card_fill", rgb
    return found_src, found_rgb


def _rel_luminance(rgb):
    def _lin(c):
        s = c / 255.0
        return s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4
    return 0.2126 * _lin(rgb[0]) + 0.7152 * _lin(rgb[1]) + 0.0722 * _lin(rgb[2])


def _contrast_ratio(rgb1, rgb2):
    l1, l2 = _rel_luminance(rgb1), _rel_luminance(rgb2)
    hi, lo = max(l1, l2), min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)


def _rgb_hex(rgb):
    return f"#{rgb[0]:02X}{rgb[1]:02X}{rgb[2]:02X}"


def _resolve_inherited_text_rgb(slide, shape, para, theme_map):
    """Resolve inherited text color from layout placeholder lstStyle, master txStyles, or shape fontRef."""
    lvl = max(1, min(9, int(getattr(para, "level", 0) or 0) + 1))
    lvl_tag = f"{_A_NS}lvl{lvl}pPr"
    if getattr(shape, "is_placeholder", False):
        try:
            pidx = shape.placeholder_format.idx
            ptype = int(shape.placeholder_format.type)
            for ph in slide.slide_layout.placeholders:
                if ph.placeholder_format.idx == pidx:
                    lst = ph._element.find(f".//{_A_NS}lstStyle")
                    if lst is not None:
                        lp = lst.find(lvl_tag)
                        if lp is None:
                            lp = lst.find(f"{_A_NS}defPPr")
                        if lp is not None:
                            rgb = _extract_fill_rgb(lp.find(f"{_A_NS}defRPr"), theme_map)
                            if rgb is not None:
                                return rgb
                    break
            tx_styles = slide.slide_layout.slide_master._element.find(f"{_P_NS}txStyles")
            if tx_styles is not None:
                style_name = "titleStyle" if ptype in (1, 3) else "bodyStyle"
                st_el = tx_styles.find(f"{_P_NS}{style_name}")
                if st_el is not None:
                    lp = st_el.find(lvl_tag)
                    if lp is None:
                        lp = st_el.find(f"{_A_NS}defPPr")
                    if lp is not None:
                        rgb = _extract_fill_rgb(lp.find(f"{_A_NS}defRPr"), theme_map)
                        if rgb is not None:
                            return rgb
        except Exception:
            pass
    style_el = shape._element.find(f"{_P_NS}style")
    if style_el is not None:
        font_ref = style_el.find(f"{_A_NS}fontRef")
        if font_ref is not None:
            srgb = font_ref.find(f"{_A_NS}srgbClr")
            if srgb is not None and srgb.get("val") and len(srgb.get("val")) == 6:
                hx = srgb.get("val")
                return _apply_color_mods((int(hx[0:2], 16), int(hx[2:4], 16), int(hx[4:6], 16)), srgb)
            sc = font_ref.find(f"{_A_NS}schemeClr")
            if sc is not None and sc.get("val") in theme_map:
                return _apply_color_mods(theme_map[sc.get("val")], sc)
    return None


def _layout_placeholder_has_explicit_fill(slide, shape):
    if not getattr(shape, "is_placeholder", False):
        return False
    try:
        pidx = shape.placeholder_format.idx
        for ph in slide.slide_layout.placeholders:
            if ph.placeholder_format.idx == pidx:
                if ph._element.xpath(".//a:lstStyle//a:solidFill|.//a:defRPr/a:solidFill"):
                    return True
    except Exception:
        pass
    return False


def adapt_text_contrast(
    slide,
    shape,
    slide_bg_rgb,
    theme_map,
    slide_number=None,
    min_ratio=3.0,
    sibling_shapes=None,
):
    """Ensure migrated text retains readable WCAG contrast (>=3.0) against its effective backdrop.

    Respects:
      1) shape's own solid/gradient/style/placeholder fill,
      2) enclosing filled card shapes behind a transparent textbox (on the slide or inside a group),
      3) master txStyles & layout placeholder inherited text colors,
      4) opaque picture backgrounds (<a:blipFill>, skipping blind flipping when backdrop is unknown).
    Non-blocking; returns audit records.
    """
    try:
        from pptx.dml.color import RGBColor
    except ImportError:
        return []
    records = []
    if getattr(shape, "shape_type", None) == 6:
        group_children = list(shape.shapes)
        for child in group_children:
            records.extend(
                adapt_text_contrast(
                    slide,
                    child,
                    slide_bg_rgb,
                    theme_map,
                    slide_number=slide_number,
                    min_ratio=min_ratio,
                    sibling_shapes=group_children,
                )
            )
        return records
    if getattr(shape, "has_table", False):
        if slide_bg_rgb is None:
            return records
        bg_lum = _rel_luminance(slide_bg_rgb)
        is_dark_bg = bg_lum < 0.25
        target_rgb = (255, 255, 255) if is_dark_bg else (30, 41, 59)
        if _contrast_ratio(target_rgb, slide_bg_rgb) < min_ratio:
            target_rgb = (
                (255, 255, 255)
                if _contrast_ratio((255, 255, 255), slide_bg_rgb) >= _contrast_ratio((0, 0, 0), slide_bg_rgb)
                else (0, 0, 0)
            )
        default_tx = theme_map.get("tx1", (0, 0, 0))
        adapted_cells = 0
        for row in shape.table.rows:
            for cell in row.cells:
                if cell.is_spanned or not cell.text.strip():
                    continue
                tcPr = cell._tc.find(f"{_A_NS}tcPr")
                if tcPr is not None and (
                    tcPr.find(f"{_A_NS}solidFill") is not None
                    or tcPr.find(f"{_A_NS}gradFill") is not None
                    or tcPr.find(f"{_A_NS}blipFill") is not None
                ):
                    continue
                for para in cell.text_frame.paragraphs:
                    for run in para.runs:
                        if not run.text.strip():
                            continue
                        rPr = run._r.find(f"{_A_NS}rPr")
                        fg = _extract_fill_rgb(rPr, theme_map) or default_tx
                        if _contrast_ratio(fg, slide_bg_rgb) < min_ratio:
                            run.font.color.rgb = RGBColor(*target_rgb)
                            adapted_cells += 1
        if adapted_cells:
            records.append(
                {
                    "slide_number": slide_number,
                    "shape_id": shape.shape_id,
                    "shape_name": shape.name,
                    "backdrop_source": "slide_background_transparent_table",
                    "backdrop_hex": _rgb_hex(slide_bg_rgb),
                    "target_fg_hex": _rgb_hex(target_rgb),
                    "adapted_runs": adapted_cells,
                }
            )
        return records
    if not getattr(shape, "has_text_frame", False) or not shape.text.strip():
        return records

    own_src, own_bg = _extract_shape_own_bg(slide, shape, theme_map)
    if own_src == "image_fill":
        return records
    card_src, card_bg = (None, None)
    if own_bg is None:
        search_pool = sibling_shapes if sibling_shapes is not None else list(slide.shapes)
        card_src, card_bg = _find_enclosing_card_bg(slide, search_pool, shape, theme_map)
        if card_src == "enclosing_image_fill":
            return records
    if own_bg is not None:
        backdrop, backdrop_source = own_bg, own_src or "shape_fill"
    elif card_bg is not None:
        backdrop, backdrop_source = card_bg, card_src or "enclosing_card_fill"
    elif slide_bg_rgb is not None:
        backdrop, backdrop_source = slide_bg_rgb, "slide_background"
    else:
        # Photographic/unknown slide backdrop without local card fill: never blindly invert text.
        return records

    bg_lum = _rel_luminance(backdrop)
    is_dark_bg = bg_lum < 0.25
    target_rgb = (255, 255, 255) if is_dark_bg else (30, 41, 59)
    if _contrast_ratio(target_rgb, backdrop) < min_ratio:
        target_rgb = (
            (255, 255, 255)
            if _contrast_ratio((255, 255, 255), backdrop) >= _contrast_ratio((0, 0, 0), backdrop)
            else (0, 0, 0)
        )
    default_tx = theme_map.get("tx1", (0, 0, 0))
    inherits_styled_ph = _layout_placeholder_has_explicit_fill(slide, shape)
    adapted_runs = 0
    first_before = None
    first_cr_before = None
    for para in shape.text_frame.paragraphs:
        pPr = para._p.find(f"{_A_NS}pPr")
        para_rgb = _extract_fill_rgb(pPr.find(f"{_A_NS}defRPr") if pPr is not None else None, theme_map)
        inherited_rgb = _resolve_inherited_text_rgb(slide, shape, para, theme_map)
        for run in para.runs:
            if not (run.text or "").strip():
                continue
            rPr = run._r.find(f"{_A_NS}rPr")
            run_rgb = _extract_fill_rgb(rPr, theme_map)
            eff_rgb = run_rgb or para_rgb
            if eff_rgb is None:
                if inherits_styled_ph and own_bg is None and card_bg is None:
                    continue
                if inherited_rgb is not None:
                    if _contrast_ratio(inherited_rgb, backdrop) >= min_ratio:
                        continue
                    eff_rgb = inherited_rgb
                else:
                    eff_rgb = default_tx
            cr = _contrast_ratio(eff_rgb, backdrop)
            if cr < min_ratio:
                run.font.color.rgb = RGBColor(*target_rgb)
                if first_before is None:
                    first_before = eff_rgb
                    first_cr_before = cr
                adapted_runs += 1
    if adapted_runs:
        records.append(
            {
                "slide": slide_number,
                "shape_id": shape.shape_id,
                "shape_name": shape.name,
                "backdrop_source": backdrop_source,
                "backdrop_rgb": _rgb_hex(backdrop),
                "before_rgb": _rgb_hex(first_before),
                "after_rgb": _rgb_hex(target_rgb),
                "contrast_before": round(first_cr_before, 2),
                "contrast_after": round(_contrast_ratio(target_rgb, backdrop), 2),
                "runs_adapted": adapted_runs,
            }
        )
    return records


def seed(spec, decks, order):
    files = [d["source_rel"] for d in decks]
    template = order.get("template_rel") or next(
        (f for f in files if re.search("template|模板|母版", f, re.I)), ""
    )
    if not template and len(files) == 2:
        starters = [
            f for f in files if re.search("starting|draft|source|original|原稿|初稿|旧稿", f, re.I)
        ]
        if len(starters) == 1:
            template = next(f for f in files if f != starters[0])
    if len(files) == 1 and not template:
        template = files[0]
    candidates = [f for f in files if f != template]
    original = order.get("starting_deck_rel") or (
        candidates[0] if len(candidates) == 1 and template else ""
    )
    spec.update(mode="from_template", template_rel=template, starting_deck_rel=original)
    if original:
        count = next((d["slide_count"] for d in decks if d["source_rel"] == original), 0)
        spec.update(
            slides=[{"slide_number": n, "source_slide": n} for n in range(1, count + 1)],
            slide_count_target=order.get("slide_count_target", count),
        )


def prepare(spec, root):
    if spec["mode"] == "adapt_existing":
        spec["placement"] = "uniform"
        spec["mode"] = "migrate_from_starting"
    if spec["mode"] == "migrate_from_starting":
        if not spec.get("starting_deck_rel"):
            raise ValueError("Give starting_deck_rel")
        spec["mode"] = "from_template"
    if spec["mode"] != "from_template":
        raise ValueError("Use from_template for this adapter")
    src = spec.get("starting_deck_rel")
    if not src:
        if any("source_slide" in s for s in spec["slides"]):
            raise ValueError("Give starting_deck_rel")
        return
    try:
        from pptx import Presentation
    except ImportError as exc:
        raise RuntimeError(
            "Install python-pptx and Pillow for native presentation files. Missing module: "
            + str(exc.name)
        ) from exc
    if not spec.get("template_rel") or source(root, src) == source(root, spec["template_rel"]):
        raise ValueError("Supply a separate target template")
    orig = Presentation(str(source(root, src)))
    n = len(orig.slides)
    auto_migrated = not spec["slides"]
    if auto_migrated:
        spec["slides"] = [{"source_slide": i + 1} for i in range(n)]
    indices = []
    for j, s in enumerate(spec["slides"], 1):
        s.setdefault("slide_number", j)
        k = s.get("source_slide", j)
        if type(k) != int or not 1 <= k <= n:
            raise ValueError(f"p{j}: bad source_slide {k}")
        if spec.get("placement") == "uniform":
            # Speaker notes must come from the source page, never a summary in the plan.
            s.pop("speaker_notes",None)
            requested=(spec.get("layout_map") or {}).get(str(j))
            if requested is not None:
                s.setdefault("layout_index",requested)
        for harmless_key in ("edit_reason", "verified_metrics", "action", "notes", "keep_notes", "caption"):
            s.pop(harmless_key, None)
        unexpected = set(s) - {
            "slide_number",
            "source_slide",
            "slots",
            "master_index",
            "layout_index",
            "layout_name",
            "narrative_role",
            "seconds",
            "source_anchors",
            "uncertainty_note",
            "title",
            "title_shape_id",
            "lock_size_ids",
            "title_min_pt",
            "body_min_pt",
            "table_header_min_pt",
        }
        if unexpected:
            raise ValueError(
                f"p{j}: migration reads source content directly. Remove {sorted(unexpected)}"
            )
        old = orig.slides[k - 1]
        title = old.shapes.title
        if "title_shape_id" in s:
            title = nd.shape_by_id(old, s["title_shape_id"])
            if not title.has_text_frame:
                raise ValueError("title_shape_id must refer to text")
        actual = title.text if title is not None else ""
        if "title" in s and " ".join(str(s["title"]).split()) != " ".join(actual.split()):
            raise ValueError("A migrated title must match the original")
        s.update(source_slide=k, title=actual)
        s.setdefault("narrative_role", "migration")
        indices.append(k)
    if sorted(indices) != list(range(1, n + 1)):
        raise ValueError("Map each input slide exactly once")
    if not spec.get("slide_count_target") or auto_migrated:
        spec["slide_count_target"] = n


def mapped_rel(src, dest, rid, slide_map=None):
    try:
        from pptx.opc.constants import RELATIONSHIP_TYPE as RT
        from pptx.parts.chart import ChartPart
        from pptx.opc.package import Part
    except ImportError as exc:
        raise RuntimeError(
            "Install python-pptx and Pillow for native presentation files. Missing module: "
            + str(exc.name)
        ) from exc
    rel = src.rels[rid]
    if rel.is_external:
        if rel.reltype != RT.HYPERLINK:
            raise ValueError("Linked media needs an embedded copy")
        return dest.relate_to(rel.target_ref, rel.reltype, True)
    part = rel.target_part
    if rel.reltype == RT.SLIDE:
        if not slide_map or part not in slide_map:
            raise ValueError("Internal link points outside the mapped slide set")
        return dest.relate_to(slide_map[part], RT.SLIDE)
    if rel.reltype == RT.IMAGE:
        return dest.get_or_add_image_part(io.BytesIO(part.blob))[1]
    if rel.reltype != RT.CHART:
        raise ValueError("Review relationship " + rel.reltype.rsplit("/", 1)[-1])
    pkg = dest.package
    clone = ChartPart.load(
        pkg.next_partname(ChartPart.partname_template), part.content_type, pkg, part.blob
    )
    new_id = dest.relate_to(clone, rel.reltype)
    ids = {}
    for sub in part.rels.values():
        if sub.is_external or len(sub.target_part.rels):
            raise ValueError("Review external or nested chart dependencies")
        child = sub.target_part
        stem, extension = str(child.partname).rsplit(".", 1)
        template = stem.rstrip("0123456789") + "%d." + extension
        copy = Part.load(pkg.next_partname(template), child.content_type, pkg, child.blob)
        ids[sub.rId] = clone.relate_to(copy, sub.reltype)
    for el in clone._element.iter():
        for a, v in list(el.attrib.items()):
            if a.startswith(REL):
                el.set(a, ids[v])
    return new_id


def rebind(element, old, new, slide_map=None):
    memo = {}
    for node in element.iter():
        for attr, val in list(node.attrib.items()):
            if attr.startswith(REL) and val:
                if val not in memo:
                    memo[val] = mapped_rel(old.part, new.part, val, slide_map)
                node.set(attr, memo[val])


def transfer_text(old, new, source_shape, target, bind=rebind):
    # Keep levels, math runs, links, emphasis and superscripts. Inherit destination fonts.
    copy = deepcopy(source_shape.text_frame._txBody)
    bind(copy, old, new)
    target_props = target._element.xpath("./p:nvSpPr/p:cNvPr")
    if target_props:
        for action in source_shape._element.xpath("./p:nvSpPr/p:cNvPr/a:hlinkClick|./p:nvSpPr/p:cNvPr/a:hlinkHover"):
            link = deepcopy(action)
            bind(link, old, new)
            target_props[0].insert_element_before(link, "a:extLst")
    for node in copy.xpath(".//a:rPr|.//a:defRPr|.//a:endParaRPr"):
        for el in list(node):
            if el.tag.split("}")[-1] in ("latin", "ea", "cs", "solidFill", "gradFill"):
                node.remove(el)
        if target.is_placeholder:
            if source_shape.is_placeholder or role(target) in (1, 3):
                node.attrib.pop("sz", None)
            elif node.get("sz") and not 1500 <= int(node.get("sz")) <= 2800:
                node.attrib.pop("sz", None)
    try:
        from pptx.oxml.xmlchemy import OxmlElement
    except ImportError as exc:
        raise RuntimeError(
            "Install python-pptx and Pillow for native presentation files. Missing module: "
            + str(exc.name)
        ) from exc
    for para in copy.xpath("./a:p"):
        props = para.get_or_add_pPr()
        props.set("latinLnBrk", "0")
        # A free text box has no implicit list style. Keep that distinction in a content placeholder.
        if not source_shape.is_placeholder and not any(
            props.xpath("./a:buAutoNum|./a:buChar|./a:buBlip|./a:buNone")
        ):
            props.set("marL", "0")
            props.set("indent", "0")
            props.insert_element_before(OxmlElement("a:buNone"), "a:tabLst", "a:defRPr", "a:extLst")
    body = target.text_frame._txBody
    for p in body.xpath("./a:p"):
        body.remove(p)
    for p in copy.xpath("./a:p"):
        body.append(p)
    if target.is_placeholder and role(target) in (2, 4, 7):
        target.text_frame.word_wrap = True
        if not source_shape.is_placeholder and len(source_shape.text) < 120:
            try:
                from pptx.enum.text import MSO_ANCHOR
            except ImportError as exc:
                raise RuntimeError(
                    "Install python-pptx and Pillow for native presentation files. Missing module: "
                    + str(exc.name)
                ) from exc
            target.text_frame.vertical_anchor = MSO_ANCHOR.MIDDLE
    if not target.is_placeholder:
        try:
            from pptx.util import Pt
        except ImportError as exc:
            raise RuntimeError(
                "Install python-pptx and Pillow for native presentation files. Missing module: "
                + str(exc.name)
            ) from exc
        target.text_frame.word_wrap = True
        inferred_pt = 16.0
        try:
            master_el = new.slide_layout.slide_master._element
            b_nodes = master_el.xpath(".//p:txStyles/p:bodyStyle/a:lvl1pPr/a:defRPr/@sz")
            if b_nodes:
                cand_pt = int(b_nodes[0]) / 100.0
                if 13.0 <= cand_pt <= 20.0:
                    inferred_pt = cand_pt
        except Exception:
            pass
        for p in target.text_frame.paragraphs:
            if not p.font.size:
                p.font.size = Pt(inferred_pt)


def signature(sh, slide_map=None):
    data = nd.describe(sh)
    out = {k: data[k] for k in ("text", "cells", "image_sha256", "crop", "chart") if k in data}
    if sh.has_table:
        out["merges"] = [
            (r, c, cell.span_height, cell.span_width)
            for r, row in enumerate(sh.table.rows)
            for c, cell in enumerate(row.cells)
            if cell.is_merge_origin
        ]
    links = []
    for node in sh._element.xpath(".//a:hlinkClick|.//a:hlinkHover|.//a:hlinkMouseOver"):
        rid = node.get(REL + "id")
        target = ""
        if rid and rid in sh.part.rels:
            rel = sh.part.rels[rid]
            if rel.is_external:
                target = rel.target_ref
            else:
                part = rel.target_part
                target = str((slide_map or {}).get(part, part).partname)
        links.append(dict(kind=node.tag.split("}")[-1], action=node.get("action", ""), target=target))
    if links:
        out["link_actions"] = links
    if sh.has_text_frame:
        out["links"] = [link["target"] for link in links if link["kind"] == "hlinkClick" and link["target"]]
    if sh.has_chart:
        from xml.etree.ElementTree import canonicalize

        node = deepcopy(sh.chart.part._element)
        for el in node.iter():
            for a, rid in list(el.attrib.items()):
                if a.startswith(REL):
                    rel = sh.chart.part.rels[rid]
                    token = (
                        rel.target_ref
                        if rel.is_external
                        else hashlib.sha256(rel.target_part.blob).hexdigest()
                    )
                    el.set(a, token)
        out["chart_hash"] = hashlib.sha256(canonicalize(node.xml).encode()).hexdigest()
        out["workbooks"] = sorted(
            hashlib.sha256(r.target_part.blob).hexdigest()
            for r in sh.chart.part.rels.values()
            if not r.is_external and r.reltype.endswith("/package")
        )
        out["chart_text"] = list(sh.chart.part._element.xpath(".//a:t/text()"))
    if sh.shape_type == 6:
        out["children"] = [signature(c, slide_map) for c in sh.shapes]
    return out


def cloned_shape(old, new, sh, area, bind=rebind):
    xml = deepcopy(sh._element)
    bind(xml, old, new)
    for ph in xml.xpath(".//p:ph"):
        ph.getparent().remove(ph)
    start = new.shapes._next_shape_id
    ids = {}
    for i, node in enumerate(xml.xpath(".//p:cNvPr")):
        ids[node.get("id")] = str(start + i)
        node.set("id", str(start + i))
    for node in xml.xpath(".//a:stCxn|.//a:endCxn"):
        if node.get("id") not in ids:
            raise ValueError("A connector spans separate objects. Group the diagram before transfer")
        node.set("id", ids[node.get("id")])
    new.shapes._spTree.insert_element_before(xml, "p:extLst")
    obj = new.shapes[-1]
    x, y, w, h = area
    scale_factor = 1.0
    if nd.is_picture(sh) or sh.shape_type == 6 or (not sh.has_chart and not sh.has_table):
        if not sh.width or not sh.height:
            raise ValueError("Use a group for zero-width or zero-height geometry")
        scale = min(w / sh.width, h / sh.height)
        scale_factor = scale
        a, b = round(sh.width * scale), round(sh.height * scale)
        x, y, w, h = x + (w - a) // 2, y + (h - b) // 2, a, b
    if sh.has_table:
        if sh.width:
            scale_factor = min(1.0, w / sh.width)
        # Fit the grid in its column without inflating short tables to full slide height.
        natural = max(sh.height, round(len(sh.table.rows) * 0.4 * 914400))
        y += max(0, h - natural) // 2
        h = min(h, natural)
        for cells, attr, extent in [(obj.table.rows, "height", h), (obj.table.columns, "width", w)]:
            sizes = [max(1, int(getattr(c, attr) or 0)) for c in cells]
            tot = sum(sizes) or 1
            pos = 0
            for i, cell in enumerate(cells):
                end = round(sum(sizes[: i + 1]) * extent / tot)
                setattr(cell, attr, max(1, end - pos))
                pos = end
    if scale_factor < 0.92 and (sh.has_table or (sh.shape_type == 1 and sh.has_text_frame)):
        try:
            from pptx.util import Pt
            mult = max(0.75, scale_factor ** 0.6)
            frames = (
                [c.text_frame for r in obj.table.rows for c in r.cells if not c.is_spanned]
                if sh.has_table
                else [obj.text_frame]
            )
            for tf in frames:
                for p in tf.paragraphs:
                    for r in p.runs:
                        if r.font.size is not None and r.font.size.pt > 10.5:
                            r.font.size = Pt(max(10.0, round(r.font.size.pt * mult, 1)))
        except Exception:
            pass
    obj.left, obj.top, obj.width, obj.height = x, y, w, h
    return obj


def role(ph):
    return int(ph.placeholder_format.type)


def select(doc, item, body_or_nbody):
    mi = item.get("master_index", 0)
    if type(mi) != int or not 0 <= mi < len(doc.slide_masters):
        raise ValueError("Unknown master")
    if isinstance(body_or_nbody, int):
        nbody = body_or_nbody
        has_media = False
        has_pic = False
    else:
        body_list = list(body_or_nbody or [])
        nbody = len(body_list)
        has_pic = any(nd.is_picture(s) for s in body_list)
        has_media = has_pic or any(getattr(s, "has_chart", False) or getattr(s, "has_table", False) for s in body_list)
    is_cover = (item.get("slide_number") == 1 and nbody <= 1 and not has_media)
    if "layout_index" not in item:
        ranked = []
        for j, layout in enumerate(doc.slide_masters[mi].slide_layouts):
            if item.get("layout_name") and layout.name != item["layout_name"]:
                continue
            count = sum(role(p) in (2, 4, 7, 18) for p in layout.placeholders)
            has_title = any(role(p) in (1, 3) for p in layout.placeholders)
            subtitle = any(role(p) == 4 for p in layout.placeholders)
            pic_slots = sum(role(p) == 18 for p in layout.placeholders)
            if is_cover:
                sub_pen = not subtitle
            else:
                sub_pen = bool(nbody and subtitle)
            pic_pen = (pic_slots == 0) if (has_pic and nbody >= 1) else (pic_slots > 0 and pic_slots == count)
            ranked.append((not has_title, abs(nbody - count), sub_pen, pic_pen, j))
        if not ranked:
            raise ValueError("No matching layout")
        item["layout_index"] = min(ranked)[-1]
    return nd.select_layout(doc, item, item["slide_number"])[0]


def target_layout_pairs(template_path, spec, root):
    """Determine distinct (master_index, layout_index) pairs used by spec without mutating spec."""
    try:
        from pptx import Presentation
    except ImportError:
        return []
    doc = Presentation(str(template_path))
    pairs = []
    seen = set()
    migrating = bool(spec.get("starting_deck_rel"))
    orig = Presentation(str(source(root, spec["starting_deck_rel"]))) if migrating else None
    for idx, raw_item in enumerate(spec.get("slides") or [], 1):
        if not isinstance(raw_item, dict):
            continue
        item = dict(raw_item)
        item.setdefault("slide_number", idx)
        mi = item.get("master_index", 0)
        if type(mi) != int or not 0 <= mi < len(doc.slide_masters):
            continue
        try:
            if migrating and orig is not None:
                k = item.get("source_slide", idx)
                if not (type(k) == int and 1 <= k <= len(orig.slides)):
                    continue
                old = orig.slides[k - 1]
                content = [
                    s
                    for s in old.shapes
                    if not (
                        s.is_placeholder and s.has_text_frame and not s.text.strip() and not nd.is_picture(s)
                    )
                ]
                title = old.shapes.title
                if "title_shape_id" in item:
                    title = nd.shape_by_id(old, item["title_shape_id"])
                title = next((s for s in content if title is not None and s.shape_id == title.shape_id), None)
                body = [s for s in content if s is not title]
                if spec.get("placement") == "uniform" and not any(k2 in item for k2 in ("layout_index", "layout_name")):
                    layouts = doc.slide_masters[mi].slide_layouts
                    matched = [j for j, layout in enumerate(layouts) if layout.name == old.slide_layout.name]
                    if len(matched) == 1:
                        item["layout_index"] = matched[0]
                select(doc, item, body)
                li = int(item["layout_index"])
            else:
                _, li = nd.select_layout(doc, item, idx)
        except Exception:
            continue
        if (mi, li) not in seen:
            seen.add((mi, li))
            pairs.append((mi, li))
    return pairs


def _xml_text_bands(doc, slide):
    """Pure XML full-width header/footer banner bounds."""
    height, width = doc.slide_height, doc.slide_width
    layout = slide.slide_layout
    top, bottom = 0, height
    layers = [layout]
    if all(s._element.get("showMasterSp", "1") not in ("0", "false") for s in (slide, layout)):
        layers.append(layout.slide_master)
    for layer in layers:
        for s in layer.shapes:
            if s.is_placeholder or not s.has_text_frame or not s.text.strip() or s.rotation:
                continue
            if s._element.xpath(".//p:cNvPr[@hidden='1' or @hidden='true']"):
                continue
            x, y, w, h = nd.bounds(s)
            if min(x + w, width) - max(0, x) < width * 0.70 or h <= 0 or h > height * 0.20:
                continue
            if y <= height * 0.02 and y + h > 0:
                top = max(top, y + h + round(height * 0.01))
            if y + h >= height * 0.98 and y < height:
                bottom = min(bottom, y - round(height * 0.01))
    return top, bottom


def _text_bands(doc, slide, edge_probe=None):
    """Reserve visible edge bands combining XML banner bounds and real PDF-probed header/footer word bounds."""
    height = doc.slide_height
    top, bottom = _xml_text_bands(doc, slide)
    if isinstance(edge_probe, dict) and edge_probe.get("available"):
        partname = str(slide.slide_layout.part.partname)
        probed = (edge_probe.get("layouts") or {}).get(partname)
        if isinstance(probed, dict):
            pdf_top = int(probed.get("top_emu") or 0)
            pdf_bottom = int(probed.get("bottom_emu") or height)
            cand_top = max(top, pdf_top)
            cand_bottom = min(bottom, pdf_bottom)
            if cand_bottom - cand_top >= round(height * 0.25):
                top, bottom = cand_top, cand_bottom
    return top, bottom


def _effective_band_for_slots(doc, slide, targets, edge_probe=None):
    """Compute a non-invasive vertical band for target placeholders:
    - Always honors full-width XML banners.
    - For PDF-probed edge lines, ONLY reserves top/bottom lines that actually horizontally overlap
      at least one content/title placeholder (or span >= 55% of slide width), so non-overlapping
      corner logos/badges never perturb placeholders that already fit cleanly!"""
    width, height = doc.slide_width, doc.slide_height
    top, bottom = _xml_text_bands(doc, slide)
    if not (isinstance(edge_probe, dict) and edge_probe.get("available")):
        return top, bottom
    partname = str(slide.slide_layout.part.partname)
    probed = (edge_probe.get("layouts") or {}).get(partname)
    if not isinstance(probed, dict):
        return top, bottom
    edge_lines = probed.get("edge_lines")
    if not edge_lines:
        return _text_bands(doc, slide, edge_probe=edge_probe)
    slot_rects = [nd.bounds(p) for p in targets.values() if role(p) in (1, 2, 3, 4, 7, 18)]
    slot_rects = [r for r in slot_rects if min(r[2:]) > 0]
    cand_top, cand_bottom = top, bottom
    for el in edge_lines:
        edge = el.get("edge")
        b = el.get("box_emu")
        if edge not in ("top", "bottom") or not b or len(b) != 4:
            continue
        ex, ey, ew, eh = [int(v) for v in b]
        if ew <= 0 or eh <= 0:
            continue
        wide = ew >= round(width * 0.55)
        if edge == "top":
            # A narrow top corner badge only collides if a slot horizontally overlaps it AND intrudes above ey+eh.
            overlaps = (not slot_rects) or any(
                min(ex + ew, sx + sw) - max(ex, sx) > 0 and sy < ey + eh
                for sx, sy, sw, _ in slot_rects
            )
        else:
            # A bottom footer reserves space beneath any horizontally overlapping slot (guarding against top pushdown).
            overlaps = (not slot_rects) or any(
                min(ex + ew, sx + sw) - max(ex, sx) > 0 for sx, _, sw, _ in slot_rects
            )
        if not (wide or overlaps):
            continue
        if edge == "top":
            cand_top = max(cand_top, min(round(height * 0.40), ey + eh))
        elif edge == "bottom":
            cand_bottom = min(cand_bottom, max(round(height * 0.60), ey))
    if cand_bottom - cand_top >= round(height * 0.25):
        return cand_top, cand_bottom
    return top, bottom


def fit_inherited_slots(doc, targets, band=None):
    # A template can retain its old master coordinates after its page size changes.
    # Never perturb placeholders that already fit cleanly inside bounds & reserved band.
    rects = {i: nd.bounds(p) for i, p in targets.items() if role(p) in (1, 2, 3, 4, 7, 18)}
    rects = {i: rect for i, rect in rects.items() if min(rect[2:]) > 0}
    if not rects:
        return {}
    original = {i: list(rect) for i, rect in rects.items()}
    for axis, limit in enumerate((doc.slide_width, doc.slide_height)):
        low = min(rect[axis] for rect in rects.values())
        high = max(rect[axis] + rect[axis + 2] for rect in rects.values())
        start_ok, end_ok = band if axis == 1 and band else (0, limit)
        # Never perturb clean placeholders already inside page bounds over <= 3pt edge-band padding jitter.
        tol = 38100 if (axis == 1 and band and low >= 0 and high <= limit) else 0
        if low >= start_ok - tol and high <= end_ok + tol:
            continue
        pad = min(max(0, low), round(limit * 0.05))
        if (start_ok, end_ok) != (0, limit):
            span = min(high - low, end_ok - start_ok)
            pad = max(start_ok, min(low, end_ok - span))
            end_ok = pad + span
        else:
            end_ok -= pad
        factor = (end_ok - pad) / (high - low)
        for rect in rects.values():
            start, size = rect[axis], rect[axis + 2]
            left = pad + round((start - low) * factor)
            right = pad + round((start + size - low) * factor)
            rect[axis], rect[axis + 2] = left, right - left
    changed = {}
    for idx, rect in rects.items():
        if rect != original[idx] and min(rect[2:]) > 0:
            slot = targets[idx]
            slot.left, slot.top, slot.width, slot.height = rect
            changed[idx] = original[idx]
    return changed


def arrange(doc, sl, body, title, item, edge_probe=None):
    targets = {p.placeholder_format.idx: p for p in sl.placeholders if role(p) not in (13, 15, 16)}
    band = _effective_band_for_slots(doc, sl, targets, edge_probe=edge_probe)
    previous = fit_inherited_slots(doc, targets, band)
    choices = item.get("slots", [])
    plan = {c["shape_id"]: c for c in choices}
    available = {s.shape_id for s in body + ([title] if title is not None else [])}
    if len(plan) != len(choices) or set(plan) - available:
        raise ValueError("Unknown or repeated source shape")
    used = set()
    result = {}

    def assign(obj, cfg):
        if ("idx" in cfg) == ("box" in cfg):
            raise ValueError("Use exactly one idx or normalized box")
        idx = cfg.get("idx")
        if idx is not None:
            if type(idx) != int or idx not in targets or idx in used:
                raise ValueError(f"Unavailable or repeated slot {idx}")
            p = targets[idx]
            if role(p) in (5, 13, 14, 15, 16):
                raise ValueError("Reserved placeholder")
            if (role(p) in (1, 3)) != (obj is title):
                raise ValueError("Title slot conflict")
            if is_text(obj) and role(p) not in (1, 2, 3, 4, 7):
                raise ValueError("Incompatible text slot")
            used.add(idx)
            area = nd.bounds(p)
        else:
            area = nd.box(doc, cfg["box"])
        if min(area[2:]) <= 0:
            raise ValueError("Empty destination area")
        result[obj.shape_id] = (idx, area)

    for obj in body + ([title] if title is not None else []):
        if obj.shape_id in plan:
            assign(obj, plan[obj.shape_id])
    if title is not None and title.shape_id not in result:
        slot = next((i for i, p in targets.items() if role(p) in (1, 3)), None)
        if slot is not None:
            assign(title, dict(idx=slot))
        else:
            band_top, band_bottom = band
            title_top = max(0.035, band_top / doc.slide_height)
            title_h = min(0.15, max(0.08, (band_bottom / doc.slide_height) - title_top - 0.02))
            assign(title, dict(box=[0.05, title_top, 0.9, title_h]))
    todo = [s for s in body if s.shape_id not in result]
    free = [i for i, p in targets.items() if role(p) in (2, 4, 7, 18) and i not in used]
    text_free = sum(role(targets[i]) != 18 for i in free)
    text_todo = sum(is_text(s) for s in todo)
    if len(free) >= len(todo) and text_free >= text_todo:
        for obj in sorted(todo, key=lambda s: not is_text(s)):
            valid = [i for i in free if role(targets[i]) != 18 or not is_text(obj)]
            if not valid:
                raise ValueError("No available text placeholder. Specify slots")
            idx = min(
                valid,
                key=lambda i: (
                    role(targets[i]) != 18 if nd.is_picture(obj) else role(targets[i]) == 18,
                    i,
                ),
            )
            assign(obj, dict(idx=idx))
            free.remove(idx)
    elif todo:
        if any(c["shape_id"] in {v.shape_id for v in body} for c in choices):
            raise ValueError("Insufficient free placeholders. Map remaining objects with box")
        # Hybrid inheritance: when >=2 free placeholders exist, bind primary text object(s) to
        # native placeholders (preserving master styling) and subdivide the remaining placeholder
        # bounding box for overflow shapes so no ghost empty placeholders remain!
        non_pic_free = [i for i in free if role(targets[i]) != 18]
        text_objs = [s for s in todo if is_text(s)]
        if len(free) >= 2 and non_pic_free and text_objs:
            bind_budget = min(len(non_pic_free), len(free) - 1, len(text_objs))
            for obj in text_objs[:bind_budget]:
                idx = non_pic_free.pop(0)
                assign(obj, dict(idx=idx))
                free.remove(idx)
            rem_todo = [s for s in todo if s.shape_id not in result]
            if free:
                boxes_rem = [nd.bounds(targets[i]) for i in free]
                x = min(b[0] for b in boxes_rem)
                y = min(b[1] for b in boxes_rem)
                r_edge = max(b[0] + b[2] for b in boxes_rem)
                b_edge = max(b[1] + b[3] for b in boxes_rem)
                w, h = r_edge - x, b_edge - y
            else:
                x, y, w, h = nd.box(doc, [0.05, 0.23, 0.90, 0.66])
            cols = 1 if (w <= h * 1.15) else 2
            rows = (len(rem_todo) + cols - 1) // cols
            gap = round(doc.slide_height * 0.018)
            for j, obj in enumerate(rem_todo):
                cw = (w - gap * (cols - 1)) // cols
                ch = (h - gap * (rows - 1)) // rows
                result[obj.shape_id] = (
                    None,
                    (x + (j % cols) * (cw + gap), y + (j // cols) * (ch + gap), cw, ch),
                )
        else:
            if len(free) == 1 and role(targets[free[0]]) != 4:
                x, y, w, h = nd.bounds(targets[free[0]])
            else:
                x, y, w, h = nd.box(doc, [0.05, 0.23, 0.90, 0.66])
                band_top, band_bottom = band
                title_end = 0
                if title is not None and title.shape_id in result:
                    t_area = result[title.shape_id][1]
                    title_end = t_area[1] + t_area[3] + round(doc.slide_height * 0.02)
                safe_top = max(y, band_top, title_end)
                safe_bottom = min(y + h, band_bottom)
                if safe_bottom - safe_top >= round(doc.slide_height * 0.20):
                    y, h = safe_top, safe_bottom - safe_top
            cols = 2 if len(todo) > 1 else 1
            rows = (len(todo) + cols - 1) // cols
            gap = round(doc.slide_width * 0.018)
            for j, obj in enumerate(todo):
                cw, ch = (w - gap * (cols - 1)) // cols, (h - gap * (rows - 1)) // rows
                result[obj.shape_id] = (
                    None,
                    (x + (j % cols) * (cw + gap), y + (j // cols) * (ch + gap), cw, ch),
                )
    for j, (id1, (_, area)) in enumerate(result.items()):
        x, y, w, h = area
        for id2, (_, other) in list(result.items())[:j]:
            a, b, c, d = other
            cross = max(0, min(x + w, a + c) - max(x, a)) * max(0, min(y + h, b + d) - max(y, b))
            if area == other or (cross > 0.75 * min(w * h, c * d) and id1 in plan and id2 in plan):
                raise ValueError(f"Overlapping destinations for shapes {id1} and {id2}")
    return result, targets, previous


def is_text(sh):
    return sh.has_text_frame and (sh.shape_type == 17 or sh.is_placeholder) and bool(sh.text.strip())


def build(prs, spec, root, add_page, edge_probe=None):
    if not spec.get("starting_deck_rel"):
        return [add_page(prs, s, n, spec, root, edge_probe=edge_probe) for n, s in enumerate(spec["slides"], 1)]
    try:
        from pptx import Presentation
    except ImportError as exc:
        raise RuntimeError(
            "Install python-pptx and Pillow for native presentation files. Missing module: "
            + str(exc.name)
        ) from exc
    orig = Presentation(str(source(root, spec["starting_deck_rel"])))
    records = []
    # Allocate every destination slide first so forward/backward internal slide links resolve cleanly.
    jobs, slide_map = [], {}
    preserve = spec.get("placement") == "uniform"
    for item in spec["slides"]:
        k = item["source_slide"]
        old = orig.slides[k - 1]
        content = [
            s
            for s in old.shapes
            if not (
                s.is_placeholder and s.has_text_frame and not s.text.strip() and not nd.is_picture(s)
            )
        ]
        title = old.shapes.title
        if "title_shape_id" in item:
            title = nd.shape_by_id(old, item["title_shape_id"])
        title = next((s for s in content if title is not None and s.shape_id == title.shape_id), None)
        body = [s for s in content if s is not title]
        if preserve and not any(k2 in item for k2 in ("layout_index", "layout_name")):
            layouts = prs.slide_masters[item.get("master_index", 0)].slide_layouts
            matched = [j for j, layout in enumerate(layouts) if layout.name == old.slide_layout.name]
            if len(matched) == 1:
                item["layout_index"] = matched[0]
        sl = prs.slides.add_slide(select(prs, item, body))
        slide_map[old.part] = sl.part
        jobs.append((item, old, sl, content, body, title))
    bind = partial(rebind, slide_map=slide_map)
    for item, old, sl, content, body, title in jobs:
        k = item["source_slide"]
        theme_map = _theme_color_map(sl)
        slide_bg_rgb = _resolve_slide_bg_rgb(sl, theme_map)
        contrast_edits = []
        if preserve:
            import geometry
            uniform_band = _text_bands(prs, sl, edge_probe=edge_probe)
            plan = geometry.positions(
                prs,
                orig,
                sl,
                content,
                band=uniform_band if uniform_band != (0, prs.slide_height) else None,
            )
        else:
            plan, targets, previous = arrange(prs, sl, body, title, item, edge_probe=edge_probe)
        ledger = []
        dest_shapes = []
        for obj in content:
            idx, area = plan[obj.shape_id]
            try:
                if preserve:
                    dest = geometry.clone(old, sl, obj, area, bind)
                elif is_text(obj):
                    dest = targets[idx] if idx is not None else sl.shapes.add_textbox(*area)
                    transfer_text(old, sl, obj, dest, bind)
                else:
                    dest = cloned_shape(old, sl, obj, area, bind)
                dest_shapes.append((obj, dest, idx, area))
            except Exception as e:
                raise ValueError(f"source page {k}, shape {obj.shape_id}: {e}") from e
        # Remove truly unused empty content placeholders so overflow grids never leave ghost boxes.
        if not preserve:
            used_ph_ids = {dest.shape_id for _, dest, idx, _ in dest_shapes if idx is not None}
            for ph_idx, ph_sh in list(targets.items()):
                if role(ph_sh) in (2, 4, 7, 18) and ph_sh.shape_id not in used_ph_ids:
                    if not nd.is_picture(ph_sh) and (not ph_sh.has_text_frame or not ph_sh.text.strip()):
                        parent_el = ph_sh._element.getparent()
                        if parent_el is not None:
                            parent_el.remove(ph_sh._element)
        # Run contrast adaptation after all slide shapes are placed so enclosing card rects behind
        # transparent textboxes are accurately detected in true slide z-order.
        all_slide_shapes = list(sl.shapes)
        for obj, dest, idx, area in dest_shapes:
            try:
                contrast_edits.extend(
                    adapt_text_contrast(
                        sl,
                        dest,
                        slide_bg_rgb,
                        theme_map,
                        slide_number=item["slide_number"],
                        sibling_shapes=all_slide_shapes,
                    )
                )
                expected_sig = signature(obj, slide_map)
                if expected_sig != signature(dest):
                    raise ValueError("content mismatch")
                ledger.append(
                    dict(
                        source_id=obj.shape_id,
                        source_name=obj.name,
                        target_id=dest.shape_id,
                        target_idx=idx,
                        source_emu=nd.bounds(obj),
                        slot_emu=list(area),
                        **({"inherited_slot_emu": previous[idx]} if not preserve and idx in previous else {}),
                        actual_emu=nd.bounds(dest),
                        kind=str(obj.shape_type),
                        content=expected_sig,
                    )
                )
            except Exception as e:
                raise ValueError(f"source page {k}, shape {obj.shape_id}: {e}") from e
        notes = old.notes_slide.notes_text_frame if old.has_notes_slide else None
        if notes and notes.text:
            dest_notes = sl.notes_slide.notes_text_frame._txBody
            for p in dest_notes.xpath("./a:p"):
                dest_notes.remove(p)
            for p in notes._txBody.xpath("./a:p"):
                clone = deepcopy(p)
                bind(clone, old.notes_slide, sl.notes_slide)
                dest_notes.append(clone)
        item["speaker_notes"] = notes.text if notes else ""
        records.append(
            dict(
                slide_number=item["slide_number"],
                source_slide=k,
                action="mapped_from_source",
                master_index=item.get("master_index", 0),
                layout_index=item["layout_index"],
                layout=sl.slide_layout.name,
                source_objects=len(content),
                placement="uniform" if preserve else "slots",
                mappings=ledger,
                notes=item["speaker_notes"],
                after_title=item["title"],
                **({"contrast_adaptations": contrast_edits} if contrast_edits else {}),
            )
        )
    return records


class GeometryReview(ValueError):
    """A native object requires a different placement."""


def review(doc, spec, root, records):
    for rec in records:
        if rec["action"] != "mapped_from_source":
            continue
        sl = doc.slides[rec["slide_number"] - 1]
        dest = {s.shape_id: s for s in sl.shapes}
        ids = {m["target_id"] for m in rec["mappings"]}
        if len(ids) != rec["source_objects"]:
            raise ValueError("Object coverage mismatch")
        for m in rec["mappings"]:
            obj = dest[m["target_id"]]
            if signature(obj) != m["content"]:
                raise ValueError(f"Saved content mismatch for {m['source_name']}")
            x, y, w, h = nd.bounds(obj)
            if nd.is_picture(obj) and abs(w * m["source_emu"][3] - h * m["source_emu"][2]) > sum(
                m["source_emu"][2:]
            ):
                raise ValueError(f"p{rec['slide_number']}: picture aspect changed")
            a, b, c, d = m["slot_emu"]
            if rec.get("placement") == "uniform":
                m["verified_bounds"] = all(abs(v-u)<=2 for v,u in zip((x,y,w,h),(a,b,c,d)))
                m["in_bounds"] = min(x,y)>=-2 and x+w<=doc.slide_width+2 and y+h<=doc.slide_height+2
                if not (m["verified_bounds"] and m["in_bounds"]):
                    raise GeometryReview(f"p{rec['slide_number']}: inspect retained native bounds")
            if min(x - a, y - b, a + c - x - w, b + d - y - h) < -2:
                raise ValueError("Mapped object exceeds slot")
        if (sl.notes_slide.notes_text_frame.text if sl.has_notes_slide else "") != rec["notes"]:
            raise ValueError("Notes mismatch")
        rec["reopened_verified"] = True
