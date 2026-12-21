#!/usr/bin/env python3
"""Targeted v4.1.0 tests for academic-slide-editor:
1. Full local edits (replace_cell, replace_paragraphs, replace_image, replace_text) WITHOUT source_anchors
   apply cleanly (NOT withheld!), keep untouched slides XML-identical, and return status == 'completed'
   with NO '待复核稿' prefix.
2. PyMuPDF post-render PDF geometry audit catches real text-text, text-image, and clipped-image issues,
   returns clean zero-issue metrics on clean pages, and safely no-ops when unavailable.
3. from_template mode & output_contract auto-resolution.
"""

from __future__ import annotations

import sys
sys.dont_write_bytecode = True

import contextlib
import io
import json
import pathlib
import tempfile
import unittest

SKILL_DIR = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SKILL_DIR / "scripts"))

import native_deck as nd
import ppt_engine as engine

try:
    from pptx import Presentation
    from PIL import Image
except ImportError as exc:
    raise RuntimeError("Install python-pptx and Pillow to run native presentation tests.") from exc


def _read_json(p: pathlib.Path) -> dict:
    return json.loads(p.read_text(encoding="utf-8"))


class TestV4AcademicSlideEditor(unittest.TestCase):
    def test_all_edit_ops_without_source_anchors_apply_and_complete(self):
        from fixture import create

        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            inp, work, out = root / "in", root / "work", root / "out"
            spec = create(inp, True)
            # Remove all source_anchors AND omit edit_reason to test real-world agent spec ergonomics
            for sl in spec["slides"]:
                sl.pop("source_anchors", None)
                sl.pop("edit_reason", None)
            # Add replace_paragraphs on slide 1? Slide 2 has table + chart, slide 1 has rich text + image, slide 3 untouched
            args = [
                "--case", str(inp / "case.json"),
                "--input", str(inp),
                "--work", str(work),
                "--output", str(out),
            ]
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(engine.main(["init", *args]), 0)
            sp = work / "plan.json"
            sp.write_text(json.dumps(spec), encoding="utf-8")
            with contextlib.redirect_stdout(io.StringIO()):
                rc = engine.main([
                    "build", *args, "--spec", str(sp),
                    "--index", str(work / "material-index.json"), "--no-preview",
                ])
            self.assertEqual(rc, 0)

            res = _read_json(out / "result.json")
            val = _read_json(out / "validation.json")
            pa = _read_json(out / "page-audit.json")
            csm = _read_json(out / "claim-source-map.json")

            self.assertEqual(res["status"], "completed")
            self.assertNotIn("待复核稿", str(res.get("summary", "")))
            self.assertTrue(val["passed"])
            self.assertEqual(val["withheld_pages"], [])
            self.assertIn(val["status"], ("PASS", "PASS_WITH_WARNINGS"))
            self.assertTrue(any(entry.get("anchor_status") == "unverified_warning" for entry in csm))

            before = Presentation(str(inp / "starting.pptx"))
            after = Presentation(str(out / "final.pptx"))
            # Slide 1: rich-text updated & image replaced
            self.assertIn("93.6%", after.slides[0].shapes[1].text)
            self.assertEqual(after.slides[0].shapes[-1].image.blob, (inp / "revision.png").read_bytes())
            # Slide 2: table cell & chart updated
            self.assertEqual(after.slides[1].shapes[1].table.cell(2, 1).text, "85%")
            self.assertEqual(list(after.slides[1].shapes[2].chart.series[0].values), [61, 85])
            # Slide 3: completely untouched XML hash identical!
            self.assertEqual(nd.snapshot(after.slides[2]), nd.snapshot(before.slides[2]))
            self.assertTrue(pa["pages"][2]["untouched_xml"])

    def test_replace_paragraphs_without_anchors_completes(self):
        from fixture import create

        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            inp, work, out = root / "in", root / "work", root / "out"
            create(inp, True)
            p = inp / "starting.pptx"
            doc = Presentation(str(p))
            body = doc.slides[2].shapes[1]
            body.text = "Dense line one.\nDense line two.\nDense line three."
            body_id = body.shape_id
            doc.save(str(p))

            args = [
                "--case", str(inp / "case.json"),
                "--input", str(inp),
                "--work", str(work),
                "--output", str(out),
            ]
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(engine.main(["init", *args]), 0)
            spec = {
                "case_id": "FIXTURE",
                "mode": "edit_existing",
                "starting_deck_rel": "starting.pptx",
                "slides": [
                    {
                        "slide_number": 3,
                        "patches": [
                            {
                                "shape_id": body_id,
                                "operation": "replace_paragraphs",
                                "old": "Dense line one.\nDense line two.\nDense line three.",
                                "new": "Concise point one.\nConcise point two.",
                            }
                        ],
                    }
                ],
            }
            sp = work / "plan.json"
            sp.write_text(json.dumps(spec), encoding="utf-8")
            with contextlib.redirect_stdout(io.StringIO()):
                rc = engine.main([
                    "build", *args, "--spec", str(sp),
                    "--index", str(work / "material-index.json"), "--no-preview",
                ])
            self.assertEqual(rc, 0)
            res = _read_json(out / "result.json")
            self.assertEqual(res["status"], "completed")
            after = Presentation(str(out / "final.pptx"))
            self.assertEqual(after.slides[2].shapes[1].text, "Concise point one.\nConcise point two.")
            # Slides 1 and 2 untouched!
            pa = _read_json(out / "page-audit.json")
            self.assertTrue(pa["pages"][0]["untouched_xml"])
            self.assertTrue(pa["pages"][1]["untouched_xml"])

    def test_pymupdf_pdf_geometry_audit_clean_and_defective_pages(self):
        pm = nd._load_pymupdf()
        self.assertIsNotNone(pm)
        doc = pm.open()
        img_buf = io.BytesIO()
        Image.new("RGB", (200, 140), (40, 100, 140)).save(img_buf, format="PNG")

        # Clean page
        p1 = doc.new_page(width=960, height=540)
        p1.insert_textbox(pm.Rect(40, 30, 880, 90), "Revised Baseline Recovery Reaches 93.6%", fontsize=24)
        p1.insert_textbox(pm.Rect(40, 150, 440, 400), "Key update one.\nKey update two.", fontsize=16)
        p1.insert_image(pm.Rect(500, 150, 860, 400), stream=img_buf.getvalue())
        d1 = {"page": 1}
        self.assertEqual(nd.audit_pdf_page_geometry(p1, d1, 1), [])
        self.assertTrue(d1["pdf_geometry"]["available"])
        self.assertEqual(d1["pdf_geometry"]["text_overlaps"], [])
        self.assertEqual(d1["pdf_geometry"]["clipped_image_count"], 0)

        # Colliding & clipped page
        p2 = doc.new_page(width=960, height=540)
        p2.insert_textbox(pm.Rect(80, 180, 460, 290), "Edited block alpha\nSecond line alpha", fontsize=16)
        p2.insert_textbox(pm.Rect(95, 192, 475, 302), "Colliding block beta\nSecond line beta", fontsize=16)
        p2.insert_image(pm.Rect(85, 185, 420, 330), stream=img_buf.getvalue())
        p2.insert_image(pm.Rect(840, 200, 1010, 360), stream=img_buf.getvalue())
        d2 = {"page": 2}
        w2 = nd.audit_pdf_page_geometry(p2, d2, 2)
        self.assertTrue(d2["pdf_geometry"]["text_overlaps"], d2["pdf_geometry"])
        self.assertTrue(d2["pdf_geometry"]["text_image_overlaps"], d2["pdf_geometry"])
        self.assertGreaterEqual(d2["pdf_geometry"]["clipped_image_count"], 1)
        self.assertTrue(len(w2) >= 3, w2)

        summary = nd.summarize_pdf_geometry([d1, d2])
        self.assertEqual(summary["pages_audited"], 2)
        self.assertEqual(summary["text_overlap_pages"], [2])
        self.assertEqual(summary["clipped_image_pages"], [2])
        doc.close()

        # Graceful no-op
        d3 = {"page": 3}
        self.assertEqual(nd.audit_pdf_page_geometry(object(), d3, 3), [])
        self.assertFalse(d3["pdf_geometry"]["available"])


if __name__ == "__main__":
    unittest.main()
