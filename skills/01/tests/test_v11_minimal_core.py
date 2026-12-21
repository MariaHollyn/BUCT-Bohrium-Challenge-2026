#!/usr/bin/env python3
"""Focused v1.1 minimal-core tests for scientific-data-cleaner (zero-width, trailing Â, x10^, paired unit col, ISO date, audit JSON & contract)."""
from __future__ import annotations

import sys
sys.dont_write_bytecode = True

import csv
import json
import pathlib
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
ENGINE = ROOT / "scripts" / "clean_engine.py"


class TestCleanerMinimalCoreV11(unittest.TestCase):
    def test_published_aggregate_workorder_faults_and_zero_imputation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = pathlib.Path(td)
            inp, work, out = p / "in", p / "work", p / "out"
            inp.mkdir()
            (inp / "case.json").write_text(
                json.dumps({
                    "case_id": "V11_MINCORE",
                    "output_contract": {
                        "required_files": ["cleaned_table.csv", "cleaning-audit-log.json", "data-quality-report.md", "result.json"],
                        "required_fields": ["case_id", "status", "faults_detected", "imputation_performed", "reconciliation_passed", "uncertainty"],
                    },
                }),
                encoding="utf-8",
            )
            (inp / "dirty.csv").write_text(
                "StudyID,SampleCode,MeasurementDate,Conc_Raw,Unit_Raw,Yield_pct,QC_Flag\n"
                "S01,CAT-001,2025/03/15,1.25x10^2,ug/mL,88.4,PASS\n"
                "S01, cat-001 ,2025-03-15,125.0,μg/mL,88.4,PASS\n"
                "S02,CAT-002,15-Mar-2025,0.0,mg/LÂ,0.0,PASS\n"
                "S03,CAT-003,2025/03/16,N.D.,μg/mL,-999,FAIL\n"
                "S04,CAT-004,2025/03/17,<LOD,u g/mL,,WARN\n"
                "S05,CAT-005\u200b,2025/03/18,4.8e1,mg/L,94.2,PASS\n",
                encoding="utf-8",
            )

            r1 = subprocess.run([sys.executable, "-B", str(ENGINE), "init", "--case", str(inp / "case.json"), "--input", str(inp), "--work", str(work), "--output", str(out)], capture_output=True, text=True)
            self.assertEqual(r1.returncode, 0, r1.stdout + r1.stderr)

            spec = json.loads((work / "clean-spec.starter.json").read_text(encoding="utf-8"))
            self.assertEqual(spec["table_rules"][0]["primary_key_columns"], ["StudyID", "SampleCode"])
            for cr in spec["table_rules"][0]["column_rules"]:
                if cr["column"] == "Conc_Raw":
                    cr["target_unit"] = "ug/mL"
                    cr["unit_column"] = "Unit_Raw"
                    cr["unit_conversions"] = {"ug/mL": 1.0, "µg/mL": 1.0, "mg/L": 1.0}
                elif cr["column"] == "Yield_pct":
                    cr["physical_min"] = 0.0
                    cr["physical_max"] = 100.0
            sp = work / "clean-spec.json"
            sp.write_text(json.dumps(spec, ensure_ascii=False, indent=2), encoding="utf-8")

            r2 = subprocess.run(
                [sys.executable, "-B", str(ENGINE), "build", "--spec", str(sp), "--case", str(inp / "case.json"), "--input", str(inp), "--index", str(work / "material-index.json"), "--work", str(work), "--output", str(out), "--strict"],
                capture_output=True, text=True,
            )
            self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)

            for req_f in ("cleaned_table.csv", "cleaning-audit-log.json", "data-quality-report.md", "result.json"):
                self.assertTrue((out / req_f).is_file(), f"missing {req_f}")

            res = json.loads((out / "result.json").read_text(encoding="utf-8"))
            self.assertFalse(res["imputation_performed"])
            self.assertTrue(res["reconciliation_passed"])
            self.assertIn("faults_detected", res)
            self.assertIn("uncertainty", res)

            with (out / "cleaned_table.csv").open("r", encoding="utf-8", newline="") as fh:
                rows = {r["SampleCode"]: r for r in csv.DictReader(fh)}
            self.assertEqual(len(rows), 5)
            self.assertEqual(rows["CAT-001"]["Conc_Raw"], "125")
            self.assertEqual(rows["CAT-001"]["MeasurementDate"], "2025-03-15")
            self.assertEqual(rows["CAT-002"]["Conc_Raw"], "0")
            self.assertEqual(rows["CAT-002"]["Unit_Raw"], "ug/mL")
            self.assertEqual(rows["CAT-002"]["MeasurementDate"], "2025-03-15")
            self.assertEqual(rows["CAT-003"]["Conc_Raw"], "")
            self.assertEqual(rows["CAT-003"]["Conc_Raw_status"], "not_detected")
            self.assertEqual(rows["CAT-003"]["Yield_pct"], "")
            self.assertEqual(rows["CAT-003"]["Yield_pct_status"], "invalid_sentinel")
            self.assertEqual(rows["CAT-004"]["Conc_Raw"], "")
            self.assertEqual(rows["CAT-004"]["Conc_Raw_status"], "below_LOD")
            self.assertEqual(rows["CAT-004"]["Yield_pct"], "")
            self.assertEqual(rows["CAT-004"]["Yield_pct_status"], "missing_entry")
            self.assertIn("CAT-005", rows)
            self.assertEqual(rows["CAT-005"]["Conc_Raw"], "48")

            r3 = subprocess.run([sys.executable, "-B", str(out / "reproduce_clean.py"), "--output-dir", str(out), "--input-dir", str(inp)], capture_output=True, text=True)
            self.assertEqual(r3.returncode, 0, r3.stdout + r3.stderr)
            self.assertIn("errors=0", r3.stdout)
            # Paired unit column must stay synchronized with target_unit after conversion
            self.assertEqual(rows["CAT-001"]["Unit_Raw"], "ug/mL")
            self.assertEqual(rows["CAT-005"]["Unit_Raw"], "ug/mL")

    def test_v11_utf16_bdl_true_zero_unmapped_unit_and_mirror_repro(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            inp, work, out = root / "in", root / "work", root / "out"
            inp.mkdir()
            csv_txt = (
                "Sample_ID,Date_Raw,Conc_Raw,Unit_Raw\r\n"
                "S-01,2025/03/15,0.0,furlong\r\n"
                "S-02,03/04/2025,1.25x10^2,ug/L\r\n"
                "S-03,2025-3-5,BDL,mg/L\r\n"
                "S-04,2025.03.16,BQL,mg/L\r\n"
                "S-05,2025-03-17,０．００,ug/L\r\n"
            )
            (inp / "dirty.csv").write_bytes(csv_txt.encode("utf-16"))
            case = {
                "case_id": "EDGE_01_V11",
                "output_contract": {
                    "required_files": ["cleaned_table.csv", "cleaning-audit-log.csv", "data-quality-report.md"],
                    "required_fields": ["faults_detected", "imputation_performed", "reconciliation_passed"],
                },
            }
            (inp / "case.json").write_text(json.dumps(case), encoding="utf-8")
            r1 = subprocess.run([sys.executable, "-B", str(ENGINE), "init", "--case", str(inp / "case.json"), "--input", str(inp), "--work", str(work), "--output", str(out)], capture_output=True, text=True)
            self.assertEqual(r1.returncode, 0, r1.stdout + r1.stderr)
            spec = {
                "case_id": "EDGE_01_V11",
                "status": "answered",
                "scope_boundary": "Published aggregate table transcription only; no imputation or population inference.",
                "executive_summary": "Edge test for UTF-16, BDL/BQL, true-zero unmapped unit, and unit sync.",
                "table_rules": [{
                    "source_rel": "dirty.csv",
                    "output_name": "dirty_cleaned.csv",
                    "normalize_encoding_and_text": True,
                    "primary_key_columns": ["Sample_ID"],
                    "dedup_policy": {"enabled": True, "normalize_key": True, "keep": "most_complete", "rule_id": "D1", "rationale": "PK"},
                    "column_rules": [
                        {"column": "Sample_ID", "role": "identifier_or_text", "missing_strategy": "tag_only_no_imputation", "rule_id": "ID1", "rationale": "PK"},
                        {"column": "Date_Raw", "role": "date", "missing_strategy": "tag_only_no_imputation", "rule_id": "DT1", "rationale": "ISO date"},
                        {"column": "Conc_Raw", "role": "numeric_metric", "preserve_true_zero": True, "missing_strategy": "tag_only_no_imputation", "unit_column": "Unit_Raw", "target_unit": "mg/L", "unit_conversions": {"mg/L": 1.0, "ug/L": 0.001, "µg/L": 0.001}, "sentinel_values": ["-999", "NA"], "rule_id": "C1", "rationale": "Conc"},
                        {"column": "Unit_Raw", "role": "identifier_or_text", "missing_strategy": "tag_only_no_imputation", "rule_id": "U1", "rationale": "Unit"},
                    ],
                }],
            }
            (work / "spec.json").write_text(json.dumps(spec), encoding="utf-8")
            r2_strict = subprocess.run([sys.executable, "-B", str(ENGINE), "build", "--spec", str(work / "spec.json"), "--case", str(inp / "case.json"), "--input", str(inp), "--index", str(work / "material-index.json"), "--work", str(work), "--output", str(out), "--strict"], capture_output=True, text=True)
            self.assertEqual(r2_strict.returncode, 1, r2_strict.stdout + r2_strict.stderr)
            self.assertIn("[unit] unmapped unit", r2_strict.stdout)
            r2 = subprocess.run([sys.executable, "-B", str(ENGINE), "build", "--spec", str(work / "spec.json"), "--case", str(inp / "case.json"), "--input", str(inp), "--index", str(work / "material-index.json"), "--work", str(work), "--output", str(out)], capture_output=True, text=True)
            self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
            with (out / "cleaned_table.csv").open("r", encoding="utf-8", newline="") as fh:
                rows = {r["Sample_ID"]: r for r in csv.DictReader(fh)}
            # True zero preserved even with unmapped paired unit, AND unmapped unit is flagged
            self.assertEqual(rows["S-01"]["Conc_Raw"], "0")
            self.assertEqual(rows["S-01"]["Conc_Raw_qc_flag"], "UNMAPPED_UNIT:furlong")
            # Paired unit updated to target_unit after conversion (including full-width zero)
            self.assertEqual(rows["S-02"]["Conc_Raw"], "0.125")
            self.assertEqual(rows["S-02"]["Unit_Raw"], "mg/L")
            self.assertEqual(rows["S-02"]["Date_Raw_qc_flag"], "AMBIGUOUS_DATE")
            self.assertEqual(rows["S-05"]["Conc_Raw"], "0")
            self.assertEqual(rows["S-05"]["Unit_Raw"], "mg/L")
            # BDL and BQL both tagged below_LOD without imputation
            self.assertEqual(rows["S-03"]["Conc_Raw"], "")
            self.assertEqual(rows["S-03"]["Conc_Raw_status"], "below_LOD")
            self.assertEqual(rows["S-04"]["Conc_Raw_status"], "below_LOD")
            r3 = subprocess.run([sys.executable, "-B", str(out / "reproduce_clean.py"), "--output-dir", str(out), "--input-dir", str(inp)], capture_output=True, text=True)
            self.assertEqual(r3.returncode, 0, r3.stdout + r3.stderr)
            self.assertIn("errors=0", r3.stdout)

    def test_v11_missing_required_file_even_with_stale_copy(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            inp, work, out = root / "in", root / "work", root / "out"
            inp.mkdir()
            out.mkdir()
            (inp / "t1.csv").write_text("id,val\nA,1.5\nB,2.0\n", encoding="utf-8")
            (inp / "t2.csv").write_text("id,val\nC,3.5\nD,4.0\n", encoding="utf-8")
            # Pre-seed stale engine-owned cleaned_table.csv (not produced when 2 tables exist) + valid custom agent file
            (out / "cleaned_table.csv").write_bytes(b"stale")
            (out / "agent_summary.md").write_text("Agent note\n", encoding="utf-8")
            case = {"case_id": "REQ01", "output_contract": {"required_files": ["cleaned_table.csv", "agent_summary.md"]}}
            (inp / "case.json").write_text(json.dumps(case), encoding="utf-8")
            r1 = subprocess.run([sys.executable, "-B", str(ENGINE), "init", "--case", str(inp / "case.json"), "--input", str(inp), "--work", str(work), "--output", str(out)], capture_output=True, text=True)
            self.assertEqual(r1.returncode, 0, r1.stdout + r1.stderr)
            r2 = subprocess.run([sys.executable, "-B", str(ENGINE), "build", "--spec", str(work / "clean-spec.starter.json"), "--case", str(inp / "case.json"), "--input", str(inp), "--index", str(work / "material-index.json"), "--work", str(work), "--output", str(out), "--strict"], capture_output=True, text=True)
            self.assertEqual(r2.returncode, 1, r2.stdout + r2.stderr)
            val = json.loads((out / "validation.json").read_text(encoding="utf-8"))
            self.assertEqual(val["status"], "WARN")
            self.assertEqual(val["checks"]["required_output_files"], "WARN")
            self.assertTrue(any("Missing required output: cleaned_table.csv" in w for w in val["warnings"]))
            self.assertFalse(any("agent_summary.md" in w for w in val["warnings"]))
            # Default non-blocking mode returns rc=0 without deadlocking
            r2_nb = subprocess.run([sys.executable, "-B", str(ENGINE), "build", "--spec", str(work / "clean-spec.starter.json"), "--case", str(inp / "case.json"), "--input", str(inp), "--index", str(work / "material-index.json"), "--work", str(work), "--output", str(out)], capture_output=True, text=True)
            self.assertEqual(r2_nb.returncode, 0, r2_nb.stdout + r2_nb.stderr)

    def test_v11_case_sensitive_si_units_zero_bounds_and_distinct_identifier_keys(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            # Case A: mW vs MW (10^9 difference) + true zero physical bounds [1, 10]
            inp_u, wk_u, out_u = root / "in_u", root / "wk_u", root / "out_u"
            inp_u.mkdir()
            (inp_u / "case.json").write_text(json.dumps({"case_id": "QC_UNITS"}), encoding="utf-8")
            (inp_u / "data.csv").write_text("id,power,temp\nA,2 mW,0\nB,2 MW,5\nC,2 W,11\nD,2 W,-1\n", encoding="utf-8")
            subprocess.run([sys.executable, "-B", str(ENGINE), "init", "--case", str(inp_u / "case.json"), "--input", str(inp_u), "--work", str(wk_u), "--output", str(out_u)], check=True, capture_output=True)
            spec_u = {
                "case_id": "QC_UNITS",
                "scope_boundary": "Transcription QC only.",
                "executive_summary": "Checked units and bounds.",
                "table_rules": [{
                    "table_rel": "data.csv",
                    "primary_key_columns": ["id"],
                    "output_name": "clean.csv",
                    "column_rules": [
                        {"column": "power", "role": "numeric_metric", "target_unit": "W", "unit_conversions": {"mW": 0.001, "MW": 1000000, "W": 1}},
                        {"column": "temp", "role": "numeric_metric", "physical_min": 1, "physical_max": 10, "outlier_action": "flag_only"},
                    ],
                }],
                "exceptions": [],
                "uncertainties": ["Review flagged cells."],
            }
            (wk_u / "spec.json").write_text(json.dumps(spec_u), encoding="utf-8")
            ru = subprocess.run([sys.executable, "-B", str(ENGINE), "build", "--spec", str(wk_u / "spec.json"), "--case", str(inp_u / "case.json"), "--input", str(inp_u), "--index", str(wk_u / "material-index.json"), "--work", str(wk_u), "--output", str(out_u), "--strict"], capture_output=True, text=True)
            self.assertEqual(ru.returncode, 0, ru.stdout + ru.stderr)
            with (out_u / "cleaned" / "clean.csv").open("r", encoding="utf-8", newline="") as fh:
                rows_u = {r["id"]: r for r in csv.DictReader(fh)}
            self.assertEqual(float(rows_u["A"]["power"]), 0.002)
            self.assertEqual(float(rows_u["B"]["power"]), 2000000.0)
            self.assertEqual(rows_u["A"]["temp"], "0")
            self.assertEqual(rows_u["A"]["temp_qc_flag"], "OUT_OF_BOUNDS[1,10]")
            self.assertEqual(rows_u["B"]["temp_qc_flag"], "")
            self.assertEqual(rows_u["C"]["temp_qc_flag"], "OUT_OF_BOUNDS[1,10]")
            self.assertEqual(rows_u["D"]["temp_qc_flag"], "OUT_OF_BOUNDS[1,10]")

            # Case B: distinct punctuation keys (A.1 vs A1, B/2 vs B2) and leading zeros (000 vs 0)
            inp_k, wk_k, out_k = root / "in_k", root / "wk_k", root / "out_k"
            inp_k.mkdir()
            (inp_k / "case.json").write_text(json.dumps({"case_id": "QC_KEYS"}), encoding="utf-8")
            (inp_k / "data.csv").write_text("id,reading\nA.1,17\nA1,22\nB/2,7\nB2,8\n000,3\n0,4\n", encoding="utf-8")
            subprocess.run([sys.executable, "-B", str(ENGINE), "init", "--case", str(inp_k / "case.json"), "--input", str(inp_k), "--work", str(wk_k), "--output", str(out_k)], check=True, capture_output=True)
            spec_k = {
                "case_id": "QC_KEYS",
                "scope_boundary": "Transcription QC only.",
                "executive_summary": "Checked distinct identifier keys.",
                "table_rules": [{
                    "table_rel": "data.csv",
                    "primary_key_columns": ["id"],
                    "output_name": "clean.csv",
                    "column_rules": [{"column": "id", "role": "identifier_or_text"}],
                    "dedup_policy": {"enabled": True, "normalize_key": True, "keep": "most_complete"},
                }],
                "exceptions": [],
                "uncertainties": ["Review flagged cells."],
            }
            (wk_k / "spec.json").write_text(json.dumps(spec_k), encoding="utf-8")
            rk = subprocess.run([sys.executable, "-B", str(ENGINE), "build", "--spec", str(wk_k / "spec.json"), "--case", str(inp_k / "case.json"), "--input", str(inp_k), "--index", str(wk_k / "material-index.json"), "--work", str(wk_k), "--output", str(out_k), "--strict"], capture_output=True, text=True)
            self.assertEqual(rk.returncode, 0, rk.stdout + rk.stderr)
            with (out_k / "cleaned" / "clean.csv").open("r", encoding="utf-8", newline="") as fh:
                rows_k = list(csv.DictReader(fh))
            self.assertEqual([r["id"] for r in rows_k], ["A.1", "A1", "B/2", "B2", "000", "0"])


if __name__ == "__main__":
    unittest.main()
