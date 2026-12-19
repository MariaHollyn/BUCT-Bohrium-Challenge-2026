#!/usr/bin/env python3
"""Verification of the built deck against the template, plan and sources.

Checks are independent of the builder: the pptx is re-opened and inspected.
"""
from __future__ import annotations

import re
import unicodedata
import zipfile
from pathlib import Path

from pptx import Presentation

from df_common import (
    block_height_pt, contrast_ratio, emu_to_in, extract_numbers,
    is_picture, sha256_bytes, sha256_file, wrap_line_count,
)
from df_source import locate_number

A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
TITLE_TYPES = {"TITLE", "CENTER_TITLE", "VERTICAL_TITLE"}
BODY_TYPES = {"BODY", "OBJECT", "SUBTITLE", "VERTICAL_BODY", "VERTICAL_OBJECT"}
LATENT_TYPES = {"DATE", "FOOTER", "SLIDE_NUMBER"}
LABEL_RE = re.compile(r"(?:Fig(?:ure)?\.?|图|Table|Tab\.?|表)\s*([0-9]+[A-Za-z]?)", re.I)


def _ph_type(shape) -> str:
    return str(shape.placeholder_format.type).split(" ")[0]


def _shape_text(shape) -> str:
    if not shape.has_text_frame:
        return ""
    return shape.text_frame.text


def _iter_runs(shape):
    if not shape.has_text_frame:
        return
    for paragraph in shape.text_frame.paragraphs:
        for run in paragraph.runs:
            yield paragraph, run


def _iter_all_runs(slide):
    for shape in slide.shapes:
        if shape.has_text_frame:
            yield from _iter_runs(shape)
        elif getattr(shape, "has_table", False):
            for row in shape.table.rows:
                for cell in row.cells:
                    for paragraph in cell.text_frame.paragraphs:
                        for run in paragraph.runs:
                            yield paragraph, run


def _explicit_xfrm(shape) -> bool:
    sp_pr = shape._element.find(f"{P}spPr")
    return sp_pr is not None and sp_pr.find(f"{A}xfrm") is not None


def _run_typeface(run) -> list[str]:
    r_pr = run._r.find(f"{A}rPr")
    if r_pr is None:
        return []
    values = []
    for tag in ("latin", "ea", "cs"):
        element = r_pr.find(f"{A}{tag}")
        if element is not None and element.get("typeface"):
            values.append(element.get("typeface"))
    return values


def _run_color(run) -> tuple[str, str] | None:
    r_pr = run._r.find(f"{A}rPr")
    if r_pr is None:
        return None
    fill = r_pr.find(f"{A}solidFill")
    if fill is None:
        return None
    scheme = fill.find(f"{A}schemeClr")
    if scheme is not None:
        return ("scheme", scheme.get("val"))
    srgb = fill.find(f"{A}srgbClr")
    if srgb is not None:
        return ("srgb", srgb.get("val"))
    return None


def _effective_size(profile: dict, layout_rec: dict, shape, paragraph, run) -> float:
    if run.font.size:
        return float(run.font.size.pt)
    p_pr = paragraph._p.find(f"{A}pPr")
    if p_pr is not None:
        def_rpr = p_pr.find(f"{A}defRPr")
        if def_rpr is not None and def_rpr.get("sz"):
            return int(def_rpr.get("sz")) / 100.0
    master_index = layout_rec.get("master_index", 0)
    masters = profile.get("masters") or []
    styles = masters[master_index]["styles"] if master_index < len(masters) else {}
    is_title = shape.is_placeholder and _ph_type(shape) in TITLE_TYPES
    kind = "title" if is_title else "body"
    level = min(int(paragraph.level or 0), 8)
    style = styles.get(kind, {}).get(level)
    if style and style.get("size_pt"):
        return float(style["size_pt"])
    return 32.0 if is_title else 20.0


def _shape_insets(shape) -> dict:
    left = right = 91440
    top = bottom = 45720
    body_pr = shape._element.find(f".//{A}bodyPr")
    if body_pr is not None:
        left = int(body_pr.get("lIns", left))
        right = int(body_pr.get("rIns", right))
        top = int(body_pr.get("tIns", top))
        bottom = int(body_pr.get("bIns", bottom))
    return {k: v / 914400 for k, v in (("left", left), ("right", right), ("top", top), ("bottom", bottom))}


def _shape_anchor(shape) -> str:
    body_pr = shape._element.find(f".//{A}bodyPr")
    return body_pr.get("anchor", "t") if body_pr is not None else "t"


def _est_text_height_in(profile: dict, layout_rec: dict, shape) -> tuple[float, int]:
    paragraphs = []
    for paragraph in shape.text_frame.paragraphs:
        text = "".join(run.text for run in paragraph.runs) or paragraph.text
        if not text.strip():
            continue
        sizes = [_effective_size(profile, layout_rec, shape, paragraph, run) for run in paragraph.runs]
        size = max(sizes) if sizes else 20.0
        mar_l = 0.0
        p_pr = paragraph._p.find(f"{A}pPr")
        if p_pr is not None and p_pr.get("marL"):
            mar_l = int(p_pr.get("marL")) / 12700.0
        paragraphs.append({"text": text, "size": size, "indent_pt": mar_l,
                           "space_after": max(2.0, size * 0.2)})
    insets = _shape_insets(shape)
    width_pt = max(1.0, (emu_to_in(shape.width) - insets["left"] - insets["right"]) * 72)
    height_pt = block_height_pt(paragraphs, width_pt) if paragraphs else 0.0
    return height_pt / 72.0, len(paragraphs)


def _intrinsic_aspect(picture) -> float | None:
    try:
        width_px, height_px = picture.image.size
        return width_px / height_px if height_px else None
    except Exception:
        return None


def _picture_effective_aspect(picture) -> float | None:
    frame_w = emu_to_in(picture.width)
    frame_h = emu_to_in(picture.height)
    if frame_w <= 0 or frame_h <= 0:
        return None
    crop_l = float(getattr(picture, "crop_left", 0) or 0)
    crop_r = float(getattr(picture, "crop_right", 0) or 0)
    crop_t = float(getattr(picture, "crop_top", 0) or 0)
    crop_b = float(getattr(picture, "crop_bottom", 0) or 0)
    # The frame already represents the visible fraction of the source. Undo
    # the crop to estimate the aspect of the complete image at this scale.
    visible_w = 1 - crop_l - crop_r
    visible_h = 1 - crop_t - crop_b
    if visible_w <= 0 or visible_h <= 0:
        return None
    return frame_w / frame_h * visible_h / visible_w


def _overlap(a: dict, b: dict) -> float:
    x0 = max(a["x"], b["x"])
    y0 = max(a["y"], b["y"])
    x1 = min(a["x"] + a["w"], b["x"] + b["w"])
    y1 = min(a["y"] + a["h"], b["y"] + b["h"])
    if x1 <= x0 or y1 <= y0:
        return 0.0
    inter = (x1 - x0) * (y1 - y0)
    smaller = min(a["w"] * a["h"], b["w"] * b["h"]) or 1
    return inter / smaller


def _norm_cell(value) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", "" if value is None else str(value)))


def verify_deck(pptx_path: str | Path, profile: dict, plan: dict, digest: dict,
                build_report: dict, workdir: str | Path) -> dict:
    pptx_path = Path(pptx_path)
    checks: list[dict] = []

    def add(category: str, severity: str, message: str, slide: int | None = None, detail=None):
        checks.append({"category": category, "severity": severity, "slide": slide,
                       "message": message, "detail": detail or {}})

    integrity = {"zip_ok": True, "zip_error": None, "slide_count": 0}
    try:
        with zipfile.ZipFile(pptx_path) as archive:
            bad = archive.testzip()
            if bad:
                integrity["zip_ok"] = False
                integrity["zip_error"] = f"corrupt member: {bad}"
    except Exception as exc:
        integrity["zip_ok"] = False
        integrity["zip_error"] = str(exc)
    if not integrity["zip_ok"]:
        add("integrity", "fail", f"pptx zip integrity failed: {integrity['zip_error']}")
        return {"status": "fail", "checks": checks, "summary": {"fail": 1, "warn": 0, "info": 0}}
    prs = Presentation(str(pptx_path))
    integrity["slide_count"] = len(prs.slides)
    expected = sum(1 for s in plan.get("slides", []) if not s.get("omit"))
    if len(prs.slides) != expected:
        add("count", "fail", f"slide count {len(prs.slides)} != plan {expected}")
    else:
        add("count", "info", f"slide count matches plan ({expected})")

    layout_rec_by_id = {rec["layout_id"]: rec for rec in profile.get("layouts", [])}
    # Several masters may have identically named layouts. Follow the actual
    # layout part and its owning master, not the display name alone.
    layouts = {layout.part: (f"m{mi}l{li}", master.part)
               for mi, master in enumerate(prs.slide_masters)
               for li, layout in enumerate(master.slide_layouts)}
    planned_by_id = {s.get("plan_id"): s for s in plan.get("slides", []) if not s.get("omit")}
    theme_colors = profile.get("theme", {}).get("colors", {})
    bg_hex = theme_colors.get("lt1") or theme_colors.get("bg1") or "FFFFFF"
    font_entries = (profile.get("fonts", {}) or {}).get("theme", {})
    declared_fonts = set()
    for entry in font_entries.values():
        declared_fonts.add((entry.get("family") or "").lower())
        for fallback in entry.get("fallback", []):
            declared_fonts.add(fallback.lower())

    per_slide = []
    all_typefaces: set[str] = set()
    theme_refs = 0
    explicit_sizes: list[float] = []
    title_sizes_by_layout: dict[str, list[float]] = {}
    page_numbers: list[tuple[int, str]] = []
    figure_labels = []
    referenced_labels = set()
    number_issues = 0
    aspect_issues = 0
    overlap_issues = 0
    overflow_issues = 0
    contrast_issues = 0
    notes_issues = 0
    placeholder_inherited = 0
    placeholder_materialized = 0
    background_inherited = 0

    for slide_index, slide in enumerate(prs.slides, start=1):
        layout = slide.slide_layout
        layout_id, master_part = layouts.get(layout.part, (None, None))
        layout_rec = layout_rec_by_id.get(layout_id or "", {})
        planned_list = list(planned_by_id.values())
        plan_slide = planned_list[slide_index - 1] if slide_index - 1 < len(planned_list) else {}
        entry = {"slide": slide_index, "plan_id": plan_slide.get("plan_id"),
                 "layout": layout.name, "layout_id": layout_id,
                 "role": plan_slide.get("role"), "issues": []}
        if layout_id is None or layout_rec.get("name") != layout.name or layout.slide_master.part is not master_part:
            add("inheritance", "fail",
                f"slide {slide_index} uses layout {layout.name!r} not from the template", slide_index)
        selected = plan_slide.get("layout_id") or (profile.get("role_map", {}).get(plan_slide.get("role")) or {}).get("layout_id")
        if selected and layout_id != selected:
            add("inheritance", "fail", f"slide {slide_index}: layout {layout_id} != requested {selected}", slide_index)
        if layout.slide_master is not None:
            entry["master"] = getattr(layout.slide_master, "name", None) or "master"

        if slide._element.find(f"{P}cSld/{P}bg") is None:
            background_inherited += 1
        else:
            add("inheritance", "warn", f"slide {slide_index} overrides the master background", slide_index)

        layout_ph_idxs = {p.placeholder_format.idx for p in layout.placeholders}
        for shape in slide.placeholders:
            idx = shape.placeholder_format.idx
            ptype = _ph_type(shape)
            if idx not in layout_ph_idxs:
                add("inheritance", "fail",
                    f"slide {slide_index} placeholder idx={idx} ({ptype}) does not exist in layout", slide_index)
            if _explicit_xfrm(shape):
                placeholder_materialized += 1
                entry.setdefault("materialized_placeholders", []).append({"idx": idx, "type": ptype})
            else:
                placeholder_inherited += 1
        entry["placeholders"] = [{"idx": p.placeholder_format.idx, "type": _ph_type(p),
                                  "geometry_inherited": not _explicit_xfrm(p)} for p in slide.placeholders]

        title_shapes = [p for p in slide.placeholders if _ph_type(p) in TITLE_TYPES]
        if (not title_shapes or not _shape_text(title_shapes[0]).strip()) and \
                plan_slide.get("role") not in (None, "section"):
            add("content", "warn", f"slide {slide_index} has no filled title placeholder", slide_index)

        text_rects = []
        picture_rects = []
        for shape in slide.shapes:
            if shape.has_text_frame and _shape_text(shape).strip():
                est_h, _ = _est_text_height_in(profile, layout_rec, shape)
                box_h = emu_to_in(shape.height)
                if est_h > box_h + 0.06:
                    overflow_issues += 1
                    add("overflow", "warn",
                        f"slide {slide_index} shape {shape.name!r}: estimated text height {est_h:.2f}in > box {box_h:.2f}in",
                        slide_index, {"shape": shape.name, "estimated_in": round(est_h, 3),
                                      "box_in": round(box_h, 3)})
                    entry["issues"].append("overflow")
                anchor = _shape_anchor(shape)
                top = emu_to_in(shape.top)
                if anchor == "ctr":
                    top += max(0.0, (box_h - est_h) / 2)
                elif anchor == "b":
                    top += max(0.0, box_h - est_h)
                text_rects.append({"x": emu_to_in(shape.left), "y": top,
                                   "w": emu_to_in(shape.width), "h": min(max(est_h, 0.1), box_h),
                                   "name": shape.name})
            elif is_picture(shape):
                try:
                    # Resolves a:blip/@r:embed through the slide's internal
                    # relationship. A broken link or a blank p:sp is not proof.
                    blob = shape.image.blob
                    if not blob:
                        raise ValueError("empty image part")
                except Exception as exc:
                    add("figures", "fail", f"slide {slide_index}: cannot read embedded picture {shape.name!r}: {exc}", slide_index)
                    continue
                picture_rects.append({"x": emu_to_in(shape.left), "y": emu_to_in(shape.top),
                                      "w": emu_to_in(shape.width), "h": emu_to_in(shape.height),
                                      "name": shape.name, "shape": shape, "sha256": sha256_bytes(blob)})
        for text_rect in text_rects:
            for picture_rect in picture_rects:
                ratio = _overlap(text_rect, picture_rect)
                if ratio > 0.06:
                    overlap_issues += 1
                    add("overlap", "warn",
                        f"slide {slide_index}: text {text_rect['name']!r} overlaps picture {picture_rect['name']!r} ({ratio:.0%})",
                        slide_index, {"ratio": round(ratio, 3)})
                    entry["issues"].append("overlap")

        entry["pictures"] = []
        for picture_rect in picture_rects:
            picture = picture_rect["shape"]
            intrinsic = _intrinsic_aspect(picture)
            effective = _picture_effective_aspect(picture)
            crop = [float(getattr(picture, f"crop_{side}", 0) or 0) for side in ("left", "top", "right", "bottom")]
            entry["pictures"].append({"name": picture.name, "sha256": picture_rect["sha256"],
                                      "placeholder_idx": picture.placeholder_format.idx if picture.is_placeholder else None,
                                      "crop_ltrb": crop, "intrinsic_aspect": intrinsic, "effective_aspect": effective})
            if not effective or not intrinsic:
                aspect_issues += 1
                add("aspect", "fail", f"slide {slide_index}: picture {picture.name!r} has unreadable dimensions or invalid crop", slide_index)
            if intrinsic and effective:
                deviation = abs(effective - intrinsic) / intrinsic
                if deviation > 0.02:
                    aspect_issues += 1
                    add("aspect", "fail",
                        f"slide {slide_index} picture {picture.name!r} aspect {effective:.3f} != intrinsic {intrinsic:.3f} ({deviation:.1%})",
                        slide_index, {"deviation": round(deviation, 4)})
                    entry["issues"].append("aspect_distortion")

        for paragraph, run in _iter_all_runs(slide):
            for typeface in _run_typeface(run):
                all_typefaces.add(typeface)
                if typeface.startswith("+"):
                    theme_refs += 1
                elif typeface.lower() not in declared_fonts:
                    add("fonts", "warn",
                        f"slide {slide_index}: explicit font {typeface!r} is not a theme font nor a declared fallback",
                        slide_index)
            if run.font.size:
                explicit_sizes.append(float(run.font.size.pt))
            color = _run_color(run)
            if color and run.font.size:
                kind, value = color
                hex_value = theme_colors.get(value) if kind == "scheme" else value
                if hex_value:
                    ratio = contrast_ratio(hex_value, bg_hex)
                    limit = 3.0 if run.font.size.pt >= 18 else 4.5
                    if ratio < limit:
                        contrast_issues += 1
                        add("contrast", "warn",
                            f"slide {slide_index}: contrast {ratio} < {limit} for {value} on {bg_hex}", slide_index,
                            {"ratio": ratio, "foreground": hex_value, "background": bg_hex})

        if title_shapes:
            sizes = [float(r.font.size.pt) for p in title_shapes
                     for r in p.text_frame.paragraphs[0].runs if r.font.size]
            if sizes:
                title_sizes_by_layout.setdefault(layout.name, []).append(max(sizes))

        field_texts = []
        for shape in slide.shapes:
            for field in shape._element.findall(f".//{A}fld"):
                if field.get("type") == "slidenum":
                    text_el = field.find(f"{A}t")
                    field_texts.append(text_el.text if text_el is not None else "")
        if plan_slide.get("role") != "cover":
            if not field_texts:
                add("consistency", "warn", f"slide {slide_index} has no slide-number field", slide_index)
            else:
                page_numbers.append((slide_index, field_texts[0]))
                if str(field_texts[0]) != str(slide_index):
                    add("consistency", "warn",
                        f"slide {slide_index} page number field shows {field_texts[0]!r}", slide_index)

        slide_text = "\n".join(_shape_text(s) for s in slide.shapes if s.has_text_frame)
        for match in LABEL_RE.finditer(slide_text):
            referenced_labels.add(match.group(1).lower())
        for shape in slide.shapes:
            if shape.has_text_frame and "caption" in shape.name.lower():
                for match in LABEL_RE.finditer(_shape_text(shape)):
                    figure_labels.append(match.group(1).lower())
        for match in re.finditer(r"(?:见图|参见图|see\s+fig(?:ure)?\.?)\s*([0-9]+[A-Za-z]?)", slide_text, re.I):
            if match.group(1).lower() not in figure_labels:
                add("figures", "warn",
                    f"slide {slide_index} references figure {match.group(1)} not present as a caption", slide_index)

        for shape in slide.shapes:
            if not shape.has_text_frame or shape.name in ("Footer", "Synthesized Slide Number"):
                continue
            for paragraph in shape.text_frame.paragraphs:
                for run in paragraph.runs:
                    context = run.text
                    for token in extract_numbers(context):
                        if re.search(r"(?:fig|figure|图|table|tab|表)\s*\.?\s*" + re.escape(token),
                                     context, re.I):
                            continue
                        if not locate_number(digest, token):
                            number_issues += 1
                            add("numbers", "warn",
                                f"slide {slide_index}: number {token!r} not found in source digest",
                                slide_index, {"context": context[:80]})

        # Plan data actually landed in the deck (tables, charts, figures)
        built_tables = [shape.table for shape in slide.shapes if getattr(shape, "has_table", False)]
        entry["native_tables"] = len(built_tables)
        for spec_index, spec in enumerate(plan_slide.get("tables") or []):
            rows = spec.get("rows") or []
            if not rows:
                continue
            if spec_index >= len(built_tables):
                add("data", "fail",
                    f"slide {slide_index}: planned table {spec_index + 1} not found in built slide",
                    slide_index)
                continue
            table = built_tables[spec_index]
            built_rows = [[cell.text for cell in row.cells] for row in table.rows]
            if len(rows) != len(built_rows) or max(map(len, rows)) != len(table.columns):
                add("data", "fail", f"slide {slide_index}: native table dimensions differ from plan", slide_index)
            mismatches = 0
            for row_index, row in enumerate(rows[:len(built_rows)]):
                for col_index, value in enumerate(row[:len(built_rows[row_index])]):
                    expected = _norm_cell(value)
                    actual = _norm_cell(built_rows[row_index][col_index])
                    if actual != expected:
                        mismatches += 1
            if mismatches:
                add("data", "fail",
                    f"slide {slide_index}: {mismatches} table cell(s) differ from the plan",
                    slide_index, {"spec_index": spec_index})
        built_charts = [shape.chart for shape in slide.shapes if getattr(shape, "has_chart", False)]
        entry["native_charts"] = len(built_charts)
        for spec_index, spec in enumerate(plan_slide.get("charts") or []):
            categories = [str(c) for c in spec.get("categories") or []]
            matched_chart = None
            for chart in built_charts:
                try:
                    chart_categories = [str(c) for c in chart.plots[0].categories]
                except Exception:
                    continue
                if chart_categories == categories:
                    matched_chart = chart
                    built_charts.remove(chart)
                    break
            if matched_chart is None:
                add("data", "fail",
                    f"slide {slide_index}: planned chart {spec_index + 1} categories not found in built slide",
                    slide_index)
                continue
            planned_series = spec.get("series") or []
            built_series = list(matched_chart.series)
            if len(built_series) != len(planned_series):
                add("data", "fail",
                    f"slide {slide_index}: chart has {len(built_series)} series, plan has {len(planned_series)}",
                    slide_index)
            for series_index, planned in enumerate(planned_series[:len(built_series)]):
                planned_values = planned.get("values") or []
                built_values = built_series[series_index].values
                if (planned.get("name") and planned["name"] != built_series[series_index].name) or \
                        len(planned_values) != len(built_values) or any(
                            (a is None) != (b is None) or (a is not None and abs(float(a) - float(b)) > 1e-6)
                            for a, b in zip(planned_values, built_values)):
                    add("data", "fail",
                        f"slide {slide_index}: chart series {planned.get('name')!r} values differ from plan",
                        slide_index)
        planned_pictures = [f for f in (plan_slide.get("figures") or []) if not f.get("omit")]
        built_pictures = entry["pictures"]
        if len(built_pictures) != len(planned_pictures):
            add("figures", "fail",
                f"slide {slide_index}: {len(planned_pictures)} figure(s) planned, {len(built_pictures)} picture(s) placed",
                slide_index)
        for fig, embedded in zip(planned_pictures, built_pictures):
            source = Path(workdir) / fig["path"] if fig.get("path") else None
            digest_expected = fig.get("sha256")
            if source and source.is_file():
                digest_staged = sha256_file(source)
                if digest_expected and digest_expected != digest_staged:
                    add("figures", "fail", f"slide {slide_index}: staged image differs from the plan", slide_index)
                digest_expected = digest_staged
            elif not digest_expected:
                add("figures", "fail", f"slide {slide_index}: no image source or digest to verify", slide_index)
            if digest_expected and embedded["sha256"] != digest_expected:
                add("figures", "fail", f"slide {slide_index}: embedded picture differs from its source", slide_index,
                    {"expected": digest_expected, "actual": embedded["sha256"]})
            if any(embedded["crop_ltrb"]) and not (fig.get("fit") == "cover" and fig.get("crop_allowed")):
                add("figures", "fail", f"slide {slide_index}: unapproved source crop on {embedded['name']!r}", slide_index)

        notes_text = ""
        if slide.has_notes_slide:
            notes_text = slide.notes_slide.notes_text_frame.text or ""
        evidence = plan_slide.get("evidence") or []
        if plan_slide.get("notes") and plan_slide["notes"].strip() not in notes_text:
            notes_issues += 1
            add("notes", "fail", f"slide {slide_index}: planned speaker notes missing or changed", slide_index)
        if evidence:
            missing = [e for e in evidence if not e.get("source") or not e.get("locator")
                       or f"{e['source']}: {e['locator']}" not in notes_text]
            if missing:
                notes_issues += 1
                add("notes", "fail",
                    f"slide {slide_index}: {len(missing)} evidence locator(s) missing from speaker notes",
                    slide_index)
        if not notes_text.strip():
            add("notes", "info", f"slide {slide_index} has empty speaker notes", slide_index)
        entry["notes_chars"] = len(notes_text)
        entry["text_chars"] = sum(len(_shape_text(s)) for s in slide.shapes if s.has_text_frame)
        per_slide.append(entry)

    for layout_name, sizes in title_sizes_by_layout.items():
        if max(sizes) - min(sizes) > 0.51:
            add("consistency", "warn",
                f"title sizes on layout {layout_name!r} vary {min(sizes)}..{max(sizes)}pt")
    wrong_pages = [pair for pair in page_numbers if str(pair[1]) != str(pair[0])]
    if wrong_pages:
        add("consistency", "warn", f"page number fields do not match slide indices: {wrong_pages[:8]}")
    duplicate_labels = sorted({label for label in figure_labels if figure_labels.count(label) > 1})
    if duplicate_labels:
        add("figures", "warn", f"duplicate figure labels: {duplicate_labels}")
    dangling = sorted(referenced_labels - set(figure_labels))
    if dangling:
        add("figures", "warn", f"figure labels referenced but never captioned: {dangling}")
    budget = (plan.get("draft_meta") or {}).get("budget") or {}
    target = budget.get("limit") or ((plan.get("draft_meta") or {}).get("budget_fill") or {}).get("target")
    if target and len(prs.slides) != int(target):
        add("count", "warn", f"slide count {len(prs.slides)} does not reach the requested {target}")

    deviation_text = " ".join(str(d.get("texts", "")) + str(d.get("reason", ""))
                              for d in build_report.get("deviations", []))
    pptx_text = "\n".join(_shape_text(s) for slide in prs.slides for s in slide.shapes if s.has_text_frame)
    pptx_notes = "\n".join(slide.notes_slide.notes_text_frame.text
                          for slide in prs.slides if slide.has_notes_slide)
    for plan_slide in planned_by_id.values():
        for bullet in plan_slide.get("bullets") or []:
            text = bullet.get("text") if isinstance(bullet, dict) else str(bullet)
            if text and text[:24] not in pptx_text and text[:24] not in pptx_notes and text[:24] not in deviation_text:
                add("coverage", "warn",
                    f"planned bullet for {plan_slide.get('plan_id')} not found in deck or notes: {text[:60]!r}")

    if theme_refs == 0:
        add("fonts", "warn", "no theme font references found; fonts may be hard-coded")
    else:
        add("fonts", "info", f"{theme_refs} run font reference(s) use theme fonts (+mj/+mn)")
    explicit_fonts = sorted(t for t in all_typefaces if not t.startswith("+"))
    if explicit_fonts:
        add("fonts", "info", f"explicit font typefaces in runs: {explicit_fonts}")

    severity_counts = {"fail": 0, "warn": 0, "info": 0}
    for check in checks:
        severity_counts[check["severity"]] += 1
    status = "fail" if severity_counts["fail"] else ("pass_with_warnings" if severity_counts["warn"] else "pass")
    return {
        "status": status,
        "integrity": integrity,
        "summary": {
            "slides": len(prs.slides),
            "fail": severity_counts["fail"], "warn": severity_counts["warn"], "info": severity_counts["info"],
            "number_warnings": number_issues, "aspect_failures": aspect_issues,
            "overlap_warnings": overlap_issues, "overflow_warnings": overflow_issues,
            "contrast_warnings": contrast_issues, "notes_warnings": notes_issues,
        },
        "inheritance": {
            "placeholders_geometry_inherited": placeholder_inherited,
            "placeholders_geometry_materialized": placeholder_materialized,
            "slides_background_inherited": background_inherited,
            "theme_font_references": theme_refs,
        },
        "fonts": {"theme_font_refs": theme_refs, "explicit_typefaces": explicit_fonts},
        "checks": checks,
        "per_slide": per_slide,
    }
