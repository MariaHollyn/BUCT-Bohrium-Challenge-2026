import sys, unittest, tempfile
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import viz_engine as m


class ScientificEncodings(unittest.TestCase):
    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.out = Path(td.name)

    def render(self, kind, rows, **opts):
        return m._render_chart(dict(chart_type=kind, basename="test", **opts), rows, self.out)

    def test_real_elapsed_dates_and_interior_gap(self):
        rows = [
            dict(t="2025-02-" + d, v=v, g=g)
            for g, d, v in [
                ("A", "01", 1),
                ("A", "02", 2),
                ("A", "12", 3),
                ("B", "01", 4),
                ("B", "12", 5),
            ]
        ]
        r = self.render(
            "line", rows, x_col="t", y_col="v", group_col="g", shared_x=True, group_order=["B", "A"]
        )
        self.assertEqual(r["plotted_points"], 5, r)
        self.assertEqual(r["gaps"], 1)
        b = r["plot_data"][:3]
        self.assertTrue(b[1]["absent"])
        self.assertIsNone(b[1]["y"])
        a, b, c = [p["x_position"] for p in b]
        self.assertEqual((b - a, c - b), (1, 10))

    def test_log_scale_and_mixed_coordinates(self):
        rows = [dict(x=0, y=2), dict(x=1, y=3)]
        self.assertIn(
            "positive", self.render("scatter", rows, x_col="x", y_col="y", log_x=True)["error"]
        )
        self.assertIn(
            "Mixed", self.render("line", [dict(x="late", y=3), *rows], x_col="x", y_col="y")["error"]
        )
        r = self.render("line", rows, x_col="x", y_col="y", log_y=True)
        self.assertEqual(r["y_scale"], "log")

    def test_median_ribbon_and_explicit_missing(self):
        rows = [dict(x=1, y=i) for i in [1, 2, 90, -99]]
        kw = dict(x_col="x", y_col="y", replicates="median", missing_tokens_by_column={"y": [-99]})
        self.assertFalse(self.render("line", rows, error_bar_definition="ci95", **kw)["exported"])
        r = self.render("line", rows, error_bar_definition="iqr", **kw)
        d = r["plot_data"][0]
        self.assertEqual(
            (d["n"], d["missing"], d["y"], d["ribbon_lo"], d["ribbon_hi"]), (3, 1, 2, 1.5, 46)
        )

    def test_matched_not_row_order(self):
        rows = [
            dict(id=i, x=g, y=y)
            for i, g, y in [(1, "post", 5), (2, "pre", 5), (3, "pre", 2), (2, "post", 7), (1, "pre", 1)]
        ]
        opts = dict(x_col="x", y_col="y", pair_id="id", group_order=["pre", "post"])
        r = self.render("paired", rows, **opts)
        self.assertEqual(r["plotted_points"], 4, r)
        self.assertEqual(
            (r["paired_summary"]["mean_change"], r["paired_summary"]["incomplete_pairs"]), (3, 1)
        )
        self.assertEqual([q["change"] for q in r["plot_data"]], [4, 2])
        self.assertIn("Duplicate", self.render("paired", rows + [rows[1]], **opts)["error"])

    def test_true_grouped_violin_and_color_order(self):
        data = [dict(x=t, y=y, g=g) for t in ["a", "b"] for y in [1, 2, 4, 5] for g in ["G2", "G1"]]
        r = self.render(
            "violin",
            data,
            x_col="x",
            group_col="g",
            y_col="y",
            group_order=["G2", "G1"],
            show_points=True,
        )
        self.assertEqual([d["group"] for d in r["plot_data"]], ["G2", "G2", "G1", "G1"])
        self.assertIn("PolyCollection", (self.out / "test.svg").read_text(encoding="utf8"))

    def test_histogram_reconciles_bins(self):
        r = self.render("histogram", [dict(y=v) for v in [2, 2, 3, 4, 8, None]], x_col="y")
        q = r["plot_data"][0]
        self.assertEqual(sum(q["counts"]), 5)
        self.assertEqual([q["bin_edges"][0], q["bin_edges"][-1]], [2, 8])

    def test_constant_mean_contrast_has_no_fake_zero(self):
        q = m._compute_group_omnibus_and_posthoc(
            ["A", "B", "C"], dict(A=[1] * 5, B=[2] * 4, C=[2, 3, 4])
        )
        self.assertFalse(any(row["pair"] == "A vs B" for row in q["pairwise_holm"]))
        self.assertFalse(
            m._compute_group_omnibus_and_posthoc(["A", "B", "C"], dict(A=[1] * 5, B=[2] * 4, C=[3]))
        )

    def test_every_fit_appears_in_caption(self):
        r = self.render(
            "scatter",
            [dict(x=x, y=4 + x * x, g=g) for x in [1, 2, 3, 4, 6] for g in ["control", "test"]],
            x_col="x",
            y_col="y",
            group_col="g",
            show_trendline=True,
        )
        text = m._chart_evidence(dict(chart_type="scatter"), r)
        self.assertIn("test (n=5)", text)
        self.assertIn("control (n=5)", text)


if __name__ == "__main__":
    unittest.main()
