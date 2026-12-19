#!/usr/bin/env python3
"""Deck builder: write plan content into the real template layouts.

Every slide is created with ``slides.add_slide(layout)`` so the master,
layout and placeholder inheritance is genuine.  Text is fitted with an
explicit type ladder; figures keep their intrinsic aspect ratio; tables and
native charts are placed inside the content box.
"""
from __future__ import annotations

import math
import re
import uuid
from pathlib import Path

from lxml import etree
from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.dml.color import RGBColor
from pptx.enum.chart import XL_CHART_TYPE, XL_LEGEND_POSITION, XL_LABEL_POSITION
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.util import Emu, Inches, Pt

from df_common import (
    block_height_pt, clamp, emu_to_in, in_to_emu, measure_text_pt,
    paragraph_height_pt, wrap_line_count,
)

NS_A = "http://schemas.openxmlformats.org/drawingml/2006/main"
NS_P = "http://schemas.openxmlformats.org/presentationml/2006/main"
A = f"{{{NS_A}}}"
P = f"{{{NS_P}}}"

LADDER_FACTORS = (1.0, 0.92, 0.85, 0.78, 0.72)
TITLE_TYPES = {"TITLE", "CENTER_TITLE", "VERTICAL_TITLE"}
BODY_TYPES = {"BODY", "OBJECT", "SUBTITLE", "VERTICAL_BODY", "VERTICAL_OBJECT"}
PICTURE_TYPES = {"PICTURE"}
LATENT_TYPES = {"DATE", "FOOTER", "SLIDE_NUMBER"}

DEFAULT_INSETS_IN = {"left": 0.1, "right": 0.1, "top": 0.05, "bottom": 0.05}


# --------------------------------------------------------------------------
# Geometry helpers
# --------------------------------------------------------------------------
def _box(x: float, y: float, w: float, h: float) -> dict:
    return {"x_in": round(x, 4), "y_in": round(y, 4), "w_in": round(max(w, 0.01), 4),
            "h_in": round(max(h, 0.01), 4)}


def _box_tuple(box: dict) -> tuple[float, float, float, float]:
    return box["x_in"], box["y_in"], box["w_in"], box["h_in"]


def _inset(box: dict, left: float, right: float, top: float, bottom: float) -> dict:
    return _box(box["x_in"] + left, box["y_in"] + top,
                box["w_in"] - left - right, box["h_in"] - top - bottom)


def _insets_from_layout(layout_rec: dict, idx: int | None) -> dict:
    for ph in layout_rec.get("placeholders", []):
        if ph.get("idx") == idx and ph.get("insets"):
            insets = ph["insets"]
            return {k: insets[k] / 914400 for k in ("left", "right", "top", "bottom")}
    return dict(DEFAULT_INSETS_IN)


def _ph_type(placeholder) -> str:
    return str(placeholder.placeholder_format.type).split(" ")[0]


def _find_placeholder(slide, types: set[str]):
    for placeholder in slide.placeholders:
        if _ph_type(placeholder) in types:
            return placeholder
    return None


def _find_placeholders(slide, types: set[str]) -> list:
    return [p for p in slide.placeholders if _ph_type(p) in types]


def _ph_idx(shape):
    try:
        return shape.placeholder_format.idx if shape.is_placeholder else None
    except Exception:
        return None


# --------------------------------------------------------------------------
# Fitting
# --------------------------------------------------------------------------
def fit_block(paragraphs: list[dict], box_w_in: float, box_h_in: float, insets: dict,
              base_sizes: list[float], min_sizes: list[float], factors=LADDER_FACTORS) -> dict:
    """Choose the largest ladder step whose estimated text height fits."""
    width_pt = max(1.0, (box_w_in - insets["left"] - insets["right"]) * 72)
    height_pt = max(1.0, (box_h_in - insets["top"] - insets["bottom"]) * 72)
    last = None
    for factor in factors:
        sized = []
        for para in paragraphs:
            level = min(int(para.get("level") or 0), len(base_sizes) - 1)
            size = max(min_sizes[level], base_sizes[level] * factor)
            sized.append({
                "text": para.get("text") or "",
                "size": size,
                "level": level,
                "bold": bool(para.get("bold")),
                "indent_pt": float(para.get("indent_pt") or 0),
                "space_after": max(2.0, size * 0.2),
                "space_before": 0.0,
                "line_spacing": 1.0,
            })
        height = block_height_pt(sized, width_pt)
        last = {"factor": factor, "sizes": [item["size"] for item in sized],
                "est_height_pt": round(height, 1), "box_height_pt": round(height_pt, 1),
                "fits": height <= height_pt, "paragraphs": sized}
        if height <= height_pt:
            last["status"] = "fits" if factor == factors[0] else "shrunk"
            return last
    last["status"] = "overflow"
    return last


def _min_size_list(kind: str, ladder: dict, count: int = 3) -> list[float]:
    if kind == "title":
        return [ladder["min_title"]] * count
    if kind == "caption":
        return [ladder["min_caption"]] * count
    return [ladder["min_body"]] * count


# --------------------------------------------------------------------------
# XML styling helpers
# --------------------------------------------------------------------------
def set_theme_font(run, major: bool = False) -> None:
    prefix = "+mj" if major else "+mn"
    run.font.name = prefix + "-lt"
    r_pr = run._r.get_or_add_rPr()
    latin = r_pr.find(qn("a:latin"))
    if latin is None:
        return
    existing = r_pr.find(qn("a:ea"))
    if existing is not None:
        r_pr.remove(existing)
    ea = etree.SubElement(r_pr, qn("a:ea"))
    ea.set("typeface", prefix + "-ea")
    latin.addnext(ea)


def set_scheme_color(run, scheme: str) -> None:
    r_pr = run._r.get_or_add_rPr()
    for old in r_pr.findall(qn("a:solidFill")):
        r_pr.remove(old)
    fill = etree.Element(qn("a:solidFill"))
    color = etree.SubElement(fill, qn("a:schemeClr"))
    color.set("val", scheme)
    index = 0
    for child in list(r_pr):
        if child.tag == qn("a:ln"):
            index = list(r_pr).index(child) + 1
    r_pr.insert(index, fill)


def set_bullet(paragraph, level: int = 0, char: str = "•") -> None:
    p_pr = paragraph._p.get_or_add_pPr()
    mar_l = 18 * (level + 1)
    indent = -18
    p_pr.set("marL", str(in_to_emu(mar_l / 72.0)))
    p_pr.set("indent", str(in_to_emu(indent / 72.0)))
    for tag in ("a:buNone", "a:buChar", "a:buAutoNum"):
        for old in p_pr.findall(qn(tag)):
            p_pr.remove(old)
    bu = etree.SubElement(p_pr, qn("a:buChar"))
    bu.set("char", char if level == 0 else "–")


def add_slide_number_field(slide, box: dict, number: int, ladder: dict,
                           scheme_color: str = "tx2") -> object:
    textbox = slide.shapes.add_textbox(Inches(box["x_in"]), Inches(box["y_in"]),
                                       Inches(box["w_in"]), Inches(box["h_in"]))
    textbox.name = "Synthesized Slide Number"
    tf = textbox.text_frame
    tf.word_wrap = False
    tf.margin_left = tf.margin_right = Emu(0)
    tf.margin_top = tf.margin_bottom = Emu(0)
    paragraph = tf.paragraphs[0]
    paragraph.alignment = PP_ALIGN.RIGHT
    field = etree.SubElement(paragraph._p, qn("a:fld"))
    field.set("id", "{" + str(uuid.uuid4()).upper() + "}")
    field.set("type", "slidenum")
    r_pr = etree.SubElement(field, qn("a:rPr"))
    r_pr.set("lang", "en-US")
    r_pr.set("sz", str(int(round(ladder["footnote"] * 100))))
    fill = etree.SubElement(r_pr, qn("a:solidFill"))
    color = etree.SubElement(fill, qn("a:schemeClr"))
    color.set("val", scheme_color)
    latin = etree.SubElement(r_pr, qn("a:latin"))
    latin.set("typeface", "+mn-lt")
    ea = etree.SubElement(r_pr, qn("a:ea"))
    ea.set("typeface", "+mn-ea")
    text = etree.SubElement(field, qn("a:t"))
    text.text = str(number)
    return textbox


def _add_accent_line(slide, box: dict) -> None:
    shape = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(box["x_in"]), Inches(box["y_in"]),
                                   Inches(box["w_in"]), Inches(0.025))
    shape.name = "Accent Rule"
    shape.fill.solid()
    shape.fill.fore_color.theme_color = 5  # accent1 index via property below
    from pptx.enum.dml import MSO_THEME_COLOR
    shape.fill.fore_color.theme_color = MSO_THEME_COLOR.ACCENT_1
    shape.line.fill.background()
    try:
        shape.shadow.inherit = False
    except Exception:
        pass


# --------------------------------------------------------------------------
# Builder
# --------------------------------------------------------------------------
class DeckBuilder:
    def __init__(self, template_path: str | Path, profile: dict, plan: dict,
                 workdir: str | Path, ladder: dict):
        self.template_path = Path(template_path)
        self.profile = profile
        self.plan = plan
        self.workdir = Path(workdir)
        self.ladder = ladder
        self.prs = Presentation(str(self.template_path))
        self.slide_w = emu_to_in(self.prs.slide_width)
        self.slide_h = emu_to_in(self.prs.slide_height)
        self.layout_by_id = {}
        for master_index, master in enumerate(self.prs.slide_masters):
            for local_index, layout in enumerate(master.slide_layouts):
                self.layout_by_id[f"m{master_index}l{local_index}"] = layout
        self.layout_rec_by_id = {rec["layout_id"]: rec for rec in profile.get("layouts", [])}
        self.theme_colors = profile.get("theme", {}).get("colors", {})
        self.report = {
            "slides": [], "layout_usage": {}, "totals": {},
            "deviations": [], "warnings": [], "removed_template_slides": 0,
            "theme_font_refs": [], "synthesized": [],
        }

    # -- setup ---------------------------------------------------------
    def _clear_template_slides(self) -> None:
        sld_id_lst = self.prs.slides._sldIdLst
        removed = 0
        for sld_id in list(sld_id_lst):
            self.prs.part.drop_rel(sld_id.rId)
            sld_id_lst.remove(sld_id)
            removed += 1
        self.report["removed_template_slides"] = removed

    def _layout_for(self, slide: dict) -> tuple:
        requested = slide.get("layout_id")
        if requested and requested in self.layout_by_id:
            return requested, "explicit layout_id"
        role = slide.get("role") or "content"
        role_map = self.profile.get("role_map", {})
        if role in role_map and role_map[role].get("layout_id") in self.layout_by_id:
            return role_map[role]["layout_id"], f"role_map[{role}]"
        hint = slide.get("layout_hint")
        if hint and hint in role_map and role_map[hint].get("layout_id") in self.layout_by_id:
            return role_map[hint]["layout_id"], f"layout_hint {hint}"
        fallback = next(iter(self.layout_by_id), None)
        return fallback, "first available layout (no role match)"

    # -- text writing ---------------------------------------------------
    def _write_title(self, slide_shape, slide: dict, layout_rec: dict, record: dict) -> None:
        title = (slide.get("title") or "").strip()
        title_box = layout_rec.get("title_box")
        placeholder = _find_placeholder(slide_shape, TITLE_TYPES)
        if placeholder is not None:
            shape = placeholder
            box = _box(emu_to_in(shape.left), emu_to_in(shape.top),
                       emu_to_in(shape.width), emu_to_in(shape.height))
            insets = _insets_from_layout(layout_rec, shape.placeholder_format.idx)
            kind = "title_placeholder"
            geometry_inherited = not _explicit_xfrm(shape)
        else:
            box = _box(title_box["x_in"], title_box["y_in"], title_box["w_in"], title_box["h_in"]) if title_box else \
                _box(self.slide_w * 0.06, self.slide_h * 0.04, self.slide_w * 0.88, self.slide_h * 0.12)
            shape = self._add_textbox(slide_shape, box, "Synthesized Title")
            insets = dict(DEFAULT_INSETS_IN)
            kind = "synthesized_title"
            geometry_inherited = False
            self._record_synth(record, "title placeholder missing in layout; title textbox synthesized", box)
        base = [self.ladder["cover_title"] if slide["role"] == "cover" else
                (self.ladder["section_title"] if slide["role"] == "section" else self.ladder["content_title"])] * 3
        fit = fit_block([{"text": title, "level": 0}], box["w_in"], box["h_in"], insets,
                        base, _min_size_list("title", self.ladder))
        display_title = title
        if fit["status"] == "overflow":
            short = (slide.get("title_short") or "").strip()
            if short:
                display_title = short
                fit = fit_block([{"text": short, "level": 0}], box["w_in"], box["h_in"], insets,
                                base, _min_size_list("title", self.ladder))
                self._deviation(record, "title_short_used", {"full": title, "short": short,
                                                             "reason": "full title did not fit at the readable floor"})
            if fit["status"] == "overflow":
                display_title = self._truncate_to_fit(title, box["w_in"], insets,
                                                      max(self.ladder["min_title"], fit["sizes"][0]))
                fit = fit_block([{"text": display_title, "level": 0}], box["w_in"], box["h_in"], insets,
                                base, _min_size_list("title", self.ladder))
                self._deviation(record, "title_truncated", {
                    "full": title, "displayed": display_title,
                    "reason": "title exceeds the placeholder at the readable floor; full title kept in notes"})
                slide["_full_title_in_notes"] = title
        tf = shape.text_frame
        tf.clear()
        tf.word_wrap = True
        paragraph = tf.paragraphs[0]
        run = paragraph.add_run()
        run.text = display_title
        run.font.size = Pt(round(fit["sizes"][0] * 2) / 2)
        if kind == "synthesized_title":
            set_theme_font(run, major=True)
            set_scheme_color(run, "tx1")
        record["placeholders"].append({
            "kind": kind, "type": "TITLE", "idx": _ph_idx(shape),
            "name": shape.name, "box": box, "geometry_inherited": geometry_inherited,
            "chars": len(display_title),
        })
        record["fit"].append({"shape": shape.name, "kind": "title", "base_pt": base[0],
                              "chosen_pt": round(fit["sizes"][0], 1), "scale": fit["factor"],
                              "est_height_pt": fit["est_height_pt"], "box_height_pt": fit["box_height_pt"],
                              "status": fit["status"]})

    def _write_bullets(self, slide_shape, slide: dict, layout_rec: dict, record: dict,
                       bullets: list[dict], box_override: dict | None = None,
                       max_levels: int = 3, fit_box: dict | None = None) -> dict | None:
        if not bullets:
            return None
        placeholder = _find_placeholder(slide_shape, BODY_TYPES)
        if placeholder is not None and box_override is None:
            shape = placeholder
            box = _box(emu_to_in(shape.left), emu_to_in(shape.top),
                       emu_to_in(shape.width), emu_to_in(shape.height))
            insets = _insets_from_layout(layout_rec, shape.placeholder_format.idx)
            kind = "body_placeholder"
            geometry_inherited = not _explicit_xfrm(shape)
            tf = shape.text_frame
        else:
            box = box_override or layout_rec.get("content_box") or \
                _box(self.slide_w * 0.06, self.slide_h * 0.2, self.slide_w * 0.88, self.slide_h * 0.6)
            shape = self._add_textbox(slide_shape, box, "Synthesized Body")
            insets = dict(DEFAULT_INSETS_IN)
            kind = "synthesized_body"
            geometry_inherited = False
            if placeholder is not None:
                self._record_synth(record, "body placeholder reserved for another element; bullets moved to a text box", box)
            else:
                self._record_synth(record, "no body placeholder in layout; body textbox synthesized", box)
            tf = shape.text_frame
        fit_area = fit_box or box
        tf.clear()
        tf.word_wrap = True
        base = [self.ladder["body_l1"], self.ladder["body_l2"], self.ladder["body_l3"]][:max_levels]
        paragraphs = []
        for bullet in bullets:
            level = min(int(bullet.get("level") or 0), max_levels - 1)
            indent = (0 if kind == "body_placeholder" else 18 * (level + 1))
            paragraphs.append({"text": bullet.get("text") or "", "level": level,
                               "indent_pt": indent, "bold": bool(bullet.get("bold"))})
        fit = fit_block(paragraphs, fit_area["w_in"], fit_area["h_in"], insets, base,
                        _min_size_list("body", self.ladder))
        dropped = []
        while fit["status"] == "overflow" and len(paragraphs) > 1:
            dropped.append(paragraphs.pop())
            fit = fit_block(paragraphs, fit_area["w_in"], fit_area["h_in"], insets, base,
                            _min_size_list("body", self.ladder))
        if dropped:
            self._deviation(record, "bullets_moved_to_notes", {
                "count": len(dropped), "texts": [p["text"][:100] for p in dropped],
                "reason": "bullets did not fit at the readable floor",
            })
            slide["_dropped_bullets"] = [p["text"] for p in dropped]
        if fit["status"] == "overflow":
            last = paragraphs[-1]
            last["text"] = self._truncate_plain(last["text"], fit_area["w_in"], insets,
                                               max(self.ladder["min_body"], fit["sizes"][0]))
            fit = fit_block(paragraphs, fit_area["w_in"], fit_area["h_in"], insets, base,
                            _min_size_list("body", self.ladder))
            self._deviation(record, "bullet_truncated", {"text": last["text"][:120],
                                                         "reason": "single bullet exceeded the box at the floor"})
        first = True
        for para, sized in zip(paragraphs, fit["paragraphs"]):
            paragraph = tf.paragraphs[0] if first else tf.add_paragraph()
            first = False
            paragraph.level = para["level"]
            paragraph.space_after = Pt(max(2.0, sized["size"] * 0.2))
            run = paragraph.add_run()
            run.text = para["text"]
            run.font.size = Pt(round(sized["size"] * 2) / 2)
            if kind == "synthesized_body":
                set_theme_font(run, major=False)
                set_scheme_color(run, "tx1")
                set_bullet(paragraph, para["level"])
        record["placeholders"].append({
            "kind": kind, "type": "BODY", "idx": _ph_idx(shape),
            "name": shape.name, "box": box, "geometry_inherited": geometry_inherited,
            "chars": sum(len(p["text"]) for p in paragraphs),
        })
        if fit_box is not None:
            record["placeholders"][-1]["fit_box"] = fit_box
        record["fit"].append({"shape": shape.name, "kind": "body", "base_pt": base[0],
                              "chosen_pt": round(fit["sizes"][0], 1), "scale": fit["factor"],
                              "est_height_pt": fit["est_height_pt"],
                              "box_height_pt": fit["box_height_pt"], "status": fit["status"]})
        return {"shape": shape, "box": box, "fit_box": fit_area,
                "text_height_in": fit["est_height_pt"] / 72.0,
                "fit": fit}

    # -- figures --------------------------------------------------------
    def _figure_intrinsic(self, path: Path) -> tuple[float | None, float | None, str | None]:
        try:
            from PIL import Image
            with Image.open(path) as image:
                return float(image.width), float(image.height), None
        except Exception as exc:
            return None, None, f"image dimensions unreadable: {exc}"

    def _place_figures(self, slide_shape, slide: dict, layout_rec: dict, record: dict,
                       area: dict) -> float:
        figures = [f for f in slide.get("figures", []) if not f.get("omit")]
        if not figures:
            return 0.0
        picture_ph = _find_placeholder(slide_shape, PICTURE_TYPES)
        used_height = 0.0
        remaining = list(figures)
        if picture_ph is not None and remaining:
            figure = remaining.pop(0)
            used_height += self._insert_into_picture_placeholder(slide_shape, picture_ph, figure,
                                                                layout_rec, record)
        if not remaining:
            return used_height
        grid_area = area if not used_height else \
            _box(area["x_in"], area["y_in"] + used_height, area["w_in"], area["h_in"] - used_height)
        count = len(remaining)
        cols = 1 if count == 1 else (2 if grid_area["w_in"] >= 4.2 else 1)
        rows = math.ceil(count / cols)
        gap = 0.12
        cell_w = (grid_area["w_in"] - gap * (cols - 1)) / cols
        cell_h = (grid_area["h_in"] - gap * (rows - 1)) / rows
        for index, figure in enumerate(remaining):
            row, col = divmod(index, cols)
            cell = _box(grid_area["x_in"] + col * (cell_w + gap),
                        grid_area["y_in"] + row * (cell_h + gap), cell_w, cell_h)
            caption = self._figure_caption(figure)
            caption_h = 0.30 if caption else 0.0
            image_area = _box(cell["x_in"], cell["y_in"], cell["w_in"], cell["h_in"] - caption_h - 0.04)
            self._place_one_figure(slide_shape, figure, image_area, record)
            if caption:
                caption_box = _box(cell["x_in"], image_area["y_in"] + image_area["h_in"] + 0.02,
                                   cell["w_in"], caption_h)
                self._add_caption(slide_shape, caption, caption_box, record)
        return grid_area["h_in"]

    def _figure_caption(self, figure: dict) -> str:
        label = (figure.get("label") or "").strip()
        caption = (figure.get("caption") or "").strip()
        if label and caption and not caption.lower().startswith(label.lower()):
            return f"{label}  {caption}"
        return label or caption

    def _insert_into_picture_placeholder(self, slide, placeholder, figure: dict,
                                         layout_rec: dict, record: dict) -> float:
        path = self._resolve_figure_path(figure)
        ph_idx = placeholder.placeholder_format.idx
        ph_name = placeholder.name
        box = _box(emu_to_in(placeholder.left), emu_to_in(placeholder.top),
                   emu_to_in(placeholder.width), emu_to_in(placeholder.height))
        if path is None or not path.exists():
            self._missing_figure(slide, figure, box, record)
            return box["h_in"]
        try:
            picture = placeholder.insert_picture(str(path))
        except Exception as exc:
            self._deviation(record, "picture_placeholder_insert_failed", {
                "figure": figure.get("caption"), "error": str(exc)})
            self._missing_figure(slide, figure, box, record)
            return box["h_in"]
        width, height, error = self._figure_intrinsic(path)
        if width and height:
            fit = self._contain_box(box, width / height)
            # insert_picture() crops to fill the original placeholder. Moving
            # its edges alone would keep that crop and distort the source.
            picture.crop_left = picture.crop_right = 0.0
            picture.crop_top = picture.crop_bottom = 0.0
            picture.left, picture.top = Inches(fit["x_in"]), Inches(fit["y_in"])
            picture.width, picture.height = Inches(fit["w_in"]), Inches(fit["h_in"])
        else:
            fit = {"x_in": box["x_in"], "y_in": box["y_in"], "w_in": box["w_in"],
                   "h_in": box["h_in"], "status": "unknown_aspect"}
        self._set_alt_text(picture, self._figure_caption(figure))
        record["figures"].append({
            "path": self._rel(path), "label": figure.get("label"),
            "intrinsic": {"w_px": width, "h_px": height, "aspect": round(width / height, 4) if width and height else None},
            "displayed": {"x_in": fit["x_in"], "y_in": fit["y_in"], "w_in": fit["w_in"], "h_in": fit["h_in"],
                          "aspect": round(fit["w_in"] / fit["h_in"], 4) if fit["h_in"] else None},
            "fit": "contain", "placeholder_idx": ph_idx,
            "status": "placeholder-inserted", "error": error,
        })
        record["placeholders"].append({
            "kind": "picture_placeholder", "type": "PICTURE",
            "idx": ph_idx, "name": ph_name,
            "box": box, "geometry_inherited": False,
            "note": "picture placeholder anchors the figure; contain-fit materializes geometry to avoid distortion",
        })
        return box["h_in"]

    def _resolve_figure_path(self, figure: dict) -> Path | None:
        raw = figure.get("path")
        if not raw:
            return None
        path = Path(raw)
        if path.is_absolute():
            return path
        return self.workdir / path

    def _rel(self, path: Path) -> str:
        try:
            return path.resolve().relative_to(self.workdir.resolve()).as_posix()
        except (ValueError, OSError):
            return path.name

    def _contain_box(self, box: dict, aspect: float) -> dict:
        box_aspect = box["w_in"] / box["h_in"] if box["h_in"] else 1
        if aspect >= box_aspect:
            width = box["w_in"]
            height = width / aspect
        else:
            height = box["h_in"]
            width = height * aspect
        return _box(box["x_in"] + (box["w_in"] - width) / 2,
                    box["y_in"] + (box["h_in"] - height) / 2, width, height)

    def _place_one_figure(self, slide, figure: dict, area: dict, record: dict) -> None:
        path = self._resolve_figure_path(figure)
        if path is None or not path.exists():
            self._missing_figure(slide, figure, area, record)
            return
        width, height, error = self._figure_intrinsic(path)
        try:
            if width and height:
                if (figure.get("fit") or "contain") == "cover" and figure.get("crop_allowed"):
                    picture = slide.shapes.add_picture(str(path), Inches(area["x_in"]), Inches(area["y_in"]),
                                                       Inches(area["w_in"]), Inches(area["h_in"]))
                    self._apply_cover_crop(picture, width / height, area)
                    fit = dict(area, status="cover_crop")
                else:
                    fit = self._contain_box(area, width / height)
                    picture = slide.shapes.add_picture(str(path), Inches(fit["x_in"]), Inches(fit["y_in"]),
                                                       Inches(fit["w_in"]), Inches(fit["h_in"]))
            else:
                picture = slide.shapes.add_picture(str(path), Inches(area["x_in"]), Inches(area["y_in"]),
                                                   Inches(area["w_in"]), Inches(area["h_in"]))
                fit = dict(area, status="unknown_aspect")
        except Exception as exc:
            self._deviation(record, "figure_insert_failed", {
                "figure": figure.get("caption"), "path": self._rel(path), "error": str(exc)})
            self._missing_figure(slide, figure, area, record)
            return
        self._set_alt_text(picture, self._figure_caption(figure) or "figure")
        record["figures"].append({
            "path": self._rel(path), "label": figure.get("label"),
            "intrinsic": {"w_px": width, "h_px": height,
                          "aspect": round(width / height, 4) if width and height else None},
            "displayed": {"x_in": round(fit["x_in"], 4), "y_in": round(fit["y_in"], 4),
                          "w_in": round(fit["w_in"], 4), "h_in": round(fit["h_in"], 4),
                          "aspect": round(fit["w_in"] / fit["h_in"], 4) if fit["h_in"] else None},
            "fit": figure.get("fit") or "contain", "status": fit.get("status", "ok"),
            "error": error,
        })

    def _apply_cover_crop(self, picture, image_aspect: float, area: dict) -> None:
        box_aspect = area["w_in"] / area["h_in"] if area["h_in"] else 1
        if image_aspect > box_aspect:
            total = 1 - box_aspect / image_aspect
            picture.crop_left = picture.crop_right = total / 2
        else:
            total = 1 - image_aspect / box_aspect
            picture.crop_top = picture.crop_bottom = total / 2

    def _set_alt_text(self, shape, text: str) -> None:
        try:
            shape._element._nvXxPr.cNvPr.set("descr", text[:200])
        except Exception:
            pass

    def _missing_figure(self, slide, figure: dict, area: dict, record: dict) -> None:
        frame = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(area["x_in"]), Inches(area["y_in"]),
                                       Inches(area["w_in"]), Inches(area["h_in"]))
        frame.name = "Missing Figure Frame"
        frame.fill.background()
        frame.line.width = Pt(1.0)
        frame.line.dash_style = 4  # dash
        try:
            frame.shadow.inherit = False
        except Exception:
            pass
        tf = frame.text_frame
        tf.word_wrap = True
        caption = self._figure_caption(figure) or "未命名图表"
        paragraph = tf.paragraphs[0]
        paragraph.alignment = PP_ALIGN.CENTER
        run = paragraph.add_run()
        run.text = f"图表不可用：{caption}\n源文件缺失或无法读取"
        run.font.size = Pt(self.ladder["caption"])
        set_theme_font(run)
        record["figures"].append({
            "path": figure.get("path"), "label": figure.get("label"),
            "status": "missing", "fit": "placeholder-frame",
            "source": figure.get("source"),
        })
        record["warnings"].append(f"figure source missing: {figure.get('path') or figure.get('caption')}")

    def _add_caption(self, slide, caption: str, box: dict, record: dict) -> None:
        textbox = self._add_textbox(slide, box, "Figure Caption")
        tf = textbox.text_frame
        tf.word_wrap = True
        tf.margin_left = tf.margin_right = Inches(0.02)
        tf.margin_top = tf.margin_bottom = Emu(0)
        size = self.ladder["caption"]
        lines = wrap_line_count(caption, size, box["w_in"] * 72 - 4)
        while lines > 2 and size > self.ladder["min_caption"]:
            size -= 0.5
            lines = wrap_line_count(caption, size, box["w_in"] * 72 - 4)
        if lines > 2:
            caption = caption[:120].rstrip() + "…"
        paragraph = tf.paragraphs[0]
        run = paragraph.add_run()
        run.text = caption
        run.font.size = Pt(size)
        set_theme_font(run)
        set_scheme_color(run, "tx2")

    # -- tables, charts -------------------------------------------------
    def _place_table(self, slide, table_spec: dict, area: dict, record: dict) -> float:
        rows = [list(row) for row in (table_spec.get("rows") or []) if row]
        if not rows:
            return 0.0
        col_count = max(len(row) for row in rows)
        if col_count>6 or len(rows)>8 or any(len(row)!=col_count for row in rows):
            raise ValueError('split or align the table without losing any cell')
        rows = [row[:col_count] + [""] * (col_count - len(row[:col_count])) for row in rows]
        header = rows[0]
        body = rows[1:]
        row_cap = max(2, min(len(rows), 8))
        overflow_rows = rows[row_cap:]
        rows = rows[:row_cap]
        weights = []
        for col in range(col_count):
            longest = max((len(str(row[col])) for row in rows), default=4)
            weights.append(clamp(longest, 6, 40))
        total_weight = sum(weights) or 1
        widths = [area["w_in"] * weight / total_weight for weight in weights]
        header_h = 0.44
        body_h = max(0.30, (area["h_in"] - header_h) / max(1, len(rows) - 1))
        frame = slide.shapes.add_table(len(rows), col_count, Inches(area["x_in"]), Inches(area["y_in"]),
                                       Inches(area["w_in"]), Inches(header_h + body_h * (len(rows) - 1)))
        table = frame.table
        for col, width in enumerate(widths):
            table.columns[col].width = Inches(width)
        table.rows[0].height = Inches(header_h)
        for index in range(1, len(rows)):
            table.rows[index].height = Inches(body_h)
        base_size = self.ladder["body_l2"]
        for row_index, row in enumerate(rows):
            for col_index, value in enumerate(row):
                cell = table.cell(row_index, col_index)
                cell.margin_left = cell.margin_right = Inches(0.06)
                cell.margin_top = cell.margin_bottom = Inches(0.03)
                tf = cell.text_frame
                tf.word_wrap = True
                text = str(value)
                lines = wrap_line_count(text, base_size, (widths[col_index] - 0.12) * 72)
                cell_size = base_size
                row_h = header_h if row_index == 0 else body_h
                while lines * cell_size * 1.2 / 72 + 0.06 > row_h and cell_size > self.ladder["min_caption"]:
                    cell_size -= 0.5
                    lines = wrap_line_count(text, cell_size, (widths[col_index] - 0.12) * 72)
                if lines * cell_size * 1.2 / 72 + 0.06 > row_h:
                    raise ValueError(f'table cell ({row_index},{col_index}) exceeds its box; split the table')
                tf.clear()
                paragraph = tf.paragraphs[0]
                run = paragraph.add_run()
                run.text = text
                run.font.size = Pt(cell_size)
                if row_index == 0:
                    run.font.bold = True
        if overflow_rows:
            self._deviation(record, "table_rows_truncated", {
                "dropped_rows": len(overflow_rows),
                "reason": "table exceeded the content box row cap",
                "first_dropped": [str(c)[:40] for c in overflow_rows[0][:4]],
            })
        record["tables"].append({"rows": len(rows), "columns": col_count,
                                 "header": header[:6], "truncated_rows": len(overflow_rows),
                                 "caption": table_spec.get("caption"),
                                 "source": table_spec.get("source")})
        return header_h + body_h * (len(rows) - 1)

    def _place_chart(self, slide, chart_spec: dict, area: dict, record: dict) -> float:
        categories = [str(c) for c in chart_spec.get("categories") or []]
        series = chart_spec.get("series") or []
        if not categories or not series:
            return 0.0
        kind = (chart_spec.get("chart_type") or "column").lower()
        chart_type = {"column": XL_CHART_TYPE.COLUMN_CLUSTERED, "bar": XL_CHART_TYPE.BAR_CLUSTERED,
                      "line": XL_CHART_TYPE.LINE_MARKERS, "pie": XL_CHART_TYPE.PIE}.get(kind,
                                                                                       XL_CHART_TYPE.COLUMN_CLUSTERED)
        data = CategoryChartData()
        data.categories = categories
        for item in series:
            values = []
            for value in item.get("values") or []:
                try:
                    values.append(float(value) if value is not None else None)
                except (TypeError, ValueError):
                    values.append(None)
            if len(values) < len(categories):
                values += [None] * (len(categories) - len(values))
            data.add_series(item.get("name") or "系列", values[:len(categories)])
        try:
            frame = slide.shapes.add_chart(chart_type, Inches(area["x_in"]), Inches(area["y_in"]),
                                           Inches(area["w_in"]), Inches(area["h_in"]), data)
        except Exception as exc:
            self._deviation(record, "chart_insert_failed", {"error": str(exc)})
            return 0.0
        chart = frame.chart
        chart.font.size = Pt(self.ladder["caption"])
        if kind in ('column','bar'):
            data_values = [float(v) for s in series for v in s['values'] if v is not None]
            if data_values and min(data_values) >= 0:
                chart.value_axis.minimum_scale = 0.0
            elif data_values and max(data_values) <= 0:
                chart.value_axis.maximum_scale = 0.0
            if chart_spec.get('show_values'):
                plot = chart.plots[0]
                plot.has_data_labels = True
                labels = plot.data_labels
                labels.show_value = True
                labels.number_format = chart_spec.get('number_format','General')
                labels.position = XL_LABEL_POSITION.OUTSIDE_END
                labels.font.size = Pt(self.ladder['caption'])
                if data_values and min(data_values) >= 0 and max(data_values)>0:
                    chart.value_axis.maximum_scale = max(data_values)*1.25
        chart.has_legend = len(series) > 1
        if chart.has_legend:
            chart.legend.position = XL_LEGEND_POSITION.BOTTOM
            chart.legend.include_in_layout = False
            chart.legend.font.size = Pt(self.ladder["caption"] - 0.5)
        if chart_spec.get("title"):
            chart.has_title = True
            chart.chart_title.text_frame.text = str(chart_spec["title"])[:120]
        record["charts"].append({"chart_type": kind, "categories": len(categories),
                                 "series": [s.get("name") for s in series],
                                 "editable": True, "source": chart_spec.get("source")})
        return area["h_in"]

    # -- misc slide elements -------------------------------------------
    def _add_textbox(self, slide, box: dict, name: str):
        textbox = slide.shapes.add_textbox(Inches(box["x_in"]), Inches(box["y_in"]),
                                           Inches(box["w_in"]), Inches(box["h_in"]))
        textbox.name = name
        tf = textbox.text_frame
        tf.word_wrap = True
        tf.margin_left = tf.margin_right = Inches(0.05)
        tf.margin_top = tf.margin_bottom = Inches(0.02)
        return textbox

    def _add_takeaway(self, slide, slide_spec: dict, area: dict, record: dict) -> dict:
        text = (slide_spec.get("takeaway") or "").strip()
        if not text:
            return area
        height = 0.34
        box = _box(area["x_in"], area["y_in"] + area["h_in"] - height, area["w_in"], height)
        line_box = _box(box["x_in"], box["y_in"] - 0.05, min(1.4, box["w_in"] * 0.25), 0.025)
        _add_accent_line(slide, line_box)
        textbox = self._add_textbox(slide, box, "Takeaway")
        tf = textbox.text_frame
        tf.vertical_anchor = MSO_ANCHOR.MIDDLE
        size = self.ladder["takeaway"]
        lines = wrap_line_count("→ " + text, size, box["w_in"] * 72 - 8)
        while lines > 1 and size > self.ladder["min_body"]:
            size -= 0.5
            lines = wrap_line_count("→ " + text, size, box["w_in"] * 72 - 8)
        if lines > 1:
            text = text[:int(len(text) * 0.85)].rstrip() + "…"
            self._deviation(record, "takeaway_truncated", {"reason": "single line takeaway limit"})
        paragraph = tf.paragraphs[0]
        run = paragraph.add_run()
        run.text = "→ " + text
        run.font.size = Pt(size)
        run.font.bold = True
        set_theme_font(run)
        set_scheme_color(run, "tx1")
        return _box(area["x_in"], area["y_in"], area["w_in"], area["h_in"] - height - 0.08)

    def _add_footer_and_number(self, slide, layout_rec: dict, number: int, slide_spec: dict) -> None:
        latent = {p["type"]: p for p in layout_rec.get("latent_placeholders", [])}
        footer_text = (slide_spec.get("footer") or self.plan.get("footer") or
                       self.plan.get("deck_title") or "").strip()
        if footer_text:
            box_rec = latent.get("FOOTER")
            box = _box(box_rec["x_in"], box_rec["y_in"], box_rec["w_in"], box_rec["h_in"]) if box_rec else \
                _box(self.slide_w * 0.06, self.slide_h - 0.42, self.slide_w * 0.55, 0.28)
            textbox = self._add_textbox(slide, box, "Footer")
            tf = textbox.text_frame
            tf.margin_top = tf.margin_bottom = Emu(0)
            paragraph = tf.paragraphs[0]
            run = paragraph.add_run()
            run.text = footer_text[:90]
            run.font.size = Pt(self.ladder["footnote"])
            set_theme_font(run)
            set_scheme_color(run, "tx2")
        box_rec = latent.get("SLIDE_NUMBER")
        box = _box(box_rec["x_in"], box_rec["y_in"], box_rec["w_in"], box_rec["h_in"]) if box_rec else \
            _box(self.slide_w - 1.15, self.slide_h - 0.42, 1.0, 0.28)
        add_slide_number_field(slide, box, number, self.ladder)

    def _set_notes(self, slide, slide_spec: dict) -> int:
        notes = []
        if slide_spec.get("notes"):
            notes.append(slide_spec["notes"])
        if slide_spec.get("_full_title_in_notes"):
            notes.append(f"完整标题（页内因版心截断）：{slide_spec['_full_title_in_notes']}")
        if slide_spec.get("_dropped_bullets"):
            notes.append("因版心容量移至备注的要点：\n" + "\n".join(slide_spec["_dropped_bullets"]))
        evidence = slide_spec.get("evidence") or []
        if evidence:
            lines = []
            for item in evidence:
                line = f"- {item.get('source') or '?'}: {item.get('locator') or '?'}"
                if item.get("note"):
                    line += f" — {item['note']}"
                lines.append(line)
            notes.append("证据定位 / Evidence:\n" + "\n".join(lines))
        if slide_spec.get("omitted_items"):
            notes.append("省略项 / Omitted:\n" + "\n".join(
                f"- {item.get('item')}: {item.get('reason')}" for item in slide_spec["omitted_items"]))
        text = "\n\n".join(notes)
        if text:
            slide.notes_slide.notes_text_frame.text = text
        return len(text)

    # -- records --------------------------------------------------------
    def _record_synth(self, record: dict, reason: str, box: dict) -> None:
        record["synthesized"].append({"reason": reason, "box": box})
        self.report["synthesized"].append({"slide": record.get("plan_id"), "reason": reason})

    def _deviation(self, record: dict, kind: str, detail: dict) -> None:
        entry = {"kind": kind, "slide": record.get("plan_id"), **detail}
        record["deviations"].append(entry)
        self.report["deviations"].append(entry)

    def _truncate_to_fit(self, text: str, width_in: float, insets: dict, size_pt: float) -> str:
        width_pt = (width_in - insets["left"] - insets["right"]) * 72
        truncated = text
        while truncated and wrap_line_count(truncated, size_pt, width_pt) > 2:
            truncated = truncated[:max(1, int(len(truncated) * 0.9))].rstrip()
        if truncated != text:
            return truncated.rstrip("，,。.；; ") + "…"
        return text

    def _truncate_plain(self, text: str, width_in: float, insets: dict, size_pt: float) -> str:
        width_pt = (width_in - insets["left"] - insets["right"]) * 72
        truncated = text
        while truncated and wrap_line_count(truncated, size_pt, width_pt) > 3:
            truncated = truncated[:max(1, int(len(truncated) * 0.88))].rstrip()
        return truncated.rstrip("，,。.；; ") + ("…" if truncated != text else "")

    # -- per-slide orchestration ----------------------------------------
    def build_slide(self, index: int, slide_spec: dict) -> dict:
        if slide_spec.get("omit"):
            return {"plan_id": slide_spec.get("plan_id"), "omitted": True,
                    "reason": slide_spec.get("omission_reason")}
        layout_id, selection_reason = self._layout_for(slide_spec)
        layout = self.layout_by_id[layout_id]
        layout_rec = self.layout_rec_by_id.get(layout_id, {
            "layout_id": layout_id, "name": layout.name,
            "title_box": None, "content_box": None, "latent_placeholders": [],
            "placeholders": [],
        })
        slide = self.prs.slides.add_slide(layout)
        record = {
            "plan_id": slide_spec.get("plan_id"), "slide_index": index,
            "role": slide_spec.get("role"),
            "layout": {"layout_id": layout_id, "name": layout.name,
                       "type": layout_rec.get("type"), "master_index": layout_rec.get("master_index"),
                       "selection": selection_reason},
            "placeholders": [], "synthesized": [], "fit": [], "figures": [],
            "tables": [], "charts": [], "deviations": [], "warnings": [],
            "evidence": slide_spec.get("evidence", []),
            "background_inherited": not layout_rec.get("background_override", False),
        }
        self._write_title(slide, slide_spec, layout_rec, record)
        area = layout_rec.get("content_box") or _box(self.slide_w * 0.06, self.slide_h * 0.2,
                                                    self.slide_w * 0.88, self.slide_h * 0.66)
        role = slide_spec.get("role")
        bullets = slide_spec.get("bullets") or []
        figures = [item for item in slide_spec.get("figures") or [] if not item.get("omit")]
        tables = slide_spec.get("tables") or []
        charts = slide_spec.get("charts") or []
        if role == "cover":
            subtitle = (slide_spec.get("subtitle") or "").strip()
            subtitle_ph = _find_placeholder(slide, {"SUBTITLE"})
            if subtitle:
                if subtitle_ph is not None:
                    self._fill_simple(subtitle_ph, subtitle, self.ladder["body_l2"], record,
                                      kind="subtitle_placeholder")
                else:
                    sub_box = _box(area["x_in"], max(area["y_in"], self.slide_h * 0.5),
                                   area["w_in"], min(1.0, area["h_in"] * 0.3))
                    self._fill_synth_text(slide, sub_box, subtitle, self.ladder["body_l2"], record,
                                          name="Synthesized Subtitle", color="tx2")
            if bullets:
                if subtitle and subtitle_ph is not None:
                    # Do not overwrite the subtitle placeholder with bullets.
                    bullet_box = _box(area["x_in"], area["y_in"] + min(area["h_in"] * 0.5, 1.2),
                                      area["w_in"], max(0.5, area["h_in"] * 0.35))
                    self._write_bullets(slide, slide_spec, layout_rec, record, bullets[:4],
                                        box_override=bullet_box)
                else:
                    self._write_bullets(slide, slide_spec, layout_rec, record, bullets[:4])
        elif role == "section":
            if bullets:
                self._write_bullets(slide, slide_spec, layout_rec, record, bullets[:3])
        else:
            area = self._add_takeaway(slide, slide_spec, area, record)
            media = [("table", item) for item in tables] + [("chart", item) for item in charts]
            table_area = None
            if media:
                if figures or bullets:
                    table_h = min(area["h_in"] * 0.40, 3.0)
                    if charts and not figures and len(bullets)<=2:
                        table_h = max(table_h,area['h_in']*0.66)
                    elif figures and len(tables)==1 and not charts and len(tables[0]['rows'])<=3:
                        table_h = min(table_h,1.48)
                    table_area = _box(area["x_in"], area["y_in"] + area["h_in"] - table_h,
                                      area["w_in"], table_h)
                    area = _box(area["x_in"], area["y_in"], area["w_in"],
                                area["h_in"] - table_h - 0.08)
                else:
                    table_area = area
            if figures:
                picture_ph = _find_placeholder(slide, PICTURE_TYPES)
                body_ph = _find_placeholder(slide, BODY_TYPES)
                if picture_ph is not None and len(figures) == 1:
                    self._place_figures(slide, slide_spec, layout_rec, record, area)
                    if bullets:
                        self._write_bullets(slide, slide_spec, layout_rec, record, bullets)
                    elif body_ph is not None:
                        caption = self._figure_caption(figures[0])
                        if caption:
                            self._fill_simple(body_ph, caption, self.ladder["caption"], record,
                                              kind="caption_placeholder")
                else:
                    bullets_h = 0.0
                    if bullets:
                        bullet_fit = fit_block(
                            [{"text": b.get("text", ""),
                              "level": min(int(b.get("level") or 0), 2),
                              "indent_pt": 18 * (min(int(b.get("level") or 0), 2) + 1)}
                             for b in bullets],
                            area["w_in"], area["h_in"] * 0.45, dict(DEFAULT_INSETS_IN),
                            [self.ladder["body_l1"], self.ladder["body_l2"], self.ladder["body_l3"]],
                            _min_size_list("body", self.ladder))
                        bullets_h = min(area["h_in"] * 0.45, bullet_fit["est_height_pt"] / 72 + 0.12)
                    figure_area = _box(area["x_in"], area["y_in"] + bullets_h + (0.08 if bullets_h else 0),
                                       area["w_in"], area["h_in"] - bullets_h - (0.08 if bullets_h else 0))
                    self._place_figures(slide, slide_spec, layout_rec, record, figure_area)
                    if bullets:
                        bullet_box = _box(area["x_in"], area["y_in"], area["w_in"], max(0.4, bullets_h))
                        if body_ph is not None:
                            self._write_bullets(slide, slide_spec, layout_rec, record, bullets,
                                                fit_box=bullet_box)
                        else:
                            self._write_bullets(slide, slide_spec, layout_rec, record, bullets,
                                                box_override=bullet_box)
            elif bullets:
                self._write_bullets(slide, slide_spec, layout_rec, record, bullets)
            if table_area is not None and media:
                height = table_area["h_in"] / len(media)
                for position, (kind, spec) in enumerate(media):
                    sub_area = _box(table_area["x_in"], table_area["y_in"] + position * height,
                                    table_area["w_in"], max(0.3, height - 0.05))
                    if kind == "table":
                        self._place_table(slide, spec, sub_area, record)
                    else:
                        self._place_chart(slide, spec, sub_area, record)
        if not (role == "cover"):
            self._add_footer_and_number(slide, layout_rec, index, slide_spec)
        record["notes_chars"] = self._set_notes(slide, slide_spec)
        return record

    def _fill_simple(self, shape, text: str, size: float, record: dict, kind: str) -> None:
        tf = shape.text_frame
        tf.clear()
        tf.word_wrap = True
        paragraph = tf.paragraphs[0]
        run = paragraph.add_run()
        run.text = text
        run.font.size = Pt(round(size * 2) / 2)
        record["placeholders"].append({
            "kind": kind, "type": _ph_type(shape), "idx": shape.placeholder_format.idx,
            "name": shape.name, "chars": len(text),
            "geometry_inherited": not _explicit_xfrm(shape),
        })

    def _fill_synth_text(self, slide, box: dict, text: str, size: float, record: dict,
                         name: str, color: str = "tx1") -> None:
        textbox = self._add_textbox(slide, box, name)
        tf = textbox.text_frame
        fit = fit_block([{"text": text, "level": 0}], box["w_in"], box["h_in"],
                        dict(DEFAULT_INSETS_IN), [size] * 3, [self.ladder["min_body"]] * 3)
        paragraph = tf.paragraphs[0]
        run = paragraph.add_run()
        shown = text
        if fit["status"] == "overflow":
            shown = self._truncate_to_fit(text, box["w_in"], dict(DEFAULT_INSETS_IN),
                                          max(self.ladder["min_body"], fit["sizes"][0]))
            self._deviation(record, "subtitle_truncated", {"full": text, "displayed": shown,
                                                           "reason": "subtitle did not fit at the floor"})
        run.text = shown
        run.font.size = Pt(round(max(self.ladder["min_body"], fit["sizes"][0]) * 2) / 2)
        set_theme_font(run)
        set_scheme_color(run, color)
        self._record_synth(record, f"{name} synthesized", box)

    def run(self, out_path: str | Path) -> dict:
        self._clear_template_slides()
        number = 0
        for slide_spec in self.plan.get("slides", []):
            if slide_spec.get("omit"):
                self.report["slides"].append({"plan_id": slide_spec.get("plan_id"),
                                              "omitted": True,
                                              "reason": slide_spec.get("omission_reason")})
                continue
            number += 1
            record = self.build_slide(number, slide_spec)
            self.report["slides"].append(record)
            layout_id = record["layout"]["layout_id"]
            self.report["layout_usage"][layout_id] = self.report["layout_usage"].get(layout_id, 0) + 1
        out_path = Path(out_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        self.prs.save(str(out_path))
        slides = [s for s in self.report["slides"] if not s.get("omitted")]
        self.report["totals"] = {
            "slides_built": len(slides),
            "slides_omitted": len(self.report["slides"]) - len(slides),
            "layouts_used": len(self.report["layout_usage"]),
            "placeholder_shapes": sum(len(s["placeholders"]) for s in slides),
            "synthesized_shapes": sum(len(s["synthesized"]) for s in slides),
            "fits_shrunk": sum(1 for s in slides for f in s["fit"] if f["status"] == "shrunk"),
            "fits_overflow": sum(1 for s in slides for f in s["fit"] if f["status"] == "overflow"),
            "figures_placed": sum(1 for s in slides for f in s["figures"] if f["status"] != "missing"),
            "figures_missing": sum(1 for s in slides for f in s["figures"] if f["status"] == "missing"),
            "tables_placed": sum(len(s["tables"]) for s in slides),
            "charts_placed": sum(len(s["charts"]) for s in slides),
            "deviations": len(self.report["deviations"]),
        }
        return self.report


def _explicit_xfrm(shape) -> bool:
    sp_pr = shape._element.find(f"{P}spPr")
    return sp_pr is not None and sp_pr.find(f"{A}xfrm") is not None


def build_deck(template_path: str | Path, profile: dict, plan: dict, workdir: str | Path,
               out_path: str | Path, ladder: dict) -> dict:
    builder = DeckBuilder(template_path, profile, plan, workdir, ladder)
    return builder.run(out_path)
