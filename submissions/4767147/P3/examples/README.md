# 合成示例：两批仪器读数

这是手工构造的接口演示，不是正式数据或正式答案。`assay.csv` 使用 UTF-8、逗号、首行表头。`sample` 是本例唯一的测量编号；`batch` 是批次标签；`signal` 是已校零的读数（mV），允许负值。`NA` 表示缺测，`?` 不是数值。该示例已知整行复写是导出错误，故显式去重；不同编号的相同读数不是重复。

在 Skill 根目录运行，输出目录须不存在：

```sh
python -B -S src/pipeline.py --case-id demo --input examples/assay.csv --out demo-run --value signal --unit mV --group batch --key sample --missing NA --deduplicate
```

**示意输出（按示例字典手算，用于自查）**

| 引用 | 批次 | 原始记录序号 | n | 总和 | 均值 (mV) | 中位数 (mV) |
|---|---|---|---:|---:|---:|---:|
| G1 | A | 1,2,3,4,5 | 5 | 100 | 20 | 12 |
| G2 | B | 6,7 | 2 | 2 | 1 | 1 |

在 `demo-run` 中检查 `quality.json`：11 条，保留 7 条，排除 4 条。`audit.csv` 的第 8、9、10、11 号记录分别是缺测、非法数值、重复第 7 条、缺组。A 的 Q1=12、Q3=14，上界 17；第 5 条 52 只标记，不删。`numbers.json` 中 G1 的 `rows` 指向 `raw.jsonl` 第 1 至 5 行。`means.svg` 的柱高是 20、1；误差线分别是样本标准差 √322、√18，不是置信区间。

对照：换新目录并去掉 `--deduplicate`，B 多保留一条 4，均值应变为 2，A 不变。保留旧目录可核对规则变化。此对照仅检查清洗规则，不评估 Agent 性能。
