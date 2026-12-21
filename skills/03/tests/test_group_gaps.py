"""Empty combinations must not look like measured zeroes."""
from pathlib import Path
import sys,tempfile,unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import viz_engine as viz

class GroupGaps(unittest.TestCase):
    def build(self,points,**options):
        self.td=tempfile.TemporaryDirectory();self.addCleanup(self.td.cleanup)
        self.folder=Path(self.td.name)
        self.chart=dict(chart_id="q",chart_type="bar_with_error",basename="paired-groups",title="Readings",
            x_col="Site",group_col="Day",y_col="Signal",x_label="Site",y_label="Signal (V)",**options)
        return viz._render_chart(self.chart,[dict(Site=x,Day=g,Signal=y)for x,g,y in points],self.folder)
    def test_absent_invalid_and_zero_are_distinct(self):
        v=self.build([("A","am",0),("B","am",4),("A","pm",2),("B","pm","-9"),("C","pm",6)],
                     missing_tokens_by_column={"Signal":[-9]})
        self.assertTrue(v["exported"],v)
        self.assertEqual(v["plotted_points"],4)
        self.assertEqual([(d["x"],d["group"],d["reason"]) for d in v["empty_cells"]],
                         [("C","am","unobserved"),("B","pm","no_valid_value")])
        self.assertEqual([d["x"] for d in v["plot_data"] if d["estimate"]==0],["A"])
        self.assertEqual(sum(t['detail_kind']=='empty_cell' for t in viz._data_rows(self.chart,v)),2)
        self.assertIn("B / pm",viz._alt_chart(self.chart,v))
        self.assertIn("NA",viz._chart_evidence(self.chart,v))
    def test_missing_entire_category_kept(self):
        v=self.build([("A","am",2),("B","am","NA"),("A","pm",7),("B","pm",None)],x_order=["B","A"])
        self.assertTrue(v["exported"],v)
        self.assertEqual(len(v["empty_cells"]),2)
        self.assertTrue(all(x["source_rows"]==1 and x["x"]=="B" for x in v["empty_cells"]))
        self.assertIn('NA',viz._zh_evidence(self.chart,v))
    def test_no_annotations_in_complete_grid(self):
        v=self.build([(k,t,i) for i,k in enumerate('AB') for t in ['am','pm']])
        self.assertEqual(v.get("empty_cells",[]),[])
        self.assertEqual(len(v["plot_data"]),4)
        self.assertNotIn('NA',viz._chart_evidence(self.chart,v))
    def test_single_observation_not_an_interval(self):
        v=self.build([('A','am',1),('B','am',2)],error_bar_definition='ci95')
        self.assertFalse(v['exported'])
        self.assertIn('n=1',v['error'])
    def test_order_can_omit_only_empty_levels(self):
        cases=[("A","am",2),("B","am","NA"),("A","pm",3),("A","night",None)]
        v=self.build(cases,x_order=["A"],group_order=["pm","am"])
        self.assertTrue(v["exported"],v)
        self.assertEqual(v["plotted_points"],2)
        self.assertFalse(self.build(cases,group_order=["am"])["exported"])

    def test_no_measurements(self):
        self.assertFalse(self.build([("A","am",None),("B","pm","NA")])["exported"])
