#!/usr/bin/env python3
"""Targeted v4.1.1 tests for slide-template-adapter:
1. Mode A slides:[] full-deck 4:3 -> 16:9 AND narrow-canvas + bannered template migration:
   images stay 0 inches out-of-bounds, banner-safe, master XML unchanged, status == 'completed',
   NO '待复核稿' prefix, zero slide_count_target mismatch.
2. Mode B (paper/data onto template_rel without starting_deck_rel): succeeds cleanly with
   status == 'completed', preserves target master/layouts & footers, handles narrow/bannered template.
3. PyMuPDF post-render PDF geometry audit (clean + colliding/clipped + graceful no-op) wired into
   both page-audit.json and template-adaptation-audit.json.
"""

from __future__ import annotations

import sys
sys.dont_write_bytecode = True

import contextlib
import copy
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
    from pptx.dml.color import RGBColor
    from pptx.enum.shapes import MSO_SHAPE
    from pptx.util import Inches, Pt
    from PIL import Image
except ImportError as exc:
    raise RuntimeError("Install python-pptx and Pillow to run native presentation tests.") from exc


def _read_json(p: pathlib.Path) -> dict:
    return json.loads(p.read_text(encoding="utf-8"))


def _add_master_banner(where, y_in, h_in, width_in, label="Conference Header Banner"):
    helper = Presentation()
    donor = helper.slides.add_slide(helper.slide_layouts[6])
    sh = donor.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, Inches(y_in), Inches(width_in), Inches(h_in))
    sh.fill.solid()
    sh.fill.fore_color.rgb = RGBColor.from_string("0D4750")
    sh.line.fill.background()
    sh.text = label
    sh.text_frame.paragraphs[0].runs[0].font.size = Pt(14)
    xml = copy.deepcopy(sh._element)
    next_id = max((x.shape_id for x in where.shapes), default=1) + 1
    xml.xpath("./p:nvSpPr/p:cNvPr")[0].set("id", str(next_id))
    where.shapes._spTree.insert_element_before(xml, "p:extLst")


class TestV4SlideTemplateAdapter(unittest.TestCase):
    def test_mode_a_empty_slides_4x3_to_16x9_and_narrow_banner_zero_oob(self):
        from fixture import create

        for scenario, src_dim, tpl_dim, add_banners in [
            ("4x3_to_16x9", (10.0, 7.5), (13.333, 7.5), False),
            ("16x9_to_narrow_banner", (13.333, 7.5), (6.5, 9.0), True),
        ]:
            with self.subTest(scenario=scenario), tempfile.TemporaryDirectory() as td:
                root = pathlib.Path(td)
                inp, work, out = root / "in", root / "work", root / "out"
                create(inp, False)
                src_p = inp / "starting.pptx"
                tpl_p = inp / "template.pptx"
                src_doc = Presentation(str(src_p))
                src_doc.slide_width, src_doc.slide_height = Inches(src_dim[0]), Inches(src_dim[1])
                src_doc.save(str(src_p))

                tpl_doc = Presentation(str(tpl_p))
                tpl_doc.slide_width, tpl_doc.slide_height = Inches(tpl_dim[0]), Inches(tpl_dim[1])
                if add_banners:
                    _add_master_banner(tpl_doc.slide_masters[0], 0.0, 0.75, tpl_dim[0], "Top Banner")
                    _add_master_banner(tpl_doc.slide_masters[0], tpl_dim[1] - 0.70, 0.70, tpl_dim[0], "Bottom Footer")
                tpl_doc.save(str(tpl_p))

                args = [
                    "--case", str(inp / "case.json"),
                    "--input", str(inp),
                    "--work", str(work),
                    "--output", str(out),
                ]
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(engine.main(["init", *args]), 0)

                # slides: [] zero-config migration with intentionally stale slide_count_target=6!
                spec = {
                    "case_id": "FIXTURE",
                    "mode": "from_template",
                    "starting_deck_rel": "starting.pptx",
                    "template_rel": "template.pptx",
                    "slide_count_target": 6,
                    "slides": [],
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
                val = _read_json(out / "validation.json")
                ta = _read_json(out / "template-adaptation-audit.json")
                pa = _read_json(out / "page-audit.json")

                self.assertEqual(res["status"], "completed")
                self.assertNotIn("待复核稿", str(res.get("summary", "")))
                self.assertTrue(val["passed"])
                self.assertEqual(val["withheld_pages"], [])
                self.assertEqual(ta["template_xml_changed"], [])
                self.assertIn("pdf_geometry_summary", ta)
                self.assertEqual(pa["template_parts_changed"], [])

                deck = Presentation(str(out / "final.pptx"))
                self.assertEqual(len(deck.slides), 3)
                W, H = deck.slide_width, deck.slide_height
                for sidx, sl in enumerate(deck.slides, 1):
                    for sh in sl.shapes:
                        if nd.is_picture(sh):
                            self.assertGreaterEqual(sh.left, 0, f"{scenario} p{sidx} left < 0")
                            self.assertGreaterEqual(sh.top, 0, f"{scenario} p{sidx} top < 0")
                            self.assertLessEqual(sh.left + sh.width, W + 2, f"{scenario} p{sidx} right OOB")
                            self.assertLessEqual(sh.top + sh.height, H + 2, f"{scenario} p{sidx} bottom OOB")
                        if add_banners and (sh.has_text_frame and sh.text.strip() or nd.is_picture(sh)):
                            self.assertGreaterEqual(sh.top, Inches(0.75) - 2, f"{scenario} p{sidx} hits top banner")
                            self.assertLessEqual(sh.top + sh.height, Inches(tpl_dim[1] - 0.70) + 2, f"{scenario} p{sidx} hits bottom banner")

    def test_mode_b_paper_to_template_without_starting_deck_completes(self):
        from fixture import create

        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            inp, work, out = root / "in", root / "work", root / "out"
            create(inp, False)
            tpl_p = inp / "template.pptx"
            tpl_doc = Presentation(str(tpl_p))
            tpl_doc.slide_width, tpl_doc.slide_height = Inches(7.0), Inches(9.0)
            _add_master_banner(tpl_doc.slide_masters[0], 0.0, 0.70, 7.0, "Symposium Banner")
            tpl_doc.save(str(tpl_p))

            args = [
                "--case", str(inp / "case.json"),
                "--input", str(inp),
                "--work", str(work),
                "--output", str(out),
            ]
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(engine.main(["init", *args]), 0)

            # Mode B: omit starting_deck_rel, omit source_anchors on slide 2 -> STILL status == "completed"!
            spec = {
                "case_id": "FIXTURE",
                "mode": "from_template",
                "template_rel": "template.pptx",
                "slide_count_target": 2,
                "slides": [
                    {
                        "slide_number": 1,
                        "layout_index": 1,
                        "narrative_role": "findings",
                        "title": "Baseline Recovery Reaches 93.6%",
                        "bullets": ["Recovery improved to 93.6% and new yield reached 85%."],
                        "table": {"source_rel": "chart.csv", "columns": ["Method", "Rate"]},
                        "speaker_notes": "Explain baseline recovery and new method yield.",
                        "source_anchors": [
                            {"source_rel": "source.md", "locator": "Update", "quote": "Recovery 93.6% at baseline. New yield 85%."}
                        ],
                    },
                    {
                        "slide_number": 2,
                        "layout_index": 1,
                        "title": "Next Steps Without Explicit Anchor",
                        "bullets": ["Pilot testing planned for next quarter."],
                    },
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
            ta = _read_json(out / "template-adaptation-audit.json")
            self.assertEqual(res["status"], "completed")
            self.assertNotIn("待复核稿", str(res.get("summary", "")))
            self.assertEqual(ta["template_xml_changed"], [])
            deck = Presentation(str(out / "final.pptx"))
            self.assertEqual(len(deck.slides), 2)
            # Title on narrow bannered template was pulled below top banner and inside canvas!
            self.assertGreaterEqual(deck.slides[0].shapes.title.top, Inches(0.70))
            self.assertLessEqual(deck.slides[0].shapes.title.left + deck.slides[0].shapes.title.width, deck.slide_width)

    def test_pymupdf_pdf_geometry_audit_clean_and_defective_pages(self):
        pm = nd._load_pymupdf()
        self.assertIsNotNone(pm)
        doc = pm.open()
        img_buf = io.BytesIO()
        Image.new("RGB", (200, 140), (20, 80, 130)).save(img_buf, format="PNG")

        p1 = doc.new_page(width=960, height=540)
        p1.insert_textbox(pm.Rect(40, 30, 880, 90), "Adapted Slide Title Clean", fontsize=24)
        p1.insert_textbox(pm.Rect(40, 150, 440, 400), "Migrated content one.\nMigrated content two.", fontsize=16)
        p1.insert_image(pm.Rect(500, 150, 860, 400), stream=img_buf.getvalue())
        d1 = {"page": 1}
        self.assertEqual(nd.audit_pdf_page_geometry(p1, d1, 1), [])
        self.assertTrue(d1["pdf_geometry"]["available"])

        p2 = doc.new_page(width=960, height=540)
        p2.insert_textbox(pm.Rect(80, 180, 460, 290), "Adapted block one\nLine two", fontsize=16)
        p2.insert_textbox(pm.Rect(95, 192, 475, 302), "Overlapping block two\nLine two", fontsize=16)
        p2.insert_image(pm.Rect(85, 185, 420, 330), stream=img_buf.getvalue())
        p2.insert_image(pm.Rect(840, 200, 1020, 360), stream=img_buf.getvalue())
        d2 = {"page": 2}
        w2 = nd.audit_pdf_page_geometry(p2, d2, 2)
        self.assertTrue(d2["pdf_geometry"]["text_overlaps"])
        self.assertTrue(d2["pdf_geometry"]["text_image_overlaps"])
        self.assertGreaterEqual(d2["pdf_geometry"]["clipped_image_count"], 1)
        self.assertTrue(len(w2) >= 3, w2)

        summary = nd.summarize_pdf_geometry([d1, d2])
        self.assertEqual(summary["pages_audited"], 2)
        self.assertEqual(summary["text_overlap_pages"], [2])
        doc.close()

        d3 = {"page": 3}
        self.assertEqual(nd.audit_pdf_page_geometry(object(), d3, 3), [])
        self.assertFalse(d3["pdf_geometry"]["available"])


if __name__ == "__main__":
    unittest.main()
