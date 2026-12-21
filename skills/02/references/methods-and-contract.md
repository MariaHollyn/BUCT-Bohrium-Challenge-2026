# Methods, Plan Schema & Output Contract Reference (v8.0)

## 1. Full `plan.json` Schema
```json
{
  "seed": 20250308,
  "alpha": 0.05,
  "cleaning": {
    "duplicate_policy": "retain",
    "outlier_policy": "flag_and_retain"
  },
  "column_roles": {
    "cultivar": "categorical_coded",
    "sample_id": "identifier"
  },
  "derive": [
    {"name": "age_bin", "type": "bin", "source": "age_days", "edges": [0, 14, 28, 365], "labels": ["<=14d", "15-28d", ">28d"]},
    {"name": "water_cement_ratio", "type": "ratio", "numerator": "water", "denominator": "cement"},
    {"name": "binder_total", "type": "expr", "expr": "cement + slag + fly_ash"}
  ],
  "sql": "SELECT * FROM measurements",
  "analyses": [
    {"id": "A01", "type": "group_comparison", "dataset": "data", "outcome": "strength", "group": "age_bin", "method": "auto", "group_order": ["<=14d", "15-28d", ">28d"], "question": "Does strength differ across curing age bins?"},
    {"id": "A02", "type": "paired_comparison", "columns": ["pre", "post"], "method": "auto"},
    {"id": "A03", "type": "correlation", "x": "water_cement_ratio", "y": "strength", "method": "spearman"},
    {"id": "A04", "type": "categorical_association", "x": "arm", "y": "responder", "method": "auto"},
    {"id": "A05", "type": "ols", "target": "strength", "predictors": ["cement", "water", "age_days"]}
  ]
}
```

## 2. Diagnostic & Multiplicity Rules
- **Normality**: Shapiro-Wilk (`3 <= n <= 5000`); outside range marked `not_run` with reason. Never use diagnostic tests to pick whichever method gives the smallest inferential p-value.
- **Variance Homogeneity**: Brown-Forsythe Levene (centered at median).
- **Multiplicity**: Within any k >= 3 omnibus group comparison, pairwise post-hocs (`posthoc.csv`) apply Holm-Bonferroni correction. Across multiple group comparisons or multiple correlations in the same run, family-wise Holm adjustment is applied and reported alongside raw p-values.
- **OLS Diagnostics**: Classical OLS SE/CI plus HC3 heteroscedasticity-consistent SE/CI, residual normality diagnostic, Cook's D > `4/n` influential-point refit sensitivity, and Ramsey RESET-2 nonlinearity check.

## 3. Output Contract Finalization (`contract_values.json`)
When `/input/case.json` defines domain-specific keys not auto-mapped (check `output_contract.needs_agent_mapping` in `result.json`), pull exact computed values programmatically from `/app/output/analysis_evidence.json` into `/app/work/contract_values.json`:
```json
{
  "primary_conclusion": "Extracted from analysis_evidence.json without hand-typing",
  "target_metric_ci": [1.23, 4.56]
}
```
Then run `stat_runner.py finalize` and `stat_runner.py validate-output`. If an input is missing or an assumption/design blocks computation, keep `"status": "partial"` or `"insufficient_evidence"`, place `null`/`[]` in uncomputable fields, and explain precisely in `uncertainty`.

## 4. Escalation When Task Needs Beyond Built-In Methods
If a case explicitly asks for equivalence/TOST, survival analysis, mixed-effects modeling, mediation, multiple imputation, or stratified/Simpson's-paradox subgroup analysis:
1. Run `stat_runner.py analyze` first for full provenance, 4-ledger audit, and descriptive evidence.
2. State clearly which aspect is outside the built-in 12 methods; if installed scientific libraries support the exact requested model, run a clean supplementary script in `/app/work`, verify numbers, save outputs under `/app/output`, and bind them via `finalize --values`.
