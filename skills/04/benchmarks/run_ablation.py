#!/usr/bin/env python3
"""Offline same-input ablation benchmark for multistep-scientific-data-analysis v2.0.0 (synthetic only)."""

from __future__ import annotations

import sys
sys.dont_write_bytecode = True

import json
import pathlib
import sqlite3
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import core_guardrails as cg
import pipeline_engine as pe


def run_all() -> dict:
    cases = []

    with tempfile.TemporaryDirectory() as td:
        b = pathlib.Path(td)

        # A1: Read-only SQLite write-block + CSV-vs-SQLite parity detection
        inp1, wrk1, out1 = b / "in1", b / "wk1", b / "out1"
        inp1.mkdir()
        dbp = inp1 / "sample.sqlite"
        cn = sqlite3.connect(str(dbp))
        cn.execute("CREATE TABLE obs (grp TEXT, x REAL, y REAL)")
        cn.executemany("INSERT INTO obs VALUES (?,?,?)", [("A", 1.0, 2.0), ("A", 2.0, 4.0), ("B", 3.0, 6.0), ("B", 4.0, 8.0)])
        cn.commit()
        cn.close()
        cg.write_text_lf(inp1 / "obs.csv", "grp,x,y\nA,1.0,2.0\nA,2.0,4.0\nB,3.0,12.0\n")
        cg.write_json_lf(inp1 / "case.json", {"case_id": "DA-A1"})
        pr = pe.build_parser()
        pe.cmd_init(pr.parse_args(["init", "--input", str(inp1), "--work", str(wrk1), "--output", str(out1)]))
        inv = cg.read_json_strict(wrk1 / "data-inventory.json")
        parity = inv.get("source_parity") or []
        blocked = False
        cg.write_json_lf(wrk1 / "bad.json", {"case_id": "DA-A1", "primary_source": {"type": "sqlite", "file": "sample.sqlite", "sql": "DROP TABLE obs;"}})
        try:
            pe.cmd_run(pr.parse_args(["run", "--spec", str(wrk1 / "bad.json"), "--input", str(inp1), "--work", str(wrk1), "--output", str(out1)]))
        except ValueError:
            blocked = True
        cases.append({
            "id": "A1_sqlite_readonly_and_parity",
            "drop_blocked": blocked, "parity_detected": len(parity),
            "row_mismatch_caught": bool(parity and not parity[0]["row_count_match"]),
            "pass": blocked and len(parity) == 1 and (not parity[0]["row_count_match"]) and ("y" in parity[0]["mean_diffs_gt_1e6"]),
        })

        # A2: Non-silent cleaning ledger + AST-safe derive_column
        inp2, wrk2, out2 = b / "in2", b / "wk2", b / "out2"
        inp2.mkdir()
        cg.write_text_lf(inp2 / "d.csv", "a,b\n10,2\n10,2\n20,4\nNA,5\n30,0\n")
        cg.write_json_lf(inp2 / "case.json", {"case_id": "DA-A2"})
        cg.write_json_lf(wrk2 / "s.json", {
            "case_id": "DA-A2", "primary_source": {"type": "file", "file": "d.csv"},
            "cleaning_steps": [
                {"op": "drop_exact_duplicates"},
                {"op": "drop_missing", "columns": ["a", "b"]},
                {"op": "derive_column", "column": "ratio", "expr": "a / b"},
            ],
            "analyses": [{"id": "D1", "type": "describe", "columns": ["ratio"]}],
        })
        pe.cmd_run(pr.parse_args(["run", "--spec", str(wrk2 / "s.json"), "--input", str(inp2), "--work", str(wrk2), "--output", str(out2)]))
        res2 = cg.read_json_strict(out2 / "result.json")
        led = res2["result"]["cleaning_ledger"]
        cases.append({
            "id": "A2_non_silent_ledger_and_derive",
            "steps": len(led) - 1, "raw_to_clean": f"{led[0]['rows_before']}->{led[-1]['rows_after']}",
            "ratio_n": res2["result"]["metrics_registry"].get("D1.ratio.n"),
            "pass": led[0]["rows_before"] == 5 and led[-1]["rows_after"] == 3 and res2["result"]["metrics_registry"].get("D1.ratio.n") == 2,
        })

        # A3: Non-destructive outlier flagging + sensitivity comparison
        inp3, wrk3, out3 = b / "in3", b / "wk3", b / "out3"
        inp3.mkdir()
        rows3 = ["grp,val"] + [f"ctrl,{10 + 0.2*i}" for i in range(10)] + [f"trt,{10.1 + 0.2*i}" for i in range(9)] + ["trt,250.0"]
        cg.write_text_lf(inp3 / "o.csv", "\n".join(rows3) + "\n")
        cg.write_json_lf(inp3 / "case.json", {"case_id": "DA-A3"})
        cg.write_json_lf(wrk3 / "s.json", {
            "case_id": "DA-A3", "primary_source": {"type": "file", "file": "o.csv"},
            "cleaning_steps": [{"op": "flag_outliers_iqr", "columns": ["val"], "k": 1.5}],
            "analyses": [{"id": "G1", "type": "group_compare", "group_col": "grp", "value_col": "val"}],
        })
        pe.cmd_run(pr.parse_args(["run", "--spec", str(wrk3 / "s.json"), "--input", str(inp3), "--work", str(wrk3), "--output", str(out3)]))
        r3 = cg.read_json_strict(out3 / "result.json")["result"]
        a3 = r3["analyses"][0]
        cases.append({
            "id": "A3_outlier_sensitivity_check",
            "flagged": r3["metrics_registry"]["n_outliers_flagged"],
            "has_sensitivity_p": "sensitivity_without_outliers_p" in a3,
            "pass": r3["metrics_registry"]["n_outliers_flagged"] == 1 and r3["metrics_registry"]["n_rows_clean"] == 20 and ("sensitivity_without_outliers_p" in a3),
        })

        # A4: 3-group ANOVA/KW + automatic pairwise post-hoc + Holm-Bonferroni
        g_res = pe._anova_and_kw({"g1": [1.0, 1.2, 1.1, 0.9, 1.3], "g2": [5.0, 5.2, 4.9, 5.1, 4.8], "g3": [9.0, 9.2, 8.8, 9.1, 8.9]}, include_posthoc=True)
        holm = pe._holm_bonferroni([("t1", 0.01), ("t2", 0.04), ("t3", 0.03)])
        cases.append({
            "id": "A4_anova_posthoc_and_holm",
            "n_posthoc_pairs": len(g_res["pairwise_posthoc"]), "eta2": g_res["eta_squared"], "holm": holm,
            "pass": len(g_res["pairwise_posthoc"]) == 3 and g_res["eta_squared"] > 0.95 and abs(holm["t1"] - 0.03) < 1e-9 and all("p_welch_holm" in p for p in g_res["pairwise_posthoc"]),
        })

        # A5: OLS with SE, t, p, 95% CI, VIF collinearity detection & deterministic 5-fold CV
        X_r = [[float(i), float(i) * 2.0 + (0.01 if i % 2 == 0 else -0.01), float((i * 7) % 11)] for i in range(1, 31)]
        y_r = [3.0 + 1.5 * r[0] - 0.8 * r[2] + (0.05 if i % 3 == 0 else -0.05) for i, r in enumerate(X_r)]
        ores, _ = pe._fit_ols(X_r, y_r, ["x1", "x1_dup", "x3"])
        cases.append({
            "id": "A5_ols_se_vif_and_5fold_cv",
            "r2": ores["r2"], "cv5_r2": ores.get("cv5_r2"), "high_vif": ores["high_vif_features"],
            "pass": ores["r2"] > 0.99 and ores.get("cv5_r2", 0) > 0.99 and "x1" in ores["high_vif_features"] and "x1_dup" in ores["high_vif_features"] and "se" in ores["coef_table"]["x3"],
        })

        # A6: Correlation matrix heatmap + Chi-square contingency test
        inp6, wrk6, out6 = b / "in6", b / "wk6", b / "out6"
        inp6.mkdir()
        r6 = ["cat1,cat2,u,v,w"] + [
            f"{'H' if i < 15 else 'L'},{'Yes' if (i < 13 or i > 27) else 'No'},{i},{2*i + 0.1*(i%3)},{(i*5)%9}"
            for i in range(30)
        ]
        cg.write_text_lf(inp6 / "m.csv", "\n".join(r6) + "\n")
        cg.write_json_lf(inp6 / "case.json", {"case_id": "DA-A6"})
        cg.write_json_lf(wrk6 / "s.json", {
            "case_id": "DA-A6", "primary_source": {"type": "file", "file": "m.csv"},
            "analyses": [
                {"id": "CM", "type": "corr_matrix", "columns": ["u", "v", "w"]},
                {"id": "CS", "type": "chi_square", "col_a": "cat1", "col_b": "cat2"},
            ],
        })
        pe.cmd_run(pr.parse_args(["run", "--spec", str(wrk6 / "s.json"), "--input", str(inp6), "--work", str(wrk6), "--output", str(out6)]))
        res6 = cg.read_json_strict(out6 / "result.json")["result"]
        cases.append({
            "id": "A6_corr_matrix_heatmap_and_chi2",
            "heatmap_exists": (out6 / "chart_CM_heatmap.svg").is_file(),
            "collinear": res6["metrics_registry"].get("CM.n_collinear_pairs"),
            "cramers_v": res6["metrics_registry"].get("CS.cramers_v"),
            "pass": (out6 / "chart_CM_heatmap.svg").is_file() and res6["metrics_registry"].get("CM.n_collinear_pairs") == 1 and res6["metrics_registry"].get("CS.cramers_v", 0) > 0.4,
        })

        # A7: Single-source-of-truth {{key:.4f}} backfill & unresolved placeholder detection
        tpl = wrk6 / "tpl.md"
        cg.write_text_lf(tpl, "Max |r|={{CM.max_abs_r:.4f}}, N={{n_rows_clean}}, bad={{does_not_exist}}.")
        pe.cmd_run(pr.parse_args(["run", "--spec", str(wrk6 / "s.json"), "--report-template", str(tpl), "--input", str(inp6), "--work", str(wrk6), "--output", str(out6)]))
        val6 = cg.read_json_strict(out6 / "validation.json")
        rep6 = (out6 / "analysis-report.md").read_text(encoding="utf-8")
        cases.append({
            "id": "A7_single_source_format_backfill",
            "unresolved": val6["scorecard"]["unresolved_backfill_keys"],
            "pass": "N=30" in rep6 and "Max |r|=1.0000" in rep6 and val6["scorecard"]["unresolved_backfill_keys"] == 1,
        })

    passed = sum(1 for c in cases if c["pass"])
    print(f"=== OFFLINE ABLATION (SYNTHETIC, NON-OFFICIAL): {passed}/{len(cases)} PASS ===")
    for c in cases:
        print(f"  [{'PASS' if c['pass'] else 'FAIL'}] {c['id']}: {json.dumps({k: v for k, v in c.items() if k not in ('id', 'pass')}, ensure_ascii=False)}")
    if passed != len(cases):
        raise SystemExit(1)
    return {"passed": passed, "total": len(cases)}


if __name__ == "__main__":
    run_all()
