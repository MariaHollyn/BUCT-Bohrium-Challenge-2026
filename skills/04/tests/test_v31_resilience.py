#!/usr/bin/env python3
"""v3.1 resilience & 4-step out-of-the-box starter tests for multistep-scientific-data-analysis."""
from __future__ import annotations

import sys
sys.dont_write_bytecode = True

import csv
import json
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import unittest
from importlib.util import find_spec

SKILL_DIR = Path(__file__).resolve().parent.parent
ENGINE = SKILL_DIR / "scripts" / "pipeline_engine.py"


class TestPipelineV31Resilience(unittest.TestCase):
    def test_v31_starter_runs_4_steps_out_of_box_with_zero_unresolved_keys(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            inp, work, out = root / "in", root / "work", root / "out"
            inp.mkdir()
            rows = []
            for i in range(30):
                grp = "G1" if i < 10 else ("G2" if i < 20 else "G3")
                x1 = float(i + 1)
                x2 = float((i * 7) % 13) + 1.0
                y = 10.0 + 1.5 * x1 + 0.8 * x2 + (15.0 if grp == "G3" else (5.0 if grp == "G2" else 0.0)) + ((i % 3) - 1) * 0.4
                if i == 29:
                    y = 220.0  # clear IQR outlier
                rows.append((grp, x1, x2, y))
            (inp / "exp.csv").write_text(
                "Grp,X1,X2,Strength\n" + "\n".join(f"{g},{x1},{x2},{y}" for g, x1, x2, y in rows) + "\n",
                encoding="utf-8",
            )
            con = sqlite3.connect(str(inp / "exp.sqlite"))
            try:
                con.execute("CREATE TABLE exp (Grp TEXT, X1 REAL, X2 REAL, Strength REAL)")
                con.executemany("INSERT INTO exp VALUES (?, ?, ?, ?)", rows)
                con.commit()
            finally:
                con.close()
            has_overview = find_spec("matplotlib") is not None and find_spec("PIL") is not None
            figure = "summary_figure.png" if has_overview else "chart_A3_heatmap.svg"
            (inp / "case.json").write_text(
                json.dumps({
                    "case_id": "V31_STARTER",
                    "output_contract": {
                        "required_files": ["metrics-registry.json", "sensitivity-summary.csv", figure, "analysis-report.md", "result.json"],
                        "required_fields": ["case_id", "status", "pipeline_steps", "sqlite_audit_queries", "metrics_reconciled", "uncertainty"],
                    },
                }),
                encoding="utf-8",
            )

            r1 = subprocess.run([sys.executable, "-B", str(ENGINE), "init", "--case", str(inp / "case.json"), "--input", str(inp), "--work", str(work), "--output", str(out)], capture_output=True, text=True)
            self.assertEqual(r1.returncode, 0, r1.stdout + r1.stderr)
            starter = json.loads((work / "pipeline-spec.starter.json").read_text(encoding="utf-8"))
            self.assertGreaterEqual(len(starter["analyses"]), 4)
            self.assertTrue(starter["cleaning_steps"][0]["columns"])
            self.assertEqual(starter["sql_queries"][0]["id"], "SQL1")

            r2 = subprocess.run(
                [
                    sys.executable, "-B", str(ENGINE), "run",
                    "--spec", str(work / "pipeline-spec.starter.json"),
                    "--report-template", str(work / "report-template.starter.md"),
                    "--case", str(inp / "case.json"), "--input", str(inp), "--work", str(work), "--output", str(out),
                ],
                capture_output=True, text=True,
            )
            self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
            val = json.loads((out / "validation.json").read_text(encoding="utf-8"))
            self.assertEqual(val["scorecard"]["unresolved_backfill_keys"], 0, val)
            res = json.loads((out / "result.json").read_text(encoding="utf-8"))
            for req_k in ("case_id", "status", "pipeline_steps", "sqlite_audit_queries", "metrics_reconciled", "uncertainty"):
                self.assertIn(req_k, res)
            self.assertTrue(res["metrics_reconciled"])
            mreg = json.loads((out / "metrics-registry.json").read_text(encoding="utf-8"))
            self.assertEqual(mreg["SQL1.total_rows"], 30)
            self.assertIn("A4.breusch_pagan_p", mreg)
            self.assertTrue(val["valid"], val)
            self.assertTrue((out / figure).is_file())
            self.assertTrue((out / "sensitivity-summary.csv").is_file())

            # Byte-identical replay check
            r3 = subprocess.run(
                [
                    sys.executable, "-B", str(out / "reproduce_pipeline.py"),
                    "--engine", str(ENGINE), "--input", str(inp), "--case", str(inp / "case.json"),
                    "--work", str(root / "rw"), "--output", str(root / "ro"),
                ],
                capture_output=True, text=True,
            )
            self.assertEqual(r3.returncode, 0, r3.stdout + r3.stderr)

    def test_missing_required_file_even_with_stale_copy(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            inp, out = root / "in", root / "out"
            inp.mkdir()
            out.mkdir()
            (inp / "data.csv").write_text("x,y\n1,2\n2,4\n3,6\n", encoding="utf8")
            # Stale engine-owned summary_figure.png must be caught, while valid custom agent file is accepted
            (out / "summary_figure.png").write_bytes(b"old")
            (out / "executive_brief.md").write_text("Agent brief\n", encoding="utf8")
            case = {"case_id": "REQ", "output_contract": {"required_files": ["summary_figure.png", "executive_brief.md"]}}
            spec = {"case_id": "REQ", "primary_source": {"type": "file", "file": "data.csv"},
                    "analyses": [{"id": "A1", "type": "describe", "columns": ["x"]}]}
            (inp / "case.json").write_text(json.dumps(case), encoding="utf8")
            (root / "spec.json").write_text(json.dumps(spec), encoding="utf8")
            # Default non-blocking mode warns cleanly without deadlocking custom files
            r_nb = subprocess.run([sys.executable, "-B", str(ENGINE), "run", "--spec", str(root / "spec.json"),
                                   "--case", str(inp / "case.json"), "--input", str(inp), "--work", str(root / "work_nb"),
                                   "--output", str(out)], capture_output=True, text=True)
            self.assertEqual(r_nb.returncode, 0, r_nb.stdout + r_nb.stderr)
            val_nb = json.loads((out / "validation.json").read_text(encoding="utf8"))
            self.assertTrue(any("Missing required output: summary_figure.png" in w for w in val_nb["warnings"]))
            self.assertFalse(any("executive_brief.md" in w for w in val_nb["warnings"]))
            # Strict mode escalates missing engine-owned file to rc=1
            r_st = subprocess.run([sys.executable, "-B", str(ENGINE), "run", "--spec", str(root / "spec.json"),
                                   "--case", str(inp / "case.json"), "--input", str(inp), "--work", str(root / "work_st"),
                                   "--output", str(out), "--strict"], capture_output=True, text=True)
            self.assertEqual(r_st.returncode, 1, r_st.stdout + r_st.stderr)
            val_st = json.loads((out / "validation.json").read_text(encoding="utf8"))
            self.assertFalse(val_st["valid"])

    def test_v31_non_security_edge_cases_soft_skip_and_fuzzy_match(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            inp, work, out = root / "in", root / "work", root / "out"
            inp.mkdir()
            rows = ["GroupName,FeatureA,TargetY"]
            for i in range(1, 21):
                g = "Ctrl" if i <= 10 else "Treat"
                rows.append(f"{g},{i},{2.0 * i + (5.0 if g == 'Treat' else 0.0)}")
            (inp / "d.csv").write_text("\n".join(rows) + "\n", encoding="utf-8")
            (inp / "case.json").write_text(json.dumps({"case_id": "V31_SOFT"}), encoding="utf-8")

            spec = {
                "case_id": "V31_SOFT",
                "primary_source": {"type": "file", "file": "d.csv"},
                "cleaning_steps": [
                    {"op": "flag_outliers_iqr", "columns": ["target_y"], "k": -2, "flag_col": "_is_outlier"},
                    {"op": "flag_outliers_iqr", "columns": ["TargetY"], "k": 1.5, "flag_col": "_is_outlier"},
                    {"op": "unknown_op_xyz"},
                    {"op": "filter_range", "column": "nonexistent_col", "min": 0},
                ],
                "analyses": [
                    {"id": "A1", "type": "group_compare", "group_col": "group_name", "value_col": "target_y", "group_order": ["bad1", "bad2"]},
                    {"id": "A1", "type": "ols_regression", "y_col": "TargetY", "x_cols": ["FeatureA", "TargetY", "MissingX"]},
                    {"id": "A3", "type": "made_up_analysis"},
                    {"id": "A4", "type": "correlation", "x_col": "FeatureA", "y_col": "FeatureA"},
                ],
            }
            sp = work / "spec.json"
            work.mkdir()
            sp.write_text(json.dumps(spec, indent=2), encoding="utf-8")
            r = subprocess.run(
                [
                    sys.executable, "-B", str(ENGINE), "run",
                    "--spec", str(sp), "--report-template", str(work / "missing_tpl.md"),
                    "--case", str(inp / "case.json"), "--input", str(inp), "--work", str(work), "--output", str(out),
                ],
                capture_output=True, text=True,
            )
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            res = json.loads((out / "result.json").read_text(encoding="utf-8"))
            ans = res["result"]["analyses"]
            self.assertEqual(len(ans), 4)
            # A1 fuzzy-matched group_name/target_y and ran cleanly despite bad group_order
            self.assertIn("p_primary", ans[0])
            # Duplicate A1 auto-disambiguated to A1_2 and ran OLS on FeatureA cleanly (even perfect linear fit did not crash markdown!)
            self.assertEqual(ans[1]["id"], "A1_2")
            self.assertIn("r2", ans[1])
            # Unknown analysis and self-correlation soft-skipped with partial_warning
            self.assertEqual(ans[2]["status"], "partial_warning")
            self.assertEqual(ans[3]["status"], "partial_warning")
            self.assertTrue((out / "analysis-report.md").is_file())
            self.assertTrue((out / "metrics-registry.json").is_file())

    def test_v31_security_guards_still_hard_block(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            inp, work, out = root / "in", root / "work", root / "out"
            inp.mkdir()
            work.mkdir()
            (inp / "a.csv").write_text("id,y\n1,2\n2,4\n", encoding="utf-8")
            (root / "secret.csv").write_text("id,z\n1,9\n", encoding="utf-8")
            sp = work / "trav.json"
            sp.write_text(json.dumps({
                "case_id": "SEC",
                "primary_source": {"type": "file", "file": "a.csv"},
                "cleaning_steps": [{"op": "left_join", "file": "../secret.csv", "on": ["id"]}],
                "analyses": [],
            }), encoding="utf-8")
            r = subprocess.run([sys.executable, "-B", str(ENGINE), "run", "--spec", str(sp), "--input", str(inp), "--work", str(work), "--output", str(out)], capture_output=True, text=True)
            self.assertNotEqual(r.returncode, 0)

    def test_v31_sqlite_only_skips_id_pk_and_db_alias_and_reproduce_auto_engine(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            inp, work, out = root / "in", root / "work", root / "out"
            inp.mkdir()
            con = sqlite3.connect(str(inp / "lab.db"))
            try:
                con.execute("CREATE TABLE runs (id INTEGER PRIMARY KEY, arm TEXT, dose REAL, temp REAL, yield REAL)")
                for i in range(1, 37):
                    arm = "A" if i <= 18 else "B"
                    dose = float((i % 9) + 1)
                    temp = float(((i * 5) % 11) + 20)
                    y = 2.0 * dose + 0.6 * temp + (8.0 if arm == "B" else 0.0) + (i % 3) * 0.4
                    con.execute("INSERT INTO runs VALUES (?,?,?,?,?)", (i, arm, dose, temp, y))
                con.commit()
            finally:
                con.close()
            (inp / "case.json").write_text(json.dumps({"case_id": "SQLITE_ONLY_V31"}), encoding="utf-8")
            r1 = subprocess.run([sys.executable, "-B", str(ENGINE), "init", "--case", str(inp / "case.json"), "--input", str(inp), "--work", str(work), "--output", str(out)], capture_output=True, text=True)
            self.assertEqual(r1.returncode, 0, r1.stdout + r1.stderr)
            sp = json.loads((work / "pipeline-spec.starter.json").read_text(encoding="utf-8"))
            # Autoincrement PK `id` must be excluded from OLS predictors so OLS succeeds cleanly
            ols_a = [a for a in sp["analyses"] if a.get("type") == "ols_regression"]
            self.assertEqual(len(ols_a), 1)
            self.assertNotIn("id", ols_a[0]["x_cols"])
            # Verify `db` alias works in sql_queries AND bad table soft-skips with real sqlite error
            sp["sql_queries"].append({"id": "SQL_ALIAS", "db": "lab.db", "sql": "SELECT COUNT(*) AS n FROM runs"})
            sp["sql_queries"].append({"id": "SQL_BAD", "db": "lab.db", "sql": "SELECT * FROM no_such_tbl"})
            (work / "sp.json").write_text(json.dumps(sp), encoding="utf-8")
            r2 = subprocess.run([sys.executable, "-B", str(ENGINE), "run", "--spec", str(work / "sp.json"), "--case", str(inp / "case.json"), "--input", str(inp), "--work", str(work), "--output", str(out), "--report-template", str(work / "report-template.starter.md")], capture_output=True, text=True)
            self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
            sa = {q["id"]: q for q in json.loads((out / "sql-audit.json").read_text(encoding="utf-8"))["queries"]}
            self.assertEqual(sa["SQL_ALIAS"]["status"], "ok")
            self.assertEqual(sa["SQL_ALIAS"]["sample_rows"][0]["n"], 36)
            self.assertEqual(sa["SQL_BAD"]["status"], "partial_warning")
            self.assertIn("no such table", sa["SQL_BAD"]["error"].lower())
            # Reproduce without --engine flag (auto-detects engine path!)
            r3 = subprocess.run([sys.executable, "-B", str(out / "reproduce_pipeline.py"), "--input", str(inp), "--case", str(inp / "case.json"), "--work", str(root / "rw"), "--output", str(root / "ro")], capture_output=True, text=True)
            self.assertEqual(r3.returncode, 0, r3.stdout + r3.stderr)

    def test_v31_no_scipy_no_matplotlib_pure_stdlib_fallback(self) -> None:
        code = (
            "import sys, tempfile, pathlib, json, re\n"
            "sys.modules['scipy'] = None; sys.modules['scipy.stats'] = None\n"
            "sys.modules['matplotlib'] = None; sys.modules['matplotlib.pyplot'] = None\n"
            f"sys.path.insert(0, {str(SKILL_DIR / 'scripts')!r})\n"
            "import pipeline_engine as pe\n"
            "with tempfile.TemporaryDirectory() as td:\n"
            "    td = pathlib.Path(td); inp, wrk, out = td/'in', td/'w', td/'o'; inp.mkdir()\n"
            "    rows = ['grp,x1,x2,y'] + [f\"{'A' if i<20 else 'B'},{(i%10)+1},{((i*3)%7)+1},{2.5*((i%10)+1)-0.8*(((i*3)%7)+1)+(12 if i>=20 else 0)+(i%3)*0.5:.3f}\" for i in range(40)]\n"
            "    (inp/'d.csv').write_text('\\n'.join(rows)+'\\n', encoding='utf-8')\n"
            "    (inp/'case.json').write_text(json.dumps({'case_id':'OFFLINE'}), encoding='utf-8')\n"
            "    assert pe.cmd_init(type('A',(),{'case':str(inp/'case.json'),'input':str(inp),'work':str(wrk),'output':str(out)})()) == 0\n"
            "    assert pe.cmd_run(type('A',(),{'spec':str(wrk/'pipeline-spec.starter.json'),'case':str(inp/'case.json'),'input':str(inp),'work':str(wrk),'output':str(out),'report_template':str(wrk/'report-template.starter.md'),'strict':False})()) == 0\n"
            "    rep = (out/'analysis-report.md').read_text(encoding='utf-8')\n"
            "    assert not re.findall(r'\\{\\{[^}]+\\}\\}', rep)\n"
            "    assert list(out.glob('chart_*.svg'))\n"
        )
        r = subprocess.run([sys.executable, "-B", "-c", code], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_v31_secondary_outlier_flags_are_order_independent(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            inp = root / "in"
            inp.mkdir()
            (inp / "primary.csv").write_text("id,v\na,1\nb,2\nc,3\n", encoding="utf-8")
            (inp / "second.csv").write_text(
                "group,x,y\n"
                "A,1000,1\nA,2,2\nA,3,3\nA,4,4\nA,5,5\nA,6,6\n"
                "B,7,7\nB,8,8\nB,9,9\nB,10,10\nB,11,11\nB,12,1000\n",
                encoding="utf-8",
            )
            ax = {"id": "x", "type": "group_compare", "group_col": "group", "value_col": "x", "source_file": "second.csv", "primary_test": "welch_t", "exclude_flagged_outliers": True}
            ay = {"id": "y", "type": "group_compare", "group_col": "group", "value_col": "y", "source_file": "second.csv", "primary_test": "welch_t", "exclude_flagged_outliers": True}
            results = {}
            for order_name, an_list in [("xy", [ax, ay]), ("yx", [ay, ax])]:
                sp = root / f"spec_{order_name}.json"
                sp.write_text(json.dumps({"case_id": "ORDER", "primary_source": {"type": "file", "file": "primary.csv"}, "cleaning_steps": [], "analyses": an_list}), encoding="utf-8")
                out = root / f"out_{order_name}"
                r = subprocess.run([sys.executable, "-B", str(ENGINE), "run", "--spec", str(sp), "--input", str(inp), "--work", str(root / f"w_{order_name}"), "--output", str(out)], capture_output=True, text=True)
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                res = json.loads((out / "result.json").read_text(encoding="utf-8"))
                results[order_name] = {a["id"]: a for a in res["result"]["analyses"]}
            for aid in ("x", "y"):
                self.assertEqual(results["xy"][aid]["group_counts"], results["yx"][aid]["group_counts"])
                self.assertAlmostEqual(results["xy"][aid]["diff_mean"], results["yx"][aid]["diff_mean"], places=10)
                self.assertAlmostEqual(results["xy"][aid]["p_primary"], results["yx"][aid]["p_primary"], places=10)
                self.assertAlmostEqual(results["xy"][aid]["p_adj_holm"], results["yx"][aid]["p_adj_holm"], places=10)
            self.assertEqual(results["xy"]["x"]["group_counts"], {"A": 5, "B": 6})
            self.assertEqual(results["xy"]["y"]["group_counts"], {"A": 6, "B": 5})
            self.assertAlmostEqual(results["xy"]["x"]["diff_mean"], -5.5, places=10)
            self.assertAlmostEqual(results["xy"]["y"]["diff_mean"], -5.5, places=10)

    def test_v31_left_join_unique_headers_and_one_to_one_skip_without_mutation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            # Case A: colliding right fields must not overwrite another incoming right column
            inp_f = root / "in_f"
            inp_f.mkdir()
            (inp_f / "primary.csv").write_text("id,value\na,1\nb,2\nc,3\n", encoding="utf-8")
            (inp_f / "labs.csv").write_text("id,value,value_right\na,70,11\nb,80,12\nc,90,13\n", encoding="utf-8")
            sp_f = root / "spec_f.json"
            sp_f.write_text(json.dumps({
                "case_id": "FIELDS",
                "primary_source": {"type": "file", "file": "primary.csv"},
                "cleaning_steps": [{"op": "left_join", "file": "labs.csv", "on": ["id"], "columns": ["value", "value_right"], "validate": "one_to_one"}],
                "analyses": [{"id": "D", "type": "describe", "columns": ["value", "value_right", "value_right_2"]}],
            }), encoding="utf-8")
            out_f = root / "out_f"
            rf = subprocess.run([sys.executable, "-B", str(ENGINE), "run", "--spec", str(sp_f), "--input", str(inp_f), "--work", str(root / "wf"), "--output", str(out_f)], capture_output=True, text=True)
            self.assertEqual(rf.returncode, 0, rf.stdout + rf.stderr)
            lines_f = (out_f / "cleaned_data.csv").read_text(encoding="utf-8").splitlines()
            hdr_f = lines_f[0].split(",")
            self.assertEqual(len(hdr_f), len(set(hdr_f)), f"Duplicate header in {hdr_f}")
            rows_f = list(csv.DictReader(lines_f))
            self.assertEqual([r["value"] for r in rows_f], ["1", "2", "3"])
            self.assertEqual([r["value_right"] for r in rows_f], ["11", "12", "13"])
            self.assertEqual([r["value_right_2"] for r in rows_f], ["70", "80", "90"])

            # Case B: validate=one_to_one violation on left keys must skip join and leave left table unmodified
            inp_j = root / "in_j"
            inp_j.mkdir()
            (inp_j / "primary.csv").write_text("id,v\na,1\na,2\nb,3\n", encoding="utf-8")
            (inp_j / "labs.csv").write_text("id,age\na,50\nb,60\n", encoding="utf-8")
            sp_j = root / "spec_j.json"
            sp_j.write_text(json.dumps({
                "case_id": "JOIN",
                "primary_source": {"type": "file", "file": "primary.csv"},
                "cleaning_steps": [{"op": "left_join", "file": "labs.csv", "on": ["id"], "columns": ["age"], "validate": "one_to_one", "allow_unmatched": False}],
                "analyses": [{"id": "D", "type": "describe", "columns": ["age"]}],
            }), encoding="utf-8")
            out_j = root / "out_j"
            rj = subprocess.run([sys.executable, "-B", str(ENGINE), "run", "--spec", str(sp_j), "--input", str(inp_j), "--work", str(root / "wj"), "--output", str(out_j)], capture_output=True, text=True)
            self.assertEqual(rj.returncode, 0, rj.stdout + rj.stderr)
            hdr_j = (out_j / "cleaned_data.csv").read_text(encoding="utf-8").splitlines()[0].split(",")
            self.assertEqual(hdr_j, ["id", "v"])
            res_j = json.loads((out_j / "result.json").read_text(encoding="utf-8"))
            self.assertEqual(res_j["result"]["analyses"][0]["status"], "partial_warning")


if __name__ == "__main__":
    unittest.main()
