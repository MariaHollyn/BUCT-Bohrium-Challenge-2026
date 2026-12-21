import sys, unittest, tempfile, sqlite3, math
from pathlib import Path
sys.dont_write_bytecode=True
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
import series_style_engine as e

class Integrity(unittest.TestCase):
    def test_axis_units(self):
        src="<svg><text>Power (mW)</text><text>Flow (mL/min)</text></svg>"
        for other in [src.replace("mW","MW"),src.replace("min","s")]:
            with self.assertRaises(ValueError):e.panel_check(src,other,[])
        e.panel_check(src,src.replace("Power","Output"),[])

    def test_scientific_symbols(self):
        for x,y in [("p &lt; 0.05","p &gt; 0.05"),("Ca²⁺","Ca²⁻"),("ATP → ADP","ATP ← ADP")]:
            r="<svg><text>{}</text></svg>"
            with self.assertRaises(ValueError):e.panel_check(r.format(x),r.format(y),[])

    def test_across_labels(self):
        src="<svg><text>Group</text><text>A</text></svg>"
        with self.assertRaises(ValueError):e.panel_check(src,src,["Group A"])
        t="<svg><text>Group <tspan>A</tspan></text></svg>"
        e.panel_check(t,t,["Group A"])
