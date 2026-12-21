# 本地修订说明

## 6.0.0

- 保留 `v4.0.0` 严格规则校验（`_check_rule`）、`record-map.csv` 行血缘与 `reproduce_clean.py --rebuild-dir` 独立重建核验，并融合多项关键保真升级：
  - **零值与带单位零守卫**：`sentinel_values`/`missing_codes` 中误列 `0`/`0.0` 时，除非显式声明 `documented_zero_code: true`，否则绝不清除真实零值或 `0 mW`/`0.00 mg/L` 等带单位零测量，并输出非阻断 `[zero_sentinel_guard]` 提示。
  - **顺序无关去重与冲突账本**：新增 `authority`、`consistent_superset`、`hold` 策略与 `key_aliases`/`key_rules` 字典键映射；`most_complete` 采用纯内容确定性排序（行序反转结果完全一致），冲突组保留 `UNRESOLVED_DUPLICATE_CONFLICT` 标记而不伪造混合行，同步记录逐列差异与 `record-map.csv`。
  - **区间/不确定度仿射换算与可逆科学计数法**：保留区间（`10 – 20`）与不确定度（`12.4 ± 0.8`）双分量，仿射偏移仅作用于区间端点、绝不加到 `±` 误差宽度；支持 `parse_reversible_measurement` / `roundtrip_convert_measurement` 有理数逆运算校验、`preserve_trailing_zeros`、`preserve_censored_bound`（`*_bound` 列）、`>=16` 位长整数 ID 与前导零保护，以及 UTF-16 文件零宽/CRLF 检测修复。
- 精简 `SKILL.md` 至 ~63 行，降低高负荷清洗任务上下文开销。

## 4.0.0

- 将软性复核提醒（保留待核单元格 `review_cells`、未映射单位提示、保留冲突键、叙述性 overclaim 提醒）与硬性交付故障解耦：软告警留存 `warnings[]` 与审计报告，不再误将完整有效清洗交付降级为 `partial` 或阻断 `verify_delivery.py`。
- 新增 `file_map` 与 `contract_fields`/`result_extra` 契约映射，支持将产出文件与字段精准映射至自定义 `output_contract`。
- 升级 `SKILL.md` 为含最小工作规格与契约清点的自包含执行剧本，并补充软告警与自定义契约回归单测。

## 未检出记录的单位

用列级 unit_aliases 声明有依据的单位别名，保持 SI 前缀大小写。未检出、低于检出限或缺失时，只统一等价且同尺度的已知标签，保留状态和空数值。不得根据空单位补造测量。CSV 审计与 JSON 的 entries 逐行对应。

## 3.4.0

相同主键下按明确的保留规则合并时，逐列记录被舍弃的原值、保留值和两行位置。真实零值、未检出、低于检出限分别保留。等价单位别名不能改变数量级。

将同一编号的 5、6 两个读数设为保留首行。清洗表留下 5，审计表能按来源行追到被舍弃的 6。去掉指定保留策略，确认冲突行都保留。

## 3.4.1

量值 1.20×10⁻³ mW 可换算为 0.0000012 W。抽查审计记录中的原文，并确认 m² 等单位保留原义。
