#!/usr/bin/env python3
from __future__ import annotations
import sys
sys.dont_write_bytecode = True
import json, pathlib, subprocess, tempfile, unittest

SKILL_DIR = pathlib.Path(__file__).resolve().parent.parent
ENGINE = SKILL_DIR / "scripts" / "series_style_engine.py"
DEMO_DIR = SKILL_DIR / "examples" / "minimal-demo"

class TestSeriesStyleUnifier(unittest.TestCase):
    def test_e2e_svg_unification(self):
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            inp, work, out = root / "in", root / "work", root / "out"
            inp.mkdir()
            for f in DEMO_DIR.iterdir():
                if f.is_file():
                    (inp / f.name).write_bytes(f.read_bytes())
            (inp / "series_a.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg" width="200" height="100"><rect width="200" height="100" fill="#ff0000"/><text x="10" y="50" font-family="Times">OldTerm N=48</text></svg>\n', encoding="utf-8")
            (inp / "series_b.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg" width="200" height="100"><rect width="200" height="100" fill="#ff0000"/><text x="10" y="50" font-family="Comic">OldTerm p=0.01</text></svg>\n', encoding="utf-8")
            r1 = subprocess.run([sys.executable, str(ENGINE), "init", "--case", str(inp / "sample-case.json"), "--input", str(inp), "--work", str(work), "--output", str(out)], capture_output=True, text=True)
            self.assertEqual(r1.returncode, 0, r1.stdout + r1.stderr)
            spec = {
                "case_id": "DEMO_G01",
                "style_tokens": {"font_family": "DejaVu Sans", "primary_color": "#0072B2"},
                "color_remapping": {"#ff0000": "#0072B2"},
                "term_replacements": {"OldTerm": "CanonicalTerm"},
                "assets_map": {"tube": "sample_tube.svg"},
                "target_svgs": ["series_a.svg", "series_b.svg"],
                "delivered_figures": [],
                "preserved_scientific_items": ["N=48", "p=0.01"],
            }
            sp = work / "spec.json"; sp.write_text(json.dumps(spec, indent=2), encoding="utf-8")
            r2 = subprocess.run([sys.executable, str(ENGINE), "build", "--spec", str(sp), "--case", str(inp / "sample-case.json"), "--input", str(inp), "--work", str(work), "--output", str(out), "--strict"], capture_output=True, text=True)
            self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
            a_txt = (out / "series_a.svg").read_text(encoding="utf-8")
            self.assertIn("DejaVu Sans", a_txt)
            self.assertIn("#0072B2", a_txt)
            self.assertIn("CanonicalTerm", a_txt)
            rv = subprocess.run([sys.executable, str(out / "verify_series_style.py"), str(out)], capture_output=True, text=True)
            self.assertEqual(rv.returncode, 0, rv.stdout + rv.stderr)

if __name__ == "__main__":
    unittest.main()
