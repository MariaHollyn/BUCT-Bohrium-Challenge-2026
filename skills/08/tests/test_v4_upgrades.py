#!/usr/bin/env python3
"""Targeted v4.1.1 tests for paper-to-slides-architect:
1. Per-slide decorator isolation (no master wipe or stdlib fallback on single-slide decorator fault).
2. Non-blocking CI interval & speaker-note consistency audit (status stays 'completed').
3. PyMuPDF post-render PDF geometry audit (real PDF text/image overlaps, clipping, clean page, no-op fallback).
4. output_contract filename auto-resolution and completed status guarantee.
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
from unittest.mock import patch

SKILL_DIR = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(SKILL_DIR / "scripts"))

import evidence
import native_deck as nd
import ppt_engine as engine


def _read_json(path: pathlib.Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


class TestV4PaperToSlidesUpgrades(unittest.TestCase):
    def _make_workspace(self, root: pathlib.Path):
        inp = root / "input"
        work = root / "work"
        out = root / "output"
        inp.mkdir()
        (inp / "paper.md").write_text(
            "# Study\n\n## Results\n"
            "Group A reached 88.4 ± 0.8% efficiency (95% CI [1.5, 2.7]).\n"
            "Group B reached 72.0 ± 1.2% efficiency (90% CI [2.8, 3.6]).\n",
            encoding="utf-8",
        )
        (inp / "case.json").write_text(
            json.dumps({
                "case_id": "V4_08_TEST",
                "output_contract": {
                    "required_files": ["presentation.pptx", "result.json"],
                    "properties": {
                        "case_id": {"type": "string"},
                        "status": {"type": "string", "enum": ["completed", "partial"]},
                        "primary_pptx": {"type": "string", "value": "presentation.pptx"},
                    },
                },
            }),
            encoding="utf-8",
        )
        args = [
            "--case", str(inp / "case.json"),
            "--input", str(inp),
            "--work", str(work),
            "--output", str(out),
        ]
        with contextlib.redirect_stdout(io.StringIO()):
            rc = engine.main(["init", *args])
        self.assertEqual(rc, 0)
        return inp, work, out, args

    def test_ci_and_notes_consistency_non_blocking(self):
        # Direct helper checks
        spans = [
            {"quote": "Group A: 2.1 (95% CI [1.5, 2.7])", "context": "Group A: 2.1 (95% CI [1.5, 2.7])"},
            {"quote": "Group B: 3.2 (90% CI [2.8, 3.6])", "context": "Group B: 3.2 (90% CI [2.8, 3.6])"},
        ]
        ok_slide = {
            "slide_number": 1,
            "title": "Group A beats baseline",
            "bullets": ["95% CI [1.5, 2.7] confirmed."],
            "speaker_notes": {"emphasis": "Highlight 95% CI [1.5, 2.7]."},
        }
        self.assertEqual(evidence.audit_ci_and_notes_consistency(ok_slide, spans), [])

        bad_interleaved = {
            "slide_number": 1,
            "bullets": ["95% CI [1.5, 3.6] reported."],
            "speaker_notes": {"backup": "90% CI [1.5, 2.7]"},
        }
        warns = evidence.audit_ci_and_notes_consistency(bad_interleaved, spans)
        self.assertTrue(any("slide text" in w for w in warns), warns)
        self.assertTrue(any("speaker_notes" in w for w in warns), warns)

        reversed_ci = {"slide_number": 2, "bullets": ["95% 置信区间（2.7，1.5）"]}
        warns_rev = evidence.audit_ci_and_notes_consistency(reversed_ci, spans)
        self.assertTrue(any("reversed CI" in w for w in warns_rev), warns_rev)

        notes_pm_conflict = {
            "slide_number": 3,
            "bullets": ["Efficiency 88.4 ± 0.8%."],
            "speaker_notes": "Oral note says 88.4 ± 1.9%.",
        }
        warns_pm = evidence.audit_ci_and_notes_consistency(
            notes_pm_conflict, [{"context": "Efficiency 88.4 ± 0.8%."}]
        )
        self.assertTrue(any("conflicts" in w for w in warns_pm), warns_pm)

        # Full build must remain non-blocking with status == "completed" and rc == 0!
        with tempfile.TemporaryDirectory() as td:
            inp, work, out, args = self._make_workspace(pathlib.Path(td))
            spec = {
                "case_id": "V4_08_TEST",
                "mode": "from_template",
                "deck_title": "CI Non-Blocking Audit",
                "time_budget_minutes": 5,
                "slide_count_target": 1,
                "slides": [
                    {
                        "slide_number": 1,
                        "layout_index": 1,
                        "narrative_role": "results",
                        "title": "Efficiency reached 88.4 ± 0.8%",
                        "bullets": ["Interleaved 95% CI [1.5, 3.6] triggers advisory warning only."],
                        "speaker_notes": "Oral note mentions 88.4 ± 1.9% and 90% CI [1.5, 2.7].",
                        "seconds": 60,
                        "source_anchors": [
                            {"source_rel": "paper.md", "locator": "Results", "quote": "Group A reached 88.4 ± 0.8% efficiency (95% CI [1.5, 2.7])."},
                            {"source_rel": "paper.md", "locator": "Results", "quote": "Group B reached 72.0 ± 1.2% efficiency (90% CI [2.8, 3.6])."},
                        ],
                    }
                ],
            }
            sp = work / "spec.json"
            sp.write_text(json.dumps(spec), encoding="utf-8")
            with contextlib.redirect_stdout(io.StringIO()):
                rc = engine.main([
                    "build", *args, "--spec", str(sp),
                    "--index", str(work / "material-index.json"), "--no-preview",
                ])
            self.assertEqual(rc, 0)
            res = _read_json(out / "result.json")
            val = _read_json(out / "validation.json")
            csm = _read_json(out / "claim-source-map.json")
            self.assertEqual(res["status"], "completed")
            self.assertEqual(res["primary_pptx"], "presentation.pptx")
            self.assertTrue((out / "presentation.pptx").is_file())
            self.assertTrue(val["passed"])
            self.assertTrue(any("CI interval" in w or "conflicts" in w for w in val["warnings"]), val["warnings"])
            self.assertTrue(csm[0].get("ci_notes_warnings"))

    def test_per_slide_decorator_isolation_keeps_master_and_completed(self):
        try:
            from pptx import Presentation
        except ImportError as exc:
            raise RuntimeError("python-pptx required") from exc
        with tempfile.TemporaryDirectory() as td:
            inp, work, out, args = self._make_workspace(pathlib.Path(td))
            # Create a custom template with distinctive title slide
            tpl = Presentation()
            tpl.save(str(inp / "custom_tpl.pptx"))
            with contextlib.redirect_stdout(io.StringIO()):
                engine.main(["init", *args])

            spec = {
                "case_id": "V4_08_TEST",
                "mode": "from_template",
                "template_rel": "custom_tpl.pptx",
                "deck_title": "Isolation Deck",
                "slide_count_target": 2,
                "slides": [
                    {
                        "slide_number": 1,
                        "layout_index": 0,
                        "narrative_role": "cover",
                        "title": "Slide One Clean",
                        "bullets": ["88.4 ± 0.8% efficiency"],
                        "speaker_notes": "Introduce slide one.",
                        "source_anchors": [
                            {"source_rel": "paper.md", "locator": "Results", "quote": "Group A reached 88.4 ± 0.8% efficiency (95% CI [1.5, 2.7])."}
                        ],
                    },
                    {
                        "slide_number": 2,
                        "layout_index": 1,
                        "narrative_role": "evidence",
                        "title": "Slide Two With Faulty Media",
                        "bullets": ["72.0 ± 1.2% baseline"],
                        "image_rel": "nonexistent_figure.png",
                        "kpi_cards": [{"label": "Eff", "value": "72.0%"}],
                        "speaker_notes": "Explain slide two.",
                        "source_anchors": [
                            {"source_rel": "paper.md", "locator": "Results", "quote": "Group B reached 72.0 ± 1.2% efficiency (90% CI [2.8, 3.6])."}
                        ],
                    },
                ],
            }
            sp = work / "spec.json"
            sp.write_text(json.dumps(spec), encoding="utf-8")
            with contextlib.redirect_stdout(io.StringIO()):
                rc = engine.main([
                    "build", *args, "--spec", str(sp),
                    "--index", str(work / "material-index.json"), "--no-preview",
                ])
            self.assertEqual(rc, 0)
            res = _read_json(out / "result.json")
            pa = _read_json(out / "page-audit.json")
            self.assertEqual(res["status"], "completed")
            self.assertEqual(res["pptx_backend"], "python_pptx")
            self.assertEqual(res["actual_slide_count"], 2)
            self.assertEqual(pa.get("template_parts_changed"), [])

    def test_pymupdf_geometry_audit_real_pdf_and_noop_fallback(self):
        pm = nd._load_pymupdf()
        self.assertIsNotNone(pm, "PyMuPDF expected in local test environment")
        try:
            from PIL import Image
        except ImportError as exc:
            raise RuntimeError("Pillow required") from exc

        doc = pm.open()
        # Page 1: Clean layout (separated title, body, and image)
        p1 = doc.new_page(width=960, height=540)
        p1.insert_textbox(pm.Rect(40, 30, 880, 90), "Clean Action Title for Slide 1", fontsize=24)
        p1.insert_textbox(pm.Rect(40, 140, 440, 420), "Concise bullet one.\nConcise bullet two.", fontsize=16)
        img_buf = io.BytesIO()
        Image.new("RGB", (200, 150), (30, 90, 150)).save(img_buf, format="PNG")
        p1.insert_image(pm.Rect(500, 150, 880, 420), stream=img_buf.getvalue())

        page1_dict = {"page": 1}
        w1 = nd.audit_pdf_page_geometry(p1, page1_dict, 1)
        g1 = page1_dict["pdf_geometry"]
        self.assertTrue(g1["available"])
        self.assertEqual(g1["text_overlaps"], [])
        self.assertEqual(g1["text_image_overlaps"], [])
        self.assertEqual(g1["clipped_body_text_count"], 0)
        self.assertEqual(g1["clipped_image_count"], 0)
        self.assertFalse(g1["dense_overflow"])
        self.assertEqual(w1, [])

        # Page 2: Deliberate text-text overlap, text-image overlap, and out-of-page image clipping
        p2 = doc.new_page(width=960, height=540)
        p2.insert_textbox(pm.Rect(80, 180, 460, 290), "First overlapping body block line A\nLine B", fontsize=16)
        p2.insert_textbox(pm.Rect(100, 195, 480, 305), "Second overlapping body block line C\nLine D", fontsize=16)
        p2.insert_image(pm.Rect(85, 185, 420, 340), stream=img_buf.getvalue())
        p2.insert_image(pm.Rect(820, 200, 1020, 380), stream=img_buf.getvalue())

        page2_dict = {"page": 2}
        w2 = nd.audit_pdf_page_geometry(p2, page2_dict, 2)
        g2 = page2_dict["pdf_geometry"]
        self.assertTrue(g2["available"])
        self.assertTrue(g2["text_overlaps"], g2)
        self.assertTrue(g2["text_image_overlaps"], g2)
        self.assertGreaterEqual(g2["clipped_image_count"], 1, g2)
        self.assertTrue(any("text-text overlap" in x for x in w2), w2)
        self.assertTrue(any("text-image overlap" in x for x in w2), w2)
        self.assertTrue(any("clipped foreground images" in x for x in w2), w2)

        summary = nd.summarize_pdf_geometry([page1_dict, page2_dict])
        self.assertTrue(summary["available"])
        self.assertEqual(summary["pages_audited"], 2)
        self.assertEqual(summary["text_overlap_pages"], [2])
        self.assertEqual(summary["text_image_overlap_pages"], [2])
        self.assertEqual(summary["clipped_image_pages"], [2])
        doc.close()

        # Graceful no-op when PyMuPDF unavailable or non-PDF page passed
        noop_page = {"page": 1}
        self.assertEqual(nd.audit_pdf_page_geometry(object(), noop_page, 1), [])
        self.assertFalse(noop_page["pdf_geometry"]["available"])
        with patch.object(nd, "_load_pymupdf", return_value=None):
            self.assertIsNone(nd._load_pymupdf())


if __name__ == "__main__":
    unittest.main()
