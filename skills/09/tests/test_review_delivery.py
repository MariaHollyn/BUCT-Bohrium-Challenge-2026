"""Verify non-blocking advisory warnings vs genuine structural failures on real native slides."""
import contextlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import ppt_engine as engine
try:
    from pptx import Presentation
except ImportError as exc:
    raise RuntimeError("Install python-pptx and Pillow to run native presentation checks.") from exc


def read(path):
    return json.loads(path.read_text(encoding="utf8"))


class ReviewDelivery(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.root = Path(td.name)
        self.inp, self.work, self.out = [self.root / s for s in ("in", "work", "out")]
        from fixture import create
        self.spec = create(self.inp, True)
        case = self.inp / "case.json"
        self.args = ["--case", str(case), "--input", str(self.inp),
                     "--work", str(self.work), "--output", str(self.out)]
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(engine.main(["init", *self.args]), 0)

    def build(self, *extra):
        path = self.work / "plan.json"
        path.write_text(json.dumps(self.spec), encoding="utf8")
        opts = ["build", *self.args, "--spec", str(path),
                "--index", str(self.work / "material-index.json"), "--no-preview", *extra]
        with contextlib.redirect_stdout(io.StringIO()):
            return engine.main(opts)

    def check_completed_with_warning(self, reason):
        validation = read(self.out / "validation.json")
        self.assertTrue(validation["passed"])
        self.assertFalse(validation["review_required"])
        self.assertEqual(validation["withheld_pages"], [])
        self.assertTrue(validation["pptx_verified"])
        self.assertIn(reason, str(validation["warnings"]))
        result = read(self.out / "result.json")
        self.assertEqual(result["status"], "completed")
        self.assertNotIn("待复核稿", str(result.get("summary", "")))
        path = next(f for f in self.out.glob("*.pptx") if "backup" not in f.name)
        deck = Presentation(str(path))
        self.assertEqual(len(deck.slides), 3)
        check = subprocess.run([sys.executable, "-B", self.out / "verify_pptx_deck.py",
                                self.out, self.inp], capture_output=True)
        self.assertEqual(check.returncode, 0, check.stderr)
        self.assertIn(b"VERIFY PASS", check.stdout)
        return deck

    def test_negative_quotation_is_advisory_warning(self):
        answer = self.work / "answer.txt"
        answer.write_text("The statement “technical file checks prove quality” is false.", encoding="utf8")
        self.assertEqual(self.build("--answer-file", str(answer)), 0)
        self.check_completed_with_warning("overclaim_detected")

    def test_one_evidence_failure_still_applies_edits_and_completes(self):
        name = "check_slide"
        original = getattr(engine.evidence, name)
        calls = []

        def first_only(*args, **kwargs):
            calls.append(True)
            if len(calls) == 1:
                raise ValueError("one unresolved page")
            return original(*args, **kwargs)

        with patch.object(engine.evidence, name, side_effect=first_only):
            self.assertEqual(self.build(), 0)
        self.assertTrue(calls)
        deck = self.check_completed_with_warning("one unresolved page")
        # Edit on slide 1 MUST be applied, NOT withheld!
        self.assertIn("93.6%", deck.slides[0].shapes[1].text)
        csm = read(self.out / "claim-source-map.json")
        self.assertEqual(csm[0].get("anchor_status"), "unverified_warning")

    def test_page_audit_unavailable_is_advisory(self):
        with patch.object(engine, "audit_deck", side_effect=RuntimeError("audit offline")):
            self.assertEqual(self.build(), 0)
        self.check_completed_with_warning("audit offline")

    def test_empty_plan_is_not_success(self):
        self.spec["slides"] = []
        self.assertNotEqual(self.build(), 0)
        self.assertFalse(list(self.out.glob("*.pptx")))

    def test_failed_readback_keeps_completed_file_with_warning(self):
        with patch.object(engine.specialist, "review", side_effect=RuntimeError("readback offline")):
            self.assertEqual(self.build(), 0)
        self.check_completed_with_warning("readback offline")
        self.assertIn("readback_incomplete", read(self.out / "page-audit.json"))

    def test_stale_deck_is_not_the_new_result(self):
        self.assertEqual(self.build(), 0)
        self.spec["slides"] = []
        self.assertNotEqual(self.build(), 0)
        self.assertFalse((self.out / "final.pptx").exists())
        self.assertTrue(list(self.work.glob("previous-deck-*/final.pptx")))

    def test_strict_mode_blocks_advisory_flags(self):
        answer = self.work / "claim.txt"
        answer.write_text("Technical file checks prove quality.", encoding="utf8")
        self.assertEqual(self.build("--answer-file", str(answer), "--strict"), 1)
        self.assertEqual(read(self.out / "result.json")["status"], "partial")
        self.assertTrue((self.work / "failed-draft" / "final.pptx").is_file())

    def test_unanchored_replacement_applies_cleanly_without_withholding(self):
        self.spec["slides"][0]["patches"][0]["new"] = "99.9%"
        self.spec["slides"][0].pop("source_anchors", None)
        self.assertEqual(self.build(), 0)
        deck = self.check_completed_with_warning("anchor_warning")
        self.assertIn("99.9%", deck.slides[0].shapes[1].text)
        self.assertNotIn("91.2%", deck.slides[0].shapes[1].text)
        self.assertEqual(deck.slides[1].shapes[1].table.cell(2, 1).text, "85%")
        self.assertEqual(read(self.out / "validation.json")["withheld_pages"], [])
        csm = read(self.out / "claim-source-map.json")
        self.assertEqual(csm[0].get("anchor_status"), "unverified_warning")
        self.assertTrue(csm[0].get("edits_applied"))
