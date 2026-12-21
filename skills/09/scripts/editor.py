"""Local changes on a fixed input deck. Lookup, mutation and readback are separate."""

import sys

sys.dont_write_bytecode = True
import hashlib, io, re
import native_deck as nd
from evidence import source, format_speaker_notes


def seed(spec, decks, order):
    files = [d["source_rel"] for d in decks]
    name = order.get("starting_deck_rel") or spec.get("starting_deck_rel")
    if not name:
        choices = [f for f in files if re.search("original|source|draft|初稿|原稿|旧稿|待改", f, re.I)]
        if len(choices) == 1:
            name = choices[0]
    if (
        not name
        and len(files) == 1
        and order.get("mode") != "from_template"
        and not re.search("template|模板|母版", files[0], re.I)
    ):
        name = files[0]
    if name and order.get("mode") != "from_template":
        n = next((d["slide_count"] for d in decks if d["source_rel"] == name), None)
        spec.update(
            mode="edit_existing",
            starting_deck_rel=name,
            template_rel="",
            slide_count_target=order.get("slide_count_target", n),
            slides=[],
        )


def prepare(spec, root):
    if spec.get("mode") != "edit_existing":
        if spec.get("starting_deck_rel"):
            raise ValueError("Select edit_existing for a starting deck")
        return
    try:
        from pptx import Presentation
    except ImportError as exc:
        raise RuntimeError(
            "Install python-pptx and Pillow for native presentation files. Missing module: "
            + str(exc.name)
        ) from exc
    deck = Presentation(str(source(root, spec["starting_deck_rel"])))
    seen = set()
    n = len(deck.slides)
    for item in spec["slides"]:
        k = item.get("slide_number")
        if type(k) != int or k in seen or k < 1:
            raise ValueError(f"Invalid or repeated slide_number {k}")
        seen.add(k)
        if item.get("action") == "append":
            n += 1
            if k != n:
                raise ValueError(f"Append explicitly at page {n}")
            if item.get("patches"):
                raise ValueError("Cannot patch a new page")
            continue
        if k > len(deck.slides):
            raise ValueError(f"p{k}: outside original deck. To append use action=append")
        if item.get("action", "edit") != "edit":
            raise ValueError(f"p{k}: unsupported action")
        if not str(item.get("edit_reason", "")).strip():
            item["edit_reason"] = "Targeted academic slide revision"
        if item.get("keep_notes") and item.get("speaker_notes"):
            raise ValueError(f"p{k}: specify either keep_notes or speaker_notes")
        if any(item.get(key) for key in ("table", "transfer", "pdf_crop")):
            raise ValueError(f"p{k}: use patches for existing objects")
        item.setdefault("narrative_role", "localized_revision")
        if not item.get("speaker_notes"):
            item["keep_notes"] = True
        if item.get("image_rel"):
            item.setdefault("patches", []).append(
                {
                    "operation": "replace_image",
                    "shape_id": item.pop("image_shape_id", None),
                    "image_rel": item.pop("image_rel"),
                }
            )
        for task in item.get("patches", []):
            if "cell" in task:
                task.setdefault("operation","replace_cell")
            if type(task.get("shape_id")) != int:
                raise ValueError(f"p{k}: give an integer shape_id")
            if task.get("operation", "replace_text") in (
                "replace_text",
                "replace_cell",
                "replace_paragraphs",
            ):
                if not isinstance(task.get("new"), str):
                    raise ValueError(f"p{k}: new must be text")
            elif task["operation"] != "replace_image":
                raise ValueError(f"p{k}: unknown operation {task['operation']}")
    if not spec.get("slide_count_target"):
        spec["slide_count_target"] = n
    elif spec["slide_count_target"] != n:
        raise ValueError(f"Final slide count must be {n}")


def replace_image(sl, sh, task, root):
    try:
        from PIL import Image
        from pptx.oxml.ns import qn
    except ImportError as exc:
        raise RuntimeError(
            "Install python-pptx and Pillow for native presentation files. Missing module: "
            + str(exc.name)
        ) from exc
    if not nd.is_picture(sh) or sh.rotation:
        raise ValueError("Select an unrotated picture")
    if sh._element.xpath(".//a:blip/a:extLst") or sh._element.xpath(".//a:blip/@r:link"):
        raise ValueError("Review linked pictures or SVG fallback pairs separately")
    if any(getattr(sh, "crop_" + side) for side in ("left", "right", "top", "bottom")) and not task.get(
        "reset_crop"
    ):
        raise ValueError("Explicit reset_crop required for a cropped picture")
    blob = source(root, task["image_rel"]).read_bytes()
    with Image.open(io.BytesIO(blob)) as im:
        iw, ih = im.size
        im.verify()
    x, y, w, h = nd.bounds(sh)
    scale = min(w / iw, h / ih)
    dw, dh = round(iw * scale), round(ih * scale)
    if min(dw, dh) < 1:
        raise ValueError("Empty picture frame")
    _, rid = sl.part.get_or_add_image_part(io.BytesIO(blob))
    sh._element.xpath(".//a:blip")[0].set(qn("r:embed"), rid)
    sh.crop_left = sh.crop_top = sh.crop_right = sh.crop_bottom = 0
    sh.left, sh.top, sh.width, sh.height = x + (w - dw) // 2, y + (h - dh) // 2, dw, dh
    if hashlib.sha256(sh.image.blob).digest() != hashlib.sha256(blob).digest():
        raise ValueError("Picture replacement failed")


def fingerprint(sh):
    data = nd.describe(sh)
    from xml.etree.ElementTree import canonicalize

    data["xml_sha256"] = hashlib.sha256(canonicalize(sh._element.xml).encode()).hexdigest()
    return data


def frame(sl):
    return {s.shape_id: fingerprint(s) for s in nd.leaves(sl.shapes)}


def get_notes(sl):
    return (
        sl.notes_slide.notes_text_frame.text
        if sl.has_notes_slide and sl.notes_slide.notes_text_frame
        else ""
    )


def rewrite_paragraphs(obj, old, content):
    """Reduce a dense paragraph list in place, keeping the formatting of retained levels."""
    if not obj.has_text_frame or obj.text != old:
        raise ValueError("Provide the complete current text for this shape")
    chunks = content.split("\n")
    paras = list(obj.text_frame.paragraphs)
    if len(chunks) > len(paras) or any(not c.strip() for c in chunks):
        raise ValueError("Use one non-empty line per retained paragraph")
    for p, line in zip(paras, chunks):
        if p.text == line:
            continue
        if not p.text:
            p.text = line
        else:
            nd.edit_paragraph(p, p.text, line)
    for para in paras[len(chunks) :]:
        para._p.getparent().remove(para._p)
    if obj.text != content:
        raise ValueError("Review the target paragraph breaks")


def update(sl, item, root):
    before = frame(sl)
    prior = get_notes(sl)
    original_hash = nd.snapshot(sl)
    title = sl.shapes.title
    old_title = title.text if title is not None else ""
    targets = set()
    changes = []

    def record(sh, op, old, new):
        if old == new:
            raise ValueError("No effective change in " + op)
        targets.add(sh.shape_id)
        changes.append(
            dict(shape_id=sh.shape_id, shape_name=sh.name, operation=op, before=old, after=new)
        )

    if item.get("title"):
        if title is None:
            raise ValueError("No native title. Use shape_id for free text")
        if item["title"] != old_title:
            if not old_title:
                title.text = item["title"]
            else:
                nd.edit_runs(title, old_title, item["title"])
            record(title, "title", old_title, title.text)
    if item.get("bullets"):
        if "body_idx" not in item:
            raise ValueError("Full body edits require explicit body_idx. Prefer patches")
        obj = nd.slot(sl, item["body_idx"])
        if not obj.has_text_frame:
            raise ValueError("Body is not text")
        paras = obj.text_frame.paragraphs
        if len(paras) != len(item["bullets"]):
            raise ValueError("Keep the paragraph count for localized edits")
        old = obj.text
        for para, new in zip(paras, item["bullets"]):
            if para.text != new:
                nd.edit_paragraph(para, para.text, new)
        record(obj, "body", old, obj.text)
    for task in item.get("patches", []):
        sh = nd.shape_by_id(sl, task["shape_id"])
        op = task.get("operation", "replace_text")
        if item.get("title") and title is not None and sh.shape_id == title.shape_id:
            raise ValueError("Choose one way to revise the title")
        if task.get("expected_name") and sh.name != task["expected_name"]:
            raise ValueError("shape_id/name mismatch")
        if op == "replace_image":
            old = fingerprint(sh)
            replace_image(sl, sh, task, root)
            record(sh, op, old, fingerprint(sh))
            changes[-1]["image_rel"] = task["image_rel"]
        elif op == "replace_paragraphs":
            rewrite_paragraphs(sh, task["old"], task["new"])
            record(sh, op, task["old"], sh.text)
        else:
            obj = sh
            if op == "replace_cell":
                r, c = task["cell"]
                if not sh.has_table or any(type(v) != int or v < 0 for v in (r, c)):
                    raise ValueError("Expected a table and zero-based [row,column]")
                obj = sh.table.cell(r, c)
                if obj.is_spanned:
                    raise ValueError("Select merge origin")
            elif not sh.has_text_frame:
                raise ValueError("Select a text shape")
            old = obj.text
            nd.edit_runs(obj, task["old"], task["new"])
            record(sh, op, old, obj.text)
            if op == "replace_cell":
                changes[-1]["cell"] = task["cell"]
            if task.get("source"):
                changes[-1]["record_source"] = task["source"]
    if item.get("chart"):
        sh = nd.shape_by_id(sl, item["chart"]["shape_id"])
        if not sh.has_chart or len(sh.chart.plots) != 1:
            raise ValueError("Select one simple category chart")
        patch = nd.patch(sl, {"chart": item["chart"]}, root)[0]
        record(sh, "replace_chart_data", patch["before_chart"], patch["after_chart"])
        changes[-1]["source"] = patch["source"]
    if item.get("speaker_notes"):
        new = format_speaker_notes(item["speaker_notes"])
        if prior != new:
            sl.notes_slide.notes_text_frame.text = new
            changes.append(dict(operation="notes", before=prior, after=new))
    if not changes:
        raise ValueError("No edit applied. Remove unchanged slides from slides[]")
    after = frame(sl)
    if set(before) != set(after) or any(before[i] != after[i] for i in before.keys() - targets):
        raise ValueError("Collateral object change")
    return dict(
        slide_number=item["slide_number"],
        action="localized_update",
        reason=item["edit_reason"],
        before_title=old_title,
        after_title=title.text if title is not None else "",
        before_sha256=original_hash,
        after_sha256=nd.snapshot(sl),
        operations=changes,
        untouched_shape_ids=sorted(before.keys() - targets),
        notes_preserved=get_notes(sl) == prior,
    )


def build(prs, spec, root, add_page):
    records = []
    for item in spec["slides"]:
        n = item["slide_number"]
        try:
            if item.get("action") == "append":
                rec = add_page(prs, item, n, spec, root)
                rec["action"] = "added_slide"
            else:
                rec = update(prs.slides[n - 1], item, root)
            records.append(rec)
        except Exception as e:
            raise ValueError(f"p{n}: {e}") from e
    return records


def review(doc, spec, root, records):
    if spec["mode"] != "edit_existing":
        return
    try:
        from pptx import Presentation
    except ImportError as exc:
        raise RuntimeError(
            "Install python-pptx and Pillow for native presentation files. Missing module: "
            + str(exc.name)
        ) from exc
    old = Presentation(str(source(root, spec["starting_deck_rel"])))
    for rec in records:
        if rec["action"] != "localized_update":
            continue
        n = rec["slide_number"]
        sl = doc.slides[n - 1]
        if nd.snapshot(sl) != rec["after_sha256"]:
            raise ValueError(f"p{n}: changed after save")
        before, after = frame(old.slides[n - 1]), frame(sl)
        if any(before[k] != after[k] for k in rec["untouched_shape_ids"]):
            raise ValueError(f"p{n}: unrequested change on reload")
        for change in rec["operations"]:
            if change["operation"] == "replace_chart_data":
                sh = nd.shape_by_id(sl, change["shape_id"])
                nd.verify_workbook(sh, change["source"])
                change["workbook_verified"] = True
                change["reopened_match"] = nd.read_chart(sh) == change["after"]
            elif change["operation"] == "replace_image":
                sh = nd.shape_by_id(sl, change["shape_id"])
                image_record = fingerprint(sh)
                change["reopened_match"] = all(
                    image_record.get(k) == change["after"].get(k)
                    for k in ("image_sha256","crop","emu")
                ) and image_record.get("image_sha256") == hashlib.sha256(source(root,change["image_rel"]).read_bytes()).hexdigest()
            elif change["operation"] == "notes":
                change["reopened_match"] = get_notes(sl) == change["after"]
            elif change["operation"] in ("title","body"):
                change["reopened_match"] = nd.shape_by_id(sl,change["shape_id"]).text == change["after"]
        # A later edit to the same text or table cell supersedes the intermediate
        # value. Check the last value on disk and every transition leading to it.
        expected = {}
        for op in reversed(rec["operations"]):
            if op["operation"] not in ("replace_cell", "replace_text", "replace_paragraphs"):
                continue
            key = (op["shape_id"], tuple(op.get("cell", ())))
            if key not in expected:
                shape = nd.shape_by_id(sl, op["shape_id"])
                obj = shape.table.cell(*op["cell"]) if "cell" in op else shape
                expected[key] = (obj.text, True)
            value, verified = expected[key]
            op["reopened_match"] = verified and value == op["after"]
            expected[key] = (op["before"], op["reopened_match"])
        rec["patches"] = [
            dict(op) for op in rec["operations"]
            if op["operation"] in ("replace_cell", "replace_text", "replace_paragraphs",
                                   "replace_chart_data", "replace_image")
        ]
        rec["reopened_verified"] = all(a.get("reopened_match") is True for a in rec["operations"])
