#!/usr/bin/env python3
"""v6.0.0 regression & adversarial tests for slide-template-adapter:
1. Clean-template zero-perturbation: non-overlapping corner header/footer badges never move native placeholders.
2. Card/group/blipFill/txStyles contrast guard: never invert dark text on a white card shape or inside a group card.
3. 16:9 -> 4:3 narrow-canvas migration with internal slide hyperlinks, merged tables, cropped images, charts, notes,
   harmless spec metadata keys, and strict template_xml_changed == [].
4. Minimal/no-LibreOffice + no-PyMuPDF fallback, malformed template probe safety, and error-revert in micro-refit.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import contextlib
import hashlib
import io
import json
import pathlib
import tempfile
import unittest
from unittest.mock import patch

SKILL_DIR = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SKILL_DIR / "scripts"))

import adapter
import geometry
import native_deck as nd
import ppt_engine as engine

try:
    from lxml import etree
    from PIL import Image
    from pptx import Presentation
    from pptx.chart.data import CategoryChartData
    from pptx.dml.color import RGBColor
    from pptx.enum.chart import XL_CHART_TYPE
    from pptx.enum.shapes import MSO_SHAPE
    from pptx.opc.constants import RELATIONSHIP_TYPE as RT
    from pptx.util import Inches, Pt
    HAS_PPTX = True
except ImportError:
    HAS_PPTX = False


def _make_png() -> bytes:
    im = Image.new("RGB", (120, 80), (45, 110, 185))
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


@unittest.skipUnless(HAS_PPTX, "python-pptx/Pillow required")
class TestV6SlideTemplateAdapterUpgrades(unittest.TestCase):
    def test_clean_template_corner_badge_never_perturbs_fitting_placeholders(self) -> None:
        prs = Presentation()
        prs.slide_width, prs.slide_height = Inches(10.0), Inches(7.5)
        sl = prs.slides.add_slide(prs.slide_layouts[1])
        # Narrow title & body placeholders sitting strictly in x=0.5..7.5 in
        sl.shapes.title.left, sl.shapes.title.top = Inches(0.5), Inches(0.4)
        sl.shapes.title.width, sl.shapes.title.height = Inches(7.0), Inches(0.9)
        sl.placeholders[1].left, sl.placeholders[1].top = Inches(0.5), Inches(1.6)
        sl.placeholders[1].width, sl.placeholders[1].height = Inches(7.0), Inches(5.0)

        before_title = nd.bounds(sl.shapes.title)
        before_body = nd.bounds(sl.placeholders[1])
        partname = str(sl.slide_layout.part.partname)

        # PDF edge probe reports a top-right corner logo badge at x=8.2..9.6 in (ZERO horizontal overlap!)
        corner_probe = {
            "available": True,
            "state": "measured",
            "layouts": {
                partname: {
                    "top_emu": int(Inches(1.2)),
                    "bottom_emu": int(Inches(6.3)),
                    "edge_lines": [
                        {
                            "text": "ICML 2026",
                            "edge": "top",
                            "box_emu": [int(Inches(8.2)), int(Inches(0.2)), int(Inches(1.4)), int(Inches(1.0))],
                        },
                        {
                            "text": "12",
                            "edge": "bottom",
                            "box_emu": [int(Inches(8.8)), int(Inches(6.3)), int(Inches(0.7)), int(Inches(0.6))],
                        },
                    ],
                }
            },
        }
        _, _, previous = adapter.arrange(prs, sl, [], sl.shapes.title, {}, edge_probe=corner_probe)
        self.assertEqual(previous, {}, "Non-overlapping corner badges must NOT perturb clean placeholders")
        self.assertEqual(nd.bounds(sl.shapes.title), before_title)
        self.assertEqual(nd.bounds(sl.placeholders[1]), before_body)

    def test_contrast_guard_protects_enclosing_card_group_card_and_blipfill(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            inp, work, out = root / "in", root / "work", root / "out"
            inp.mkdir()

            # Dark target template (#0B1F3A)
            tpl = Presentation()
            tpl.slide_width, tpl.slide_height = Inches(13.333), Inches(7.5)
            bg = tpl.slide_masters[0].background
            bg.fill.solid()
            bg.fill.fore_color.rgb = RGBColor(0x0B, 0x1F, 0x3A)
            tpl.save(str(inp / "dark_tpl.pptx"))

            # Source deck with:
            # 1) Dark text directly on canvas (MUST flip to white)
            # 2) Separate white card rectangle + transparent dark textbox on top (MUST stay dark!)
            # 3) GroupShape containing white card rectangle + transparent dark textbox on top (MUST stay dark!)
            src = Presentation()
            src.slide_width, src.slide_height = Inches(10.0), Inches(7.5)
            s1 = src.slides.add_slide(src.slide_layouts[5])
            s1.shapes.title.text = "Dark Backdrop Contrast Guard"
            for r in s1.shapes.title.text_frame.paragraphs[0].runs:
                r.font.color.rgb = RGBColor(0x11, 0x11, 0x11)

            raw_tb = s1.shapes.add_textbox(Inches(0.5), Inches(1.5), Inches(3.2), Inches(1.2))
            r_raw = raw_tb.text_frame.paragraphs[0].add_run()
            r_raw.text = "Direct canvas black text"
            r_raw.font.size = Pt(16)
            r_raw.font.color.rgb = RGBColor(0x11, 0x11, 0x11)

            # Separate white card rectangle behind transparent textbox
            bg_card = s1.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(0.5), Inches(3.2), Inches(4.0), Inches(2.0))
            bg_card.fill.solid()
            bg_card.fill.fore_color.rgb = RGBColor(0xFF, 0xFF, 0xFF)
            card_tb = s1.shapes.add_textbox(Inches(0.7), Inches(3.4), Inches(3.6), Inches(1.5))
            r_card = card_tb.text_frame.paragraphs[0].add_run()
            r_card.text = "Dark text on separate white card"
            r_card.font.size = Pt(16)
            r_card.font.color.rgb = RGBColor(0x11, 0x11, 0x11)

            # Group containing white card + transparent dark textbox
            grp = s1.shapes.add_group_shape()
            g_rect = grp.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(5.0), Inches(3.2), Inches(4.2), Inches(2.0))
            g_rect.fill.solid()
            g_rect.fill.fore_color.rgb = RGBColor(0xF8, 0xFA, 0xFC)
            g_tb = grp.shapes.add_textbox(Inches(5.2), Inches(3.4), Inches(3.8), Inches(1.5))
            r_grp = g_tb.text_frame.paragraphs[0].add_run()
            r_grp.text = "Dark text inside grouped white card"
            r_grp.font.size = Pt(16)
            r_grp.font.color.rgb = RGBColor(0x11, 0x11, 0x11)

            src.save(str(inp / "source.pptx"))
            (inp / "case.json").write_text(
                json.dumps({"case_id": "V6-CONTRAST", "output_contract": {"required_files": ["result.json"]}}),
                encoding="utf-8",
            )
            args = ["--case", str(inp / "case.json"), "--input", str(inp), "--work", str(work), "--output", str(out)]
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(engine.main(["init", *args]), 0)

            spec = {
                "case_id": "V6-CONTRAST",
                "mode": "adapt_existing",
                "template_rel": "dark_tpl.pptx",
                "starting_deck_rel": "source.pptx",
                "slides": [],
            }
            sp = work / "deck-spec.json"
            sp.write_text(json.dumps(spec), encoding="utf-8")
            with contextlib.redirect_stdout(io.StringIO()):
                rc = engine.main(["build", *args, "--spec", str(sp), "--index", str(work / "material-index.json"), "--no-preview"])
            self.assertEqual(rc, 0)

            res = json.loads((out / "result.json").read_text(encoding="utf-8"))
            out_prs = Presentation(str(out / res["primary_pptx"]))
            out_sl = out_prs.slides[0]
            by_txt = {sh.text.strip(): sh for sh in nd.leaves(out_sl.shapes) if sh.has_text_frame and sh.text.strip()}
            self.assertEqual(str(by_txt["Direct canvas black text"].text_frame.paragraphs[0].runs[0].font.color.rgb), "FFFFFF")
            self.assertEqual(str(by_txt["Dark text on separate white card"].text_frame.paragraphs[0].runs[0].font.color.rgb), "111111")
            self.assertEqual(str(by_txt["Dark text inside grouped white card"].text_frame.paragraphs[0].runs[0].font.color.rgb), "111111")

            # Verify blipFill (image background) returns None and never blindly flips text
            bg_prs = Presentation()
            bsl = bg_prs.slides.add_slide(bg_prs.slide_layouts[6])
            cSld = bsl._element.find("{http://schemas.openxmlformats.org/presentationml/2006/main}cSld")
            bg_el = etree.Element("{http://schemas.openxmlformats.org/presentationml/2006/main}bg")
            bgPr = etree.SubElement(bg_el, "{http://schemas.openxmlformats.org/presentationml/2006/main}bgPr")
            etree.SubElement(bgPr, "{http://schemas.openxmlformats.org/drawingml/2006/main}blipFill")
            cSld.insert(0, bg_el)
            self.assertIsNone(adapter._resolve_slide_bg_rgb(bsl, adapter._theme_color_map(bsl)))

    def test_16_9_to_4_3_migration_with_internal_link_chart_merged_table_crop_and_zero_template_drift(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            inp, work, out = root / "in", root / "work", root / "out"
            inp.mkdir()

            # 4:3 target template
            tpl = Presentation()
            tpl.slide_width, tpl.slide_height = Inches(10.0), Inches(7.5)
            tpl.save(str(inp / "target_4x3_template.pptx"))

            # 16:9 source deck with chart, merged table, cropped image, speaker notes, and internal slide hyperlink
            src = Presentation()
            src.slide_width, src.slide_height = Inches(13.333), Inches(7.5)
            s1 = src.slides.add_slide(src.slide_layouts[5])
            s1.shapes.title.text = "Overview (Jump to Results)"
            tb = s1.shapes.add_textbox(Inches(0.8), Inches(1.8), Inches(5.0), Inches(1.5))
            r = tb.text_frame.paragraphs[0].add_run()
            r.text = "See Slide 2 results"
            pic = s1.shapes.add_picture(io.BytesIO(_make_png()), Inches(6.5), Inches(1.8), Inches(5.0), Inches(3.2))
            pic.crop_left = 0.12
            s1.notes_slide.notes_text_frame.text = "Keep slide 1 speaker notes verbatim."

            s2 = src.slides.add_slide(src.slide_layouts[5])
            s2.shapes.title.text = "Quantitative Results"
            # Add internal slide hyperlink from slide 1 textbox to slide 2
            rid = s1.part.relate_to(s2.part, RT.SLIDE)
            rPr = r._r.get_or_add_rPr()
            hl = etree.SubElement(rPr, "{http://schemas.openxmlformats.org/drawingml/2006/main}hlinkClick")
            hl.set("{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id", rid)
            hl.set("action", "ppaction://hlinksldjump")

            cd = CategoryChartData()
            cd.categories = ["Ctrl", "New"]
            cd.add_series("Rate", (62.0, 88.4))
            s2.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, Inches(0.8), Inches(1.8), Inches(5.5), Inches(4.0), cd)
            tbl_sh = s2.shapes.add_table(2, 2, Inches(6.8), Inches(1.8), Inches(5.2), Inches(2.0))
            tbl_sh.table.cell(0, 0).merge(tbl_sh.table.cell(0, 1))
            tbl_sh.table.cell(0, 0).text = "Merged Summary Header"
            tbl_sh.table.cell(1, 0).text = "Ctrl"
            tbl_sh.table.cell(1, 1).text = "88.4%"
            s2.notes_slide.notes_text_frame.text = "Keep slide 2 speaker notes verbatim."

            src.save(str(inp / "starting_16x9.pptx"))
            (inp / "case.json").write_text(
                json.dumps({"case_id": "V6-MIGRATE", "output_contract": {"required_files": ["result.json"]}}),
                encoding="utf-8",
            )
            args = ["--case", str(inp / "case.json"), "--input", str(inp), "--work", str(work), "--output", str(out)]
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(engine.main(["init", *args]), 0)

            # Include harmless planning metadata keys (edit_reason, verified_metrics) -> must NOT crash prepare()!
            spec = {
                "case_id": "V6-MIGRATE",
                "mode": "from_template",
                "template_rel": "target_4x3_template.pptx",
                "starting_deck_rel": "starting_16x9.pptx",
                "slides": [
                    {"slide_number": 1, "source_slide": 1, "edit_reason": "Migrate overview cleanly"},
                    {"slide_number": 2, "source_slide": 2, "verified_metrics": ["88.4%"]},
                ],
            }
            sp = work / "deck-spec.json"
            sp.write_text(json.dumps(spec), encoding="utf-8")

            # Run under no-LibreOffice + no-PyMuPDF fallback too!
            with (
                patch.object(engine, "_find_soffice", return_value=None),
                patch.object(engine, "try_import_pymupdf", return_value=None),
                patch.object(geometry, "_load_pymupdf", return_value=None),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                rc = engine.main(["build", *args, "--spec", str(sp), "--index", str(work / "material-index.json")])
            self.assertEqual(rc, 0)

            res = json.loads((out / "result.json").read_text(encoding="utf-8"))
            ta = json.loads((out / "template-adaptation-audit.json").read_text(encoding="utf-8"))
            self.assertEqual(res["status"], "completed")
            self.assertEqual(ta["template_xml_changed"], [])
            self.assertEqual(ta["edge_band_probe"]["state"], "xml_fallback")
            self.assertEqual(ta["micro_refit"]["state"], "skipped_no_pdf")
            self.assertIn("font_substitution_audit", ta)

            out_prs = Presentation(str(out / res["primary_pptx"]))
            self.assertEqual(out_prs.slide_width, Inches(10.0))
            self.assertEqual(out_prs.slides[0].notes_slide.notes_text_frame.text, "Keep slide 1 speaker notes verbatim.")
            self.assertEqual(out_prs.slides[1].notes_slide.notes_text_frame.text, "Keep slide 2 speaker notes verbatim.")
            pic_out = next(s for s in out_prs.slides[0].shapes if nd.is_picture(s))
            self.assertAlmostEqual(pic_out.crop_left, 0.12, places=3)
            tbl_out = next(s.table for s in out_prs.slides[1].shapes if s.has_table)
            self.assertTrue(tbl_out.cell(0, 0).is_merge_origin)
            chart_out = next(s for s in out_prs.slides[1].shapes if s.has_chart)
            self.assertEqual(list(chart_out.chart.series[0].values), [62.0, 88.4])

    def test_malformed_template_probe_and_micro_refit_error_revert(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            bad_tpl = root / "corrupt.pptx"
            bad_tpl.write_bytes(b"not a real pptx zip")
            probe = geometry.probe_template_edge_bands(bad_tpl, [(0, 0)], lambda p, d, pdf_only=True: {})
            self.assertFalse(probe["available"])
            self.assertEqual(probe["state"], "xml_fallback")

            # Micro-refit reverts cleanly on unexpected exception during measurement/render
            out_dir, work_dir = root / "out", root / "work"
            out_dir.mkdir()
            work_dir.mkdir()
            prs = Presentation()
            sl = prs.slides.add_slide(prs.slide_layouts[5])
            sl.shapes.title.text = "Safe Revert Slide"
            pptx_p = out_dir / "safe.pptx"
            prs.save(str(pptx_p))
            before_sha = hashlib.sha256(pptx_p.read_bytes()).hexdigest()
            fake_pdf = out_dir / "safe.pdf"
            fake_pdf.write_bytes(b"%PDF-1.4\n%%EOF\n")
            prev = {"pdf_rendered": True, "pdf_file": fake_pdf.name, "png_previews": [], "status": "pdf_rendered"}

            def boom(*a, **kw):
                raise RuntimeError("simulated renderer crash")

            with patch.object(geometry, "measure_text_box_bounds", side_effect=boom):
                rep, returned_prev = geometry.single_pass_micro_refit(
                    pptx_p, out_dir, prev, {"slides": []}, [], work_dir, boom
                )
            self.assertTrue(rep["reverted"])
            self.assertEqual(rep["state"], "reverted")
            self.assertEqual(hashlib.sha256(pptx_p.read_bytes()).hexdigest(), before_sha)
            self.assertEqual(returned_prev, prev)


if __name__ == "__main__":
    unittest.main()
