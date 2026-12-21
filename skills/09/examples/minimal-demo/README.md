# 本地样例

从技能根目录运行。选择一个新的样例目录。构造器用合成数据创建案例、源稿、图片、数据表和配套规格。

```bash
D=demo-local
python3 -B tests/fixture.py "$D"
python3 -B scripts/ppt_engine.py init --input "$D/input" --case "$D/input/case.json" --work "$D/work" --output "$D/out"
python3 -B scripts/ppt_engine.py build --input "$D/input" --case "$D/input/case.json" --work "$D/work" --output "$D/out" \
  --index "$D/work/material-index.json" --spec "$D/work/deck-spec.json" --strict
python3 -B "$D/out/verify_pptx_deck.py" "$D/out" "$D/input"
```

打开 `demo-local/out/final.pptx`，查看 `demo-local/work/before_after_diff.png`。如果只检查结构，可给 `build` 加 `--no-preview`。同目录的 `demo_paper.md` 和 `sample-case.json` 供新建页面的回归测试使用。

第 1 页回收率从 91.2% 改为 93.6%，新图片在原框内等比居中。第 2 页表格和原生图表同步更新为 85%，打开图表的数据工作簿可见 B 行的值为 85。第 3 页沿用源稿。
