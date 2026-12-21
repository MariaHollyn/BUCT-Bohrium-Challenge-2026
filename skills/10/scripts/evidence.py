"""Ground slide claims in explicit sources, page fragments and table cells."""

import sys

sys.dont_write_bytecode = True
import csv, hashlib, math, re, unicodedata


def source(root, rel):
    p = (root / rel).resolve()
    if not p.is_relative_to(root.resolve()) or not p.is_file():
        raise ValueError("source unavailable: " + str(rel))
    return p


def norm(x):
    return re.sub(
        r"\s+", " ", unicodedata.normalize("NFC", str(x)).replace("\u00ad", "").replace("−", "-")
    ).strip()


def deck_text(path):
    import contextlib, sys

    try:
        with contextlib.redirect_stdout(sys.stderr):
            from pptx import Presentation
    except ImportError as exc:
        raise RuntimeError("Install the required package for this operation: " + str(exc.name)) from exc
    pages = []
    for n, page in enumerate(Presentation(str(path)).slides, 1):
        chunks = [f"[Slide {n}]"]
        from native_deck import leaves

        for sh in leaves(page.shapes):
            if sh.has_text_frame:
                chunks.append(sh.text)
            if sh.has_table:
                chunks.extend(" | ".join(c.text for c in row.cells) for row in sh.table.rows)
            if sh.has_chart:
                for series in sh.chart.series:
                    chunks.append(str(series.name) + " " + " ".join(map(str, series.values)))
        if page.has_notes_slide and page.notes_slide.notes_text_frame:
            chunks.append(page.notes_slide.notes_text_frame.text)
        pages.append("\n".join(chunks))
    return "\n\n".join(pages)


def locate(text, a):
    q = norm(a.get("quote", ""))
    loc = str(a.get("locator", "")).strip()
    if not q or not loc:
        raise ValueError("need quote and locator")
    lines = text.splitlines()
    first, last = 0, len(lines)
    number = a.get("page") or a.get("slide")
    m = re.match(r"(?:p(?:age)?\.?|slide|第)\s*(\d+)(?:页|\b)", loc, re.I)
    if number is not None and m and int(m[1]) != int(number):
        raise ValueError("page and locator disagree")
    if a.get("slide") is not None and a.get("page") is not None:
        raise ValueError("use exactly one kind of page locator")
    if number is None and m:
        number = int(m[1])
    pages = [
        (j, int(v[1]))
        for j, line in enumerate(lines)
        if (v := re.fullmatch(r"\[(?:Page|Slide) (\d+)\]", line.strip()))
    ]
    row = re.fullmatch(r"(?:L|lines?\s*|rows?\s*)(\d+)(?:[-–:](?:L)?(\d+))?", loc, re.I)
    heads = [
        (j, line.lstrip("# ").strip()) for j, line in enumerate(lines) if re.match(r"^#{1,6}\s+", line)
    ]
    if number is not None:
        match = [j for j, p in pages if p == int(number)]
        if not match:
            raise ValueError(f"unknown page or slide {number}")
        first = match[0] + 1
        last = next((j for j, _ in pages if j >= first), last)
    elif row:
        first, last = int(row[1]) - 1, int(row[2] or row[1])
        if first < 0 or last <= first or last > len(lines):
            raise ValueError("invalid line span")
    elif heads:
        match = [j for j, title in heads if norm(title).casefold() == loc.casefold()]
        if len(match) != 1:
            raise ValueError("use unique Markdown heading or Lx-Ly: " + loc)
        first = match[0]
        depth = len(lines[first]) - len(lines[first].lstrip("#"))
        last = next(
            (j for j, _ in heads if j > first and len(lines[j]) - len(lines[j].lstrip("#")) <= depth),
            last,
        )
    elif pages:
        raise ValueError("include physical page or slide number")
    else:
        raise ValueError("use numbered lines for plain text")
    region = "\n".join(lines[first:last])
    # Preserve physical line numbers while resolving discretionary end-of-line hyphens.
    if q not in norm(region) and re.search(r"(?<=[a-z])-\s*\n(?=[a-z])", region):
        unwrapped = re.sub(r"(?<=[a-z])-\s*\n(?=[a-z])", "", region)
        if q in norm(unwrapped):
            if norm(unwrapped).count(q) > 1:
                raise ValueError("ambiguous quotation")
            for j in range(first, last):
                for k in range(j, min(last, j + 20)):
                    merged = norm(re.sub(r"(?<=[a-z])-\s*\n(?=[a-z])", "", "\n".join(lines[j : k + 1])))
                    if q in merged and q not in norm(
                        re.sub(r"(?<=[a-z])-\s*\n(?=[a-z])", "", "\n".join(lines[j + 1 : k + 1]))
                    ):
                        return {
                            "source": a["source_rel"],
                            "locator": loc,
                            "lines": [j + 1, k + 1],
                            "quote": q,
                            "context": q,
                            "dehyphenated": True,
                        }
            raise ValueError("use a shorter quote")
    compact = norm(region)
    if q not in compact:
        raise ValueError("quote not found at " + loc)
    if compact.count(q) > 1:
        raise ValueError("ambiguous quotation; narrow the locator")
    pos = compact.index(q)
    cursor = 0
    start = end = first
    for j in range(first, last):
        chunk = norm(lines[j])
        if not chunk:
            continue
        if cursor <= pos < cursor + len(chunk):
            start = j
        if cursor + len(chunk) >= pos + len(q):
            end = j
            break
        cursor += len(chunk) + 1
    end = max(start, end)
    # Only the matched paragraph in a named section; a physical page alone is not a numeric citation.
    context = norm("\n".join(lines[start : end + 1])) if end - start < 5 else q
    if len(context) > 1200 or q not in context:
        context = q
    return {
        "source": a["source_rel"],
        "locator": loc,
        "lines": [start + 1, end + 1],
        "quote": q,
        "context": context,
    }


# Keep compound units intact, so a changed denominator cannot pass on matching numerators.
NUM = re.compile(
    r"(?<![A-Za-z0-9_])([+\-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:[eE][+-]?\d+)?)\s*((?:%|‰|°C|°F|µg|μg|mg|kg|km|mL|μL|µL|[fpnuμµmkMGT]?(?:W|V|A|Pa|J|Hz|Ω|mol|M)|mV|kPa|MPa|ms|min|nm|mm|cm|GHz|MHz|kHz|Hz|mA|mol|ppm|mmol|mM|μM|µM|g|h|s|L|V|K|C|m|W|Pa|d|years?|stations?)(?:/(?:[μµumk]?g|[μµum]?L|m[lL]|mol|m[²³]?|s|min|d|h|yr|km[²³]?))?)?(?![a-zA-Z0-9_])"
)

STAGING_NUM_RE = re.compile(
    r"(?:"
    r"\b(?:slide|slides|page|pages|step|steps|part|parts|point|points|section|sections|phase|phases|stage|stages|question|q)\s*#?\d+(?:\.\d+)*(?:\s*[-–]\s*\d+)?\b"
    r"|\b\d+(?:\.\d+)?\s*(?:seconds?|secs?|minutes?|mins?)\b"
    r"|第\s*\d+\s*[页步节条题点阶段]"
    r"|\d+\s*(?:秒|分钟)"
    r")",
    re.I,
)

STRUCTURAL_REF_RE = re.compile(
    r"(?:"
    r"\b(?:fig(?:ure)?s?\.?|tab(?:le)?s?\.?|eq(?:uation)?s?\.?|sec(?:tion)?s?\.?|slide|step|phase|stage|part|appendix|panel|q)\s*#?[A-Za-z]?\d+(?:\.\d+)*[a-z]?\b"
    r"|(?:图|表|式|公式|第)\s*\d+(?:\.\d+)*\s*[页步节条题点]?"
    r")",
    re.I,
)


def strip_structural_refs(text):
    return STRUCTURAL_REF_RE.sub(" ", str(text or ""))


def format_speaker_notes(raw):
    if isinstance(raw, dict):
        parts = []
        for k, label in (("transition", "Transition"), ("emphasis", "Emphasis"), ("backup", "Backup")):
            v = str(raw.get(k) or "").strip()
            if v:
                parts.append(f"{label}: {v}")
        extra = str(raw.get("text") or raw.get("notes") or "").strip()
        if extra:
            parts.append(extra)
        return " | ".join(parts)
    return str(raw or "").strip()


def strip_staging_numbers(note_text):
    return STAGING_NUM_RE.sub(" ", str(note_text or ""))


def notes_jaccard(bullets, notes_text):
    b_toks = set(re.findall(r"[A-Za-z0-9]+|[\u4e00-\u9fff]", " ".join(bullets or []).lower()))
    n_toks = set(re.findall(r"[A-Za-z0-9]+|[\u4e00-\u9fff]", str(notes_text or "").lower()))
    if len(b_toks) < 6 or not n_toks:
        return 0.0
    return round(len(b_toks & n_toks) / float(len(b_toks | n_toks)), 3)


def quantities(text):
    out = []
    for line in str(text).splitlines():
        # Scientific publishers group thousands with spaces.
        val = re.sub(
            r"(?<![\d.])(\d{1,3})(?:[ \u2009\u202f\u00a0]\d{3})+(?!\d)",
            lambda m: re.sub(r"\s", "", m[0]),
            norm(line),
        )
        for n, u in NUM.findall(val):
            out.append((n.replace(",", ""), u.replace("µ", "μ")))
    return out


def chart_rows(root, cfg):
    f = source(root, cfg["source_rel"])
    with f.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream, delimiter="\t" if f.suffix.lower() == ".tsv" else ",")
        cols = reader.fieldnames or []
        if len(set(cols)) != len(cols):
            raise ValueError("ambiguous CSV headers")
        rows = list(reader)
        if any(None in row or None in row.values() for row in rows):
            raise ValueError("CSV row width mismatch")
    key = cfg["category"]
    keys = cfg["series"]
    if (
        not isinstance(keys, list)
        or not keys
        or len(set(keys)) != len(keys)
        or not all(k in cols for k in [key, *keys])
    ):
        raise ValueError("invalid chart columns")
    if key in keys:
        raise ValueError("category cannot also be a data series")
    labels = [r[key].strip() for r in rows]
    if not labels or len(set(labels)) != len(labels) or not all(labels):
        raise ValueError("category keys must be unique and nonempty")

    def number(token):
        from decimal import Decimal

        v = float(token)
        if v == 0 and Decimal(token) != 0:
            raise ValueError("chart underflow; rescale with declared units")
        return v

    values = {k: [number(r[k]) for r in rows] for k in keys}
    if not all(math.isfinite(x) for col in values.values() for x in col):
        raise ValueError("non-finite chart value")
    return {
        "source": cfg["source_rel"],
        "sha256": hashlib.sha256(f.read_bytes()).hexdigest(),
        "category": key,
        "labels": labels,
        "values": values,
        "rows": [2, len(rows) + 1],
    }


def check_slide(slide, texts, root):
    anchors = slide.get("source_anchors") or []
    if not anchors:
        raise ValueError("no anchor")
    spans = []
    for a in anchors:
        if not isinstance(a, dict) or not a.get("source_rel"):
            raise ValueError("empty source")
        rel = a["source_rel"]
        if rel not in texts:
            raise ValueError("cannot read source text: " + rel)
        spans.append(locate(texts[rel], a))
    crop = slide.get("pdf_crop")
    if crop:
        if not slide.get("caption") or not any(
            a["source_rel"] == crop["source_rel"] and a.get("page") == crop["page"] for a in anchors
        ):
            raise ValueError("PDF crop requires caption and explicit same-page anchor")
    rows = chart_rows(root, slide["chart"]) if slide.get("chart") else None
    values = [quantities(x["context"]) for x in spans]
    notes_str = format_speaker_notes(slide.get("speaker_notes", ""))
    tbl_cells = []
    if isinstance(slide.get("table"), dict) and not slide["table"].get("source_rel"):
        tbl_cells.extend(str(h) for h in slide["table"].get("headers", []))
        for row in slide["table"].get("rows", []):
            if isinstance(row, list):
                tbl_cells.extend(str(c) for c in row)
    body = [
        slide.get("title", ""),
        *slide.get("bullets", []),
        slide.get("caption", ""),
        notes_str,
        *tbl_cells,
    ]
    body.extend(p["new"] for p in slide.get("patches", []) if "new" in p)
    # Strip pure structural references (Fig. 2, Table 1, Section 3) & speaker-note pacing markers before numeric grounding
    claim_sources = [
        strip_structural_refs(slide.get("title", "")),
        *[strip_structural_refs(b) for b in slide.get("bullets", [])],
        strip_structural_refs(slide.get("caption", "")),
        strip_structural_refs(strip_staging_numbers(notes_str)),
        *tbl_cells,
    ]
    claim_sources.extend(p["new"] for p in slide.get("patches", []) if "new" in p)
    claims = quantities("\n".join(claim_sources))
    for m in slide.get("verified_metrics", []):
        claims += quantities(m)

    # One matching number cannot justify reversing a threshold.
    def inequalities(line):
        line = norm(line).replace("<=", "≤").replace(">=", "≥")
        for m in NUM.finditer(line):
            prefix = line[: m.start()].rstrip()
            if prefix.endswith(("<", ">", "≤", "≥")):
                yield prefix[-1], m[1].replace(",", ""), (m[2] or "").replace("µ", "μ")

    cited_limits = {v for sp in spans for v in inequalities(sp["context"])}
    for line in body:
        for limit in inequalities(line):
            if limit not in cited_limits:
                raise ValueError("unsupported threshold direction: " + "".join(limit))
    matched = []
    for num, unit in dict.fromkeys(claims):
        where = [
            j + 1
            for j, v in enumerate(values)
            if any(n == num and (not unit or u == unit) for n, u in v)
        ]
        if not where:
            raise ValueError("unsupported number or unit at cited lines: " + num + unit)
        matched.append({"value": num, "unit": unit, "anchor_ids": where})
    links = []
    for link in slide.get("claim_links", []):
        phrase = norm(link["text"])
        pos = link["anchor"]
        if type(pos) != int or not 1 <= pos <= len(spans):
            raise ValueError("invalid linked anchor")
        if not phrase or not any(phrase in norm(v) for v in body):
            raise ValueError("claim missing from slide: " + phrase)
        cited = spans[pos - 1]["quote"]
        if not set(inequalities(phrase)) <= set(inequalities(cited)):
            raise ValueError("threshold not supported by linked quote")
        if not quantities(phrase) or not all(v in quantities(cited) for v in quantities(phrase)):
            raise ValueError("linked number or unit not in specified quote: " + phrase)
        links.append(dict(text=phrase, anchor=pos))
    if rows:
        seen_cells = set()
        for b in slide["chart"].get("evidence", []):
            ident = (b["series"], b["label"])
            if ident in seen_cells:
                raise ValueError("duplicate chart evidence binding")
            seen_cells.add(ident)
            value = rows["values"][b["series"]][rows["labels"].index(b["label"])]
            pos = b["anchor"]
            if (
                type(pos) != int
                or not 1 <= pos <= len(spans)
                or not any(
                    float(n) == value and u == b["unit"] for n, u in quantities(spans[pos - 1]["quote"])
                )
            ):
                raise ValueError("chart cell differs from its source quote")
            links.append(dict(cell=[b["series"], b["label"]], anchor=pos, value=value))
        if slide["chart"].get("require_all_cells") and len(seen_cells) != len(rows["labels"]) * len(
            rows["values"]
        ):
            raise ValueError("missing chart evidence binding")
    if slide.get("seconds") is not None and (
        not math.isfinite(float(slide["seconds"])) or float(slide["seconds"]) <= 0
    ):
        raise ValueError("seconds must be positive")
    return {
        "slide": slide.get("slide_number"),
        "anchors": spans,
        "metrics": matched,
        "links": links,
        "chart": rows,
        "crop": crop,
    }
