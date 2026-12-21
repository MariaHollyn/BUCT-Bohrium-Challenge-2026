---
name: statistical-analysis-interpreter
description: Evidence-first statistical analysis and scientific interpretation for messy CSV/TSV/JSON/read-only-SQLite research tables. Audits missing values, invalid numeric strings, exact duplicates, and outliers across four separate ledgers; supports explicit analysis plans, derived columns, assumption-aware 12-method inference with raw-unit CIs, effect sizes, Holm multiplicity control, OLS HC3/Cook's D/RESET-2 diagnostics, reproducible SVG evidence, independent source recomputation, and atomic output_contract finalization.
license: MIT
metadata:
  version: "8.0.0"
  compatibility: "Python 3.9+ stdlib only (auto-uses numpy/scipy when installed)"
---

# Statistical Analysis & Evidence-First Interpretation (v8.0)

> Execution budget: **64 requests / 900 s / 16,384 tokens**. Read actual `/input/case.json`, `/input/task.md`, data dictionaries, and tables first; never substitute remembered values from named datasets (e.g., Concrete, Iris, Wine) or assume column units/semantics from labels.

## Non-Negotiable Rules
1. **Compute, never invent**: Every reported statistic must come from executing code on the supplied inputs. Never fill missing/invalid values with zero or silently drop outliers.
2. **Respect design and estimand**: `auto_exploratory` is an exploratory screen. When `task.md` or `case.json` asks a specific question, method, subgroup, derived variable, or multiplicity family, declare it in `/app/work/plan.json` BEFORE running confirmatory inference. Never select a method to chase a smaller p-value.
3. **Four separate quality ledgers**: Track missing cells, invalid numeric strings, exact duplicate groups (`duplicate_policy` defaults to `retain`; use `drop_exact` only when justified—an identical feature row is not automatically a duplicate subject), and Tukey/Modified-Z outliers (`flag_and_retain`) independently. When exact duplicates exist under `retain`, inspect `duplicate_sensitivity` alongside primary results.
4. **Effect magnitude + uncertainty + guarded wording**: Always report raw-unit estimates with `(1-alpha)` CI, compatible effect size + direction, exact test statistic, df, raw and Holm-adjusted p-values, and unverified assumptions (especially row independence). Distinguish statistical evidence from practical significance or causation; non-significance is NOT equivalence; a 95% CI for a mean is NOT a 95% individual range; rank tests assess stochastic ordering, not automatically medians.
5. **Read-only SQLite boundary**: Only single read-only `SELECT` / `WITH` or allow-listed schema `PRAGMA` (`table_info`, `table_list`, `index_list`, `foreign_key_list`, `database_list`) under `mode=ro` + `query_only=ON` + SQLite authorizer; record exact query and source SHA-256.
6. **Complete `output_contract` atomically**: Final `/app/output/result.json` must contain the exact `case_id` and every original top-level `output_contract` field with honest `status`, `sources`, `uncertainty`, `change_record`, and `artifacts`.

---

## 4-Command Closed-Loop Workflow

```bash
S=/skills/weekly-skill/scripts
mkdir -p /app/work /app/output

# 1) Read-only discovery of CSV/TSV/JSON/SQLite tables, schemas & output_contract
python3 -B "$S/stat_runner.py" inspect --input /input --case /input/case.json --out /app/work/inventory.json

# 2) Run analysis (auto-compiles case.json analysis_plan/derive if present, else disclosed auto_exploratory)
python3 -B "$S/stat_runner.py" analyze --input /input --case /input/case.json \
  --out /app/output --work /app/work --seed 20250308
```

Open `/app/output/result.json` and `/app/output/report.md`. If `task.md` specifies explicit research questions, derived bins/ratios/expressions, group order, custom SQLite `SELECT`, or predeclared methods not already in `case.json`, write `/app/work/plan.json` and rerun Step 2 with `--plan /app/work/plan.json`.

### Predeclared Method & `plan.json` Reference (12 Supported Methods)

| Research question / design | `type` | `method` options | Primary estimate, effect & key boundary |
|---|---|---|---|
| 2 independent numeric groups | `group_comparison` | `auto`, `welch_t`, `student_t`, `mann_whitney` | Mean diff + Welch/pooled CI + Hedges' g; or HL shift + rank-biserial r (not auto median test) |
| >=3 independent numeric groups | `group_comparison` | `auto`, `anova`, `welch_anova`, `kruskal` | F/H, eta²/epsilon², automatic Holm-adjusted pairwise post-hocs (`posthoc.csv`) |
| Paired measurements on same subjects | `paired_comparison` | `auto`, `paired_t`, `wilcoxon` | Mean/median diff (`col1 - col2`), Cohen's dz / matched rank-biserial (only for true pairing) |
| Numeric–numeric association | `correlation` | `auto`, `pearson`, `spearman` | r / rho + Fisher-z CI, p + Holm family adjustment (association != causation) |
| Categorical contingency table | `categorical_association` | `auto`, `chi_square`, `fisher` | Pearson chi² + Cramér's V (expected cell check); exact Fisher + Woolf OR CI (2x2 only; >2x2 rejected) |
| Linear regression (simple or multivariable) | `ols` | `ols` | R²/adj-R², OLS & HC3 robust SE/CI, residual Shapiro, Cook's D > 4/n refit sensitivity, Ramsey RESET-2 |

Optional `plan.json` keys: `cleaning: {"duplicate_policy": "retain"|"drop_exact"}`, `datasets: {"<id>": {"duplicate_policy": "..."}}`, `column_roles: {"col": "categorical_coded"|"numeric"|"identifier"}`, `sql: "SELECT ..."`, `group_order: [...]`, `derive: [{"name": "...", "type": "bin"|"ratio"|"expr", ...}]`. See [references/methods-and-contract.md](./references/methods-and-contract.md) for full schema and unsupported-method escalation rules.

### Step 3 — Independent Recomputation & Hash Verification
```bash
python3 -B "$S/verify_recompute.py" --output-dir /app/output
```
Independently re-reads the original input files/SQLite DB, checks source SHA-256, recomputes row counts, statistics, p-values, Holm adjustments, and verifies every SVG's embedded `data_hash`.

### Step 4 — Atomic `output_contract` Finalization & Validation
Check `output_contract.needs_agent_mapping` and `contract_validation.valid` in `/app/output/result.json`. If any task-specific contract field needs custom mapping (never hand-type statistics—extract programmatically from `analysis_evidence.json`), write `/app/work/contract_values.json` and run:
```bash
python3 -B "$S/stat_runner.py" finalize --case /input/case.json \
  --canonical /app/output/result.json --values /app/work/contract_values.json --out /app/output/result.json
python3 -B "$S/stat_runner.py" validate-output --case /input/case.json --result /app/output/result.json
```
*(If `contract_validation.valid` is already `true` and all auto-mapped meanings match the task, run `validate-output` directly.)*

## Deliverables & Honest Limits
- `/app/output/` contains `result.json`, `analysis_evidence.json`, `report.md`, `cleaned.csv`, `row_quality.csv`, `raw_snapshot.csv`, `descriptives.csv`, `posthoc.csv` (when k>=3), `assumptions.json`, `run.json`, `reproduce.py`, and `figures/*.svg`.
- **Unsupported out-of-the-box**: mixed/longitudinal models, survival analysis, equivalence/TOST, multiple imputation, mediation, causal identification. Never silently substitute a routine test—state the boundary honestly or run an explicitly audited supplementary script when libraries permit.
