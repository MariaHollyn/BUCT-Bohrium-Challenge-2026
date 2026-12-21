# 科研数据可视化与图注

版本 4.0.0 · MIT

从 CSV、TSV、JSON 或只读 SQLite 绘制出版级科研图。按研究设计选择趋势、配对、分布、柱形和相关热图，保留有效样本数、单位、误差定义、实测零与密集缺口追踪、双语图注、无障碍模拟审计及可重画脚本。

## 本地试用

在技能根目录运行。末项填写一个新的或空的外部目录。Windows 可将 `python3` 换成 `python`。

```bash
python3 -B examples/run_demo.py ../demo-03
```

合成混凝土表有 10 行，包含抗压强度、水泥用量与水胶比分组。脚本输出可编辑 SVG、矢量 PDF、300-DPI PNG、联图 `figure_composite.png`、`figure_data_summary.csv` 与 `accessibility-audit.json`。

运行环境为 Python 3.9+ with Matplotlib and Pillow（可选 SciPy）。

## 使用自己的材料

按照 [SKILL.md](SKILL.md) 初始化并编辑本次规格。可对照[规格示例](assets/viz-spec-template.json)和[字段说明](references/domain-rules.md)填写。

- [复核指南](REVIEWER_GUIDE.md)介绍从哪一份结果开始看。
- [测试说明](benchmarks/BENCHMARK.md)列出回归与专项检查命令。
- [任务与交付](SUBMISSION.md)说明适用范围与使用价值。

## v4.0.0 升级亮点

- 修复 `validation.json` 缺少显式 `passed` 键导致任意非致命告警被 `core_guardrails` 误判为 `partial`/`FAIL` 的核心缺陷：只要成功渲染图件且满足输出契约，软告警留存 `warnings[]`，不再误降级交付状态。
- 新增 `file_map` 与 `contract_fields`/`result_extra` 映射，轻松满足自定义 `output_contract` 文件名与字段要求。
- 完整保留 44 组合密集双因子柱图 `empty_cell` 追踪、实测零保护、双语图注、SQLite 数值分组序、300-DPI PNG+PDF+SVG 与 CVD/灰度多联无障碍审计。
