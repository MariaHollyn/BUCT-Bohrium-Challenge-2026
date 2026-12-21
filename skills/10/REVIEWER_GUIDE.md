# 复核指南（v7.1.0）

按[样例命令](examples/minimal-demo/README.md)或单元测试构建合成稿，先打开适配后的 `.pptx`，再查看 `template-adaptation-audit.json`、`slide-diff-ledger.json` 与 `page-audit.json`。

1. 用 PowerPoint 或 LibreOffice 选中表格单元格、原生图表系列、组合图形与文本框，确认对象完全可编辑且内嵌工作簿、合并单元格、图片裁切与讲稿无损。
2. 对照 `/app/work/before_after_diff.png` 与 `/app/output/deck_contact_sheet.png`，核查字重、换行、表头、图片比例与页眉/页脚留白。
3. 打开 `template-adaptation-audit.json` 核对 `template_xml_changed == []`、`edge_band_probe`、`edge_text_verification`、`micro_refit`、`aspect_ratio_adapted`、`pages_by_source` 与 `pdf_geometry_summary`；在 `slide-diff-ledger.json` 核对 `inherited_slot_emu`、`slot_emu`、`actual_emu` 与 `reopened_verified`。
4. 在输出目录运行 `python3 -B verify_pptx_deck.py . ../input`，验证成稿结构、交付文件摘要与原始输入不可变性。

```bash
python3 -B -m unittest discover -s tests -v
python3 -B benchmarks/run_ablation.py
```
