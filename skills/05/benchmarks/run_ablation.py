#!/usr/bin/env python3
from __future__ import annotations
import sys
sys.dont_write_bytecode = True
import json, pathlib, subprocess, tempfile

SKILL_DIR = pathlib.Path(__file__).resolve().parent.parent
ENGINE = SKILL_DIR / "scripts" / "series_style_engine.py"
DEMO_DIR = SKILL_DIR / "examples" / "minimal-demo"

def _base():
    return {
        "case_id": "DEMO_G01",
        "style_tokens": {"font_family": "DejaVu Sans", "primary_color": "#0072B2"},
        "color_remapping": {"#ff0000": "#0072B2"},
        "term_replacements": {"OldTerm": "CanonicalTerm"},
        "assets_map": {"tube": "sample_tube.svg"},
        "target_svgs": ["series_a.svg", "series_b.svg"],
        "delivered_figures": [],
        "preserved_scientific_items": ["N=48", "p=0.01"],
    }

def _run(inp, work, out, spec):
    sp = work / "spec.json"
    sp.write_text(json.dumps(spec, indent=2), encoding="utf-8")
    return subprocess.run([sys.executable, str(ENGINE), "build", "--spec", str(sp), "--case", str(inp / "sample-case.json"), "--input", str(inp), "--work", str(work), "--output", str(out), "--strict"], capture_output=True, text=True).returncode

def main():
    with tempfile.TemporaryDirectory() as td:
        root = pathlib.Path(td)
        inp, work, out = root / "in", root / "work", root / "out"
        inp.mkdir()
        for f in DEMO_DIR.iterdir():
            if f.is_file():
                (inp / f.name).write_bytes(f.read_bytes())
        (inp / "series_a.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg" width="200" height="100"><rect width="200" height="100" fill="#ff0000"/><text x="10" y="50" font-family="Times">OldTerm N=48</text></svg>\n', encoding="utf-8")
        (inp / "series_b.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg" width="200" height="100"><rect width="200" height="100" fill="#ff0000"/><text x="10" y="50" font-family="Comic">OldTerm p=0.01</text></svg>\n', encoding="utf-8")
        assert subprocess.run([sys.executable, str(ENGINE), "init", "--case", str(inp / "sample-case.json"), "--input", str(inp), "--work", str(work), "--output", str(out)], capture_output=True).returncode == 0
        assert _run(inp, work, out / "clean", _base()) == 0
        probes = []
        s1 = _base(); s1["style_tokens"] = {}
        probes.append(("P1_missing_style_tokens", _run(inp, work, out / "p1", s1) != 0))
        s2 = _base(); s2["target_svgs"] = ["nonexistent.svg"]
        probes.append(("P2_missing_target_svg", _run(inp, work, out / "p2", s2) != 0))
        s3 = _base(); s3["delivered_figures"] = ["ghost_figure.png"]
        probes.append(("P3_missing_declared_output", _run(inp, work, out / "p3", s3) != 0))
        s4 = _base(); s4["preserved_scientific_items"] = ["N=999_NOT_THERE"]
        probes.append(("P4_lost_scientific_item", _run(inp, work, out / "p4", s4) != 0))
        s5 = _base(); s5["target_svgs"] = []; s5["delivered_figures"] = []
        probes.append(("P5_empty_deliverables", _run(inp, work, out / "p5", s5) != 0))
        s6 = _base(); s6["term_replacements"] = {"OldTerm": "<broken"}
        assert _run(inp, work, out/"escaped",s6)==0
        assert "&lt;broken" in (out/"escaped"/"series_a.svg").read_text(encoding="utf8")
        (inp/"series_a.svg").write_text("<svg><broken></svg>",encoding="utf8")
        probes.append(("P6_invalid_svg_xml_blocked", _run(inp, work, out / "p6", s6) != 0))
        passed = sum(1 for _, ok in probes if ok)
        for n, ok in probes:
            print(f"  [{'PASS' if ok else 'FAIL'}] {n}")
        print(f"ABLATION SUMMARY: {passed}/{len(probes)}")
        return 0 if passed == len(probes) else 1

if __name__ == "__main__":
    sys.exit(main())
