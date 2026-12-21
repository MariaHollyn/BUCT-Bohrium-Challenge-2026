#!/usr/bin/env python3
"""v4.0.0 regression tests: soft warnings/overclaims do not demote rendered charts to partial, and custom output_contract works."""
from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import json
import pathlib
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
ENGINE = ROOT / "scripts" / "viz_engine.py"


class TestVizV40ContractAndWarnings(unittest.TestCase):
    def test_soft_warnings_do_not_demote_completed_viz_to_partial(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            inp, work, out = root / "in", root / "work", root / "out"
            inp.mkdir()
            (inp / "case.json").write_text(
                json.dumps(
                    {
                        "case_id": "V40_VIZ_SOFT",
                        "output_contract": {
                            "status": "answered|partial|input_error",
                            "required_files": [
                                "fig_main.png",
                                "figure-captions.md",
                                "result.json",
                            ],
                            "required_fields": [
                                "case_id",
                                "status",
                                "design_notes",
                                "figures",
                            ],
                        },
                    }
                ),
                encoding="utf-8",
            )
            (inp / "measurements.csv").write_text(
                "grp,x,y\n"
                "A,1,2.1\nA,2,3.9\nA,3,6.2\nA,4,7.8\n"
                "B,1,4.0\nB,2,6.5\nB,3,9.1\nB,4,11.4\n",
                encoding="utf-8",
            )
            r1 = subprocess.run(
                [
                    sys.executable,
                    "-B",
                    str(ENGINE),
                    "init",
                    "--case",
                    str(inp / "case.json"),
                    "--input",
                    str(inp),
                    "--work",
                    str(work),
                    "--output",
                    str(out),
                ],
                capture_output=True,
                text=True,
            )
            self.assertEqual(r1.returncode, 0, r1.stdout + r1.stderr)
            self.assertLessEqual(len(r1.stdout.splitlines()), 40)

            spec = {
                "case_id": "V40_VIZ_SOFT",
                "status": "answered",
                # Deliberately trigger soft overclaim warning and omit reported_n to verify WARN != partial
                "executive_summary": "Approved by Lin for publication visual review.",
                "charts": [
                    {
                        "chart_id": "Fig1",
                        "basename": "chart_main",
                        "chart_type": "scatter",
                        "source_rel": "measurements.csv",
                        "title": "Measured y across x",
                        "x_col": "x",
                        "y_col": "y",
                        "group_col": "grp",
                        "x_label": "Dose (mg)",
                        "y_label": "Signal (V)",
                        "show_trendline": True,
                        "figure_caption": "Scatter plot of two groups (n=8).",
                    }
                ],
                "contract_fields": {
                    "design_notes": "Okabe-Ito palette with distinct markers and OLS trendlines.",
                },
                "file_map": {
                    "fig_main.png": "chart_main.png",
                },
            }
            sp = work / "viz-spec.json"
            sp.write_text(json.dumps(spec, indent=2), encoding="utf-8")

            r2 = subprocess.run(
                [
                    sys.executable,
                    "-B",
                    str(ENGINE),
                    "build",
                    "--spec",
                    str(sp),
                    "--case",
                    str(inp / "case.json"),
                    "--input",
                    str(inp),
                    "--index",
                    str(work / "material-index.json"),
                    "--work",
                    str(work),
                    "--output",
                    str(out),
                ],
                capture_output=True,
                text=True,
            )
            self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
            self.assertLessEqual(len(r2.stdout.splitlines()), 40)

            res = json.loads((out / "result.json").read_text(encoding="utf-8"))
            val = json.loads((out / "validation.json").read_text(encoding="utf-8"))
            man = json.loads((out / "run-manifest.json").read_text(encoding="utf-8"))

            self.assertEqual(res["status"], "answered")
            self.assertEqual(
                res["design_notes"],
                "Okabe-Ito palette with distinct markers and OLS trendlines.",
            )
            self.assertTrue((out / "fig_main.png").is_file())
            self.assertTrue(val["passed"])
            self.assertEqual(val["status"], "WARN")
            self.assertTrue(len(val["warnings"]) >= 1)
            self.assertTrue(man["complete"])

            r3 = subprocess.run(
                [
                    sys.executable,
                    "-B",
                    str(out / "verify_delivery.py"),
                    "--input-dir",
                    str(inp),
                    "--with-domain",
                    "--report",
                    str(work / "delivery-review.json"),
                ],
                capture_output=True,
                text=True,
            )
            self.assertEqual(r3.returncode, 0, r3.stdout + r3.stderr)
            self.assertLessEqual(len(r3.stdout.splitlines()), 40)


if __name__ == "__main__":
    unittest.main()
