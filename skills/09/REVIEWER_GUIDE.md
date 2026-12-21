# 复核指南（v4.1.3）

按[样例命令](examples/minimal-demo/README.md)或单元测试构建合成稿，先打开修订后的 `.pptx`，再核对 `slide-diff-report.md`、`slide-diff-ledger.json` 与 `page-audit.json`。

1. 用 PowerPoint 或 LibreOffice 选中已修改的文本、表格单元格、原生图表与图片，确认对象保持原生可编辑且样式与未改页完整无损。
2. 对照 `/app/work/before_after_diff.png` 与 `/app/output/deck_contact_sheet.png`，核查字重、换行、表头、图片比例与未改页零偏移。
3. 检查 `slide-diff-ledger.json` 中的 `reopened_match` 与 `workbook_verified`，以及 `page-audit.json` 中的 `template_parts_changed`、`untouched_xml` 与 `pdf_geometry_summary`。
4. 在输出目录运行 `python3 -B verify_pptx_deck.py . ../input`，验证成稿结构、交付文件摘要与原始输入不可变性。

```bash
python3 -B -m unittest discover -s tests -v
python3 -B benchmarks/run_ablation.py
```
