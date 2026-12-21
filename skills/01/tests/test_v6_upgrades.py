import csv
import json
import pathlib
import subprocess
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True

SKILL_DIR = pathlib.Path(__file__).resolve().parents[1]
ENGINE = SKILL_DIR / "scripts" / "clean_engine.py"
sys.path.insert(0, str(SKILL_DIR / "scripts"))
import clean_engine  # noqa: E402


def _run_engine(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-B", str(ENGINE), *args],
        capture_output=True,
        text=True,
        check=False,
    )


class TestCleanerV6Upgrades(unittest.TestCase):
    def _init_and_build(
        self,
        root: pathlib.Path,
        files: dict[str, bytes | str],
        table_rules: list[dict],
        case_obj: dict | None = None,
    ) -> tuple[pathlib.Path, pathlib.Path, pathlib.Path]:
        inp, work, out = root / "in", root / "work", root / "out"
        inp.mkdir()
        work.mkdir()
        out.mkdir()
        for rel, content in files.items():
            p = inp / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            if isinstance(content, bytes):
                p.write_bytes(content)
            else:
                p.write_text(content, encoding="utf-8")
        case_p = inp / "case.json"
        case_p.write_text(
            json.dumps(case_obj or {"case_id": "V6-CLEAN-TEST", "output_contract": {}}),
            encoding="utf-8",
        )
        p1 = _run_engine("init", "--case", str(case_p), "--input", str(inp), "--work", str(work), "--output", str(out))
        self.assertEqual(p1.returncode, 0, p1.stdout + "\n" + p1.stderr)
        spec = {
            "case_id": (case_obj or {}).get("case_id", "V6-CLEAN-TEST"),
            "status": "answered",
            "table_rules": table_rules,
        }
        spec_p = work / "spec.json"
        spec_p.write_text(json.dumps(spec), encoding="utf-8")
        p2 = _run_engine(
            "build",
            "--case",
            str(case_p),
            "--input",
            str(inp),
            "--index",
            str(work / "material-index.json"),
            "--work",
            str(work),
            "--output",
            str(out),
            "--spec",
            str(spec_p),
        )
        self.assertEqual(p2.returncode, 0, p2.stdout + "\n" + p2.stderr)
        return inp, work, out

    def test_zero_with_unit_sentinel_guard_and_utf16_zero_width(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            # UTF-16 LE with BOM, CRLF, zero-width space, bare 0, unit-bearing 0 mW, and real sentinel -999
            raw_text = (
                "id,power\r\n"
                "S1,0\r\n"
                "S2,0 mW\r\n"
                "S3,0.00 mW\r\n"
                "S4,\u200b1.25 × 10⁻³ W\r\n"
                "S5,-999\r\n"
            )
            _, _, out = self._init_and_build(
                root,
                {"meas.csv": raw_text.encode("utf-16")},
                [
                    {
                        "table_rel": "meas.csv",
                        "primary_key_columns": ["id"],
                        "column_rules": [
                            {"column": "id", "role": "identifier_or_text"},
                            {
                                "column": "power",
                                "role": "numeric_metric",
                                # Erroneously includes "0" without documented_zero_code=true!
                                "sentinel_values": ["0", "-999"],
                                "target_unit": "W",
                                "unit_conversions": {"W": 1, "mW": 0.001},
                                "preserve_trailing_zeros": True,
                            },
                        ],
                    }
                ],
            )
            val = json.loads((out / "validation.json").read_text(encoding="utf-8"))
            self.assertEqual(val["engine_version"], "6.0.0")
            self.assertTrue(val["passed"])
            self.assertTrue(any("[zero_sentinel_guard]" in w for w in val["warnings"]))

            qs = json.loads((out / "quality-summary.json").read_text(encoding="utf-8"))
            faults = qs["table_reports"][0]["file_faults_repaired"]
            self.assertIn("utf16_bom_present", faults)
            self.assertIn("zero_width_chars_detected", faults)
            self.assertIn("crlf_or_cr_line_endings", faults)

            with (out / "cleaned" / "meas_cleaned.csv").open(encoding="utf-8", newline="") as f:
                rows = {r["id"]: r for r in csv.DictReader(f)}
            # Zero and unit-bearing zeros MUST be preserved, NOT wiped to sentinel!
            self.assertEqual(rows["S1"]["power"], "0")
            self.assertEqual(rows["S1"]["power_status"], "")
            self.assertEqual(rows["S2"]["power"], "0.000")
            self.assertEqual(rows["S2"]["power_status"], "")
            self.assertEqual(rows["S3"]["power"], "0.00000")
            self.assertEqual(rows["S4"]["power"], "0.00125")
            self.assertEqual(rows["S5"]["power"], "")
            self.assertEqual(rows["S5"]["power_status"], "invalid_sentinel")

    def test_order_invariant_dedup_authority_superset_and_sentinel_pk_guard(self) -> None:
        rows_fwd = [
            "id,source,val,note",
            "S-1,draft,10,rough",
            "S1,published,12,",
            "S2,draft,5,extra",
            "S2,draft,5,",
            "-999,draft,7,badpk1",
            "-999,published,8,badpk2",
        ]
        rows_rev = [rows_fwd[0], *reversed(rows_fwd[1:])]
        rules = [
            {
                "table_rel": "t.csv",
                "primary_key_columns": ["id"],
                "dedup_policy": {
                    "enabled": True,
                    "normalize_key": True,
                    "mode": "authority",
                    "authority_column": "source",
                    "authority_order": ["published", "draft"],
                },
                "column_rules": [
                    {"column": "id", "role": "identifier_or_text", "sentinel_values": ["-999"]},
                    {"column": "val", "role": "numeric_metric"},
                ],
            }
        ]
        with tempfile.TemporaryDirectory() as td1, tempfile.TemporaryDirectory() as td2:
            _, _, out1 = self._init_and_build(pathlib.Path(td1), {"t.csv": "\n".join(rows_fwd) + "\n"}, rules)
            _, _, out2 = self._init_and_build(pathlib.Path(td2), {"t.csv": "\n".join(rows_rev) + "\n"}, rules)
            with (out1 / "cleaned" / "t_cleaned.csv").open(encoding="utf-8", newline="") as f:
                r1 = list(csv.DictReader(f))
            with (out2 / "cleaned" / "t_cleaned.csv").open(encoding="utf-8", newline="") as f:
                r2 = list(csv.DictReader(f))
            # Order-invariant: same canonical set of rows whether input is forward or reversed!
            sig = lambda rows: sorted((r["id"], r["source"], r["val"], r["note"], r.get("id_status", "")) for r in rows)
            self.assertEqual(sig(r1), sig(r2))
            # S1 resolved to published (val=12); both sentinel PK (-999) rows preserved distinctly!
            s1_rows = [r for r in r1 if r["id"] in {"S1", "S-1"}]
            self.assertEqual(len(s1_rows), 1)
            self.assertEqual(s1_rows[0]["source"], "published")
            self.assertEqual(s1_rows[0]["val"], "12")
            sentinel_pk_rows = [r for r in r1 if r.get("id_status") == "invalid_sentinel"]
            self.assertEqual(len(sentinel_pk_rows), 2)

        # Also verify consistent_superset holds incompatible records without fabricating hybrid rows
        with tempfile.TemporaryDirectory() as td3:
            csv_inc = "id,a,b\nK1,1,\nK1,,2\n"
            rules_sup = [
                {
                    "table_rel": "inc.csv",
                    "primary_key_columns": ["id"],
                    "dedup_policy": {"enabled": True, "mode": "consistent_superset"},
                    "column_rules": [
                        {"column": "id", "role": "identifier_or_text"},
                        {"column": "a", "role": "numeric_metric"},
                        {"column": "b", "role": "numeric_metric"},
                    ],
                }
            ]
            _, _, out3 = self._init_and_build(pathlib.Path(td3), {"inc.csv": csv_inc}, rules_sup)
            with (out3 / "cleaned" / "inc_cleaned.csv").open(encoding="utf-8", newline="") as f:
                r3 = list(csv.DictReader(f))
            self.assertEqual(len(r3), 2)
            self.assertTrue(all("UNRESOLVED_DUPLICATE_CONFLICT" in r["dedup_qc_flag"] for r in r3))

    def test_compound_interval_uncertainty_affine_conversion_and_reversible_bounds(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            csv_txt = (
                "record_id,temp,conc\n"
                "123456789012345678,20 – 30 °C,< 0.50 mg/L\n"
                "00042,25 ± 2 °C,> 100 mg/L\n"
            )
            _, _, out = self._init_and_build(
                root,
                {"obs.csv": csv_txt},
                [
                    {
                        "table_rel": "obs.csv",
                        "primary_key_columns": ["record_id"],
                        "column_rules": [
                            {"column": "record_id", "role": "identifier_or_text"},
                            {
                                "column": "temp",
                                "role": "numeric_metric",
                                "target_unit": "K",
                                "unit_conversions": {
                                    "K": 1,
                                    "°C": {"factor": 1, "offset": 273.15},
                                },
                            },
                            {
                                "column": "conc",
                                "role": "numeric_metric",
                                "target_unit": "g/L",
                                "unit_conversions": {"g/L": 1, "mg/L": 0.001},
                                "preserve_censored_bound": True,
                            },
                        ],
                    }
                ],
            )
            with (out / "cleaned" / "obs_cleaned.csv").open(encoding="utf-8", newline="") as f:
                rows = {r["record_id"]: r for r in csv.DictReader(f)}
            # 18-digit ID & leading-zero ID preserved verbatim
            self.assertIn("123456789012345678", rows)
            self.assertIn("00042", rows)
            # Interval: affine offset applied to BOTH endpoints (293.15 – 303.15)
            self.assertEqual(rows["123456789012345678"]["temp"], "293.15 – 303.15")
            self.assertIn("INTERVAL", rows["123456789012345678"]["temp_qc_flag"])
            # Uncertainty: affine offset applied ONLY to location, NEVER to ± 2 width!
            self.assertEqual(rows["00042"]["temp"], "298.15 ± 2")
            self.assertIn("UNCERTAINTY", rows["00042"]["temp_qc_flag"])
            # Censored bounds preserved in *_bound column with exact Decimal conversion
            self.assertEqual(rows["123456789012345678"]["conc"], "")
            self.assertEqual(rows["123456789012345678"]["conc_status"], "below_LOD")
            self.assertEqual(rows["123456789012345678"]["conc_bound"], "< 0.00050 g/L")
            self.assertEqual(rows["00042"]["conc_status"], "above_ULOQ")
            self.assertEqual(rows["00042"]["conc_bound"], "> 0.100 g/L")

            qs = json.loads((out / "quality-summary.json").read_text(encoding="utf-8"))
            self.assertTrue(qs["table_reports"][0]["conversion_audit"]["all_inverse_exact"])
            rt = clean_engine.roundtrip_convert_measurement(
                "<= 1.25 × 10⁻³ mW", target_unit="W", unit_conversions={"W": 1, "mW": 0.001}
            )
            self.assertTrue(rt["ok"] and rt["inverse_roundtrip_exact"])
            self.assertEqual(rt["rendered_with_unit"], "<= 0.00000125 W")


if __name__ == "__main__":
    unittest.main()
