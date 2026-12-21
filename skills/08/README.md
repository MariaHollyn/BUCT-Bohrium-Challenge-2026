# 论文转学术 PPT 引擎（`paper-to-slides-architect` v4.1.2）

**v4.1.2**　导入表格时校验重复表头、缺列和异常行宽。按实际导出文件报告预览状态，统一测试子进程的文本编码。

将科研论文（PDF/Markdown/DOCX）、定量数据表（CSV/TSV）与实验原图转化为面向指定听众、时长和母版约束的可编辑学术 PPT。

## 核心能力（v4.1.1）
- **逐字证据锚定与非阻断构建**：每页主张映射物理页/节/行原文，保留原生母版与色板，逐页装饰器与媒体错误隔离，默认模式下绝不因软告警将有效成稿降级为 `partial`。
- **高信噪比学术视觉组件**：顶部 `kpi_cards` 指标条、左右双栏切换（`media_side`）、比例归一化原生表格、带内嵌工作簿的原生 CSV 图表、自动发现的 PDF 原图裁片（`pdf_crop`）与结构化 `speaker_notes`。
- **CI 区间与讲稿一致性非阻断审计**：自动核对置信区间端点顺序、置信水平及讲稿 `±` 误差一致性，结果写入 `warnings[]` 与 `claim-source-map.json`。
- **PyMuPDF 渲染后 PDF 几何审计与安全 `fixfit`**：配合 LibreOffice 与 PyMuPDF 实测渲染 PDF 页的文本重叠、图文碰撞、边缘裁切与拥挤度（输出至 `page-audit.json`），并对正文出界执行标题/页脚零误伤 2 轮微调。

## 依赖与本地验证
需要 Python 3.9+、`python-pptx`、`Pillow`（可选 LibreOffice 与 PyMuPDF 用于真 PDF 渲染、联图和几何审计）。详见 [SKILL.md](SKILL.md) 与 [references/domain-rules.md](references/domain-rules.md)。

```bash
python3 -B -m unittest discover -s tests -v
python3 -B benchmarks/run_ablation.py
```

`assets/deck-spec-template.json` 为合成接口样例，真实任务请由 `init` 盘点生成草稿后再填充。数字核对覆盖可解析数值、单位与置信区间，复杂公式、OCR 与科学结论强度仍须研究者复核。
