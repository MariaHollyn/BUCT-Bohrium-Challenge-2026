# 多步骤科研数据分析

版本 4.1.3 · MIT

把科研表格的只读摄入、行级 SQLite 对账、声明式清洗/联表/派生、双轨参数与非参数统计、出版级出图与单源 `{{metric_key}}` 报告回填串成完整可复查的 5 阶段流水线。

## 本地试用

在技能根目录运行。末项填写一个新的或空的外部目录。Windows 可将 `python3` 换成 `python`。

```bash
python3 -B examples/run_demo.py ../demo-04
```

合成示例包含 15 行剂量-响应测量记录。脚本完成 IQR 异常值标记、描述统计、Spearman 相关与组间比较，并回填报告且独立复跑比对产物一致。

运行环境为 Python 3.9+ standard library with sqlite3（可选 SciPy、NumPy 与 Matplotlib）。

## 使用自己的材料

按照 [SKILL.md](SKILL.md) 初始化、编辑规格与报告模板并执行 5 阶段流水线。可对照[规格示例](assets/pipeline-template.json)和[口径说明](references/stats-and-cleaning-rules.md)填写。

- [复核指南](REVIEWER_GUIDE.md)介绍从哪一份结果开始看。
- [测试说明](benchmarks/BENCHMARK.md)列出回归与专项检查命令。
- [任务与交付](SUBMISSION.md)说明适用范围与使用价值。

## v4.1.3 升级亮点

- 将非致命软告警（次要常量列/样本不足、自动相似度列名解析、额外未用单位条目、可选 SQL 提示）与硬性流水线故障彻底分离：主分析/表/图/报告成功且满足契约时，结果保持完成态（`answered`/`completed`），不再误降级为 `partial`。
- 新增 `contract_fields` / `result_extra`、`file_map` 与安全规范文件名别名映射，并在 `core_guardrails` 中增强 JSON Schema 与扁平契约双通道自适应填充。
- 完整保留 `compare_rows` 行级 SQLite 对账、`compare_metrics`、`metrics-registry.json` 与 `{{id.col.metric:.2f}}` 单源回填及可搬迁 `reproduce_pipeline.py`。

## 4.1.3 修订说明

按指定的 Spearman 方法报告主检验结果，允许通过 primary_test 明确覆盖。

本版从 Research Skill Contributors 发布的 MIT 许可 v4.1.0 独立修订，保留 [许可证](LICENSE.txt)。复测方法与边界见 [提交说明](SUBMISSION.md)。
