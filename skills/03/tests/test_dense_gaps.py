"""Captions must say where to find gaps when per-cell labels are suppressed."""
import sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import viz_engine as viz

class DenseGaps(unittest.TestCase):
    def chart(self,n):
        cfg=dict(chart_type="bar_with_error",chart_id="S",basename="sites",
                 x_col="site",group_col="series",y_col="signal",x_label="Site",
                 y_label="Signal (V)",title="Measurements",group_inference=False)
        rows=[dict(site=str(i),series=g,signal=None if (i+ord(g))%3==0 else i%3-1)
              for i in range(1,n+1) for g in "WXYZ"]
        with tempfile.TemporaryDirectory() as tmp:
            data=viz._render_chart(cfg,rows,Path(tmp))
        self.assertTrue(data['exported'],data)
        return cfg,data
    def test_44_combinations(self):
        cfg,data=self.chart(11)
        self.assertEqual(len(data["empty_cells"]),14)
        self.assertEqual(data["plotted_points"],30)
        english=viz._chart_evidence(cfg,data)
        self.assertNotIn("NA denotes",english)
        self.assertIn("14",english)
        for caption in (english,viz._zh_evidence(cfg,data),viz._alt_chart(cfg,data)):
            self.assertIn("figure_data_summary.csv",caption)
            self.assertIn("empty_cell",caption)
        self.assertEqual(sum(r["detail_kind"]=="empty_cell" for r in viz._data_rows(cfg,data)),14)
    def test_36_combinations_keep_individual_labels(self):
        cfg,data=self.chart(9)
        self.assertEqual(len(data["empty_cells"]),12)
        self.assertIn("NA",viz._chart_evidence(cfg,data))
        self.assertNotIn("figure_data_summary.csv",viz._chart_evidence(cfg,data))
    def test_full_grid_stays_simple(self):
        self.assertEqual(viz._chart_evidence({"chart_type":"bar_with_error"},{"exported":["full.svg"],"plot_data":[{"x":"A","group":"X","n":1,"estimate":0}]}),"Bars show group means.")

