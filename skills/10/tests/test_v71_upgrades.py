import io
import json
import pathlib
import subprocess
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True

SKILL_ROOT = pathlib.Path(__file__).resolve().parents[1]
SCRIPTS = SKILL_ROOT / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))


def _png_bytes(color=(35, 90, 150), size=(260, 180)) -> bytes:
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="PNG")
    return buf.getvalue()


class TestSlideTemplateAdapterV71(unittest.TestCase):
    def test_cover_layout_hybrid_placeholder_dark_table_and_reports(self):
        from pptx import Presentation
        from pptx.dml.color import RGBColor
        from pptx.util import Inches, Pt

        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            inp, work, out = root / "in", root / "work", root / "out"
            inp.mkdir(); work.mkdir(); out.mkdir()

            # Dark target template with Title Slide (0), Title and Content (1), Two Content (3)
            tmpl = Presentation()
            tmpl.slide_width = Inches(10.0)
            tmpl.slide_height = Inches(7.5)
            bg = tmpl.slide_masters[0].background.fill
            bg.solid()
            bg.fore_color.rgb = RGBColor(0x0F, 0x17, 0x2A)
            tmpl.save(str(inp / "dark_target.pptx"))

            # Source 16:9 deck: Slide 1 = Cover (Title + Subtitle), Slide 2 = 3 objects (bullets + fig + caption), Slide 3 = transparent table
            src = Presentation()
            src.slide_width = Inches(13.333)
            src.slide_height = Inches(7.5)
            s1 = src.slides.add_slide(src.slide_layouts[0])
            s1.shapes.title.text = "Catalysis Breakthrough"
            s1.placeholders[1].text = "BUCT Research Group · 2026"

            s2 = src.slides.add_slide(src.slide_layouts[3])
            s2.shapes.title.text = "Three Objects Overflow"
            s2.placeholders[1].text = "Key mechanism bullet one\nKey mechanism bullet two"
            fig_p = inp / "fig.png"
            fig_p.write_bytes(_png_bytes())
            s2.shapes.add_picture(str(fig_p), Inches(6.5), Inches(1.8), Inches(4.5), Inches(3.0))
            cap = s2.shapes.add_textbox(Inches(6.5), Inches(5.0), Inches(4.5), Inches(0.8))
            cap.text_frame.text = "Figure 1: Conversion vs temperature"

            s3 = src.slides.add_slide(src.slide_layouts[1])
            s3.shapes.title.text = "Transparent Table"
            gf = s3.shapes.add_table(2, 2, Inches(1.0), Inches(2.0), Inches(8.0), Inches(1.6))
            for r in gf.table.rows:
                for c in r.cells:
                    # remove explicit fill to create transparent cell with dark text
                    tcPr = c._tc.get_or_add_tcPr()
                    for ch in list(tcPr):
                        if ch.tag.endswith(("solidFill", "gradFill")):
                            tcPr.remove(ch)
                    p = c.text_frame.paragraphs[0]
                    run = p.add_run()
                    run.text = "Metric 94.2%"
                    run.font.size = Pt(14)
                    run.font.color.rgb = RGBColor(0x11, 0x18, 0x27)
            src.save(str(inp / "starting.pptx"))
            (inp / "case.json").write_text(json.dumps({"case_id": "V71_ADAPT"}), encoding="utf-8")

            engine = SCRIPTS / "ppt_engine.py"
            r_init = subprocess.run(
                [sys.executable, "-B", str(engine), "init", "--case", str(inp / "case.json"),
                 "--input", str(inp), "--work", str(work), "--output", str(out)],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(r_init.returncode, 0, r_init.stdout + r_init.stderr)

            spec = {
                "case_id": "V71_ADAPT",
                "mode": "from_template",
                "template_rel": "dark_target.pptx",
                "starting_deck_rel": "starting.pptx",
                "slides": [],
            }
            (work / "deck-spec.json").write_text(json.dumps(spec, ensure_ascii=False, indent=2), encoding="utf-8")
            r_build = subprocess.run(
                [sys.executable, "-B", str(engine), "build", "--spec", str(work / "deck-spec.json"),
                 "--index", str(work / "material-index.json"), "--case", str(inp / "case.json"),
                 "--input", str(inp), "--work", str(work), "--output", str(out), "--no-preview"],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(r_build.returncode, 0, r_build.stdout + r_build.stderr)
            self.assertTrue((out / "presentation.pptx").is_file())
            self.assertTrue((out / "template-adaptation-report.md").is_file())
            self.assertTrue((out / "evidence-map.md").is_file())
            self.assertTrue((out / "evidence-map.csv").is_file())

            audit = json.loads((out / "template-adaptation-audit.json").read_text(encoding="utf-8"))
            self.assertEqual(audit["template_xml_changed"], [])
            # 1) Cover slide selected Title Slide (subtitle layout) instead of Title and Content!
            self.assertEqual(audit["pages"][0]["layout"], "Title Slide")
            # 2) Batch consistency & active font substitution fields present
            self.assertIn("batch_consistency", audit)
            self.assertGreater(audit["batch_consistency"]["placeholder_inheritance_rate"], 0.4)
            self.assertIn("active_declared_fonts", audit["font_substitution_audit"])
            # 3) Slide 2 has zero ghost empty content placeholders
            reopened = Presentation(str(out / "presentation.pptx"))
            empty_content_phs = [
                p for p in reopened.slides[1].placeholders
                if int(p.placeholder_format.type) in (2, 4, 7, 18) and (not p.has_text_frame or not p.text.strip())
            ]
            self.assertEqual(empty_content_phs, [])
            # 4) Slide 3 transparent table text was adapted to light color on dark background!
            tbl_sh = next(s for s in reopened.slides[2].shapes if s.has_table)
            cell_rgb = tbl_sh.table.cell(0, 0).text_frame.paragraphs[0].runs[0].font.color.rgb
            self.assertEqual(tuple(cell_rgb), (255, 255, 255))

    def test_mode_b_tall_header_band_and_dark_contrast(self):
        from pptx import Presentation
        from pptx.dml.color import RGBColor
        from pptx.util import Inches, Pt

        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            inp, work, out = root / "in", root / "work", root / "out"
            inp.mkdir(); work.mkdir(); out.mkdir()

            # Template with tall full-width header banner (top 1.4 in of slide) on layout 3
            tmpl = Presentation()
            tmpl.slide_width = Inches(10.0)
            tmpl.slide_height = Inches(7.5)
            tmp_s = tmpl.slides.add_slide(tmpl.slide_layouts[1])
            hdr = tmp_s.shapes.add_textbox(Inches(0.0), Inches(0.0), Inches(10.0), Inches(1.4))
            hdr.text_frame.text = "CONFERENCE HEADER BANNER"
            hdr.text_frame.paragraphs[0].font.size = Pt(18)
            from copy import deepcopy
            tmpl.slide_layouts[3].shapes._spTree.append(deepcopy(hdr._element))
            # remove temporary slide so template stays clean
            rId = tmpl.slides._sldIdLst[0].rId
            tmpl.part.drop_rel(rId)
            del tmpl.slides._sldIdLst[0]
            tmpl.save(str(inp / "tall_hdr.pptx"))
            (inp / "fig.png").write_bytes(_png_bytes((90, 120, 40)))
            (inp / "paper.md").write_text("Yield reached 95.4% at 300 K.\n", encoding="utf-8")
            (inp / "case.json").write_text(json.dumps({"case_id": "V71_MODEB"}), encoding="utf-8")

            engine = SCRIPTS / "ppt_engine.py"
            r_init = subprocess.run(
                [sys.executable, "-B", str(engine), "init", "--case", str(inp / "case.json"),
                 "--input", str(inp), "--work", str(work), "--output", str(out)],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(r_init.returncode, 0, r_init.stdout + r_init.stderr)

            spec = {
                "case_id": "V71_MODEB",
                "mode": "from_template",
                "template_rel": "tall_hdr.pptx",
                "slide_count_target": 1,
                "slides": [
                    {
                        "slide_number": 1,
                        "layout_index": 3,  # Two Content layout -> auto-binds 2nd placeholder for image!
                        "narrative_role": "results",
                        "title": "High Yield Result",
                        "bullets": ["Yield reached 95.4% at 300 K"],
                        "image_rel": "fig.png",
                        "caption": "Fig 1: Reaction curve",
                        "speaker_notes": "Present yield results.",
                        "source_anchors": [{"source_rel": "paper.md", "locator": "L1", "quote": "Yield reached 95.4% at 300 K."}],
                    }
                ],
            }
            (work / "deck-spec.json").write_text(json.dumps(spec, ensure_ascii=False, indent=2), encoding="utf-8")
            r_build = subprocess.run(
                [sys.executable, "-B", str(engine), "build", "--spec", str(work / "deck-spec.json"),
                 "--index", str(work / "material-index.json"), "--case", str(inp / "case.json"),
                 "--input", str(inp), "--work", str(work), "--output", str(out), "--no-preview"],
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(r_build.returncode, 0, r_build.stdout + r_build.stderr)
            reopened = Presentation(str(out / "presentation.pptx"))
            sl = reopened.slides[0]
            pic = next(s for s in sl.shapes if s._element.tag.endswith("}pic"))
            # Must stay strictly below the tall header banner (1.4 in = 1,280,160 EMU)
            self.assertGreaterEqual(int(pic.top), int(Inches(1.4)))


if __name__ == "__main__":
    unittest.main()
