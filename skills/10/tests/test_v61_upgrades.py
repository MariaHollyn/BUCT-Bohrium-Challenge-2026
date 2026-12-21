#!/usr/bin/env python3
"""v6.1.0 surgical polish tests for slide-template-adapter:
1. Non-invasive clean-slide guards: Mode B corner-badge 2D band, fit_inherited_slots <=3pt tolerance,
   and micro-refit zero shrinking when minor glyph overhang <=3.5pt stays inside slide margins.
2. Zero-config Mode A (`from_template` + `slides: []`) preserves exact slide count, speaker notes,
   native chart + embedded workbook, merged table, cropped image, and template_xml_changed == [].
3. Minimal/non-standard templates (picture-only layout, layout_name-only Mode B) + absent LibreOffice/PyMuPDF
   with --skip-preview complete cleanly with status == "completed" and zero false preview warnings.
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
    from PIL import Image
    from pptx import Presentation
    from pptx.chart.data import CategoryChartData
    from pptx.enum.chart import XL_CHART_TYPE
    from pptx.util import Inches, Pt
    HAS_PPTX = True
except ImportError:
    HAS_PPTX = False


def _make_png() -> bytes:
    im = Image.new("RGB", (140, 90), (40, 120, 190))
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return buf.getvalue()


@unittest.skipUnless(HAS_PPTX, "python-pptx/Pillow required")
class TestV61SlideTemplateAdapter(unittest.TestCase):
    def test_clean_slide_non_invasive_fit_mode_b_and_micro_refit(self) -> None:
        # 1) fit_inherited_slots ignores <=3pt edge-band padding jitter on clean placeholders inside page bounds
        prs = Presentation()
        prs.slide_width, prs.slide_height = Inches(10.0), Inches(7.5)
        sl = prs.slides.add_slide(prs.slide_layouts[1])
        sl.shapes.title.left, sl.shapes.title.top = Inches(0.5), Inches(0.5)
        sl.shapes.title.width, sl.shapes.title.height = Inches(7.0), Inches(0.9)
        sl.placeholders[1].left, sl.placeholders[1].top = Inches(0.5), Inches(1.6)
        sl.placeholders[1].width, sl.placeholders[1].height = Inches(7.0), Inches(5.0)
        targets = {p.placeholder_format.idx: p for p in sl.placeholders if adapter.role(p) not in (13, 15, 16)}
        before_title = nd.bounds(sl.shapes.title)
        # Band grazes title top by only 2pt (25400 EMU) -> must NOT shift/shrink!
        changed = adapter.fit_inherited_slots(prs, targets, band=(int(Inches(0.5)) + 25400, int(Inches(7.0))))
        self.assertEqual(changed, {})
        self.assertEqual(nd.bounds(sl.shapes.title), before_title)

        # 2) Mode B add_page uses 2D _effective_band_for_slots so corner badges never move clean placeholders
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            prs2 = Presentation()
            prs2.slide_width, prs2.slide_height = Inches(10.0), Inches(7.5)
            lay = prs2.slide_layouts[1]
            lay.placeholders[0].left, lay.placeholders[0].top = Inches(0.5), Inches(0.4)
            lay.placeholders[0].width, lay.placeholders[0].height = Inches(7.0), Inches(0.9)
            partname = str(lay.part.partname)
            corner_probe = {
                "available": True,
                "layouts": {
                    partname: {
                        "top_emu": int(Inches(1.2)),
                        "bottom_emu": int(Inches(6.3)),
                        "edge_lines": [
                            {"text": "CONF", "edge": "top", "box_emu": [int(Inches(8.3)), int(Inches(0.2)), int(Inches(1.3)), int(Inches(1.0))]},
                        ],
                    }
                },
            }
            engine.add_page(
                prs2,
                {"slide_number": 1, "layout_index": 1, "title": "Mode B Clean", "bullets": ["Point A"]},
                1,
                {"mode": "from_template", "template_rel": "t.pptx", "slides": [{}]},
                root,
                edge_probe=corner_probe,
            )
            self.assertEqual(prs2.slides[0].shapes.title.top, Inches(0.4))

        # 3) _measure_frame_glyphs treats minor 2.4pt metric descender overhang inside margins as "within"
        # Single character glyph box protruding 2.4pt below box bottom (d=100.0 -> gy1=102.4), well inside page (540pt)
        glyphs = [(20.0, 82.0, 28.0, 102.4, 18.0)]
        meas = geometry._measure_frame_glyphs("a", glyphs, ["a"], "a", [16.0, 76.0, 200.0, 100.0], 11.0, 720.0, 540.0)
        self.assertEqual(meas["state"], "within")

    def test_zero_config_empty_slides_preserves_all_native_objects_and_zero_template_drift(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            inp, work, out = root / "in", root / "work", root / "out"
            inp.mkdir()

            tpl = Presentation()
            tpl.slide_width, tpl.slide_height = Inches(13.333), Inches(7.5)
            tpl.save(str(inp / "target_tpl.pptx"))

            src = Presentation()
            src.slide_width, src.slide_height = Inches(10.0), Inches(7.5)
            s1 = src.slides.add_slide(src.slide_layouts[1])
            s1.shapes.title.text = "Slide One Overview"
            s1.placeholders[1].text = "Key baseline finding"
            pic = s1.shapes.add_picture(io.BytesIO(_make_png()), Inches(5.5), Inches(2.0), Inches(3.8), Inches(2.5))
            pic.crop_right = 0.15
            s1.notes_slide.notes_text_frame.text = "Speaker notes slide 1 exact."

            s2 = src.slides.add_slide(src.slide_layouts[5])
            s2.shapes.title.text = "Slide Two Quantitative"
            cd = CategoryChartData()
            cd.categories = ["A", "B"]
            cd.add_series("Score", (71.5, 89.2))
            s2.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, Inches(0.6), Inches(1.8), Inches(4.5), Inches(3.8), cd)
            tbl = s2.shapes.add_table(2, 2, Inches(5.4), Inches(1.8), Inches(4.0), Inches(1.8)).table
            tbl.cell(0, 0).merge(tbl.cell(0, 1))
            tbl.cell(0, 0).text = "Merged Banner"
            tbl.cell(1, 0).text = "A"
            tbl.cell(1, 1).text = "71.5%"
            s2.notes_slide.notes_text_frame.text = "Speaker notes slide 2 exact."
            src.save(str(inp / "source_deck.pptx"))

            (inp / "case.json").write_text(
                json.dumps({"case_id": "V61-EMPTY-SLIDES", "output_contract": {"required_files": ["result.json"]}}),
                encoding="utf-8",
            )
            args = ["--case", str(inp / "case.json"), "--input", str(inp), "--work", str(work), "--output", str(out)]
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(engine.main(["init", *args]), 0)

            spec = {
                "case_id": "V61-EMPTY-SLIDES",
                "mode": "from_template",
                "template_rel": "target_tpl.pptx",
                "starting_deck_rel": "source_deck.pptx",
                "slides": [],
            }
            sp = work / "deck-spec.json"
            sp.write_text(json.dumps(spec), encoding="utf-8")
            with (
                patch.object(engine, "_find_soffice", return_value=None),
                patch.object(engine, "try_import_pymupdf", return_value=None),
                patch.object(geometry, "_load_pymupdf", return_value=None),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                rc = engine.main(["build", *args, "--spec", str(sp), "--index", str(work / "material-index.json"), "--skip-preview"])
            self.assertEqual(rc, 0)

            res = json.loads((out / "result.json").read_text(encoding="utf-8"))
            ta = json.loads((out / "template-adaptation-audit.json").read_text(encoding="utf-8"))
            val = json.loads((out / "validation.json").read_text(encoding="utf-8"))
            self.assertEqual(res["status"], "completed")
            self.assertEqual(ta["template_xml_changed"], [])
            self.assertFalse(any("PDF preview unavailable" in w for w in val.get("warnings", [])))

            out_prs = Presentation(str(out / res["primary_pptx"]))
            self.assertEqual(len(out_prs.slides), 2)
            self.assertEqual(out_prs.slides[0].notes_slide.notes_text_frame.text, "Speaker notes slide 1 exact.")
            self.assertEqual(out_prs.slides[1].notes_slide.notes_text_frame.text, "Speaker notes slide 2 exact.")
            out_pic = next(s for s in out_prs.slides[0].shapes if nd.is_picture(s))
            self.assertAlmostEqual(out_pic.crop_right, 0.15, places=3)
            out_chart = next(s for s in out_prs.slides[1].shapes if s.has_chart)
            self.assertEqual(list(out_chart.chart.series[0].values), [71.5, 89.2])
            nd.verify_workbook(out_chart, {"labels": ["A", "B"], "values": {"Score": [71.5, 89.2]}})
            out_tbl = next(s.table for s in out_prs.slides[1].shapes if s.has_table)
            self.assertTrue(out_tbl.cell(0, 0).is_merge_origin)

    def test_minimal_nonstandard_layout_picture_only_and_layout_name_lookup(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            inp, work, out = root / "in", root / "work", root / "out"
            inp.mkdir()

            # Non-standard template: slide_layouts[8] is "Picture with Caption" (has Picture placeholder type=18)
            tpl = Presentation()
            tpl.save(str(inp / "nonstd_tpl.pptx"))

            # Test Mode B layout_name resolution without layout_index
            lay, li = nd.select_layout(tpl, {"layout_name": tpl.slide_layouts[5].name}, 1)
            self.assertEqual(li, 5)
            self.assertEqual(lay.name, tpl.slide_layouts[5].name)

            # Test Mode A migrating 2 text shapes onto a layout that only has 1 Picture placeholder + 1 Title
            src = Presentation()
            s1 = src.slides.add_slide(src.slide_layouts[5])
            s1.shapes.title.text = "Nonstandard Layout Test"
            tb = s1.shapes.add_textbox(Inches(0.8), Inches(2.0), Inches(4.0), Inches(1.5))
            tb.text = "Free text block migrating cleanly"
            src.save(str(inp / "src_text.pptx"))

            # Remove text placeholder from layout 8 in memory to simulate picture-only layout
            pic_only_tpl = Presentation()
            lay8 = pic_only_tpl.slide_layouts[8]
            for ph in list(lay8.placeholders):
                if adapter.role(ph) in (2, 4, 7):
                    ph._element.getparent().remove(ph._element)
            pic_only_tpl.save(str(inp / "pic_only_tpl.pptx"))

            (inp / "case.json").write_text(
                json.dumps({"case_id": "V61-NONSTD", "output_contract": {"required_files": ["result.json"]}}),
                encoding="utf-8",
            )
            args = ["--case", str(inp / "case.json"), "--input", str(inp), "--work", str(work), "--output", str(out)]
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(engine.main(["init", *args]), 0)

            spec = {
                "case_id": "V61-NONSTD",
                "mode": "from_template",
                "template_rel": "pic_only_tpl.pptx",
                "starting_deck_rel": "src_text.pptx",
                "slides": [{"slide_number": 1, "source_slide": 1, "layout_index": 8}],
            }
            sp = work / "deck-spec.json"
            sp.write_text(json.dumps(spec), encoding="utf-8")
            with contextlib.redirect_stdout(io.StringIO()):
                rc = engine.main(["build", *args, "--spec", str(sp), "--index", str(work / "material-index.json"), "--no-preview"])
            self.assertEqual(rc, 0)
            res = json.loads((out / "result.json").read_text(encoding="utf-8"))
            self.assertEqual(res["status"], "completed")


if __name__ == "__main__":
    unittest.main()
