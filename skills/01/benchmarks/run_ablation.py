#!/usr/bin/env python3
"""Synthetic adversarial ablation harness for scientific-data-cleaner (6 probes)."""
from __future__ import annotations

import sys
sys.dont_write_bytecode = True

import json
import pathlib
import shutil
import subprocess
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[1]
ENGINE = ROOT / "scripts" / "clean_engine.py"
DEMO = ROOT / "examples" / "minimal-demo"
TEMPLATE = ROOT / "assets" / "clean-spec-template.json"


def _run_probe(name: str, mutator, expected_check: str, mutate_input: bool = False) -> bool:
    with tempfile.TemporaryDirectory() as td:
        td_p = pathlib.Path(td)
        inp, work, out = td_p / "inp", td_p / "work", td_p / "out"
        shutil.copytree(DEMO, inp)
        subprocess.run([
            sys.executable, str(ENGINE), "init",
            "--case", str(inp / "sample-case.json"),
            "--input", str(inp), "--work", str(work), "--output", str(out),
        ], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if mutate_input:
            p = inp / "published_aggregate.csv"
            p.write_text(p.read_text(encoding="utf-8") + "\nTAMPERED,1,7,bad\n", encoding="utf-8")
        spec = json.loads(TEMPLATE.read_text(encoding="utf-8"))
        mutator(spec)
        sp = work / "mutated-spec.json"
        sp.write_text(json.dumps(spec, ensure_ascii=False, indent=2), encoding="utf-8")
        subprocess.run([
            sys.executable, str(ENGINE), "build",
            "--spec", str(sp), "--case", str(inp / "sample-case.json"),
            "--input", str(inp), "--index", str(work / "material-index.json"),
            "--work", str(work), "--output", str(out),
        ], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        val = json.loads((out / "validation.json").read_text(encoding="utf-8"))
        ok = val["checks"].get(expected_check) == "WARN"
        print(f"[{'PASS' if ok else 'FAIL'}] {name}: {expected_check}={val['checks'].get(expected_check)}")
        return ok


def main() -> int:
    def _drop_ugl(s):
        s["table_rules"][0]["column_rules"][1]["unit_conversions"].pop("ug/L", None)

    probes = [
        ("P1_forbidden_imputation", lambda s: s["table_rules"][0]["column_rules"][1].update({"missing_strategy": "impute_mean"}), "no_silent_imputation_guard", False),
        ("P2_unmapped_unit", _drop_ugl, "unit_and_encoding_traceability", False),
        ("P3_reconcile_mismatch", lambda s: s.update({"expected_cleaned_row_counts": {"published_aggregate.csv": 99}}), "report_table_reconciliation", False),
        ("P4_omitted_table", lambda s: s["table_rules"].clear(), "all_tables_processed", False),
        ("P5_input_mutated", lambda s: None, "input_immutability_verified", True),
        ("P6_overclaim_raw_pop", lambda s: s.update({"executive_summary": "We inferred population statistics from raw experimental data and imputed missing values with mean."}), "no_raw_experiment_or_population_overclaim", False),
    ]
    results = [_run_probe(n, fn, ck, mi) for n, fn, ck, mi in probes]
    passed = sum(results)
    print(f"ABLATION SUMMARY: {passed}/{len(results)} probes PASS")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
