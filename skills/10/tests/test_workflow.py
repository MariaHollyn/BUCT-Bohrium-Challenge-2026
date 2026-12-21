#!/usr/bin/env python3
"""End-to-end tests for slide-template-adapter (init -> build openable PPTX -> verify CLI)."""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import json
import pathlib
import subprocess
import tempfile
import unittest
import zipfile

SKILL_DIR = pathlib.Path(__file__).resolve().parent.parent
ENGINE = SKILL_DIR / "scripts" / "ppt_engine.py"
DEMO_DIR = SKILL_DIR / "examples" / "minimal-demo"


class TestDeckWorkflow(unittest.TestCase):
    def test_e2e_pptx_build_and_roundtrip_inspect(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            inp = root / "input"
            work = root / "work"
            out = root / "output"
            inp.mkdir()
            for f in DEMO_DIR.iterdir():
                if f.is_file():
                    (inp / f.name).write_bytes(f.read_bytes())

            r_init = subprocess.run(
                [
                    sys.executable,
                    str(ENGINE),
                    "init",
                    "--case",
                    str(inp / "sample-case.json"),
                    "--input",
                    str(inp),
                    "--work",
                    str(work),
                    "--output",
                    str(out),
                ],
                capture_output=True,
                text=True,
            )
            self.assertEqual(r_init.returncode, 0, r_init.stdout + r_init.stderr)

            spec = {
                "case_id": "DEMO_PPT_01",
                "mode": "from_template",
                "template_rel": "",
                "starting_deck_rel": "",
                "deck_title": "Catalyst-Free Polymer Upcycling",
                "audience": "Materials symposium",
                "time_budget_minutes": 6,
                "slide_count_target": 2,
                "slides": [
                    {
                        "slide_number": 1,
                        "layout_index": 0,
                        "narrative_role": "title_and_result",
                        "title": "Catalyst-Free Polymer Upcycling at 180 C",
                        "bullets": [
                            "64 batches depolymerized at 180 C for 45 min.",
                            "91.4% monomer recovery (SD = 1.8%) vs 72.0% pyrolysis.",
                        ],
                        "verified_metrics": ["64", "180", "45", "91.4", "1.8", "72.0"],
                        "image_rel": "",
                        "speaker_notes": "Present the headline yield improvement cleanly.",
                        "source_anchors": [
                            {
                                "source_rel": "demo_paper.md",
                                "locator": "Abstract",
                                "quote": "achieving 91.4% monomer recovery (SD = 1.8%) compared with 72.0% for conventional pyrolysis.",
                            }
                        ],
                        "uncertainty_note": "Bench-scale 50 mL batch reactors.",
                    },
                    {
                        "slide_number": 2,
                        "layout_index": 1,
                        "narrative_role": "limitations_conclusions",
                        "title": "Energy Savings & Scale Boundary",
                        "bullets": [
                            "Energy input declined by 34.5% at 180 C.",
                            "Scale-up beyond 50 mL reactors was not tested.",
                        ],
                        "verified_metrics": ["34.5", "50"],
                        "image_rel": "",
                        "speaker_notes": "Close with energy gains and honest scale-up limits.",
                        "source_anchors": [
                            {
                                "source_rel": "demo_paper.md",
                                "locator": "Results and Limitations",
                                "quote": "Scale-up beyond 50 mL reactors was not tested in this study.",
                            }
                        ],
                        "uncertainty_note": "Pilot-scale kinetics remain unmeasured.",
                    },
                ],
                "exceptions": [],
                "contract_fields": {},
            }
            sp = work / "deck-spec.json"
            sp.write_text(json.dumps(spec, indent=2), encoding="utf-8")

            r_build = subprocess.run(
                [
                    sys.executable,
                    str(ENGINE),
                    "build",
                    "--spec",
                    str(sp),
                    "--case",
                    str(inp / "sample-case.json"),
                    "--input",
                    str(inp),
                    "--index",
                    str(work / "material-index.json"),
                    "--work",
                    str(work),
                    "--output",
                    str(out),
                    "--strict",
                    "--no-preview",
                ],
                capture_output=True,
                text=True,
            )
            self.assertEqual(r_build.returncode, 0, r_build.stdout + r_build.stderr)
            res = json.loads((out / "result.json").read_text(encoding="utf-8"))
            self.assertEqual(res["status"], "completed")
            self.assertEqual(res["actual_slide_count"], 2)

            # Verify valid PPTX zip with 2 slides
            pptx_p = out / res["editable_source"]
            self.assertEqual(pptx_p.name, "presentation.pptx")
            self.assertTrue(pptx_p.is_file())
            with zipfile.ZipFile(pptx_p, "r") as zf:
                self.assertIn("ppt/slides/slide1.xml", zf.namelist())
                self.assertIn("ppt/slides/slide2.xml", zf.namelist())
                s1 = zf.read("ppt/slides/slide1.xml").decode("utf-8")
                self.assertIn("91.4%", s1)

            # Verify standalone verifier passes
            r_ver = subprocess.run(
                [sys.executable, str(out / "verify_pptx_deck.py"), str(out), str(inp)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(r_ver.returncode, 0, r_ver.stdout + r_ver.stderr)

            # Round-trip test: feed generated PPTX back as a template into init!
            (inp / "starter_template.pptx").write_bytes(pptx_p.read_bytes())
            r_init2 = subprocess.run(
                [
                    sys.executable,
                    str(ENGINE),
                    "init",
                    "--case",
                    str(inp / "sample-case.json"),
                    "--input",
                    str(inp),
                    "--work",
                    str(root / "work2"),
                    "--output",
                    str(root / "out2"),
                ],
                capture_output=True,
                text=True,
            )
            self.assertEqual(r_init2.returncode, 0, r_init2.stdout + r_init2.stderr)
            inv2 = json.loads((root / "work2" / "pptx-inventory.json").read_text(encoding="utf-8"))
            self.assertEqual(len(inv2["pptx_files"]), 1)
            self.assertEqual(inv2["pptx_files"][0]["slide_count"], 2)


if __name__ == "__main__":
    unittest.main()
