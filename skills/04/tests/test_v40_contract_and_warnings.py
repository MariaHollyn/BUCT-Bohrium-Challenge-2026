#!/usr/bin/env python3
"""v4.1.0 regression tests: soft warnings/degenerate secondary analysis do not force partial; contract_fields, result_extra, file_map & aliases work."""
from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import json
import pathlib
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
ENGINE = ROOT / "scripts" / "pipeline_engine.py"


class TestPipelineV40ContractAndWarnings(unittest.TestCase):
    def test_soft_warnings_and_custom_contract_deliver_completed_status(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            inp, work, out = root / "in", root / "work", root / "out"
            inp.mkdir()
            (inp / "case.json").write_text(
                json.dumps(
                    {
                        "case_id": "V40_PIPE_CONTRACT",
                        "output_contract": {
                            "status": "answered|partial|input_error",
                            "required_files": [
                                "report.md",
                                "cleaned_table.csv",
                                "custom_stats.csv",
                                "result.json",
                            ],
                            "required_fields": [
                                "case_id",
                                "status",
                                "executive_brief",
                                "pipeline_steps",
                                "metrics_reconciled",
                            ],
                        },
                    }
                ),
                encoding="utf-8",
            )
            (inp / "main.csv").write_text(
                "id,group,dose,response,flat_col\n"
                "1,A,1,10.2,7\n2,A,2,11.8,7\n3,A,3,13.5,7\n4,A,4,15.1,7\n5,A,5,16.9,7\n"
                "6,B,1,20.4,7\n7,B,2,23.1,7\n8,B,3,26.0,7\n9,B,4,28.8,7\n10,B,5,31.2,7\n",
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

            tpl = work / "report.md"
            tpl.write_text(
                "Mean response is {{D.response.mean:.2f}} mg/L (n={{D.response.n}}), "
                "group comparison p={{G.p_primary:.4g}}.\n",
                encoding="utf-8",
            )
            spec = {
                "case_id": "V40_PIPE_CONTRACT",
                "status": "answered",
                "primary_source": {"type": "file", "file": "main.csv"},
                # Deliberately include an unused extra unit key + secondary constant-column correlation
                "units": {"response": "mg/L", "unused_meta": "unitless"},
                "cleaning_steps": [
                    {"op": "flag_outliers_iqr", "columns": ["response"], "k": 1.5}
                ],
                "analyses": [
                    {"id": "D", "type": "describe", "columns": ["dose", "response"]},
                    {
                        "id": "G",
                        "type": "group_compare",
                        "group_col": "group",
                        "value_col": "response",
                        "family_id": "main",
                    },
                    {
                        "id": "C_FLAT",
                        "type": "correlation",
                        "x_col": "flat_col",
                        "y_col": "response",
                    },
                ],
                "contract_fields": {
                    "executive_brief": "Five-stage analysis completed with single-source metric bindings.",
                },
                "file_map": {
                    "custom_stats.csv": "stats-summary.csv",
                },
            }
            sp = work / "pipeline-spec.json"
            sp.write_text(json.dumps(spec, indent=2), encoding="utf-8")

            r2 = subprocess.run(
                [
                    sys.executable,
                    "-B",
                    str(ENGINE),
                    "run",
                    "--spec",
                    str(sp),
                    "--report-template",
                    str(tpl),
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
            self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
            self.assertLessEqual(len(r2.stdout.splitlines()), 40)

            res = json.loads((out / "result.json").read_text(encoding="utf-8"))
            val = json.loads((out / "validation.json").read_text(encoding="utf-8"))
            man = json.loads((out / "run-manifest.json").read_text(encoding="utf-8"))

            self.assertEqual(res["status"], "answered")
            self.assertEqual(
                res["executive_brief"],
                "Five-stage analysis completed with single-source metric bindings.",
            )
            self.assertEqual(len(res["pipeline_steps"]), 5)
            self.assertTrue((out / "report.md").is_file())
            self.assertTrue((out / "cleaned_table.csv").is_file())
            self.assertTrue((out / "custom_stats.csv").is_file())
            self.assertNotIn("{{", (out / "analysis-report.md").read_text(encoding="utf-8"))
            self.assertTrue(val["valid"])
            self.assertTrue(len(val["warnings"]) >= 1)
            self.assertTrue(man["complete"])

            r3 = subprocess.run(
                [
                    sys.executable,
                    "-B",
                    str(out / "verify_delivery.py"),
                    "--input-dir",
                    str(inp),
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
