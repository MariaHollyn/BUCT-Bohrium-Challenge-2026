# 多步骤科研数据分析（v4.1.3）

## 好任务

围绕多表/SQLite 科研分析工单，清晰界定主表粒度、联表基数、独立子表分析、单源数值回填与 `output_contract` 交付要求，做到从原始数据到最终报告全程可溯源、可复跑。

## 好作品

通过 5 阶段确定性编排引擎打通全链路：
1. **只读摄入与对账**：登记输入 SHA-256、只读 URI 访问 SQLite，支持 `compare_rows` 逐行核对与 `compare_metrics` 指标核对；
2. **非静默清洗、联表与派生**：记录 `cleaning-ledger.csv`、`row-lineage.csv` 与 `join-audit.json`，AST 白名单派生新列，IQR 异常值优先标列并保留敏感性复算；
3. **双轨统计与多重校正**：参数与非参数并行输出，按 `family_id` 统一 Holm 校正；
4. **出版级矢量与 300-DPI 成图**：同步输出可编辑 SVG、300-DPI PNG/PDF 及拼版概览图；
5. **单源回填与契约终验**：报告数字 100% 从 `metrics-registry.json` 通过 `{{id.col.metric:.2f}}` 回填，支持 `contract_fields`/`result_extra`/`file_map` 对齐任意 `output_contract`。

## 好效果

按指定的 Spearman 方法报告主检验结果，允许通过 primary_test 明确覆盖。

本地合成用例对比（v4.1.0 与本修订版）

五对单调非线性观测。metrics-registry.json 的主检验 p 从误用的 0.0031090131 改为双侧精确置换 2/120；analysis-samples.csv 回读 spearman 和显式覆盖的 pearson。

回归用例为 `test_spearman_alias_preserves_primary_test_and_explicit_override`。在本目录执行 `python -B -m unittest discover -s tests -v` 可复核。以上仅为本地验证，平台固定案例由组织方独立评测。
