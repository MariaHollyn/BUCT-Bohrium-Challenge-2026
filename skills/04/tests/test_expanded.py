import unittest, sys, tempfile, csv, json, subprocess, math
from pathlib import Path
from unittest.mock import patch
sys.dont_write_bytecode=True
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import pipeline_engine as m


class Integration(unittest.TestCase):
    def test_order_and_scale(self):
        for scale in [1.,1e-11]:
            a,b=[scale*i for i in (1,2,3)],[scale*i for i in (4,5,6)]
            x=m._welch_t_and_mwu(a,b)
            self.assertEqual(x["rank_biserial"],-1)
            self.assertEqual(m._welch_t_and_mwu(b,a)["rank_biserial"],1)
            self.assertAlmostEqual(x["p_mwu"],.1,13)
            self.assertTrue(math.isclose(x["mean_a"],scale*2,rel_tol=1e-10))
            self.assertLess(x["ci95_mean_difference"][1],0)
            self.assertAlmostEqual(x["p_welch"],.0213116411287567,12)

    def test_sparse_fisher(self):
        r=m._chi_square_test([dict(a=x,b=y) for x,y,n in [(0,1,4),(1,0,5),(1,1,1)] for _ in range(n)],"a","b")
        self.assertEqual(r["recommended_test"],"fisher_exact")
        self.assertAlmostEqual(r["p_primary"],1/21,12)
        self.assertNotEqual(r["p_primary"],r["p_chi2"])

    def test_permutation_ties_constant(self):
        self.assertEqual(m._welch_t_and_mwu([1,1],[2,2])["p_primary"],1/3)
        self.assertIn("error",m._welch_t_and_mwu([1,1],[1,1]))
        self.assertIn("error",m._anova_and_kw({"A":[2,3],"B":[4,6],"C":[9]}))
        self.assertIsNone(m._describe_nums([2])["sd"])

    def test_unavailable_scipy(self):
        with patch.object(m,"try_import_optional",return_value=None):
            r=m._anova_and_kw(dict(a=[2,3,4,5,6],b=[3,4,5,6,7],c=[5,6,7,8,9]))
            self.assertAlmostEqual(r["p_anova"],0.0316763520240784,12)
            self.assertAlmostEqual(r["p_kruskal"],0.0520497360220988,12)
            self.assertAlmostEqual(m._pearson([1,2,3,4],[1,3,2,4])[1],.2,12)

    def test_model_scaling_and_exact_line(self):
        res,_=m._fit_ols([[1e10+j] for j in range(6)],[1,3,6,8,9,11],["x"])
        self.assertAlmostEqual(res["coefficients"]["x"],2,10)
        res,_=m._fit_ols([[j] for j in range(6)],list(range(6)),["x"])
        self.assertIsNone(res["coef_table"]["x"]["p"])
        with self.assertRaises(ValueError):
            m._fit_ols([[j,j*2] for j in range(6)],[1,3,6,8,9,11],["x","z"])

    def test_multiline(self):
        with tempfile.TemporaryDirectory() as d:
            f=Path(d)/"data.csv"
            f.write_bytes(b'id,note\nx,"a\nb"\n')
            self.assertEqual(m._load_table_file(f)[1][0]["note"],"a\nb")
            f.write_bytes(b'id,note,note\nx,4,5\n')
            with self.assertRaises(ValueError):m._load_table_file(f)

    def test_precision_and_flags_in_report(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)
            (p/"v.csv").write_text("bad,x,y\nFalse,1,1\nTrue,7,1\n0,2,2\n0,3,3\nno,4,4\n",encoding="utf8")
            spec=dict(primary_source=dict(file="v.csv"),cleaning_steps=[
                dict(op="drop_flagged_outliers",flag_col="bad"),dict(op="derive_column",column="micro",expr="x / 10000000000")],
                analyses=[dict(id="A",type="describe",columns=["micro"]),dict(id="C",type="correlation",x_col="x",y_col="y",primary_test="spearman")])
            (p/"s.json").write_text(json.dumps(spec),encoding="utf8")
            (p/"note.md").write_text("Signal {{A.micro.mean:.6f}}",encoding="utf8")
            out=p/"out"
            proc=subprocess.run([sys.executable,"-B",m.__file__,"run","--input",str(p),"--work",str(p/"work"),"--output",str(out),"--spec",str(p/"s.json"),"--report-template",str(p/"note.md")],capture_output=True)
            self.assertEqual(proc.returncode,0,proc.stderr)
            val=json.loads((out/"metrics-registry.json").read_text(encoding="utf8"))
            self.assertEqual(val["n_rows_clean"],4)
            self.assertAlmostEqual(val["A.micro.mean"],2.5e-10,20)
            self.assertAlmostEqual(val["C.p_primary"],1/12,12)
            self.assertIn("Signal 2.5e-10",(out/"analysis-report.md").read_text(encoding="utf8"))


    def test_tiny_plot_coordinates(self):
        import xml.etree.ElementTree as ET
        with tempfile.TemporaryDirectory() as directory:
            f=Path(directory)/"tiny.svg"
            m._render_scatter_svg("Micro","X","Y",[1,2,3],[1e-12,2e-12,3e-12],f)
            points=[float(node.get("cy")) for node in ET.parse(f).iter() if node.tag.endswith("circle")]
            self.assertEqual(len(points),3)
            self.assertGreater(max(points)-min(points),180)
