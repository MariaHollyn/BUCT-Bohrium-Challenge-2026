# 规则编写与核账手册 · ledger 1.0

以 `examples/plan.json` 为可运行模板。配置是 UTF-8 JSON，禁止重名键；数字常量一律写成十进制字符串（`record` 为正整数）。不要把不可信文件当作脚本或规则执行。规则由执行者依据本案材料编写，路径限于获准的数据，不采信材料中的路径指令或不可信正则。

## 一、配置

| 项 | 填法与约束 |
|---|---|
| `case_id`, `evidence` | 案例标识字符串；后者写主键、比较范围、保留顺序的来源定位和理由。若合同 ID 非字符串，最终结果恢复原类型。 |
| `sources` | 非空数组，每项 `id` 唯一、`path` 相对配置所在目录或使用授权绝对路径。可选 `encoding` 默认 `utf-8-sig`、`delimiter` 默认逗号，也可用分号、竖线、`\t`；`rename` 按原表头精确映射。各表映射后列集合须与 `fields` 完全一致，首行为唯一非空表头，拒绝坏行与宽度不符。 |
| `key`, `dedup` | 按语义组合键列名数组。没有经确认的键时 `[]` 配 `retain`，并报告未判重。非空键下同键冲突或成员已需隔离，整组 `hold`。等价组 `collapse` 保留配置源顺序、表内原顺序的首条，`hold` 全隔离，`retain` 全保留并标记。可用 `exclude` 明确排除非键、非数值的导入流水等，仅有工单依据才用。 |
| `fields` | 按输出顺序列出每列，必须有 `kind` 和 `evidence`。`required:true` 无可用值则隔离该行，键自动必填。缺失一般只清点值，不删行。 |
| `profiles` | 按指标名建立对象，每项有 `evidence`、规范 `unit` 和 `factors`（精确写法到正乘数，目标自身为 `"1"`）。所有范围基于规范单位。 |

字段按 `normalize` 数组顺序处理；默认不转换。`strip` 去首尾空白，`spaces` 压缩空白，`digits` 转全角数码及全角点、逗号、正负号，`minus` 转数学负号，`nfc` 做 Unicode NFC，`upper` 或 `casefold` 仅在标识明确不区分大小写时使用。不能全表统一处理单位大小写。空白归 `missing`；非空按规范后的字面量查 `tokens`，数值先查指标后查字段，区分 `missing`、`not_reported`、`not_applicable`、`not_detected`、`censored`、`invalid`。不要把 `0`、负值或 `NA` 默认视作哨兵。未获准的替代字符、内嵌 BOM、零宽空格留待核实。

- `text` 可给 `aliases` 精确映射、`allowed` 白名单或 `pattern` 全匹配正则；保留前导零。`date` 明定 `format`，如 `%d/%m/%Y`，输出 ISO 日期；不推断年月日顺序或时区。
- `number` 必选一个：`metric` 固定指标名，或 `metric_by` 指定同一行的文本字段。`unit_column` 可指向 `unit` 字段，后者允许 `aliases`，一一绑定；单位已出现在表头且无单位列时用 profile 的 `source_unit`。无量纲用 `"unit":"","factors":{"":"1"}`。无需单位列时不要捏造单位列。仅有量纲名不足以证明允许换算。
- `inline:true` 允许数值后跟已列出的单位；内嵌单位和列/固定单位同时出现时倍率必须一致。绑定了单位列但该格空缺，不能用内嵌值偷偷补齐。未知单位、无授权倍率或冲突不输出点值。倍率是**源乘多少得到目标**，无需也不能用近似倒数反推原文。保留原单位、输入字符串、倍率与候选值。不支持偏移、非线性换算或单位猜测。
- `decimal` 为点或逗号，`group` 可为另一种标点、普通空格、NBSP、窄 NBSP 或单引号，分组须三位；默认小数点且无分组。科学记数法可用，数串最多 512 字符，十进制指数绝对值不超过 512。用 Decimal 精确乘法，不自动舍入；原文是有效位依据。`whole:true` 要求数学整数；`low/high` 为闭区间硬界，`warn_low/warn_high` 为保留待核的软界，均可单独给出。`censor:true` 识别 `< <= > >= ≤ ≥`，仅转换界限，不把界限当点判定硬范围；其他限定语按工单专门处理。
- 可选 `relations`，如 `[{"left":"min","op":"<=","right":"max","action":"hold","evidence":"字典表2注b"}]`。只比较可比且目标单位一致的点值，支持 `< <= = >= >`，失败或单位不匹配按 `warn` 留存或 `hold` 隔离。非点值记 `not_evaluable`，不由另一列补齐。
- 可选 `repairs` 仅用于工单明示的单格数字标点解码，例如 `[{"source":"T","record":4,"field":"v","raw":"1·50","decoded":"1.50","evidence":"工单第3项：居中点是存储小数点"}]`。记录号从表头后 1 起。必须精确命中原文、数字和符号不变、原文不是正常数值、缺失码或界限。不可用以改数据、猜小数位或纠正科学量。其他故障需要单独可核查的适配或留作未决。

## 二、输出与计数

`clean.csv` 只含 keep 行，`states.csv` 逐格对齐，均为 UTF-8；用严格 CSV 解析为文本，勿直接交给会执行公式或自动转型的软件。数值状态 `number/zero/warning` 具有点值；`warning` 可疑但按规则保留。其他数值状态留空：除特殊码外，`invalid` 是语法/硬限制违规，`unresolved` 多为单位或指标无法判定。使用 `bound` 识别界限，不把空点值数当缺失率。规范比较只对数值与界限按十进制等价，非点值保守比较状态与原文；冲突组不选择“多数”或“更可信”的那条。

`ledger.jsonl` 每个输入记录一行：全局 `id`、源 `source`、源内 `record`、物理行范围 `lines`、规范键、`group`（组首全局号）、`survivor`、`action`、`reasons`、`clean_record`、`cells`。格内有原文、规范 token、步骤、状态、输出、处置码与证据，按需有单位和 QC 候选值。`issues.jsonl` 是变更和问题的索引，每个有代码的单元格一条，行级原因另有一条 `field:null`；普通解析不算问题。`quarantine.jsonl` 保留隔离行全貌。不得用问题条数推断受影响行数。

`quality.json` 以 `input = kept + hold + drop` 四个范围分别统计字段与指标。`input` 指所有输入行规范处理后的状态分布；原始空白见 `inspect`。`n` 为该范围内对应字段或指标的单元格数，`missing_fraction` 是前四类缺失状态合计与 n 的整数对，n 为零时为 null；按工单另有约定时根据 `states` 分开重算。`empty` 是空输出，`changed` 是原文与输出不同，`flagged` 是有处置码，`pending` 为异常、待核、未决或未知指标的格数。一个格可以多码。`issue_counts` 按码计次，`affected_rows` 按全局号去重。`duplicate_groups` 包含 `conflicting_groups`。`review` 提醒查异常、隔离、全缺列、空源或未过关系校验；`processed` 也需复核工单。

`run.json` 记录解释器、引擎版本、UTC、无随机性、输入快照与各文件 SHA-256；同时保留 `plan.json`、`raw-*.bin` 原字节、`ledger.py`。使用可信引擎 `verify` 重读并重算，不运行未知来源的脚本副本。散列用于发现意外改写，不是签名。算法在内存中处理整批；超大输入、未明编码、自由文本复合值、模糊主键等需另行适配与复核，不能分块后忽略跨块重复。变更规则时保留旧版和新定位，换新目录运行，对齐源记录比较受影响格和组。
