# 从源记录到报告

## 确认数据来源

`primary_source` 使用输入目录内的相对文件名。普通文件可写 `{"type":"file","file":"sample-data.csv"}`。SQLite 选 `type` 为 `sqlite`，再给 `file` 和 `table` 或只读 `sql`。`sql_queries` 为辅助查询列表。需要另一张独立表时在单项分析写 `source_file`，在报告中说明样本来源的变化。

同一份 CSV 和 SQLite 快照可通过共享列的行多重集核对，既看行数也看每种记录出现的次数。多个来源存在差异时，确认一份用于分析的主表。

## 排列清洗步骤

先核对表头、行宽、数据类型和单位。缺失码用 `mark_missing` 的 `tokens_by_column`，改名用 `rename_columns` 的 `mapping`。派生列用 `derive_column`，在 `expr` 写算式并标明 `unit`。`drop_missing`、`filter_range` 和 `drop_exact_duplicates` 会改变样本，保留理由和数量。

```json
[
  {"op":"mark_missing","tokens_by_column":{"mass":["-999"]}},
  {"op":"left_join","file":"visits.csv","on":["id","visit"],"columns":["dose"],"validate":"many_to_one","allow_unmatched":false,"units":{"dose":"mg"}},
  {"op":"derive_column","column":"mass_kg","expr":"mass / 1000","unit":"kg"},
  {"op":"flag_outliers_iqr","columns":["mass_kg"],"flag_col":"flag_mass","k":1.5}
]
```

上例假定 mass 以克计。核对算式两侧的量纲和分母。`drop_key_duplicates` 的 `columns` 为完整业务键。残缺键分开保留，遇到冲突先确认是否代表不同时间或对象。确认保留规则后才指定 `keep`。

### 联表验算

- 默认多对一，左右都唯一时选 `one_to_one`。保留键中的前导零。主表有重复键时先判断每一行是否都是独立测量。
- 右表空键、重复键、列名冲突和未经许可的未匹配会影响联表。先检查 `join-audit.json` 中的 `left_rows`、`matched`、`unmatched`、`unused_right` 和 `output_rows`。成功左联的输出行数应等于输入左表行数。
- 确有理由保留失配时启用 `allow_unmatched`。失配记录与右表未使用记录分开报告。联表失败后继续生成的独立结果需要按实际字段复查。

## 统计与回填

| 分析 | 配置与复核 |
|---|---|
| `describe` | `columns` 列出数值字段，每列独立核对有效数、缺失与非法数值 |
| `group_compare` | `group_col`、`value_col` 和 `group_order`。两组时按所列顺序相减，检查均值差区间与秩效应。多组先看总体检验 |
| `correlation` | `x_col`、`y_col`，`primary_test` 选 `pearson` 或 `spearman`。核对成对完整数和异常值敏感性 |
| `corr_matrix` | `columns`、`collinearity_threshold`。逐对样本量见 `correlation-pairs_编号.csv`，强相关写入 `findings` 和报告 |
| `chi_square` | `col_a` 和 `col_b`，核对频数、期望数、效应量和适用的精确检验 |
| `ols_regression` | `x_cols` 和 `y_col`，核对系数、模型秩、VIF、残差和交叉验证。交错五折未针对受试者或时间分块 |

主检验在指定 `family_id` 内校正。单独展示的矩阵相关对和两两比较按各自的问题集合核对。用 `analysis-samples.csv` 确认一个子集是否排除了指定的异常标记。筛选后无可用记录时，定位该步骤并说明缺口。

将 `metrics-registry.json` 里的真实键填入模板，用 `{{n_rows_clean}}`、`{{D.response.mean:.2f}}`、`{{C.p_adj_holm:.4g}}` 等形式控制显示。数值为零和无法计算含义不同。检查 `report-bindings.csv` 中每项的 `status`、`value`、`display` 和 `n`。见[随包模板](../assets/report-template.md)。

## 运行模式

默认保留可用步骤，`partial_warning` 和 `valid=false` 需进一步处理。批量验收用 `--strict` 或设置 `PIPELINE_STRICT=1`，遇到错误或待复核警告会以非零状态结束。可以用 `--no-strict` 显式选择保留中间结果的模式。相关筛查发现本身保留在结果中，回归矩阵奇异或筛选条件无效需单独处理。

[生成与复现命令](../SKILL.md)
