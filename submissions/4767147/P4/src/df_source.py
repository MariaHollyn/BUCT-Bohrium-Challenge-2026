#!/usr/bin/env python3
"""Source ingestion: case discovery, paper materials, tables, figures, old deck.

Everything is read from the actual files.  No content is assumed from file
labels, and every extracted item keeps a locator back to its origin.
"""
from __future__ import annotations

import csv
import re
import shutil
from pathlib import Path

from df_common import (
    ensure_dir, extract_numbers, fingerprint, load_json, read_text_file,
    is_picture, sha256_bytes, sha256_file,
)

PPTX_EXT = {".pptx", ".pptm", ".potx", ".potm"}
DOC_EXT = {".pdf", ".md", ".markdown", ".txt", ".tex", ".docx", ".doc", ".rtf"}
TABLE_EXT = {".csv", ".tsv", ".xlsx", ".xlsm", ".json", ".ods"}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".tif", ".tiff", ".webp", ".svg", ".emf", ".wmf"}
SKIP_DIRS = {"work", "out", "output", "outputs", "renders", "node_modules", ".git",
             "__pycache__", ".venv", "venv", ".dsh"}

CAPTION_RE = re.compile(
    r"^\s*(?:\[\s*\d+\s*\]\s*)?(?:Fig(?:ure)?\.?|Figura|图|圖|Table|Tab\.|表)\s*([0-9]+[A-Za-z]?(?:\s*[\(（][a-zA-Z0-9]+[\)）])?)"
    r"\s*[:：.\-–]?\s*(.*)$",
    re.IGNORECASE,
)
HEADING_RE = re.compile(r"^(#{1,6})\s+(.*)$")


# --------------------------------------------------------------------------
# Case discovery
# --------------------------------------------------------------------------
def _iter_json_strings(obj, path="$"):
    if isinstance(obj, dict):
        for key, value in obj.items():
            yield from _iter_json_strings(value, f"{path}.{key}")
            if isinstance(value, str):
                yield f"{path}.{key}#key", key
    elif isinstance(obj, list):
        for index, value in enumerate(obj):
            yield from _iter_json_strings(value, f"{path}[{index}]")
    elif isinstance(obj, str):
        yield path, obj


def _looks_like_path(value: str) -> bool:
    if not value or len(value) > 500 or "\n" in value:
        return False
    suffix = Path(value).suffix.lower()
    return suffix in PPTX_EXT | DOC_EXT | TABLE_EXT | IMAGE_EXT


def _resolve_candidate(value: str, bases: list[Path]) -> Path | None:
    candidate = Path(value)
    if candidate.is_absolute() and candidate.exists():
        return candidate
    for base in bases:
        for joined in (base / value, base / candidate.name):
            if joined.exists():
                return joined.resolve()
    return None


def discover_inputs(case: dict, task_text: str, input_roots: list[str | Path]) -> dict:
    """Find real input files referenced by the case, task text or input dirs."""
    bases = [Path(root) for root in input_roots if root]
    found: dict[str, list[dict]] = {k: [] for k in ("template", "deck", "paper", "figure", "table", "other")}
    seen: dict[Path, str] = {}

    hints = {
        "template": ("template", "master", "母版", "模板"),
        "deck": ("deck", "slide", "presentation", "ppt", "existing", "original", "旧稿", "演示", "汇报稿"),
        "paper": ("paper", "article", "manuscript", "material", "source", "input", "论文", "原文", "材料", "稿件"),
    }

    def categorize(key: str, path: Path) -> str:
        suffix = path.suffix.lower()
        if suffix in PPTX_EXT:
            key_l = key.lower()
            if any(h in key_l for h in hints["template"]):
                return "template"
            if any(h in key_l for h in hints["deck"]):
                return "deck"
            # Inspect the file itself: a deck with slides is not a template.
            try:
                from pptx import Presentation
                slide_count = len(Presentation(str(path)).slides)
            except Exception:
                slide_count = 0
            return "deck" if slide_count > 0 else "template"
        if suffix in IMAGE_EXT:
            return "figure"
        if suffix in TABLE_EXT:
            return "table"
        if suffix in DOC_EXT:
            return "paper"
        return "other"

    def add(key: str, value: str):
        path = _resolve_candidate(value, bases)
        if path is None or path in seen:
            return
        category = categorize(key, path)
        seen[path] = category
        found[category].append({"path": str(path), "origin": key, "suffix": path.suffix.lower()})

    for json_path, value in _iter_json_strings(case):
        if _looks_like_path(value):
            add(json_path, value)
    for token in re.findall(r"[\w./\\-]+\.(?:pptx?|pdf|docx|md|txt|csv|xlsx|png|jpe?g|svg|emf)",
                            task_text or "", re.IGNORECASE):
        add("task.md", token)
    for base in bases:
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*")):
            if not path.is_file() or path.suffix.lower() not in PPTX_EXT | DOC_EXT | TABLE_EXT | IMAGE_EXT:
                continue
            rel_parts = path.relative_to(base).parts[:-1]
            if any(part.lower() in SKIP_DIRS for part in rel_parts):
                continue
            if path.name.startswith("~$"):
                continue
            if path.suffix.lower() in IMAGE_EXT and rel_parts and rel_parts[-1].lower() in ("renders", "preview"):
                continue
            add("input-dir", str(path))

    for items in found.values():
        items.sort(key=lambda item: item["path"])
    return found


def choose_template_and_deck(inputs: dict, template_override: str | None = None,
                             deck_override: str | None = None) -> dict:
    decision = {"template": None, "deck": None, "notes": []}
    if template_override:
        decision["template"] = str(Path(template_override).resolve())
    if deck_override:
        decision["deck"] = str(Path(deck_override).resolve())
    templates = inputs.get("template", [])
    decks = inputs.get("deck", [])
    if not decision["template"] and templates:
        decision["template"] = templates[0]["path"]
        decision["notes"].append(f"template chosen from {templates[0]['origin']}")
    if not decision["deck"] and decks:
        decision["deck"] = decks[0]["path"]
        decision["notes"].append(f"starting deck chosen from {decks[0]['origin']}")
    if not decision["template"] and decision["deck"]:
        decision["notes"].append("no template found; the starting deck will be used as template")
    return decision


# --------------------------------------------------------------------------
# task.md constraints
# --------------------------------------------------------------------------
def parse_task_constraints(task_text: str) -> dict:
    text = task_text or ""
    constraints = {"slide_count": None, "duration_min": None, "audience": None,
                   "language": None, "explicit": []}
    match = re.search(r"(\d{1,3})\s*(?:页|张|slides?|pages?)", text, re.IGNORECASE)
    if match:
        constraints["slide_count"] = int(match.group(1))
        constraints["explicit"].append({"field": "slide_count", "match": match.group(0)})
    match = re.search(r"(\d{1,3})\s*(?:分钟|min(?:ute)?s?)", text, re.IGNORECASE)
    if match:
        constraints["duration_min"] = int(match.group(1))
        constraints["explicit"].append({"field": "duration_min", "match": match.group(0)})
    match = re.search(r"(?:面向|audience|听众|观众)[:：\s]*([^\n。；;]{2,40})", text, re.IGNORECASE)
    if match:
        constraints["audience"] = match.group(1).strip()
        constraints["explicit"].append({"field": "audience", "match": match.group(0)[:80]})
    cjk = len(re.findall(r"[\u4e00-\u9fff]", text))
    latin = len(re.findall(r"[A-Za-z]", text))
    if cjk or latin:
        constraints["language"] = "zh" if cjk >= latin * 0.25 else "en"
    return constraints


# --------------------------------------------------------------------------
# Paper-like sources
# --------------------------------------------------------------------------
def _section_units(md_text: str, source_name: str) -> tuple[list[dict], list[str]]:
    units = []
    headings = []
    lines = md_text.splitlines()
    current = {"heading": "(preamble)", "start": 1, "lines": []}
    for number, line in enumerate(lines, start=1):
        match = HEADING_RE.match(line)
        if match:
            if current["lines"]:
                units.append({
                    "kind": "section", "source": source_name,
                    "locator": f"lines {current['start']}-{number - 1}",
                    "text": "\n".join(current["lines"]),
                    "heading": current["heading"],
                })
            current = {"heading": match.group(2).strip(), "start": number, "lines": [line]}
            headings.append({"heading": match.group(2).strip(), "line": number, "level": len(match.group(1))})
        else:
            current["lines"].append(line)
    if current["lines"]:
        units.append({
            "kind": "section", "source": source_name,
            "locator": f"lines {current['start']}-{len(lines)}",
            "text": "\n".join(current["lines"]), "heading": current["heading"],
        })
    return units, headings


def _extract_figure_refs(text: str, source_name: str, locator: str) -> list[dict]:
    refs = []
    for match in re.finditer(r"!\[([^\]]*)\]\(([^)\s]+)\)", text or ""):
        refs.append({"label": None, "caption": match.group(1), "path": match.group(2),
                     "source": source_name, "locator": locator, "kind": "image_link"})
    for line in (text or "").splitlines():
        match = CAPTION_RE.match(line)
        if match:
            is_fig = bool(re.match(r"(?:\[\s*\d+\s*\]\s*)?(?:fig)", line.strip(), re.I))
            label = f"fig{match.group(1).strip().lower()}" if is_fig else f"tab{match.group(1).strip().lower()}"
            refs.append({"label": label, "caption": match.group(2).strip()[:400],
                         "path": None, "source": source_name, "locator": locator, "kind": "caption"})
    return refs


def read_pdf(path: Path, figure_dir: Path) -> dict:
    from pypdf import PdfReader
    reader = PdfReader(str(path))
    pages = []
    figures = []
    warnings = []
    for index, page in enumerate(reader.pages, start=1):
        try:
            text = page.extract_text() or ""
        except Exception as exc:  # corrupt page text must not kill the run
            text = ""
            warnings.append({"source": path.name, "locator": f"page {index}",
                             "issue": f"text extraction failed: {exc}"})
        pages.append({"page": index, "text": text, "numbers": extract_numbers(text)})
        figures.extend(_extract_figure_refs(text, path.name, f"page {index}"))
        try:
            images = list(page.images)
        except Exception as exc:
            images = []
            warnings.append({"source": path.name, "locator": f"page {index}",
                             "issue": f"image extraction failed: {exc}"})
        for image_index, image in enumerate(images, start=1):
            try:
                data = image.data
                suffix = Path(image.name).suffix.lower() or ".png"
                if suffix not in IMAGE_EXT:
                    suffix = ".png"
                target = figure_dir / f"pdf_{path.stem}_p{index}_{image_index}{suffix}"
                target.write_bytes(data)
                figures.append({"label": None, "caption": f"embedded image from {path.name} page {index}",
                                "path": str(target), "source": path.name, "locator": f"page {index}",
                                "kind": "pdf_image", "sha256": sha256_bytes(data)})
            except Exception as exc:
                warnings.append({"source": path.name, "locator": f"page {index} image {image_index}",
                                 "issue": f"could not save embedded image: {exc}"})
    return {"kind": "pdf", "pages": pages, "figures": figures, "warnings": warnings,
            "page_count": len(reader.pages)}


def read_docx(path: Path, figure_dir: Path) -> dict:
    import docx
    document = docx.Document(str(path))
    paragraphs = []
    for index, paragraph in enumerate(document.paragraphs, start=1):
        text = paragraph.text.strip()
        if not text:
            continue
        style = (paragraph.style.name or "").lower()
        paragraphs.append({"index": index, "text": text, "style": paragraph.style.name,
                           "heading": "heading" in style})
    tables = []
    for table_index, table in enumerate(document.tables, start=1):
        rows = [[cell.text.strip() for cell in row.cells] for row in table.rows]
        tables.append({"table": table_index, "rows": rows})
    figures = []
    for rel_index, rel in enumerate(document.part.rels.values(), start=1):
        target = getattr(rel, "target_part", None)
        content_type = getattr(target, "content_type", "")
        if target is not None and content_type.startswith("image/"):
            suffix = Path(str(target.partname)).suffix.lower() or ".png"
            data = target.blob
            file_path = figure_dir / f"docx_{path.stem}_{rel_index}{suffix}"
            file_path.write_bytes(data)
            figures.append({"label": None, "caption": f"embedded image from {path.name}",
                            "path": str(file_path), "source": path.name,
                            "locator": f"relationship {rel_index}",
                            "kind": "docx_image", "sha256": sha256_bytes(data)})
    return {"kind": "docx", "paragraphs": paragraphs, "tables": tables, "figures": figures,
            "headings": [p for p in paragraphs if p["heading"]]}


def read_table(path: Path) -> dict:
    suffix = path.suffix.lower()
    if suffix in (".csv", ".tsv"):
        delimiter = "\t" if suffix == ".tsv" else ","
        text = read_text_file(path)
        rows = list(csv.reader(text.splitlines(), delimiter=delimiter))
        return {"kind": "table", "format": suffix, "rows": rows[:500],
                "row_count": len(rows), "columns": rows[0] if rows else []}
    if suffix == ".json":
        data = load_json(path)
        return {"kind": "table", "format": ".json", "data": data}
    if suffix in (".xlsx", ".xlsm", ".ods"):
        try:
            import openpyxl
            workbook = openpyxl.load_workbook(str(path), data_only=True, read_only=True)
        except Exception as exc:
            return {"kind": "table", "format": suffix, "error": f"workbook unreadable: {exc}"}
        sheets = []
        for sheet in workbook.worksheets[:10]:
            rows = []
            for row in sheet.iter_rows(values_only=True):
                rows.append(["" if value is None else str(value) for value in row])
                if len(rows) >= 300:
                    break
            sheets.append({"sheet": sheet.title, "rows": rows})
        return {"kind": "table", "format": suffix, "sheets": sheets}
    return {"kind": "table", "format": suffix, "error": "unsupported table format"}


def read_image(path: Path) -> dict:
    info = {"kind": "image", "file": path.name, "sha256": sha256_file(path)}
    try:
        from PIL import Image
        with Image.open(path) as image:
            info.update({"width_px": image.width, "height_px": image.height,
                         "aspect": round(image.width / image.height, 4) if image.height else None,
                         "mode": image.mode, "format": image.format})
    except Exception as exc:
        info["error"] = f"image unreadable: {exc}"
    return info


def stage_figure(path: Path, figure_dir: Path) -> dict:
    """Copy a figure into the work figures directory (content-addressed)."""
    path = Path(path)
    if not path.exists():
        return {"path": None, "status": "missing_source",
                "source_name": path.name, "error": "file does not exist"}
    try:
        path.resolve().relative_to(figure_dir.resolve())
        target = path
    except (ValueError, OSError):
        target = figure_dir / f"imported_{sha256_file(path)[:10]}{path.suffix.lower()}"
        if not target.exists():
            shutil.copy2(path, target)
    return {"path": str(target), "status": "ok", "source_name": path.name,
            "sha256": sha256_file(target)}


# --------------------------------------------------------------------------
# Starting deck
# --------------------------------------------------------------------------
def _shape_walk(shapes):
    for shape in shapes:
        if shape.shape_type is not None and str(shape.shape_type).startswith("GROUP"):
            try:
                yield from _shape_walk(shape.shapes)
                continue
            except Exception:
                pass
        yield shape


def _shape_bbox(shape, slide_w: int, slide_h: int) -> dict:
    def frac(value, total):
        return round(float(value or 0) / total, 4) if total else 0
    return {"x": frac(shape.left, slide_w), "y": frac(shape.top, slide_h),
            "w": frac(shape.width, slide_w), "h": frac(shape.height, slide_h)}


def _chart_data(shape) -> dict:
    chart = shape.chart
    data = {"chart_type": str(chart.chart_type), "has_title": bool(chart.has_title),
            "series": [], "categories": []}
    try:
        data["categories"] = [str(c) for c in chart.plots[0].categories]
    except Exception:
        pass
    try:
        for series in chart.series:
            data["series"].append({
                "name": series.name,
                "values": [None if v is None else float(v) for v in series.values],
            })
    except Exception as exc:
        data["error"] = f"series unreadable: {exc}"
    if chart.has_title:
        try:
            data["title"] = chart.chart_title.text_frame.text
        except Exception:
            pass
    return data


def _table_data(shape) -> dict:
    table = shape.table
    rows = [[cell.text.strip() for cell in row.cells] for row in table.rows]
    return {"rows": rows, "row_count": len(table.rows), "col_count": len(table.columns)}


def read_old_deck(path: Path, figure_dir: Path) -> dict:
    from pptx import Presentation
    prs = Presentation(str(path))
    slide_w, slide_h = prs.slide_width or 0, prs.slide_height or 0
    slides = []
    omitted = []
    for s_index, slide in enumerate(prs.slides, start=1):
        layout_name = slide.slide_layout.name if slide.slide_layout else None
        texts, pictures, charts, tables = [], [], [], []
        for shape_index, shape in enumerate(_shape_walk(slide.shapes), start=1):
            bbox = _shape_bbox(shape, slide_w, slide_h)
            name = shape.name or f"shape-{shape_index}"
            if shape.has_text_frame and (shape.text_frame.text or "").strip():
                paragraphs = []
                for paragraph in shape.text_frame.paragraphs:
                    text = "".join(run.text for run in paragraph.runs) or paragraph.text
                    if not text.strip():
                        continue
                    sizes = sorted({float(run.font.size.pt) for run in paragraph.runs if run.font.size})
                    paragraphs.append({"text": text, "level": paragraph.level or 0,
                                       "explicit_size_pt": sizes[0] if sizes else None})
                texts.append({
                    "shape": name, "is_placeholder": bool(shape.is_placeholder),
                    "placeholder_type": str(shape.placeholder_format.type) if shape.is_placeholder else None,
                    "bbox": bbox, "paragraphs": paragraphs,
                })
            elif is_picture(shape):
                try:
                    image = shape.image
                    suffix = "." + image.ext
                    target = figure_dir / f"olddeck_s{s_index}_{shape_index}{suffix}"
                    target.write_bytes(image.blob)
                    area = bbox["w"] * bbox["h"]
                    role = "background" if area >= 0.85 else ("logo" if area <= 0.04 else "content")
                    pictures.append({"file": str(target), "ext": image.ext,
                                     "sha256": sha256_bytes(image.blob), "bbox": bbox,
                                     "role_guess": role, "shape": name,
                                     "filename": image.filename})
                except Exception as exc:
                    omitted.append({"slide": s_index, "shape": name,
                                    "reason": f"picture could not be extracted: {exc}"})
            elif getattr(shape, "has_chart", False):
                charts.append({"shape": name, "bbox": bbox, "data": _chart_data(shape)})
            elif getattr(shape, "has_table", False):
                tables.append({"shape": name, "bbox": bbox, "data": _table_data(shape)})
            else:
                omitted.append({"slide": s_index, "shape": name,
                                "shape_type": str(shape.shape_type),
                                "reason": "not text/picture/chart/table"})
        notes = ""
        if slide.has_notes_slide:
            try:
                notes = slide.notes_slide.notes_text_frame.text or ""
            except Exception:
                notes = ""
        title = ""
        for block in texts:
            if block["placeholder_type"] and "TITLE" in block["placeholder_type"]:
                title = " ".join(p["text"] for p in block["paragraphs"]).strip()
                break
        if not title:
            for block in texts:
                if block["paragraphs"]:
                    title = block["paragraphs"][0]["text"].strip()
                    break
        slides.append({
            "index": s_index, "layout_name": layout_name, "title": title,
            "texts": texts, "pictures": pictures, "charts": charts, "tables": tables,
            "notes": notes,
        })

    theme = {}
    try:
        from df_template import _theme_info
        theme = _theme_info(prs.slide_masters[0])
    except Exception:
        pass
    media_files = sorted(str(p) for p in figure_dir.glob("olddeck_*"))
    return {
        "kind": "deck", "file": {"name": path.name, "sha256": sha256_file(path)},
        "slide_size": {"width_in": round(slide_w / 914400, 3), "height_in": round(slide_h / 914400, 3)},
        "slide_count": len(slides), "slides": slides, "theme": theme,
        "omitted_shapes": omitted, "extracted_media": media_files,
    }


# --------------------------------------------------------------------------
# Digest assembly
# --------------------------------------------------------------------------
def _unit(text: str, source: str, kind: str, locator: str, **extra) -> dict:
    text = text or ""
    return {"unit_id": None, "kind": kind, "source": source, "locator": locator,
            "text": text[:40000], "numbers": extract_numbers(text), **extra}


def build_source_digest(inputs: dict, decision: dict, task_text: str, workdir: Path) -> dict:
    workdir = ensure_dir(workdir)
    figure_dir = ensure_dir(workdir / "figures")
    units: list[dict] = []
    figures: list[dict] = []
    tables: list[dict] = []
    images: list[dict] = []
    documents: list[dict] = []
    warnings: list[dict] = []
    files: list[dict] = []
    old_deck = None

    for item in inputs.get("paper", []):
        path = Path(item["path"])
        files.append(fingerprint(path))
        suffix = path.suffix.lower()
        try:
            if suffix == ".pdf":
                parsed = read_pdf(path, figure_dir)
                documents.append({"source": path.name, "kind": "pdf", "page_count": parsed["page_count"]})
                for page in parsed["pages"]:
                    units.append(_unit(page["text"], path.name, "pdf_page", f"page {page['page']}"))
                figures.extend(parsed["figures"])
                warnings.extend(parsed["warnings"])
            elif suffix == ".docx":
                parsed = read_docx(path, figure_dir)
                documents.append({"source": path.name, "kind": "docx"})
                for para in parsed["paragraphs"]:
                    units.append(_unit(para["text"], path.name,
                                       "docx_heading" if para["heading"] else "docx_paragraph",
                                       f"paragraph {para['index']}"))
                figures.extend(parsed["figures"])
                for table in parsed["tables"]:
                    tables.append({"source": path.name, "locator": f"table {table['table']}",
                                   "rows": table["rows"]})
            elif suffix in (".md", ".markdown", ".txt", ".tex", ".rtf"):
                text = read_text_file(path)
                documents.append({"source": path.name, "kind": suffix.lstrip(".")})
                section_units, headings = _section_units(text, path.name)
                for section in section_units:
                    units.append(_unit(section["text"], path.name, "section", section["locator"],
                                       heading=section["heading"]))
                extracted = _extract_figure_refs(text, path.name, "document")
                for figure in extracted:
                    if figure.get("kind") == "image_link" and figure.get("path"):
                        staged = stage_figure(path.parent / figure["path"], figure_dir)
                        figure["path"] = staged["path"]
                        figure["status"] = staged["status"]
                        if staged["status"] != "ok":
                            warnings.append({"source": path.name, "locator": "document",
                                             "issue": f"figure link is broken: {figure['caption'] or 'image'}"})
                figures.extend(extracted)
                documents[-1]["headings"] = headings
            else:
                warnings.append({"source": path.name, "issue": f"unsupported paper format {suffix}"})
        except Exception as exc:
            warnings.append({"source": path.name, "issue": f"could not parse: {exc}"})

    for item in inputs.get("figure", []):
        path = Path(item["path"])
        info = read_image(path)
        info["source_origin"] = item["origin"]
        images.append(info)
        files.append(fingerprint(path))
        staged = stage_figure(path, figure_dir)
        figures.append({"label": None, "caption": path.stem.replace("_", " "),
                        "path": staged["path"], "status": staged["status"],
                        "source": path.name, "locator": "image file", "kind": "image_file",
                        "sha256": staged.get("sha256")})

    for item in inputs.get("table", []):
        path = Path(item["path"])
        files.append(fingerprint(path))
        parsed = read_table(path)
        parsed["source"] = path.name
        tables.append(parsed)

    if decision.get("deck"):
        deck_path = Path(decision["deck"])
        try:
            old_deck = read_old_deck(deck_path, figure_dir)
            files.append(fingerprint(deck_path))
            for slide in old_deck["slides"]:
                text = "\n".join(p["text"] for block in slide["texts"] for p in block["paragraphs"])
                units.append(_unit(text, deck_path.name, "old_deck_slide", f"slide {slide['index']}",
                                   heading=slide["title"], layout=slide["layout_name"]))
                for picture in slide["pictures"]:
                    if picture["role_guess"] == "content":
                        figures.append({"label": None, "caption": f"deck slide {slide['index']} image",
                                        "path": picture["file"], "source": deck_path.name,
                                        "locator": f"slide {slide['index']}", "kind": "deck_image",
                                        "sha256": picture["sha256"]})
        except Exception as exc:
            warnings.append({"source": deck_path.name, "issue": f"starting deck unreadable: {exc}"})

    for index, unit in enumerate(units, start=1):
        unit["unit_id"] = f"U{index:04d}"

    numbers_index: dict[str, list[dict]] = {}
    for unit in units:
        for number in unit["numbers"]:
            bucket = numbers_index.setdefault(number, [])
            if len(bucket) < 8:
                bucket.append({"source": unit["source"], "locator": unit["locator"],
                               "snippet": _snippet(unit["text"], number)})
    figure_index: dict[str, dict] = {}
    for figure in figures:
        key = (figure.get("label") or "").strip().lower()
        if key and key not in figure_index:
            figure_index[key] = figure
    section_index = []
    for unit in units:
        if unit.get("heading"):
            section_index.append({"heading": unit["heading"], "source": unit["source"],
                                  "locator": unit["locator"]})

    for figure in figures:
        raw = figure.get("path")
        if not raw:
            continue
        try:
            figure["rel_path"] = Path(raw).resolve().relative_to(workdir.resolve()).as_posix()
        except (ValueError, OSError):
            figure["rel_path"] = Path(raw).name

    return {
        "documents": documents,
        "files": files,
        "work_root_hint": workdir.name,
        "units": units,
        "figures": figures,
        "tables": tables,
        "images": images,
        "old_deck": old_deck,
        "numbers_index": numbers_index,
        "figure_index": figure_index,
        "section_index": section_index,
        "warnings": warnings,
        "language": "zh" if sum(len(re.findall(r"[\u4e00-\u9fff]", u["text"])) for u in units) > 50 else "en",
    }


def _snippet(text: str, number: str, radius: int = 60) -> str:
    for match in re.finditer(re.escape(number), text or ""):
        start = max(0, match.start() - radius)
        end = min(len(text), match.end() + radius)
        return re.sub(r"\s+", " ", text[start:end]).strip()
    return ""


def locate_number(digest: dict, number: str) -> list[dict]:
    from df_common import number_variants
    hits = []
    for variant in number_variants(number):
        hits.extend(digest.get("numbers_index", {}).get(variant, []))
    return hits


def locate_text(digest: dict, needle: str, limit: int = 5) -> list[dict]:
    from df_common import normalize_for_match
    needle_norm = normalize_for_match(needle)
    if not needle_norm:
        return []
    hits = []
    for unit in digest.get("units", []):
        if needle_norm in normalize_for_match(unit["text"]):
            hits.append({"source": unit["source"], "locator": unit["locator"],
                         "snippet": _snippet(unit["text"], needle[:40])})
            if len(hits) >= limit:
                break
    return hits
