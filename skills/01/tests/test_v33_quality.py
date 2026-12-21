import unittest, tempfile, sys, csv
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import clean_engine as e


class Reconciliation(unittest.TestCase):
    def clean(self, rows, policy=None):
        with tempfile.TemporaryDirectory() as folder:
            p = Path(folder)
            with (p / "sample.csv").open("w", newline="", encoding="utf8") as f:
                csv.writer(f).writerows([["id", "y"], *rows])
            events = []
            r = e._execute_table_cleaning(
                p,
                p,
                dict(
                    table_rel="sample.csv",
                    primary_key_columns=["id"],
                    column_rules=[dict(column="y", role="numeric_metric")],
                    dedup_policy=dict(enabled=True, **(policy or {})),
                ),
                events,
            )
            with (p / "sample_cleaned.csv").open(encoding="utf8", newline="") as f:
                out = list(csv.DictReader(f))
            return r, out, events

    def test_distinct_keys_and_conflicting_values(self):
        rows = [["A-1", 1], ["a1", 6], ["a1", 7]]
        r, out, events = self.clean(rows)
        self.assertEqual(len(out), 3)
        self.assertEqual(r["key_conflicts"], 1)
        self.assertEqual(sum(a["action"] == "retained_conflict" for a in events), 2)
        r, out, _ = self.clean(rows, dict(normalize_key=True, keep="last"))
        self.assertEqual([v["y"] for v in out], ["7"])

    def test_source_order_and_record_map(self):
        r, out, _ = self.clean([["A", 1], ["B", 2], ["A", 5]], dict(keep="last"))
        self.assertEqual([x["id"] for x in out], ["B", "A"])
        self.assertEqual(
            [(t["clean_record"], t["canonical_record"]) for t in r["record_map"]],
            [(2, 3), (1, 2), (2, 3)],
        )

    def test_month_names_and_preservation(self):
        for text, expected in (
            ("2024年2月29日", "2024-02-29"),
            ("1 Sept 2024", "2024-09-01"),
            ("1 Marching 2021", "1 Marching 2021"),
            ("03/04/2025", "03/04/2025"),
            ("02/02/2025", "2025-02-02"),
        ):
            self.assertEqual(e._normalize_iso_date(text)[0], expected)
        self.assertEqual(e._normalize_iso_date("2025年2月29日")[1], "invalid_calendar_date")

    def test_undeclared_numeric_codes(self):
        r, out, _ = self.clean([["001", 9999], ["002", "-999"], ["003", "1,20"]])
        self.assertEqual([x["y"] for x in out], ["9999", "-999", "1,20"])
        self.assertIn("CHECK_SENTINEL", out[0]["y_qc_flag"])
        self.assertEqual(r["post_clean_column_stats"][0]["valid_numeric_count"], 0)
        self.assertEqual(r["post_clean_column_stats"][1]["valid_numeric_count"], 2)

    def test_target_unit_identity(self):
        with self.assertRaises(ValueError):
            e._check_rule(
                dict(column_rules=[dict(column="y", target_unit="g", unit_conversions={"g": 0.001})]),
                ["y"],
            )


if __name__ == "__main__":
    unittest.main()
