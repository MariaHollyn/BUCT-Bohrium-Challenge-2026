"""Field-level regression cases from the cleaning review."""

from pathlib import Path
import csv, sys, unittest, tempfile, subprocess, json

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import clean_engine as engine


def read(p):
    with p.open(encoding="utf8", newline="") as stream:
        return list(csv.DictReader(stream))


class TestTranscriptions(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.inp = self.root / "input"
        self.inp.mkdir()
        self.out = self.root / "out"
        self.work = self.root / "work"
        self.rows = [
            ["batch", "id", "mass", "unit"],
            ["S", "", "2100", "mg"],
            ["S", "", "3200", "mg"],
            ["S", "NA", "9999", "mg"],
            ["S", "000", "5 mg", "mg"],
            ["S", "0", "5 mg", "g"],
            ["S", "C", "1e-400", "g"],
        ]
        self.rule = dict(
            table_rel="series.csv",
            primary_key_columns=["batch", "id"],
            dedup_policy={"enabled": True},
            column_rules=[
                dict(
                    column="mass",
                    role="numeric_metric",
                    unit_column="unit",
                    unit_conversions={"g": 1, "mg": 0.001},
                    target_unit="g",
                    sentinel_values=[],
                )
            ],
        )

    def write(self):
        with (self.inp / "series.csv").open("w", encoding="utf-8", newline="") as f:
            csv.writer(f).writerows(self.rows)

    def run_case(self):
        self.write()
        self.out.mkdir(exist_ok=True)
        events = []
        q = engine._execute_table_cleaning(self.inp, self.out, self.rule, events)
        return read(self.out / "series_cleaned.csv"), q, events

    def test_incomplete_composite_keys_and_real_codes(self):
        rows, q, events = self.run_case()
        self.assertEqual(q["dedup_removed"], 0)
        self.assertEqual([r["id"] for r in rows], ["", "", "NA", "000", "0", "C"])
        self.assertEqual(rows[2]["mass"], "9.999")
        self.assertEqual(len([e for e in events if e["action"] == "retained_incomplete_key"]), 2)

    def test_paired_label_mismatch_and_extreme_number(self):
        rows, q, events = self.run_case()
        self.assertEqual((rows[3]["mass"], rows[3]["unit"]), ("0.005", "g"))
        self.assertTrue(
            any(
                e["column"] == "unit"
                and e["row_index"] == 4
                and e["raw_value"] == "mg"
                and e["cleaned_value"] == "g"
                for e in events
            )
        )
        self.assertEqual(rows[4]["mass"], "5 mg")
        self.assertIn("UNIT_CONFLICT", rows[4]["mass_qc_flag"])
        self.assertEqual(rows[-1]["mass"], "1e-400")
        self.assertEqual(q["post_clean_column_stats"][2]["true_zero_count"], 0)

    def test_affine_conversion_and_numeric_sentinel(self):
        self.rows = [
            self.rows[0],
            ["A", "01", "0", "°C"],
            ["B", "02", "-999.00", "°C"],
            ["C", "03", "1.235", "°C"],
        ]
        self.rule["column_rules"][0].update(
            target_unit="K",
            unit_conversions={"°C": {"factor": 1, "offset": 273.15}},
            sentinel_values=[-999],
        )
        rows, _, _ = self.run_case()
        self.assertEqual([r["mass"] for r in rows], ["273.15", "", "274.385"])
        self.assertEqual(rows[1]["mass_status"], "invalid_sentinel")

    def test_record_boundaries_and_column_collisions(self):
        with self.assertRaisesRegex(ValueError, "Line 2"):
            engine._parse_csv_table("a,b\n1,2,3\n", ".csv")
        self.assertEqual(engine._parse_csv_table('a,b\n"1;2;3;4",x\n', ".csv")[1][0]["a"], "1;2;3;4")
        self.rule.update(column_rename_map={"mass": "id"})
        with self.assertRaisesRegex(ValueError, "Duplicate destination"):
            self.run_case()

    def test_swapped_column_rules_apply_only_to_the_source(self):
        self.rows = [["batch", "id", "mass", "unit"], ["S", "004", "3000", "mg"]]
        self.rule.update(column_rename_map={"mass": "id", "id": "mass"})
        rows, _, _ = self.run_case()
        self.assertEqual([rows[0][k] for k in ("mass", "id", "unit")], ["004", "3", "g"])
        self.rule.update(column_rename_map={"mass": "adjusted"})
        self.rule["column_rules"][0]["column"] = "adjusted"
        rows, _, _ = self.run_case()
        self.assertEqual(rows[0]["adjusted"], "3")

    def test_censoring_status_is_part_of_the_record(self):
        self.rows = [
            ["batch", "id", "mass", "unit"],
            ["S", "x", "ND", "g"],
            ["S", "x", "<LOD", "g"],
            ["S", "x", "0", "g"],
        ]
        rows, summary, _ = self.run_case()
        self.assertEqual(len(rows), 3)
        self.assertEqual(summary["key_conflicts"], 1)
        self.assertEqual([x["mass_status"] for x in rows], ["not_detected", "below_LOD", ""])

    def test_rebuild_and_independent_checks(self):
        self.rows = self.rows[:5]
        self.write()
        case = self.inp / "case.json"
        case.write_text('{"case_id":"LOCAL"}', encoding="utf8")
        cmd = [sys.executable, "-B", str(ROOT / "scripts/clean_engine.py")]
        dirs = [
            "--input",
            str(self.inp),
            "--work",
            str(self.work),
            "--case",
            str(case),
            "--output",
            str(self.out),
        ]
        subprocess.run(cmd + ["init"] + dirs, check=True, capture_output=True)
        spec = self.work / "spec.json"
        spec.write_text(json.dumps({"table_rules": [self.rule]}), encoding="utf8")
        subprocess.run(
            cmd
            + [
                "build",
                "--index",
                str(self.work / "material-index.json"),
                "--spec",
                str(spec),
                "--strict",
            ]
            + dirs,
            check=True,
            capture_output=True,
        )
        fresh = self.root / "again"
        verify = [
            sys.executable,
            "-B",
            str(self.out / "verify_delivery.py"),
            "--input-dir",
            str(self.inp),
        ]
        self.assertEqual(subprocess.run(verify, capture_output=True).returncode, 0)
        recheck = subprocess.run(
            [
                sys.executable,
                "-B",
                str(self.out / "reproduce_clean.py"),
                "--input-dir",
                str(self.inp),
                "--rebuild-dir",
                str(fresh),
            ],
            capture_output=True,
        )
        self.assertEqual(recheck.returncode, 0, recheck.stdout + recheck.stderr)
        self.assertEqual(
            (self.out / "cleaning-audit-log.csv").read_bytes(),
            (fresh / "cleaning-audit-log.csv").read_bytes(),
        )
        (self.out / "cleaning-audit-log.csv").write_text("edited", encoding="utf8")
        self.assertNotEqual(subprocess.run(verify, capture_output=True).returncode, 0)
