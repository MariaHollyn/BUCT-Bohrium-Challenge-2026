# 科研数据可视化与图注复核指南

在技能根目录执行下列命令。它会新建示例目录、生成交付物并运行校验。

```bash
python3 -B examples/run_demo.py ../review-03
```

## 从成品回到输入

10 条合成配方记录按用水量分为两组。散点图比较水泥用量和强度，箱线图比较组内分布。两组各有 5 条记录，箱线图叠加原始点。

先打开 `output/figure_composite.png`，再到 `output/figure-captions.md` 和 `output/figure_data_summary.csv` 核对组别和中位数。`work/accessibility_audit.png` 供缩小与灰度检查。

- 看 `figure_composite.png` 的全局一致性，再放大查看各张 PDF 或 PNG。逐图检查标签、刻度、配色、原始点和误差线。`accessibility-audit.json` 的索引对应工作目录下的灰度与色觉模拟预览。
- 从 `figure_data_summary.csv` 和 `data-provenance-audit.json` 核对绘图值、分组、配对数及缺测。逐一比对 `figure-captions.md`、`figure-descriptions.md` 和导出文件。
- 复画时使用相同字体与绘图库。程序先核对绘图数据，再比较 PNG 和联图。外部成图需要随附其原始绘图方法。

## 换一组条件再检查

打乱配对表并移走一个阶段，核对连线数量与变化量分母。令某组缺少一个共同采样日，检查折线是否断开。让系列包含七张图，逐项核对联图与色觉预览。

在工作副本中改动输入后重新初始化。改动规格后重新构建。最后检查 `validation.json` 与 `run-manifest.json`，再用 [SKILL.md](SKILL.md) 的独立命令复核。

文件校验能确认本次记录的输入和产物是否变化。研究设计、来源选择及结论范围还需结合原文和任务判断。

## 边界复核

同时绘制两张相关热图，分别复算每个格子、检查空值原因，重画后比对 PNG 及两个 CSV 文件。
