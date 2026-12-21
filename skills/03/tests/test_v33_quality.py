import unittest, sys, tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import viz_engine as v


class ScientificReadout(unittest.TestCase):
    def test_points_keep_error_bar_clear(self):
        for w in (0.8, 0.2, 0.1):
            pos = v._raw_x(3, w, 121)
            self.assertEqual(len(pos), 121)
            self.assertTrue(all(w * 0.11 < abs(x - 3) < w * 0.42 for x in pos))
            self.assertEqual(sum(x > 3 for x in pos), 60)

    def test_chinese_pair_summary(self):
        source = [
            dict(seq=i, t=g, y=i if g == "起点" else i * 1.5) for i in range(5) for g in ("起点", "终点")
        ]
        chart = dict(
            chart_type="paired",
            x_col="t",
            y_col="y",
            title="差异",
            pair_id="seq",
            group_order=["起点", "终点"],
        )
        with tempfile.TemporaryDirectory() as d:
            r = v._render_chart(chart, source, Path(d))
            if "CJK font" in r.get("error", ""):
                self.skipTest("No CJK font")
            self.assertIn("5 对", r["paired_note"])
            self.assertIn("终点减起点", v._alt_chart(chart, r))

    def test_descriptive_only(self):
        rows = [dict(x=g, y=i + j) for g, j in (("A", 0), ("B", 70)) for i in range(6)]
        with tempfile.TemporaryDirectory() as d:
            ch = dict(
                chart_type="bar_with_error",
                x_col="x",
                y_col="y",
                error_bar_definition="se",
                show_points=True,
            )
            r = v._render_chart(ch, rows, Path(d))
            self.assertTrue(r["group_stats"]["annotated_pairs"])
            r = v._render_chart(dict(ch, group_inference=False), rows, Path(d))
            self.assertTrue(r["exported"])
            self.assertNotIn("group_stats", r)

    def test_scaled_correlation(self):
        self.assertAlmostEqual(v._stable_r([1e-160, 2e-160, 3e-160], [8e-160, 6e-160, 4e-160]), -1)
        self.assertIsNone(v._stable_r([1, 1, 1], [1, 2, 3]))


class FigureSeriesCoverage(unittest.TestCase):
    def test_all_panels_in_contact_sheet_and_accessibility_views(self):
        import tempfile
        import viz_engine as engine
        from pathlib import Path

        try:
            from PIL import Image
        except ImportError:
            self.skipTest("Pillow is needed to check rendered sheets")
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)
            names = []
            for i in range(7):
                name = f"plot-{i}.png"
                names.append(name)
                Image.new("RGB", (160, 75), (17 + i, 40, 50)).save(out / name)
            audit = engine._build_accessibility_audit(out, out, names)
            self.assertEqual([r["figure"] for r in audit["preview_index"]], names)
            self.assertEqual(len(audit["preview_sheets"]), 2)
            self.assertEqual(audit["correlation_scale"]["stops"], list(engine.CORR_COLORS))
            for sheet in audit["preview_sheets"]:
                self.assertTrue((out / sheet).is_file())
            name = engine._compose_multipanel_figure(out, names)
            with Image.open(out / name) as sheet:
                colors = sheet.getcolors(maxcolors=65536)
                used = {color for count, color in colors if count > 200}
                for i in range(7):
                    self.assertIn((17 + i, 40, 50), used)


if __name__ == "__main__":
    unittest.main()
