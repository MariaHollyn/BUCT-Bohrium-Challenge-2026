# 交付和指标复核

## 用查询结果复核分析指标


在 sql_queries 中用 compare_metrics 将单行查询的列名映射到指标键，例如 {"n":"n_rows_raw","avg_y":"D.y.mean"}。查 metric-reconciliation.json 逐项核实，分组查询只展示。独立分析可用 source_file 或 independent_file，按 analysis-inputs.json 复核各自样本量和哈希。主表联接失败时，依赖该表的分析挂起。敏感性表区分完整观测与去除标记后的样本量。

## 按需独立复现

工单明确要求复跑、关键结果有疑点或发布前做独立复核时，沿用主流程变量，在空目录执行下列命令。完整重算耗时较长，日常验收使用主流程第三条命令。

```bash
python3 -B "$OUT/reproduce_pipeline.py" --input "$INPUT" --work "$WORK/replay-work" --output "$WORK/recheck"
```

人工核对错误处理时可在单次运行中设置 `PIPELINE_STRICT=1`。缺失筛选列或去重键时先查清洗台账，不用全量数据替代指定子集。
