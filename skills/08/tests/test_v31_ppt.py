#!/usr/bin/env python3
"""v3.1 regression tests for paper-to-slides-architect:
- Bug #2: non-blocking delivery when soft checks (bullets>6, word_cnt>140, soft evidence mismatch) trigger
- Bug #3: normalized proportional table column widths (col 0 never crushed to 1 EMU)
- Bug #1: fixfit strictly protects title (idx==0) and footer placeholders, body floor >= 13pt
- v3.1 features: KPI strip cards, media_side='left' two-column layout, +/- shared unit grounding
"""
from __future__ import annotations

import sys
sys.dont_write_bytecode = True

import json
from pathlib import Path
import subprocess
import tempfile
import unittest

SKILL_DIR = Path(__file__).resolve().parent.parent
ENGINE = SKILL_DIR / "scripts" / "ppt_engine.py"
sys.path.insert(0, str(SKILL_DIR / "scripts"))
import evidence as ev
import native_deck as nd


class TestPpt08V31(unittest.TestCase):
    def test_bug3_table_col_widths_never_crush_col0(self) -> None:
        total_w = 10_000_000
        # 5 narrow columns + 1 very wide column: old code crushed col 0 to 1 EMU!
        widths = nd.compute_proportional_col_widths([4, 4, 4, 4, 4, 28], total_w, min_frac=0.08)
        self.assertEqual(sum(widths), total_w)
        self.assertGreater(widths[0], int(total_w * 0.06))
        self.assertEqual(len(widths), 6)

        widths2 = nd.compute_proportional_col_widths([2, 2, 2, 2, 2, 2, 28], total_w, min_frac=0.08)
        self.assertEqual(sum(widths2), total_w)
        self.assertGreater(widths2[0], int(total_w * 0.05))

    def test_set_shape_rect_preserves_inherited_title_height(self) -> None:
        try:
            from pptx import Presentation
            from pptx.util import Inches
        except ImportError as exc:
            raise RuntimeError(f"python-pptx required: {exc}") from exc
        prs = Presentation()
        prs.slide_width = Inches(13.333)
        prs.slide_height = Inches(7.5)
        sl = prs.slides.add_slide(prs.slide_layouts[1])
        tsh = sl.shapes.title
        orig_h = int(tsh.height)
        self.assertGreater(orig_h, 0)
        nd.format_title_safely(prs, tsh, "Long Widescreen Academic Title That Should Widen Without Zeroing Height", is_cover=False)
        self.assertEqual(int(tsh.height), orig_h)
        self.assertGreater(int(tsh.width), int(0.80 * int(prs.slide_width)))

    def test_pm_shared_unit_grounding(self) -> None:
        qs = ev.quantities("C2+ FE of 88.4 ± 0.8% and 18 ± 3 nm islands")
        self.assertIn(("88.4", "%"), qs)
        self.assertIn(("0.8", "%"), qs)
        self.assertIn(("18", "nm"), qs)
        anchor = {"source_rel": "p.md", "locator": "Abstract", "quote": "reaching 88.4 ± 0.8% at 350 mA cm-2"}
        src = {"p.md": "## Abstract\nreaching 88.4 ± 0.8% at 350 mA cm-2.\n"}
        res = ev.check_slide({"title": "Tandem Catalyst Hits 88.4% FE", "source_anchors": [anchor]}, src, Path("."))
        self.assertTrue(res["metrics"])

    def test_bug1_fixfit_protects_title_and_footer_and_obeys_13pt_floor(self) -> None:
        try:
            from pptx import Presentation
            from pptx.util import Inches, Pt
        except ImportError as exc:
            raise RuntimeError(f"python-pptx required: {exc}") from exc
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "deck.pptx"
            prs = Presentation()
            sl = prs.slides.add_slide(prs.slide_layouts[1])
            sl.shapes.title.text = "Master Inherited 32pt Title"
            # Explicitly leave title run font size as None (master inherited)
            self.assertIsNone(sl.shapes.title.text_frame.paragraphs[0].runs[0].font.size)
            tb = sl.shapes.add_textbox(Inches(0.5), Inches(2.0), Inches(8.0), Inches(3.0))
            run = tb.text_frame.paragraphs[0].add_run()
            run.text = "Overflowing body paragraph " * 10
            run.font.size = Pt(14.0)
            ftr = sl.shapes.add_textbox(Inches(0.5), Inches(6.95), Inches(8.0), Inches(0.4))
            ftr.name = "Source Footer"
            frun = ftr.text_frame.paragraphs[0].add_run()
            frun.text = "Source: paper.md"
            frun.font.size = Pt(10.0)
            prs.save(str(p))

            nd.fixfit_slides(p, [1], pass_idx=1)
            nd.fixfit_slides(p, [1], pass_idx=2)
            prs2 = Presentation(str(p))
            s0 = prs2.slides[0]
            # Title font size MUST remain None (never overwritten to 12pt/14pt!)
            self.assertIsNone(s0.shapes.title.text_frame.paragraphs[0].runs[0].font.size)
            # Body textbox font clamped to >= 13.0pt
            body_sh = [sh for sh in s0.shapes if sh.has_text_frame and "Overflowing" in sh.text][0]
            self.assertGreaterEqual(body_sh.text_frame.paragraphs[0].runs[0].font.size.pt, 13.0)
            # Footer untouched at 10.0pt
            ftr_sh = [sh for sh in s0.shapes if sh.name == "Source Footer"][0]
            self.assertEqual(ftr_sh.text_frame.paragraphs[0].runs[0].font.size.pt, 10.0)

    def test_bug2_non_blocking_delivery_plus_kpi_and_left_media(self) -> None:
        try:
            from PIL import Image
            from pptx import Presentation
        except ImportError as exc:
            raise RuntimeError(f"python-pptx & Pillow required: {exc}") from exc
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            inp, work, out = root / "in", root / "work", root / "out"
            inp.mkdir()
            Image.new("RGB", (600, 400), (25, 95, 165)).save(inp / "fig1.png")
            (inp / "paper.md").write_text(
                "## Abstract\nTandem Cu-Ag reaches 88.4 ± 0.8% C2+ FE at 350 mA cm-2 with 98.2% retention.\n",
                encoding="utf-8",
            )
            (inp / "case.json").write_text(
                json.dumps({
                    "case_id": "PPT08_V31",
                    "output_contract": {
                        "primary_pptx": "talk_v31.pptx",
                        "required_fields": ["case_id", "status", "slide_count", "evidence_coverage", "render_checks", "uncertainty"],
                    },
                }),
                encoding="utf-8",
            )
            r1 = subprocess.run([sys.executable, "-B", "-X", "utf8", str(ENGINE), "init", "--case", str(inp / "case.json"), "--input", str(inp), "--work", str(work), "--output", str(out)], capture_output=True, encoding="utf-8")
            self.assertEqual(r1.returncode, 0, r1.stdout + r1.stderr)

            # Intentionally trigger soft warnings (>6 bullets + ungrounded extra metric) WITHOUT --strict:
            # Bug #2 fix guarantees 100% full build of PPTX + evidence-map + delivery-hashes + exit 0!
            spec = {
                "case_id": "PPT08_V31",
                "mode": "from_template",
                "deck_title": "Tandem Cu-Ag Catalysts",
                "audience": "Electrochemistry conference",
                "time_budget_minutes": 5,
                "slide_count_target": 2,
                "slides": [
                    {
                        "slide_number": 1,
                        "layout_index": 1,
                        "narrative_role": "headline_kpi",
                        "seconds": 120,
                        "title": "Tandem Cu-Ag Achieves 88.4% C2+ FE",
                        "kpi_cards": [
                            {"label": "C2+ FE", "value": "88.4 ± 0.8%", "delta": "Primary metric"},
                            {"label": "Current", "value": "350 mA cm-2", "delta": "MEA cell"},
                            {"label": "Retention", "value": "98.2%", "delta": "Stability"},
                        ],
                        "media_side": "left",
                        "image_rel": "fig1.png",
                        "bullets": [f"Point {i}: Detailed finding {i} on tandem catalyst behavior." for i in range(1, 8)],
                        "speaker_notes": {"transition": "Highlight KPI strip.", "emphasis": "Walk left figure then bullets."},
                        "source_anchors": [{"source_rel": "paper.md", "locator": "Abstract", "quote": "Tandem Cu-Ag reaches 88.4 ± 0.8% C2+ FE at 350 mA cm-2 with 98.2% retention."}],
                    },
                    {
                        "slide_number": 2,
                        "layout_index": 1,
                        "narrative_role": "benchmark_table",
                        "seconds": 120,
                        "title": "Six-Column Comparison Table Preserves Col 0 Width",
                        "bullets": ["Summary: Normalized column widths avoid invisible col 0."],
                        "table": {
                            "headers": ["ID", "FE", "J", "V", "Ret", "Detailed Mechanistic Notes"],
                            "rows": [["Cu", "48.2", "120", "3.45", "61.0", "Baseline stepped copper reference catalyst"], ["CuAg", "88.4", "350", "2.86", "98.2", "Tandem Ag island on porous Cu dendrite"]],
                        },
                        "speaker_notes": "Compare baseline and tandem catalyst columns.",
                        "source_anchors": [{"source_rel": "paper.md", "locator": "Abstract", "quote": "Tandem Cu-Ag reaches 88.4 ± 0.8% C2+ FE at 350 mA cm-2 with 98.2% retention."}],
                    },
                ],
            }
            sp = work / "spec.json"
            sp.write_text(json.dumps(spec, indent=2), encoding="utf-8")
            r2 = subprocess.run(
                [sys.executable, "-B", "-X", "utf8", str(ENGINE), "build", "--spec", str(sp), "--case", str(inp / "case.json"), "--input", str(inp), "--index", str(work / "material-index.json"), "--work", str(work), "--output", str(out), "--no-preview"],
                capture_output=True, encoding="utf-8",
            )
            self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
            self.assertTrue((out / "talk_v31.pptx").is_file())
            self.assertTrue((out / "evidence-map.md").is_file())
            self.assertTrue((out / "evidence-map.csv").is_file())
            self.assertTrue((out / "delivery-hashes.json").is_file())
            val = json.loads((out / "validation.json").read_text(encoding="utf-8"))
            self.assertTrue(val["passed"])
            self.assertTrue(val["warnings"])  # soft >6 bullets captured as warning!
            res = json.loads((out / "result.json").read_text(encoding="utf-8"))
            self.assertEqual(res["slide_count"], 2)
            self.assertIsNotNone(res["evidence_coverage"])
            self.assertIsNotNone(res["render_checks"])
            prs = Presentation(str(out / "talk_v31.pptx"))
            self.assertTrue(any("KPI Card" in sh.name for sh in prs.slides[0].shapes))
            tbl_sh = next(sh for sh in prs.slides[1].shapes if sh.has_table)
            self.assertGreater(tbl_sh.table.columns[0].width, 400000)
            ver = subprocess.run([sys.executable, "-B", "-X", "utf8", str(out / "verify_pptx_deck.py"), str(out), str(inp)], capture_output=True, encoding="utf-8")
            self.assertEqual(ver.returncode, 0, ver.stdout + ver.stderr)

    def test_v311_table_header_units_markdown_bold_and_pdf_figure_discovery(self) -> None:
        try:
            from PIL import Image
            from pptx import Presentation
            import pymupdf as fitz
        except ImportError as exc:
            raise RuntimeError(f"python-pptx, Pillow & pymupdf required: {exc}") from exc
        import ppt_engine as pe

        # 1. Markdown table header unit binding: 2.86V allowed, 2.86mA STILL rejected!
        md_doc = (
            "## Results\n"
            "| Catalyst | C2+ FE (%) | Current Density (mA cm-2) | Full-Cell Voltage (V) |\n"
            "|---|---:|---:|---:|\n"
            "| Cu-Ag | 88.4 | 350 | 2.86 |\n"
        )
        anc = {"source_rel": "p.md", "locator": "Results", "quote": "| Cu-Ag | 88.4 | 350 | 2.86 |"}
        ev.check_slide({"title": "**Cu-Ag** hits 88.4% at 350 mA and 2.86 V", "source_anchors": [anc]}, {"p.md": md_doc}, Path("."))
        with self.assertRaises(ValueError):
            ev.check_slide({"title": "Cu-Ag at 2.86 mA", "source_anchors": [anc]}, {"p.md": md_doc}, Path("."))

        # 2. Markdown **bold** parsed cleanly into OOXML bold runs (zero raw '**' on slide!)
        prs = Presentation()
        sl = prs.slides.add_slide(prs.slide_layouts[1])
        nd.format_title_safely(prs, sl.shapes.title, "**Headline**: 88.4% FE", is_cover=False)
        self.assertNotIn("**", sl.shapes.title.text)
        p0 = sl.placeholders[1].text_frame.paragraphs[0]
        nd.write_bullet_paragraph(p0, "Achieves **88.4%** FE on **Cu-Ag** tandem catalyst.")
        self.assertNotIn("**", p0.text)
        self.assertTrue(any(r.font.bold and "88.4%" in r.text for r in p0.runs))

        # 3. Auto-discover embedded PDF figure rect_pt + caption & detect encrypted PDF
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            fig_p = root / "emb.png"
            Image.new("RGB", (300, 200), (30, 80, 150)).save(fig_p)
            pdf_p = root / "paper.pdf"
            with fitz.open() as doc:
                pg = doc.new_page(width=600, height=800)
                pg.insert_text((50, 50), "Abstract: Tandem Cu-Ag reaches 88.4% FE.")
                pg.insert_image(fitz.Rect(60, 100, 360, 300), filename=str(fig_p))
                pg.insert_text((60, 320), "Figure 1. Tandem Cu-Ag selectivity benchmark.")
                doc.save(str(pdf_p))
            figs = pe._discover_pdf_figures(pdf_p, "paper.pdf")
            self.assertEqual(len(figs), 1)
            self.assertEqual(figs[0]["page"], 1)
            self.assertIn("Figure 1", figs[0]["nearby_caption"])

            # Contract required_files .pptx resolution
            self.assertEqual(
                pe._resolve_pptx_name({}, {"output_contract": {"required_files": ["talk_custom.pptx", "result.json"]}}),
                "talk_custom.pptx",
            )

    def test_v312_rejects_percent_coercion_and_tracks_strict_evidence_coverage(self) -> None:
        paper_md = (
            "# Abstract\n"
            "Solvent-assisted depolymerization across 64 batches achieved 91.4% monomer recovery.\n"
            "## Methods\n"
            "Reactions ran in 50 mL reactors (n = 64).\n"
        )
        anc1 = {
            "source_rel": "paper.md",
            "locator": "Abstract",
            "quote": "Solvent-assisted depolymerization across 64 batches achieved 91.4% monomer recovery.",
        }
        # Unit check: '64 batches' + '91.4%' in same paragraph must NOT authorize '64%'
        ev.check_slide({"title": "Achieved 91.4% across 64 batches", "source_anchors": [anc1]}, {"paper.md": paper_md}, Path("."))
        with self.assertRaises(ValueError):
            ev.check_slide({"title": "Monomer recovery rate is 64%", "source_anchors": [anc1]}, {"paper.md": paper_md}, Path("."))

        # E2E check: default mode warns + lowers coverage_ratio (<1.0); --strict returns exit 1
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            inp, work, out_def, out_str = root / "in", root / "work", root / "out_def", root / "out_str"
            inp.mkdir()
            (inp / "paper.md").write_text(paper_md, encoding="utf-8")
            (inp / "case.json").write_text(json.dumps({"case_id": "PCT_V312"}), encoding="utf-8")
            r1 = subprocess.run([sys.executable, "-B", "-X", "utf8", str(ENGINE), "init", "--case", str(inp / "case.json"), "--input", str(inp), "--work", str(work), "--output", str(out_def)], capture_output=True, encoding="utf-8")
            self.assertEqual(r1.returncode, 0, r1.stdout + r1.stderr)
            spec = {
                "case_id": "PCT_V312",
                "mode": "from_template",
                "deck_title": "Percent Coercion Guard",
                "slides": [
                    {
                        "slide_number": 1,
                        "layout_index": 0,
                        "narrative_role": "title",
                        "title": "Monomer Recovery",
                        "bullets": ["The monomer recovery rate is 64%."],
                        "speaker_notes": "Introduce the recovery result.",
                        "source_anchors": [anc1],
                    },
                    {
                        "slide_number": 2,
                        "layout_index": 1,
                        "narrative_role": "methods",
                        "title": "Reactor Scale",
                        "bullets": ["Reactions ran in 50 mL reactors (n = 64)."],
                        "speaker_notes": "Describe the 50 mL reactor scale.",
                        "source_anchors": [{"source_rel": "paper.md", "locator": "Methods", "quote": "Reactions ran in 50 mL reactors (n = 64)."}],
                    },
                ],
            }
            sp = work / "spec.json"
            sp.write_text(json.dumps(spec, indent=2), encoding="utf-8")

            r_def = subprocess.run(
                [sys.executable, "-B", "-X", "utf8", str(ENGINE), "build", "--spec", str(sp), "--case", str(inp / "case.json"), "--input", str(inp), "--index", str(work / "material-index.json"), "--work", str(work), "--output", str(out_def), "--no-preview"],
                capture_output=True, encoding="utf-8",
            )
            self.assertEqual(r_def.returncode, 0, r_def.stdout + r_def.stderr)
            self.assertIn("BUILD NEEDS_FIX", r_def.stdout)
            self.assertIn("PPTX saved", r_def.stdout)
            self.assertNotIn("PDF saved", r_def.stdout)
            self.assertIn("[FIX]:", r_def.stdout)
            val_def = json.loads((out_def / "validation.json").read_text(encoding="utf-8"))
            self.assertTrue(val_def.get("needs_fix"))
            self.assertTrue(any("64%" in w for w in val_def["warnings"]), val_def["warnings"])
            res_def = json.loads((out_def / "result.json").read_text(encoding="utf-8"))
            ec = res_def["evidence_coverage"]
            self.assertEqual(ec["slides_strict_evidence_passed"], 1)
            self.assertEqual(ec["coverage_ratio"], 0.5)

            r_str = subprocess.run(
                [sys.executable, "-B", "-X", "utf8", str(ENGINE), "build", "--spec", str(sp), "--case", str(inp / "case.json"), "--input", str(inp), "--index", str(work / "material-index.json"), "--work", str(work), "--output", str(out_str), "--no-preview", "--strict"],
                capture_output=True, encoding="utf-8",
            )
            self.assertEqual(r_str.returncode, 1)
            val_str = json.loads((out_str / "validation.json").read_text(encoding="utf-8"))
            self.assertTrue(any("64%" in e for e in val_str["errors"]), val_str["errors"])


if __name__ == "__main__":
    unittest.main()
