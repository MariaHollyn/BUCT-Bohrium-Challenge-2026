import sys, unittest, tempfile, sqlite3, math
from pathlib import Path
sys.dont_write_bytecode=True
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import ppt_engine as e

class Integrity(unittest.TestCase):
    def test_table_source_columns_and_rows(self):
        try:
            from pptx import Presentation
        except ImportError as exc:
            self.fail(f"Install python-pptx to run the table regression test: {exc}")
        import native_deck as nd
        deck = Presentation()
        slide = deck.slides.add_slide(deck.slide_layouts[6])
        area = (0, 0, 4000000, 2000000)
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            src = root / "data.tsv"
            cfg = dict(source_rel=src.name, columns=["mass", "group"])
            for raw in ("group\tmass\tmass\nA\t0\t9\n", "group\tweight\nA\t1\n",
                        "group\tmass\nA\n", "group\tmass\nA\t1\t2\n"):
                src.write_text(raw, encoding="utf-8")
                with self.subTest(raw=raw), self.assertRaises(ValueError):
                    nd.add_table(slide, area, root, cfg)
            self.assertEqual(len(slide.shapes), 0)
            src.write_text("group\tmass\nA\t0\nB\t\n", encoding="utf-8-sig")
            table = nd.add_table(slide, area, root, cfg).table
            self.assertEqual([[c.text for c in row.cells] for row in table.rows],
                             [["mass", "group"], ["0", "A"], ["", "B"]])

    def test_power_prefix(self):
        import evidence as ev
        self.assertEqual(ev.quantities("5 mW and 5 MW"),[("5","mW"),("5","MW")])
        anchor=dict(source_rel="a",locator="L1",quote="Power 5 mW")
        with self.assertRaises(ValueError):ev.check_slide(dict(title="Power 5 MW",source_anchors=[anchor]),{"a":"Power 5 mW"},Path("."))

    def test_inequalities(self):
        import evidence as ev
        anchor=dict(source_rel="a",locator="L1",quote="p < 0.05")
        for line in ["p > 0.05","p ≤ 0.05"]:
            with self.assertRaises(ValueError):ev.check_slide(dict(title=line,source_anchors=[anchor]),{"a":"p < 0.05"},Path("."))
        ev.check_slide(dict(title="p < 0.05",source_anchors=[anchor]),{"a":"p < 0.05"},Path("."))

    def test_no_chart_underflow(self):
        import evidence as ev
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)
            (p/"v.csv").write_bytes(b"group,v\nA,1e-400\n")
            with self.assertRaises(ValueError):ev.chart_rows(p,dict(source_rel="v.csv",category="group",series=["v"]))
