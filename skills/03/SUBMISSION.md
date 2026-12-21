# 科研数据可视化与图注（v4.0.0）

## 好任务

先明确每幅图要回答的问题和对比对象，区分独立样本、配对重复测量、同日重复与汇总统计量，再从 `/input` 原始数据直接出图，确保坐标、基线、误差定义、图注与工单 `output_contract` 完全一致。

## 好作品

基于 Matplotlib/Pillow 实现可编辑 SVG（`svg.fonttype='none'`）、矢量 PDF（`pdf.fonttype=42`）与 300-DPI PNG 三格式导出，配备 Okabe-Ito 色盲友好配色与差异线型/标记，支持 `scatter`/`line`/`bar_with_error`/`box`/`violin`/`paired`/`histogram`/`heatmap_corr`。

- 柱状图强制 `y=0` 基线；双因子柱图区分实测零、`unobserved` 与 `no_valid_value`，≤ 36 组合逐格标 `NA`，> 36 组合在图注指向 `figure_data_summary.csv` 的 `detail_kind=empty_cell`。
- 相关热图输出完整 `correlation-cells.csv` 并按实际色阶 sRGB 校验逐格文字对比度；自动生成联图 `figure_composite.png` 与 CVD/灰度无障碍模拟预览。
- 支持 `file_map` 与 `contract_fields` 对齐自定义输出契约，并附独立验收脚本 `verify_delivery.py --with-domain` 与可重画脚本 `plot_repro.py`。

## 好效果

修复了非致命软告警触发误 `partial` 降级的问题：当图件成功渲染且契约完整时，软提示保留于 `warnings[]` 与审计报告，交付保持完成态；零图件产出或缺失必交件时如实标记 `partial`。

[合成示例](examples/minimal-demo/README.md)可在本地复现完整的出图、联图、无障碍审核与可重画验收。

## 边界与验收

实测零与缺失/空组合严格分离；`n=1` 不绘制误差区间；重画前先校验输入 SHA-256 与绘图数据表 `figure_data_summary.csv` 一致性。
