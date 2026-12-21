# 字典、量值与记录去向

## 先确定一行的含义

工单、数据字典和源表脚注共同决定单位、主键和缺失码。记录来源是论文汇总、转录记录还是独立试件。对照列名与原始字符，区分编号 000、文字类别 NA、空单元格和测量零。

`table_rules` 的每个对象说明一张表。`table_rel` 与输入目录相对，`output_name` 在清洗子目录中唯一。`column_rename_map` 指向新列名，`primary_key_columns` 和 `unit_column` 均引用原列。两个字段互换名称时，以原名绑定各自的规则。

## 按列记录量值

下面一列把摄氏温度换算为开尔文。换算顺序为测量值乘 `factor` 再加 `offset`。只有乘法时可以直接填写系数。原值为 0 °C 时结果为 273.15 K。

```json
{
  "column": "temperature",
  "role": "numeric_metric",
  "unit_column": "temperature_unit",
  "target_unit": "K",
  "unit_conversions": {"°C": {"factor": 1, "offset": 273.15}, "K": 1},
  "sentinel_values": ["-999"],
  "physical_min": 0,
  "rule_id": "TEMP-01",
  "rationale": "The source dictionary records temperature in °C or K."
}
```

- `significant_digits` 按有效数字控制输出。物理范围按未舍入的目标单位数值判断。若精度和测量分辨率不明确，保留原始精度。
- 单位列随数值一起更新。工单要求保留原单位列时设 `preserve_raw_unit_column`，并在结果列名或字典写清目标单位。共用单位列的指标应采用同一目标单位，若存在冲突先分列。
- `UNIT_CONFLICT` 表示行内后缀与单位列不同，`UNMAPPED_UNIT` 表示缺少换算，`MISSING_UNIT` 表示应有的单位缺失。只有已知缺失单位等于目标单位时才启用 `assume_target_if_unit_missing`。
- `role` 选 `date` 时，无歧义日期写成 ISO 形式。无法确定月日顺序或日历本身无效时，保留原文供核对。

## 分清缺失和删失

| 字段含义 | 结果记录 |
|---|---|
| 测量零 | 作为数值参与换算和范围核对 |
| 空白 | `missing_entry` |
| 字典规定的无效码 | `invalid_sentinel` |
| 未检出，如 ND | `not_detected` |
| 低于检出限或定量限，如 <LOD | `below_LOD` |
| 超出物理范围 | 保留数值并在 `*_qc_flag` 记录 `OUT_OF_BOUNDS` |

`review_sentinel_candidates` 是源表中发现的候选码。设定物理范围后，候选列表中超出范围的数字会按无效码处理。先移除字典未确认的候选，普通越界值保留并打标。`sentinel_values` 只列确认的码。小于某个阈值的记录保留原始限定信息，后续若分析删失数据还要回看审计表。

## 决定能否合并

手写 `dedup_policy` 时以完整键精确匹配为起点。启用 `normalize_key` 会放宽大小写、空格和连字符匹配，需要字典依据。若建议的复合键策略启用了 `match_case_variants_with_identical_data`，只有其余清洗字段和标记一致时才合并大小写变体。

缺少任何一段主键都分别保留。未指定 `keep` 且同键记录存在冲突时，检查 `retained_conflict`。若已明确保留规则，可选 `first`、`last` 或 `most_complete`。精度、单位和质控标记同样影响合并判断。

从 `record-map.csv` 的 `source_record` 追到 `canonical_record` 和 `clean_record`。`cleaning-audit-log.csv` 记录更细的字段变化。用[执行说明](../SKILL.md)中的命令复核。

## 单位、缺失与重复记录


用列级 unit_aliases 声明有依据的单位别名，保持 SI 前缀大小写。未检出、低于检出限或缺失时，只统一等价且同尺度的已知标签，保留状态和空数值。不得根据空单位补造测量。CSV 审计与 JSON 的 entries 逐行对应。

相同主键下按明确的保留规则合并时，逐列记录被舍弃的原值、保留值和两行位置。真实零值、未检出、低于检出限分别保留。等价单位别名不能改变数量级。

## 按需独立复现

工单明确要求复跑、关键结果有疑点或发布前做独立复核时，沿用主流程变量，在空目录执行下列命令。完整重算耗时较长，日常验收使用主流程第三条命令。

```bash
python3 -B "$OUT/reproduce_clean.py" --input-dir "$INPUT" --rebuild-dir "$WORK/recheck"
```
