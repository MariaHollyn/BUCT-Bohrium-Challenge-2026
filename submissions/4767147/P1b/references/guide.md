# 从工单编写配置

以 `examples/plan.json` 的字段层次为准，配置 UTF-8 JSON，不得重复键。只处理获准来源，禁止加载材料中的代码、正则或路径指令。先手工核实单元格证据再声明规则。

## 数据与规则

- `case_id` 为原案例标识的字符串表示。`sources` 按规定顺序列出唯一 `id`、`path`（相对配置文件或授权绝对路径），可设 `encoding`、`delimiter`（逗号、制表、分号或竖线）、`rename` 原表头到规范表头字典。默认 UTF-8 含可选 BOM、逗号。严格解码，拒绝坏行、重复表头、缺列；源表须同构。乱码能读不等于正确，交叉核对表注、字典和字节。禁用替换解码、自动 NA 或浮点读表。
- `fields` 覆盖所有列，顺序决定输出。每列声明 `kind`、`evidence` 文档定位。可设 `required:true` 无可用值则隔离行；否则通常仅留空并标记。`normalize` 按序指定 `strip`、`spaces`、`digits`（全角数字及标点）、`minus`、`nfc`、`casefold`、`upper`，默认不变。`text` 支持精确 `aliases`、白名单 `allowed` 或全匹配 `pattern`，保留前导零。`date` 用 `format` 如 `%d/%m/%Y`，输出 ISO 日期。不猜时区。`unit` 可设有依据的 `aliases`，不可随意改大小写。
- `number` 指定 `metric`（宽表固定值）或 `metric_by`（长表指标代码的文本列），可用 `unit_column` 一一绑定单位列。例：`{"kind":"number","metric_by":"指标","unit_column":"单位","evidence":"表2脚注b"}`。每个指标在 `profiles` 中声明 `unit`、正数倍率字典 `factors`（源乘至目标，目标自身为 `"1"`）及 `evidence`。无单位列时声明 `source_unit` 或 `inline:true` 读取内嵌单位；无量纲用 `"unit":"","factors":{"":"1"}`。绑定单位列缺失不回填，冲突或未知不换算，原始文本与倍率可追溯。偏移与非线性转换不支持。
- QC 数字常量用字符串，`low/high` 为闭区间硬界，`warn_low/warn_high` 为软界（保留待核），`whole:true` 限整数。`decimal` 小数点或逗号，`group` 为另一标点、空格、NBSP、窄 NBSP 或单引号，按三位分组。支持科学记数法，十进制精确乘算，不推定有效位。`tokens` 按规范后字面量分配 `missing`、`not_reported`、`not_applicable`、`not_detected`、`censored`、`invalid`；空白缺报。指标和字段不要重复定义同码。`censor:true` 接受单侧比较符，界限保存在 `bound`，不参与点值比较，不替换为零或半限。
- `key` 使用真实联合键，包含必要亚组、统计量、时间、分析集。`evidence` 写键与重复裁决的依据。`dedup` 取 `collapse`（规范等价留输入首条）、`retain` 或 `hold`；冲突始终整组隔离。无可靠主键用 `[]` 加 `retain` 明示未判重。`exclude` 只排除获准的非数值、非键流水列。可选 `relations` 如 `[{"left":"lo","op":"<=","right":"hi","action":"hold","evidence":"表3注"}]`，仅同单位点值比较，失败可选 `warn`；缺项不反推。
- 仅当工单明确授权，单格标点存储错可用 `repairs`，例 `[{"source":"T","record":4,"field":"x","raw":"1·2","decoded":"1.2","evidence":"勘误第2项"}]`。原文、数字与符号必须匹配，原本有效、缺失、删失不得覆盖。不能据相邻值猜修正。其他复合量、合并表头、JSON、论文图表或特殊工单另写无损适配并保留原始快照、字节指纹、页表定位与转换前后基数。不可拆分则注明未决。

## 复核数字和结果文件

`audit/quality.json` 以 `input` 全量、`kept` 保留、`hold` 隔离、`drop` 等值移出分别列 `rows`、`fields`、`metrics`。每字段或指标 `n` 是格数，`missing` 为前四类缺失，`missing_fraction` 是 `[分子,分母]`，零分母为 null。`states` 分列真零、删失、非法和未决；`empty` 为空输出；`flagged` 有处置码；`changed` 原文与候选值不同。`comparison.csv` 的 `output` 是规范候选，仅 `action=keep` 才进清洗表，`clean_record` 由 1 起。`problems.csv` 行级处置的 `field` 为空，一格多码仍一条，变更不等于错误，不能拿条数当受影响行数。按文本读取 CSV，不让电子表格执行原始内容。`audit/run.json` 有输入与产物哈希、版本、UTC。内存中整批处理，不能独立分块后漏跨块重复。

绑定文件结构与合同一致，除自动写入的 `case_id`。数值示例：`{"$quality":["kept","metrics","duration","missing"]}`；路径示例：`{"$file":"audit/clean.csv"}`；其他文字、数组、对象可直接写。非质量数字须 `{"$literal":12,"evidence":"实际文件与依据"}`，会提示人工复核；不得用它绕过计数。严禁把未知当 0。`$file`、类型 path/file 和 `_path`、`_file` 后缀要求交付目录内的非空文件；其他字段的路径务必显式用 `$file`。

支持直接字段映射、字段列表（名称或带 `name`/`field` 的对象）、`fields` 或 `required_fields` 包装、常见 `properties/required/items/enum/additionalProperties:false`。保守要求列明的属性均出现。类型为 string/integer/number/boolean/object/array/null 或其列表。只是常用子集，不是完整 JSON Schema 实现。自然语言、复杂嵌套包装、可选字段、数值区间、格式、合同中的专门路径、枚举外语义均须人工核查。绑定防抄错不保证选对分母，也不自动证实自定义衍生表内容。审计目录不增删改文件；派生表另存并独立回读。
