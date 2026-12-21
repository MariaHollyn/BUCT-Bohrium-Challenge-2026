#!/usr/bin/env python3
"""Targeted v5.0.0 tests for slide-template-adapter:
1. Real PDF whole-line word-bbox measurement of template header/footer bands
   (catches oversized headers visually overflowing their XML boxes + graceful XML fallback).
2. Whole-line header/footer text preservation verification anti-false-match
   (rejects body substrings, mutated prefixes, collided lines, overflow past region, duplicate matches).
3. Single-pass post-render safe text-bounds font micro-refit
   (accepts strict overflow reduction respecting title>=16pt / body>=11pt / table_header>=9.5pt
   and lock_size_ids; cleanly reverts to initial draft on no improvement, new collision, or floor breach).
4. Zero self-sabotage: status == 'completed', withheld_pages == [], no '待复核稿',
   soft edge/refit advisories logged only to warnings[], and --skip-preview CLI alias.
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import contextlib
import copy
import hashlib
import io
import json
import pathlib
import subprocess
import tempfile
import unittest
from unittest.mock import patch

SKILL_DIR = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SKILL_DIR / "scripts"))
sys.path.insert(0, str(SKILL_DIR / "tests"))

import adapter
import geometry
import ppt_engine as engine

try:
    from pptx import Presentation
    from pptx.dml.color import RGBColor
    from pptx.enum.shapes import MSO_SHAPE
    from pptx.util import Inches, Pt
except ImportError as exc:
    raise RuntimeError("Install python-pptx to run v5 template adapter tests.") from exc


def _read_json(p: pathlib.Path) -> dict:
    return json.loads(p.read_text(encoding="utf-8"))


def _sha256(p: pathlib.Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _add_master_textbox(master, x_in, y_in, w_in, h_in, text, pt=14):
    helper = Presentation()
    donor = helper.slides.add_slide(helper.slide_layouts[6])
    sh = donor.shapes.add_textbox(Inches(x_in), Inches(y_in), Inches(w_in), Inches(h_in))
    sh.text = text
    sh.text_frame.paragraphs[0].runs[0].font.size = Pt(pt)
    xml = copy.deepcopy(sh._element)
    next_id = max((x.shape_id for x in master.shapes), default=1) + 1
    xml.xpath("./p:nvSpPr/p:cNvPr")[0].set("id", str(next_id))
    master.shapes._spTree.insert_element_before(xml, "p:extLst")


def _synth_pdf_from_pptx(pptx_path: pathlib.Path, out_dir: pathlib.Path, *, inflate_overflow: bool = True, force_collision: bool = False):
    """Deterministic PyMuPDF renderer translating PPTX font sizes into physical PDF glyphs for unit tests."""
    pm = geometry._load_pymupdf()
    assert pm is not None, "PyMuPDF required for v5 geometry tests"
    prs = Presentation(str(pptx_path))
    pw = prs.slide_width / 12700.0
    ph = prs.slide_height / 12700.0
    doc = pm.open()
    for slide in prs.slides:
        pg = doc.new_page(width=pw, height=ph)
        for sh in slide.shapes:
            if sh.has_text_frame and sh.text.strip():
                a = sh.left / 12700.0
                b = sh.top / 12700.0
                c = (sh.left + sh.width) / 12700.0
                d = (sh.top + sh.height) / 12700.0
                # Inspect actual run/paragraph font size
                sz = 18.0
                for p in sh.text_frame.paragraphs:
                    if p.runs and p.runs[0].font.size is not None:
                        sz = float(p.runs[0].font.size.pt)
                        break
                    if p.font.size is not None:
                        sz = float(p.font.size.pt)
                        break
                # Simulate visual overflow when font size exceeds container threshold
                is_tall = inflate_overflow and (sz >= 17.5 or (sh == slide.shapes.title and sz >= 24.0))
                lines = [p.text for p in sh.text_frame.paragraphs if p.text.strip()]
                if is_tall:
                    # Place last line visibly overflowing below container bottom `d`
                    y_cur = b + sz + 2.0
                    for idx, ln in enumerate(lines):
                        y_pos = (d + 16.0) if idx == len(lines) - 1 else y_cur
                        pg.insert_text((a + 4.0, y_pos), ln, fontsize=sz)
                        y_cur += sz * 1.4
                else:
                    # Fits cleanly inside container `[a, b, c, d]`
                    y_cur = b + min(sz + 2.0, (d - b) * 0.45)
                    for ln in lines:
                        pg.insert_text((a + 4.0, min(d - 4.0, y_cur)), ln, fontsize=sz)
                        y_cur += max(10.0, sz * 1.05)
                if force_collision and sh != slide.shapes.title:
                    pg.insert_text((a + 6.0, b + 18.0), "Colliding Ghost Line", fontsize=14.0)
                    pg.insert_text((a + 8.0, b + 20.0), "Overlapping Second Line", fontsize=14.0)
            elif sh.has_table and len(sh.table.rows) > 0:
                x0 = sh.left / 12700.0
                y0 = sh.top / 12700.0
                col_x = [x0]
                for col in sh.table.columns:
                    col_x.append(col_x[-1] + col.width / 12700.0)
                row_h0 = sh.table.rows[0].height / 12700.0
                for ci, cell in enumerate(sh.table.rows[0].cells):
                    if cell.is_spanned or not cell.text.strip():
                        continue
                    p = cell.text_frame.paragraphs[0]
                    sz = float(p.runs[0].font.size.pt) if (p.runs and p.runs[0].font.size) else (
                        float(p.font.size.pt) if p.font.size else 14.0
                    )
                    y_pos = (y0 + row_h0 + 12.0) if (inflate_overflow and sz >= 14.0) else (y0 + min(row_h0 - 4.0, sz + 2.0))
                    pg.insert_text((col_x[ci] + 3.0, y_pos), cell.text.strip(), fontsize=sz)
    pdf_name = pptx_path.stem + ".pdf"
    doc.save(str(out_dir / pdf_name))
    doc.close()
    return {"pdf_rendered": True, "pdf_file": pdf_name, "png_previews": [], "status": "pdf_rendered"}


class TestV5SlideTemplateAdapter(unittest.TestCase):
    def test_pdf_edge_band_probe_catches_oversized_header_and_xml_fallback(self):
        pm = geometry._load_pymupdf()
        self.assertIsNotNone(pm)
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            tpl_p = root / "oversized_header_tpl.pptx"
            tpl = Presentation()
            tpl.slide_width, tpl.slide_height = Inches(10.0), Inches(7.5)
            # Declare a small, narrow XML header box (width 45%, height 0.22 in) that pure XML _text_bands ignores!
            _add_master_textbox(tpl.slide_masters[0], 0.2, 0.05, 4.5, 0.22, "ANNUAL SYMPOSIUM HEADER", pt=28)
            tpl.save(str(tpl_p))
            before_sha = _sha256(tpl_p)

            # Fake blank-layout renderer simulating oversized header visually overflowing down to y=82pt (1.14 in)
            # and a bottom footer at y=492..512pt (6.83..7.11 in).
            def fake_blank_renderer(blank_pptx: pathlib.Path, out_dir: pathlib.Path, pdf_only: bool = True):
                bprs = Presentation(str(blank_pptx))
                doc = pm.open()
                for _ in bprs.slides:
                    pg = doc.new_page(width=720.0, height=540.0)
                    pg.insert_text((36.0, 42.0), "ANNUAL SYMPOSIUM HEADER", fontsize=26.0)
                    pg.insert_text((36.0, 80.0), "TRACK B KEYNOTE BANNER", fontsize=22.0)
                    pg.insert_text((36.0, 512.0), "Confidential Research Footer", fontsize=14.0)
                pdf_name = blank_pptx.stem + ".pdf"
                doc.save(str(out_dir / pdf_name))
                doc.close()
                return {"pdf_rendered": True, "pdf_file": pdf_name, "png_previews": [], "status": "pdf_rendered"}

            probe = geometry.probe_template_edge_bands(tpl_p, [(0, 3)], fake_blank_renderer, work_dir=root)
            self.assertTrue(probe["available"])
            self.assertEqual(probe["state"], "measured")
            self.assertEqual(probe["method"], "pdf_word_bbox")
            self.assertEqual(_sha256(tpl_p), before_sha)
            lay_info = next(iter(probe["layouts"].values()))
            self.assertGreaterEqual(lay_info["top_emu"], Inches(1.10))
            self.assertLessEqual(lay_info["bottom_emu"], Inches(6.95))
            self.assertEqual(len(lay_info["edge_lines"]), 3)

            # Pure XML _text_bands misses the narrow overflowing header; merged PDF probe catches it cleanly!
            doc_test = Presentation(str(tpl_p))
            sl = doc_test.slides.add_slide(doc_test.slide_layouts[3])
            xml_top, xml_bot = adapter._text_bands(doc_test, sl, edge_probe=None)
            self.assertEqual(xml_top, 0)
            self.assertEqual(xml_bot, doc_test.slide_height)

            merged_top, merged_bot = adapter._text_bands(doc_test, sl, edge_probe=probe)
            self.assertGreaterEqual(merged_top, Inches(1.10))
            self.assertLessEqual(merged_bot, Inches(6.95))

            master_xml_before = sl.slide_layout.slide_master._element.xml
            adapter.arrange(doc_test, sl, [], sl.shapes.title, {}, edge_probe=probe)
            self.assertGreaterEqual(sl.shapes.title.top, merged_top)
            for k in (1, 2):
                ph = sl.placeholders[k]
                self.assertLessEqual(ph.top + ph.height, merged_bot + 2)
            self.assertEqual(sl.slide_layout.slide_master._element.xml, master_xml_before)

            # Graceful XML fallback when renderer is unavailable or fails
            fb = geometry.probe_template_edge_bands(tpl_p, [(0, 3)], None)
            self.assertFalse(fb["available"])
            self.assertEqual(fb["state"], "xml_fallback")
            self.assertEqual(fb["method"], "xml_geometry")

    def test_whole_line_edge_text_verification_anti_false_match(self):
        pm = geometry._load_pymupdf()
        self.assertIsNotNone(pm)
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            # Measure baseline edge lines from a clean blank PDF
            blank_doc = pm.open()
            bpg = blank_doc.new_page(width=720.0, height=540.0)
            bpg.insert_text((36.0, 28.0), "Session 2", fontsize=14.0)
            bpg.insert_text((36.0, 514.0), "BUCT Lab 2026", fontsize=12.0)
            extracted = geometry.extract_edge_lines_from_words(
                bpg.get_text("words"), 720.0, 540.0, Inches(10.0), Inches(7.5), pad_pt=4.0
            )
            blank_doc.close()
            self.assertEqual(len(extracted["edge_lines"]), 2)
            hdr_item = next(e for e in extracted["edge_lines"] if e["edge"] == "top")
            ftr_item = next(e for e in extracted["edge_lines"] if e["edge"] == "bottom")

            # Case A: Intact whole lines in their exact regions -> PASS
            doc_ok = pm.open()
            p_ok = doc_ok.new_page(width=720.0, height=540.0)
            p_ok.insert_text((36.0, 28.0), "Session 2", fontsize=14.0)
            p_ok.insert_text((36.0, 240.0), "Body mentions Session 2026 findings.", fontsize=16.0)
            p_ok.insert_text((36.0, 514.0), "BUCT Lab 2026", fontsize=12.0)
            w_ok = p_ok.get_text("words")
            self.assertEqual(geometry.match_whole_edge_line(hdr_item, w_ok)[1], "matched")
            self.assertEqual(geometry.match_whole_edge_line(ftr_item, w_ok)[1], "matched")
            doc_ok.close()

            # Case B: Header missing, body contains substring "Session 2" -> MUST NOT falsely match!
            doc_sub = pm.open()
            p_sub = doc_sub.new_page(width=720.0, height=540.0)
            p_sub.insert_text((36.0, 240.0), "Session 2 appears only in slide body", fontsize=16.0)
            self.assertEqual(geometry.match_whole_edge_line(hdr_item, p_sub.get_text("words"))[1], "missing")
            doc_sub.close()

            # Case C: Header mutated to "Session 2026" (prefix substring trap!) -> REJECTED!
            doc_mut = pm.open()
            p_mut = doc_mut.new_page(width=720.0, height=540.0)
            p_mut.insert_text((36.0, 28.0), "Session 2026", fontsize=14.0)
            line_id, reason, _ = geometry.match_whole_edge_line(hdr_item, p_mut.get_text("words"))
            self.assertIsNone(line_id)
            self.assertIn(reason, ("text_mismatch", "extends_beyond_region"))
            doc_mut.close()

            # Case D: Extra line colliding into header region -> REJECTED as region_collision!
            doc_col = pm.open()
            p_col = doc_col.new_page(width=720.0, height=540.0)
            p_col.insert_text((36.0, 24.0), "Session 2", fontsize=12.0)
            p_col.insert_text((36.0, 32.0), "Intrusive Title", fontsize=12.0)
            line_id, reason, _ = geometry.match_whole_edge_line(hdr_item, p_col.get_text("words"))
            self.assertIsNone(line_id)
            self.assertEqual(reason, "region_collision")
            doc_col.close()

            # Case E: Line extends beyond measured header bounds horizontally -> REJECTED!
            doc_ext = pm.open()
            p_ext = doc_ext.new_page(width=720.0, height=540.0)
            p_ext.insert_text((36.0, 28.0), "Session 2 Collided With Slide Title Text", fontsize=14.0)
            line_id, reason, _ = geometry.match_whole_edge_line(hdr_item, p_ext.get_text("words"))
            self.assertIsNone(line_id)
            self.assertEqual(reason, "extends_beyond_region")
            doc_ext.close()

            # Case F: Duplicate 1-to-1 bijection guard in verify_edge_lines_in_pdf
            prs = Presentation()
            prs.slide_width, prs.slide_height = Inches(10.0), Inches(7.5)
            sl = prs.slides.add_slide(prs.slide_layouts[5])
            sl.shapes.title.text = "Clean Slide"
            pptx_p = root / "check.pptx"
            prs.save(str(pptx_p))
            pdf_p = root / "check.pdf"
            doc_dup = pm.open()
            pd = doc_dup.new_page(width=720.0, height=540.0)
            pd.insert_text((36.0, 28.0), "Session 2", fontsize=14.0)
            doc_dup.save(str(pdf_p))
            doc_dup.close()
            fake_probe = {
                "available": True,
                "layouts": {str(sl.slide_layout.part.partname): {"edge_lines": [hdr_item, dict(hdr_item)]}},
            }
            ver = geometry.verify_edge_lines_in_pdf(pptx_p, pdf_p, fake_probe)
            self.assertTrue(ver["available"])
            self.assertFalse(ver["all_preserved"])
            self.assertEqual(ver["preserved_count"], 0)
            self.assertEqual(ver["items"][0]["reason"], "duplicate_line_match")

    def test_single_pass_micro_refit_accepts_improvement_respects_floors_and_locks(self):
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            out_dir = root / "out"
            work_dir = root / "work"
            out_dir.mkdir()
            work_dir.mkdir()

            prs = Presentation()
            prs.slide_width, prs.slide_height = Inches(10.0), Inches(7.5)
            sl = prs.slides.add_slide(prs.slide_layouts[5])
            sl.shapes.title.text = "Long Overflowing Academic Title Line"
            sl.shapes.title.text_frame.paragraphs[0].runs[0].font.size = Pt(28)

            b_free = sl.shapes.add_textbox(Inches(0.6), Inches(1.8), Inches(4.0), Inches(1.1))
            b_free.text = "Body paragraph one\nBody paragraph two overflowing"
            for p in b_free.text_frame.paragraphs:
                p.runs[0].font.size = Pt(18)

            b_locked = sl.shapes.add_textbox(Inches(5.0), Inches(1.8), Inches(4.0), Inches(1.1))
            b_locked.text = "Locked body one\nLocked body two"
            for p in b_locked.text_frame.paragraphs:
                p.runs[0].font.size = Pt(18)

            b_floor = sl.shapes.add_textbox(Inches(0.6), Inches(3.4), Inches(4.0), Inches(0.8))
            b_floor.text = "Already at floor text"
            b_floor.text_frame.paragraphs[0].runs[0].font.size = Pt(11)

            tbl_sh = sl.shapes.add_table(2, 2, Inches(5.0), Inches(3.4), Inches(4.0), Inches(1.2))
            tbl_sh.table.rows[0].height = Inches(0.35)
            tbl_sh.table.cell(0, 0).text = "HeaderMetric"
            tbl_sh.table.cell(0, 0).text_frame.paragraphs[0].runs[0].font.size = Pt(15)
            tbl_sh.table.cell(0, 1).text = "HeaderUnit"
            tbl_sh.table.cell(0, 1).text_frame.paragraphs[0].runs[0].font.size = Pt(15)
            tbl_sh.table.cell(1, 0).text = "Yield"
            tbl_sh.table.cell(1, 1).text = "91.4%"

            pptx_p = out_dir / "deck.pptx"
            prs.save(str(pptx_p))
            preview = _synth_pdf_from_pptx(pptx_p, out_dir, inflate_overflow=True)

            spec = {"slides": [{"slide_number": 1, "lock_size_ids": [b_locked.shape_id]}]}
            report, updated_preview = geometry.single_pass_micro_refit(
                pptx_p,
                out_dir,
                preview,
                spec,
                diffs=[],
                work_dir=work_dir,
                renderer=lambda p, d: _synth_pdf_from_pptx(p, d, inflate_overflow=True),
            )
            self.assertTrue(report["available"])
            self.assertEqual(report["passes_attempted"], 1)
            self.assertEqual(report["state"], "accepted", report)
            self.assertFalse(report["reverted"])
            self.assertTrue(updated_preview["pdf_rendered"])
            self.assertLess(report["after_summary"]["total_spill_pt"], report["before_summary"]["total_spill_pt"])

            # Verify edited shapes respect floors and locked shape stayed untouched!
            reopened = Presentation(str(pptx_p))
            rsl = reopened.slides[0]
            by_id = {s.shape_id: s for s in rsl.shapes}
            title_pt = rsl.shapes.title.text_frame.paragraphs[0].runs[0].font.size.pt
            free_pt = by_id[b_free.shape_id].text_frame.paragraphs[0].runs[0].font.size.pt
            locked_pt = by_id[b_locked.shape_id].text_frame.paragraphs[0].runs[0].font.size.pt
            floor_pt = by_id[b_floor.shape_id].text_frame.paragraphs[0].runs[0].font.size.pt
            hdr_pt = by_id[tbl_sh.shape_id].table.cell(0, 0).text_frame.paragraphs[0].runs[0].font.size.pt

            self.assertGreaterEqual(title_pt, 16.0)
            self.assertLess(title_pt, 28.0)
            self.assertGreaterEqual(free_pt, 11.0)
            self.assertLess(free_pt, 18.0)
            self.assertEqual(locked_pt, 18.0)
            self.assertEqual(floor_pt, 11.0)
            self.assertGreaterEqual(hdr_pt, 9.5)
            self.assertLess(hdr_pt, 15.0)

    def test_single_pass_micro_refit_reverts_on_no_improvement_collision_or_floor(self):
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            out_dir = root / "out"
            work_dir = root / "work"
            out_dir.mkdir()
            work_dir.mkdir()

            prs = Presentation()
            prs.slide_width, prs.slide_height = Inches(10.0), Inches(7.5)
            sl = prs.slides.add_slide(prs.slide_layouts[5])
            sl.shapes.title.text = "Clean Title"
            sl.shapes.title.text_frame.paragraphs[0].runs[0].font.size = Pt(20)
            body = sl.shapes.add_textbox(Inches(0.8), Inches(2.0), Inches(5.0), Inches(1.0))
            body.text = "Overflowing paragraph one\nOverflowing paragraph two"
            for p in body.text_frame.paragraphs:
                p.runs[0].font.size = Pt(20)
            pptx_p = out_dir / "revert_case.pptx"
            prs.save(str(pptx_p))
            orig_sha = _sha256(pptx_p)

            # Subtest 1: Trial render fails to reduce overflow -> MUST revert cleanly!
            preview = _synth_pdf_from_pptx(pptx_p, out_dir, inflate_overflow=True)
            orig_pdf_bytes = (out_dir / preview["pdf_file"]).read_bytes()

            def stub_no_improve(p: pathlib.Path, d: pathlib.Path):
                # Re-emit identical PDF with unchanged overflow even after font shrink!
                (d / (p.stem + ".pdf")).write_bytes(orig_pdf_bytes)
                return {"pdf_rendered": True, "pdf_file": p.stem + ".pdf", "png_previews": [], "status": "pdf_rendered"}

            rep1, _ = geometry.single_pass_micro_refit(
                pptx_p, out_dir, preview, {"slides": [{"slide_number": 1}]}, [], work_dir, stub_no_improve
            )
            self.assertEqual(rep1["state"], "reverted")
            self.assertTrue(rep1["reverted"])
            self.assertEqual(rep1["passes_attempted"], 1)
            self.assertEqual(_sha256(pptx_p), orig_sha)
            self.assertTrue(any("reverted" in a for a in rep1["advisories"]))

            # Subtest 2: Trial render introduces a new text-text collision -> MUST revert cleanly!
            rep2, _ = geometry.single_pass_micro_refit(
                pptx_p,
                out_dir,
                preview,
                {"slides": [{"slide_number": 1}]},
                [],
                work_dir,
                lambda p, d: _synth_pdf_from_pptx(p, d, inflate_overflow=False, force_collision=True),
            )
            self.assertEqual(rep2["state"], "reverted")
            self.assertTrue(rep2["reverted"])
            self.assertEqual(rep2["reason"], "new_text_overlap_introduced")
            self.assertEqual(_sha256(pptx_p), orig_sha)

            # Subtest 3: Direct unit check for font floor breach & edge-text regression rejection
            b_meas = {
                "available": True,
                "entries": {"p1/s2": {"state": "overflow", "spill_pt": 15.0, "floor_pt": 11.0, "min_pdf_pt": 14.0}},
                "summary": {"total_spill_pt": 15.0},
            }
            a_floor_bad = {
                "available": True,
                "entries": {"p1/s2": {"state": "below_floor", "spill_pt": 0.0, "floor_pt": 11.0, "min_pdf_pt": 9.5}},
                "summary": {"total_spill_pt": 0.0},
            }
            ok_fl, r_fl = geometry.evaluate_micro_refit(
                b_meas, a_floor_bad, {"text_overlaps": 0, "text_image_overlaps": 0, "clipped_body_text": 0},
                {"text_overlaps": 0, "text_image_overlaps": 0, "clipped_body_text": 0},
                [{"key": "p1/s2", "floor_pt": 11.0, "to_pt": [11.0]}],
            )
            self.assertFalse(ok_fl)
            self.assertIn("font_floor_violated", r_fl)

            a_good = {
                "available": True,
                "entries": {"p1/s2": {"state": "within", "spill_pt": 0.0, "floor_pt": 11.0, "min_pdf_pt": 12.0}},
                "summary": {"total_spill_pt": 0.0},
            }
            ok_edge, r_edge = geometry.evaluate_micro_refit(
                b_meas, a_good, {"text_overlaps": 0, "text_image_overlaps": 0, "clipped_body_text": 0},
                {"text_overlaps": 0, "text_image_overlaps": 0, "clipped_body_text": 0},
                [{"key": "p1/s2", "floor_pt": 11.0, "to_pt": [12.0]}],
                edge_before={"available": True, "preserved_count": 2},
                edge_after={"available": True, "preserved_count": 1},
            )
            self.assertFalse(ok_edge)
            self.assertEqual(r_edge, "inherited_edge_text_regression")

    def test_non_blocking_completed_status_with_advisories_and_skip_preview_alias(self):
        from fixture import create

        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            inp, work, out = root / "in", root / "work", root / "out"
            spec = create(inp, False)
            args = [
                "--case", str(inp / "case.json"),
                "--input", str(inp),
                "--work", str(work),
                "--output", str(out),
            ]
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(engine.main(["init", *args]), 0)

            sp = work / "spec.json"
            sp.write_text(json.dumps(spec), encoding="utf-8")

            # 1. Verify --skip-preview CLI alias falls back cleanly to XML geometry with status == completed
            with contextlib.redirect_stdout(io.StringIO()):
                rc = engine.main([
                    "build", *args, "--spec", str(sp),
                    "--index", str(work / "material-index.json"), "--skip-preview",
                ])
            self.assertEqual(rc, 0)
            res = _read_json(out / "result.json")
            val = _read_json(out / "validation.json")
            ta = _read_json(out / "template-adaptation-audit.json")
            self.assertEqual(res["status"], "completed")
            self.assertTrue(val["passed"])
            self.assertEqual(val["withheld_pages"], [])
            self.assertNotIn("待复核稿", str(res.get("summary", "")))
            self.assertEqual(ta["edge_band_probe"]["state"], "xml_fallback")
            self.assertEqual(ta["micro_refit"]["state"], "skipped_no_pdf")

            # 2. Verify soft edge-text + micro-refit revert warnings stay in warnings[] and NEVER degrade status!
            fake_probe = {
                "available": True,
                "state": "measured",
                "method": "pdf_word_bbox",
                "layouts": {"/ppt/slideLayouts/slideLayout4.xml": {"top_emu": 0, "bottom_emu": Inches(7.5), "edge_lines": []}},
            }
            fake_edge_ver = {
                "available": True,
                "state": "verified",
                "total_expected": 1,
                "preserved_count": 0,
                "missing_count": 1,
                "all_preserved": False,
                "items": [{"page": 1, "edge": "top", "expected_text": "Conf Header", "preserved": False, "reason": "missing"}],
                "advisories": ["p1: inherited top text 'Conf Header' not intact (missing)"],
            }
            fake_refit = {
                "available": True,
                "state": "reverted",
                "passes_attempted": 1,
                "proposed_edits": [{"key": "p1/s3"}],
                "accepted_edits": [],
                "reverted": True,
                "reason": "overflow_did_not_strictly_decrease",
                "advisories": ["micro_refit reverted to initial draft: overflow_did_not_strictly_decrease"],
            }
            out2 = root / "out2"
            args2 = [
                "--case", str(inp / "case.json"),
                "--input", str(inp),
                "--work", str(work),
                "--output", str(out2),
            ]
            with (
                patch.object(engine, "_find_soffice", return_value="mock-soffice"),
                patch.object(engine, "_try_render_previews", side_effect=lambda p, d, skip=False, pdf_only=False: _synth_pdf_from_pptx(p, d, inflate_overflow=False)),
                patch.object(geometry, "probe_template_edge_bands", return_value=fake_probe),
                patch.object(geometry, "single_pass_micro_refit", side_effect=lambda p, od, prev, *a, **kw: (fake_refit, prev)),
                patch.object(geometry, "verify_edge_lines_in_pdf", return_value=fake_edge_ver),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                rc2 = engine.main([
                    "build", *args2, "--spec", str(sp),
                    "--index", str(work / "material-index.json"),
                ])
            self.assertEqual(rc2, 0)
            res2 = _read_json(out2 / "result.json")
            val2 = _read_json(out2 / "validation.json")
            ta2 = _read_json(out2 / "template-adaptation-audit.json")
            self.assertEqual(res2["status"], "completed")
            self.assertTrue(val2["passed"])
            self.assertEqual(val2["withheld_pages"], [])
            self.assertTrue(any("micro_refit reverted" in w for w in val2["warnings"]), val2["warnings"])
            self.assertTrue(any("Conf Header" in w for w in val2["warnings"]), val2["warnings"])
            self.assertEqual(ta2["micro_refit"]["state"], "reverted")
            self.assertFalse(ta2["edge_text_verification"]["all_preserved"])

            chk = subprocess.run(
                [sys.executable, "-B", str(out2 / "verify_pptx_deck.py"), str(out2), str(inp)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(chk.returncode, 0, chk.stdout + chk.stderr)
            self.assertIn("VERIFY PASS", chk.stdout)


if __name__ == "__main__":
    unittest.main()
