#!/usr/bin/env python3
"""Render the deck to PDF/PNG and compare the render with the pptx.

The renderer is external (LibreOffice, optionally Poppler for PNG).  When it
is unavailable the function reports that honestly instead of pretending a
render exists; the pptx remains the primary deliverable.
"""
from __future__ import annotations

import re
import shutil
import uuid
import unicodedata
from pathlib import Path

from pptx import Presentation

from df_common import ensure_dir, find_pdftoppm, find_soffice, is_picture, normalize_for_match, run_command


def _pdf_text(page) -> str:
    try:
        return page.extract_text() or ""
    except Exception:
        return ""


def _pdf_number_blob(text: str) -> str:
    text = unicodedata.normalize("NFKC", text or "")
    return re.sub(r"[\s,]", "", text).lower()


def _page_images(page) -> list:
    images = []

    def walk(resources, depth: int = 0):
        if depth > 2 or resources is None:
            return
        try:
            resources = resources.get_object()
        except Exception:
            pass
        xobjects = resources.get("/XObject") if hasattr(resources, "get") else None
        if not xobjects:
            return
        try:
            xobjects = xobjects.get_object()
        except Exception:
            return
        for _, obj in xobjects.items():
            try:
                obj = obj.get_object()
            except Exception:
                continue
            subtype = obj.get("/Subtype")
            if subtype == "/Image":
                images.append(obj)
            elif subtype == "/Form":
                walk(obj.get("/Resources"), depth + 1)

    walk(page.get("/Resources"))
    return images


def _page_fonts(page) -> list[dict]:
    fonts = []
    resources = page.get("/Resources")
    if resources is None:
        return fonts
    try:
        resources = resources.get_object()
        font_dict = resources.get("/Font")
        font_dict = font_dict.get_object() if font_dict is not None else None
    except Exception:
        return fonts
    if not font_dict:
        return fonts
    for key, font in font_dict.items():
        try:
            font = font.get_object()
            base = str(font.get("/BaseFont") or key)
            descriptor = font.get("/FontDescriptor")
            embedded = False
            if descriptor is not None:
                descriptor = descriptor.get_object()
                embedded = any(k in descriptor for k in ("/FontFile", "/FontFile2", "/FontFile3"))
            fonts.append({"name": base.lstrip("/"), "embedded": embedded,
                          "subtype": str(font.get("/Subtype") or "")})
        except Exception:
            continue
    return fonts


def _font_key(name: str) -> str:
    name = re.sub(r"^[A-Z]{6}\+", "", name.split("-")[0])
    return re.sub(r"[^a-z0-9]", "", name.lower())


def compare_pptx_pdf(pptx_path: Path, pdf_path: Path, profile: dict) -> dict:
    from pypdf import PdfReader
    prs = Presentation(str(pptx_path))
    reader = PdfReader(str(pdf_path))
    slide_w = prs.slide_width / 914400 * 72
    slide_h = prs.slide_height / 914400 * 72
    pages = []
    title_missing = 0
    number_missing = 0
    image_missing = 0
    picture_unmatched = 0
    fonts_seen: dict[str, dict] = {}
    page_size_ok = True
    for index, (slide, page) in enumerate(zip(prs.slides, reader.pages), start=1):
        page_text = _pdf_text(page)
        normalized = normalize_for_match(page_text)
        number_blob = _pdf_number_blob(page_text)
        title = ""
        for shape in slide.shapes:
            if shape.has_text_frame and shape.is_placeholder and "TITLE" in str(shape.placeholder_format.type):
                title = shape.text_frame.text.strip()
                break
        if not title:
            for shape in slide.shapes:
                if shape.has_text_frame and shape.text_frame.text.strip():
                    title = shape.text_frame.text.strip().splitlines()[0]
                    break
        key = normalize_for_match(title).rstrip("…")[:12]
        title_found = bool(key) and key in normalized
        if key and not title_found:
            title_missing += 1
        slide_numbers = []
        for shape in slide.shapes:
            if not shape.has_text_frame or shape.name in ("Footer", "Synthesized Slide Number"):
                continue
            for match in re.finditer(r"\d[\d,]*(?:\.\d+)?%?", shape.text_frame.text):
                token = match.group(0).replace(",", "")
                if token not in slide_numbers:
                    slide_numbers.append(token)
        for shape in slide.shapes:
            if shape.has_table:
                for row in shape.table.rows:
                    for cell in row.cells:
                        for m in re.finditer(r'\d[\d,]*(?:\.\d+)?%?',cell.text):
                            token=m[0].replace(',','')
                            if token not in slide_numbers:slide_numbers.append(token)
        missing_numbers = [token for token in slide_numbers if token not in number_blob]
        if missing_numbers:
            number_missing += 1
        pptx_pictures = sum(1 for shape in slide.shapes if is_picture(shape))
        pdf_image_objects = _page_images(page)
        pdf_images = len(pdf_image_objects)
        if pdf_images < pptx_pictures:
            image_missing += 1
        pdf_aspects = []
        for obj in pdf_image_objects:
            try:
                width_px = float(obj.get("/Width") or 0)
                height_px = float(obj.get("/Height") or 0)
                if width_px > 1 and height_px > 1:
                    pdf_aspects.append(round(width_px / height_px, 3))
            except Exception:
                continue
        pptx_aspects = []
        for shape in slide.shapes:
            if is_picture(shape):
                try:
                    width_px, height_px = shape.image.size
                    if height_px:
                        pptx_aspects.append(round(width_px / height_px, 3))
                except Exception:
                    continue
        candidates = list(pdf_aspects)
        matched = []
        for aspect in pptx_aspects:
            candidate = min(candidates, key=lambda x: abs(x - aspect), default=None)
            if candidate is not None and aspect and abs(aspect - candidate) / aspect < 0.02:
                candidates.remove(candidate)
                matched.append(aspect)
        if len(matched) < pptx_pictures:
            picture_unmatched += 1
        page_fonts = _page_fonts(page)
        for font in page_fonts:
            fonts_seen[font["name"]] = {"embedded": font["embedded"], "subtype": font["subtype"]}
        mediabox = page.mediabox
        width_pt = float(mediabox.width)
        height_pt = float(mediabox.height)
        size_ok = abs(width_pt - slide_w) < 2 and abs(height_pt - slide_h) < 2
        page_size_ok = page_size_ok and size_ok
        pages.append({
            "page": index, "title": title[:80], "title_found": title_found,
            "missing_numbers": missing_numbers,
            "pptx_pictures": pptx_pictures, "pdf_images": pdf_images,
            "pptx_picture_aspects": pptx_aspects, "pdf_image_aspects": pdf_aspects[:20],
            "pictures_matched": len(matched),
            "page_size_pt": [round(width_pt, 1), round(height_pt, 1)],
            "page_size_matches_slide": size_ok,
            "pdf_fonts": [f["name"] for f in page_fonts],
        })

    primary_fonts = []
    fallback_fonts = []
    for entry in ((profile.get("fonts") or {}).get("theme") or {}).values():
        if entry.get("family"):
            primary_fonts.append(entry["family"])
            fallback_fonts.extend(entry.get("fallback", [])[:2])
    font_keys = {_font_key(name): name for name in fonts_seen}
    font_matches = {}
    for family in sorted(set(primary_fonts)):
        key = _font_key(family)
        matched = next((original for fk, original in font_keys.items()
                        if key and (key in fk or fk in key)), None)
        font_matches[family] = matched
    missing_theme_fonts = [family for family, matched in font_matches.items() if not matched]
    fallback_matches = {}
    for family in sorted(set(fallback_fonts)):
        key = _font_key(family)
        fallback_matches[family] = next((original for fk, original in font_keys.items()
                                         if key and (key in fk or fk in key)), None)
    return {
        "slide_count": len(prs.slides), "pdf_pages": len(reader.pages),
        "page_count_matches": len(prs.slides) == len(reader.pages),
        "page_size_matches": page_size_ok,
        "titles_missing": title_missing,
        "slides_with_missing_numbers": number_missing,
        "slides_with_missing_images": image_missing,
        "slides_with_unmatched_pictures": picture_unmatched,
        "fonts_in_pdf": dict(sorted(fonts_seen.items())),
        "theme_font_match": font_matches,
        "fallback_font_match": fallback_matches,
        "theme_fonts_not_found_in_pdf": missing_theme_fonts,
        "pages": pages,
        "consistent": (len(prs.slides) == len(reader.pages) and title_missing == 0
                       and page_size_ok and number_missing == image_missing == picture_unmatched == 0),
    }


def render_deck(pptx_path: str | Path, out_dir: str | Path, profile: dict | None = None,
                mode: str = "auto", png_dpi: int = 110, timeout: int = 240) -> dict:
    out_dir = ensure_dir(out_dir)
    # Never count a previous run's PDF or thumbnails as a successful export.
    stage = out_dir.resolve() / ('export-' + uuid.uuid4().hex)
    stage.mkdir()
    try:
        report = _render_fresh(Path(pptx_path).resolve(), stage, profile, mode, png_dpi, timeout)
        for name in [report.get("pdf"), *report.get("png", [])]:
            if name:
                shutil.copyfile(stage / name, out_dir / name)
        return report
    finally:
        if stage.resolve() == stage and stage.parent == out_dir.resolve() and re.fullmatch('export-[a-f0-9]{32}',stage.name):
            shutil.rmtree(stage,ignore_errors=True)


def _render_fresh(pptx_path, out_dir, profile, mode, png_dpi, timeout):
    report = {
        "pptx": pptx_path.name, "status": "unavailable", "mode": mode,
        "renderer": None, "pdf": None, "png": [], "png_backend": None,
        "commands": [], "warnings": [], "comparison": None,
    }
    if mode == "skip":
        report["status"] = "skipped"
        return report
    soffice = find_soffice()
    if not soffice:
        report["warnings"].append(
            "LibreOffice/soffice not found (PATH, common install paths, or DECKFORGE_SOFFICE). "
            "No PDF/PNG render was produced. If the host provides a document_render tool, use it on the "
            "pptx and record the returned preview paths.")
        if mode == "require":
            report["status"] = "failed"
        return report
    report["renderer"] = Path(soffice).name
    version = run_command([soffice, "--version"], timeout=30)
    report["commands"].append(version)
    if version.get("stdout"):
        report["renderer_version"] = version["stdout"].strip().splitlines()[0][:160]
    profile_dir = ensure_dir(out_dir / "lo-profile")
    base_cmd = [soffice, "--headless", "--norestore", "--nolockcheck",
                f"-env:UserInstallation={profile_dir.as_uri()}", "--convert-to"]
    attempts = []
    pdf_path = out_dir / (pptx_path.stem + ".pdf")
    for spec in ("pdf", "pdf:impress_pdf_Export"):
        if pdf_path.exists():
            break
        cmd = base_cmd + [spec, "--outdir", str(out_dir), str(pptx_path)]
        result = run_command(cmd, timeout=timeout)
        attempts.append(result)
        report["commands"].append(result)
        if pdf_path.exists():
            break
    report["warnings"].extend(
        f"attempt {index + 1} exit={attempt.get('returncode')} stderr={attempt.get('stderr', '')[-300:]!r}"
        for index, attempt in enumerate(attempts) if attempt.get("returncode") not in (0,))
    if not pdf_path.exists():
        report["status"] = "failed"
        report["warnings"].append("LibreOffice could not produce a PDF; see commands for stderr.")
        return report
    report["pdf"] = pdf_path.name
    try:
        report["comparison"] = compare_pptx_pdf(pptx_path, pdf_path, profile or {})
    except Exception as exc:
        report["warnings"].append(f"render comparison failed: {exc}")
    pdftoppm = find_pdftoppm()
    if pdftoppm:
        prefix = out_dir / "slide"
        cmd = [pdftoppm, "-png", "-r", str(png_dpi), str(pdf_path), str(prefix)]
        result = run_command(cmd, timeout=timeout)
        report["commands"].append(result)
        pngs = sorted(out_dir.glob("slide-*.png"))
        report["png"] = sorted({p.name for p in pngs})
        report["png_backend"] = "pdftoppm"
        if not report["png"]:
            report["warnings"].append("pdftoppm ran but produced no PNG pages")
    else:
        report["warnings"].append("pdftoppm (Poppler) not found; PDF rendered but PNG previews were not produced")
    report["status"] = "rendered"
    report["preview_files"] = report["png"]
    return report
