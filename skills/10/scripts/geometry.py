"""Layout scaling, real PDF template edge-band probing, whole-line header/footer checks, and single-pass safe micro-refit."""

from __future__ import annotations

import collections
import contextlib
import hashlib
import math
import pathlib
import re
import shutil
import sys
import tempfile
import unicodedata
from copy import deepcopy
from typing import Any

sys.dont_write_bytecode = True

try:
    from pptx import Presentation
    from pptx.util import Pt
    HAS_PPTX = True
except ImportError:
    Presentation = None  # type: ignore
    Pt = None  # type: ignore
    HAS_PPTX = False


DEFAULT_FONT_FLOORS_PT = {
    "title": 16.0,
    "body": 11.0,
    "table_header": 9.5,
}
OVERFLOW_TOLERANCE_PT = 3.5
PAGE_OVERFLOW_TOLERANCE_PT = 1.5
FLOOR_TOLERANCE_PT = 0.15
EMU_PER_PT = 12700.0
RESERVED_PLACEHOLDER_TYPES = (13, 14, 15, 16)


def _load_pymupdf():
    """Import pymupdf/fitz silently without writing banners to stdout."""
    with contextlib.redirect_stdout(sys.stderr):
        try:
            import pymupdf as _pm  # type: ignore

            return _pm
        except ImportError:
            try:
                import fitz as _pm  # type: ignore

                return _pm
            except ImportError:
                return None


def _sha256(path: pathlib.Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _norm_line_text(text: str) -> str:
    cleaned = unicodedata.normalize("NFKC", str(text or "")).replace("\u200b", "").replace("\u00ad", "")
    return " ".join(cleaned.split())


def _compact_glyph_key(text: str) -> str:
    cleaned = unicodedata.normalize("NFKC", str(text or ""))
    return "".join(ch for ch in cleaned if not ch.isspace() and ch not in ("\u00ad", "\u200b"))


def fit_dense(shape, force=False):
    if not shape.has_text_frame or not shape.text.strip():
        return
    f = shape.text_frame
    if len(shape.text) < 240 and not force:
        return
    w = max(1, (shape.width - f.margin_left - f.margin_right) / 12700 - 20)
    h = max(1, (shape.height - f.margin_top - f.margin_bottom) / 12700)
    pt = 10
    for pt in range(20 if not force else 13, 9, -1):
        lines = sum(
            max(1, math.ceil(sum(1 if ord(ch) > 255 else 0.54 for ch in p.text) * pt / w))
            for p in f.paragraphs
        )
        if lines * pt * 1.26 + 2 * len(f.paragraphs) < h:
            break
    f.word_wrap = True
    for para in f.paragraphs:
        para.space_before = Pt(0)
        para.space_after = Pt(2)
        para.line_spacing = 1.0
        if para.font.size is None or para.font.size > Pt(pt):
            para.font.size = Pt(pt)
        for run in para.runs:
            if run.font.size is not None and run.font.size > Pt(pt):
                run.font.size = Pt(pt)
    return pt


def clone(old, sl, sh, bounds, rebind):
    xml = deepcopy(sh._element)
    rebind(xml, old, sl)
    permitted = {ph.placeholder_format.idx for ph in sl.slide_layout.placeholders}
    if sh.is_placeholder and sh.placeholder_format.idx not in permitted:
        for node in xml.xpath(".//p:ph"):
            node.getparent().remove(node)
    sl.shapes._spTree.insert_element_before(xml, "p:extLst")
    result = sl.shapes[-1]
    if result.has_table:
        for cells, attr, extent in [
            (result.table.rows, "height", bounds[3]),
            (result.table.columns, "width", bounds[2]),
        ]:
            sizes = [max(1, int(getattr(cell, attr) or 0)) for cell in cells]
            tot = sum(sizes) or 1
            pos = 0
            for i, cell in enumerate(cells):
                end = round(sum(sizes[: i + 1]) * extent / tot)
                setattr(cell, attr, max(1, end - pos))
                pos = end
    result.left, result.top, result.width, result.height = bounds
    fit_dense(result)
    return result


def positions(prs, original, slide, items, band=None):
    avail_w = int(prs.slide_width)
    band_top, band_bot = band if band else (0, int(prs.slide_height))
    avail_h = max(1, int(band_bot) - int(band_top))
    scale = min(avail_w / max(1, int(original.slide_width)), avail_h / max(1, int(original.slide_height)))
    x = (avail_w - original.slide_width * scale) / 2
    y = band_top + (avail_h - original.slide_height * scale) / 2
    for obj in list(slide.shapes):
        if obj.is_placeholder:
            slide.shapes._spTree.remove(obj._element)
    return {
        s.shape_id: (
            None,
            [
                round(x + scale * s.left),
                round(y + scale * s.top),
                round(scale * s.width),
                round(scale * s.height),
            ],
        )
        for s in items
    }


def text_proof(path, preview):
    """Compare native paragraphs and table cells with extracted physical PDF pages."""
    state = dict(checked=False, checked_paragraphs=0, missing=[], scope="native text frames and table cells")
    if not preview.get("pdf_file"):
        return state
    try:
        pdf = _load_pymupdf()
        if pdf is None:
            state["issue"] = "ImportError"
            return state
        norm = lambda s: re.sub(r"[\s\u00ad\u200b]+", "", unicodedata.normalize("NFKC", s))
        deck = Presentation(str(path))
        with pdf.open(path.parent / preview["pdf_file"]) as doc:
            if len(doc) != len(deck.slides):
                state["issue"] = "page count mismatch"
                return state
            for i, slide in enumerate(deck.slides, 1):
                visible = norm(doc[i - 1].get_text())
                seen = collections.Counter()
                for s in slide.shapes:
                    frames = (
                        [s.text_frame]
                        if s.has_text_frame
                        else [
                            c.text_frame
                            for row in s.table.rows
                            for c in row.cells
                            if not c.is_spanned
                        ]
                        if s.has_table
                        else []
                    )
                    for frame in frames:
                        for para in frame.paragraphs:
                            literal = norm(para.text)
                            if not literal:
                                continue
                            state["checked_paragraphs"] += 1
                            seen[literal] += 1
                            if visible.count(literal) < seen[literal]:
                                state["missing"].append(
                                    dict(
                                        page=i,
                                        shape_id=s.shape_id,
                                        table=s.has_table,
                                        text_start=para.text[:60],
                                        characters=len(literal),
                                    )
                                )
        state["checked"] = True
    except Exception as exc:
        state["issue"] = type(exc).__name__
    return state


def refit(path, gaps):
    deck = Presentation(str(path))
    wanted = {(it["page"], it["shape_id"]) for it in gaps if not it["table"]}
    edited = []
    for i, page in enumerate(deck.slides, 1):
        for shape in page.shapes:
            if (i, shape.shape_id) not in wanted or not shape.has_text_frame:
                continue
            if shape == page.shapes.title or len(shape.text.strip()) < 55:
                continue
            pt = fit_dense(shape, force=True)
            if pt:
                edited.append(dict(page=i, shape_id=shape.shape_id, cap_pt=pt))
    if edited:
        deck.save(str(path))
    return edited


# ---------- v5.0.0: Real PDF Template Header/Footer Edge-Band Probe & Whole-Line Verification ----------


def xml_fallback_edge_probe(template_path: pathlib.Path | None = None, reason: str = "") -> dict[str, Any]:
    """Return a clean XML-fallback probe payload when LibreOffice/PyMuPDF rendering is unavailable."""
    info: dict[str, Any] = {
        "available": False,
        "state": "xml_fallback",
        "method": "xml_geometry",
        "reason": reason or "renderer_or_pymupdf_unavailable",
        "layouts": {},
    }
    if template_path is not None and template_path.is_file():
        info["template_sha256"] = _sha256(template_path)
    return info


def extract_edge_lines_from_words(
    words: list[tuple[Any, ...]],
    page_w_pt: float,
    page_h_pt: float,
    slide_w_emu: int,
    slide_h_emu: int,
    pad_pt: float = 4.0,
    probe_page: int = 1,
) -> dict[str, Any]:
    """Group PyMuPDF word tuples into whole physical lines and measure top/bottom template edge bands."""
    if min(page_w_pt, page_h_pt, slide_w_emu, slide_h_emu) <= 0:
        return {"top_emu": 0, "bottom_emu": int(slide_h_emu), "edge_lines": []}
    pad_pt = max(0.0, min(20.0, float(pad_pt)))
    grouped: dict[tuple[int, int], list[tuple[float, float, float, float, str, int]]] = collections.defaultdict(list)
    for w in words or []:
        if len(w) < 8:
            continue
        x0, y0, x1, y1, token, blk, line, widx = (
            float(w[0]),
            float(w[1]),
            float(w[2]),
            float(w[3]),
            str(w[4]),
            int(w[5]),
            int(w[6]),
            int(w[7]),
        )
        if x1 <= x0 or y1 <= y0 or not _norm_line_text(token):
            continue
        grouped[(blk, line)].append((x0, y0, x1, y1, token, widx))

    sx = slide_w_emu / float(page_w_pt)
    sy = slide_h_emu / float(page_h_pt)
    top_emu = 0
    bottom_emu = int(slide_h_emu)
    edge_lines: list[dict[str, Any]] = []

    for line_words in grouped.values():
        line_words.sort(key=lambda item: item[5])
        x0 = min(item[0] for item in line_words)
        y0 = min(item[1] for item in line_words)
        x1 = max(item[2] for item in line_words)
        y1 = max(item[3] for item in line_words)
        # Skip full-page centered watermarks spanning across the middle canvas.
        if y0 < 0.24 * page_h_pt and y1 <= 0.40 * page_h_pt:
            edge = "top"
        elif y1 > 0.76 * page_h_pt and y0 >= 0.60 * page_h_pt:
            edge = "bottom"
        elif x0 < 0.10 * page_w_pt and x1 <= 0.28 * page_w_pt:
            edge = "left"
        elif x1 > 0.90 * page_w_pt and x0 >= 0.72 * page_w_pt:
            edge = "right"
        else:
            continue

        px0 = max(0.0, x0 - pad_pt)
        py0 = max(0.0, y0 - pad_pt)
        px1 = min(float(page_w_pt), x1 + pad_pt)
        py1 = min(float(page_h_pt), y1 + pad_pt)
        if px1 <= px0 or py1 <= py0:
            continue

        left_e = max(0, math.floor(px0 * sx))
        top_e = max(0, math.floor(py0 * sy))
        right_e = min(int(slide_w_emu), math.ceil(px1 * sx))
        bot_e = min(int(slide_h_emu), math.ceil(py1 * sy))
        if right_e <= left_e or bot_e <= top_e:
            continue

        text = _norm_line_text(" ".join(item[4] for item in line_words))
        if not text:
            continue
        is_page_num = bool(text in (str(probe_page), "<#>", "#"))
        entry = {
            "text": text,
            "edge": edge,
            "box_pt": [round(x0, 2), round(y0, 2), round(x1, 2), round(y1, 2)],
            "padded_box_pt": [round(px0, 2), round(py0, 2), round(px1, 2), round(py1, 2)],
            "box_emu": [left_e, top_e, right_e - left_e, bot_e - top_e],
            "is_dynamic_page_num": is_page_num,
        }
        edge_lines.append(entry)
        if edge == "top":
            top_emu = max(top_emu, min(round(slide_h_emu * 0.40), bot_e))
        elif edge == "bottom":
            bottom_emu = min(bottom_emu, max(round(slide_h_emu * 0.60), top_e))

    edge_lines.sort(key=lambda e: (e["edge"], e["box_pt"][1], e["box_pt"][0]))
    return {"top_emu": top_emu, "bottom_emu": bottom_emu, "edge_lines": edge_lines}


def probe_template_edge_bands(
    template_path: pathlib.Path,
    layout_pairs: list[tuple[int, int]],
    renderer,
    work_dir: pathlib.Path | None = None,
    pad_pt: float = 4.0,
) -> dict[str, Any]:
    """Render blank layout instances via LibreOffice + PyMuPDF to measure true header/footer word bounds."""
    if not HAS_PPTX or Presentation is None:
        return xml_fallback_edge_probe(template_path, reason="python_pptx_unavailable")
    if not template_path.is_file():
        return xml_fallback_edge_probe(reason="template_missing")
    pm = _load_pymupdf()
    if pm is None:
        return xml_fallback_edge_probe(template_path, reason="pymupdf_unavailable")
    if renderer is None:
        return xml_fallback_edge_probe(template_path, reason="renderer_unavailable")

    before_sha = _sha256(template_path)
    try:
        tpl_prs = Presentation(str(template_path))
        if not tpl_prs.slide_masters or not tpl_prs.slide_width or not tpl_prs.slide_height:
            return xml_fallback_edge_probe(template_path, reason="minimal_template_no_masters_or_size")
        chosen: list[tuple[int, int, str, str, Any]] = []
        seen_parts: set[str] = set()
        for mi, li in layout_pairs:
            if not (0 <= mi < len(tpl_prs.slide_masters)):
                continue
            layouts = tpl_prs.slide_masters[mi].slide_layouts
            if not (0 <= li < len(layouts)):
                continue
            lay = layouts[li]
            partname = str(lay.part.partname)
            if partname in seen_parts:
                continue
            seen_parts.add(partname)
            chosen.append((mi, li, partname, lay.name, lay))
            if len(chosen) >= 50:
                break
        if not chosen:
            return xml_fallback_edge_probe(template_path, reason="no_layouts_selected")

        # Drop all example slides and emit exactly one empty slide per selected layout.
        sld_lst = tpl_prs.slides._sldIdLst
        for ref in list(sld_lst):
            rid = ref.rId
            sld_lst.remove(ref)
            tpl_prs.part.drop_rel(rid)
        for _, _, _, _, lay in chosen:
            sl = tpl_prs.slides.add_slide(lay)
            for sh in list(sl.shapes):
                el = sh._element
                el.getparent().remove(el)

        temp_parent = str(work_dir) if (work_dir is not None and work_dir.is_dir()) else None
        with tempfile.TemporaryDirectory(dir=temp_parent, prefix="tpl_probe_") as td:
            td_path = pathlib.Path(td)
            blank_pptx = td_path / "blank_layouts_probe.pptx"
            tpl_prs.save(str(blank_pptx))
            verify_blank = Presentation(str(blank_pptx))
            if len(verify_blank.slides) != len(chosen) or any(len(s.shapes) for s in verify_blank.slides):
                return xml_fallback_edge_probe(template_path, reason="blank_probe_unexpected_shapes")

            render_info = renderer(blank_pptx, td_path, pdf_only=True)
            if not render_info.get("pdf_rendered") or not render_info.get("pdf_file"):
                return xml_fallback_edge_probe(
                    template_path, reason=f"render_unavailable:{render_info.get('status', 'unknown')}"
                )
            pdf_path = td_path / render_info["pdf_file"]
            slide_w, slide_h = verify_blank.slide_width, verify_blank.slide_height
            layouts_out: dict[str, Any] = {}
            with pm.open(str(pdf_path)) as doc:
                if len(doc) != len(chosen):
                    return xml_fallback_edge_probe(template_path, reason="probe_pdf_page_count_mismatch")
                for idx, (mi, li, partname, lname, _) in enumerate(chosen):
                    pg = doc[idx]
                    pw, ph = float(pg.rect.width), float(pg.rect.height)
                    if (
                        abs(pw - slide_w / EMU_PER_PT) > 1.2
                        or abs(ph - slide_h / EMU_PER_PT) > 1.2
                    ):
                        return xml_fallback_edge_probe(template_path, reason="probe_pdf_dimension_mismatch")
                    measured = extract_edge_lines_from_words(
                        pg.get_text("words"),
                        pw,
                        ph,
                        slide_w,
                        slide_h,
                        pad_pt=pad_pt,
                        probe_page=idx + 1,
                    )
                    layouts_out[partname] = {
                        "master_index": mi,
                        "layout_index": li,
                        "layout_name": lname,
                        "probe_page": idx + 1,
                        "top_emu": measured["top_emu"],
                        "bottom_emu": measured["bottom_emu"],
                        "edge_lines": measured["edge_lines"],
                    }

        if _sha256(template_path) != before_sha:
            raise RuntimeError("Target template file modified unexpectedly during probe")
        return {
            "available": True,
            "state": "measured",
            "method": "pdf_word_bbox",
            "template_sha256": before_sha,
            "layouts_probed": len(layouts_out),
            "layouts": layouts_out,
        }
    except Exception as exc:
        return xml_fallback_edge_probe(template_path, reason=f"probe_error:{type(exc).__name__}:{str(exc)[:120]}")


def match_whole_edge_line(
    expected_item: dict[str, Any],
    words: list[tuple[Any, ...]],
    page_num: int | None = None,
    tol_pt: float = 0.6,
) -> tuple[tuple[int, int] | None, str, str]:
    """Verify an inherited header/footer line as a whole physical line anchored in its measured region.

    Rejects substring matches (e.g., matching 'Session 2' inside 'Session 2026' or a collided title line)
    and rejects lines located elsewhere on the page.
    """
    expected_norm = _norm_line_text(expected_item.get("text", ""))
    if not expected_norm:
        return None, "empty_expected", ""
    pbox = expected_item.get("padded_box_pt")
    if not pbox or len(pbox) != 4:
        raw_box = expected_item.get("box_pt") or [0, 0, 0, 0]
        pbox = [raw_box[0] - 4.0, raw_box[1] - 4.0, raw_box[2] + 4.0, raw_box[3] + 4.0]
    a, b, c, d = [float(v) for v in pbox]

    lines: dict[tuple[int, int], list[tuple[float, float, float, float, str, int]]] = collections.defaultdict(list)
    for w in words or []:
        if len(w) < 8:
            continue
        x0, y0, x1, y1, tok, blk, ln, wi = (
            float(w[0]),
            float(w[1]),
            float(w[2]),
            float(w[3]),
            str(w[4]),
            int(w[5]),
            int(w[6]),
            int(w[7]),
        )
        if x1 <= x0 or y1 <= y0 or not _norm_line_text(tok):
            continue
        lines[(blk, ln)].append((x0, y0, x1, y1, tok, wi))

    nearby: list[tuple[tuple[int, int], list[tuple[float, float, float, float, str, int]]]] = []
    for line_id, lwords in lines.items():
        if any(a <= (w[0] + w[2]) * 0.5 <= c and b <= (w[1] + w[3]) * 0.5 <= d for w in lwords):
            nearby.append((line_id, lwords))

    if not nearby:
        return None, "missing", ""
    if len(nearby) > 1:
        snippets = [
            _norm_line_text(" ".join(w[4] for w in sorted(lw, key=lambda r: r[5])))
            for _, lw in nearby
        ]
        return None, "region_collision", " | ".join(snippets)[:140]

    line_id, lwords = nearby[0]
    lwords_sorted = sorted(lwords, key=lambda r: r[5])
    actual = _norm_line_text(" ".join(w[4] for w in lwords_sorted))
    all_inside = all(
        a - tol_pt <= w[0] and b - tol_pt <= w[1] and w[2] <= c + tol_pt and w[3] <= d + tol_pt
        for w in lwords_sorted
    )
    if not all_inside:
        return None, "extends_beyond_region", actual

    is_dyn = bool(expected_item.get("is_dynamic_page_num"))
    acceptable = {expected_norm}
    if is_dyn and page_num is not None:
        acceptable.add(str(page_num))
    if actual not in acceptable:
        return None, "text_mismatch", actual
    return line_id, "matched", actual


def verify_edge_lines_in_pdf(
    pptx_path: pathlib.Path,
    pdf_path: pathlib.Path,
    edge_probe: dict[str, Any] | None,
) -> dict[str, Any]:
    """Verify whole-line preservation of probed template header/footer text across every adapted PDF page."""
    empty_res: dict[str, Any] = {
        "available": False,
        "state": "skipped",
        "total_expected": 0,
        "preserved_count": 0,
        "missing_count": 0,
        "all_preserved": True,
        "items": [],
        "advisories": [],
    }
    if not edge_probe or not edge_probe.get("available"):
        return empty_res
    pm = _load_pymupdf()
    if pm is None or not pdf_path.is_file():
        return empty_res

    layouts_map = edge_probe.get("layouts") or {}
    try:
        prs = Presentation(str(pptx_path))
        items: list[dict[str, Any]] = []
        advisories: list[str] = []
        with pm.open(str(pdf_path)) as doc:
            if len(doc) != len(prs.slides):
                return {**empty_res, "state": "page_count_mismatch"}
            for page_idx, (slide, pg) in enumerate(zip(prs.slides, doc), 1):
                partname = str(slide.slide_layout.part.partname)
                lay_info = layouts_map.get(partname) or {}
                expected_lines = [
                    e for e in lay_info.get("edge_lines", []) if e.get("edge") in ("top", "bottom")
                ]
                if not expected_lines:
                    continue
                words = pg.get_text("words")
                raw_matches = [match_whole_edge_line(entry, words, page_num=page_idx) for entry in expected_lines]
                counts = collections.Counter(m[0] for m in raw_matches if m[0] is not None)
                for entry, (line_id, reason, actual) in zip(expected_lines, raw_matches):
                    if line_id is not None and counts[line_id] > 1:
                        preserved = False
                        final_reason = "duplicate_line_match"
                    else:
                        preserved = line_id is not None and reason == "matched"
                        final_reason = reason
                    items.append(
                        {
                            "page": page_idx,
                            "edge": entry["edge"],
                            "expected_text": entry["text"],
                            "actual_line_text": actual,
                            "box_pt": entry["box_pt"],
                            "preserved": preserved,
                            "reason": final_reason,
                        }
                    )
                    if not preserved:
                        advisories.append(
                            f"p{page_idx}: inherited {entry['edge']} text '{entry['text'][:40]}' "
                            f"not intact ({final_reason})"
                        )

        preserved_cnt = sum(1 for it in items if it["preserved"])
        missing_cnt = len(items) - preserved_cnt
        return {
            "available": True,
            "state": "verified",
            "total_expected": len(items),
            "preserved_count": preserved_cnt,
            "missing_count": missing_cnt,
            "all_preserved": missing_cnt == 0,
            "items": items,
            "advisories": advisories,
        }
    except Exception as exc:
        return {**empty_res, "state": f"error:{type(exc).__name__}"}


# ---------- v5.0.0: Single-Pass Post-Render Safe Text-Bounds Font Micro-Refit ----------


def _resolve_floors(spec: dict[str, Any] | None = None, slide_spec: dict[str, Any] | None = None) -> dict[str, float]:
    floors = dict(DEFAULT_FONT_FLOORS_PT)
    for src in (spec or {}, slide_spec or {}):
        if not isinstance(src, dict):
            continue
        for role_name, key in (
            ("title", "title_min_pt"),
            ("body", "body_min_pt"),
            ("table_header", "table_header_min_pt"),
        ):
            val = src.get(key)
            if type(val) in (int, float) and math.isfinite(val):
                floors[role_name] = max(DEFAULT_FONT_FLOORS_PT[role_name], min(72.0, float(val)))
    return floors


def _resolve_locked_ids(spec: dict[str, Any] | None, diffs: list[dict[str, Any]] | None) -> dict[int, set[int]]:
    """Map slide_number -> set of locked target shape_ids (translating Mode A source_id -> target_id)."""
    locked_by_page: dict[int, set[int]] = collections.defaultdict(set)
    global_locks = set(
        x for x in ((spec or {}).get("lock_size_ids") or []) if type(x) is int
    )
    diff_by_page = {
        int(d["slide_number"]): d for d in (diffs or []) if isinstance(d, dict) and d.get("slide_number")
    }
    slides_spec = (spec or {}).get("slides") or []
    for idx, sl in enumerate(slides_spec, 1):
        if not isinstance(sl, dict):
            continue
        page_no = int(sl.get("slide_number", idx))
        raw_locks = set(global_locks) | {x for x in (sl.get("lock_size_ids") or []) if type(x) is int}
        if not raw_locks:
            continue
        d = diff_by_page.get(page_no) or {}
        src_to_dst = {
            int(m["source_id"]): int(m["target_id"])
            for m in d.get("mappings", [])
            if isinstance(m, dict) and "source_id" in m and "target_id" in m
        }
        for lid in raw_locks:
            locked_by_page[page_no].add(lid)
            if lid in src_to_dst:
                locked_by_page[page_no].add(src_to_dst[lid])
    return locked_by_page


def _has_unsupported_text_body(tx_body) -> list[str]:
    reasons: list[str] = []
    if tx_body is None:
        return ["missing_txBody"]
    if tx_body.xpath(".//a:fld"):
        reasons.append("dynamic_field")
    body_pr = tx_body.xpath("./a:bodyPr")
    if body_pr:
        pr = body_pr[0]
        if pr.get("vert", "horz") != "horz":
            reasons.append("vertical_text")
        rot = pr.get("rot", "0")
        try:
            if int(rot) != 0:
                reasons.append("rotated_text_body")
        except ValueError:
            reasons.append("rotated_text_body")
    return reasons


def _extract_page_glyphs(pg, pm_mod) -> tuple[str, list[tuple[float, float, float, float, float]]]:
    clip_kw = (
        {"clip": pm_mod.INFINITE_RECT()}
        if (pm_mod is not None and hasattr(pm_mod, "INFINITE_RECT"))
        else {}
    )
    try:
        raw = pg.get_text("rawdict", flags=0, **clip_kw)
    except TypeError:
        raw = pg.get_text("rawdict", flags=0)
    chars: list[str] = []
    glyphs: list[tuple[float, float, float, float, float]] = []
    for blk in (raw.get("blocks", []) if isinstance(raw, dict) else []):
        for ln in blk.get("lines", []):
            for span in ln.get("spans", []):
                size = float(span.get("size", 0.0))
                for ch in span.get("chars", []):
                    bb = ch.get("bbox")
                    if not bb or len(bb) != 4:
                        continue
                    normed = _compact_glyph_key(ch.get("c", ""))
                    for c in normed:
                        chars.append(c)
                        glyphs.append((float(bb[0]), float(bb[1]), float(bb[2]), float(bb[3]), size))
    return "".join(chars), glyphs


def _near_glyph(glyphs, idx_a: int, idx_b: int) -> bool:
    if not (0 <= idx_a < len(glyphs) and 0 <= idx_b < len(glyphs)):
        return False
    ra, rb = glyphs[idx_a], glyphs[idx_b]
    return abs(rb[0] - ra[2]) < max(1.0, 0.14 * ra[4]) and abs(rb[1] - ra[1]) < max(2.0, 0.25 * ra[4])


def _find_glyph_matches(
    chars_str: str,
    glyphs: list[tuple[float, float, float, float, float]],
    wanted: str,
    x_lo: float,
    y_lo: float,
    x_hi: float,
    y_hi: float,
    min_pos: int = 0,
) -> list[tuple[int, int, list[tuple[float, float, float, float, float]]]]:
    hits = []
    if not wanted or min_pos >= len(chars_str):
        return hits
    for m in re.finditer("(?=" + re.escape(wanted) + ")", chars_str[min_pos:]):
        start = min_pos + m.start()
        end = start + len(wanted)
        seq = glyphs[start:end]
        gx0, gy0, gx1, gy1, _ = seq[0]
        cx, cy = (gx0 + gx1) * 0.5, (gy0 + gy1) * 0.5
        if not (x_lo <= cx <= x_hi and y_lo <= cy <= y_hi):
            continue
        if wanted[0].isdigit() and _near_glyph(glyphs, start - 1, start) and chars_str[start - 1] in "0123456789.-+−≤≥<>":
            continue
        if wanted[-1].isdigit() and _near_glyph(glyphs, end - 1, end) and (
            chars_str[end].isdigit() or chars_str[end] in ".%"
        ):
            continue
        hits.append((start, end, seq))
        if len(hits) > 3:
            break
    return hits


def _measure_frame_glyphs(
    chars_str: str,
    glyphs: list[tuple[float, float, float, float, float]],
    para_texts: list[str],
    full_text: str,
    box_pt: list[float],
    floor_pt: float,
    page_w_pt: float,
    page_h_pt: float,
) -> dict[str, Any]:
    a, b, c, d = box_pt
    wanted_full = _compact_glyph_key(full_text)
    if not wanted_full or min(c - a, d - b) <= 0:
        return {"state": "unresolved", "spill_pt": 0.0, "min_pdf_pt": 0.0, "max_pdf_pt": 0.0}

    matched_seq: list[tuple[float, float, float, float, float]] | None = None
    missing_paras = 0

    # 1. Exact contiguous full-text match inside strict box, then slightly widened vertical window.
    hits = _find_glyph_matches(chars_str, glyphs, wanted_full, a - 4.0, b - 4.0, c + 4.0, d + 4.0)
    if not hits:
        v_pad = max(24.0, 0.5 * (d - b))
        hits = _find_glyph_matches(chars_str, glyphs, wanted_full, a - 8.0, b - v_pad, c + 8.0, d + 18.0)
    if len(hits) == 1:
        matched_seq = hits[0][2]
    elif len(hits) > 1:
        return {"state": "ambiguous", "spill_pt": 0.0, "min_pdf_pt": 0.0, "max_pdf_pt": 0.0}
    else:
        # 2. Paragraph-by-paragraph match (handles auto-bullets inserted between paragraphs & clipped trailing lines).
        para_keys = [_compact_glyph_key(t) for t in para_texts if _compact_glyph_key(t)]
        if len(para_keys) >= 1:
            collected: list[tuple[float, float, float, float, float]] = []
            cursor = 0
            last_y = b - max(24.0, 0.5 * (d - b))
            for pk in para_keys:
                phits = _find_glyph_matches(
                    chars_str,
                    glyphs,
                    pk,
                    a - 10.0,
                    last_y,
                    c + 12.0,
                    max(d + 240.0, page_h_pt + 80.0),
                    min_pos=cursor,
                )
                if not phits and cursor > 0:
                    phits = _find_glyph_matches(
                        chars_str,
                        glyphs,
                        pk,
                        a - 10.0,
                        last_y,
                        c + 12.0,
                        max(d + 240.0, page_h_pt + 80.0),
                        min_pos=0,
                    )
                if phits:
                    # Pick earliest vertically anchored match inside this column.
                    best = min(phits, key=lambda h: (abs(h[2][0][1] - max(b, last_y)), h[0]))
                    collected.extend(best[2])
                    cursor = best[1]
                    last_y = min(z[1] for z in best[2]) - 2.0
                else:
                    missing_paras += 1
            if collected:
                matched_seq = collected

    if not matched_seq:
        return {
            "state": "unresolved",
            "spill_pt": 0.0,
            "page_spill_pt": 0.0,
            "min_pdf_pt": 0.0,
            "max_pdf_pt": 0.0,
            "missing_paragraphs": max(1, missing_paras),
        }

    gx0 = min(z[0] for z in matched_seq)
    gy0 = min(z[1] for z in matched_seq)
    gx1 = max(z[2] for z in matched_seq)
    gy1 = max(z[3] for z in matched_seq)
    min_pt = min(z[4] for z in matched_seq)
    max_pt = max(z[4] for z in matched_seq)
    spill_l = max(0.0, a - gx0)
    spill_t = max(0.0, b - gy0)
    spill_r = max(0.0, gx1 - c)
    spill_b = max(0.0, gy1 - d)
    spill_pt = max(spill_l, spill_t, spill_r, spill_b)
    page_spill_pt = max(0.0, -gx0, -gy0, gx1 - page_w_pt, gy1 - page_h_pt)

    if min_pt > 0 and min_pt + FLOOR_TOLERANCE_PT < floor_pt:
        state = "below_floor"
    elif spill_pt > OVERFLOW_TOLERANCE_PT or page_spill_pt > PAGE_OVERFLOW_TOLERANCE_PT:
        state = "overflow"
    elif missing_paras > 0:
        state = "clipped_missing"
    else:
        state = "within"

    return {
        "state": state,
        "bounds_pt": [round(gx0, 2), round(gy0, 2), round(gx1, 2), round(gy1, 2)],
        "spill_pt": round(spill_pt, 2),
        "spill_axes_pt": {
            "left": round(spill_l, 2),
            "top": round(spill_t, 2),
            "right": round(spill_r, 2),
            "bottom": round(spill_b, 2),
        },
        "page_spill_pt": round(page_spill_pt, 2),
        "min_pdf_pt": round(min_pt, 2),
        "max_pdf_pt": round(max_pt, 2),
        "missing_paragraphs": missing_paras,
    }


def measure_text_box_bounds(
    pptx_path: pathlib.Path,
    pdf_path: pathlib.Path,
    spec: dict[str, Any] | None = None,
    diffs: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Measure rendered PDF glyph bounding boxes against PPTX container bounds for title, body, and table headers."""
    pm = _load_pymupdf()
    if not HAS_PPTX or Presentation is None or pm is None or not pdf_path.is_file() or not pptx_path.is_file():
        return {"available": False, "entries": {}, "summary": {}}

    try:
        deck = Presentation(str(pptx_path))
    except Exception as exc:
        return {"available": False, "reason": f"pptx_open_error:{type(exc).__name__}", "entries": {}, "summary": {}}
    locked_by_page = _resolve_locked_ids(spec, diffs)
    slides_spec_map = {
        int(sl.get("slide_number", i)): sl
        for i, sl in enumerate(((spec or {}).get("slides") or []), 1)
        if isinstance(sl, dict)
    }
    entries: dict[str, dict[str, Any]] = {}

    with pm.open(str(pdf_path)) as doc:
        if len(doc) != len(deck.slides):
            return {"available": False, "reason": "page_count_mismatch", "entries": {}, "summary": {}}
        slide_w_pt = deck.slide_width / EMU_PER_PT
        slide_h_pt = deck.slide_height / EMU_PER_PT
        for page_no, (slide, pg) in enumerate(zip(deck.slides, doc), 1):
            pw, ph = float(pg.rect.width), float(pg.rect.height)
            if pg.rotation != 0 or abs(pw - slide_w_pt) > 1.2 or abs(ph - slide_h_pt) > 1.2:
                return {"available": False, "reason": "pdf_dimension_mismatch", "entries": {}, "summary": {}}
            chars_str, glyphs = _extract_page_glyphs(pg, pm)
            floors = _resolve_floors(spec, slides_spec_map.get(page_no))
            locked_ids = locked_by_page.get(page_no, set())
            title_shape = slide.shapes.title

            for sh in slide.shapes:
                sid = int(sh.shape_id)
                if sh.is_placeholder and int(sh.placeholder_format.type) in RESERVED_PLACEHOLDER_TYPES:
                    continue
                if any(v is None for v in (sh.left, sh.top, sh.width, sh.height)):
                    continue
                x, y, w, h = int(sh.left), int(sh.top), int(sh.width), int(sh.height)
                if w <= 0 or h <= 0:
                    continue

                if sh.has_text_frame and _compact_glyph_key(sh.text):
                    is_title = bool(
                        (title_shape is not None and sid == title_shape.shape_id)
                        or (sh.is_placeholder and int(sh.placeholder_format.type) in (1, 3))
                    )
                    role = "title" if is_title else "body"
                    excluded = _has_unsupported_text_body(sh.text_frame._txBody)
                    if sid in locked_ids:
                        excluded.append("locked_size")
                    if getattr(sh, "rotation", 0):
                        excluded.append("rotated_shape")
                    box_pt = [
                        round(x / EMU_PER_PT, 2),
                        round(y / EMU_PER_PT, 2),
                        round((x + w) / EMU_PER_PT, 2),
                        round((y + h) / EMU_PER_PT, 2),
                    ]
                    margins_pt = [
                        round((sh.text_frame.margin_left or 0) / EMU_PER_PT, 2),
                        round((sh.text_frame.margin_top or 0) / EMU_PER_PT, 2),
                        round((sh.text_frame.margin_right or 0) / EMU_PER_PT, 2),
                        round((sh.text_frame.margin_bottom or 0) / EMU_PER_PT, 2),
                    ]
                    key = f"p{page_no}/s{sid}"
                    measured = _measure_frame_glyphs(
                        chars_str,
                        glyphs,
                        [p.text for p in sh.text_frame.paragraphs],
                        sh.text,
                        box_pt,
                        floors[role],
                        pw,
                        ph,
                    )
                    entries[key] = {
                        "key": key,
                        "page": page_no,
                        "shape_id": sid,
                        "cell": None,
                        "role": role,
                        "floor_pt": floors[role],
                        "box_pt": box_pt,
                        "margins_pt": margins_pt,
                        "excluded": excluded,
                        "locked": sid in locked_ids,
                        "text_preview": sh.text.strip()[:60],
                        **measured,
                    }

                if sh.has_table and len(sh.table.rows) > 0:
                    tbl = sh.table
                    col_x = [x]
                    for col in tbl.columns:
                        col_x.append(col_x[-1] + int(col.width))
                    row_y = [y]
                    for tr in tbl.rows:
                        row_y.append(row_y[-1] + int(tr.height))
                    # Measure table header row (row 0) and body rows (up to 20 non-spanned body cells/table).
                    body_inspected = 0
                    for ri, tbl_row in enumerate(tbl.rows):
                        cell_role = "table_header" if ri == 0 else "table_body"
                        cell_floor = floors.get(cell_role, 9.0 if ri > 0 else 9.5)
                        for ci, cell in enumerate(tbl_row.cells):
                            if ri > 0 and body_inspected >= 20:
                                break
                            if cell.is_spanned or not _compact_glyph_key(cell.text):
                                continue
                            span_w = max(1, int(getattr(cell, "span_width", 1)))
                            span_h = max(1, int(getattr(cell, "span_height", 1)))
                            if ci + span_w >= len(col_x) or ri + span_h >= len(row_y):
                                continue
                            cx0, cy0 = col_x[ci], row_y[ri]
                            cx1, cy1 = col_x[ci + span_w], row_y[ri + span_h]
                            if cx1 <= cx0 or cy1 <= cy0:
                                continue
                            excluded = _has_unsupported_text_body(cell.text_frame._txBody)
                            if sid in locked_ids:
                                excluded.append("locked_size")
                            if getattr(sh, "rotation", 0):
                                excluded.append("rotated_shape")
                            box_pt = [
                                round(cx0 / EMU_PER_PT, 2),
                                round(cy0 / EMU_PER_PT, 2),
                                round(cx1 / EMU_PER_PT, 2),
                                round(cy1 / EMU_PER_PT, 2),
                            ]
                            margins_pt = [
                                round((cell.margin_left or 0) / EMU_PER_PT, 2),
                                round((cell.margin_top or 0) / EMU_PER_PT, 2),
                                round((cell.margin_right or 0) / EMU_PER_PT, 2),
                                round((cell.margin_bottom or 0) / EMU_PER_PT, 2),
                            ]
                            key = f"p{page_no}/s{sid}/r{ri}c{ci}"
                            measured = _measure_frame_glyphs(
                                chars_str,
                                glyphs,
                                [p.text for p in cell.text_frame.paragraphs],
                                cell.text,
                                box_pt,
                                cell_floor,
                                pw,
                                ph,
                            )
                            entries[key] = {
                                "key": key,
                                "page": page_no,
                                "shape_id": sid,
                                "cell": [ri, ci],
                                "role": cell_role,
                                "floor_pt": cell_floor,
                                "box_pt": box_pt,
                                "margins_pt": margins_pt,
                                "excluded": excluded,
                                "locked": sid in locked_ids,
                                "text_preview": cell.text.strip()[:60],
                                **measured,
                            }
                            if ri > 0:
                                body_inspected += 1

    summary = {
        "inspected": len(entries),
        "overflow_count": sum(1 for e in entries.values() if e.get("state") == "overflow"),
        "clipped_count": sum(1 for e in entries.values() if e.get("state") == "clipped_missing"),
        "below_floor_count": sum(1 for e in entries.values() if e.get("state") == "below_floor"),
        "total_spill_pt": round(sum(float(e.get("spill_pt", 0.0)) for e in entries.values()), 2),
    }
    return {"available": True, "entries": entries, "summary": summary}


def _compute_refit_scale(item: dict[str, Any]) -> float | None:
    if item.get("excluded") or item.get("locked"):
        return None
    st = item.get("state")
    if st not in ("overflow", "clipped_missing"):
        return None
    if st == "clipped_missing" or not item.get("bounds_pt"):
        return 0.85
    a, b, c, d = item["box_pt"]
    gx0, gy0, gx1, gy1 = item["bounds_pt"]
    ml, mt, mr, mb = item.get("margins_pt") or [4.0, 2.0, 4.0, 2.0]
    cw = max(12.0, (c - a) - (ml + mr) * 0.6)
    ch = max(10.0, (d - b) - (mt + mb) * 0.6)
    gw = max(1.0, gx1 - gx0)
    gh = max(1.0, gy1 - gy0)
    axes = item.get("spill_axes_pt") or {}
    rx = min(1.0, cw / gw) if max(axes.get("left", 0.0), axes.get("right", 0.0)) > OVERFLOW_TOLERANCE_PT else 1.0
    ry = min(1.0, ch / gh) if max(axes.get("top", 0.0), axes.get("bottom", 0.0)) > OVERFLOW_TOLERANCE_PT else 1.0
    if rx >= 0.999 and ry >= 0.999:
        # Overflow came from offset/page-edge spill; apply a gentle uniform shrink.
        return 0.88
    # Because wrapped text shrinks slightly super-linearly with font scale, use a smooth bounded exponent.
    ratio = min(rx, ry)
    scaled = (ratio ** 0.72) * 0.96
    return max(0.65, min(0.94, scaled))


def _locate_text_frame(slide, shape_id: int, cell: list[int] | None):
    target = next((sh for sh in slide.shapes if int(sh.shape_id) == int(shape_id)), None)
    if target is None:
        return None
    if cell is not None:
        if not target.has_table:
            return None
        r, c = int(cell[0]), int(cell[1])
        if not (0 <= r < len(target.table.rows) and 0 <= c < len(target.table.columns)):
            return None
        return target.table.cell(r, c).text_frame
    return target.text_frame if target.has_text_frame else None


def _apply_refit_to_pptx(pptx_path: pathlib.Path, offenders: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Apply ONE bounded font-size downscale pass to offending unlocked frames while respecting font floors."""
    deck = Presentation(str(pptx_path))
    edits: list[dict[str, Any]] = []
    for item in offenders:
        factor = _compute_refit_scale(item)
        if factor is None:
            continue
        page_idx = int(item["page"]) - 1
        if not (0 <= page_idx < len(deck.slides)):
            continue
        tf = _locate_text_frame(deck.slides[page_idx], item["shape_id"], item.get("cell"))
        if tf is None or _has_unsupported_text_body(tf._txBody):
            continue
        floor_pt = float(item["floor_pt"])
        fallback_pt = float(item.get("max_pdf_pt") or item.get("min_pdf_pt") or 0.0)

        run_para_map = []
        for pidx, para in enumerate(tf.paragraphs):
            p_pt = float(para.font.size.pt) if para.font.size is not None else fallback_pt
            for run in para.runs:
                if not _compact_glyph_key(run.text):
                    continue
                r_pt = float(run.font.size.pt) if run.font.size is not None else p_pt
                if r_pt > 0:
                    run_para_map.append((pidx, para, run, r_pt))
        if not run_para_map:
            continue

        from_sizes = [round(sz, 2) for _, _, _, sz in run_para_map]
        if max(from_sizes) <= floor_pt + 0.05:
            continue

        to_sizes: list[float] = []
        changed = False
        para_max_new: dict[int, float] = {}
        for pidx, para, run, old_pt in run_para_map:
            if old_pt <= floor_pt + 0.05:
                new_pt = old_pt
            else:
                # Round down to clean 0.5pt increments while strictly honoring floor_pt.
                raw_new = math.floor((old_pt * factor) * 2.0) / 2.0
                if raw_new >= old_pt:
                    raw_new = old_pt - 0.5
                new_pt = max(floor_pt, raw_new)
            to_sizes.append(round(new_pt, 2))
            para_max_new[pidx] = max(para_max_new.get(pidx, 0.0), new_pt)
            if new_pt < old_pt - 0.01:
                run.font.size = Pt(new_pt)
                changed = True
            elif run.font.size is None:
                run.font.size = Pt(new_pt)

        if changed:
            for pidx, para in enumerate(tf.paragraphs):
                cap_pt = para_max_new.get(pidx)
                if cap_pt is None:
                    continue
                if para.font.size is not None and para.font.size.pt > cap_pt + 0.01:
                    para.font.size = Pt(cap_pt)
                cap_centipt = int(round(cap_pt * 100))
                for end_pr in para._p.xpath("./a:endParaRPr"):
                    raw_sz = end_pr.get("sz")
                    if raw_sz and raw_sz.isdigit() and int(raw_sz) > cap_centipt:
                        end_pr.set("sz", str(cap_centipt))
            tf.word_wrap = True
            edits.append(
                {
                    "key": item["key"],
                    "page": item["page"],
                    "shape_id": item["shape_id"],
                    "cell": item.get("cell"),
                    "role": item["role"],
                    "floor_pt": floor_pt,
                    "factor": round(factor, 3),
                    "from_pt": from_sizes,
                    "to_pt": to_sizes,
                    "before_spill_pt": item.get("spill_pt", 0.0),
                }
            )
    if edits:
        deck.save(str(pptx_path))
    return edits


def _collect_pdf_geo_totals(pdf_path: pathlib.Path) -> dict[str, int]:
    """Run native_deck.audit_pdf_page_geometry across all pages and aggregate collision counts."""
    import native_deck as nd

    pm = _load_pymupdf()
    totals = {"text_overlaps": 0, "text_image_overlaps": 0, "clipped_body_text": 0}
    if pm is None or not pdf_path.is_file():
        return totals
    with pm.open(str(pdf_path)) as doc:
        for idx, pg in enumerate(doc, 1):
            rec: dict[str, Any] = {"page": idx}
            nd.audit_pdf_page_geometry(pg, rec, idx)
            g = rec.get("pdf_geometry") or {}
            totals["text_overlaps"] += len(g.get("text_overlaps") or [])
            totals["text_image_overlaps"] += len(g.get("text_image_overlaps") or [])
            totals["clipped_body_text"] += int(g.get("clipped_body_text_count", 0))
    return totals


def evaluate_micro_refit(
    before_meas: dict[str, Any],
    after_meas: dict[str, Any],
    before_geo: dict[str, int],
    after_geo: dict[str, int],
    proposed_edits: list[dict[str, Any]],
    edge_before: dict[str, Any] | None = None,
    edge_after: dict[str, Any] | None = None,
) -> tuple[bool, str]:
    """Decide strictly whether the single-pass micro-refit candidate should be kept or reverted."""
    if not proposed_edits:
        return False, "no_edits_applied"
    if not before_meas.get("available") or not after_meas.get("available"):
        return False, "measurement_unavailable"

    b_ent = before_meas.get("entries") or {}
    a_ent = after_meas.get("entries") or {}
    if set(b_ent.keys()) != set(a_ent.keys()):
        return False, "measured_entry_keys_changed"

    edited_keys = {e["key"] for e in proposed_edits}

    # 1. Font floor check on every edited item (both written size and rendered PDF glyph size).
    for edit in proposed_edits:
        floor_pt = float(edit["floor_pt"])
        if min(edit["to_pt"]) < floor_pt - 1e-6:
            return False, f"font_floor_violated_written:{edit['key']}"
        after_item = a_ent[edit["key"]]
        if after_item.get("state") == "below_floor":
            return False, f"font_floor_violated_pdf:{edit['key']}"
        min_pdf = float(after_item.get("min_pdf_pt", 0.0))
        if min_pdf > 0 and min_pdf + FLOOR_TOLERANCE_PT < floor_pt:
            return False, f"font_floor_violated_pdf:{edit['key']} ({min_pdf}<{floor_pt})"

    # 2. Collision check: zero newly introduced text-text, text-image, or body clipping collisions.
    if after_geo.get("text_overlaps", 0) > before_geo.get("text_overlaps", 0):
        return False, "new_text_overlap_introduced"
    if after_geo.get("text_image_overlaps", 0) > before_geo.get("text_image_overlaps", 0):
        return False, "new_text_image_overlap_introduced"
    if after_geo.get("clipped_body_text", 0) > before_geo.get("clipped_body_text", 0):
        return False, "new_clipped_body_text_introduced"

    # 3. Header/footer whole-line preservation must not regress.
    if (
        edge_before
        and edge_after
        and edge_before.get("available")
        and edge_after.get("available")
        and edge_after.get("preserved_count", 0) < edge_before.get("preserved_count", 0)
    ):
        return False, "inherited_edge_text_regression"

    # 4. Untouched text boxes must not regress into overflow.
    for key, old_it in b_ent.items():
        if key in edited_keys:
            continue
        new_it = a_ent[key]
        if old_it.get("state") == "within" and new_it.get("state") in ("overflow", "clipped_missing"):
            if float(new_it.get("spill_pt", 0.0)) > float(old_it.get("spill_pt", 0.0)) + 0.5:
                return False, f"untouched_frame_regressed:{key}"

    # 5. Measured overflow MUST strictly decrease across edited frames and overall deck!
    before_edit_spill = sum(float(b_ent[k].get("spill_pt", 0.0)) for k in edited_keys)
    after_edit_spill = sum(float(a_ent[k].get("spill_pt", 0.0)) for k in edited_keys)
    before_bad = sum(1 for k in edited_keys if b_ent[k].get("state") in ("overflow", "clipped_missing"))
    after_bad = sum(1 for k in edited_keys if a_ent[k].get("state") in ("overflow", "clipped_missing"))
    before_total_spill = float(before_meas["summary"].get("total_spill_pt", 0.0))
    after_total_spill = float(after_meas["summary"].get("total_spill_pt", 0.0))

    strict_spill_drop = (after_edit_spill < before_edit_spill - 0.5) and (
        after_total_spill <= before_total_spill - 0.25
    )
    strict_count_drop = (after_bad < before_bad) and (after_edit_spill <= before_edit_spill + 0.1) and (
        after_total_spill <= before_total_spill + 0.25
    )
    if not (strict_spill_drop or strict_count_drop):
        return (
            False,
            f"overflow_did_not_strictly_decrease (before_spill={before_edit_spill:.2f}pt, after_spill={after_edit_spill:.2f}pt)",
        )
    return True, "strict_overflow_reduction_verified"


def single_pass_micro_refit(
    pptx_path: pathlib.Path,
    output_dir: pathlib.Path,
    preview_info: dict[str, Any],
    spec: dict[str, Any],
    diffs: list[dict[str, Any]],
    work_dir: pathlib.Path,
    renderer,
    edge_probe: dict[str, Any] | None = None,
    text_readback_gaps: list[dict[str, Any]] | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Run at most ONE post-render safe text-bounds micro-refit pass; revert cleanly unless strictly improved."""
    base_report: dict[str, Any] = {
        "available": False,
        "state": "skipped_no_pdf",
        "passes_attempted": 0,
        "floors_pt": _resolve_floors(spec),
        "proposed_edits": [],
        "accepted_edits": [],
        "reverted": False,
        "reason": "",
        "advisories": [],
    }
    if not HAS_PPTX or Presentation is None or not preview_info.get("pdf_file") or _load_pymupdf() is None:
        return base_report, preview_info
    if spec.get("disable_micro_refit"):
        base_report["state"] = "disabled_by_spec"
        return base_report, preview_info

    pdf_path = output_dir / preview_info["pdf_file"]
    if not pdf_path.is_file():
        return base_report, preview_info

    try:
        before_meas = measure_text_box_bounds(pptx_path, pdf_path, spec=spec, diffs=diffs)
        if not before_meas.get("available"):
            base_report["state"] = "measurement_unavailable"
            base_report["reason"] = str(before_meas.get("reason", "unavailable"))
            return base_report, preview_info

        # Fold any non-table clipped paragraphs reported by text_proof into measurement state.
        gap_keys = {f"p{g['page']}/s{g['shape_id']}" for g in (text_readback_gaps or []) if not g.get("table")}
        for gk in gap_keys:
            if gk in before_meas["entries"] and before_meas["entries"][gk].get("state") == "within":
                before_meas["entries"][gk]["state"] = "clipped_missing"
                before_meas["summary"]["clipped_count"] += 1

        before_geo = _collect_pdf_geo_totals(pdf_path)
        edge_before = (
            verify_edge_lines_in_pdf(pptx_path, pdf_path, edge_probe)
            if (edge_probe and edge_probe.get("available"))
            else None
        )

        offenders = [
            item
            for item in before_meas["entries"].values()
            if item.get("state") in ("overflow", "clipped_missing")
        ]
        eligible = [it for it in offenders if _compute_refit_scale(it) is not None]

        report: dict[str, Any] = {
            "available": True,
            "state": "no_overflow_detected",
            "passes_attempted": 0,
            "floors_pt": _resolve_floors(spec),
            "before_summary": before_meas["summary"],
            "before_collisions": before_geo,
            "after_summary": before_meas["summary"],
            "proposed_edits": [],
            "accepted_edits": [],
            "reverted": False,
            "reason": "",
            "advisories": [],
        }

        if not offenders:
            return report, preview_info

        if not eligible:
            locked_or_excl = [f"{it['key']}({','.join(it.get('excluded') or ['locked'])})" for it in offenders[:4]]
            report["state"] = "skipped_locked_or_excluded"
            report["reason"] = "offending_frames_locked_or_excluded"
            report["advisories"].append(
                f"micro_refit skipped ({len(offenders)} overflowing frame(s) locked/excluded): {', '.join(locked_or_excl)}"
            )
            return report, preview_info

        # Perform AT MOST ONE bounded micro-refit pass in an isolated scratch directory.
        temp_parent = str(work_dir) if work_dir.is_dir() else None
        with tempfile.TemporaryDirectory(dir=temp_parent, prefix="micro_refit_") as td:
            trial_dir = pathlib.Path(td)
            trial_pptx = trial_dir / pptx_path.name
            shutil.copyfile(pptx_path, trial_pptx)
            proposed = _apply_refit_to_pptx(trial_pptx, eligible)
            report["proposed_edits"] = proposed
            if not proposed:
                report["state"] = "skipped_at_font_floor"
                report["reason"] = "all_offending_frames_at_font_floor"
                report["advisories"].append(
                    "micro_refit skipped: offending text frame(s) already at safe minimum font floor; kept initial draft"
                )
                return report, preview_info

            report["passes_attempted"] = 1
            trial_preview = renderer(trial_pptx, trial_dir)
            if not trial_preview.get("pdf_rendered") or not trial_preview.get("pdf_file"):
                report["state"] = "reverted"
                report["reverted"] = True
                report["reason"] = "trial_render_failed"
                report["advisories"].append("micro_refit reverted to initial draft: trial PDF render unavailable")
                return report, preview_info

            trial_pdf = trial_dir / trial_preview["pdf_file"]
            after_meas = measure_text_box_bounds(trial_pptx, trial_pdf, spec=spec, diffs=diffs)
            after_geo = _collect_pdf_geo_totals(trial_pdf)
            edge_after = (
                verify_edge_lines_in_pdf(trial_pptx, trial_pdf, edge_probe)
                if (edge_probe and edge_probe.get("available"))
                else None
            )

            accepted, reason = evaluate_micro_refit(
                before_meas,
                after_meas,
                before_geo,
                after_geo,
                proposed,
                edge_before=edge_before,
                edge_after=edge_after,
            )
            report["trial_summary"] = after_meas.get("summary", {})
            report["trial_collisions"] = after_geo
            report["reason"] = reason

            # Also verify trial PPTX reopens cleanly with unchanged slide count.
            if accepted:
                try:
                    if len(Presentation(str(trial_pptx)).slides) != len(Presentation(str(pptx_path)).slides):
                        accepted = False
                        reason = "trial_slide_count_changed"
                        report["reason"] = reason
                except Exception as exc:
                    accepted = False
                    reason = f"trial_reopen_failed:{type(exc).__name__}"
                    report["reason"] = reason

            if accepted:
                shutil.copyfile(trial_pptx, pptx_path)
                shutil.copyfile(trial_pdf, output_dir / trial_preview["pdf_file"])
                # Replace stale slide PNG previews cleanly.
                for old_png in preview_info.get("png_previews", []):
                    (output_dir / old_png).unlink(missing_ok=True)
                for png_name in trial_preview.get("png_previews", []):
                    shutil.copyfile(trial_dir / png_name, output_dir / png_name)
                report["state"] = "accepted"
                report["accepted_edits"] = proposed
                report["after_summary"] = after_meas.get("summary", {})
                if after_meas.get("summary", {}).get("overflow_count", 0) > 0:
                    report["advisories"].append(
                        f"micro_refit accepted ({len(proposed)} frame(s) reduced overflow), "
                        f"with {after_meas['summary']['overflow_count']} frame(s) still tight"
                    )
                return report, trial_preview

            # Strict revert: initial draft in output_dir was never overwritten!
            report["state"] = "reverted"
            report["reverted"] = True
            report["advisories"].append(f"micro_refit reverted to initial draft: {reason}")
            return report, preview_info
    except Exception as exc:
        base_report["available"] = True
        base_report["state"] = "reverted"
        base_report["reverted"] = True
        base_report["reason"] = f"error:{type(exc).__name__}"
        base_report["advisories"].append(
            f"micro_refit reverted to initial draft after unexpected error: {type(exc).__name__}"
        )
        return base_report, preview_info
