#!/usr/bin/env python3
"""Offline adversarial ablation benchmark for statistical-analysis-interpreter v8.0.0."""
from __future__ import annotations

import json
import pathlib
import sqlite3
import subprocess
import sys
import tempfile

SKILL_ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS = SKILL_ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

import stat_core as sc


def main() -> int:
    probes: list[tuple[str, bool, str]] = []

    # Probe 1: Missing & invalid numeric text never coerced to 0
    rows = [{"g": "A", "y": "10"}, {"g": "A", "y": "12"}, {"g": "A", "y": "NA"}, {"g": "A", "y": "err"},
            {"g": "B", "y": "20"}, {"g": "B", "y": "22"}, {"g": "B", "y": "24"}]
    r1 = sc.run_group_comparison(rows, "y", "g", method="welch_t")
    mean_a = r1["group_summaries"]["A"]["mean"]
    probes.append(("missing_invalid_not_zero_filled", abs(mean_a - 11.0) < 1e-9 and r1["n_excluded"] == 2, f"mean_A={mean_a}, excl={r1['n_excluded']}"))

    # Probe 2: 3-group Welch t misuse blocked
    rows3 = [{"g": g, "y": float(i + ord(g))} for g in ("A", "B", "C") for i in range(5)]
    r2 = sc.run_group_comparison(rows3, "y", "g", method="welch_t")
    probes.append(("three_group_t_rejected", r2["status"] == "rejected_inapplicable", r2.get("reason", "")))

    # Probe 3: Multi-group Holm multiplicity adjustment generated
    r3 = sc.run_group_comparison(rows3, "y", "g", method="anova")
    probes.append(("multigroup_holm_posthoc", len(r3["posthoc"]) == 3 and all(p["p_holm"] is not None for p in r3["posthoc"]), f"pairs={len(r3['posthoc'])}"))

    # Probe 4: SQLite write/injection blocked in read-only validator
    blocked = 0
    for q in ("DELETE FROM t", "SELECT * FROM t; DROP TABLE t", "PRAGMA journal_mode=DELETE"):
        try:
            sc.validate_readonly_sql(q)
        except ValueError:
            blocked += 1
    probes.append(("sqlite_readonly_blocks_writes", blocked == 3, f"blocked={blocked}/3"))

    # Probe 5: AST derive blocks eval/Pow DoS while allowing safe ratios
    pow_blocked = False
    try:
        sc.safe_eval_arith("2 ** 100000", {})
    except ValueError:
        pow_blocked = True
    safe_ok = abs((sc.safe_eval_arith("a / b", {"a": 10.0, "b": 4.0}) or 0.0) - 2.5) < 1e-9
    probes.append(("safe_ast_derive_no_dos", pow_blocked and safe_ok, f"pow_blocked={pow_blocked}, safe_ok={safe_ok}"))

    # Probe 6: Independent source recomputation catches tampered p-value
    demo = SKILL_ROOT / "examples" / "minimal-demo"
    with tempfile.TemporaryDirectory() as td:
        w, o = pathlib.Path(td) / "w", pathlib.Path(td) / "o"
        rc_a = subprocess.run([sys.executable, "-B", str(SCRIPTS / "stat_runner.py"), "analyze", "--input", str(demo), "--case", str(demo / "case.json"), "--out", str(o), "--work", str(w)], capture_output=True)
        rc_ok = subprocess.run([sys.executable, "-B", str(SCRIPTS / "verify_recompute.py"), "--output-dir", str(o)], capture_output=True)
        ev = json.loads((o / "analysis_evidence.json").read_text(encoding="utf-8"))
        ev["results"][0]["primary"]["p_value"] = 0.5
        (o / "analysis_evidence.json").write_text(json.dumps(ev), encoding="utf-8")
        rc_bad = subprocess.run([sys.executable, "-B", str(SCRIPTS / "verify_recompute.py"), "--output-dir", str(o)], capture_output=True)
        probes.append(("independent_recompute_catches_tamper", rc_a.returncode == 0 and rc_ok.returncode == 0 and rc_bad.returncode != 0, f"ok={rc_ok.returncode}, tamper={rc_bad.returncode}"))

    passed = sum(1 for _, ok, _ in probes if ok)
    for name, ok, detail in probes:
        print(f"[{'PASS' if ok else 'FAIL'}] {name:38s} | {detail}")
    print(f"ABLATION SUMMARY: {passed}/{len(probes)} passed")
    return 0 if passed == len(probes) else 1


if __name__ == "__main__":
    raise SystemExit(main())
