# 本地修订说明

## 4.0.0

- 修复 `validation.json` 未显式写入 `passed` 导致任意软告警在 `core_guardrails` 中被误判为 `partial` 与 `verify_delivery.py` 失败的缺陷；软告警留存 `warnings[]`，仅在零图件成功渲染、缺失必交件或契约校验失败时标记 `partial`。
- 新增 `file_map` 与 `contract_fields`/`result_extra` 契约映射能力；升级 `SKILL.md` 为含最小工作规格与编码铁律的清晰执行剧本。

## 热图与导出复算

相关热图的完整矩阵保存在 correlation-cells.csv。检查有效配对数和空值原因，原始摘要仍只列一次无序变量对。逐格使用实际色阶的 sRGB 颜色核对文字对比度。通过 accessibility-audit.json 查原图尺寸与 DPI，在工作目录按 preview_sheets 打开每张模拟预览，按任务要求交付预览。重画同时复算两张数据表。

## 3.4.0

查 `correlation-cells.csv` 的有效配对数和状态。常数列与不足三个完整配对分别标注，空格不填零。对每张图另查分辨率、色阶下的文字对比度及模拟预览。

## 3.4.1

双因子柱形图分别标出未观测组合和没有有效值的组合。实测零仍计入样本，核对绘图数据中的 empty_cell 与图注。

## 3.4.2

双因子柱形图超过 36 个组合且存在缺测时，图注会说明缺口数，并引导读者查 `figure_data_summary.csv` 中的 `detail_kind=empty_cell`。图中空白不能直接读作实测零。36 个组合以内仍逐格标注 NA。
