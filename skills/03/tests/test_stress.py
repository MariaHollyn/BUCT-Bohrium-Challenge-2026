import unittest, sys, csv, json, tempfile, math, subprocess
from pathlib import Path
sys.dont_write_bytecode=True
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import viz_engine as m

class Stress(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.p=Path(tmp.name)

    def chart(self,kind,data,**kwargs):
        return m._render_chart(dict(chart_type=kind,basename='trial',**kwargs),data,self.p)

    def test_unusable_series(self):
        r=self.chart('line',[dict(t=0,y=1)],x_col='t',y_col='y',group_col='site')
        self.assertFalse(r['exported'])

    def test_singleton(self):
        r=self.chart('bar_with_error',[dict(g='n',v=3),dict(g='s',v=-1),dict(g='s',v=3)],x_col='g',y_col='v',error_bar_definition='sd')
        self.assertIn('n=1',r['error'])

    def test_time_replicates(self):
        rows=[dict(t=t,y=y) for t,y in [(0,1),(0,3),(1,4),(1,6),(2,None)]]
        self.assertFalse(self.chart('line',rows,x_col='t',y_col='y')['exported'])
        r=self.chart('line',rows,x_col='t',y_col='y',replicates='mean')
        self.assertEqual(r['plotted_points'],2)
        self.assertEqual([v['y'] for v in r['plot_data']],[2,5,None])

    def test_pairwise_n(self):
        rows=[dict(id=i,y=i*2,x=i if i!=4 else None) for i in range(5)]
        r=self.chart('heatmap_corr',rows,columns=['x','y'])
        self.assertEqual(r['pair_counts'],[[4,4],[4,5]])
        text=(self.p/'trial.svg').read_text()
        self.assertIn('n=4',text)
        self.assertNotIn('>id<',text)

    def test_t_interval(self):
        r=self.chart('bar_with_error',[dict(g='n',y=a) for a in [1,2,3]],x_col='g',y_col='y',error_bar_definition='ci95')
        self.assertAlmostEqual(r['plot_data'][0]['error'],2.4841377117,7)
