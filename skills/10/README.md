# 学术演示稿模板适配引擎（`slide-template-adapter` v7.1.0）

将已有学术 PPTX 完整迁移到目标会议/机构母版与版式，或基于论文与定量数据直接套用目标模板新建演示稿。完整保留目标母版/主题 XML、原生图表及内嵌 Excel 工作簿、合并单元格表格、图片裁切、组合图形、超链接与演讲者备注。

## 核心能力（v7.1.0）
- **真 PDF 整行页眉/页脚实测与窄画布收进**：具备 LibreOffice 与 PyMuPDF 时，自动渲染目标版式空白页并按词级边界框实测母版/版式固定页眉与页脚的真实渲染高度（捕获文字视觉溢出 XML 框的超大横幅），局部收进越界占位框并预留实测空间，随后在成稿 PDF 按区域整行验证无损继承（杜绝子串误判）；无预览或 `--no-preview`/`--skip-preview` 时自动平滑回退至 XML 几何测量。
- **单次渲染后安全字号微调（Micro-Refit）**：初次构建与 PDF 审计后，对实测字形越框且未锁定（`lock_size_ids`）的标题/正文/表头执行至多一次有界降字号微调（严守 `>= 16pt` 标题 / `>= 11pt` 正文 / `>= 9.5pt` 表头下限），仅在重渲染实测溢出严格下降且无新增碰撞与越底线时保留，否则干净回退初稿并记入 `warnings[]`。
- **双模式流畅交付与零自毁护栏**：支持模式 A（`starting_deck_rel` + `template_rel`，支持 `slides: []` 零配置全册迁移、显式 `slots`/`box` 与 `adapt_existing` 整页等比缩放）与模式 B（仅 `template_rel`，论文/CSV/原图套模板新建）；无页面暂缓，健康成稿统一输出 `result.json["status"] == "completed"`，软告警严格写入 `warnings[]`。
- **PyMuPDF 渲染后 PDF 几何审计与视觉对比**：输出 `before_after_diff.png`、`deck_contact_sheet.png`，并在 `page-audit.json` 与 `template-adaptation-audit.json` 记录 `edge_band_probe`、`edge_text_verification`、`micro_refit` 与 `pdf_geometry_summary`。

## 依赖与本地验证
- [操作规范](SKILL.md) | [本地样例与复现](examples/minimal-demo/README.md) | [完整规格示例](assets/deck-spec-template.json) | [字段与操作细节](references/domain-rules.md) | [核验指南](REVIEWER_GUIDE.md)

需要 Python 3.9+、`python-pptx`、`Pillow`（可选 LibreOffice 与 PyMuPDF 用于真 PDF 渲染、页眉页脚词框实测、单次安全微调与几何审计）。

```bash
python3 -B -m unittest discover -s tests -v
python3 -B benchmarks/run_ablation.py
```
