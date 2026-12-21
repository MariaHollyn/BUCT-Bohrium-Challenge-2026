# 学术演示稿精准修订引擎（`academic-slide-editor` v4.1.3）

按审稿或组会修订意见对已有学术 PPTX 执行原位编辑，支持跨格式 run 改字、多段精简、表格单元格更新、原位等比换图、原生图表及内嵌工作簿同步、末尾补页与基于模板新建，同时守护未改页 XML 哈希与原始讲稿零漂移。

## 核心能力（v4.1.3）
- **原位对象编辑与完整回读**：跨格式文字替换（保护粗体、超链接、手动换行与动态页码域）、`replace_paragraphs`、`replace_cell`、`replace_image`、原生 `chart` 工作簿同步及 `action: "append"`，保存后重新打开验证 `reopened_match` 与 `workbook_verified`。
- **绝不因弱锚点丢弃修订**：有效修订全部忠实落盘，未匹配或缺失的 `source_anchors` 写入 `warnings[]` 与 `claim-source-map.json`（`anchor_status: "unverified_warning"`），绝不退回原页或将健康成稿误标为 `partial`。
- **视觉前后对照与 PyMuPDF PDF 几何审计**：配合 LibreOffice 与 PyMuPDF 生成 `before_after_diff.png`、`deck_contact_sheet.png` 并实测渲染 PDF 的文本/图像重叠与页边界裁切（写入 `page-audit.json`）。
- **契约自动对齐**：自动识别 `output_contract` / `task.md` 指定的 `.pptx`/`.pdf` 文件名与必需结果字段，自动输出 `starting_deck_backup.pptx` 与 `slide-diff-report.md`。

## 依赖与本地验证
- [操作规范](SKILL.md)
- [本地样例与复现](examples/minimal-demo/README.md)
- [完整规格示例](assets/deck-spec-template.json)
- [字段与操作细节](references/domain-rules.md)
- [核验指南](REVIEWER_GUIDE.md)

需要 Python 3.9+、`python-pptx`、`Pillow`（可选 LibreOffice 与 PyMuPDF 用于真 PDF 渲染、前后对照图与几何审计）。

```bash
python3 -B -m unittest discover -s tests -v
python3 -B benchmarks/run_ablation.py
```

## 4.1.3 修订说明

按对象核对连续编辑的中间值，重开演示稿时只用最终值验收，保留修改历史。

本版从 Research Skill Contributors 发布的 MIT 许可 v4.1.0 独立修订，保留 [许可证](LICENSE.txt)。复测方法与边界见 [提交说明](SUBMISSION.md)。
