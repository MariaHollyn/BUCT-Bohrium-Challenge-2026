---
name: scientific-data-cleaner
description: >-
  Deterministic scientific table cleaning & cell-level QC engine (CSV/TSV).
  Repairs UTF-8/UTF-16/BOM/zero-width/full-width/scientific-notation faults,
  separates true zero from missing/sentinel/ND/<LOD without silent imputation,
  handles reversible Decimal SI units & interval/± affine conversions, resolves
  duplicate keys order-independently with row lineage, and verifies contracts.
license: MIT
metadata:
  version: "6.0.0"
  compatibility: "Python 3.9+ standard library"
---

# 科研数据清洗与单元格级质控引擎（v6.0.0）

先读 `case.json`、数据字典与清洗工单，明确数据属于**已发表论文汇总转录表**还是**独立原始实验记录**。所有规则声明式驱动，每行与每个异常单元格均可回溯原值、规则编号与去重去向，绝不静默插补。

## 一、标准 3 步闭环（`init` → 精修规格 → `build` → `verify`）

保持 `/input` 与技能目录只读，独立设置工作目录与输出目录（预算 64 req / 900s）：

```bash
SKILL_DIR="${SKILL_DIR:-/skills/weekly-skill}"
INPUT="${INPUT:-/input}"
CASE="${CASE:-$INPUT/case.json}"
WORK="${WORK:-/app/work}"
OUT="${OUT:-/app/output}"
ENGINE="$SKILL_DIR/scripts/clean_engine.py"
SPEC="$WORK/clean-spec.json"

# 1) 只读画像（UTF-8/UTF-16 BOM/零宽/全角/长ID/重复键），并写早期 partial 检查点
python3 -B "$ENGINE" init --case "$CASE" --input "$INPUT" --work "$WORK" --output "$OUT"
cp "$WORK/clean-spec.starter.json" "$SPEC"

# 2) 执行声明式清洗、行/单元格对账、生成质量报告与复现脚本
python3 -B "$ENGINE" build --case "$CASE" --input "$INPUT" --work "$WORK" --output "$OUT" \
  --spec "$SPEC" --index "$WORK/material-index.json"

# 3) 独立核验输入不可变性、产出清单与交付哈希
python3 -B "$OUT/verify_delivery.py" --input-dir "$INPUT" --report "$WORK/delivery-review.json"
```

执行 `init` 后，阅读 `$CASE`（`case_id`、`output_contract`、`status` 枚举）、`$WORK/profile-summary.md` 与 `$WORK/corpus-digest.md`，精修 `$SPEC`（切勿盲用 starter）。详细字段模板见 [assets/clean-spec-template.json](assets/clean-spec-template.json) 与 [references/domain-rules.md](references/domain-rules.md)。

## 二、核心清洗铁律（`$SPEC`）

1. **五态分离与零值守卫（零静默插补）**：实测零（`0`/`0.0`/`0 mW`）保留为真实数值——即使 `sentinel_values`/`missing_codes` 误列零，未显式声明 `"documented_zero_code": true` 时绝不抹零；空白记 `missing_entry`，确认无效码记 `invalid_sentinel`，未检出记 `not_detected`，截尾限（`< 0.50 mg/L` / `> 100`）记 `below_LOD`/`above_ULOQ`（配 `"preserve_censored_bound": true` 保留换算边界列 `*_bound`）；越界保留原值并标 `OUT_OF_BOUNDS`。
2. **可逆十进制 SI 换算、区间与不确定度保真**：`mW` ≠ `MW` 严格区分大小写；支持排版科学计数法（`1.20×10⁻³ mW`）、保留 `m²`/`cm⁻²` 单位幂次、可选 `"preserve_trailing_zeros": true` 及有理数逆运算校验；区间（`10 – 20`）与不确定度（`12.4 ± 0.8`）保留双分量不塌缩中点，仿射偏移仅作用于区间端点、绝不加到 `±` 误差宽度；行内单位与 `unit_column` 冲突标 `UNIT_CONFLICT` 并保留原值。
3. **顺序无关主键去重与长 ID/前导零保护**：`>=16` 位整数 ID、前导零编码（`000` ≠ `0`）与主键列设 `identifier_or_text`；缺失或哨兵主键行永不合并；`dedup_policy` 支持 `most_complete`（内容确定性平局裁决，反转行序结果一致）、`authority`（配 `authority_column`/`authority_order`）、`consistent_superset`、`hold`（冲突行全部标 `UNRESOLVED_DUPLICATE_CONFLICT` 保留、绝不伪造拼接行）及 `key_aliases`/`key_rules`，全量落盘至 `record-map.csv` 与 `cleaning-audit-log.csv`。
4. **日期与损坏文件隔离**：无歧义日期转 ISO `YYYY-MM-DD`，月日歧义保留原文并标 `AMBIGUOUS_DATE`；不可读/损坏文件记入 `exceptions[]`，绝不编造数据。

## 三、`output_contract` 合规与交付核对

- **精确契约映射**：`result.json` 自动锁定 `case_id` 与 `status` 枚举；自定义 `required_fields` 写入 `contract_fields`（或 `result_extra`）；单表自动镜像 `cleaned_table.csv`/`cleaned.csv` 与 `cleaning-audit-log.json`，其余自定义文件用 `file_map` 定向映射。
- **软告警与硬失败分离**：保留的歧义单元（`AMBIGUOUS_DATE`/`UNIT_CONFLICT`/`UNRESOLVED_DUPLICATE_CONFLICT`/`[zero_sentinel_guard]`）仅记入 `warnings[]` 与报告，不降级 `status`；仅未处理表、缺失必交件、行对账失败或契约非法时标记 `partial`。
- **交付抽检**：核对 `validation.json`（`passed=true`）、`record-map.csv`（`rows_raw - dedup_removed == rows_cleaned`）、`quality-summary.json`、`cleaned/` 与 `data-quality-report.md`；可用 `reproduce_clean.py --rebuild-dir` 独立重算复核。
