# 学术演示稿精准修订引擎（`academic-slide-editor` v4.1.3）

## 好任务
研究者在组会、答辩或投稿返修前常收到局部修订意见，需要精准更新指定页的结论措辞、表格单元格、实验原图与原生图表数据，并确保修订后演示稿完全可编辑、未改页面与原有讲稿零漂移、原稿有完整备份可追溯。

## 好作品
本 Skill 采用 `init → build + verify` 闭环（入口 [SKILL.md](SKILL.md)，操作细节见 [references/domain-rules.md](references/domain-rules.md)），v4.1.3 在高精度本地对象编辑引擎基础上完成关键工程化升级：
1. **高保真原位编辑与二次回读**：支持跨格式 run 文本替换（保护手动换行与动态页码域）、`replace_paragraphs`、`replace_cell`（含合并单元格保护）、`replace_image`（原图框内等比居中）、原生 `chart` 缓存与内嵌 Excel 工作簿同步，以及 `action: "append"` 和 `mode: "from_template"`；自动输出 `starting_deck_backup.pptx`、`slide-diff-ledger.json` 与 `slide-diff-report.md`，保存后二次打开校验未改页 XML 哈希、`reopened_match` 与 `workbook_verified`。
2. **彻底消除误阻断与修订回退**：清晰区分真实结构性错误（缺源文件、非法 `shape_id`、PPTX 损坏、母版/未改页漂移、契约必需文件缺失）与软性审阅提示（缺失 `source_anchors`、未逐字匹配引文、缺本地预览等）；绝不因锚点告警丢弃或暂缓用户请求的页面编辑，健康交付统一输出 `status == "completed"` 与简洁客观的修订摘要。
3. **PyMuPDF 渲染后 PDF 几何审计与前后视觉对照**：自动调用 LibreOffice 与 PyMuPDF 生成 `before_after_diff.png` 与 `deck_contact_sheet.png`，并对渲染 PDF 每页执行文本-文本重叠、文本-前景图重叠、页边界裁切与拥挤度实测（输出至 `page-audit.json`），无渲染器时优雅降级不报错。
4. **完整 `output_contract` 自动适配**：自动解析 `case.json`、`output_contract` 与 `task.md` 要求的输出 `.pptx`/`.pdf` 命名及结果字段。

## 好效果

按对象核对连续编辑的中间值，重开演示稿时只用最终值验收，保留修改历史。

本地合成用例对比（v4.1.0 与本修订版）

PPTX 保存重开，正文和单元格两次编辑均通过，篡改中间记录则不通过。

回归用例为 `test_multiple_edits_to_one_object_read_back_as_a_chain`。在本目录执行 `python -B -m unittest discover -s tests -v` 可复核。以上仅为本地验证，平台固定案例由组织方独立评测。
