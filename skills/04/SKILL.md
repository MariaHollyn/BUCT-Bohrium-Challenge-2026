---
name: multistep-scientific-data-analysis
description: >-
  Reproducible 5-stage scientific data analysis orchestrator for CSV/TSV/JSON
  and read-only SQLite inputs. Chains immutable ingestion & row-level SQLite
  reconciliation, auditable cleaning/join/derived-column ledgers, dual-track
  parametric & non-parametric statistics with Holm correction & IQR sensitivity,
  publication SVG/PNG/PDF charts, single-source {{metric_key}} report backfill,
  and output_contract delivery verification.
license: MIT
metadata:
  version: "4.1.3"
  compatibility: "Python 3.9+ standard library with sqlite3; optional SciPy, NumPy and Matplotlib"
---

# 多步骤科研数据分析 5 阶段编排引擎（v4.1.3）

先读工单、数据字典和交付契约，明确主表粒度、辅助表联接键、独立子表问题与只读 SQL 对账口径。按 **清洗 → 联表 → 派生与统计 → 出版出图 → 单源回填与统一契约终验** 五阶段顺序编排，确保报告中每一个数字均来自 `metrics-registry.json`，杜绝手抄漂移。

## 一、标准 3 步闭环（`init` → 填写规格与模板 → `run` → `verify`）

保持 `/input` 与程序目录只读，独立设置工作目录与输出目录（预算 64 req / 900s）：

```bash
SKILL_DIR="${SKILL_DIR:-/skills/weekly-skill}"
INPUT="${INPUT:-/input}"
CASE="${CASE:-$INPUT/case.json}"
WORK="${WORK:-/app/work}"
OUT="${OUT:-/app/output}"
ENGINE="$SKILL_DIR/scripts/pipeline_engine.py"
SPEC="$WORK/pipeline-spec.json"
TPL="$WORK/report-template.md"

# 1) 只读快照全列画像、CSV-vs-SQLite 一致性核对，输出 starter 规格与早期 partial 检查点
python3 -B "$ENGINE" init --case "$CASE" --input "$INPUT" --work "$WORK" --output "$OUT"
cp "$WORK/pipeline-spec.starter.json" "$SPEC"
cp "$WORK/report-template.starter.md" "$TPL"
```

阅读 `$CASE`（确认 `case_id`、`output_contract.required_files`/`required_fields` 与允许 `status` 枚举）、`$WORK/case-brief.md`、`$WORK/data-inventory.json` 与 `$WORK/data-dictionary.starter.csv`，核实主表、辅助表、联接键与缺失码。

## 二、5 阶段编排规范与最小可执行规格（`$SPEC`）

1. **阶段 1（导入与只读 SQLite 对账）**：`primary_source` 写相对文件名（SQLite 补 `table_name` 或只读 `SELECT`/`WITH` 查询，严禁写 SQL）。需行级对账时在 `sql_queries[]` 配 `"compare_rows":{"text":["id"],"numeric":["y"]}`，汇总指标对账配 `"compare_metrics":{"avg_y":"D.y.mean"}`。
2. **阶段 2（非静默清洗、联表与派生）**：`cleaning_steps[]` 按序执行 `mark_missing` → `rename_columns` → `drop_exact_duplicates`/`drop_key_duplicates`（冲突键须明示 `keep`）→ `left_join`（显式 `on`/`columns`/`validate` 防笛卡尔积放大）→ `derive_column`（AST 安全算式）→ `flag_outliers_iqr`（优先标列而非武断删行），全量记入 `cleaning-ledger.csv` 与 `row-lineage.csv`。
3. **阶段 3（双轨统计、多重校正与敏感性）**：`analyses[]` 支持 `describe`、`group_compare`（2 组 Welch $t$ + 精确 DP Mann-Whitney $U$；≥ 3 组 Welch/One-way ANOVA + Kruskal-Wallis + Holm 事后）、`correlation`/`corr_matrix`、`ols_regression`（SE/CI/VIF/5 折 CV）、`chi_square`（2×2 自动 Fisher）。同假设族设 `family_id` 自动 Holm 校正；独立辅助表在条目中写 `source_file`。
4. **阶段 4（出版级矢量与 300-DPI 成图）**：自动为统计分析输出可编辑 SVG + 300-DPI PNG/PDF 及拼版概览图。
5. **阶段 5（单源 `{{id.col.metric:.2f}}` 回填与契约终验）**：在 `$TPL` 用 `{{D.response.mean:.2f}}`、`{{G.p_primary:.4g}}` 引用 `metrics-registry.json`（确认 0 未解析占位符）。

最小规格骨架（切勿猜字段名）：

```json
{
  "case_id": "<exact case_id from case.json>",
  "status": "answered",
  "primary_source": {"type": "file", "file": "main.csv"},
  "units": {"response": "mg/L", "dose": "mM"},
  "cleaning_steps": [
    {"op": "mark_missing", "tokens_by_column": {"response": ["-999", "NA"]}},
    {"op": "left_join", "file": "meta.csv", "on": ["sample_id"], "columns": ["group"], "validate": "many_to_one", "allow_unmatched": false},
    {"op": "derive_column", "column": "resp_norm", "expr": "response / 100", "unit": "ratio"},
    {"op": "flag_outliers_iqr", "columns": ["response"], "k": 1.5, "note": "Keep for primary; run sensitivity."}
  ],
  "sql_queries": [],
  "analyses": [
    {"id": "D", "type": "describe", "columns": ["dose", "response", "resp_norm"]},
    {"id": "G", "type": "group_compare", "group_col": "group", "value_col": "response", "family_id": "primary"},
    {"id": "C", "type": "correlation", "x_col": "dose", "y_col": "response", "primary_test": "spearman", "family_id": "primary"}
  ],
  "contract_fields": {},
  "file_map": {}
}
```

详尽字段与统计口径见 [assets/pipeline-template.json](assets/pipeline-template.json)、[references/stats-and-cleaning-rules.md](references/stats-and-cleaning-rules.md) 与 [references/domain-rules.md](references/domain-rules.md)。

## 三、一键执行流水线与独立终验（`run` + `verify`）

```bash
# 2) 运行 5 阶段流水线、生成图表、回填报告并产出复现脚本
python3 -B "$ENGINE" run --case "$CASE" --input "$INPUT" --work "$WORK" --output "$OUT" \
  --spec "$SPEC" --report-template "$TPL"

# 3) 独立核验输入不可变性、产出完整性与交付哈希
python3 -B "$OUT/verify_delivery.py" --input-dir "$INPUT" --report "$WORK/delivery-review.json"
```

## 四、`output_contract` 合规与交付清点

- **零缝隙契约适配**：`result.json` 自动锁定 `$CASE` 的 `case_id`、`status` 枚举与常见别名（`pipeline_steps`、`sqlite_audit_queries`、`metrics_reconciled`、`summary`、`artifacts`）；自定义 `required_fields` 写入 `contract_fields`（或 `result_extra`）；自定义 `required_files` 自动适配常见别名（`cleaned_table.csv`/`report.md`/`statistical-results.csv`）并支持 `file_map` 任意定向映射，彻底消除未替换检查点与 `{{...}}` 未解析占位符。
- **软告警与硬故障分离**：当主要清洗、统计、图表与报告均成功且满足 `output_contract` 时，次要常量列/样本不足、相似列名解析、多余单位定义等软提醒保留在 `warnings[]`，不再误将完成交付降级为 `partial`；仅当空表、清洗步骤出错、零成功分析、未解析回填键或缺失必交件时才标记 `partial`。
- **交付抽检**：核对 `stage-checkpoints.json`、`validation.json`（`valid=true`）、`report-bindings.csv`、`metrics-registry.json` 与 `analysis-report.md`。
