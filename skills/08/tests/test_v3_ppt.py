#!/usr/bin/env python3
"""v3.0 tests for paper-to-slides-architect: broadened structural/citation reference exclusion,
content-proportional native table column widths, and auditable evidence-map.md / evidence-map.csv."""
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


class TestPpt08V3(unittest.TestCase):
    def test_v3_structural_refs_and_evidence_map(self) -> None:
        cleaned = ev.strip_structural_refs("Model 1 and Aim 2 outperform baseline [1,2] in Experiment 3 by 14.5%.")
        nums = [n for n, _ in ev.quantities(cleaned)]
        self.assertEqual(nums, ["14.5"])

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            inp, work, out = root / "in", root / "work", root / "out"
            inp.mkdir()
            paper = "# Study\nModel A achieved 94.2% accuracy across 120 samples in Experiment 1.\nBaseline achieved 81.0% accuracy.\n"
            (inp / "paper.md").write_text(paper, encoding="utf-8")
            (inp / "case.json").write_text(json.dumps({"case_id": "PPT08_V3"}), encoding="utf-8")
            r1 = subprocess.run([sys.executable, "-B", str(ENGINE), "init", "--case", str(inp / "case.json"), "--input", str(inp), "--work", str(work), "--output", str(out)], capture_output=True, text=True)
            self.assertEqual(r1.returncode, 0, r1.stdout + r1.stderr)
            spec = {
                "case_id": "PPT08_V3",
                "mode": "from_template",
                "deck_title": "Model Comparison",
                "audience": "researchers",
                "time_budget_minutes": 5,
                "slide_count_target": 1,
                "slides": [
                    {
                        "slide_number": 1,
                        "narrative_role": "results",
                        "seconds": 240,
                        "title": "Model A Reaches 94.2% Accuracy in Experiment 1",
                        "bullets": ["Result: Model A achieved 94.2% accuracy vs Baseline 81.0% across 120 samples [1]."],
                        "table": {"headers": ["Method", "Accuracy", "Samples", "Protocol", "Notes", "Status"], "rows": [["Model A", "94.2%", "120", "Exp 1", "Primary", "Verified"], ["Baseline", "81.0%", "120", "Exp 1", "Ref", "Verified"]]},
                        "speaker_notes": {"transition": "Moving to quantitative comparison.", "emphasis": "Highlight 94.2% vs 81.0%.", "backup": "Limited to 120 samples."},
                        "source_anchors": [{"source_rel": "paper.md", "locator": "L1-L3", "quote": "Model A achieved 94.2% accuracy across 120 samples in Experiment 1. Baseline achieved 81.0% accuracy."}],
                        "uncertainty_note": "Single-dataset evaluation; external generalization pending.",
                    }
                ],
            }
            sp = work / "spec.json"
            sp.write_text(json.dumps(spec, indent=2), encoding="utf-8")
            r2 = subprocess.run(
                [sys.executable, "-B", str(ENGINE), "build", "--spec", str(sp), "--case", str(inp / "case.json"), "--input", str(inp), "--index", str(work / "material-index.json"), "--work", str(work), "--output", str(out), "--no-preview"],
                capture_output=True, text=True,
            )
            self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
            self.assertTrue((out / "evidence-map.md").is_file())
            self.assertTrue((out / "evidence-map.csv").is_file())
            em_txt = (out / "evidence-map.md").read_text(encoding="utf-8")
            self.assertIn("Model A Reaches 94.2% Accuracy", em_txt)


if __name__ == "__main__":
    unittest.main()
