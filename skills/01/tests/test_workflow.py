#!/usr/bin/env python3
"""Strict E2E tests for scientific-data-cleaner."""
from __future__ import annotations

import sys
sys.dont_write_bytecode = True

import csv
import json
import pathlib
import shutil
import subprocess
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
ENGINE = ROOT / "scripts" / "clean_engine.py"
DEMO = ROOT / "examples" / "minimal-demo"
TEMPLATE = ROOT / "assets" / "clean-spec-template.json"


class TestScientificDataCleaner(unittest.TestCase):
    def test_strict_e2e_and_reproduce_clean_cli(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_p = pathlib.Path(td)
            inp, work, out = td_p / "inp", td_p / "work", td_p / "out"
            shutil.copytree(DEMO, inp)
            # Inject UTF-8 BOM + CRLF on the temp copy to verify real byte-level fault repair
            csv_p = inp / "published_aggregate.csv"
            raw_txt = csv_p.read_text(encoding="utf-8").replace("\n", "\r\n")
            csv_p.write_bytes(b"\xef\xbb\xbf" + raw_txt.encode("utf-8"))

            r1 = subprocess.run([
                sys.executable, str(ENGINE), "init",
                "--case", str(inp / "sample-case.json"),
                "--input", str(inp), "--work", str(work), "--output", str(out),
            ], capture_output=True, text=True)
            self.assertEqual(r1.returncode, 0, r1.stderr)
            idx = json.loads((work / "material-index.json").read_text(encoding="utf-8"))
            self.assertIn("utf8_bom_present", idx["tables"][0]["file_faults"])

            ans = work / "answer.md"
            ans.write_text("# Cleaning Summary\nPublished aggregate transcriptions only; neither population statistics inference nor imputation of missing values is performed.\n", encoding="utf-8")

            r2 = subprocess.run([
                sys.executable, str(ENGINE), "build",
                "--spec", str(TEMPLATE), "--answer-file", str(ans),
                "--case", str(inp / "sample-case.json"),
                "--input", str(inp), "--index", str(work / "material-index.json"),
                "--work", str(work), "--output", str(out), "--strict",
            ], capture_output=True, text=True)
            self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)

            val = json.loads((out / "validation.json").read_text(encoding="utf-8"))
            self.assertEqual(val["status"], "PASS", val)
            self.assertEqual(val["quality_summary"]["rows_raw"], 7)
            self.assertEqual(val["quality_summary"]["dedup_removed"], 1)
            self.assertEqual(val["quality_summary"]["rows_cleaned"], 6)

            # Inspect cleaned CSV values directly
            cleaned_csv = out / "cleaned" / "published_aggregate_cleaned.csv"
            self.assertFalse(cleaned_csv.read_bytes().startswith(b"\xef\xbb\xbf"))
            with cleaned_csv.open("r", encoding="utf-8", newline="") as fh:
                rows = {r["sample_id"]: r for r in csv.DictReader(fh)}
            self.assertEqual(len(rows), 6)
            self.assertEqual(rows["S-001"]["conc_mg_L"], "12.5")
            self.assertEqual(rows["S-002"]["conc_mg_L"], "0.5")
            self.assertEqual(rows["S-003"]["conc_mg_L"], "0")
            self.assertEqual(rows["S-004"]["conc_mg_L"], "")
            self.assertEqual(rows["S-004"]["conc_mg_L_status"], "invalid_sentinel")
            self.assertEqual(rows["S-005"]["conc_mg_L"], "")
            self.assertEqual(rows["S-005"]["conc_mg_L_status"], "below_LOD")
            self.assertEqual(rows["S-005"]["ph"], "6.9")
            self.assertEqual(rows["S-006"]["conc_mg_L"], "")
            self.assertEqual(rows["S-006"]["conc_mg_L_status"], "not_detected")
            self.assertEqual(rows["S-006"]["ph"], "16.8")
            self.assertIn("OUT_OF_BOUNDS", rows["S-006"]["ph_qc_flag"])

            # Verify standalone reproduce_clean.py CLI passes with 0 errors
            r3 = subprocess.run([
                sys.executable, str(out / "reproduce_clean.py"),
                "--output-dir", str(out), "--input-dir", str(inp),
            ], capture_output=True, text=True)
            self.assertEqual(r3.returncode, 0, r3.stdout + r3.stderr)
            self.assertIn("errors=0", r3.stdout)

    def test_corrupt_binary_quarantine(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_p = pathlib.Path(td)
            inp, work, out = td_p / "inp", td_p / "work", td_p / "out"
            shutil.copytree(DEMO, inp)
            (inp / "corrupt_dump.csv").write_bytes(b"\x00\x01\x02CORRUPT")
            r1 = subprocess.run([
                sys.executable, str(ENGINE), "init",
                "--case", str(inp / "sample-case.json"),
                "--input", str(inp), "--work", str(work), "--output", str(out),
            ], capture_output=True, text=True)
            self.assertEqual(r1.returncode, 0, r1.stderr)
            idx = json.loads((work / "material-index.json").read_text(encoding="utf-8"))
            self.assertEqual(idx["unreadable_count"], 1)


if __name__ == "__main__":
    unittest.main()
