# 本地修订说明

## 4.1.0

- 解耦软性提示与硬性流水线故障：当主表清洗、主要分析、图表与报告均成功且无缺失必交件/未解析占位符时，次要常量列/样本不足、相似度列名解析、额外未用单位条目或可选 SQL 提醒仅留存 `warnings[]`，不再误将完整交付降级为 `partial` 或阻断 `verify_delivery.py`。
- 新增 `contract_fields` / `result_extra` 顶层字段映射、`file_map` 定向文件映射及常见规范交付文件名安全别名，并在 `core_guardrails` 中增强 JSON Schema `properties` 与扁平 `required_fields` 双模式自动回填。
- 升级 `SKILL.md` 明确 5 阶段编排顺序、最小工作规格与 `output_contract` 验收清单，并补充软告警与自定义契约单测。

## 独立数据与核对

在 sql_queries 中用 compare_metrics 将单行查询的列名映射到指标键，例如 {"n":"n_rows_raw","avg_y":"D.y.mean"}。查 metric-reconciliation.json 逐项核实，分组查询只展示。独立分析可用 source_file 或 independent_file，按 analysis-inputs.json 复核各自样本量和哈希。主表联接失败时，依赖该表的分析挂起。敏感性表区分完整观测与去除标记后的样本量。

## 3.4.0

在 `compare_metrics` 逐列对应单行 SQL 结果和指标键。空值或多行保留待核状态。联表遇到重复键时，仍可从独立来源执行不依赖主表的统计。

## 3.4.1

明细查询声明 compare_rows 后，即使行数和均值一致，也能在完整结果中定位错配。核对 metric-reconciliation.json 的差异条数及主表记录序号。
