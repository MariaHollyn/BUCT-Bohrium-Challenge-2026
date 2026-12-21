#!/usr/bin/env python3
"""Offline regression suite for multistep-scientific-data-analysis v2.0.0."""

from __future__ import annotations

import sys
sys.dont_write_bytecode = True

import pathlib
import sqlite3
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
ENGINE = ROOT / "scripts" / "pipeline_engine.py"
sys.path.insert(0, str(ROOT / "scripts"))

import core_guardrails as cg


def _run(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(ENGINE), *args], capture_output=True, text=True, encoding="utf-8", errors="replace")


class TestMultistepDataAnalysis(unittest.TestCase):
    def test_cli_help_and_zero_pycache(self):
        for sub in ([], ["init"], ["run"]):
            self.assertEqual(_run(*sub, "--help").returncode, 0)
        self.assertEqual(list(ROOT.rglob("*.pyc")), [])

    def test_sqlite_readonly_blocks_mutating_sql_and_runs_audit(self):
        with tempfile.TemporaryDirectory() as td:
            b = pathlib.Path(td)
            inp, wrk, out = b / "in", b / "wk", b / "out"
            inp.mkdir()
            dbp = inp / "lab.sqlite"
            cn = sqlite3.connect(str(dbp))
            cn.execute("CREATE TABLE samples (id INT, grp TEXT, y REAL)")
            cn.executemany("INSERT INTO samples VALUES (?,?,?)", [(i, "A" if i < 6 else "B", 10.0 + i) for i in range(12)])
            cn.commit()
            cn.close()
            cg.write_json_lf(inp / "case.json", {"case_id": "SQL-01"})
            cg.write_json_lf(wrk / "ok.json", {
                "case_id": "SQL-01",
                "primary_source": {"type": "sqlite", "file": "lab.sqlite", "table": "samples"},
                "sql_queries": [{"id": "Q1", "file": "lab.sqlite", "sql": "SELECT grp, COUNT(*) AS n, AVG(y) AS mu FROM samples GROUP BY grp"}],
                "analyses": [{"id": "G1", "type": "group_compare", "group_col": "grp", "value_col": "y"}],
            })
            p_ok = _run("run", "--spec", str(wrk / "ok.json"), "--input", str(inp), "--case", str(inp / "case.json"), "--work", str(wrk), "--output", str(out))
            self.assertEqual(p_ok.returncode, 0, p_ok.stderr + p_ok.stdout)
            self.assertTrue((out / "sql-audit.json").is_file())
            sa = cg.read_json_strict(out / "sql-audit.json")
            self.assertEqual(sa["queries"][0]["row_count"], 2)

            cg.write_json_lf(wrk / "bad.json", {
                "case_id": "SQL-01",
                "primary_source": {"type": "sqlite", "file": "lab.sqlite", "sql": "DELETE FROM samples;"},
            })
            p_bad = _run("run", "--spec", str(wrk / "bad.json"), "--input", str(inp), "--work", str(wrk), "--output", str(out))
            self.assertNotEqual(p_bad.returncode, 0)

    def test_csv_sqlite_parity_and_full_14col_brief(self):
        with tempfile.TemporaryDirectory() as td:
            b = pathlib.Path(td)
            inp, wrk, out = b / "in", b / "wk", b / "out"
            inp.mkdir()
            cols = [f"feat_{i}" for i in range(1, 15)]
            lines = [",".join(cols)] + [",".join(str(r + i * 0.1) for i in range(14)) for r in range(8)]
            cg.write_text_lf(inp / "wide.csv", "\n".join(lines) + "\n")
            dbp = inp / "wide.db"
            cn = sqlite3.connect(str(dbp))
            cn.execute(f"CREATE TABLE wide ({', '.join(c + ' REAL' for c in cols)})")
            for r in range(8):
                cn.execute(f"INSERT INTO wide VALUES ({','.join(['?']*14)})", [r + i * 0.1 for i in range(14)])
            cn.commit()
            cn.close()
            cg.write_json_lf(inp / "case.json", {"case_id": "WIDE-14"})
            self.assertEqual(_run("init", "--input", str(inp), "--work", str(wrk), "--output", str(out)).returncode, 0)
            brief = (wrk / "case-brief.md").read_text(encoding="utf-8")
            self.assertIn("feat_14", brief)
            inv = cg.read_json_strict(wrk / "data-inventory.json")
            self.assertTrue(inv["source_parity"][0]["row_count_match"])
            self.assertEqual(inv["source_parity"][0]["mean_diffs_gt_1e6"], {})
            self.assertTrue((wrk / "data-dictionary.starter.csv").is_file())

    def test_multigroup_posthoc_sensitivity_and_charts(self):
        with tempfile.TemporaryDirectory() as td:
            b = pathlib.Path(td)
            inp, wrk, out = b / "in", b / "wk", b / "out"
            inp.mkdir()
            rows = ["species,val"]
            for x in (1.1, 1.2, 1.0, 1.3, 1.15, 1.25): rows.append(f"s1,{x}")
            for x in (3.0, 3.2, 2.9, 3.1, 3.05, 3.15): rows.append(f"s2,{x}")
            for x in (5.0, 5.1, 4.9, 5.2, 5.05, 25.0): rows.append(f"s3,{x}")
            cg.write_text_lf(inp / "iris_like.csv", "\n".join(rows) + "\n")
            cg.write_json_lf(inp / "case.json", {"case_id": "GRP-3"})
            cg.write_json_lf(wrk / "spec.json", {
                "case_id": "GRP-3", "primary_source": {"type": "file", "file": "iris_like.csv"},
                "cleaning_steps": [{"op": "flag_outliers_iqr", "columns": ["val"], "k": 1.5}],
                "analyses": [{"id": "A1", "type": "group_compare", "group_col": "species", "value_col": "val"}],
            })
            p = _run("run", "--spec", str(wrk / "spec.json"), "--input", str(inp), "--case", str(inp / "case.json"), "--work", str(wrk), "--output", str(out))
            self.assertEqual(p.returncode, 0, p.stderr + p.stdout)
            res = cg.read_json_strict(out / "result.json")["result"]
            a1 = res["analyses"][0]
            self.assertEqual(len(a1["pairwise_posthoc"]), 3)
            self.assertIn("sensitivity_without_outliers_p", a1)
            self.assertTrue((out / "chart_A1.svg").is_file())
            self.assertTrue((out / "stats-summary.csv").is_file())

    def test_ols_se_vif_cv5_and_derive_column(self):
        with tempfile.TemporaryDirectory() as td:
            b = pathlib.Path(td)
            inp, wrk, out = b / "in", b / "wk", b / "out"
            inp.mkdir()
            rows = ["cement,water,age,strength"]
            for i in range(1, 36):
                c = 200.0 + 8.0 * i
                w = 160.0 + (i % 5) * 6.0
                age = 7.0 + (i % 7) * 14.0
                wc = w / c
                s = 55.0 - 30.0 * wc + 0.15 * age + (0.2 if i % 2 == 0 else -0.2)
                rows.append(f"{c},{w},{age},{s:.4f}")
            cg.write_text_lf(inp / "conc.csv", "\n".join(rows) + "\n")
            cg.write_json_lf(inp / "case.json", {"case_id": "CONC-01"})
            cg.write_json_lf(wrk / "spec.json", {
                "case_id": "CONC-01", "primary_source": {"type": "file", "file": "conc.csv"},
                "cleaning_steps": [
                    {"op": "derive_column", "column": "wc_ratio", "expr": "water / cement"},
                    {"op": "standardize_zscore", "columns": ["age"]},
                ],
                "analyses": [{"id": "M1", "type": "ols_regression", "y_col": "strength", "x_cols": ["wc_ratio", "age"]}],
            })
            p = _run("run", "--spec", str(wrk / "spec.json"), "--input", str(inp), "--case", str(inp / "case.json"), "--work", str(wrk), "--output", str(out))
            self.assertEqual(p.returncode, 0, p.stderr + p.stdout)
            reg = cg.read_json_strict(out / "metrics-registry.json")
            self.assertGreater(reg["M1.r2"], 0.98)
            self.assertGreater(reg["M1.cv5_r2"], 0.97)
            self.assertIn("M1.vif.wc_ratio", reg)
            self.assertTrue((out / "chart_M1_pred_vs_actual.svg").is_file())

    def test_corr_matrix_chi_square_and_format_backfill(self):
        with tempfile.TemporaryDirectory() as td:
            b = pathlib.Path(td)
            inp, wrk, out = b / "in", b / "wk", b / "out"
            inp.mkdir()
            rows = ["a,b,x,y"] + [f"{'P' if i < 12 else 'Q'},{'Y' if i < 11 else 'N'},{i},{3*i+1}" for i in range(24)]
            cg.write_text_lf(inp / "t.csv", "\n".join(rows) + "\n")
            cg.write_json_lf(inp / "case.json", {"case_id": "CC-01"})
            cg.write_json_lf(wrk / "spec.json", {
                "case_id": "CC-01", "primary_source": {"type": "file", "file": "t.csv"},
                "analyses": [
                    {"id": "C1", "type": "corr_matrix", "columns": ["x", "y"]},
                    {"id": "X1", "type": "chi_square", "col_a": "a", "col_b": "b"},
                ],
            })
            cg.write_text_lf(wrk / "tpl.md", "r={{C1.max_abs_r:.3f}}, V={{X1.cramers_v:.3f}}, p_adj={{X1.p_adj_holm:.4g}}.")
            p = _run("run", "--spec", str(wrk / "spec.json"), "--report-template", str(wrk / "tpl.md"), "--input", str(inp), "--case", str(inp / "case.json"), "--work", str(wrk), "--output", str(out))
            self.assertEqual(p.returncode, 0, p.stderr + p.stdout)
            md = (out / "analysis-report.md").read_text(encoding="utf-8")
            self.assertIn("r=1.000", md)
            self.assertTrue((out / "correlation-matrix_C1.csv").is_file())
            self.assertTrue((out / "chart_C1_heatmap.svg").is_file())

    def test_minimal_demo_and_reproduce_pipeline_py(self):
        demo = ROOT / "examples" / "minimal-demo"
        with tempfile.TemporaryDirectory() as td:
            b = pathlib.Path(td)
            wrk, out = b / "wk", b / "out"
            self.assertEqual(_run("init", "--case", str(demo / "sample-case.json"), "--input", str(demo), "--work", str(wrk), "--output", str(out)).returncode, 0)
            self.assertEqual(_run("run", "--spec", str(wrk / "pipeline-spec.starter.json"), "--case", str(demo / "sample-case.json"), "--input", str(demo), "--work", str(wrk), "--output", str(out)).returncode, 0)
            pr = subprocess.run([
                sys.executable, "-B", str(out / "reproduce_pipeline.py"),
                "--engine", str(ENGINE), "--input", str(demo), "--case", str(demo / "sample-case.json"),
                "--work", str(b / "rw"), "--output", str(b / "ro"),
            ], capture_output=True, text=True, encoding="utf-8")
            self.assertEqual(pr.returncode, 0, pr.stderr + pr.stdout)
            self.assertTrue((b / "ro" / "result.json").is_file())

    def test_ablation_passes(self):
        p = subprocess.run([sys.executable, "-B", str(ROOT / "benchmarks" / "run_ablation.py")], capture_output=True, text=True, encoding="utf-8", errors="replace")
        self.assertEqual(p.returncode, 0, p.stderr + p.stdout)
        self.assertIn("7/7 PASS", p.stdout)


if __name__ == "__main__":
    unittest.main()
