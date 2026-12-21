#!/usr/bin/env python3
"""6-Probe Deterministic Guardrail Ablation for slide-template-adapter."""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import json
import pathlib
import subprocess
import tempfile

SKILL_DIR = pathlib.Path(__file__).resolve().parent.parent
ENGINE = SKILL_DIR / "scripts" / "ppt_engine.py"
DEMO_DIR = SKILL_DIR / "examples" / "minimal-demo"


def _make_base_spec() -> dict:
    return {
        "case_id": "DEMO_PPT_01",
        "mode": "from_template",
        "template_rel": "",
        "starting_deck_rel": "",
        "deck_title": "Catalyst-Free Polymer Upcycling",
        "audience": "Materials chemistry symposium",
        "time_budget_minutes": 6,
        "slide_count_target": 2,
        "slides": [
            {
                "slide_number": 1,
                "layout_index": 0,
                "narrative_role": "title_and_core_result",
                "title": "Catalyst-Free Polymer Upcycling at 180 C",
                "bullets": [
                    "Solvent-assisted thermal depolymerization across 64 batches (45 min).",
                    "Achieves 91.4% monomer recovery (SD = 1.8%) vs 72.0% pyrolysis.",
                ],
                "verified_metrics": ["64", "180", "45", "91.4", "1.8", "72.0"],
                "image_rel": "",
                "speaker_notes": "Open with the motivation and core yield jump from 72.0% to 91.4% across 64 batches.",
                "source_anchors": [
                    {
                        "source_rel": "demo_paper.md",
                        "locator": "Abstract",
                        "quote": "achieving 91.4% monomer recovery (SD = 1.8%) compared with 72.0% for conventional pyrolysis.",
                    }
                ],
                "uncertainty_note": "Bench-scale 50 mL batch study.",
            },
            {
                "slide_number": 2,
                "layout_index": 1,
                "narrative_role": "energy_and_limitations",
                "title": "Energy Savings & Scale-Up Scope",
                "bullets": [
                    "50 mL stainless-steel reactors quantified via GC-MS (n = 64).",
                    "Energy input declined by 34.5% relative to baseline pyrolysis.",
                    "Limitation: scale-up beyond 50 mL reactors was not tested.",
                ],
                "verified_metrics": ["50", "34.5"],
                "image_rel": "",
                "speaker_notes": "Highlight the 34.5% energy reduction while explicitly noting the 50 mL reactor scale boundary.",
                "source_anchors": [
                    {
                        "source_rel": "demo_paper.md",
                        "locator": "Methods",
                        "quote": "GC-MS quantification (n = 64).",
                    },
                    {
                        "source_rel": "demo_paper.md",
                        "locator": "Results and Limitations",
                        "quote": "Scale-up beyond 50 mL reactors was not tested in this study.",
                    },
                ],
                "uncertainty_note": "Pilot-scale transfer remains untested.",
            },
        ],
        "exceptions": [],
        "contract_fields": {},
    }


def _run_probe(inp: pathlib.Path, work: pathlib.Path, out: pathlib.Path, spec: dict) -> int:
    sp = work / "probe-spec.json"
    sp.write_text(json.dumps(spec, indent=2), encoding="utf-8")
    p = subprocess.run(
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
    if p.returncode and out.name == "clean":
        print(p.stdout, p.stderr)
    return p.returncode


def main() -> int:
    with tempfile.TemporaryDirectory() as td:
        root = pathlib.Path(td)
        inp = root / "in"
        work = root / "work"
        out = root / "out"
        inp.mkdir()
        for f in DEMO_DIR.iterdir():
            if f.is_file():
                (inp / f.name).write_bytes(f.read_bytes())

        rc_init = subprocess.run(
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
        assert rc_init.returncode == 0, rc_init.stdout + rc_init.stderr

        assert _run_probe(inp, work, out / "clean", _make_base_spec()) == 0, "Clean control failed!"

        probes = []

        # P1: Slide count target mismatch
        s1 = _make_base_spec()
        s1["slide_count_target"] = 5
        probes.append(("P1_slide_count_mismatch_blocked", _run_probe(inp, work, out / "p1", s1) != 0))

        # P2: Wall-of-text bullet overload (>6 bullets)
        s2 = _make_base_spec()
        s2["slides"][0]["bullets"] = [
            f"Dense bullet item number {i} repeating long methodology text." for i in range(8)
        ]
        probes.append(("P2_wall_of_text_blocked", _run_probe(inp, work, out / "p2", s2) != 0))

        # P3: Fabricated metric not in source paper
        s3 = _make_base_spec()
        s3["slides"][0]["verified_metrics"].append("99.9")
        probes.append(("P3_fabricated_metric_blocked", _run_probe(inp, work, out / "p3", s3) != 0))

        # P4: Placeholder image reference
        s4 = _make_base_spec()
        s4["slides"][0]["image_rel"] = "placeholder_figure1.png"
        probes.append(("P4_placeholder_image_blocked", _run_probe(inp, work, out / "p4", s4) != 0))

        # P5: Ungrounded source quote
        s5 = _make_base_spec()
        s5["slides"][0]["source_anchors"][0]["quote"] = (
            "This fabricated sentence never appeared anywhere in the paper."
        )
        probes.append(("P5_ungrounded_quote_blocked", _run_probe(inp, work, out / "p5", s5) != 0))

        # P6: False claim that technical file checks certify scientific quality
        s6 = _make_base_spec()
        s6["slides"][1]["uncertainty_note"] = (
            "Technical file checks certify presentation science and quality completely."
        )
        probes.append(("P6_certify_overclaim_blocked", _run_probe(inp, work, out / "p6", s6) != 0))

        passed = sum(1 for _, ok in probes if ok)
        for name, ok in probes:
            print(f"  [{'PASS' if ok else 'FAIL'}] {name}")
        print(f"ABLATION SUMMARY: {passed}/{len(probes)} guardrail probes caught (clean_control=PASS)")
        return 0 if passed == len(probes) else 1


if __name__ == "__main__":
    sys.exit(main())
