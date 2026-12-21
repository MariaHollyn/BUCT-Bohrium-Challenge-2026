#!/usr/bin/env python3
"""v2.4 tests for multistep-scientific-data-analysis: 5-stage checkpoints, report-template.starter.md,
300-DPI PNG/PDF previews for scatter/heatmap/OLS, charts overview sheet, and non-empty answer_markdown fallback."""
from __future__ import annotations

import sys
sys.dont_write_bytecode = True

import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from importlib.util import find_spec

SKILL_DIR = Path(__file__).resolve().parent.parent
ENGINE = SKILL_DIR / "scripts" / "pipeline_engine.py"


class TestPipelineV24(unittest.TestCase):
    def test_v24_five_stage_checkpoints_all_chart_previews_and_answer_fallback(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            inp, work, out = root / "in", root / "work", root / "out"
            inp.mkdir()
            rows = ["grp,x1,x2,y"]
            for i in range(1, 13):
                rows.append(f"A,{i},{i * 0.5 + 1.0},{2.1 * i + 3.0 + (i % 3) * 0.4}")
                rows.append(f"B,{i},{i * 0.5 + 2.5},{3.4 * i + 8.0 + (i % 2) * 0.5}")
            (inp / "exp.csv").write_text("\n".join(rows) + "\n", encoding="utf-8")
            (inp / "case.json").write_text(json.dumps({"case_id": "PIPE_V24"}), encoding="utf-8")
            (inp / "task.md").write_text("Analyze group differences, correlation matrix, and OLS regression.", encoding="utf-8")

            r1 = subprocess.run([sys.executable, "-B", str(ENGINE), "init", "--case", str(inp / "case.json"), "--input", str(inp), "--work", str(work), "--output", str(out)], capture_output=True, text=True)
            self.assertEqual(r1.returncode, 0, r1.stdout + r1.stderr)
            self.assertTrue((work / "report-template.starter.md").is_file())
            brief = (work / "case-brief.md").read_text(encoding="utf-8")
            self.assertIn("Recommended 5-Stage Blueprint", brief)

            spec = {
                "case_id": "PIPE_V24",
                "primary_source": {"type": "file", "file": "exp.csv"},
                "cleaning_steps": [{"op": "flag_outliers_iqr", "columns": ["y"], "k": 1.5, "flag_col": "_is_outlier"}],
                "analyses": [
                    {"id": "A1", "type": "group_compare", "group_col": "grp", "value_col": "y"},
                    {"id": "A2", "type": "correlation", "x_col": "x1", "y_col": "y"},
                    {"id": "A3", "type": "corr_matrix", "columns": ["x1", "x2", "y"]},
                    {"id": "A4", "type": "ols_regression", "y_col": "y", "x_cols": ["x1", "x2"]},
                ],
            }
            sp = work / "spec.json"
            sp.write_text(json.dumps(spec, indent=2), encoding="utf-8")
            # Run WITHOUT --report-template to verify non-empty answer_markdown fallback + 5 stage checkpoints
            r2 = subprocess.run([sys.executable, "-B", str(ENGINE), "run", "--spec", str(sp), "--case", str(inp / "case.json"), "--input", str(inp), "--work", str(work), "--output", str(out)], capture_output=True, text=True)
            self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
            res = json.loads((out / "result.json").read_text(encoding="utf-8"))
            self.assertTrue(res["result"]["answer_markdown"].strip())
            self.assertEqual(len(res["result"]["stage_checkpoints"]), 5)
            self.assertTrue((out / "stage-checkpoints.json").is_file())
            has_mpl = find_spec("matplotlib") is not None
            has_overview = has_mpl and find_spec("PIL") is not None
            for stem in ("chart_A2_scatter", "chart_A3_heatmap", "chart_A4_pred_vs_actual"):
                self.assertTrue((out / (stem + ".svg")).is_file())
                self.assertEqual((out / (stem + ".png")).is_file(), has_mpl)
            self.assertEqual((work / "pipeline_charts_overview.png").is_file(), has_overview)


if __name__ == "__main__":
    unittest.main()
