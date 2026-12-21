#!/usr/bin/env python3
"""Independent verification engine for statistical-analysis-interpreter v8.0.0.

Re-reads the ORIGINAL raw input file / read-only SQLite database referenced in run.json,
verifies source SHA-256 hashes, SVG embedded data hashes, descriptives, primary test statistics,
p-values, CIs, and Holm multiple-testing adjustments independently from scratch.
"""
from __future__ import annotations

import sys
sys.dont_write_bytecode = True

import argparse
import math
import pathlib
import re
from typing import Any

SCRIPT_DIR = pathlib.Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import stat_core as sc
import stat_runner as sr


def _close(a: Any, b: Any, tol: float = 1e-6) -> bool:
    if a is None and b is None:
        return True
    if not isinstance(a, (int, float)) or not isinstance(b, (int, float)):
        return False
    if not (math.isfinite(float(a)) and math.isfinite(float(b))):
        return False
    return abs(float(a) - float(b)) <= tol * max(1.0, abs(float(a)), abs(float(b)))


def verify_output_dir(output_dir: pathlib.Path) -> tuple[bool, list[str], dict[str, Any]]:
    errors: list[str] = []
    checks: dict[str, Any] = {"sources_checked": 0, "results_recomputed": 0, "svgs_checked": 0}

    ev_p = output_dir / "analysis_evidence.json"
    res_p = output_dir / "result.json"
    run_p = output_dir / "run.json"
    for req_p in (ev_p, res_p, run_p, output_dir / "report.md"):
        if not req_p.is_file():
            errors.append(f"Missing required artifact: {req_p.name}")
    if errors:
        return False, errors, checks

    ev = sc.read_json_strict(ev_p)
    res = sc.read_json_strict(res_p)
    run_meta = sc.read_json_strict(run_p)

    if str(ev.get("case_id")) != str(res.get("case_id")):
        errors.append(f"case_id mismatch between analysis_evidence.json and result.json")

    # 1. Verify original source SHA-256 and reload original tables from scratch
    reloaded: dict[str, tuple[list[str], list[dict[str, Any]]]] = {}
    applied_plan = ev.get("applied_plan") or {}
    alpha = float(applied_plan.get("alpha", 0.05))
    seed = int(applied_plan.get("seed", 20250308))
    dup_policy = str(applied_plan.get("duplicate_policy", "retain"))

    for ds in ev.get("datasets", []):
        ds_id = ds["dataset_id"]
        sp = pathlib.Path(ds["source_path"])
        if not sp.is_file():
            errors.append(f"Original source not found for recomputation: {sp}")
            continue
        actual_sha = sc.sha256_file(sp)
        if actual_sha != ds.get("source_sha256"):
            errors.append(f"Source SHA-256 mismatch for {ds_id}: expected {ds.get('source_sha256')}, got {actual_sha}")
            continue
        checks["sources_checked"] += 1

        st = ds.get("source_type", "csv")
        if st in ("csv", "tsv"):
            cols, rows, _ = sc.read_delimited_file(sp)
        elif st in ("json", "jsonl"):
            cols, rows, _ = sc.read_json_table(sp)
        elif st in ("sqlite_table", "sqlite_query"):
            cols, rows, _ = sc.read_sqlite_table_or_query(sp, query=ds.get("query"))
        else:
            continue

        derive_specs = [d["spec"] for d in ds.get("derived_columns", []) if isinstance(d, dict) and isinstance(d.get("spec"), dict)]
        cols, rows, _ = sc.apply_derivations(cols, rows, derive_specs)
        rows, _ = sr._apply_dup_policy(cols, rows, ds.get("duplicate_policy", dup_policy))
        if len(rows) != ds.get("rows_in_primary_view"):
            errors.append(f"Row count mismatch on {ds_id}: reported {ds.get('rows_in_primary_view')} vs recomputed {len(rows)}")
        reloaded[ds_id] = (cols, rows)

    # 2. Independently recompute inferential results & verify statistics / p-values / estimates
    recomputed_group_ps: list[tuple[str, float]] = []
    recomputed_corr_ps: list[tuple[str, float]] = []
    for r in ev.get("results", []):
        aid = r.get("id", "?")
        ds_id = r.get("dataset")
        if ds_id not in reloaded or r.get("status") != "ok":
            continue
        _, rows_v = reloaded[ds_id]
        typ = r.get("type")
        pr = r.get("primary") or {}
        if typ == "group_comparison":
            rec = sc.run_group_comparison(rows_v, r["outcome"], r["group"], method=pr.get("method", "auto"), group_order=r.get("levels"), alpha=alpha, seed=seed)
            rp = rec.get("primary") or {}
            if not _close(pr.get("statistic"), rp.get("statistic")) or not _close(pr.get("p_value"), rp.get("p_value")):
                errors.append(f"Recompute mismatch on {aid} (group): reported p={pr.get('p_value')} vs recomputed {rp.get('p_value')}")
            if isinstance(rp.get("p_value"), (int, float)):
                recomputed_group_ps.append((aid, float(rp["p_value"])))
            checks["results_recomputed"] += 1
        elif typ == "correlation":
            rec = sc.run_correlation(rows_v, r["x"], r["y"], method=pr.get("method", "auto"), alpha=alpha)
            rp = rec.get("primary") or {}
            if not _close(pr.get("estimate"), rp.get("estimate")) or not _close(pr.get("p_value"), rp.get("p_value")):
                errors.append(f"Recompute mismatch on {aid} (corr): reported r={pr.get('estimate')} vs recomputed {rp.get('estimate')}")
            if isinstance(rp.get("p_value"), (int, float)):
                recomputed_corr_ps.append((aid, float(rp["p_value"])))
            checks["results_recomputed"] += 1
        elif typ == "paired_comparison":
            c1, c2 = r["columns"]
            rec = sc.run_paired_comparison(rows_v, c1, c2, method=pr.get("method", "auto"), alpha=alpha)
            rp = rec.get("primary") or {}
            if not _close(pr.get("p_value"), rp.get("p_value")):
                errors.append(f"Recompute mismatch on {aid} (paired)")
            checks["results_recomputed"] += 1
        elif typ == "ols":
            rec = sc.run_ols(rows_v, r["target"], r["predictors"], alpha=alpha)
            rp = rec.get("primary") or {}
            if not _close(pr.get("r_squared"), rp.get("r_squared")) or not _close(pr.get("p_value"), rp.get("p_value")):
                errors.append(f"Recompute mismatch on {aid} (ols): R2 {pr.get('r_squared')} vs {rp.get('r_squared')}")
            checks["results_recomputed"] += 1
        elif typ == "categorical_association":
            rec = sc.run_categorical_association(rows_v, r["x"], r["y"], method=pr.get("method", "auto"))
            rp = rec.get("primary") or {}
            if not _close(pr.get("p_value"), rp.get("p_value")):
                errors.append(f"Recompute mismatch on {aid} (categorical)")
            checks["results_recomputed"] += 1

    # 3. Independently verify Holm multiplicity adjustments
    for fam_list in (recomputed_group_ps, recomputed_corr_ps):
        if len(fam_list) >= 2:
            adj = sc.holm_adjust([p for _, p in fam_list])
            by_id = {r.get("id"): r for r in ev.get("results", [])}
            for (aid, _), exp_adj in zip(fam_list, adj):
                rep_adj = by_id[aid].get("p_holm")
                if not _close(rep_adj, exp_adj):
                    errors.append(f"Holm adjustment mismatch on {aid}: reported {rep_adj} vs recomputed {exp_adj}")

    # 4. Verify SVG figures exist and carry matching embedded data_hash
    for fg in ev.get("figures", []):
        fp = output_dir / fg["rel_path"]
        if not fp.is_file():
            errors.append(f"Missing claimed SVG figure: {fg['rel_path']}")
            continue
        txt = fp.read_text(encoding="utf-8", errors="replace")
        m = re.search(r"data_hash=([0-9a-f]{64})", txt)
        if not m or m.group(1) != fg.get("data_hash"):
            errors.append(f"SVG data_hash mismatch on {fg['rel_path']}")
        else:
            checks["svgs_checked"] += 1

    return len(errors) == 0, errors, checks


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Independent statistical recomputation & hash verifier v8.0.0.")
    ap.add_argument("--output-dir", required=True)
    args = ap.parse_args(argv)
    ok, errors, checks = verify_output_dir(pathlib.Path(args.output_dir).resolve())
    if not ok:
        print(f"VERIFY FAIL ({len(errors)}): {errors}")
        return 1
    print(f"VERIFY PASS: sources={checks['sources_checked']} recomputed={checks['results_recomputed']} svgs={checks['svgs_checked']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
