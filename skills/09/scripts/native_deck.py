"""Native chart, object-level revision, template binding and rendered-output controls."""

import sys

sys.dont_write_bytecode = True
import io, hashlib, re, math
from evidence import chart_rows, source, norm, format_speaker_notes


def keep_units(t):
    return re.sub(
        r"(?<=\d)[ \t]+(?=(?:µg|μg|mg|kg|mL|μL|µL|[fpnuμµmkMGT]?(?:W|V|A|Pa|J|Hz|Ω|mol|M)|mV|kPa|MPa|ms|min|km|nm|mm|cm|years?|stations?|GHz|MHz|kHz|Hz|mA|mol|ppm|mM|μM|µM|g|h|s|L|V|K|°C|°F|%)(?![A-Za-z]))",
        "\u00a0",
        t,
    )


def write_bullet_paragraph(p, text, font_pt=None):
    """Write a bullet paragraph with bold lead-in before `:`/`：` for rapid academic scannability."""
    import contextlib

    try:
        with contextlib.redirect_stdout(sys.stderr):
            from pptx.util import Pt
    except ImportError:
        p.text = keep_units(text)
        return
    clean = keep_units(str(text))
    m = re.match(r"^([^:：\n]{2,36}[:：])(\s+.+)$", clean)
    if m:
        p.text = ""
        r1 = p.add_run()
        r1.text = m.group(1)
        r1.font.bold = True
        if font_pt:
            r1.font.size = Pt(font_pt)
        r2 = p.add_run()
        r2.text = m.group(2)
        if font_pt:
            r2.font.size = Pt(font_pt)
    else:
        p.text = clean
        if font_pt:
            p.font.size = Pt(font_pt)
    p.space_after = Pt(5)
    p.line_spacing = 1.12


def add_table(slide, area, root, cfg):
    """Render a native editable academic comparison table (from CSV/TSV or inline headers+rows)."""
    import contextlib, csv

    try:
        with contextlib.redirect_stdout(sys.stderr):
            from pptx.dml.color import RGBColor
            from pptx.enum.dml import MSO_THEME_COLOR
            from pptx.util import Pt
    except ImportError as exc:
        raise RuntimeError("Install the required package for this operation: " + str(exc.name)) from exc
    if cfg.get("source_rel"):
        f = source(root, cfg["source_rel"])
        with f.open(encoding="utf-8-sig", newline="") as fh:
            reader = csv.DictReader(fh, delimiter="\t" if f.suffix.lower() == ".tsv" else ",")
            cols = cfg.get("columns") or list(reader.fieldnames or [])
            raw_rows = list(reader)
            if len(set(cols)) != len(cols) or set(cols) - set(reader.fieldnames or []):
                raise ValueError("Invalid or duplicated table columns")
            if any(None in row or None in row.values() for row in raw_rows):
                raise ValueError("Ragged table")
            if "max_rows" in cfg and len(raw_rows) > int(cfg["max_rows"]):
                raise ValueError("No silent row truncation. Select row_range or split the table")
            if cfg.get("row_range"):
                lo, hi = cfg["row_range"]
                if not 1 <= lo <= hi <= len(raw_rows):
                    raise ValueError("Invalid table row_range")
                raw_rows = raw_rows[lo - 1 : hi]
            headers = [str(c) for c in cols]
            rows = [[str(r.get(c, "")).strip() for c in cols] for r in raw_rows]
    else:
        headers = [str(h) for h in cfg.get("headers", [])]
        rows = [[str(c) for c in row] for row in cfg.get("rows", [])]
    if not headers or not rows:
        raise ValueError("table requires non-empty headers and rows")
    nrows = len(rows) + 1
    ncols = len(headers)
    if any(len(r) != ncols for r in rows):
        raise ValueError("table row width mismatch")
    x, y, w, h = area
    row_h = min(h, int(max(1, nrows) * 420000))
    gf = slide.shapes.add_table(nrows, ncols, x, y, w, row_h)
    gf.name = "Table | " + str(cfg.get("source_rel") or cfg.get("title") or "comparison")
    tbl = gf.table
    for ci, width in enumerate(column_widths([headers, *rows], w)):
        tbl.columns[ci].width = width
    body_pt = 11.5 if ncols >= 5 or nrows >= 7 else 12.5
    for ci, htxt in enumerate(headers):
        cell = tbl.cell(0, ci)
        cell.fill.solid()
        cell.fill.fore_color.theme_color = MSO_THEME_COLOR.ACCENT_1
        cell.text_frame.word_wrap = True
        p = cell.text_frame.paragraphs[0]
        p.text = keep_units(htxt)
        p.font.bold = True
        p.font.size = Pt(body_pt)
        p.font.color.rgb = RGBColor(0xFF, 0xFF, 0xFF)
    for ri, row in enumerate(rows, 1):
        bg = RGBColor(0xF3, 0xF6, 0xFA) if ri % 2 == 1 else RGBColor(0xFF, 0xFF, 0xFF)
        for ci, val in enumerate(row):
            cell = tbl.cell(ri, ci)
            cell.fill.solid()
            cell.fill.fore_color.rgb = bg
            cell.text_frame.word_wrap = True
            p = cell.text_frame.paragraphs[0]
            p.text = keep_units(val)
            p.font.size = Pt(body_pt)
            if ci == 0:
                p.font.bold = True
            p.font.color.rgb = RGBColor(0x1E, 0x29, 0x3B)
    return gf


def add_source_footer(doc, sl, item, idx, total):
    """Write a subtle non-overlapping slide-level source provenance footer on content slides."""
    if item.get("show_source_footer") is False or idx == 1:
        return
    footer = str(item.get("source_footer") or "").strip()
    if not footer:
        ancs = item.get("source_anchors") or []
        parts = []
        for a in ancs[:2]:
            if isinstance(a, dict) and a.get("source_rel"):
                src_n = str(a["source_rel"]).split("/")[-1]
                loc = str(a.get("locator") or "").strip()
                parts.append(f"{src_n} ({loc})" if loc else src_n)
        if parts:
            footer = "Source: " + "; ".join(parts)
    if not footer:
        return
    import contextlib

    try:
        with contextlib.redirect_stdout(sys.stderr):
            from pptx.dml.color import RGBColor
            from pptx.util import Pt
    except ImportError:
        return
    # Prefer existing empty template footer placeholder (type 15) if present
    for ph in sl.placeholders:
        if (
            int(ph.placeholder_format.type) == 15
            and ph.has_text_frame
            and not ph.text_frame.text.strip()
        ):
            ph.text_frame.text = footer[:120]
            ph.text_frame.paragraphs[0].font.size = Pt(10)
            return
    W, H = doc.slide_width, doc.slide_height
    fx, fy, fw, fh = int(0.055 * W), int(0.925 * H), int(0.89 * W), int(0.048 * H)
    # Only add textbox footer if it does NOT overlap any non-empty existing shape
    for sh in sl.shapes:
        if sh.has_text_frame and not sh.text.strip():
            continue
        a, b, c, d = bounds(sh)
        if c <= 0 or d <= 0:
            continue
        if max(0, min(fx + fw, a + c) - max(fx, a)) * max(0, min(fy + fh, b + d) - max(fy, b)) > 0:
            return
    tb = sl.shapes.add_textbox(fx, fy, fw, fh)
    tb.name = "Source Footer"
    tf = tb.text_frame
    tf.word_wrap = True
    p = tf.paragraphs[0]
    p.text = footer[:120]
    p.font.size = Pt(10)
    p.font.color.rgb = RGBColor(0x5A, 0x65, 0x77)


def render_deck_contact_sheet(png_paths, dest):
    """Stitch all rendered slide PNGs into one crisp 2-column visual audit contact sheet."""
    if not png_paths:
        return None
    import contextlib

    try:
        with contextlib.redirect_stdout(sys.stderr):
            from PIL import Image, ImageDraw, ImageFont
    except ImportError:
        return None
    resamp = getattr(Image, "Resampling", Image).LANCZOS
    thumbs = []
    for p in png_paths:
        try:
            with Image.open(p) as raw:
                rgb = raw.convert("RGB")
                rgb.thumbnail((640, 380), resample=resamp)
                thumbs.append((p.name, rgb))
        except Exception:
            continue
    if not thumbs:
        return None
    cols = 2 if len(thumbs) > 1 else 1
    rows = (len(thumbs) + cols - 1) // cols
    pad, hdr = 14, 22
    cw = max(im.width for _, im in thumbs)
    ch = max(im.height for _, im in thumbs)
    sheet = Image.new("RGB", (cols * (cw + pad) + pad, rows * (ch + hdr + pad) + pad), (244, 246, 250))
    draw = ImageDraw.Draw(sheet)
    font = ImageFont.load_default()
    for i, (name, im) in enumerate(thumbs):
        r, c = divmod(i, cols)
        x = pad + c * (cw + pad)
        y = pad + r * (ch + hdr + pad)
        draw.text((x, y + 3), f"Slide {i + 1}: {name}", fill=(15, 23, 42), font=font)
        sheet.paste(im, (x, y + hdr))
        draw.rectangle(
            [x, y + hdr, x + im.width - 1, y + hdr + im.height - 1], outline=(148, 163, 184), width=1
        )
    dest.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(dest)
    return {"contact_sheet": dest.name, "slides": len(thumbs), "size": list(sheet.size)}


def bounds(s):
    return [int(getattr(s, k) or 0) for k in ("left", "top", "width", "height")]


def catalog(doc):
    return [
        {
            "index": i,
            "layouts": [
                {
                    "index": j,
                    "name": l.name,
                    "placeholders": [
                        dict(
                            idx=s.placeholder_format.idx,
                            kind=str(s.placeholder_format.type),
                            name=s.name,
                            emu=bounds(s),
                        )
                        for s in l.placeholders
                    ],
                }
                for j, l in enumerate(m.slide_layouts)
            ],
        }
        for i, m in enumerate(doc.slide_masters)
    ]


def leaves(shapes):
    for s in shapes:
        if s.shape_type == 6:
            yield from leaves(s.shapes)
        else:
            yield s


def describe(s):
    row = dict(
        id=s.shape_id,
        name=s.name,
        kind=str(s.shape_type),
        emu=bounds(s),
        placeholder=s.placeholder_format.idx if s.is_placeholder else None,
    )
    if s.has_text_frame:
        row["text"] = s.text
    if s.has_table:
        row["cells"] = [[c.text for c in r.cells] for r in s.table.rows]
    if s.has_chart:
        row["chart_xml"] = hashlib.sha256(s.chart.part.blob).hexdigest()
        try:
            row["chart"] = read_chart(s)
        except (AttributeError, ValueError, IndexError, TypeError, NotImplementedError):
            row["chart_kind"] = "inspect original chart XML"
        row["chart_parts"] = {
            r.rId: hashlib.sha256(r.target_part.blob).hexdigest()
            for r in s.chart.part.rels.values()
            if not r.is_external
        }
    if is_picture(s):
        row["image_sha256"] = hashlib.sha256(s.image.blob).hexdigest()
        row["crop"] = [getattr(s, "crop_" + k) for k in ("left", "right", "top", "bottom")]
    if s.shape_type == 6:
        row["children"] = objects(s)
    return row


def objects(slide):
    return [describe(s) for s in slide.shapes]


def shape_by_id(slide, key):
    hits = [s for s in leaves(slide.shapes) if s.shape_id == key and type(key) == int]
    if len(hits) != 1:
        raise ValueError("cannot resolve shape_id " + str(key))
    return hits[0]


def select_layout(doc, item, n):
    mi = item.get("master_index", 0)
    if type(mi) != int or not 0 <= mi < len(doc.slide_masters):
        raise ValueError("unknown master")
    layouts = doc.slide_masters[mi].slide_layouts
    li = item.get("layout_index", 0 if n == 1 or len(layouts) == 1 else 1)
    if type(li) != int or not 0 <= li < len(layouts):
        raise ValueError("unknown layout")
    if item.get("layout_name") and layouts[li].name != item["layout_name"]:
        raise ValueError("layout name does not match index")
    return layouts[li], li


def edit_runs(shape, old, new):
    if hasattr(shape, "text_frame") and old and old not in shape.text and keep_units(old) in shape.text:
        old = keep_units(old)
        new = keep_units(new)
    if (
        not hasattr(shape, "text_frame")
        or not old
        or old == new
        or not isinstance(new, str)
        or "\n" in new
    ):
        raise ValueError("invalid text patch")
    hits = []
    for para in shape.text_frame.paragraphs:
        if old in para.text:
            hits.append(para)
    if len(hits) != 1 or hits[0].text.count(old) != 1:
        raise ValueError("phrase absent or ambiguous")
    edit_paragraph(hits[0], old, new)


def edit_paragraph(para, old, new):
    if not old or para.text.count(old) != 1:
        raise ValueError("Ambiguous or empty paragraph")
    full = para.text
    begin = full.index(old)
    end = begin + len(old)
    runs = para.runs
    offset = 0
    if "".join(run.text for run in runs) != full or para._p.xpath("./a:fld|./a:br"):
        # Only the contiguous strip of ordinary runs containing the match may be changed.
        left = right = count = start = 0
        selected = ()
        for node in para._p.content_children:
            if node.tag.endswith("}r"):
                count += 1
                right += len(node.text)
                if left <= begin and end <= right:
                    selected = runs[start:count]
                    offset = left
                    break
            else:
                right += len(node.text)
                left, start = right, count
        if not selected or any(c in new for c in ("\v", "\n", "\r")):
            raise ValueError("Choose one continuous text span outside fields and manual breaks")
        runs = selected
    if (
        old[0].isdigit()
        and begin
        and (
            full[begin - 1].isdigit() or full[begin - 1] in "+−-." or re.search(r"\d[eE]$", full[:begin])
        )
    ) or (old[-1].isdigit() and re.match(r"(?:\d|[.,]\d|[eE][+-]?\d)", full[end:])):
        raise ValueError("text patch would change only part of a number; supply the full quantity")
    if (
        begin
        and old[0].isascii()
        and old[0].isalpha()
        and full[begin - 1].isascii()
        and full[begin - 1].isalpha()
    ) or (
        end < len(full)
        and old[-1].isascii()
        and old[-1].isalpha()
        and full[end].isascii()
        and full[end].isalpha()
    ):
        raise ValueError("text patch splits an identifier or unit; supply the full phrase")
    import difflib

    spans = difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes()
    for run in runs:
        text = run.text
        until = offset + len(text)
        if offset < end and until > begin:
            a, b = max(0, offset - begin), min(len(old), until - begin)
            # Preserve unchanged prefix and suffix formatting (units, superscripts and linked text).
            parts = []
            for kind, i, j, k, l in spans:
                if kind == "insert":
                    if a <= i < b or i == b == len(old):
                        parts.append(new[k:l])
                elif i < b and j > a:
                    left = k + round((max(a, i) - i) * (l - k) / (j - i))
                    right = k + round((min(b, j) - i) * (l - k) / (j - i))
                    parts.append(new[left:right])
            run.text = text[: max(0, begin - offset)] + "".join(parts) + text[max(0, end - offset) :]
        offset = until
    if para.text != full[:begin] + new + full[end:]:
        raise ValueError("Replacement changed the surrounding text")


def box(doc, values):
    x, y, w, h = values
    if not (0 <= x < x + w <= 1.00000001 and 0 <= y < y + h <= 1.00000001):
        raise ValueError("box must fit slide")
    return tuple(round(a * b) for a, b in zip(values, [doc.slide_width, doc.slide_height] * 2))


def slot(slide, index):
    for s in slide.placeholders:
        if s.placeholder_format.idx == index:
            if int(s.placeholder_format.type) in (1, 3, 5, 13, 14, 15, 16):
                raise ValueError("reserved placeholder")
            return s
    raise ValueError("no placeholder idx " + str(index))


def target(doc, slide, item, field, default):
    if item.get(field + "_idx") is not None:
        return tuple(bounds(slot(slide, item[field + "_idx"])))
    return box(doc, item.get(field + "_box", default))


def chart_data(root, cfg):
    import contextlib, sys

    try:
        with contextlib.redirect_stdout(sys.stderr):
            from pptx.chart.data import CategoryChartData
    except ImportError as exc:
        raise RuntimeError("Install the required package for this operation: " + str(exc.name)) from exc
    rows = chart_rows(root, cfg)
    data = CategoryChartData()
    data.categories = rows["labels"]
    for k, v in rows["values"].items():
        data.add_series(k, v)
    return data, rows


def add_chart(slide, area, root, cfg):
    import contextlib, sys

    try:
        with contextlib.redirect_stdout(sys.stderr):
            from pptx.enum.chart import XL_CHART_TYPE, XL_LEGEND_POSITION, XL_LABEL_POSITION
            from pptx.util import Pt
    except ImportError as exc:
        raise RuntimeError("Install the required package for this operation: " + str(exc.name)) from exc
    data, rows = chart_data(root, cfg)
    typ = {
        "bar": XL_CHART_TYPE.BAR_CLUSTERED,
        "column": XL_CHART_TYPE.COLUMN_CLUSTERED,
        "line": XL_CHART_TYPE.LINE_MARKERS,
    }[cfg.get("kind", "column")]
    gf = slide.shapes.add_chart(typ, *area, data)
    gf.name = "Data | " + rows["source"]
    ch = gf.chart
    ch.has_title = False
    ch.has_legend = len(rows["values"]) > 1
    if ch.has_legend:
        ch.legend.position = XL_LEGEND_POSITION.BOTTOM
        ch.legend.include_in_layout = False
    ch.category_axis.tick_labels.font.size = Pt(14)
    ch.value_axis.tick_labels.font.size = Pt(12)
    if cfg.get("axis_format"):
        ch.value_axis.tick_labels.number_format = cfg["axis_format"]
    if cfg.get("axis_title"):
        ch.value_axis.has_title = True
        ch.value_axis.axis_title.text_frame.text = cfg["axis_title"]
        ch.value_axis.axis_title.text_frame.paragraphs[0].font.size = Pt(13)
    if min(v for series in rows["values"].values() for v in series) >= 0 and cfg.get("kind") != "line":
        ch.value_axis.minimum_scale = 0
    if cfg.get("labels", True):
        plot = ch.plots[0]
        plot.has_data_labels = True
        plot.data_labels.font.size = Pt(15)
        plot.data_labels.number_format = cfg.get("format", "General")
        if cfg.get("kind") != "line":
            plot.data_labels.position = XL_LABEL_POSITION.OUTSIDE_END
    if cfg.get("kind", "column") == "column" and cfg.get("labels", True):
        peak = max(x for col in rows["values"].values() for x in col)
        if peak > 0:
            ch.value_axis.maximum_scale = math.ceil(peak * 1.22) if peak >= 5 else peak * 1.22
    return gf


def read_chart(shape):
    ch = shape.chart
    return {
        "labels": [str(v.label) for v in ch.plots[0].categories],
        "series": [{"name": s.name, "values": list(s.values)} for s in ch.series],
    }


def patch(slide, item, root):
    records = []
    for task in item.get("patches", []):
        obj = shape_by_id(slide, task["shape_id"])
        edit_runs(obj, task["old"], task["new"])
        records.append(dict(task, shape_name=obj.name))
    if item.get("chart"):
        cfg = item["chart"]
        obj = shape_by_id(slide, cfg["shape_id"])
        if not obj.has_chart:
            raise ValueError("selected object is not a chart")
        old = read_chart(obj)
        if cfg.get("expected_labels") != old["labels"]:
            raise ValueError("category precondition failed")
        data, rows = chart_data(root, cfg)
        if len(old["series"]) != len(rows["values"]):
            raise ValueError("number of chart series changed")
        if rows["labels"] != old["labels"] and not cfg.get("allow_category_change"):
            raise ValueError("New category order differs. Reconcile the table first.")
        if [a["name"] for a in old["series"]] != list(rows["values"]) and not cfg.get(
            "allow_series_rename"
        ):
            raise ValueError("Series name, order or unit changed")
        axis = obj.chart.value_axis
        values = [x for col in rows["values"].values() for x in col]
        if axis.minimum_scale is not None and min(values) < axis.minimum_scale:
            if not cfg.get("allow_axis_change"):
                raise ValueError("Updated data below fixed axis minimum")
            axis.minimum_scale = None
        if axis.maximum_scale is not None and max(values) > axis.maximum_scale:
            if not cfg.get("allow_axis_change"):
                raise ValueError("Updated data above fixed axis maximum")
            axis.maximum_scale = None
        obj.chart.replace_data(data)
        if (
            cfg.get("allow_axis_change")
            and "COLUMN_CLUSTERED" in str(obj.chart.chart_type)
            and obj.chart.value_axis.maximum_scale is not None
        ):
            peak = max(x for col in rows["values"].values() for x in col)
            if peak > 0:
                obj.chart.value_axis.maximum_scale = max(obj.chart.value_axis.maximum_scale, peak * 1.22)
        records.append(
            dict(shape_id=obj.shape_id, before_chart=old, after_chart=read_chart(obj), source=rows)
        )
    return records


def picture(slide, area, blob):
    import contextlib, sys

    try:
        with contextlib.redirect_stdout(sys.stderr):
            from PIL import Image
    except ImportError as exc:
        raise RuntimeError("Install the required package for this operation: " + str(exc.name)) from exc
    with Image.open(io.BytesIO(blob)) as pic:
        iw, ih = pic.size
    x, y, w, h = area
    k = min(w / iw, h / ih)
    a, b = round(k * iw), round(k * ih)
    return slide.shapes.add_picture(io.BytesIO(blob), x + (w - a) // 2, y + (h - b) // 2, a, b)


def clip_pdf(root, cfg):
    import contextlib

    with contextlib.redirect_stdout(sys.stderr):
        try:
            import pymupdf as pdf
        except ImportError:
            import fitz as pdf
    with pdf.open(str(source(root, cfg["source_rel"]))) as doc:
        n = cfg["page"]
        if type(n) != int or not 1 <= n <= len(doc):
            raise ValueError("unknown PDF page")
        pg = doc[n - 1]
        area = pdf.Rect(*cfg["rect_pt"])
        if pg.rotation or area.is_empty or not pg.rect.contains(area):
            raise ValueError("review rotation or PDF crop")
        scale = min(4, 2400 / max(area.width, area.height))
        pix = pg.get_pixmap(matrix=pdf.Matrix(scale, scale), clip=area, alpha=False)
        if pix.is_unicolor:
            raise ValueError("blank crop")
        return pix.tobytes("png")


def render_content(doc, sl, root, spec, item, body, has_body):
    import contextlib, sys

    try:
        with contextlib.redirect_stdout(sys.stderr):
            from pptx.util import Pt
    except ImportError as exc:
        raise RuntimeError("Install the required package for this operation: " + str(exc.name)) from exc
    kind = [k for k in ("chart", "table", "image_rel", "transfer", "pdf_crop") if item.get(k)]
    if len(kind) > 1:
        raise ValueError("conflicting media types")
    if not kind:
        return
    if has_body:
        if "body_idx" not in item:
            body.left, body.top, body.width, body.height = box(
                doc, item.get("body_box", [0.055, 0.25, 0.36, 0.58])
            )
        body.text_frame.word_wrap = True
    left = 0.445 if has_body else 0.06
    x, y, w, h = target(doc, sl, item, "media", [left, 0.235, 0.94 - left, 0.64])
    if min(w, h) <= 0:
        raise ValueError("empty media placeholder")
    caption = item.get("caption")
    ch = round(0.065 * doc.slide_height) if caption else 0
    area = (x, y, w, h - ch)
    if kind[0] == "image_rel":
        picture(sl, area, source(root, item["image_rel"]).read_bytes())
    if kind[0] == "pdf_crop":
        picture(sl, area, clip_pdf(root, item["pdf_crop"]))
    if kind[0] == "chart":
        add_chart(sl, area, root, item["chart"])
    if kind[0] == "table":
        add_table(sl, area, root, item["table"])
    if kind[0] == "transfer":
        raise ValueError("Use source_slide and slots to transfer objects")
    if caption:
        obj = sl.shapes.add_textbox(x, y + h - ch, w, ch)
        obj.name = "Figure caption"
        obj.text_frame.text = caption
        obj.text_frame.word_wrap = True
        obj.text_frame.paragraphs[0].font.size = Pt(13)


def snapshot(slide):
    from xml.etree.ElementTree import canonicalize

    tokens = [canonicalize(slide._element.xml)]
    if slide.has_notes_slide:
        tokens.append(canonicalize(slide.notes_slide._element.xml))
    for obj in leaves(slide.shapes):
        if obj.has_chart:
            tokens.append(str(describe(obj)))
        if is_picture(obj):
            tokens.append(hashlib.sha256(obj.image.blob).hexdigest())
    return hashlib.sha256("\n".join(tokens).encode()).hexdigest()


def _rendered_text(frame, number):
    """The PDF renders slidenum from presentation order, not a field's saved sample."""
    return "\n".join(
        "".join(str(number) if elm.tag.endswith("}fld") and elm.get("type") == "slidenum"
                else elm.text for elm in para._p.content_children)
        for para in frame.paragraphs
    )


def inspect_page(slide, entry, page, issues, n, root):
    active = []
    charts = []
    for sh in leaves(slide.shapes):
        if sh.has_chart:
            charts.append(describe(sh).get("chart", {"unsupported": True}))
        if sh.has_chart or sh.has_table or is_picture(sh) or (sh.has_text_frame and sh.text.strip()):
            active.append(sh)
    page["picture_crops"] = [
        dict(
            shape_id=sh.shape_id,
            sha256=hashlib.sha256(sh.image.blob).hexdigest(),
            crop={k: float(getattr(sh, "crop_" + k)) for k in ("left", "right", "top", "bottom")},
        )
        for sh in active
        if is_picture(sh)
    ]
    page["charts"] = charts
    page["table_cells"] = [describe(sh)["cells"] for sh in active if sh.has_table]
    page["table_count"] = sum(1 for sh in active if sh.has_table)
    page["shape_ids"] = [sh.shape_id for sh in active]
    page["visible_text"] = [sh.text for sh in active if sh.has_text_frame and sh.text.strip()]
    if any(sh._element.xpath(".//a:fld[@type='slidenum']") for sh in active):
        pres = slide.part.package.presentation_part.presentation
        number = int(pres._element.get("firstSlideNum", "1")) + n - 1
        frames = [sh.text_frame for sh in active if sh.has_text_frame and sh.text.strip()]
        frames += [cell.text_frame for sh in active if sh.has_table
                   for row in sh.table.rows for cell in row.cells if cell.text.strip()]
        page["pdf_expected_text"] = [_rendered_text(frame, number) for frame in frames]
    page["notes"] = (
        slide.notes_slide.notes_text_frame.text
        if slide.has_notes_slide and slide.notes_slide.notes_text_frame
        else ""
    )
    exp_notes = format_speaker_notes(entry.get("speaker_notes"))
    if exp_notes and not entry.get("keep_notes") and norm(page["notes"]) != norm(exp_notes):
        issues.append(f"p{n}: notes changed")
    if entry.get("pdf_crop") and not page["figures"]:
        issues.append(f"p{n}: missing PDF crop")
    if entry.get("chart"):
        data = chart_rows(root, entry["chart"])
        expected = {
            "labels": data["labels"],
            "series": [dict(name=k, values=v) for k, v in data["values"].items()],
        }
        if expected not in charts:
            issues.append(f"p{n}: chart differs from CSV")
    if entry.get("transfer") and not any(
        sh.name == f"Source slide {entry['transfer']['slide']} object {entry['transfer']['shape_id']}"
        for sh in active
    ):
        issues.append(f"p{n}: missing transferred object")
    for k, sh in enumerate(active):
        x, y, w, h = bounds(sh)
        for other in active[:k]:
            a, b, c, d = bounds(other)
            area = max(0, min(x + w, a + c) - max(x, a)) * max(0, min(y + h, b + d) - max(y, b))
            if sh._element.getparent() is other._element.getparent() and area > 0.045 * max(
                1, min(w * h, c * d)
            ):
                page.setdefault("overlap_candidates", []).append([other.name, sh.name])
    for txt in entry.get("bullets", []):
        if norm(txt) not in norm(" ".join(page["visible_text"])):
            issues.append(f"p{n}: body text missing")


def pdf_check(pg, page, n, issues):
    import unicodedata

    def compact(t):
        return (
            re.sub(r"\s+", "", unicodedata.normalize("NFKC", t)).replace("−", "-").replace("\u00ad", "")
        )

    visible = compact(pg.get_text())
    page["pdf_fonts"] = sorted({s[3] for s in pg.get_fonts()})
    page["pdf_text_check"] = True
    if "\ufffd" in visible or any(
        c[1] == 0 and c[0] > 32
        for run in getattr(pg, "get_texttrace", lambda: [])()
        for c in run["chars"]
    ):
        issues.append(f"p{n}: missing glyph in PDF")
    if hasattr(pg, "rect"):
        pm_mod = _load_pymupdf()
        clip_kw = {"clip": pm_mod.INFINITE_RECT()} if (pm_mod is not None and hasattr(pm_mod, "INFINITE_RECT")) else {}
        try:
            blocks = pg.get_text("dict", flags=0, **clip_kw)["blocks"]
        except TypeError:
            blocks = pg.get_text("dict", flags=0)["blocks"]
        runs = [
            s
            for blk in blocks
            for ln in blk.get("lines", [])
            for s in ln["spans"]
            if s["text"].strip()
        ]
        page["min_text_pt"] = round(min((s["size"] for s in runs), default=0), 2)
        page["rendered_text_runs"] = len(runs)
        if any(
            (
                s["bbox"][0] < -4
                or s["bbox"][1] < -2.5
                or s["bbox"][2] > pg.rect.width + 4
                or s["bbox"][3] > pg.rect.height + 2.5
            )
            and not (s["bbox"][3] <= pg.rect.height * 0.14 or s["bbox"][1] >= pg.rect.height * 0.89)
            for s in runs
        ):
            issues.append(f"p{n}: text extends beyond the PDF page")
    cells = [c for table in page.get("table_cells", []) for row in table for c in row if c.strip()]
    missing = [
        t[:90]
        for line in page.get("pdf_expected_text", page["visible_text"] + cells)
        for t in line.splitlines()
        if compact(t) not in visible
    ]
    if missing:
        page["review_text"] = missing
        issues.append(f"p{n}: PDF text mismatch; check clipping, font or reading order")


def is_picture(sh):
    # A picture inside a placeholder exposes PLACEHOLDER rather than PICTURE.
    return sh._element.tag.endswith("}pic") and hasattr(sh, "image")


def column_widths(matrix, total):
    import unicodedata

    def length(text):
        return sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in str(text))

    scores = [max(5, min(40, max(map(length, col)))) ** 0.72 for col in zip(*matrix)]
    edges = [round(total * sum(scores[:n]) / sum(scores)) for n in range(len(scores) + 1)]
    return [b - a for a, b in zip(edges, edges[1:])]


def verify_workbook(shape, data):
    """Read back the workbook written by CategoryChartData using the standard library."""
    import zipfile
    import xml.etree.ElementTree as ET
    from decimal import Decimal

    parts = [
        r.target_part
        for r in shape.chart.part.rels.values()
        if not r.is_external and r.reltype.endswith("/package")
    ]
    if len(parts) != 1:
        raise ValueError("Expected one embedded chart workbook")
    ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    with zipfile.ZipFile(io.BytesIO(parts[0].blob)) as z:
        strings = []
        if "xl/sharedStrings.xml" in z.namelist():
            strings = [
                "".join(t.text or "" for t in si.iter(ns + "t"))
                for si in ET.fromstring(z.read("xl/sharedStrings.xml"))
            ]
        sheet = ET.fromstring(z.read("xl/worksheets/sheet1.xml"))
        cells = {}
        for cell in sheet.iter(ns + "c"):
            value = cell.findtext(ns + "v")
            if value is None:
                continue
            cells[cell.get("r")] = strings[int(value)] if cell.get("t") == "s" else value

    def letter(i):
        return (letter((i - 1) // 26) if i > 26 else "") + chr(65 + (i - 1) % 26)

    for i, label in enumerate(data["labels"], 2):
        if cells.get("A" + str(i)) != label:
            raise ValueError(f"Chart workbook label mismatch at A{i}")
    for j, (name, values) in enumerate(data["values"].items(), 2):
        col = letter(j)
        if cells.get(col + "1") != name:
            raise ValueError("Chart workbook series mismatch: " + name)
        for i, expected in enumerate(values, 2):
            if not math.isclose(float(Decimal(cells[col + str(i)])), expected, rel_tol=1e-13, abs_tol=0):
                raise ValueError(f"Chart workbook value mismatch at {col}{i}")


def compare_pages(original, after, work, pairs, renderer, pdf):
    """Reuse original renders by source digest. Compare corresponding slides at identical resolution."""
    from pathlib import Path

    try:
        from PIL import Image, ImageDraw, ImageChops
    except ImportError as exc:
        raise RuntimeError(
            "Install python-pptx and Pillow for native presentation files. Missing module: "
            + str(exc.name)
        ) from exc
    import tempfile

    if not pdf or not pairs:
        return {}
    key = hashlib.sha256(original.read_bytes()).hexdigest()
    cache = work / "render-cache" / key
    cache.mkdir(exist_ok=True, parents=True)
    old = cache / (original.stem + ".pdf")
    if not old.is_file():
        with tempfile.TemporaryDirectory(dir=work) as temp:
            info = renderer(original, Path(temp), pdf_only=True)
            if not info.get("pdf_rendered"):
                raise ValueError("Source rendering unavailable")
            (Path(temp) / info["pdf_file"]).replace(old)

    def thumb(pg):
        scale = min(600 / pg.rect.width, 345 / pg.rect.height)
        pix = pg.get_pixmap(matrix=pdf.Matrix(scale, scale), alpha=False, colorspace=pdf.csRGB)
        return Image.frombytes("RGB", (pix.width, pix.height), pix.samples)

    rows = []
    result = []
    with pdf.open(str(old)) as a, pdf.open(str(after)) as b:
        for left, right, action in pairs:
            prev = thumb(a[left - 1]) if left is not None else None
            curr = thumb(b[right - 1])
            pct = None
            if prev and curr.size == prev.size:
                delta = ImageChops.difference(prev, curr)
                r, g, blue = delta.split()
                h = ImageChops.lighter(ImageChops.lighter(r, g), blue).histogram()
                pct = round(100 * sum(h[9:]) / (curr.width * curr.height), 4)
            result.append(dict(source_page=left, final_page=right, action=action, changed_percent=pct))
            rows.append((prev, curr))
        # Keep the complete per-slide comparison even for decks with many untouched pages.
        show = [
            i
            for i, item in enumerate(result)
            if item["action"] != "preserved" or item["changed_percent"] != 0
        ]
        if not show:
            show = list(range(len(rows)))
        names = []
        for start in range(0, len(show), 12):
            batch = show[start : start + 12]
            canvas = Image.new("RGB", (1250, 380 * len(batch) + 12), "#e8eef4")
            draw = ImageDraw.Draw(canvas)
            for line, i in enumerate(batch):
                it = result[i]
                for col, im in enumerate(rows[i]):
                    if im is None:
                        continue
                    x, y = 12 + col * 620, 12 + line * 380
                    label = (
                        ("Source  " + str(it["source_page"]))
                        if not col
                        else ("Final  " + str(it["final_page"]) + "     " + it["action"])
                    )
                    if col and it["changed_percent"] is not None:
                        label += "     changed pixels: " + str(it["changed_percent"]) + "%"
                    draw.text((x + 4, y), label, fill="#1b3850")
                    canvas.paste(im, (x + (600 - im.width) // 2, y + 20 + (345 - im.height) // 2))
            name = "before_after_diff" + ("_" + str(start // 12 + 1) if start else "") + ".png"
            canvas.save(work / name)
            names.append(name)
    return {"sheets": names, "pages": result, "source_sha256": key}


def _load_pymupdf():
    """Safely load PyMuPDF (`pymupdf` first, `fitz` fallback) without stdout pollution."""
    import contextlib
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


def audit_pdf_page_geometry(pg, page, n):
    """Post-render PyMuPDF geometry audit inspecting real rendered text & image bounding boxes.

    Detects text-text overlaps (line-level), text-foreground-image overlaps, out-of-page clipping,
    and dense text overflow. Writes structured metrics to `page["pdf_geometry"]` and returns
    advisory warnings (never blocks delivery).
    """
    advisories = []
    if not hasattr(pg, "rect"):
        page["pdf_geometry"] = {"available": False}
        return advisories
    pw, ph = float(pg.rect.width), float(pg.rect.height)
    if pw <= 0 or ph <= 0:
        page["pdf_geometry"] = {"available": False}
        return advisories

    pm_mod = _load_pymupdf()
    clip_kw = {"clip": pm_mod.INFINITE_RECT()} if (pm_mod is not None and hasattr(pm_mod, "INFINITE_RECT")) else {}
    try:
        raw_dict = pg.get_text("dict", flags=0, **clip_kw)
    except TypeError:
        raw_dict = pg.get_text("dict", flags=0)
    blocks = raw_dict.get("blocks", []) if isinstance(raw_dict, dict) else []

    text_boxes = []
    text_lines = []
    all_runs = []
    clipped_text = 0
    clipped_body_text = 0
    total_chars = 0

    for blk in blocks:
        if blk.get("type", 0) != 0:
            continue
        blk_spans = []
        for ln in blk.get("lines", []):
            ln_spans = [s for s in ln.get("spans", []) if str(s.get("text", "")).strip()]
            if not ln_spans:
                continue
            lx0 = min(float(s["bbox"][0]) for s in ln_spans)
            ly0 = min(float(s["bbox"][1]) for s in ln_spans)
            lx1 = max(float(s["bbox"][2]) for s in ln_spans)
            ly1 = max(float(s["bbox"][3]) for s in ln_spans)
            lsnip = re.sub(r"\s+", " ", " ".join(str(s["text"]).strip() for s in ln_spans)).strip()
            if lx1 - lx0 >= 4.0 and ly1 - ly0 >= 4.0:
                text_lines.append({"bbox": (lx0, ly0, lx1, ly1), "text": lsnip[:48]})
            blk_spans.extend(ln_spans)
        if not blk_spans:
            continue
        x0 = min(float(s["bbox"][0]) for s in blk_spans)
        y0 = min(float(s["bbox"][1]) for s in blk_spans)
        x1 = max(float(s["bbox"][2]) for s in blk_spans)
        y1 = max(float(s["bbox"][3]) for s in blk_spans)
        snippet = re.sub(r"\s+", " ", " ".join(str(s["text"]).strip() for s in blk_spans)).strip()
        total_chars += len(snippet)
        if x1 - x0 >= 4.0 and y1 - y0 >= 4.0:
            text_boxes.append({"bbox": (x0, y0, x1, y1), "text": snippet[:48]})
        for s in blk_spans:
            all_runs.append(s)
            sx0, sy0, sx1, sy1 = [float(v) for v in s["bbox"]]
            if sx0 < -4.0 or sy0 < -2.5 or sx1 > pw + 4.0 or sy1 > ph + 2.5:
                clipped_text += 1
                if not (sy1 <= ph * 0.14 or sy0 >= ph * 0.89):
                    clipped_body_text += 1

    page_area = pw * ph
    raw_img_rects = []
    try:
        for info in (pg.get_image_info(xrefs=True) or []):
            bb = info.get("bbox")
            if bb and len(bb) == 4:
                raw_img_rects.append(tuple(float(v) for v in bb))
    except Exception:
        pass
    if not raw_img_rects:
        for blk in blocks:
            if blk.get("type") == 1 and blk.get("bbox") and len(blk["bbox"]) == 4:
                raw_img_rects.append(tuple(float(v) for v in blk["bbox"]))

    fg_images = []
    clipped_images = []
    for ix0, iy0, ix1, iy1 in raw_img_rects:
        iw, ih = ix1 - ix0, iy1 - iy0
        if iw < 18.0 or ih < 18.0:
            continue
        if (iw * ih) >= 0.78 * page_area or (iw >= 0.92 * pw and ih >= 0.85 * ph):
            continue
        if iw >= 0.88 * pw and ih <= 0.20 * ph and (iy1 <= 0.22 * ph or iy0 >= 0.78 * ph):
            continue
        if any(abs(ix0 - e[0]) < 4 and abs(iy0 - e[1]) < 4 and abs(ix1 - e[2]) < 4 and abs(iy1 - e[3]) < 4 for e in fg_images):
            continue
        fg_images.append((ix0, iy0, ix1, iy1))
        if ix0 < -6.0 or iy0 < -6.0 or ix1 > pw + 6.0 or iy1 > ph + 6.0:
            clipped_images.append([round(ix0, 1), round(iy0, 1), round(ix1, 1), round(iy1, 1)])

    def _overlap(a, b):
        ox = min(a[2], b[2]) - max(a[0], b[0])
        oy = min(a[3], b[3]) - max(a[1], b[1])
        if ox <= 0 or oy <= 0:
            return 0.0, 0.0, 0.0
        return ox, oy, ox * oy

    text_overlaps = []
    for i in range(len(text_lines)):
        a = text_lines[i]
        ab = a["bbox"]
        ha = ab[3] - ab[1]
        area_a = max(1.0, (ab[2] - ab[0]) * ha)
        for j in range(i + 1, len(text_lines)):
            b = text_lines[j]
            bb = b["bbox"]
            hb = bb[3] - bb[1]
            ox, oy, inter = _overlap(ab, bb)
            if ox > 8.0 and oy > max(3.5, 0.30 * min(ha, hb)):
                area_b = max(1.0, (bb[2] - bb[0]) * hb)
                ratio = inter / min(area_a, area_b)
                if ratio >= 0.15:
                    text_overlaps.append({
                        "a": a["text"],
                        "b": b["text"],
                        "overlap_ratio": round(ratio, 3),
                    })
                    if len(text_overlaps) >= 6:
                        break
        if len(text_overlaps) >= 6:
            break

    text_image_overlaps = []
    for tb in text_boxes:
        ab = tb["bbox"]
        if ab[3] <= ph * 0.16 or ab[1] >= ph * 0.86:
            continue
        area_t = max(1.0, (ab[2] - ab[0]) * (ab[3] - ab[1]))
        for ib in fg_images:
            if ib[3] <= ph * 0.16 or ib[1] >= ph * 0.86:
                continue
            ox, oy, inter = _overlap(ab, ib)
            if ox > 10.0 and oy > 4.0 and (inter / area_t) >= 0.15:
                text_image_overlaps.append({
                    "text": tb["text"],
                    "image_bbox": [round(v, 1) for v in ib],
                    "overlap_ratio": round(inter / area_t, 3),
                })
                if len(text_image_overlaps) >= 6:
                    break
        if len(text_image_overlaps) >= 6:
            break

    text_area_sum = sum(max(0.0, (b["bbox"][2] - b["bbox"][0]) * (b["bbox"][3] - b["bbox"][1])) for b in text_boxes)
    coverage = round(min(1.0, text_area_sum / page_area), 3)
    min_pt = round(min((float(s["size"]) for s in all_runs), default=0.0), 2)
    dense_overflow = bool(
        clipped_body_text > 0
        or (coverage > 0.62 and total_chars > 900)
        or (0 < min_pt < 9.5)
    )

    page["pdf_geometry"] = {
        "available": True,
        "page_pt": [round(pw, 1), round(ph, 1)],
        "text_blocks": len(text_boxes),
        "foreground_images": len(fg_images),
        "text_overlaps": text_overlaps,
        "text_image_overlaps": text_image_overlaps,
        "clipped_text_count": clipped_text,
        "clipped_body_text_count": clipped_body_text,
        "clipped_image_count": len(clipped_images),
        "clipped_images": clipped_images[:4],
        "dense_overflow": dense_overflow,
        "text_coverage_ratio": coverage,
        "min_text_pt": min_pt,
    }

    if text_overlaps:
        advisories.append(f"p{n}: pdf_geometry text-text overlap ({len(text_overlaps)})")
    if text_image_overlaps:
        advisories.append(f"p{n}: pdf_geometry text-image overlap ({len(text_image_overlaps)})")
    if clipped_body_text > 0:
        advisories.append(f"p{n}: pdf_geometry clipped body text spans ({clipped_body_text})")
    if clipped_images:
        advisories.append(f"p{n}: pdf_geometry clipped foreground images ({len(clipped_images)})")
    if dense_overflow:
        advisories.append(f"p{n}: pdf_geometry dense overflow (coverage={coverage}, min_pt={min_pt})")
    return advisories


def summarize_pdf_geometry(pages):
    """Aggregate per-page pdf_geometry blocks into a compact deck-level summary."""
    audited = [p for p in (pages or []) if isinstance(p.get("pdf_geometry"), dict) and p["pdf_geometry"].get("available")]
    if not audited:
        return {"available": False, "pages_audited": 0}
    return {
        "available": True,
        "pages_audited": len(audited),
        "text_overlap_pages": [p["page"] for p in audited if p["pdf_geometry"].get("text_overlaps")],
        "text_image_overlap_pages": [p["page"] for p in audited if p["pdf_geometry"].get("text_image_overlaps")],
        "clipped_text_pages": [p["page"] for p in audited if p["pdf_geometry"].get("clipped_body_text_count", 0) > 0],
        "clipped_image_pages": [p["page"] for p in audited if p["pdf_geometry"].get("clipped_image_count", 0) > 0],
        "dense_overflow_pages": [p["page"] for p in audited if p["pdf_geometry"].get("dense_overflow")],
    }

