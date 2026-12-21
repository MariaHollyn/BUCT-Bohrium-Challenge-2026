# 科研数据可视化与图注合成示例

10 条合成配方记录按用水量分为两组。散点图比较水泥用量和强度，箱线图比较组内分布。两组各有 5 条记录，箱线图叠加原始点。

从技能根目录运行 `python3 -B examples/run_demo.py ../demo-03`。示例使用[这份规格](../../assets/viz-spec-template.json)。

先打开 `output/figure_composite.png`，再到 `output/figure-captions.md` 和 `output/figure_data_summary.csv` 核对组别和中位数。`work/accessibility_audit.png` 供缩小与灰度检查。

换用实际数据时，根据工单重新核对字段、数值和交付文件。详见[使用说明](../../SKILL.md)。
