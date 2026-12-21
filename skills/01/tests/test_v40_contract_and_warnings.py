#!/usr/bin/env python3
"""v4.0.0 regression tests: soft warnings/overclaims must not demote valid completed runs to partial, and custom output_contract works."""
from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import json
import pathlib
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
ENGINE = ROOT / "scripts" / "clean_engine.py"


class TestCleanerV40ContractAndWarnings(unittest.TestCase):
    def test_soft_warnings_and_overclaim_do_not_demote_to_partial(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            inp, work, out = root / "in", root / "work", root / "out"
            inp.mkdir()
            (inp / "case.json").write_text(
                json.dumps(
                    {
                        "case_id": "V40_SOFT_WARN",
                        "output_contract": {
                            "status": "answered|partial|input_error",
                            "required_files": [
                                "custom_clean.csv",
                                "data-quality-report.md",
                                "result.json",
                            ],
                            "required_fields": [
                                "case_id",
                                "status",
                                "custom_summary",
                                "faults_detected",
                            ],
                        },
                    }
                ),
                encoding="utf-8",
            )
            # Includes ambiguous date (03/04/2025) and unmapped unit (furlong) + valid rows
            (inp / "samples.csv").write_text(
                "sample_id,obs_date,conc,unit\n"
                "S-01,2025-03-10,500,ug/L\n"
                "S-02,03/04/2025,0.0,furlong\n"
                "S-03,2025-03-12,ND,mg/L\n",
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
                "case_id": "V40_SOFT_WARN",
                "status": "answered",
                "scope_boundary": "Transcription QC.",
                # Deliberately trigger overclaim warning regex to verify non-fatal handling
                "executive_summary": "These raw experimental data were cleaned and audited.",
                "table_rules": [
                    {
                        "table_rel": "samples.csv",
                        "output_name": "samples_cleaned.csv",
                        "primary_key_columns": ["sample_id"],
                        "column_rules": [
                            {"column": "sample_id", "role": "identifier_or_text"},
                            {"column": "obs_date", "role": "date"},
                            {
                                "column": "conc",
                                "role": "numeric_metric",
                                "unit_column": "unit",
                                "target_unit": "mg/L",
                                "unit_conversions": {"mg/L": 1.0, "ug/L": 0.001},
                            },
                            {"column": "unit", "role": "identifier_or_text"},
                        ],
                    }
                ],
                "contract_fields": {
                    "custom_summary": "All 3 rows reconciled with 0 silent imputations.",
                },
                "file_map": {
                    "custom_clean.csv": "cleaned/samples_cleaned.csv",
                },
            }
            spec_p = work / "clean-spec.json"
            spec_p.write_text(json.dumps(spec, indent=2), encoding="utf-8")

            r2 = subprocess.run(
                [
                    sys.executable,
                    "-B",
                    str(ENGINE),
                    "build",
                    "--spec",
                    str(spec_p),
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
            self.assertEqual(res["custom_summary"], "All 3 rows reconciled with 0 silent imputations.")
            self.assertTrue((out / "custom_clean.csv").is_file())
            self.assertTrue(val["passed"])
            self.assertEqual(val["status"], "WARN")
            self.assertTrue(any("[overclaim]" in w for w in val["warnings"]))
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
