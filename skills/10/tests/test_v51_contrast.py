"""v5.1.0 tests for slide-template-adapter dark/light template contrast adaptation."""

from __future__ import annotations

import json
import pathlib
import subprocess
import sys
import tempfile
import unittest

try:
    from pptx import Presentation
    from pptx.dml.color import RGBColor
    from pptx.util import Inches, Pt
    HAS_PPTX = True
except ImportError:
    HAS_PPTX = False

SKILL_DIR = pathlib.Path(__file__).resolve().parent.parent
ENGINE = SKILL_DIR / "scripts" / "ppt_engine.py"


@unittest.skipUnless(HAS_PPTX, "python-pptx not installed")
class TestTemplateContrastAdaptation(unittest.TestCase):
    def test_dark_template_flips_low_contrast_text_while_preserving_light_callout_box(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            inp = root / "in"
            work = root / "work"
            out = root / "out"
            inp.mkdir()

            # Create dark-background target template (#0B1F3A)
            tpl = Presentation()
            tpl.slide_width = Inches(13.333)
            tpl.slide_height = Inches(7.5)
            bg = tpl.slide_masters[0].background
            bg.fill.solid()
            bg.fill.fore_color.rgb = RGBColor(0x0B, 0x1F, 0x3A)
            tpl.save(str(inp / "dark_template.pptx"))

            # Create source deck with black body text AND a white callout box with black text
            src = Presentation()
            src.slide_width = Inches(10.0)
            src.slide_height = Inches(7.5)
            sl = src.slides.add_slide(src.slide_layouts[5])
            sl.shapes.title.text = "Catalytic Selectivity Summary"
            for r in sl.shapes.title.text_frame.paragraphs[0].runs:
                r.font.color.rgb = RGBColor(0x00, 0x00, 0x00)
            tb = sl.shapes.add_textbox(Inches(0.8), Inches(2.0), Inches(4.0), Inches(2.0))
            p = tb.text_frame.paragraphs[0]
            r1 = p.add_run()
            r1.text = "Black text directly on canvas"
            r1.font.size = Pt(18)
            r1.font.color.rgb = RGBColor(0x11, 0x11, 0x11)

            card = sl.shapes.add_textbox(Inches(5.2), Inches(2.0), Inches(4.0), Inches(2.0))
            card.fill.solid()
            card.fill.fore_color.rgb = RGBColor(0xFF, 0xFF, 0xFF)
            cp = card.text_frame.paragraphs[0]
            cr = cp.add_run()
            cr.text = "Dark text inside white callout card"
            cr.font.size = Pt(16)
            cr.font.color.rgb = RGBColor(0x11, 0x11, 0x11)
            src.save(str(inp / "source_deck.pptx"))

            (inp / "case.json").write_text(
                json.dumps({"case_id": "DARK-CONTRAST-01", "output_contract": {"required_files": ["result.json"]}}),
                encoding="utf-8",
            )
            r_init = subprocess.run(
                [sys.executable, "-B", str(ENGINE), "init", "--case", str(inp / "case.json"),
                 "--input", str(inp), "--work", str(work), "--output", str(out)],
                capture_output=True, text=True, stdin=subprocess.DEVNULL,
            )
            self.assertEqual(r_init.returncode, 0, r_init.stdout + r_init.stderr)

            spec = {
                "case_id": "DARK-CONTRAST-01",
                "mode": "adapt_existing",
                "template_rel": "dark_template.pptx",
                "starting_deck_rel": "source_deck.pptx",
                "slides": [],
            }
            sp = work / "deck-spec.json"
            sp.write_text(json.dumps(spec, indent=2), encoding="utf-8")

            r_build = subprocess.run(
                [sys.executable, "-B", str(ENGINE), "build", "--spec", str(sp),
                 "--index", str(work / "material-index.json"), "--case", str(inp / "case.json"),
                 "--input", str(inp), "--work", str(work), "--output", str(out), "--no-preview"],
                capture_output=True, text=True, stdin=subprocess.DEVNULL,
            )
            self.assertEqual(r_build.returncode, 0, r_build.stdout + r_build.stderr)

            audit = json.loads((out / "template-adaptation-audit.json").read_text(encoding="utf-8"))
            self.assertEqual(audit["template_xml_changed"], [])
            adaptations = audit.get("contrast_adaptations", [])
            self.assertTrue(len(adaptations) >= 2, f"Expected title + canvas text adapted, got {adaptations}")

            res_prs = Presentation(str(out / json.loads((out / "result.json").read_text(encoding="utf-8"))["primary_pptx"]))
            out_sl = res_prs.slides[0]
            by_txt = {sh.text.strip(): sh for sh in out_sl.shapes if sh.has_text_frame and sh.text.strip()}
            # Canvas black text must be flipped to white (#FFFFFF)
            canvas_rgb = str(by_txt["Black text directly on canvas"].text_frame.paragraphs[0].runs[0].font.color.rgb)
            self.assertEqual(canvas_rgb, "FFFFFF")
            # White callout card black text must stay dark (#111111)
            card_rgb = str(by_txt["Dark text inside white callout card"].text_frame.paragraphs[0].runs[0].font.color.rgb)
            self.assertEqual(card_rgb, "111111")


if __name__ == "__main__":
    unittest.main()
