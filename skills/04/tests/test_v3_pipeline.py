#!/usr/bin/env python3
"""v3.0 tests for multistep-scientific-data-analysis: auto SQLite audit query in starter + metrics_reg,
sensitivity-summary.csv, 13-col heatmap annotation, scatter 95pct CI band, and summary_figure.png."""
from __future__ import annotations

import sys
sys.dont_write_bytecode = True

import json
import math
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import unittest
from importlib.util import find_spec

SKILL_DIR = Path(__file__).resolve().parent.parent
ENGINE = SKILL_DIR / "scripts" / "pipeline_engine.py"


class TestPipelineV3(unittest.TestCase):
    def test_v3_sql_metrics_sensitivity_summary_and_composite(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            inp, work, out = root / "in", root / "work", root / "out"
            inp.mkdir()
            rows = []
            for i in range(24):
                g = "A" if i < 12 else "B"
                x = float(i + 1)
                y = (10.0 + 0.5 * x) if g == "A" else (25.0 + 0.5 * x)
                if i == 11:
                    y = 85.0  # clear IQR outlier
                rows.append((g, x, y))
            (inp / "obs.csv").write_text("grp,x,y\n" + "\n".join(f"{g},{x},{y}" for g, x, y in rows) + "\n", encoding="utf-8")
            con = sqlite3.connect(str(inp / "obs.sqlite"))
            con.execute("CREATE TABLE obs (grp TEXT, x REAL, y REAL)")
            con.executemany("INSERT INTO obs VALUES (?, ?, ?)", rows)
            con.commit()
            con.close()
            (inp / "case.json").write_text(json.dumps({"case_id": "PIPE_V3"}), encoding="utf-8")

            r1 = subprocess.run([sys.executable, "-B", str(ENGINE), "init", "--case", str(inp / "case.json"), "--input", str(inp), "--work", str(work), "--output", str(out)], capture_output=True, text=True)
            self.assertEqual(r1.returncode, 0, r1.stdout + r1.stderr)
            starter = json.loads((work / "pipeline-spec.starter.json").read_text(encoding="utf-8"))
            self.assertTrue(starter["sql_queries"] and starter["sql_queries"][0]["id"] == "SQL1")

            starter["cleaning_steps"] = [{"op": "flag_outliers_iqr", "columns": ["y"], "k": 1.5, "flag_col": "_is_outlier"}]
            starter["analyses"] = [
                {"id": "A1", "type": "group_compare", "group_col": "grp", "value_col": "y", "group_order": ["B", "A"]},
                {"id": "A2", "type": "correlation", "x_col": "x", "y_col": "y"},
            ]
            sp = work / "spec.json"
            sp.write_text(json.dumps(starter, indent=2), encoding="utf-8")
            tpl = work / "tpl.md"
            tpl.write_text("SQLite rows={{SQL1.total_rows}}, clean={{n_rows_clean}}, p={{A1.p_primary:.4g}}.\n", encoding="utf-8")
            r2 = subprocess.run(
                [sys.executable, "-B", str(ENGINE), "run", "--spec", str(sp), "--report-template", str(tpl), "--case", str(inp / "case.json"), "--input", str(inp), "--work", str(work), "--output", str(out)],
                capture_output=True, text=True,
            )
            self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
            mreg = json.loads((out / "metrics-registry.json").read_text(encoding="utf-8"))
            self.assertEqual(mreg["SQL1.total_rows"], 24)
            self.assertTrue((out / "sensitivity-summary.csv").is_file())
            self.assertTrue((out / "chart_A2_scatter.svg").is_file())
            has_overview = find_spec("matplotlib") is not None and find_spec("PIL") is not None
            self.assertEqual((out / "summary_figure.png").is_file(), has_overview)
            rep = (out / "analysis-report.md").read_text(encoding="utf-8")
            self.assertIn("SQLite rows=24", rep)
            self.assertIn("Outlier Sensitivity Audit", rep)


if __name__ == "__main__":
    unittest.main()
