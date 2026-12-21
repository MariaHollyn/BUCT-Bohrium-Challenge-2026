# 多步骤科研数据分析复核指南

在技能根目录执行下列命令。它会新建示例目录、生成交付物并运行校验。

```bash
python3 -B examples/run_demo.py ../review-04
```

## 从成品回到输入

合成剂量表共 15 行。两条对照组记录的数值相同，缺少试件编号，示例保留两行。响应值 45 被标记，主分析仍使用全部观察，另列敏感性结果。

在 `output/analysis-report.md` 核对平均响应 17.11，再从 `output/report-bindings.csv` 找到全精度来源。查看等级相关和组间比较各自的分析分母。

- 先看 `stage-checkpoints.json`，用 `row-lineage.csv`、`cleaning-ledger.csv` 和 `join-audit.json` 核对删行、重键、未匹配和未使用的右表记录。
- 逐项比较 `analysis-samples.csv`、`descriptive-summary.csv`、`stats-summary.csv` 和 `sensitivity-summary.csv`。查看 `data-dictionary.csv` 中派生字段及联表字段的单位。
- 从 `analysis-report.md` 抽取一个数，在 `report-bindings.csv` 找到键、精度和来源值，再查 `metrics-registry.json`。复跑脚本会逐份比较分析产物。

## 换一组条件再检查

让右表同一个键出现两次，再核对左表行数和验证状态。检查强相关是否列为统计发现，以及无法估计的分析是否从已完成项中排除。

在工作副本中改动输入后重新初始化。改动规格后重新构建。最后检查 `validation.json` 与 `run-manifest.json`，再用 [SKILL.md](SKILL.md) 的独立命令复核。

文件校验能确认本次记录的输入和产物是否变化。研究设计、来源选择及结论范围还需结合原文和任务判断。

## 边界复核

保留 27 条记录，只改变数据库中一个值，检查行数相符、均值冲突。另用含重复键的联表核查独立数据的分母与文件摘要。
