---
name: research-data-visualizer
description: >-
  Publication-grade scientific data visualization engine for CSV/TSV/JSON and
  read-only SQLite inputs. Automates exact-N provenance, Okabe-Ito colorblind-safe
  & grayscale encoding, zero-baseline bars, explicit error bars (SD/SE/95% CI/IQR),
  dense multi-factor gap tracking, editable SVG + vector PDF + 300-DPI PNG export,
  CVD/grayscale audit, bilingual captions, and output_contract verification.
license: MIT
metadata:
  version: "4.0.0"
  compatibility: "Python 3.9+ with Matplotlib and Pillow for full rendering; optional SciPy"
---

# 科研数据可视化与出版级图注引擎（v4.0）

先明确每幅图要回答的科学问题和读者对比维度。严格区分独立观测、同对象配对重复测量、同日技术重复与已汇总统计量，再选定图型、坐标尺度、不确定性定义与无障碍编码，保证所有绘图数值可回溯至 `/input` 源表。

## 一、标准 3 步闭环（`init` → 填写规格 → `build` → `verify`）

保持 `/input` 与程序目录只读，独立设置工作目录与输出目录（预算 64 req / 900s）：

```bash
SKILL_DIR="${SKILL_DIR:-/skills/weekly-skill}"
INPUT="${INPUT:-/input}"
CASE="${CASE:-$INPUT/case.json}"
WORK="${WORK:-/app/work}"
OUT="${OUT:-/app/output}"
ENGINE="$SKILL_DIR/scripts/viz_engine.py"
SPEC="$WORK/viz-spec.json"

# 1) 只读画像 CSV/TSV/JSON/SQLite，生成 32 KB 摘要、starter 规格与早期 partial 检查点
python3 -B "$ENGINE" init --case "$CASE" --input "$INPUT" --work "$WORK" --output "$OUT"
cp "$WORK/viz-spec.starter.json" "$SPEC"
```

阅读 `$CASE`（核对 `case_id`、`output_contract.required_files`/`required_fields` 与允许 `status` 枚举）、`$WORK/data-profile.json` 和 `$WORK/corpus-digest.md`，核实表名、精确源行数、单位、缺失码、日期列与分组顺序。

## 二、编写最小可执行规格（`$SPEC`）

基于 starter 精修，可直接参考以下最小骨架（切勿猜字段名）：

```json
{
  "case_id": "<exact case_id from case.json>",
  "status": "answered",
  "executive_summary": "Concise overview of plotted variables, sample sizes, and design choices.",
  "cleaning_rules": [{"rule_id": "V1", "policy": "Retain all source rows; plot complete valid observations per panel."}],
  "charts": [
    {
      "chart_id": "Fig1",
      "chart_type": "scatter",
      "source_rel": "data.csv",
      "reported_n": 24,
      "title": "Response vs. Dose by Group",
      "x_col": "dose",
      "y_col": "response",
      "group_col": "group",
      "group_order": ["Control", "Treated"],
      "x_label": "Dose (mg/L)",
      "y_label": "Response (a.u.)",
      "show_trendline": true,
      "figure_caption": "Each marker represents one independent sample (n=24); color and shape encode group.",
      "selection_rationale": "Scatter with OLS trendline exposes dose-response linearity and subgroup spread."
    },
    {
      "chart_id": "Fig2",
      "chart_type": "bar_with_error",
      "source_rel": "data.csv",
      "reported_n": 24,
      "title": "Group Comparison with 95% CI",
      "x_col": "group",
      "y_col": "response",
      "x_label": "Group",
      "y_label": "Response (a.u.)",
      "error_bar_definition": "ci95",
      "truncated_baseline": false,
      "show_points": true,
      "group_inference": true,
      "figure_caption": "Bars show group means from y=0 with 95% CI error bars and overlaid individual observations."
    }
  ],
  "exceptions": [],
  "contract_fields": {},
  "file_map": {}
}
```

### 核心可视化编码与防错铁律
1. **图型匹配研究设计**：相关用 `scatter`（自动 OLS + 95% CI 阴影带 + 避让角注）；分布用 `box`/`violin`/`histogram`（小样本加 `show_points: true`）；时间/剂量趋势用 `line`（ISO 日期轴自动按真实间隔绘制，共用采样日程设 `shared_x: true` 在缺测处留断点；重复 `x` 声明 `replicates: "mean"|"median"`）；同对象前后测用 `paired`（填 `pair_id` + `group_order`）；相关矩阵用 `heatmap_corr`（2–18 列，输出 `correlation-cells.csv` 与逐格 WCAG 对比度）。SQLite 表须补 `table_name`。
2. **诚实基线、实测零与密集缺口追踪**：柱状图强制 `y=0` 基线（`truncated_baseline: false`）；误差定义明确标 `ci95`/`sd`/`se`/`iqr`/`none`（`n=1` 不画区间）。双因子柱形图严格区分**实测零**、未观测组合（`unobserved`）与无有效值组合（`no_valid_value`）：≤ 36 组合逐格标 `NA`，> 36 组合不挤字并在图注引导查阅 `figure_data_summary.csv` 中 `detail_kind=empty_cell`。
3. **可编辑出版导出与双通道无障碍**：锁定 `svg.fonttype='none'` 与 `pdf.fonttype=42`，同步导出 `.svg` + `.pdf` + 300-DPI `.png`、`figure_composite.png`、`accessibility-audit.json`（含灰度与 CVD 模拟预览）及可独立复画脚本 `plot_repro.py`。详尽参数见 [assets/viz-spec-template.json](assets/viz-spec-template.json) 与 [references/domain-rules.md](references/domain-rules.md)。

## 三、渲染出图与独立终验（`build` + `verify`）

```bash
# 2) 渲染全部出版图件、图注、绘图数据摘要与无障碍审计
python3 -B "$ENGINE" build --case "$CASE" --input "$INPUT" --work "$WORK" --output "$OUT" \
  --spec "$SPEC" --index "$WORK/material-index.json"

# 3) 独立核验输入不可变性、交付哈希与图件完整性
python3 -B "$OUT/verify_delivery.py" --input-dir "$INPUT" --with-domain --report "$WORK/delivery-review.json"
```

## 四、`output_contract` 合规与交付清点

- **契约精准对齐**：`result.json` 自动锁定 `$CASE` 的 `case_id` 与 `status` 枚举；若 `required_files` 包含 `figures/` 前缀或预览页/下划线名（`accessibility_audit.json`），引擎自动镜像；其余自定义文件名通过 `file_map`（如 `{"fig1.png": "Fig1.png"}`）生成，自定义顶层字段通过 `contract_fields`（或 `result_extra`）填入，杜绝未替换检查点。
- **软告警与硬失败分离**：叙述性提示、可选元信息告警记入 `warnings[]`，不误将已成功出图的有效交付降级为 `partial`；仅当零图件渲染成功、缺失必交文件或契约校验失败时标记 `partial`。
- **目视与数据核验**：复查 `figure_composite.png`、单图 PNG/PDF、`figure_data_summary.csv`、`figure-captions.md` 与 `validation.json`（`passed=true`）。
