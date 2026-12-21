#!/usr/bin/env python3
"""v3.0 tests for research-data-visualizer: 13-col heatmap (UCI Wine scale), grouped bar_with_error,
line with replicates + ci95 shaded ribbon, violin with Holm significance brackets, scatter 95pct CI band,
figure_data_summary.csv, accessibility-audit.json, and multi-panel figure_composite.png."""
from __future__ import annotations

import sys
sys.dont_write_bytecode = True

import json
import math
from pathlib import Path
import subprocess
import tempfile
import unittest

SKILL_DIR = Path(__file__).resolve().parent.parent
ENGINE = SKILL_DIR / "scripts" / "viz_engine.py"


class TestVizV3(unittest.TestCase):
    def test_v3_wine13_heatmap_grouped_bar_line_ribbon_violin_composite(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            inp, work, out = root / "in", root / "work", root / "out"
            inp.mkdir()
            # 13 numeric columns + 2 categorical factors + repeated age
            cols = ["grp", "batch", "age"] + [f"f{i}" for i in range(1, 14)]
            lines = [",".join(cols)]
            for idx in range(36):
                g = ["A", "B", "C"][idx % 3]
                b = ["M1", "M2"][(idx // 3) % 2]
                age = [7, 28, 90][(idx // 6) % 3]
                base = (idx % 3) * 10.0 + age * 0.15 + (idx % 5) * 0.4
                feats = [f"{base + j * 0.5 + math.sin(idx + j):.4f}" for j in range(1, 14)]
                lines.append(",".join([g, b, str(age)] + feats))
            (inp / "wine13.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")
            (inp / "case.json").write_text(json.dumps({"case_id": "VIZ_V3"}), encoding="utf-8")

            r1 = subprocess.run([sys.executable, "-B", str(ENGINE), "init", "--case", str(inp / "case.json"), "--input", str(inp), "--work", str(work), "--output", str(out)], capture_output=True, text=True)
            self.assertEqual(r1.returncode, 0, r1.stdout + r1.stderr)
            digest = (work / "corpus-digest.md").read_text(encoding="utf-8")
            self.assertIn("`f13`", digest)

            spec = {
                "case_id": "VIZ_V3",
                "cleaning_rules": ["Retained all 36 observations with zero imputation."],
                "charts": [
                    {
                        "chart_id": "fig1", "basename": "wine_corr13", "chart_type": "heatmap_corr",
                        "source_rel": "wine13.csv", "columns": [f"f{i}" for i in range(1, 14)], "reported_n": 36,
                        "error_bar_definition": "none", "truncated_baseline": False, "colorblind_safe_palette": True,
                        "title": "13-Feature Correlation Matrix", "x_label": "Features", "y_label": "Features",
                        "figure_caption": "Pairwise Pearson correlation across all 13 numeric features (n=36).",
                    },
                    {
                        "chart_id": "fig2", "basename": "grouped_bar", "chart_type": "bar_with_error",
                        "source_rel": "wine13.csv", "x_col": "grp", "group_col": "batch", "y_col": "f1", "reported_n": 36,
                        "error_bar_definition": "ci95", "truncated_baseline": False, "colorblind_safe_palette": True,
                        "title": "Grouped Response by Batch", "x_label": "Group", "y_label": "f1 (units)",
                        "figure_caption": "Mean +/- 95pct CI across groups and batches (n=36).",
                    },
                    {
                        "chart_id": "fig3", "basename": "age_ribbon", "chart_type": "line",
                        "source_rel": "wine13.csv", "x_col": "age", "y_col": "f1", "group_col": "grp", "replicates": "mean",
                        "reported_n": 36, "error_bar_definition": "ci95", "truncated_baseline": False, "colorblind_safe_palette": True,
                        "title": "Age Trajectory with 95pct CI Ribbon", "x_label": "Age (days)", "y_label": "f1 (units)",
                        "figure_caption": "Mean +/- 95pct CI across curing age replicates (n=36).",
                    },
                    {
                        "chart_id": "fig4", "basename": "violin_holm", "chart_type": "violin",
                        "source_rel": "wine13.csv", "x_col": "grp", "y_col": "f1", "show_points": True,
                        "reported_n": 36, "error_bar_definition": "iqr", "truncated_baseline": False, "colorblind_safe_palette": True,
                        "title": "Group Violin Distribution", "x_label": "Group", "y_label": "f1 (units)",
                        "figure_caption": "Violin plot with median/IQR, individual points, and Holm pairwise brackets (n=36).",
                    },
                ],
            }
            sp = work / "spec.json"
            sp.write_text(json.dumps(spec, indent=2), encoding="utf-8")
            r2 = subprocess.run(
                [sys.executable, "-B", str(ENGINE), "build", "--spec", str(sp), "--case", str(inp / "case.json"), "--input", str(inp), "--index", str(work / "material-index.json"), "--work", str(work), "--output", str(out), "--strict"],
                capture_output=True, text=True,
            )
            self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
            self.assertTrue((out / "wine_corr13.svg").is_file())
            self.assertTrue((out / "grouped_bar.png").is_file())
            self.assertTrue((out / "age_ribbon.png").is_file())
            self.assertTrue((out / "violin_holm.png").is_file())
            self.assertTrue((out / "figure_composite.png").is_file())
            self.assertTrue((out / "figure_data_summary.csv").is_file())
            self.assertTrue((out / "accessibility-audit.json").is_file())
            repro = subprocess.run([sys.executable, "-B", str(out / "plot_repro.py"), str(inp), str(out / "repro")], capture_output=True, text=True)
            self.assertEqual(repro.returncode, 0, repro.stdout + repro.stderr)

            # v3.2: verify heatmap pairs in figure_data_summary.csv & 300-DPI output discipline
            import csv as _csv
            with (out / "figure_data_summary.csv").open("r", encoding="utf-8", newline="") as fh:
                hm_rows = [r for r in _csv.DictReader(fh) if r["chart_id"] == "fig1" and r["detail_kind"] == "heatmap_corr_pair"]
            self.assertEqual(len(hm_rows), 78)
            self.assertFalse((out / "accessibility_audit.png").exists())
            self.assertTrue((work / "accessibility_audit.png").is_file())
            try:
                from PIL import Image  # type: ignore
            except ImportError:
                Image = None
            if Image is not None:
                for png_f in out.glob("*.png"):
                    with Image.open(png_f) as im:
                        dpi = im.info.get("dpi", (0, 0))
                        self.assertGreaterEqual(round(dpi[0]), 299, f"{png_f.name} DPI={dpi}")

    def test_v32_numeric_sort_dates_log_axes_and_contract_fields(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            inp, work, out = root / "in", root / "work", root / "out"
            inp.mkdir()
            rows = ["sample_id,obs_date,Age_days,MixGroup,Strength_MPa"]
            dates = ["2025-01-01", "2025-01-08", "2025-01-15", "2025-01-22", "2025-01-29"]
            ages = [3, 7, 14, 28, 90, 365]
            for i in range(60):
                dt = dates[i % 5]
                age = ages[i % 6]
                grp = ["OPC", "Slag"][(i // 6) % 2]
                val_s = "" if (dt == "2025-01-15" and grp == "OPC") else f"{35.0 + ((i // 6) % 2) * 8.0 + math.log(age) * 4.0 + (i % 5) * 0.8:.2f}"
                rows.append(f"{i+1},{dt},{age},{grp},{val_s}")
            (inp / "concrete_dt.csv").write_text("\n".join(rows) + "\n", encoding="utf-8")
            case_obj = {
                "case_id": "VIZ_V32_TEST",
                "output_contract": {
                    "required_files": ["result.json", "figures/", "figure_data_summary.csv", "accessibility_audit.json", "figure_composite.png"],
                    "required_fields": ["case_id", "status", "figures", "statistical_annotations", "accessibility", "uncertainty"],
                },
            }
            (inp / "case.json").write_text(json.dumps(case_obj, indent=2), encoding="utf-8")

            r1 = subprocess.run([sys.executable, "-B", str(ENGINE), "init", "--case", str(inp / "case.json"), "--input", str(inp), "--work", str(work), "--output", str(out)], capture_output=True, text=True)
            self.assertEqual(r1.returncode, 0, r1.stdout + r1.stderr)
            starter = json.loads((work / "viz-spec.starter.json").read_text(encoding="utf-8"))
            # Must NOT anchor with filled captions AND must exclude sample_id!
            self.assertEqual(starter["charts"][0]["figure_caption"], "")
            self.assertNotEqual(starter["charts"][0]["x_col"], "sample_id")

            spec = {
                "case_id": "VIZ_V32_TEST",
                "cleaning_rules": [{"rule_id": "CL1", "target": "concrete_dt.csv", "action": "retain_exact_rows"}],
                "charts": [
                    {
                        "chart_id": "c1", "basename": "date_gap", "chart_type": "line",
                        "source_rel": "concrete_dt.csv", "x_col": "obs_date", "y_col": "Strength_MPa", "group_col": "MixGroup",
                        "replicates": "mean", "reported_n": 60, "error_bar_definition": "ci95",
                        "truncated_baseline": False, "colorblind_safe_palette": True,
                        "title": "ISO Date Series", "x_label": "Date", "y_label": "Strength (MPa)",
                        "figure_caption": "ISO date series with explicit gap (n=60).",
                    },
                    {
                        "chart_id": "c2", "basename": "age_bar", "chart_type": "bar_with_error",
                        "source_rel": "concrete_dt.csv", "x_col": "Age_days", "group_col": "MixGroup", "y_col": "Strength_MPa",
                        "reported_n": 60, "error_bar_definition": "ci95",
                        "truncated_baseline": False, "colorblind_safe_palette": True,
                        "title": "Strength by Curing Age", "x_label": "Age (days)", "y_label": "Strength (MPa)",
                        "figure_caption": "Numeric-ordered curing age grouped bars (n=60).",
                    },
                    {
                        "chart_id": "c3", "basename": "age_log_line", "chart_type": "line",
                        "source_rel": "concrete_dt.csv", "x_col": "Age_days", "y_col": "Strength_MPa", "group_col": "MixGroup",
                        "replicates": "mean", "log_x": True, "reported_n": 60, "error_bar_definition": "ci95",
                        "truncated_baseline": False, "colorblind_safe_palette": True,
                        "title": "Strength vs Log Curing Age", "x_label": "Age (days, log scale)", "y_label": "Strength (MPa)",
                        "figure_caption": "Log-x curing age trajectory with 95pct CI ribbon (n=60).",
                    },
                ],
            }
            sp = work / "spec.json"
            sp.write_text(json.dumps(spec, indent=2), encoding="utf-8")
            r2 = subprocess.run([sys.executable, "-B", str(ENGINE), "build", "--spec", str(sp), "--case", str(inp / "case.json"), "--input", str(inp), "--index", str(work / "material-index.json"), "--work", str(work), "--output", str(out), "--strict"], capture_output=True, text=True)
            self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
            aud = json.loads((out / "data-provenance-audit.json").read_text(encoding="utf-8"))
            opc_xs = [d["x"] for d in aud["chart_audits"][1]["export_result"]["plot_data"] if d["group"] == "OPC"]
            self.assertEqual(opc_xs, ["3", "7", "14", "28", "90", "365"])
            res = json.loads((out / "result.json").read_text(encoding="utf-8"))
            for rf in case_obj["output_contract"]["required_fields"]:
                self.assertIn(rf, res)
            self.assertNotIn("required_fields", res)
            self.assertTrue((out / "accessibility_audit.json").is_file())
            self.assertTrue((out / "figures").is_dir())

    def test_v32_group_order_validation_and_plotted_points(self) -> None:
        sys.path.insert(0, str(SKILL_DIR / "scripts"))
        import viz_engine as ve  # type: ignore

        rows = [
            {"grp": "low_water", "batch": "B1", "val": 10.0 + i} for i in range(5)
        ] + [
            {"grp": "high_water", "batch": "B2", "val": 20.0 + i} for i in range(5)
        ]
        with tempfile.TemporaryDirectory() as td:
            out = Path(td)
            for ctype, edef in (("box", "iqr"), ("violin", "iqr"), ("bar_with_error", "sd")):
                for bad_order in (["low_water"], ["low_water", "low_water"], ["low_water", "unknown"]):
                    r_bad = ve._render_chart(
                        {"chart_type": ctype, "basename": f"bad_{ctype}", "x_col": "grp", "y_col": "val", "group_order": bad_order, "error_bar_definition": edef},
                        rows, out,
                    )
                    self.assertEqual(r_bad["exported"], [], (ctype, bad_order, r_bad))
                    self.assertEqual(r_bad["plotted_points"], 0)
                    self.assertIn("group_order", r_bad.get("error", ""))

                r_ok = ve._render_chart(
                    {"chart_type": ctype, "basename": f"ok_{ctype}", "x_col": "grp", "y_col": "val", "group_order": ["high_water", "low_water"], "error_bar_definition": edef},
                    rows, out,
                )
                self.assertTrue(r_ok["exported"], (ctype, r_ok))
                self.assertEqual(r_ok["plotted_points"], 10)
                self.assertEqual([d["group"] for d in r_ok["plot_data"]], ["high_water", "low_water"])

    def test_v32_json_tabular_and_meta_separation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            inp, work, out = root / "in", root / "work", root / "out"
            inp.mkdir()
            records = [
                {"mix": "low_water" if i < 5 else "high_water", "cement": 300 + i * 15, "strength": 40.0 + i * 2.5}
                for i in range(10)
            ]
            (inp / "concrete_records.json").write_text(json.dumps(records, indent=2), encoding="utf-8")
            (inp / "study_meta.json").write_text(json.dumps({"study": "JSON table demo", "version": 1}), encoding="utf-8")
            (inp / "broken.json").write_text("{not_valid_json", encoding="utf-8")
            (inp / "case.json").write_text(json.dumps({"case_id": "VIZ_JSON_TEST"}), encoding="utf-8")

            r1 = subprocess.run(
                [sys.executable, "-B", str(ENGINE), "init", "--case", str(inp / "case.json"), "--input", str(inp), "--work", str(work), "--output", str(out)],
                capture_output=True, text=True,
            )
            self.assertEqual(r1.returncode, 0, r1.stdout + r1.stderr)
            idx = json.loads((work / "material-index.json").read_text(encoding="utf-8"))
            inv_by_rel = {it["source_rel"]: it for it in idx["inventory"]}
            self.assertEqual(inv_by_rel["concrete_records.json"]["kind"], "tabular_dataset")
            self.assertEqual(inv_by_rel["concrete_records.json"]["row_count"], 10)
            self.assertEqual(inv_by_rel["study_meta.json"]["kind"], "documentation_or_meta")
            self.assertEqual(inv_by_rel["broken.json"]["kind"], "unreadable_quarantined")

            spec = {
                "case_id": "VIZ_JSON_TEST",
                "cleaning_rules": ["Retained all 10 complete JSON records; quarantined broken.json."],
                "exceptions": [{"source_rel": "broken.json", "issue": "json_error:JSONDecodeError", "impact": "Quarantined."}],
                "charts": [
                    {
                        "chart_id": "j1", "basename": "json_bar", "chart_type": "bar_with_error",
                        "source_rel": "concrete_records.json", "x_col": "mix", "y_col": "strength",
                        "group_order": ["high_water", "low_water"], "reported_n": 10, "error_bar_definition": "ci95",
                        "truncated_baseline": False, "colorblind_safe_palette": True,
                        "title": "Strength from JSON Records", "x_label": "Mix", "y_label": "Strength (MPa)",
                        "figure_caption": "Mean +/- 95pct CI directly from tabular JSON records (n=10).",
                    },
                ],
            }
            sp = work / "spec.json"
            sp.write_text(json.dumps(spec, indent=2), encoding="utf-8")
            r2 = subprocess.run(
                [sys.executable, "-B", str(ENGINE), "build", "--spec", str(sp), "--case", str(inp / "case.json"), "--input", str(inp), "--index", str(work / "material-index.json"), "--work", str(work), "--output", str(out), "--strict"],
                capture_output=True, text=True,
            )
            self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
            repro = subprocess.run([sys.executable, "-B", str(out / "plot_repro.py"), str(inp), str(out / "repro")], capture_output=True, text=True)
            self.assertEqual(repro.returncode, 0, repro.stdout + repro.stderr)
            ver = subprocess.run([sys.executable, "-B", str(out / "verify_data_viz.py"), "--output-dir", str(out), "--input-dir", str(inp)], capture_output=True, text=True)
            self.assertEqual(ver.returncode, 0, ver.stdout + ver.stderr)


if __name__ == "__main__":
    unittest.main()
