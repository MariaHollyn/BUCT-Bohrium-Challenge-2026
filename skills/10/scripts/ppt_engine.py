#!/usr/bin/env python3
"""Native academic slides. Specialist module: adapter, v7.1.0."""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse
import contextlib
import csv
import datetime
import io
import json
import os
import pathlib
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET
import zipfile
from typing import Any

SCRIPT_DIR = pathlib.Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from core_guardrails import (
    adapt_result_to_contract,
    clear_checkpoint_marker,
    extract_contract_schema,
    map_status_to_enum,
    parse_status_enum,
    read_json_strict,
    sha256_file,
    try_import_optional,
    try_import_pymupdf,
    validate_harness_contract,
    write_early_checkpoint,
    write_json_lf,
    write_text_lf,
)

import native_deck as native
import evidence
import adapter as specialist

ENGINE_VERSION = "7.1.0"
DEFAULT_PPTX_NAME = "presentation.pptx"


def _resolve_pptx_name(
    spec: dict[str, Any],
    case_obj: dict[str, Any],
    workorder_obj: dict[str, Any] | None = None,
    task_md: str = "",
) -> str:
    explicit = str(spec.get("output_pptx_name") or "").strip()
    if explicit and "/" not in explicit and "\\" not in explicit and explicit.lower().endswith(".pptx"):
        return explicit
    contract = case_obj.get("output_contract", {}) if isinstance(case_obj, dict) else {}
    if isinstance(contract, dict):
        props = contract.get("properties") if isinstance(contract.get("properties"), dict) else contract
        for v in props.values():
            cand = ""
            if isinstance(v, dict):
                cand = str(v.get("const") or v.get("value") or v.get("default") or v.get("path") or "").strip()
            elif isinstance(v, str):
                cand = v.strip()
            if cand.lower().endswith(".pptx"):
                bn = pathlib.Path(cand).name
                if bn and "backup" not in bn.lower():
                    return bn
        req_files = contract.get("required_files")
        if isinstance(req_files, list):
            for rf in req_files:
                s = str(rf.get("path") if isinstance(rf, dict) else (rf or "")).strip()
                if s.lower().endswith(".pptx") and "backup" not in s.lower():
                    bn = pathlib.Path(s).name
                    if bn:
                        return bn
    if isinstance(workorder_obj, dict):
        for k in ("output_pptx_name", "editable_source", "output_file", "output_pptx"):
            cand = str(workorder_obj.get(k) or "").strip()
            if cand.lower().endswith(".pptx") and "backup" not in cand.lower():
                bn = pathlib.Path(cand).name
                if bn:
                    return bn
    if task_md:
        m = re.search(r"/app/output/([A-Za-z0-9_.-]+\.pptx)\b", task_md)
        if m and "backup" not in m.group(1).lower():
            return m.group(1)
        if re.search(r"\bpresentation\.pptx\b", task_md):
            return "presentation.pptx"
    return DEFAULT_PPTX_NAME


SKIP_META = {"case.json", "sample-case.json", "task.md", "readme.md"}
TEXT_EXTS = {".md", ".txt", ".tex", ".json", ".yaml", ".yml", ".csv", ".tsv", ".bib"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".svg"}
PPTX_EXTS = {".pptx"}
DOCX_EXTS = {".docx"}

A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
P_NS = "http://schemas.openxmlformats.org/presentationml/2006/main"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"

CERTIFY_OVERCLAIM_RE = re.compile(
    r"(?:"
    r"\btechnical\s+file\s+checks?\s+(?:certif(?:y|ies)|prove[sd]?|guarantee[sd]?)\s+(?:presentation\s+)?(?:science|quality)\b"
    r"|\bcertified\s+scientifically\s+valid\s+by\s+file\s+check\b"
    r"|技术文件检查已证明科学质量"
    r")",
    re.I,
)
NEGATION_RE = re.compile(
    r"\b(?:neither|nor|not|no|never|without|cannot|can't|do\s+not|does\s+not|did\s+not|avoid|refuse)\b|不证明|不能证明|不代表|并未|没有|严禁",
    re.I,
)


def _has_unnegated_claim(text: str) -> list[str]:
    hits: list[str] = []
    for m in CERTIFY_OVERCLAIM_RE.finditer(text or ""):
        ctx = text[max(0, m.start() - 90) : m.start()]
        clause = re.split(r"[.!?\n。！？;；]", ctx)[-1]
        if NEGATION_RE.search(clause):
            continue
        hits.append(m.group(0))
    return hits


def _safe_rel(path: pathlib.Path, root: pathlib.Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except Exception:
        return path.name


def _extract_pdf_text(path: pathlib.Path) -> tuple[str, str]:
    try:
        with contextlib.redirect_stdout(sys.stderr):
            try:
                import pymupdf as _pdf_mod  # type: ignore
            except ImportError:
                import fitz as _pdf_mod  # type: ignore
        try:
            _pdf_mod.TOOLS.mupdf_display_errors(False)
        except Exception:
            pass
        doc = _pdf_mod.open(str(path))
        pages = []
        for idx, page in enumerate(doc, 1):
            t = (page.get_text("text") or "").strip()
            if t:
                pages.append(f"[Page {idx}]\n{t}")
        doc.close()
        if pages:
            return "\n\n".join(pages), ""
    except Exception:
        pass
    pdftotext = shutil.which("pdftotext")
    if pdftotext:
        try:
            p = subprocess.run(
                [pdftotext, "-layout", str(path), "-"], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=30
            )
            if p.returncode == 0 and p.stdout.strip():
                return "\n\n".join(
                    f"[Page {i}]\n{t}" for i, t in enumerate(p.stdout.split("\f"), 1) if t.strip()
                ), ""
        except Exception:
            pass
    return "", "pdf_extraction_unavailable_or_empty"


def _extract_docx_text(path: pathlib.Path) -> tuple[str, str]:
    try:
        with zipfile.ZipFile(path, "r") as zf:
            if "word/document.xml" not in zf.namelist():
                return "", "docx_missing_document_xml"
            root = ET.fromstring(zf.read("word/document.xml"))
            paras = []
            for pel in root.iter(f"{{{W_NS}}}p"):
                line = "".join(t.text or "" for t in pel.iter(f"{{{W_NS}}}t")).strip()
                if line:
                    paras.append(line)
            return "\n\n".join(paras), ""
    except Exception as exc:
        return "", f"docx_error:{type(exc).__name__}"


def _inspect_pptx(path: pathlib.Path) -> tuple[dict[str, Any], str]:
    """Inspect .pptx master layouts, slide dimensions, and existing slides (python-pptx or stdlib XML)."""
    pptx_mod = try_import_optional("pptx")
    if pptx_mod is not None:
        try:
            prs = pptx_mod.Presentation(str(path))
            layouts = []
            for idx, lay in enumerate(prs.slide_layouts):
                phs = [{"idx": ph.placeholder_format.idx, "name": ph.name} for ph in lay.placeholders]
                layouts.append({"index": idx, "name": lay.name, "placeholders": phs})
            slides = []
            for sidx, sl in enumerate(prs.slides, 1):
                texts = []
                title_txt = ""
                if sl.shapes.title and sl.shapes.title.has_text_frame:
                    title_txt = sl.shapes.title.text_frame.text.strip()
                for sh in sl.shapes:
                    if sh.has_text_frame:
                        t = sh.text_frame.text.strip()
                        if t:
                            texts.append(t)
                notes_txt = ""
                if sl.has_notes_slide and sl.notes_slide.notes_text_frame:
                    notes_txt = sl.notes_slide.notes_text_frame.text.strip()
                slides.append(
                    {
                        "slide_number": sidx,
                        "layout_name": sl.slide_layout.name if sl.slide_layout else "",
                        "title": title_txt,
                        "text_preview": " | ".join(texts)[:500],
                        "notes_preview": notes_txt[:300],
                        "notes": notes_txt,
                        "shape_count": len(sl.shapes),
                        "objects": native.objects(sl),
                    }
                )
            return {
                "masters": native.catalog(prs),
                "slide_count": len(slides),
                "width_in": round(prs.slide_width / 914400.0, 2),
                "height_in": round(prs.slide_height / 914400.0, 2),
                "layouts": layouts,
                "slides": slides,
            }, ""
        except Exception:
            pass

    # Pure-stdlib XML fallback
    try:
        with zipfile.ZipFile(path, "r") as zf:
            names = zf.namelist()
            slide_files = sorted(
                [n for n in names if re.match(r"^ppt/slides/slide\d+\.xml$", n)],
                key=lambda s: int(re.findall(r"\d+", s)[-1]),
            )
            layout_files = sorted(
                [n for n in names if re.match(r"^ppt/slideLayouts/slideLayout\d+\.xml$", n)]
            )
            layouts = []
            for idx, lf in enumerate(layout_files):
                lroot = ET.fromstring(zf.read(lf))
                cSld = lroot.find(f"{{{P_NS}}}cSld")
                lname = cSld.attrib.get("name", f"Layout_{idx}") if cSld is not None else f"Layout_{idx}"
                layouts.append({"index": idx, "name": lname, "placeholders": []})
            slides = []
            for sidx, sf in enumerate(slide_files, 1):
                sroot = ET.fromstring(zf.read(sf))
                txts = [t.text.strip() for t in sroot.iter(f"{{{A_NS}}}t") if t.text and t.text.strip()]
                slides.append(
                    {
                        "slide_number": sidx,
                        "layout_name": "",
                        "title": txts[0] if txts else "",
                        "text_preview": " | ".join(txts)[:500],
                        "notes_preview": "",
                        "shape_count": sum(1 for _ in sroot.iter(f"{{{P_NS}}}sp")),
                    }
                )
            return {
                "slide_count": len(slides),
                "width_in": 13.33,
                "height_in": 7.5,
                "layouts": layouts,
                "slides": slides,
            }, ""
    except Exception as exc:
        return {}, f"pptx_parse_error:{type(exc).__name__}"


# Inspect the serialized deck against its original or target template.


def audit_deck(path, spec, inp, preview):
    audit = {"issues": [], "pages": []}
    issues = audit["issues"]
    mod = try_import_optional("pptx")
    if not mod:
        issues.append("native inspection requires python-pptx")
        return audit
    doc = mod.Presentation(str(path))
    W, H = doc.slide_width, doc.slide_height
    editing = spec.get("mode") == "edit_existing"
    ref = spec.get("starting_deck_rel" if editing else "template_rel")
    old = None
    if ref:
        old = mod.Presentation(str(inp / ref))
        if (W, H) != (old.slide_width, old.slide_height):
            issues.append("page size changed")
        with zipfile.ZipFile(path) as now, zipfile.ZipFile(inp / ref) as before:
            parts = [
                k
                for k in before.namelist()
                if k.startswith(("ppt/slideMasters/", "ppt/theme/", "ppt/slideLayouts/"))
                and k.endswith(".xml")
            ]
            import xml.etree.ElementTree as ET

            def xml(k, z):
                return ET.canonicalize(z.read(k).decode("utf8"), strip_text=True)

            changed = [k for k in parts if k not in now.namelist() or xml(k, now) != xml(k, before)]
            audit.update(template_parts=len(parts), template_parts_changed=changed)
            if changed:
                issues.append("master, layout or theme changed; inspect page-audit")
    elif editing:
        issues.append("missing starting deck")
    planned = {int(sl.get("slide_number", i)): sl for i, sl in enumerate(spec["slides"], 1)}
    minutes = float(spec.get("time_budget_minutes") or 0)

    def signature(sl):
        return native.snapshot(sl)

    for n, sl in enumerate(doc.slides, 1):
        item = planned.get(n, {})
        page = dict(
            page=n,
            layout=sl.slide_layout.name,
            master=str(sl.slide_layout.slide_master.part.partname),
            planned_seconds=item.get(
                "seconds", round((minutes * 60 - (60 if minutes >= 3 else 0)) / len(doc.slides), 2)
            ),
            sources=item.get("source_anchors", []),
            figures=[sh.name for sh in sl.shapes if native.is_picture(sh)],
        )
        if editing and old and n <= len(old.slides) and n not in planned:
            page["untouched_xml"] = signature(sl) == signature(old.slides[n - 1])
            if not page["untouched_xml"]:
                issues.append(f"p{n}: untouched slide XML changed")
        if item and not editing:
            layout, _ = native.select_layout(doc, item, n)
            if sl.slide_layout != layout:
                issues.append(f"p{n}: layout mismatch")
        page["title"] = sl.shapes.title.text if sl.shapes.title is not None else item.get("title", "")
        native.inspect_page(sl, item, page, issues, n, inp)
        visible = " ".join(sh.text for sh in sl.shapes if sh.has_text_frame)
        if item.get("title") and evidence.norm(item["title"]) not in evidence.norm(visible):
            issues.append(f"p{n}: title not written")
        if item.get("image_rel") and not page["figures"]:
            issues.append(f"p{n}: missing image")
        for sh in sl.shapes:
            if sh.has_text_frame and not sh.text.strip():
                continue
            if any(v is None for v in (sh.left, sh.top, sh.width, sh.height)):
                continue
            if (
                min(sh.left, sh.top) < -1000
                or sh.left + sh.width > W + 1000
                or sh.top + sh.height > H + 1000
            ):
                page.setdefault("outside", []).append(sh.name)
        if page.get("outside") and not (editing and page.get("untouched_xml")):
            if editing and old and n <= len(old.slides):
                existing = {sh.shape_id: native.bounds(sh) for sh in old.slides[n - 1].shapes}
                if any(
                    sh.name in page["outside"] and existing.get(sh.shape_id) != native.bounds(sh)
                    for sh in sl.shapes
                ):
                    issues.append(f"p{n}: new off-slide geometry")
            else:
                issues.append(f"p{n}: inspect bounds")
        audit["pages"].append(page)
    if minutes and sum(float(x["planned_seconds"]) for x in audit["pages"]) > minutes * 60 + 1:
        issues.append("timing exceeds budget")
    audit["pdf_geometry_warnings"] = []
    if preview.get("pdf_file"):
        pdf = try_import_pymupdf()
        if not pdf:
            audit["pdf_text_check"] = "unavailable"
        if pdf:
            with pdf.open(str(path.parent / preview["pdf_file"])) as rendered:
                audit["pdf_pages"] = len(rendered)
                if len(rendered) != len(doc.slides):
                    issues.append("PDF page count mismatch")
                for n, pg in enumerate(rendered):
                    if n >= len(audit["pages"]):
                        break
                    native.pdf_check(pg, audit["pages"][n], n + 1, issues)
                    geo_warns = native.audit_pdf_page_geometry(pg, audit["pages"][n], n + 1)
                    audit["pdf_geometry_warnings"].extend(geo_warns)
                    audit["pages"][n]["outside_pdf"] = (
                        audit["pages"][n].get("pdf_geometry", {}).get("clipped_body_text_count", 0) > 0
                    )
                    audit["pages"][n]["pdf_text_length"] = len(pg.get_text().strip())
                    if pg.get_pixmap(matrix=pdf.Matrix(0.4, 0.4)).is_unicolor:
                        issues.append(f"p{n + 1}: single-color PDF page")
    audit["pdf_geometry_summary"] = native.summarize_pdf_geometry(audit["pages"])
    return audit


def add_page(prs, sl_spec, idx, spec, input_dir, edge_probe=None):
    try:
        from pptx.util import Pt
    except ImportError as exc:
        raise RuntimeError(
            "Install python-pptx and Pillow for native presentation files. Missing module: "
            + str(exc.name)
        ) from exc
    layout, lay_idx = native.select_layout(prs, sl_spec, idx)
    sl = prs.slides.add_slide(layout)
    band = (0, prs.slide_height)
    if spec.get("template_rel") and hasattr(specialist, "fit_inherited_slots"):
        tpl_targets = {p.placeholder_format.idx: p for p in sl.placeholders if specialist.role(p) not in (13, 15, 16)}
        band_fn = getattr(specialist, "_effective_band_for_slots", None)
        band = band_fn(prs, sl, tpl_targets, edge_probe=edge_probe) if band_fn else specialist._text_bands(prs, sl, edge_probe=edge_probe)
        specialist.fit_inherited_slots(prs, tpl_targets, band)
    if sl.shapes.title and sl.shapes.title.has_text_frame:
        sl.shapes.title.text_frame.text = str(sl_spec.get("title", "")).strip()

    bullets = [str(b).strip() for b in sl_spec.get("bullets", []) if str(b).strip()]
    W, H = prs.slide_width, prs.slide_height
    band_top, band_bottom = band
    if not sl.shapes.title and sl_spec.get("title"):
        t_top = max(int(0.04 * H), band_top)
        t_h = min(int(0.14 * H), max(int(0.08 * H), band_bottom - t_top - int(0.02 * H)))
        heading = sl.shapes.add_textbox(int(0.055 * W), t_top, int(0.89 * W), t_h)
        heading.text_frame.text = str(sl_spec["title"])
        heading.text_frame.paragraphs[0].font.size = Pt(25)
    if sl_spec.get("body_idx") is not None:
        native.slot(sl, sl_spec["body_idx"])
        if sl_spec.get("media_idx") == sl_spec.get("body_idx"):
            raise ValueError("body and media share a slot")
    placed_body = False
    for ph in sl.placeholders:
        if (
            ph.placeholder_format.idx != 0
            and ph.has_text_frame
            and int(ph.placeholder_format.type) in (2, 4, 7)
            and sl_spec.get("body_idx", ph.placeholder_format.idx) == ph.placeholder_format.idx
        ):
            tf = ph.text_frame
            tf.clear()
            for bi, btxt in enumerate(bullets):
                p = tf.paragraphs[0] if bi == 0 else tf.add_paragraph()
                native.write_bullet_paragraph(p, btxt)
            body = ph
            placed_body = True
            break
    if not placed_body and bullets and sl_spec.get("body_idx") is not None:
        raise ValueError("selected body placeholder incompatible")
    if not placed_body and bullets:
        b_top = max(int(0.24 * H), band_top)
        b_bot = min(int(0.88 * H), band_bottom)
        b_h = b_bot - b_top if b_bot - b_top >= int(0.20 * H) else int(0.64 * H)
        body = tb = sl.shapes.add_textbox(int(0.06 * W), b_top, int(0.87 * W), b_h)
        tf = tb.text_frame
        tf.word_wrap = True
        for bi, btxt in enumerate(bullets):
            p = tf.paragraphs[0] if bi == 0 else tf.add_paragraph()
            native.write_bullet_paragraph(p, f"• {btxt}", font_pt=17)

    native.render_content(
        prs, sl, input_dir, spec, sl_spec, body if (placed_body or bullets) else None, bool(bullets), band=band
    )
    if (
        not spec.get("template_rel")
        and spec["mode"] != "edit_existing"
        or sl_spec.get("show_source_footer")
    ):
        native.add_source_footer(prs, sl, sl_spec, idx, len(spec["slides"]))
    contrast_edits = []
    if spec.get("template_rel") and hasattr(specialist, "adapt_text_contrast"):
        try:
            t_map = specialist._theme_color_map(sl)
            s_bg = specialist._resolve_slide_bg_rgb(sl, t_map)
            all_sh = list(sl.shapes)
            for sh_item in all_sh:
                contrast_edits.extend(
                    specialist.adapt_text_contrast(
                        sl, sh_item, s_bg, t_map, slide_number=idx, sibling_shapes=all_sh
                    )
                )
        except Exception:
            pass
    if sl_spec.get("speaker_notes"):
        sl.notes_slide.notes_text_frame.text = evidence.format_speaker_notes(sl_spec["speaker_notes"])

    return {
        "slide_number": idx,
        "action": "created_from_layout",
        "master_index": sl_spec.get("master_index", 0),
        "transfer": sl_spec.get("transfer"),
        "layout_index": lay_idx,
        "layout": sl.slide_layout.name,
        "after_title": str(sl_spec.get("title", "")),
        "reason": str(sl_spec.get("narrative_role", "slide")),
        **({"contrast_adaptations": contrast_edits} if contrast_edits else {}),
    }


def _build_pptx_deck(
    pptx_path: pathlib.Path,
    spec: dict[str, Any],
    input_dir: pathlib.Path,
    edge_probe: dict[str, Any] | None = None,
) -> tuple[str, list[dict[str, Any]], list[str]]:
    """Preserve the selected template or original slide package."""
    mode = str(spec.get("mode", "from_template")).strip().lower()
    template_rel = str(spec.get("template_rel", "")).strip()
    starting_rel = str(spec.get("starting_deck_rel", "")).strip()
    slides_spec = spec.get("slides", [])
    diffs: list[dict[str, Any]] = []
    notes: list[str] = []

    pptx_mod = try_import_optional("pptx")
    pptx_util = try_import_optional("pptx.util")
    if pptx_mod is None or pptx_util is None:
        raise RuntimeError("Install python-pptx for native deck editing")

    Presentation = pptx_mod.Presentation
    Inches = pptx_util.Inches

    src_pptx: pathlib.Path | None = None
    if mode == "edit_existing" and (not starting_rel or not (input_dir / starting_rel).is_file()):
        raise ValueError("edit_existing requires valid starting_deck_rel")
    if mode == "edit_existing" and starting_rel and (input_dir / starting_rel).is_file():
        src_pptx = input_dir / starting_rel
    elif template_rel and (input_dir / template_rel).is_file():
        src_pptx = input_dir / template_rel

    if mode not in ("edit_existing", "from_template"):
        raise ValueError("unknown mode")
    if mode == "from_template" and template_rel and not src_pptx:
        raise ValueError("template file missing")
    if src_pptx is not None:
        prs = Presentation(str(src_pptx))
    else:
        prs = Presentation()
        prs.slide_width = Inches(13.333)
        prs.slide_height = Inches(7.5)

    if mode == "from_template":
        while len(prs.slides) > 0:
            rid = prs.slides._sldIdLst[0].rId
            prs.part.drop_rel(rid)
            del prs.slides._sldIdLst[0]
    if mode == "edit_existing" or spec.get("starting_deck_rel"):
        diffs = specialist.build(prs, spec, input_dir, add_page, edge_probe=edge_probe)
    else:
        diffs = [add_page(prs, it, i, spec, input_dir, edge_probe=edge_probe) for i, it in enumerate(slides_spec, 1)]
    pptx_path.parent.mkdir(parents=True, exist_ok=True)
    prs.save(str(pptx_path))
    return "python_pptx", diffs, notes


def _verify_pptx_package(
    pptx_path: pathlib.Path, expected_min_slides: int
) -> tuple[bool, int, list[str]]:
    errs: list[str] = []
    if not pptx_path.is_file():
        return False, 0, [f"{pptx_path.name} missing"]
    try:
        with zipfile.ZipFile(pptx_path, "r") as zf:
            names = set(zf.namelist())
            for req in ("[Content_Types].xml", "_rels/.rels", "ppt/presentation.xml"):
                if req not in names:
                    errs.append(f"pptx_missing_part:{req}")
            if "ppt/presentation.xml" in names:
                ET.fromstring(zf.read("ppt/presentation.xml"))
            slide_files = sorted(n for n in names if re.match(r"^ppt/slides/slide\d+\.xml$", n))
            for sf in slide_files:
                ET.fromstring(zf.read(sf))
            if len(slide_files) < expected_min_slides:
                errs.append(
                    f"pptx_slide_count_low: actual={len(slide_files)} < expected={expected_min_slides}"
                )
            return (len(errs) == 0), len(slide_files), errs
    except Exception as exc:
        return False, 0, [f"pptx_corrupt:{type(exc).__name__}"]


def _find_soffice() -> str | None:
    found = shutil.which("soffice") or shutil.which("libreoffice")
    if found:
        return found
    if os.name == "nt":
        for env_k in ("LOCALAPPDATA", "ProgramFiles", "ProgramFiles(x86)"):
            base = os.environ.get(env_k)
            if base:
                for sub in ("Programs/LibreOffice/program/soffice.com", "LibreOffice/program/soffice.com", "LibreOffice/program/soffice.exe"):
                    cand = pathlib.Path(base) / sub
                    if cand.is_file():
                        return str(cand)
    return None


def _try_render_previews(
    pptx_path: pathlib.Path, output_dir: pathlib.Path, skip: bool = False, pdf_only: bool = False
) -> dict[str, Any]:
    if skip:
        return {"pdf_rendered": False, "png_previews": [], "status": "preview_skipped_by_flag"}
    soffice = _find_soffice()
    info: dict[str, Any] = {
        "pdf_rendered": False,
        "png_previews": [],
        "status": "renderer_unavailable_local",
    }
    if not soffice:
        return info
    try:
        import tempfile

        with tempfile.TemporaryDirectory() as scratch:
            temp = pathlib.Path(scratch)
            env = dict(os.environ)
            if not env.get("HOME"):
                env["HOME"] = str(temp)
            p = subprocess.run(
                [
                    soffice,
                    "-env:UserInstallation=" + (temp / "profile").as_uri(),
                    "--headless",
                    "--convert-to",
                    "pdf",
                    "--outdir",
                    str(temp),
                    str(pptx_path.resolve()),
                ],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=80,
                env=env,
            )
            fresh = temp / (pptx_path.stem + ".pdf")
            if p.returncode or not fresh.is_file():
                info["status"] = "render_failed"
                return info
            shutil.copyfile(fresh, output_dir / fresh.name)
        pdf_path = output_dir / f"{pptx_path.stem}.pdf"
        if p.returncode == 0 and pdf_path.is_file() and pdf_path.stat().st_size > 100:
            info["pdf_rendered"] = True
            info["pdf_file"] = pdf_path.name
            info["status"] = "pdf_rendered"
            if pdf_only:
                return info
            pdf = try_import_pymupdf()
            if pdf:
                with pdf.open(str(pdf_path)) as pages:
                    digits = max(2, len(str(len(pages))))
                    for n, pg in enumerate(pages, 1):
                        name = f"{pptx_path.stem}-slide-{n:0{digits}d}.png"
                        pg.get_pixmap(matrix=pdf.Matrix(2, 2), alpha=False).save(str(output_dir / name))
                        info["png_previews"].append(name)
            elif shutil.which("pdftoppm"):
                prefix = pptx_path.stem + "-slide"
                r2 = subprocess.run(
                    [
                        shutil.which("pdftoppm"),
                        "-png",
                        "-r",
                        "144",
                        str(pdf_path),
                        str(output_dir / prefix),
                    ],
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    timeout=50,
                )
                if r2.returncode == 0:
                    info["png_previews"] = sorted(
                        x.name
                        for x in output_dir.iterdir()
                        if x.name.startswith(prefix) and x.suffix == ".png"
                    )
            if info["png_previews"]:
                info["status"] = "pdf_and_png_rendered"
    except Exception as exc:
        info["status"] = f"render_error:{type(exc).__name__}"
    return info


# ---------- Subcommand: init ----------


def cmd_init(args: argparse.Namespace) -> int:
    case_path = pathlib.Path(args.case)
    input_dir = pathlib.Path(args.input)
    work_dir = pathlib.Path(args.work)
    output_dir = pathlib.Path(args.output)
    work_dir.mkdir(parents=True, exist_ok=True)
    output_dir.mkdir(parents=True, exist_ok=True)

    case_obj = read_json_strict(case_path) if case_path.exists() else {}
    task_md = (
        (input_dir / "task.md").read_text(encoding="utf-8", errors="replace")
        if (input_dir / "task.md").exists()
        else ""
    )

    inventory: list[dict[str, Any]] = []
    unreadable: list[dict[str, Any]] = []
    pptx_details: list[dict[str, Any]] = []
    text_blobs: list[tuple[str, str]] = []
    image_rels: list[str] = []

    for p in sorted(input_dir.rglob("*")):
        if not p.is_file() or p.name.lower() in SKIP_META:
            continue
        rel = _safe_rel(p, input_dir)
        sha = sha256_file(p)
        ext = p.suffix.lower()
        size = p.stat().st_size
        if size == 0:
            rec = {
                "source_rel": rel,
                "kind": "unreadable_quarantined",
                "ext": ext,
                "bytes": 0,
                "sha256": sha,
                "readable": False,
                "issue": "empty_file",
            }
            inventory.append(rec)
            unreadable.append(rec)
            continue

        if ext in PPTX_EXTS:
            info, err = _inspect_pptx(p)
            if err:
                rec = {
                    "source_rel": rel,
                    "kind": "unreadable_quarantined",
                    "ext": ext,
                    "bytes": size,
                    "sha256": sha,
                    "readable": False,
                    "issue": err,
                }
                inventory.append(rec)
                unreadable.append(rec)
            else:
                pptx_details.append({"source_rel": rel, **info})
                inventory.append(
                    {
                        "source_rel": rel,
                        "kind": "pptx_deck_or_template",
                        "ext": ext,
                        "bytes": size,
                        "sha256": sha,
                        "readable": True,
                        "issue": "",
                        "slides": info["slide_count"],
                    }
                )
        elif ext == ".pdf":
            txt, err = _extract_pdf_text(p)
            if err or not txt.strip():
                rec = {
                    "source_rel": rel,
                    "kind": "unreadable_quarantined",
                    "ext": ext,
                    "bytes": size,
                    "sha256": sha,
                    "readable": False,
                    "issue": err or "empty_pdf",
                }
                inventory.append(rec)
                unreadable.append(rec)
            else:
                inventory.append(
                    {
                        "source_rel": rel,
                        "kind": "source_paper_pdf",
                        "ext": ext,
                        "bytes": size,
                        "sha256": sha,
                        "readable": True,
                        "issue": "",
                    }
                )
                text_blobs.append((rel, txt))
        elif ext in DOCX_EXTS:
            txt, err = _extract_docx_text(p)
            if err or not txt.strip():
                rec = {
                    "source_rel": rel,
                    "kind": "unreadable_quarantined",
                    "ext": ext,
                    "bytes": size,
                    "sha256": sha,
                    "readable": False,
                    "issue": err,
                }
                inventory.append(rec)
                unreadable.append(rec)
            else:
                inventory.append(
                    {
                        "source_rel": rel,
                        "kind": "source_docx",
                        "ext": ext,
                        "bytes": size,
                        "sha256": sha,
                        "readable": True,
                        "issue": "",
                    }
                )
                text_blobs.append((rel, txt))
        elif ext in IMAGE_EXTS:
            image_rels.append(rel)
            inventory.append(
                {
                    "source_rel": rel,
                    "kind": "figure_image_asset",
                    "ext": ext,
                    "bytes": size,
                    "sha256": sha,
                    "readable": True,
                    "issue": "",
                }
            )
        elif ext in TEXT_EXTS:
            raw = p.read_bytes()
            if b"\x00" in raw[:4096]:
                rec = {
                    "source_rel": rel,
                    "kind": "unreadable_quarantined",
                    "ext": ext,
                    "bytes": size,
                    "sha256": sha,
                    "readable": False,
                    "issue": "binary_null_bytes",
                }
                inventory.append(rec)
                unreadable.append(rec)
            else:
                txt = raw.decode("utf-8-sig", errors="replace").replace("\r\n", "\n").replace("\r", "\n")
                inventory.append(
                    {
                        "source_rel": rel,
                        "kind": "source_text_or_table",
                        "ext": ext,
                        "bytes": size,
                        "sha256": sha,
                        "readable": True,
                        "issue": "",
                    }
                )
                text_blobs.append((rel, txt))
        else:
            inventory.append(
                {
                    "source_rel": rel,
                    "kind": "companion_asset",
                    "ext": ext,
                    "bytes": size,
                    "sha256": sha,
                    "readable": True,
                    "issue": "",
                }
            )

    cid = str(case_obj.get("case_id", "UNKNOWN_CASE"))
    m_index = {
        "case_sha256": sha256_file(case_path) if case_path.is_file() else None,
        "engine_version": ENGINE_VERSION,
        "case_id": cid,
        "generated_at_utc": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "python_pptx_available": try_import_optional("pptx") is not None,
        "files_count": len(inventory),
        "pptx_files_count": len(pptx_details),
        "images_count": len(image_rels),
        "inventory": inventory,
        "unreadable_files": unreadable,
    }
    write_json_lf(work_dir / "material-index.json", m_index)
    write_json_lf(
        work_dir / "pptx-inventory.json",
        {"case_id": cid, "pptx_files": pptx_details, "image_assets": image_rels},
    )

    buf = io.StringIO()
    w = csv.DictWriter(
        buf, fieldnames=["source_rel", "kind", "ext", "bytes", "readable", "slides", "issue"]
    )
    w.writeheader()
    for it in inventory:
        w.writerow(
            {
                k: it.get(k, "")
                for k in ("source_rel", "kind", "ext", "bytes", "readable", "slides", "issue")
            }
        )
    write_text_lf(work_dir / "inputs-inventory.csv", buf.getvalue())

    digest = [
        f"# Academic Presentation Source & Template Digest — `{cid}`",
        "",
        f"- **Files**: `{len(inventory)}` | **PPTX Templates/Decks**: `{len(pptx_details)}` | **Figures**: `{len(image_rels)}` | **python-pptx**: `{m_index['python_pptx_available']}`",
        "",
        "## Exact `/input/case.json` Contract",
        "```json",
        json.dumps(case_obj, ensure_ascii=False, indent=2)[:5500],
        "```",
        "",
    ]
    if task_md.strip():
        digest.extend(["## `/input/task.md` Excerpt", task_md.strip()[:2400], ""])

    # Show task-specific instructions before long paper excerpts.
    workorder_obj: dict[str, Any] = {
        k: case_obj[k]
        for k in ("mode", "starting_deck_rel", "template_rel", "slide_count_target", "output_pptx_name")
        if case_obj.get(k)
    }
    priority_blobs = []
    other_blobs = []
    for rel, txt in text_blobs:
        rlow = rel.lower()
        if any(k in rlow for k in ("workorder", "material.json", "requirements.json", "rubric")):
            priority_blobs.append((rel, txt))
            if "workorder" in rlow and rel.endswith(".json"):
                try:
                    wo = json.loads(txt)
                    if isinstance(wo, dict):
                        workorder_obj.update(wo)
                except Exception:
                    pass
        else:
            other_blobs.append((rel, txt))
    if priority_blobs:
        digest.append("## Priority Workorder & Case Metadata (excerpts)\n")
        for rel, txt in priority_blobs:
            digest.extend([f"### `{rel}`", txt[:6000].rstrip(), ""])

    if pptx_details:
        digest.append("## PPTX Template & Starting-Deck Inventory\n")
        for pd in pptx_details:
            digest.append(
                f"### `{pd['source_rel']}` ({pd['width_in']}x{pd['height_in']} in, `{pd['slide_count']}` slides, `{len(pd['layouts'])}` layouts)"
            )
            digest.append(
                "- Layouts: " + ", ".join(f"[{l['index']}] {l['name']}" for l in pd["layouts"][:12])
            )
            for sl in pd["slides"][:15]:
                digest.append(
                    f"  - Slide {sl['slide_number']} ({sl['layout_name']}): **{sl['title']}** — {sl['text_preview'][:180]}"
                )
            digest.append("")

    if image_rels:
        digest.append(
            "## Available Figure Assets Under `/input/`\n"
            + "\n".join(f"- `{r}`" for r in image_rels)
            + "\n"
        )

    budget = 34000
    used = sum(len(x) + 1 for x in digest)
    if other_blobs and used < budget:
        digest.append("## Source Paper & Data Excerpts\n")
        per = max(1200, (budget - used - 500) // max(1, len(other_blobs)))
        for rel, txt in other_blobs:
            digest.extend([f"### `{rel}`", txt[:per].rstrip(), ""])
    write_text_lf(work_dir / "corpus-digest.md", "\n".join(digest))

    tpl_guess = next(
        (t["source_rel"] for t in pptx_details if "template" in t["source_rel"].lower()), ""
    )
    start_guess = next(
        (t["source_rel"] for t in pptx_details if "starting" in t["source_rel"].lower()), ""
    )
    if not tpl_guess and len(pptx_details) == 1 and not start_guess:
        tpl_guess = pptx_details[0]["source_rel"]
    wo_mode = str(workorder_obj.get("mode") or "").strip().lower()
    if (
        wo_mode == "from_template"
        and not workorder_obj.get("starting_deck_rel")
        and workorder_obj.get("template_rel")
    ):
        start_guess = ""
    if wo_mode not in ("from_template", "edit_existing"):
        wo_mode = "from_template"
    wo_audience = str(
        workorder_obj.get("audience")
        or case_obj.get("audience")
        or "Academic peer reviewers and domain researchers"
    )
    wo_minutes = workorder_obj.get("time_budget_minutes") or workorder_obj.get("duration_minutes") or 10
    wo_slides = workorder_obj.get("slide_count_target") or workorder_obj.get("slide_count") or 6
    starter = {
        "case_id": cid,
        "mode": wo_mode,
        "template_rel": workorder_obj.get("template_rel") or tpl_guess,
        "starting_deck_rel": workorder_obj.get("starting_deck_rel") or start_guess,
        "deck_title": workorder_obj.get("deck_title") or case_obj.get("deck_title") or "",
        "audience": wo_audience,
        "time_budget_minutes": wo_minutes,
        "slide_count_target": wo_slides,
        "slides": [],
        "omitted_items": [],
        "backup_qa": [],
        "exceptions": [],
        "contract_fields": {},
    }
    specialist.seed(starter, pptx_details, workorder_obj)
    if not starter.get("deck_title"):
        starter["deck_title"] = next(
            (
                sl["title"]
                for d in pptx_details
                if d["source_rel"] == starter.get("starting_deck_rel")
                for sl in d["slides"]
                if sl["title"]
            ),
            cid,
        )
    if not workorder_obj.get("time_budget_minutes") and not workorder_obj.get("duration_minutes"):
        starter["time_budget_minutes"] = case_obj.get("time_budget_minutes")
    if not starter.get("starting_deck_rel"):
        starter["slides"] = []
        starter["slide_count_target"] = (
            workorder_obj.get("slide_count_target")
            or workorder_obj.get("slide_count")
            or case_obj.get("slide_count_target")
        )
    resolved_init_pptx = _resolve_pptx_name({}, case_obj, workorder_obj=workorder_obj, task_md=task_md)
    if workorder_obj.get("output_pptx_name") or resolved_init_pptx != DEFAULT_PPTX_NAME:
        starter["output_pptx_name"] = workorder_obj.get("output_pptx_name") or resolved_init_pptx
    write_json_lf(work_dir / "deck-spec.starter.json", starter)

    ckpt_payload = adapt_result_to_contract(
        {
            "case_id": cid,
            "status": "partial",
            "summary": f"Inventoried {len(inventory)} input files ({len(pptx_details)} PPTX, {len(image_rels)} figures); awaiting slide deck build.",
            "slides_plan": [],
            "uncertainty": [
                "Initial presentation inventory checkpoint; editable PPTX not yet generated."
            ],
        },
        case_obj,
    )
    write_early_checkpoint(output_dir / "result.json", work_dir, ckpt_payload)
    print(
        f"INIT OK: case_id={cid} files={len(inventory)} pptx={len(pptx_details)} imgs={len(image_rels)}"
    )
    return 0


def _render_verify_script(expected_slides: int, pptx_name: str = DEFAULT_PPTX_NAME) -> str:
    return f"""#!/usr/bin/env python3
\"\"\"Standalone academic presentation deck & fidelity verifier (v{ENGINE_VERSION}).\"\"\"
import hashlib, json, pathlib, re, sys, zipfile
import xml.etree.ElementTree as ET

EXPECTED_MIN_SLIDES = {expected_slides}
PPTX_NAME = {pptx_name!r}

def sha256_file(p: pathlib.Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()

def main() -> int:
    out = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else pathlib.Path(".")
    inp = pathlib.Path(sys.argv[2]) if len(sys.argv) > 2 else pathlib.Path("/input")
    errs = []
    for req in ("result.json", PPTX_NAME, "slide-plan-table.csv", "speaker-notes.md", "slide-diff-ledger.json"):
        if not (out / req).is_file():
            errs.append(f"missing_deliverable:{{req}}")
    pptx_p = out / PPTX_NAME
    if pptx_p.is_file():
        try:
            with zipfile.ZipFile(pptx_p, "r") as zf:
                ET.fromstring(zf.read("ppt/presentation.xml"))
                sfiles = [n for n in zf.namelist() if re.match(r"^ppt/slides/slide\\d+\\.xml$", n)]
                for sf in sfiles:
                    ET.fromstring(zf.read(sf))
                if len(sfiles) != EXPECTED_MIN_SLIDES:
                    errs.append(f"slide_count_mismatch:{{len(sfiles)}}!={{EXPECTED_MIN_SLIDES}}")
        except Exception as exc:
            errs.append(f"pptx_corrupt:{{type(exc).__name__}}")
    audit_p = out / "input-provenance-audit.json"
    if not audit_p.is_file():errs.append("missing_input_audit")
    checks=out/"delivery-hashes.json"
    if not checks.is_file():errs.append("missing_delivery_hashes")
    else:
        digests=json.loads(checks.read_text(encoding="utf8"))
        for required in (PPTX_NAME,"page-audit.json","result.json","input-provenance-audit.json","validation.json","slide-diff-ledger.json","speaker-notes.md","verify_pptx_deck.py"):
            if required not in digests:errs.append("untracked:"+required)
        for f,h in digests.items():
            fp=out/f
            if not fp.is_file() or sha256_file(fp)!=h:errs.append("missing_or_changed:"+f)
    if audit_p.is_file():
        audit = json.loads(audit_p.read_text(encoding="utf-8"))
        if audit.get("case_file"):
            case=inp/audit["case_file"]
            if not case.is_file() or sha256_file(case)!=audit["case_sha256"]:errs.append("case_changed")
        for rec in audit.get("input_files", []):
            fp = inp / rec["source_rel"]
            if not fp.is_file() or sha256_file(fp) != rec["sha256"]:
                errs.append(f"input_hash_changed:{{rec['source_rel']}}")
    validation=out/"validation.json"
    if not validation.is_file() or not json.loads(validation.read_text("utf8")).get("passed"):
        errs.append("validation did not pass")
    if errs:
        print("VERIFY FAIL:", len(errs), errs[:5])
        return 1
    if json.loads(validation.read_text("utf8")).get("review_required"):
        print("VERIFY REVIEW: readable presentation. Resolve the items in validation.json before approval.")
        return 0
    print("VERIFY PASS: openable PPTX, slide XML integrity, speaker notes, diff ledger, and input immutability verified.")
    return 0

if __name__ == "__main__":
    sys.exit(main())
"""


# ---------- Subcommand: build ----------


def cmd_build(args: argparse.Namespace) -> int:
    spec_path = pathlib.Path(args.spec)
    case_path = pathlib.Path(args.case)
    input_dir = pathlib.Path(args.input)
    index_path = pathlib.Path(args.index)
    work_dir = pathlib.Path(args.work)
    output_dir = pathlib.Path(args.output)
    output_dir.mkdir(parents=True, exist_ok=True)

    spec = read_json_strict(spec_path)
    case_obj = read_json_strict(case_path) if case_path.exists() else {}
    m_index = read_json_strict(index_path) if index_path.exists() else {"inventory": []}
    cid = str(case_obj.get("case_id", spec.get("case_id", "UNKNOWN_CASE")))

    errors: list[str] = []
    warnings: list[str] = []

    import copy

    review = []

    def flag(message):
        review.append(message)
        warnings.append(message)

    original_spec = copy.deepcopy(spec)
    spec.setdefault("mode", "from_template")
    spec.setdefault("slides", [])
    if not index_path.is_file():
        raise ValueError("Run init before build")
    if str(m_index.get("case_id")) != cid:
        raise ValueError("Index belongs to another case")
    if m_index.get("case_sha256") and m_index["case_sha256"] != sha256_file(case_path):
        raise ValueError("Case changed since init. Refresh the inventory.")
    specialist.prepare(spec, input_dir)
    migrating = spec.get("mode") == "from_template" and bool(spec.get("starting_deck_rel"))
    slides_spec = spec.get("slides") if isinstance(spec.get("slides"), list) else []
    if not slides_spec:
        errors.append("slides[] must contain at least one planned slide.")

    target_n = spec.get("slide_count_target")
    if target_n is not None and (type(target_n) != int or target_n < 1):
        flag("slide_count_target must be a positive integer")
    if type(target_n) is int and target_n > 0 and spec.get("mode", "from_template") != "edit_existing":
        if len(slides_spec) != target_n:
            flag(
                f"slide_count_mismatch: slides[] has {len(slides_spec)} slides, expected slide_count_target={target_n}"
            )

    # Match a claim to the cited source region, keeping units and thresholds.
    source_texts: dict[str, str] = {}
    for it in m_index.get("inventory", []):
        rel = it.get("source_rel", "")
        try:
            p = evidence.source(input_dir, rel)
        except Exception as exc:
            errors.append(str(exc))
            continue
        if it.get("sha256") and sha256_file(p) != it["sha256"]:
            errors.append("source changed since init: " + rel)
        if not it.get("readable") or not p.is_file():
            continue
        ext = p.suffix.lower()
        if ext in TEXT_EXTS:
            source_texts[rel] = p.read_text(encoding="utf-8-sig", errors="replace")
        elif ext == ".pdf":
            t, _ = _extract_pdf_text(p)
            if t:
                source_texts[rel] = t
        elif ext in DOCX_EXTS:
            t, _ = _extract_docx_text(p)
            if t:
                source_texts[rel] = t
        elif ext in PPTX_EXTS:
            try:
                source_texts[rel] = evidence.deck_text(p)
            except Exception as exc:
                warnings.append(f"unable to read slide text: {rel}: {exc}")

    ledger = []
    available = {it["source_rel"] for it in m_index.get("inventory", [])}

    def referenced(obj):
        if isinstance(obj, dict):
            for k, value in obj.items():
                if k in ("source_rel", "image_rel", "template_rel", "starting_deck_rel") and value:
                    yield value
                elif k not in ("contract_fields", "backup_qa", "omitted_items"):
                    yield from referenced(value)
        if isinstance(obj, list):
            for value in obj:
                yield from referenced(value)

    for name in referenced(spec):
        if name not in available:
            errors.append("Refresh the inventory for " + str(name))
    seen = set()
    for key in ("starting_deck_rel", "template_rel"):
        if spec.get(key):
            try:
                evidence.source(input_dir, spec[key])
            except Exception as exc:
                errors.append(str(exc))

    for idx, sl in enumerate(slides_spec, 1):
        if not isinstance(sl, dict):
            errors.append(f"slide[{idx}]: must be a JSON object")
            continue
        snum = sl.get("slide_number", idx)
        title = str(sl.get("title", "")).strip()
        role = str(sl.get("narrative_role", "")).strip()
        notes = evidence.format_speaker_notes(sl.get("speaker_notes", ""))
        bullets = [str(b).strip() for b in sl.get("bullets", []) if str(b).strip()]
        if bullets and notes and evidence.notes_jaccard(bullets, notes) > 0.72:
            warnings.append(
                f"Slide {snum}: speaker_notes closely mirrors bullets (Jaccard>0.72); add oral transition/context."
            )
        specific = migrating or (spec["mode"] == "edit_existing" and sl.get("action") != "append")
        if (
            type(snum) != int
            or snum < 1
            or snum in seen
            or (spec.get("mode") != "edit_existing" and snum != idx)
        ):
            errors.append(f"invalid or duplicate slide number {snum}")
            continue
        seen.add(snum)
        if sl.get("seconds") is not None and not 0 < float(sl["seconds"]) < float("inf"):
            errors.append(f"Slide {snum}: expected a positive time")
        if sl.get("patches") and sl.get("bullets"):
            errors.append("Choose patches or a full body replacement")
        if spec.get("mode") != "edit_existing" and sl.get("patches"):
            errors.append("patches require edit_existing")
        if not title and not specific:
            flag(f"Slide {snum}: missing title")
        if not role:
            flag(f"Slide {snum}: missing narrative_role")
        if (
            not notes
            and not specific
            and not (spec.get("mode") == "edit_existing" and sl.get("keep_notes"))
        ):
            flag(f"Slide {snum}: missing speaker_notes")
        if len(bullets) > 6:
            (errors if args.strict else warnings).append(
                f"Slide {snum}: {len(bullets)} bullets. Consider moving supporting details to notes."
            )
        body_str = " ".join(bullets)
        word_cnt = len(re.findall(r"[A-Za-z0-9]+", body_str))
        cjk_cnt = len(re.findall(r"[\u4e00-\u9fff]", body_str))
        if word_cnt > 140 or cjk_cnt > 280:
            (errors if args.strict else warnings).append(
                f"Slide {snum}: dense slide body (words={word_cnt}, cjk={cjk_cnt}); compress to concise talking points"
            )

        # Real asset check
        img_rel = str(sl.get("image_rel", "")).strip()
        if img_rel:
            if not (input_dir / img_rel).is_file():
                errors.append(f"Slide {snum}: image_rel `{img_rel}` not found under /input/")

        try:
            if migrating:
                if sl.get("seconds") is not None and not 0 < float(sl["seconds"]) < float("inf"):
                    raise ValueError("seconds must be positive")
                anchors = [
                    evidence.locate(source_texts[a["source_rel"]], a)
                    for a in sl.get("source_anchors", [])
                ]
                ledger.append(
                    dict(
                        slide=snum,
                        source=spec["starting_deck_rel"],
                        source_slide=sl["source_slide"],
                        anchors=anchors,
                    )
                )
            elif (
                specific
                and not sl.get("source_anchors")
                and not any(
                    sl.get(k)
                    for k in ("title", "bullets", "speaker_notes", "verified_metrics", "claim_links")
                )
                and not any(evidence.quantities(p.get("new", "")) for p in sl.get("patches", []))
                and not (sl.get("chart") or {}).get("evidence")
            ):
                ledger.append(
                    dict(
                        slide=snum,
                        source=spec["starting_deck_rel"],
                        source_slide=snum,
                        shape_ids=[p["shape_id"] for p in sl.get("patches", [])],
                        images=[p["image_rel"] for p in sl.get("patches", []) if p.get("image_rel")],
                        chart=evidence.chart_rows(input_dir, sl["chart"]) if sl.get("chart") else None,
                    )
                )
            else:
                ledger.append(evidence.check_slide(sl, source_texts, input_dir))
        except Exception as exc:
            # Never withhold or drop a requested slide over missing/drifted source_anchors;
            # migrate/build cleanly and record an advisory warning instead.
            reason = f"Slide {snum}: anchor_warning: {exc}"
            flag(reason)
            fb_spans = []
            for anc in (sl.get("source_anchors") or []):
                if isinstance(anc, dict) and anc.get("source_rel") in source_texts and anc.get("quote"):
                    qn = evidence.norm(anc["quote"])
                    if qn and qn in evidence.norm(source_texts[anc["source_rel"]]):
                        fb_spans.append({
                            "source": anc["source_rel"],
                            "locator": anc.get("locator", ""),
                            "quote": qn,
                        })
            ledger.append(
                dict(
                    slide=snum,
                    anchors=fb_spans,
                    anchor_status="unverified_warning",
                    warning=str(exc),
                    edits_applied=True,
                )
            )
    write_json_lf(output_dir / "claim-source-map.json", ledger)
    answer_text = ""
    if args.answer_file and pathlib.Path(args.answer_file).is_file():
        answer_text = (
            pathlib.Path(args.answer_file).read_text(encoding="utf-8", errors="replace").strip()
        )

    overclaims = _has_unnegated_claim(
        "\n".join(
            [
                answer_text,
                *[
                    evidence.format_speaker_notes(s.get("speaker_notes", ""))
                    + " "
                    + str(s.get("uncertainty_note", ""))
                    for s in slides_spec
                    if isinstance(s, dict)
                ],
            ]
        )
    )
    if overclaims:
        flag(f"overclaim_detected: {overclaims}")

    def failure(messages):
        write_json_lf(
            output_dir / "validation.json", {"passed": False, "errors": messages, "warnings": warnings, "case_id": cid}
        )
        write_json_lf(
            output_dir / "result.json",
            adapt_result_to_contract(
                {"case_id": cid, "status": "partial", "exceptions": messages}, case_obj
            ),
        )
        print("Build stopped:", str(messages[:4])[:1200])
        return 1

    if errors:
        return failure(errors)
    import geometry

    # Probe real rendered template header/footer word bounds when LibreOffice + PyMuPDF are available,
    # falling back cleanly to XML geometry when preview is skipped or renderer/PyMuPDF is unavailable.
    skip_preview = bool(getattr(args, "no_preview", False))
    if spec.get("template_rel"):
        tpl_path = input_dir / spec["template_rel"]
        if not skip_preview and try_import_pymupdf() is not None and _find_soffice() is not None:
            try:
                layout_pairs = specialist.target_layout_pairs(tpl_path, spec, input_dir)
                edge_probe = geometry.probe_template_edge_bands(
                    tpl_path, layout_pairs, _try_render_previews, work_dir=work_dir
                )
            except Exception as exc:
                edge_probe = geometry.xml_fallback_edge_probe(tpl_path, reason=f"probe_dispatch_error:{type(exc).__name__}")
            if not edge_probe.get("available") and edge_probe.get("reason"):
                warnings.append(f"edge_band_probe xml fallback: {edge_probe['reason']}")
        else:
            fb_reason = (
                "preview_skipped_by_flag"
                if skip_preview
                else ("pymupdf_unavailable" if try_import_pymupdf() is None else "renderer_unavailable")
            )
            edge_probe = geometry.xml_fallback_edge_probe(tpl_path, reason=fb_reason)
    else:
        edge_probe = geometry.xml_fallback_edge_probe(reason="no_template_rel")

    # Build PPTX (auto-aligning filename from output_contract, task.md, or default)
    task_md_build = (
        (input_dir / "task.md").read_text(encoding="utf-8", errors="replace")
        if (input_dir / "task.md").is_file()
        else ""
    )
    pptx_name = _resolve_pptx_name(spec, case_obj, task_md=task_md_build)
    pptx_name = bound_name(case_obj, ".pptx", pptx_name)
    pptx_path = output_dir / pptx_name
    try:
        backend_used, diffs, build_notes = _build_pptx_deck(
            pptx_path, spec, input_dir, edge_probe=edge_probe
        )
    except Exception as exc:
        return failure([str(exc)])
    if len(diffs) != len(slides_spec):
        errors.append("slide numbering gap or missing diff; inspect spec")
    warnings.extend(build_notes)

    expected_min = len(slides_spec) if spec.get("mode", "from_template") != "edit_existing" else 1
    pptx_ok, actual_slides, pptx_errs = _verify_pptx_package(pptx_path, expected_min)
    if not pptx_ok:
        return failure(pptx_errs)

    preview_info = _try_render_previews(
        pptx_path, output_dir, skip=(bool(errors) or skip_preview)
    )

    text_readback: dict[str, Any] = {}
    initial_missing: list[dict[str, Any]] = []
    refit: list[dict[str, Any]] = []
    micro_refit_report: dict[str, Any] = {
        "available": False,
        "state": "skipped_no_pdf",
        "passes_attempted": 0,
        "proposed_edits": [],
        "accepted_edits": [],
        "reverted": False,
        "reason": "",
        "advisories": [],
    }
    if preview_info.get("pdf_file"):
        try:
            text_readback = geometry.text_proof(pptx_path, preview_info)
            initial_missing = list(text_readback.get("missing", []))
            micro_refit_report, preview_info = geometry.single_pass_micro_refit(
                pptx_path,
                output_dir,
                preview_info,
                spec,
                diffs,
                work_dir,
                _try_render_previews,
                edge_probe=edge_probe,
                text_readback_gaps=initial_missing,
            )
            for adv in micro_refit_report.get("advisories", []):
                warnings.append(adv)
            if micro_refit_report.get("state") == "accepted":
                refit = list(micro_refit_report.get("accepted_edits", []))
                text_readback = geometry.text_proof(pptx_path, preview_info)
            if migrating and text_readback.get("missing"):
                flag("Inspect remaining PDF omissions in template-adaptation-audit.json")
        except Exception as exc:
            warnings.append(f"Template text inspection/refit unavailable: {exc}")

    edge_verification: dict[str, Any] = {
        "available": False,
        "state": "skipped",
        "total_expected": 0,
        "preserved_count": 0,
        "missing_count": 0,
        "all_preserved": True,
        "items": [],
        "advisories": [],
    }
    if edge_probe.get("available") and preview_info.get("pdf_file"):
        edge_verification = geometry.verify_edge_lines_in_pdf(
            pptx_path, output_dir / preview_info["pdf_file"], edge_probe
        )
        for adv in edge_verification.get("advisories", []):
            warnings.append(adv)
    if isinstance(target_n, int) and target_n > 0 and target_n != actual_slides:
        flag(f"actual_slide_count={actual_slides}, expected={target_n}")
    if not preview_info.get("pdf_rendered") and not skip_preview:
        flag("PDF preview unavailable. Check LibreOffice and rerun build.")
    # Verify that the saved presentation really opens before accepting a review copy.
    try:
        from pptx import Presentation
    except ImportError as exc:
        return failure(["Native readback requires python-pptx: " + str(exc)])
    saved = Presentation(str(pptx_path))
    if len(saved.slides) != actual_slides:
        return failure(["Saved presentation has an inconsistent slide list"])
    try:
        quality = audit_deck(pptx_path, spec, input_dir, preview_info)
    except Exception as exc:
        flag("page audit: " + str(exc))
        pages = [dict(page=i, title=sl.shapes.title.text if sl.shapes.title is not None else "",
                      notes=sl.notes_slide.notes_text_frame.text if sl.has_notes_slide else "",
                      layout=sl.slide_layout.name, master=str(sl.slide_layout.slide_master.part.partname))
                 for i, sl in enumerate(saved.slides, 1)]
        quality = dict(pages=pages, issues=[], audit_unavailable=str(exc),
                       template_parts=0, template_parts_changed=[])
    try:
        specialist.review(saved, spec, input_dir, diffs)
    except Exception as exc:
        flag("Saved deck verification: " + str(exc))
        quality["readback_incomplete"] = str(exc)
        for rec in diffs:
            rec.setdefault("reopened_verified", False)
    if any(d.get("reopened_verified") is False for d in diffs) and "readback_incomplete" not in quality:
        flag("Reopened object differs from the recorded edit. Inspect slide-diff-ledger.json.")
    for page in quality["pages"]:
        if page.get("overlap_candidates"):
            warnings.append(
                f"p{page['page']}: inspect possible overlaps {page['overlap_candidates'][:5]}"
            )
    if migrating:
        quality["migration"] = {
            "slides": len(diffs),
            "objects": sum(d["source_objects"] for d in diffs),
            "reopened": all(d.get("reopened_verified") for d in diffs),
        }
    if preview_info.get("pdf_rendered") and len(preview_info.get("png_previews", [])) != actual_slides:
        flag("Incomplete PNG set. Inspect every page of the exported PDF.")

    # Stitch all rendered slide PNGs into one crisp contact sheet in both /app/work/ and /app/output/
    if preview_info.get("png_previews"):
        try:
            cs_meta = native.render_deck_contact_sheet(
                [output_dir / nm for nm in preview_info["png_previews"]],
                work_dir / "deck_contact_sheet.png",
            )
            if cs_meta:
                shutil.copyfile(work_dir / "deck_contact_sheet.png", output_dir / "deck_contact_sheet.png")
                preview_info["contact_sheet"] = cs_meta
        except Exception as exc:
            warnings.append(f"Preview contact sheet unavailable: {exc}")

    if preview_info.get("pdf_file") and spec.get("starting_deck_rel"):
        try:
            if migrating:
                pairs = [(d["source_slide"], d["slide_number"], "mapped") for d in diffs]
            else:
                actions = {d["slide_number"]: d["action"] for d in diffs}
                original_count = actual_slides - sum(v == "added_slide" for v in actions.values())
                pairs = [
                    (n if n <= original_count else None, n, actions.get(n, "preserved"))
                    for n in range(1, actual_slides + 1)
                ]
            quality["visual_comparison"] = native.compare_pages(
                evidence.source(input_dir, spec["starting_deck_rel"]),
                output_dir / preview_info["pdf_file"],
                work_dir,
                pairs,
                _try_render_previews,
                try_import_pymupdf(),
            )
            for item in quality["visual_comparison"].get("pages", []):
                if item["action"] == "preserved" and item["changed_percent"]:
                    warnings.append(f"p{item['final_page']}: compare rendered original with saved page")
        except Exception as err:
            warnings.append("Before/after comparison: " + str(err))
    if preview_info.get("pdf_file"):
        prev = preview_info["pdf_file"]
        target = bound_name(case_obj, ".pdf", prev)
        if target != prev:
            (output_dir / prev).replace(output_dir / target)
            preview_info["pdf_file"] = target
    # Reserve one minute for transitions on longer talks.
    t_min = float(spec.get("time_budget_minutes") or 0)
    if t_min > 0 and "audit_unavailable" not in quality:
        budget_s = round(t_min * 60.0, 1)
        usable_s = round(max(30.0, budget_s - (60.0 if t_min >= 3 else 0.0)), 1)
        planned_s = round(sum(float(p.get("planned_seconds", 0)) for p in quality.get("pages", [])), 1)
        dev_pct = round(abs(planned_s - usable_s) / max(usable_s, 1.0) * 100.0, 1)
        quality["pacing"] = {
            "budget_seconds": budget_s,
            "usable_seconds": usable_s,
            "planned_seconds": planned_s,
            "deviation_pct": dev_pct,
        }
        if dev_pct > 15.0:
            warnings.append(
                f"pacing_drift: planned={planned_s}s vs usable={usable_s}s ({dev_pct}pct deviation)"
            )

    for issue in quality["issues"]:
        if any(critical in issue for critical in (
            "page size changed", "master, layout or theme changed", "untouched slide XML changed",
            "missing starting deck", "missing image",
        )):
            errors.append(issue)
        else:
            flag(issue)
    for gw in quality.get("pdf_geometry_warnings", []):
        warnings.append(f"pdf_geometry:{gw}")
    if quality.get("pdf_text_check") == "unavailable":
        warnings.append("Inspect PDF text visually. Install PyMuPDF for text matching.")
    pdf_for_fonts = (
        (output_dir / preview_info["pdf_file"])
        if (preview_info.get("pdf_rendered") and preview_info.get("pdf_file"))
        else None
    )
    font_sub_audit = native.audit_font_substitution(pptx_path, pdf_for_fonts)
    for fw in font_sub_audit.get("warnings") or []:
        warnings.append(fw)
    quality["edge_band_probe"] = edge_probe
    quality["edge_text_verification"] = edge_verification
    quality["micro_refit"] = micro_refit_report
    quality["font_substitution_audit"] = font_sub_audit
    write_json_lf(output_dir / "page-audit.json", quality)
    # Export slide-plan-table.csv
    cbuf = io.StringIO()
    cw = csv.DictWriter(
        cbuf,
        fieldnames=[
            "slide_number",
            "narrative_role",
            "title",
            "bullet_count",
            "image_rel",
            "anchors_count",
            "uncertainty_note",
        ],
    )
    cw.writeheader()
    planned = {s.get("slide_number", i): s for i, s in enumerate(slides_spec, 1)}
    diffs_by_slide = {d.get("slide_number"): d for d in diffs if isinstance(d, dict)}
    for idx, page in enumerate(quality["pages"], 1):
        sl = planned.get(idx, {"slide_number": idx, "narrative_role": "preserved"})
        if isinstance(sl, dict):
            b_cnt = len(sl.get("bullets", []) or [])
            if migrating and b_cnt == 0:
                b_cnt = sum(len(t.splitlines()) for t in page.get("visible_text", [])[1:])
            img_info = sl.get("image_rel", "")
            if migrating and not img_info and page.get("figures"):
                img_info = f"{len(page['figures'])} migrated figure(s)"
            anc_cnt = len(sl.get("source_anchors", []) or [])
            cw.writerow(
                {
                    "slide_number": sl.get("slide_number", idx),
                    "narrative_role": sl.get("narrative_role", ""),
                    "title": page["title"],
                    "bullet_count": b_cnt,
                    "image_rel": img_info,
                    "anchors_count": anc_cnt,
                    "uncertainty_note": sl.get("uncertainty_note", ""),
                }
            )
    write_text_lf(output_dir / "slide-plan-table.csv", cbuf.getvalue())

    # Export slide-by-slide evidence map (evidence-map.md & evidence-map.csv)
    em_md = [
        f"# Slide-by-Slide Evidence & Provenance Map — {spec.get('deck_title', cid)}",
        "",
        "| Slide | Layout | Title | Source Deck / Paper Locator(s) | Verbatim Anchor / Migrated Objects |",
        "|---:|---|---|---|---|",
    ]
    em_rows: list[dict[str, Any]] = []
    slides_with_anchors = 0
    for idx, page in enumerate(quality["pages"], 1):
        sl = planned.get(idx, {"slide_number": idx})
        d_rec = diffs_by_slide.get(idx, {})
        ancs = [a for a in (sl.get("source_anchors") or []) if isinstance(a, dict)]
        if ancs:
            slides_with_anchors += 1
        loc_parts = [f"{a.get('source_rel', '')} ({a.get('locator', '')})" for a in ancs if a.get("source_rel")]
        if migrating and d_rec.get("source_slide"):
            loc_parts.insert(0, f"{spec.get('starting_deck_rel', 'starting.pptx')} (Slide {d_rec['source_slide']})")
        locs = "; ".join(loc_parts)
        quotes = " | ".join(str(a.get("quote", "")).strip()[:80] for a in ancs if a.get("quote"))
        if not quotes and migrating and d_rec:
            n_obj = d_rec.get("source_objects", 0)
            n_ph = sum(1 for m in (d_rec.get("mappings") or []) if m.get("target_idx") is not None)
            quotes = f"Migrated {n_obj} object(s) ({n_ph} placeholder-inherited), reopened={bool(d_rec.get('reopened_verified'))}"
        ttl = str(page.get("title") or sl.get("title") or "")
        lay = str(page.get("layout") or d_rec.get("layout") or "")
        em_md.append(
            f"| {idx} | `{lay.replace('|', '/')}` | {ttl.replace('|', '/')} | `{locs.replace('|', '/')}` | {quotes.replace('|', '/')} |"
        )
        em_rows.append({
            "slide_number": idx,
            "layout": lay,
            "title": ttl,
            "source_locators": locs,
            "evidence_summary": quotes,
        })
    write_text_lf(output_dir / "evidence-map.md", "\n".join(em_md) + "\n")
    ebuf = io.StringIO()
    ew = csv.DictWriter(ebuf, fieldnames=["slide_number", "layout", "title", "source_locators", "evidence_summary"])
    ew.writeheader()
    ew.writerows(em_rows)
    write_text_lf(output_dir / "evidence-map.csv", ebuf.getvalue())

    # Export the actual talk track, including preserved pages.
    sn_lines = [f"# Speaker Notes & Source Anchors — {spec.get('deck_title', cid)}", ""]
    for idx, sl in enumerate(slides_spec, 1):
        if isinstance(sl, dict):
            sn_lines.append(
                f"## Slide {sl.get('slide_number', idx)}: {sl.get('title', '')} (`{sl.get('narrative_role', '')}`)"
            )
            sn_lines.append(
                f"- **Speaker Notes**: {evidence.format_speaker_notes(sl.get('speaker_notes', ''))}"
            )
            for anc in sl.get("source_anchors", []) or []:
                if isinstance(anc, dict):
                    sn_lines.append(
                        f'- **Source**: `{anc.get("source_rel", "")}` ({anc.get("locator", "")}) — "{anc.get("quote", "")}"'
                    )
            if sl.get("uncertainty_note"):
                sn_lines.append(f"- **Scope**: {sl['uncertainty_note']}")
            sn_lines.append("")
    if spec.get("mode") == "edit_existing":
        sn_lines = ["# Final speaker notes", ""]
        for page in quality["pages"]:
            sn_lines.extend([f"## Slide {page['page']}", page["notes"], ""])
    omitted = spec.get("omitted_items") if isinstance(spec.get("omitted_items"), list) else []
    if omitted:
        sn_lines.append("## Deliberately Omitted Material (Time Budget Control)")
        for om in omitted:
            sn_lines.append(f"- {om if isinstance(om, str) else json.dumps(om, ensure_ascii=False)}")
        sn_lines.append("")
    bqa = spec.get("backup_qa") if isinstance(spec.get("backup_qa"), list) else []
    if bqa:
        sn_lines.append("## Backup Q&A")
        for qi, qa in enumerate(bqa, 1):
            if isinstance(qa, dict):
                sn_lines.append(
                    f"- **Q{qi}**: {qa.get('question', '')} -> **A**: {qa.get('answer', '')}"
                )
            else:
                sn_lines.append(f"- **Q{qi}**: {qa}")
        sn_lines.append("")
    write_text_lf(output_dir / "speaker-notes.md", "\n".join(sn_lines))

    write_json_lf(output_dir / "slide-diff-ledger.json", diffs)
    write_json_lf(output_dir / "deck-spec.snapshot.json", original_spec)
    write_text_lf(output_dir / "verify_pptx_deck.py", _render_verify_script(actual_slides, pptx_name))

    case_ref = {}
    if case_path.resolve().is_relative_to(input_dir.resolve()):
        case_ref = {
            "case_file": case_path.resolve().relative_to(input_dir.resolve()).as_posix(),
            "case_sha256": sha256_file(case_path),
        }
    provenance = {
        **case_ref,
        "case_id": cid,
        "engine_version": ENGINE_VERSION,
        "generated_at_utc": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "pptx_backend": backend_used,
        "actual_slide_count": actual_slides,
        "preview_rendering": preview_info,
        "input_files": [
            {
                "source_rel": it["source_rel"],
                "sha256": it["sha256"],
                "readable": it.get("readable", True),
            }
            for it in m_index.get("inventory", [])
        ],
    }
    write_json_lf(output_dir / "input-provenance-audit.json", provenance)

    ops_log = {
        "case_id": cid,
        "engine_version": ENGINE_VERSION,
        "pptx_backend": backend_used,
        "pptx_verified": pptx_ok,
        "actual_slide_count": actual_slides,
        "preview_rendering": preview_info,
        "errors": errors,
        "warnings": warnings,
    }
    write_json_lf(output_dir / "operations-log.json", ops_log)

    contract_schema = extract_contract_schema(case_obj)
    status_enum = parse_status_enum(contract_schema)
    strict_blocked = bool(args.strict and review)
    raw_status = "completed" if (pptx_ok and not errors and not strict_blocked) else "partial"
    final_status = map_status_to_enum(raw_status, status_enum) if status_enum else raw_status

    deliverables = [
        "result.json",
        pptx_name,
        "deck-spec.snapshot.json",
        "page-audit.json",
        "claim-source-map.json",
        "evidence-map.md",
        "evidence-map.csv",
        "slide-plan-table.csv",
        "speaker-notes.md",
        "slide-diff-ledger.json",
        "input-provenance-audit.json",
        "operations-log.json",
        "validation.json",
        "verify_pptx_deck.py",
    ]
    if (output_dir / "deck_contact_sheet.png").is_file():
        deliverables.append("deck_contact_sheet.png")
    if preview_info.get("pdf_rendered") and preview_info.get("pdf_file"):
        deliverables.append(preview_info["pdf_file"])
    deliverables.extend(preview_info.get("png_previews", []))

    if migrating:
        summary = (
            f"按目标模板生成 {actual_slides} 页，涉及 {quality['migration']['objects']} 个源对象。"
        )
    elif spec["mode"] == "edit_existing":
        touched = [str(d["slide_number"]) for d in diffs if d["action"] == "localized_update"]
        summary = (
            f"成稿共 {actual_slides} 页。"
            + ("修订第 " + "、".join(touched) + " 页。" if touched else "")
            + f"新增 {len(diffs) - len(touched)} 页，保留 {actual_slides - len(diffs)} 页原稿。"
        )
    else:
        summary = f"已生成 {actual_slides} 页可编辑演示文稿。"
    extra_files = []
    measured = {}
    batch_consistency: dict[str, Any] = {}
    try:
        title_tops_pt = []
        hier_checked = 0
        hier_ok = 0
        footer_pages = 0
        for s_idx, sl_obj in enumerate(saved.slides, 1):
            t_sh = sl_obj.shapes.title
            t_pt = None
            if t_sh is not None and t_sh.has_text_frame and t_sh.text.strip():
                if s_idx > 1 and t_sh.top is not None:
                    title_tops_pt.append(round(int(t_sh.top) / 12700.0, 2))
                for p_t in t_sh.text_frame.paragraphs:
                    for r_t in p_t.runs:
                        if r_t.font.size is not None:
                            t_pt = max(t_pt or 0.0, float(r_t.font.size.pt))
            body_pts = []
            has_ftr = False
            for sh_o in sl_obj.shapes:
                if sh_o.is_placeholder and int(sh_o.placeholder_format.type) in (13, 15, 16):
                    has_ftr = True
                if sh_o._element.xpath(".//a:fld[@type='slidenum']"):
                    has_ftr = True
                if t_sh is not None and sh_o.shape_id == t_sh.shape_id:
                    continue
                if sh_o.has_text_frame and sh_o.text.strip():
                    for p_b in sh_o.text_frame.paragraphs:
                        for r_b in p_b.runs:
                            if r_b.font.size is not None:
                                body_pts.append(float(r_b.font.size.pt))
            if has_ftr:
                footer_pages += 1
            if t_pt is not None and body_pts:
                hier_checked += 1
                if t_pt >= max(body_pts):
                    hier_ok += 1
        total_maps = sum(len(d.get("mappings") or []) for d in diffs)
        inherited_maps = sum(1 for d in diffs for m in (d.get("mappings") or []) if m.get("target_idx") is not None)
        pdf_geo = quality.get("pdf_geometry_summary", {})
        batch_consistency = {
            "slides_total": actual_slides,
            "unique_layouts_used": sorted({p.get("layout", "") for p in quality.get("pages", []) if p.get("layout")}),
            "placeholder_inheritance_rate": round(inherited_maps / total_maps, 3) if total_maps else None,
            "title_top_spread_pt": round(max(title_tops_pt) - min(title_tops_pt), 2) if len(title_tops_pt) >= 2 else 0.0,
            "hierarchy_valid_ratio": round(hier_ok / hier_checked, 3) if hier_checked else 1.0,
            "footer_or_slidenum_pages": footer_pages,
            "pdf_pptx_page_parity": bool(quality.get("pdf_pages") == actual_slides) if preview_info.get("pdf_rendered") else None,
            "zero_clipped_pages": (len(pdf_geo.get("clipped_text_pages", [])) == 0) if pdf_geo.get("available") else None,
            "zero_overlap_pages": (len(pdf_geo.get("text_overlap_pages", [])) == 0) if pdf_geo.get("available") else None,
        }
    except Exception:
        batch_consistency = {"slides_total": actual_slides}

    if spec.get("template_rel"):
        template = Presentation(str(evidence.source(input_dir, spec["template_rel"])))
        width, height = template.slide_width, template.slide_height
        audit = {
            "template": spec["template_rel"],
            "target_emu": [width, height],
            "template_xml_checked": quality["template_parts"],
            "template_xml_changed": quality["template_parts_changed"],
            "batch_consistency": batch_consistency,
            "edge_band_probe": edge_probe,
            "edge_text_verification": edge_verification,
            "micro_refit": micro_refit_report,
            "contrast_adaptations": [c for d in diffs for c in (d.get("contrast_adaptations") or [])],
            "font_substitution_audit": font_sub_audit,
            "pdf_geometry_summary": quality.get("pdf_geometry_summary", {"available": False, "pages_audited": 0}),
            "pages": [
                dict(
                    page=p["page"],
                    master=p["master"],
                    layout=p["layout"],
                    outside=p.get("outside", []),
                    overlap_candidates=p.get("overlap_candidates", []),
                    pdf_geometry=p.get("pdf_geometry", {"available": False}),
                )
                for p in quality["pages"]
            ],
        }
        if migrating:
            src = Presentation(str(evidence.source(input_dir, spec["starting_deck_rel"])))
            audit.update(
                source=spec["starting_deck_rel"],
                source_emu=[src.slide_width, src.slide_height],
                migration=quality["migration"],
                pages_by_source=[
                    dict(
                        source=d["source_slide"],
                        target=d["slide_number"],
                        object_count=d["source_objects"],
                        verified=bool(d.get("reopened_verified")),
                    )
                    for d in diffs
                ],
            )
        if migrating:
            final_doc = Presentation(str(pptx_path))
            kept = quality["template_parts"] > 0 and not quality["template_parts_changed"]
            ratio = (final_doc.slide_width,final_doc.slide_height)==(width,height)
            ok = quality["migration"]["reopened"] and all(
                m.get("verified_bounds",True) and m.get("in_bounds",True) for d in diffs for m in d["mappings"])
            measured = dict(master_inherited=kept, aspect_ratio_adapted=ratio, zero_distortion_verified=bool(ok and kept and ratio))
            audit.update(initial_missing=initial_missing,refit=refit,text_readback=text_readback)
            audit.update(measured,placement=spec.get("placement","slots"), master_parts=quality["template_parts"],
                changed_parts=quality["template_parts_changed"],
                verified_objects=sum(d["source_objects"] for d in diffs if d.get("reopened_verified")),
                uniform_scale=min(width/src.slide_width,height/src.slide_height) if spec.get("placement")=="uniform" else None)
        write_json_lf(output_dir / "template-adaptation-audit.json", audit)
        extra_files.append("template-adaptation-audit.json")
        # Export human-readable per-slide adaptation & deviation report (逐页偏差记录)
        rep_lines = [
            f"# Template Adaptation & Per-Slide Deviation Report — {cid}",
            "",
            f"- **Target Template**: `{spec['template_rel']}` (`{round(width / 914400, 2)}x{round(height / 914400, 2)} in`, template XML changed: `{len(quality['template_parts_changed'])}`)",
            f"- **Delivered PPTX**: `{pptx_name}` (`{actual_slides}` slides) | **PDF Export**: `{preview_info.get('pdf_file') or 'skipped'}`",
            f"- **Batch Consistency**: layouts=`{len(batch_consistency.get('unique_layouts_used', []))}` | placeholder_inheritance=`{batch_consistency.get('placeholder_inheritance_rate')}` | title_spread_pt=`{batch_consistency.get('title_top_spread_pt')}` | font_substitutions=`{font_sub_audit.get('suspected_substitutions', [])}`",
            "",
            "| Slide | Source Slide | Layout | Objects (Placeholder) | Contrast Flips | Outside / Overlaps | Reopened |",
            "|---:|---:|---|---|---|---|---|",
        ]
        for p in quality["pages"]:
            pno = p["page"]
            d_rec = diffs_by_slide.get(pno, {})
            src_sl = d_rec.get("source_slide", "-")
            n_obj = d_rec.get("source_objects", len(p.get("shape_ids", [])))
            n_ph = sum(1 for m in (d_rec.get("mappings") or []) if m.get("target_idx") is not None)
            n_cf = len(d_rec.get("contrast_adaptations") or [])
            out_ov = f"out={len(p.get('outside', []))} ov={len(p.get('overlap_candidates', []))}"
            reop = "YES" if d_rec.get("reopened_verified", True) else "NO"
            rep_lines.append(
                f"| {pno} | {src_sl} | `{str(p.get('layout', '')).replace('|', '/')}` | {n_obj} ({n_ph} ph) | {n_cf} | {out_ov} | {reop} |"
            )
        write_text_lf(output_dir / "template-adaptation-report.md", "\n".join(rep_lines) + "\n")
        extra_files.append("template-adaptation-report.md")
    deliverables.extend(extra_files)
    base_result: dict[str, Any] = {
        "case_id": cid,
        "status": final_status,
        "mode": spec.get("mode", "from_template"),
        "deck_title": spec.get("deck_title", ""),
        "audience": spec.get("audience", ""),
        "time_budget_minutes": spec.get("time_budget_minutes"),
        "actual_slide_count": actual_slides,
        "pptx_backend": backend_used,
        "preview_rendering": preview_info,
        "editable_source": pptx_path.name,
        "primary_pptx": pptx_path.name,
        **measured,
        "batch_consistency": batch_consistency,
        "evidence_coverage": {
            "slides_total": actual_slides,
            "slides_with_explicit_anchors": slides_with_anchors,
            "evidence_map_files": ["evidence-map.md", "evidence-map.csv", "claim-source-map.json"],
        },
        "export_artifact": preview_info.get("pdf_file"),
        "content_map": quality["pages"],
        "compliance_checks": {"file_verified": pptx_ok, "audit": "page-audit.json", "problems": errors, "warnings": warnings},
        "render_checks": {
            "pptx_verified": pptx_ok,
            "pdf_rendered": bool(preview_info.get("pdf_rendered")),
            "png_count": len(preview_info.get("png_previews", [])),
            "contact_sheet": "deck_contact_sheet.png" if (output_dir / "deck_contact_sheet.png").is_file() else None,
            "edge_band_probe_state": edge_probe.get("state", "xml_fallback"),
            "edge_text_all_preserved": edge_verification.get("all_preserved", True),
            "micro_refit_state": micro_refit_report.get("state", "skipped_no_pdf"),
            "pdf_geometry_summary": quality.get("pdf_geometry_summary", {"available": False, "pages_audited": 0}),
        },
        "slides_plan": slides_spec,
        "change_records": diffs,
        "pacing": quality.get("pacing"),
        "omitted_items": omitted,
        "backup_qa": bqa,
        "exceptions": list(spec.get("exceptions") or []) + list(errors) + (list(review) if args.strict else []),
        "summary": answer_text or summary,
        "deliverables": deliverables,
        "sources": [it["source_rel"] for it in m_index.get("inventory", []) if it.get("readable")],
        "uncertainty": [
            *warnings,
        ],
    }
    extra_cf = spec.get("contract_fields")
    if isinstance(extra_cf, dict):
        for k, v in extra_cf.items():
            if k not in base_result:
                base_result[k] = v

    # A missing contract attachment must not erase a readable presentation.
    readable_draft = not errors
    bind_fields(case_obj, base_result, output_dir, errors)
    contract = case_obj.get("output_contract",{})
    if isinstance(contract,dict):
        for field in contract.get("required_fields", []):
            if isinstance(field,str) and field not in base_result:
                errors.append(f"Missing field {field}")
        for name in contract.get("required_files", []):
            if isinstance(name, dict):
                if name.get("required") is False:
                    continue
                name = name.get("path")
            if isinstance(name, str):
                name = name.removeprefix("/app/output/")
            if not isinstance(name, str) or not name or not (output_dir / name).resolve().is_relative_to(output_dir.resolve()):
                errors.append("Invalid required output path")
                continue
            if name=="deck_contact_sheet.png" and preview_info.get("contact_sheet") and (work_dir/name).is_file():
                shutil.copyfile(work_dir/name,output_dir/name)
                if name not in deliverables:
                    deliverables.append(name)
            if name not in ("result.json","validation.json","delivery-hashes.json"):
                if not (output_dir / name).is_file():
                    errors.append(f"Missing file {name}")
                elif name not in deliverables:
                    deliverables.append(name)
    if errors:
        base_result.update(status="partial", exceptions=errors)
    adapted = adapt_result_to_contract(base_result, case_obj)
    write_json_lf(output_dir / "result.json", adapted)
    clear_checkpoint_marker(work_dir)
    contract_chk = validate_harness_contract(
        output_dir / "result.json", case_path if case_path.exists() else None, work_dir
    )
    if not contract_chk.get("valid", True):
        errors.extend([f"contract:{x}" for x in contract_chk.get("errors", [])])
        base_result.update(status="partial", exceptions=errors)
        write_json_lf(output_dir / "result.json", adapt_result_to_contract(base_result, case_obj))

    validation = {
        "case_id": cid,
        "engine_version": ENGINE_VERSION,
        "passed": not errors and not (review and args.strict),
        "status": "FAIL" if (errors or (review and args.strict)) else ("PASS_WITH_WARNINGS" if warnings else "PASS"),
        "review_required": bool(errors or (review and args.strict)),
        "readable_draft": readable_draft,
        "withheld_pages": [],
        "errors": errors or (review if args.strict else []),
        "warnings": warnings,
        "advisory_flags": review,
        "pptx_verified": pptx_ok,
        "actual_slide_count": actual_slides,
        "preview_status": preview_info["status"],
    }
    write_json_lf(output_dir / "validation.json", validation)

    sealed = {f: sha256_file(output_dir / f) for f in deliverables if (output_dir / f).is_file()}
    write_json_lf(output_dir / "delivery-hashes.json", sealed)
    if errors or (review and args.strict):
        print(f"BUILD FAIL: {actual_slides} slides, {len(errors)} errors, "
              f"{len(review)} advisory flags. See validation.json.")
        return 1 if args.strict or not readable_draft else 0
    print(
        f"BUILD PASS: case_id={cid} slides={actual_slides} backend={backend_used} preview={preview_info['status']} warnings={len(warnings)}"
    )
    return 0


def fields(case):
    schema = extract_contract_schema(case)
    return schema.get("properties", schema)


def fixed(field):
    if isinstance(field, str):
        return field
    if isinstance(field, dict):
        return str(field.get("const", field.get("value", "")))
    return ""


def bound_name(case, suffix, default):
    names = {fixed(v) for v in fields(case).values() if fixed(v).lower().endswith(suffix)}
    if len(names) > 1:
        raise ValueError("Conflicting output names: " + str(names))
    name = next(iter(names), default)
    if name.startswith("/app/output/"):
        name = name[len("/app/output/") :]
    if not name or "/" in name or "\\" in name or ":" in name:
        raise ValueError("Expected an output basename: " + name)
    return name


def bind_fields(case, base, out, errors):
    schema = extract_contract_schema(case)
    required = (
        set(schema.get("required", []))
        if "properties" in schema
        else set(fields(case))
        - {
            "instructions",
            "description",
            "format",
            "notes",
            "version",
            "title",
            "examples",
            "comment",
            "$id",
            "$schema",
        }
    )
    required -= {"required_files","required_fields"}
    for k, v in fields(case).items():
        val = fixed(v)
        if k in ("files", "artifacts", "outputs") and k not in base:
            base[k] = base["deliverables"]
        if k in ("change_log", "changes", "edit_log", "migration_map") and k not in base:
            base[k] = base["change_records"]
        if (
            k in ("pptx", "pptx_file", "output_pptx", "deck_file", "presentation_file", "pptx_path")
            and k not in base
        ):
            base[k] = base["editable_source"]
        if k in ("pdf", "pdf_file", "pdf_path", "output_pdf") and k not in base:
            base[k] = base["export_artifact"]
        path_field = (isinstance(v, dict) and v.get("type") == "path") or val.lower().endswith(
            (".pdf", ".pptx")
        )
        if path_field:
            if val:
                if k in base and base[k] not in (None, val, val.split("/")[-1]):
                    errors.append("Conflicting required path " + k)
                else:
                    base[k] = val
            path = base.get(k)
            if not path and k not in required:
                continue
            if not isinstance(path, str) or not path:
                errors.append("Missing path " + k)
            else:
                local = path.removeprefix("/app/output/")
                p = (out / local).resolve()
                if not p.is_relative_to(out.resolve()) or not p.is_file() or p.stat().st_size == 0:
                    errors.append(f"Missing required file {k}: {path}")
                elif local not in base["deliverables"]:
                    base["deliverables"].append(local)
        if k in required and k not in base:
            errors.append("Provide contract_fields." + k)


def checked_build(args):
    import tempfile
    from copy import copy

    out = pathlib.Path(args.output).resolve()
    inp = pathlib.Path(args.input).resolve()
    work = pathlib.Path(args.work).resolve()
    if any(
        a.is_relative_to(b) or b.is_relative_to(a) for a, b in [(out, inp), (work, inp), (out, work)]
    ):
        print("Use separate input, output and work directories")
        return 1
    out.mkdir(parents=True, exist_ok=True)
    work.mkdir(parents=True, exist_ok=True)
    case = {}
    try:
        case = read_json_strict(pathlib.Path(args.case))
        for name in ["deck_contact_sheet.png", "before_after_diff.png"]:
            path = work / name
            if path.is_file() and not path.is_symlink():
                path.unlink()
        with tempfile.TemporaryDirectory(dir=work, prefix="deck_") as temp:
            trial = copy(args)
            trial.output = temp
            stage = pathlib.Path(temp)
            rc = cmd_build(trial)
            result = read_json_strict(stage / "validation.json")
            if not result.get("readable_draft") or (args.strict and result["status"] == "FAIL"):
                draft = work / "failed-draft"
                draft.mkdir(exist_ok=True)
                for file in stage.iterdir():
                    if file.is_file() and file.suffix in {".pptx", ".pdf", ".json"}:
                        shutil.copyfile(file, draft / file.name)
                for fname in ("page-audit.json", "claim-source-map.json"):
                    if (stage / fname).is_file():
                        shutil.copyfile(stage / fname, work / ("failed-" + fname))
                raise ValueError(" | ".join(result.get("errors", [])) or "Build did not pass")
            prev = out / "delivery-hashes.json"
            if prev.is_file():
                try:
                    last = read_json_strict(prev)
                except Exception:
                    last = {}
                if isinstance(last, dict):
                    for filename, checksum in last.items():
                        dest = out / filename
                        if (
                            dest.parent == out
                            and not (stage / filename).exists()
                            and dest.is_file()
                            and sha256_file(dest) == checksum
                        ):
                            dest.unlink()
            for item in sorted(stage.iterdir(), key=lambda p: p.name == "delivery-hashes.json"):
                if item.is_file():
                    dest = out / item.name
                    if dest.is_symlink():
                        raise ValueError("Unexpected symlink in output")
                    shutil.copyfile(item, dest)
            return rc
    except Exception as exc:
        # Do not leave a previous successful deck visible as the result of a failed rebuild.
        try:
            prior = read_json_strict(out / "delivery-hashes.json")
            archive = None
            for name, checksum in prior.items():
                f = out / name
                if (f.parent == out and f.suffix.lower() in {".pptx", ".pdf", ".png"}
                        and f.is_file() and not f.is_symlink() and sha256_file(f) == checksum):
                    if archive is None:
                        archive = pathlib.Path(tempfile.mkdtemp(prefix="previous-deck-", dir=work))
                    shutil.move(str(f), str(archive / f.name))
        except (OSError, ValueError, AttributeError, TypeError):
            pass
        msg = f"{type(exc).__name__}: {exc}"
        print("Build incomplete:", " ".join(msg.splitlines())[:1200])
        write_json_lf(out / "validation.json", dict(passed=False, status="FAIL", errors=[msg]))
        write_json_lf(
            out / "result.json",
            adapt_result_to_contract(
                dict(
                    case_id=case.get("case_id", "UNKNOWN"),
                    status="partial",
                    summary=msg,
                    exceptions=[msg],
                    uncertainty=[msg],
                ),
                case,
            ),
        )
        return 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Academic Presentation Generation, Adaptation & Local Editing Engine."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init", help="Inventory papers, figures, templates, and starting decks.")
    p_init.add_argument("--case", required=True)
    p_init.add_argument("--input", required=True)
    p_init.add_argument("--work", required=True)
    p_init.add_argument("--output", required=True)

    p_build = sub.add_parser(
        "build", help="Build or edit editable PPTX, verify fidelity, and render previews."
    )
    p_build.add_argument("--spec", required=True)
    p_build.add_argument("--answer-file", default="")
    p_build.add_argument("--case", required=True)
    p_build.add_argument("--input", required=True)
    p_build.add_argument("--index", required=True)
    p_build.add_argument("--work", required=True)
    p_build.add_argument("--output", required=True)
    p_build.add_argument("--strict", action="store_true")
    p_build.add_argument(
        "--no-preview",
        "--skip-preview",
        dest="no_preview",
        action="store_true",
        help="Skip headless LibreOffice PDF/PNG rendering and fall back to XML band measurement.",
    )

    args = parser.parse_args(argv)
    if args.command == "init":
        paths = [pathlib.Path(p).resolve() for p in [args.input, args.output, args.work]]
        if any(a.is_relative_to(b) for i, a in enumerate(paths) for j, b in enumerate(paths) if i != j):
            print("Use separate input, output and work directories")
            return 1
        return cmd_init(args)
    return checked_build(args)


if __name__ == "__main__":
    sys.exit(main())
