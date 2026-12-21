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

模板中的样张由三页源稿替换。目标页面比例为 4:3，首图与正文分列，第二页表格与图表均可编辑。三页共 9 个对象，讲稿随原页迁移。
