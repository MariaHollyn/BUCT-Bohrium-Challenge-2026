# 学术演示稿修订验证

在技能根目录运行以下两条命令。程序在临时目录中生成输入并读取成稿。

```bash
python3 -B -m unittest discover -s tests -v
python3 -B benchmarks/run_ablation.py
```

第一条覆盖从材料新建、局部修改、跨格式短语、单元格、图表读回和显式补页，以及输入变化与交付物改动。第二条以一份可构建规格为对照，分别改动页数、正文密度、数值、图片路径、引文和结论表述，检查严格模式下的响应。

两组命令使用 `--no-preview`。视觉表现用[渲染样例](../examples/minimal-demo/README.md)核对。
