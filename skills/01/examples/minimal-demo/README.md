# 科研转录表清洗与质控合成示例

合成水质表有 7 条转录记录。字典允许把 S-001 和 s 001 视为同一标识，按完整度合并后得到 6 行。500 ug/L 换算为 0.5 mg/L，实测 0 保留，pH 16.8 带越界标记。

从技能根目录运行 `python3 -B examples/run_demo.py ../demo-01`。示例使用[这份规格](../../assets/clean-spec-template.json)。

在 `output/cleaned/published_aggregate_cleaned.csv` 查看 S-003 至 S-006，再用 `output/record-map.csv` 找到前两行的去向。`replay/` 中的清洗表和审计记录应与初次输出一致。

换用实际数据时，根据工单重新核对字段、数值和交付文件。详见[使用说明](../../SKILL.md)。
