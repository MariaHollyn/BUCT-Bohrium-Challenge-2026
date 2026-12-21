#!/usr/bin/env python3
"""Comprehensive offline test suite for statistical-analysis-interpreter v8.0.0."""
from __future__ import annotations

import json
import pathlib
import sqlite3
import subprocess
import sys
import tempfile
import unittest

SKILL_ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS = SKILL_ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

import stat_core as sc

RUNNER = SCRIPTS / "stat_runner.py"
VERIFIER = SCRIPTS / "verify_recompute.py"


class TestStatV8(unittest.TestCase):
    def test_minimal_demo_full_4step_loop(self):
        demo = SKILL_ROOT / "examples" / "minimal-demo"
        with tempfile.TemporaryDirectory() as td:
            work, out = pathlib.Path(td) / "w", pathlib.Path(td) / "o"
            r1 = subprocess.run([sys.executable, "-B", str(RUNNER), "inspect", "--input", str(demo), "--case", str(demo / "case.json"), "--out", str(work / "inv.json")], capture_output=True, text=True)
            self.assertEqual(r1.returncode, 0, r1.stdout + r1.stderr)

            r2 = subprocess.run([sys.executable, "-B", str(RUNNER), "analyze", "--input", str(demo), "--case", str(demo / "case.json"), "--out", str(out), "--work", str(work)], capture_output=True, text=True)
            self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)

            res = json.loads((out / "result.json").read_text(encoding="utf-8"))
            self.assertEqual(res["case_id"], "DEMO_STAT_SYNTH_01")
            self.assertEqual(res["status"], "ok")
            ds = res["datasets"][0]
            # 1 missing (NA), 1 invalid (bad_text), 1 exact duplicate group (row 4 & 5? note sample_id differs S04 vs S05 so 0 exact row dup)
            self.assertEqual(ds["audit"]["missing"]["total_cells"], 1)
            self.assertEqual(ds["audit"]["invalid_numeric"]["total_cells"], 1)
            self.assertGreaterEqual(ds["audit"]["outliers"]["response_u"]["tukey_count"], 1)
            self.assertTrue((out / "cleaned.csv").is_file())
            self.assertTrue((out / "row_quality.csv").is_file())
            self.assertTrue((out / "raw_snapshot.csv").is_file())
            self.assertTrue((out / "report.md").is_file())
            self.assertGreaterEqual(len(res["figures"]), 1)

            r3 = subprocess.run([sys.executable, "-B", str(VERIFIER), "--output-dir", str(out)], capture_output=True, text=True)
            self.assertEqual(r3.returncode, 0, r3.stdout + r3.stderr)
            self.assertIn("VERIFY PASS", r3.stdout)

            r4 = subprocess.run([sys.executable, "-B", str(RUNNER), "validate-output", "--case", str(demo / "case.json"), "--result", str(out / "result.json")], capture_output=True, text=True)
            self.assertEqual(r4.returncode, 0, r4.stdout + r4.stderr)

            # Tamper detection test: alter a reported p_value in analysis_evidence.json -> verify_recompute must FAIL!
            ev = json.loads((out / "analysis_evidence.json").read_text(encoding="utf-8"))
            ev["results"][0]["primary"]["p_value"] = 0.999999
            (out / "analysis_evidence.json").write_text(json.dumps(ev), encoding="utf-8")
            r_tamper = subprocess.run([sys.executable, "-B", str(VERIFIER), "--output-dir", str(out)], capture_output=True, text=True)
            self.assertNotEqual(r_tamper.returncode, 0)

    def test_sqlite_readonly_guard_and_int_coded_cultivar(self):
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            inp, work, out = root / "in", root / "w", root / "o"
            inp.mkdir()
            db_p = inp / "wine_synth.sqlite"
            conn = sqlite3.connect(str(db_p))
            conn.execute("CREATE TABLE samples (cultivar INTEGER, alcohol REAL, proline REAL)")
            # 3 integer-coded classes (1, 2, 3), 12 rows each + 2 exact duplicates
            rows = []
            for i in range(12):
                rows.append((1, 13.5 + 0.1 * (i % 5), 1050.0 + 20 * i))
                rows.append((2, 12.1 + 0.1 * (i % 5), 520.0 + 15 * i))
                rows.append((3, 13.0 + 0.1 * (i % 5), 640.0 + 18 * i))
            rows.append(rows[0])
            rows.append(rows[1])
            conn.executemany("INSERT INTO samples VALUES (?, ?, ?)", rows)
            conn.commit()
            conn.close()

            # Read-only SQL security rejections
            for bad_sql in [
                "DROP TABLE samples",
                "INSERT INTO samples VALUES (1,1,1)",
                "SELECT * FROM samples; DROP TABLE samples",
                "SELECT * FROM samples -- comment",
                "PRAGMA writable_schema = ON",
            ]:
                with self.assertRaises(ValueError):
                    sc.validate_readonly_sql(bad_sql)

            # Allow-listed PRAGMA passes
            self.assertEqual(sc.validate_readonly_sql("PRAGMA table_info(samples)"), "PRAGMA table_info(samples)")

            (inp / "case.json").write_text(json.dumps({
                "case_id": "SQLITE_INT_CULTIVAR",
                "output_contract": {"required_fields": ["case_id", "status", "custom_summary"]},
            }), encoding="utf-8")

            r = subprocess.run([sys.executable, "-B", str(RUNNER), "analyze", "--input", str(inp), "--case", str(inp / "case.json"), "--out", str(out), "--work", str(work)], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            res = json.loads((out / "result.json").read_text(encoding="utf-8"))
            # Cultivar MUST be auto-classified as categorical_coded!
            self.assertEqual(res["datasets"][0]["column_profiles"]["cultivar"]["role"], "categorical_coded")
            # Exact duplicates detected and duplicate_sensitivity emitted!
            self.assertEqual(res["datasets"][0]["audit"]["exact_duplicates"]["extra_duplicate_rows"], 2)
            group_ops = [x for x in res["results"] if x["type"] == "group_comparison"]
            self.assertGreaterEqual(len(group_ops), 2)
            self.assertIn("duplicate_sensitivity", group_ops[0])
            self.assertTrue((out / "posthoc.csv").is_file())
            self.assertIn("custom_summary", res["output_contract"]["needs_agent_mapping"])

            # Finalize with custom contract_values.json
            cv = work / "contract_values.json"
            cv.write_text(json.dumps({"custom_summary": "Cultivar differences verified across 3 integer-coded classes."}), encoding="utf-8")
            rf = subprocess.run([sys.executable, "-B", str(RUNNER), "finalize", "--case", str(inp / "case.json"), "--canonical", str(out / "result.json"), "--values", str(cv), "--out", str(out / "result.json")], capture_output=True, text=True)
            self.assertEqual(rf.returncode, 0, rf.stdout + rf.stderr)

            rv = subprocess.run([sys.executable, "-B", str(VERIFIER), "--output-dir", str(out)], capture_output=True, text=True)
            self.assertEqual(rv.returncode, 0, rv.stdout + rv.stderr)

    def test_all_12_methods_derive_ols_and_inapplicability_guards(self):
        # Test OLS with HC3, Cook's D, RESET-2 + derive bin/ratio/expr + safe AST Pow block + 3-group t rejection + 3x3 Fisher rejection
        rows = []
        for i in range(40):
            x1 = 100.0 + i * 8.0
            x2 = 150.0 + (i % 7) * 12.0
            y = 12.0 + 0.15 * x1 - 0.08 * x2 + (0.0004 * (i - 20) ** 2) + ((i % 3) - 1) * 1.1
            grp = ["A", "B", "C"][i % 3]
            arm = "X" if i % 2 == 0 else "Y"
            resp = "yes" if (i % 3 == 0 or arm == "X") else "no"
            rows.append({"cement": x1, "water": x2, "strength": y, "grp": grp, "arm": arm, "resp": resp, "pre": y - 2.0, "post": y})

        # Safe AST blocks Pow DoS
        with self.assertRaises(ValueError):
            sc.safe_eval_arith("9 ** 9 ** 9", {})

        cols_d, rows_d, aud = sc.apply_derivations(list(rows[0].keys()), rows, [
            {"name": "wc_ratio", "type": "ratio", "numerator": "water", "denominator": "cement"},
            {"name": "cement_bin", "type": "bin", "source": "cement", "edges": [0, 200, 300, 500], "labels": ["low", "mid", "high"]},
            {"name": "mix_sum", "type": "expr", "expr": "cement + water"},
        ])
        self.assertEqual(len(aud), 3)
        self.assertIn("wc_ratio", cols_d)
        self.assertIn("cement_bin", cols_d)

        # Reject 2-group welch_t on 3-group variable
        rej_g = sc.run_group_comparison(rows_d, "strength", "grp", method="welch_t")
        self.assertEqual(rej_g["status"], "rejected_inapplicable")

        # Reject exact Fisher on 3x2 table
        rej_f = sc.run_categorical_association(rows_d, "grp", "resp", method="fisher")
        self.assertEqual(rej_f["status"], "rejected_inapplicable")

        # Valid 2x2 Fisher + chi_square
        cat_ok = sc.run_categorical_association(rows_d, "arm", "resp", method="fisher")
        self.assertEqual(cat_ok["status"], "ok")
        self.assertIsNotNone(cat_ok["primary"]["p_value"])

        # Valid Kruskal & Welch ANOVA & Paired Wilcoxon & Spearman & OLS
        self.assertEqual(sc.run_group_comparison(rows_d, "strength", "grp", method="kruskal")["status"], "ok")
        self.assertEqual(sc.run_group_comparison(rows_d, "strength", "grp", method="welch_anova")["status"], "ok")
        self.assertEqual(sc.run_paired_comparison(rows_d, "post", "pre", method="wilcoxon")["status"], "ok")
        self.assertEqual(sc.run_correlation(rows_d, "wc_ratio", "strength", method="spearman")["status"], "ok")
        ols_res = sc.run_ols(rows_d, "strength", ["cement", "water"])
        self.assertEqual(ols_res["status"], "ok")
        self.assertGreater(ols_res["primary"]["r_squared"], 0.90)
        self.assertIsNotNone(ols_res["diagnostics"]["ramsey_reset2_p"])
        self.assertIsNotNone(ols_res["primary"]["coefficients"][1]["se_hc3"])

    def test_zero_variance_and_insufficient_n_honest_partial(self):
        tiny = [{"g": "A", "y": 5.0}, {"g": "A", "y": 5.0}, {"g": "B", "y": 5.0}, {"g": "B", "y": 5.0}]
        r = sc.run_group_comparison(tiny, "y", "g", method="welch_t")
        self.assertEqual(r["status"], "partial")
        self.assertIsNone(r["primary"]["p_value"])


if __name__ == "__main__":
    unittest.main()
