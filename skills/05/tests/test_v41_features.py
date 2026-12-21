#!/usr/bin/env python3
"""Comprehensive v4.1.1 tests for figure-series-style-unifier:
CSS <style> strip/inline (vars, rgba, hsl, scoped selectors), corner-radius & palette lock,
same-dir asset vs series disambiguation, dict/list assets_map, <symbol>/<use> + object-label fallback,
required_counts audit, Path B compose_figures, Path C missing-figure auto-detect & seamless backfill,
inherit-config, flat/nested contract routing, swatch contact sheet, and stdout <= 40L."""
from __future__ import annotations

import sys
sys.dont_write_bytecode = True

import csv
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
import xml.etree.ElementTree as ET

SKILL_DIR = Path(__file__).resolve().parent.parent
ENGINE = SKILL_DIR / "scripts" / "series_style_engine.py"
sys.path.insert(0, str(SKILL_DIR / "scripts"))
import series_style_engine as m


SAMPLE_TUBE_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 40 80">'
    '<rect x="8" y="14" width="24" height="58" rx="8" fill="#6fa8dc" stroke="#1c4587" stroke-width="2"/>'
    '<rect x="12" y="4" width="16" height="12" rx="3" fill="#3d85c6" stroke="#1c4587" stroke-width="2"/>'
    '</svg>'
)
INCUBATOR_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 80 60">'
    '<rect x="4" y="6" width="72" height="48" rx="6" fill="#f6b26b" stroke="#b45f06" stroke-width="2"/>'
    '<rect x="14" y="16" width="52" height="28" rx="4" fill="#ffe599" stroke="#b45f06" stroke-width="1.5"/>'
    '</svg>'
)
PLATE_READER_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 80 60">'
    '<rect x="4" y="10" width="72" height="40" rx="6" fill="#93c47d" stroke="#38761d" stroke-width="2"/>'
    '<rect x="14" y="18" width="32" height="20" rx="3" fill="#d9ead3" stroke="#38761d" stroke-width="1.5"/>'
    '</svg>'
)


class TestSeriesV41Features(unittest.TestCase):
    def test_css_style_strip_inline_vars_rgba_hsl_and_corner_radius(self):
        svg = (
            '<svg xmlns="http://www.w3.org/2000/svg" width="600" height="300" viewBox="0 0 600 300">'
            '<style>'
            ':root { --card-fill: hsl(210, 65%, 52%); --legacy-stroke: rgba(220, 40, 20, 0.75); }'
            'g.stage > rect.card { fill: var(--card-fill); stroke: var(--legacy-stroke); stroke-width: 4; }'
            'text.lbl { font-family: "Comic Sans MS"; fill: tomato; }'
            '</style>'
            '<rect id="bg" x="0" y="0" width="600" height="300" fill="#ffffff"/>'
            '<g class="stage" transform="translate(20,30)">'
            '  <rect class="card" x="10" y="10" width="120" height="60" rx="18" ry="18"/>'
            '  <ellipse cx="220" cy="40" rx="30" ry="15" fill="none" stroke="purple" stroke-dasharray="4,2"/>'
            '  <text class="lbl" x="70" y="45">PBS wash 25 °C (1.20 mW)</text>'
            '</g>'
            '</svg>'
        )
        style = {
            "font_family": "DejaVu Sans",
            "palette": {"primary": "#2F5D8A", "secondary": "#D9822B", "accent": "#3F8F73"},
            "background": "#FBFCFE",
            "text_color": "#26303A",
            "stroke_width": "2",
            "corner_radius": "8",
        }
        changes: list[tuple[str, str]] = []
        out = m.harmonize(svg, style, {}, {"PBS wash": "PBS rinse"}, changes_out=changes)
        # Legacy <style> stripped completely
        self.assertNotIn("<style", out)
        # No Comic Sans or raw tomato/hsl/rgba leaks
        self.assertNotIn("Comic Sans", out)
        self.assertNotIn("hsl(", out)
        self.assertNotIn("rgba(", out)
        self.assertNotIn("tomato", out)
        # Preserved scientific text, transform, viewBox, dasharray, none fill, semi-transparent stroke-opacity
        self.assertIn("PBS rinse 25 °C (1.20 mW)", out)
        self.assertIn('transform="translate(20,30)"', out)
        self.assertIn('viewBox="0 0 600 300"', out)
        self.assertIn('stroke-dasharray="4,2"', out)
        self.assertIn('fill="none"', out)
        self.assertIn('stroke-opacity="0.75"', out)
        # Corner radius locked on card rect, untouched on ellipse (30/15) & bg rect
        root = ET.fromstring(out)
        rects = [e for e in root.iter() if e.tag.split("}")[-1] == "rect"]
        card = next(r for r in rects if r.get("class") == "card")
        bg = next(r for r in rects if r.get("id") == "bg")
        ell = next(e for e in root.iter() if e.tag.split("}")[-1] == "ellipse")
        self.assertEqual(card.get("rx"), "8")
        self.assertIsNone(bg.get("rx"))
        self.assertEqual((ell.get("rx"), ell.get("ry")), ("30", "15"))
        # panel_check passes cleanly after harmonization (incl. corner_radius change on rect!)
        m.panel_check(svg, out, ["PBS rinse"])
        # Idempotent second harmonization
        out2 = m.harmonize(out, style, {}, {"PBS wash": "PBS rinse"})
        self.assertEqual(out, out2)
        self.assertEqual(changes, [("PBS wash", "PBS rinse")])

    def test_same_dir_disambiguation_label_fallback_required_counts_and_nested_contract(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            inp, work, out = root / "in", root / "work", root / "out"
            inp.mkdir()
            # Put assets AND series_a/series_b in the EXACT SAME directory!
            (inp / "sample_tube.svg").write_text(SAMPLE_TUBE_SVG, encoding="utf-8")
            (inp / "incubator.svg").write_text(INCUBATOR_SVG, encoding="utf-8")
            (inp / "plate_reader.svg").write_text(PLATE_READER_SVG, encoding="utf-8")
            # Dict-based assets_map with file, required_counts, and stage_to_asset
            (inp / "assets_map.json").write_text(
                json.dumps({
                    "assets": {
                        "sample_tube": {"file": "sample_tube.svg", "required_counts": {"series_a": 1, "series_b": 1}},
                        "incubator": {"file": "incubator.svg", "required_counts": {"series_a": 1}},
                        "plate_reader": {"file": "plate_reader.svg", "aliases": ["Microplate reader", "Plate Reader"]},
                    },
                    "stage_to_asset": {"prep": "sample_tube", "readout": "plate_reader"},
                }),
                encoding="utf-8",
            )
            (inp / "style.json").write_text(
                json.dumps({
                    "font_family": "DejaVu Sans",
                    "palette": {"primary": "#2F5D8A", "secondary": "#D9822B", "tertiary": "#3F8F73"},
                    "background": "#FBFCFE",
                    "text_color": "#26303A",
                    "connector_color": "#4B5563",
                    "stroke_width": "2",
                    "corner_radius": "8",
                }),
                encoding="utf-8",
            )
            (inp / "terms.csv").write_text("from,to\nPBS wash,PBS rinse\nPlate Reader,Microplate reader\n", encoding="utf-8")

            # series_a has untagged <g> for Sample Tube (tests label_ancestor fallback!) + id="incubator" + id="plate_reader"
            (inp / "series_a.svg").write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="900" height="420" viewBox="0 0 900 420">'
                '<style>.legacy { fill: #ff3399; font-family: Georgia; }</style>'
                '<rect id="bg" x="0" y="0" width="900" height="420" fill="#ffffff"/>'
                '<g transform="translate(60,120)">'
                '  <rect class="legacy" x="0" y="0" width="70" height="120" rx="14"/>'
                '  <text class="legacy" x="35" y="148" text-anchor="middle">Sample Tube</text>'
                '</g>'
                '<g id="incubator" transform="translate(340,120)">'
                '  <rect x="0" y="10" width="140" height="100" rx="12" fill="#f6b26b"/>'
                '  <text x="70" y="148" text-anchor="middle" font-family="Times">Incubator</text>'
                '</g>'
                '<g id="plate_reader" transform="translate(620,120)">'
                '  <rect x="0" y="10" width="140" height="100" rx="12" fill="#93c47d"/>'
                '  <text x="70" y="148" text-anchor="middle" font-family="Arial">Plate Reader</text>'
                '</g>'
                '<path id="arrow_1" d="M 150 180 L 320 180" fill="none" stroke="#333" stroke-width="3"/>'
                '<text x="60" y="380" font-family="Arial">PBS wash (n = 6)</text>'
                '</svg>',
                encoding="utf-8",
            )
            (inp / "series_b.svg").write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="900" height="420" viewBox="0 0 900 420">'
                '<rect id="bg" x="0" y="0" width="900" height="420" fill="#ffffff"/>'
                '<g data-object="sample_tube" transform="translate(80,120)">'
                '  <rect x="0" y="0" width="70" height="120" fill="#6fa8dc"/>'
                '  <text x="35" y="148" text-anchor="middle" font-family="Times">Sample Tube</text>'
                '</g>'
                '<text x="80" y="360" font-family="Times">PBS wash 5 mW</text>'
                '</svg>',
                encoding="utf-8",
            )
            # Nested output_contract requiring figures/series_a.svg, series_b, AND missing series_c!
            case_obj = {
                "case_id": "G01_V41_NESTED",
                "output_contract": {
                    "required_fields": ["case_id", "status", "figures", "style_config", "asset_map", "verification", "report"],
                    "required_files": [
                        "result.json", "style_config.json", "asset_map.json", "report.md",
                        "figures/series_a.svg", "figures/series_a.png",
                        "figures/series_b.svg", "figures/series_b.png",
                        "figures/series_c.svg", "figures/series_c.png",
                    ],
                },
            }
            (inp / "case.json").write_text(json.dumps(case_obj), encoding="utf-8")

            r_init = subprocess.run(
                [sys.executable, "-B", str(ENGINE), "init", "--case", str(inp / "case.json"), "--input", str(inp), "--work", str(work), "--output", str(out)],
                capture_output=True, text=True, encoding="utf-8",
            )
            self.assertEqual(r_init.returncode, 0, r_init.stdout + r_init.stderr)
            self.assertLessEqual(len(r_init.stdout.splitlines()), 40)

            idx = json.loads((work / "material-index.json").read_text(encoding="utf-8"))
            self.assertEqual(idx["main_svgs_detected"], ["series_a.svg", "series_b.svg"])
            self.assertEqual(sorted(idx["asset_svgs_detected"]), ["incubator.svg", "plate_reader.svg", "sample_tube.svg"])
            self.assertTrue(idx["series_detection"]["same_dir_disambiguated"])
            self.assertEqual([m_item["id"] for m_item in idx["missing_required_figures"]], ["series_c"])

            # Step 1: Run build WITHOUT series_c -> verifies Path C emits image_model_requests.json!
            starter = json.loads((work / "series-spec.starter.json").read_text(encoding="utf-8"))
            sp = work / "series-spec.json"
            sp.write_text(json.dumps(starter, indent=2), encoding="utf-8")
            r_pending = subprocess.run(
                [sys.executable, "-B", str(ENGINE), "build", "--spec", str(sp), "--case", str(inp / "case.json"), "--input", str(inp), "--work", str(work), "--output", str(out)],
                capture_output=True, text=True, encoding="utf-8",
            )
            self.assertEqual(r_pending.returncode, 0)
            self.assertTrue((work / "image_model_requests.json").is_file())
            reqs = json.loads((work / "image_model_requests.json").read_text(encoding="utf-8"))
            self.assertEqual(reqs["pending_count"], 1)
            self.assertEqual(reqs["requests"][0]["figure_id"], "series_c")
            self.assertTrue(len(reqs["requests"][0]["reference_files"]) >= 2)

            # Step 2: Fulfill series_c via Path B compose_figures -> completed + image_model_requests cleared!
            starter["compose_figures"] = [
                {
                    "id": "series_c",
                    "title": "Lab workflow: integrated assay",
                    "caption": "Series C — composed from locked assets",
                    "layout": {"type": "row", "canvas": [900, 420], "connect_sequence": True, "margin": 60, "gap": 70},
                    "objects": [
                        {"id": "sample_tube", "asset": "sample_tube", "label": "Sample Tube"},
                        {"id": "incubator", "asset": "incubator", "label": "Incubator"},
                        {"id": "plate_reader", "asset": "plate_reader", "label": "Plate Reader"},
                    ],
                }
            ]
            sp.write_text(json.dumps(starter, indent=2), encoding="utf-8")
            r_build = subprocess.run(
                [sys.executable, "-B", str(ENGINE), "build", "--spec", str(sp), "--case", str(inp / "case.json"), "--input", str(inp), "--work", str(work), "--output", str(out), "--strict"],
                capture_output=True, text=True, encoding="utf-8",
            )
            self.assertEqual(r_build.returncode, 0, r_build.stdout + r_build.stderr)
            self.assertLessEqual(len(r_build.stdout.splitlines()), 40)
            self.assertFalse((work / "image_model_requests.json").exists())

            # Verify nested outputs, CSS stripped, zero off-palette leaks, <symbol>/<use>, label_ancestor, required_counts
            svg_a = (out / "figures" / "series_a.svg").read_text(encoding="utf-8")
            self.assertNotIn("<style", svg_a)
            self.assertIn("<symbol", svg_a)
            self.assertIn("#sym_sample_tube", svg_a)
            self.assertIn("Sample Tube", svg_a)
            self.assertIn("Microplate reader", svg_a)
            self.assertIn("PBS rinse (n = 6)", svg_a)

            svg_c = (out / "figures" / "series_c.svg").read_text(encoding="utf-8")
            self.assertIn("#sym_sample_tube", svg_c)
            self.assertIn("#sym_incubator", svg_c)
            self.assertIn("#sym_plate_reader", svg_c)
            self.assertIn("Microplate reader", svg_c)
            self.assertTrue((out / "figures" / "series_c.png").is_file())

            # Verify all deliverables & audit CSVs & swatch contact sheet
            for req_f in ("style_config.json", "unified-style-config.json", "asset_mapping.json", "assets-mapping.json", "asset_map.json", "series-style-guide.md", "report.md", "panel-audit.csv", "label-changes.csv", "result.json"):
                self.assertTrue((out / req_f).is_file(), f"Missing {req_f}")
            self.assertTrue((work / "series_contact_sheet.png").is_file())

            cfg = json.loads((out / "style_config.json").read_text(encoding="utf-8"))
            audit = cfg["consistency_audit"]
            self.assertTrue(audit["uniform_font_family"])
            self.assertEqual(audit["remaining_style_blocks"], [])
            self.assertEqual(audit["off_palette_colors_by_panel"], {})
            self.assertEqual(audit["remaining_source_terms"], {})
            self.assertTrue(audit["asset_count_audit"]["passed"])

            amap = json.loads((out / "asset_mapping.json").read_text(encoding="utf-8"))
            a_facts = amap["panels"]["figures/series_a.svg"]["assets"]
            self.assertTrue(any(f.get("match") == "label_ancestor" and f.get("asset_id") == "sample_tube" for f in a_facts))

            res = json.loads((out / "result.json").read_text(encoding="utf-8"))
            self.assertEqual(res["status"], "completed")
            self.assertEqual(res["case_id"], "G01_V41_NESTED")
            for k in case_obj["output_contract"]["required_fields"]:
                self.assertIn(k, res)

            # Verify panel-audit.csv & label-changes.csv populated
            with (out / "panel-audit.csv").open(encoding="utf-8") as fh:
                p_rows = list(csv.DictReader(fh))
            self.assertEqual(len(p_rows), 3)
            with (out / "label-changes.csv").open(encoding="utf-8") as fh:
                c_rows = list(csv.DictReader(fh))
            self.assertGreaterEqual(len(c_rows), 3)

            # Standalone verifier passes on nested figures/
            rv = subprocess.run([sys.executable, "-B", str(out / "verify_series_style.py"), str(out)], capture_output=True, text=True)
            self.assertEqual(rv.returncode, 0, rv.stdout + rv.stderr)

    def test_path_c_seamless_backfill_without_sha256_and_inherit_config_and_list_assets(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            inp, work, out = root / "in", root / "work", root / "out"
            inp.mkdir(); work.mkdir(); out.mkdir()
            (inp / "sample_tube.svg").write_text(SAMPLE_TUBE_SVG, encoding="utf-8")
            # List-based assets_map.json
            (inp / "assets_map.json").write_text(
                json.dumps([{"id": "sample_tube", "file": "sample_tube.svg", "label": "Sample Tube"}]),
                encoding="utf-8",
            )
            # Pre-existing locked style_config + asset_mapping for inherit-config test
            (inp / "prev_style_config.json").write_text(
                json.dumps({
                    "style_tokens": {"font_family": "DejaVu Sans", "palette": {"primary": "#2F5D8A", "accent": "#3F8F73"}, "stroke_width": "2"},
                    "term_replacements": {"OldLabel": "NewLabel"},
                }),
                encoding="utf-8",
            )
            (inp / "prev_asset_mapping.json").write_text(
                json.dumps({"assets_map": [{"id": "sample_tube", "file": "sample_tube.svg"}]}),
                encoding="utf-8",
            )
            (inp / "series_a.svg").write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="400" height="200" viewBox="0 0 400 200">'
                '<rect width="400" height="200" fill="#ffffff"/>'
                '<g id="sample_tube"><rect x="20" y="20" width="40" height="80" fill="#ff0000"/><text x="40" y="130" font-family="Times">OldLabel</text></g>'
                '</svg>',
                encoding="utf-8",
            )
            # Backfilled generated_svg created by host image/vector tool (NO review.sha256!)
            gen_dir = work / "generated"
            gen_dir.mkdir()
            (gen_dir / "series_c.svg").write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="400" height="200" viewBox="0 0 400 200">'
                '<rect width="400" height="200" fill="#ffffff"/>'
                '<text x="40" y="100" font-family="Times" fill="#ff0000">OldLabel Generated C</text>'
                '</svg>',
                encoding="utf-8",
            )
            (inp / "case.json").write_text(
                json.dumps({
                    "case_id": "G01_BACKFILL_INHERIT",
                    "output_contract": {
                        "required_files": ["series_a.svg", "series_a.png", "series_c.svg", "series_c.png", "result.json"],
                    },
                }),
                encoding="utf-8",
            )

            # Run inherit-config CLI
            r_inh = subprocess.run(
                [
                    sys.executable, "-B", str(ENGINE), "inherit-config",
                    "--style", str(inp / "prev_style_config.json"),
                    "--mapping", str(inp / "prev_asset_mapping.json"),
                    "--out-style", str(work / "style_config.json"),
                    "--out-mapping", str(work / "asset_mapping.json"),
                    "--spec", str(work / "spec.json"),
                ],
                capture_output=True, text=True, encoding="utf-8",
            )
            self.assertEqual(r_inh.returncode, 0, r_inh.stdout + r_inh.stderr)
            spec = json.loads((work / "spec.json").read_text(encoding="utf-8"))
            spec.update({
                "case_id": "G01_BACKFILL_INHERIT",
                "target_svgs": ["series_a.svg"],
                "external_figures": [{"id": "series_c", "generated_svg": str(gen_dir / "series_c.svg")}],
            })
            (work / "spec.json").write_text(json.dumps(spec, indent=2), encoding="utf-8")

            r_build = subprocess.run(
                [sys.executable, "-B", str(ENGINE), "build", "--spec", str(work / "spec.json"), "--case", str(inp / "case.json"), "--input", str(inp), "--work", str(work), "--output", str(out), "--strict"],
                capture_output=True, text=True, encoding="utf-8",
            )
            self.assertEqual(r_build.returncode, 0, r_build.stdout + r_build.stderr)
            res = json.loads((out / "result.json").read_text(encoding="utf-8"))
            self.assertEqual(res["status"], "completed")
            # Flat routing worked AND generated_svg was harmonized with inherited style & terms!
            c_txt = (out / "series_c.svg").read_text(encoding="utf-8")
            self.assertIn("NewLabel Generated C", c_txt)
            self.assertIn("DejaVu Sans", c_txt)
            self.assertTrue((out / "series_c.png").is_file())


if __name__ == "__main__":
    unittest.main()
