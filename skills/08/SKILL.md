---
name: paper-to-slides-architect
description: Non-blocking evidence-grounded academic slide deck engine from research papers (PDF/MD/DOCX/CSV) with page-specific anchors, executive KPI metric strips, left/right 2-column layouts, normalized native editable CSV charts and tables, bounded PDF crops, structured speaker notes, usable-seconds pacing, non-blocking CI/notes consistency audit, PyMuPDF post-render PDF geometry audit, title/footer-safe overflow fixfit, and verified PPTX/PDF/contact-sheet delivery.
license: MIT
metadata:
  version: "4.1.2"
  compatibility: "Python 3.9+ with python-pptx, Pillow (optional PyMuPDF / LibreOffice)"
---

# 论文转学术 PPT 引擎（Paper-to-Slides Architect v4.0）

> 预算护栏：**64 请求 / 900 秒 / 16,384 tokens**。采用 **全量盘点 (`init`) → 规划循证讲稿与图文 (`deck-spec.json`) → 非阻断构建、几何审计与视觉验收 (`build`)** 三步闭环；完整字段字典与进阶规则见 [references/domain-rules.md](./references/domain-rules.md)。

## 核心原则
1. **单页一主张 + 高信噪比排版**：每页 1 句可核查的 Action Title（断言式标题），正文建议 `<= 6` 条要点（`<= 140` 英文词 / `<= 280` 汉字），善用顶部 `kpi_cards` 指标条与 `"关键词: 结论"` 自动加粗引导词，严禁将论文长段落直接粘成文字墙。
2. **逐字证据锚定 + 数值/单位/区间零篡改**：每页附 `source_anchors[]` 指向真实物理页/节/行逐字原文；正文、KPI 卡片、图表、表格与讲稿中的数值、正负号、复合单位（`mW` ≠ `MW`、`88.4 ± 0.8%`）、比较方向（`<`/`>`/`≤`/`≥`）及置信区间（如 `95% CI [1.5, 2.7]`）须忠于原引，严禁捏造未见数据或使用占位图。
3. **精准控时、非复读讲稿与诚实边界**：3 分钟以上汇报按 `usable_seconds = duration * 60 - 60` 分配每页 `seconds`；讲稿侧重口头衔接、读图指引与方法局限（避免照念页面要点），并记录 `omitted_items` 与 `>= 2` 条审稿向 `backup_qa`（混杂因素 + 外推边界）。
4. **母版隔离与非阻断落盘**：逐页装饰器与媒体异常相互隔离，绝不因单页异常清空母版；所有软校验（CI 区间/讲稿一致性、密度、PDF 几何告警）均写入 `warnings[]` 提示自纠，绝不将可打开成稿降级为 `partial`。

## 第 1 步：全量盘点论文、数据表、原图与模板（`init`）

```bash
S=/skills/weekly-skill/scripts/ppt_engine.py
python3 -B "$S" init --case /input/case.json --input /input --work /app/work --output /app/output
cp /app/work/deck-spec.starter.json /app/work/deck-spec.json
```

- 仅首次复制草稿，勿覆盖已有修订。
- 阅读 `/app/work/corpus-digest.md`（已置顶完整 `case.json` 与工单）、`/app/work/pptx-inventory.json`（模板母版、版式占位符、自动发现的 PDF 图坐标 `pdf_figure_candidates`）以及 `/input/case.json` 的 `output_contract`，确认听众、时长、目标页数、模板路径和要求的 `.pptx` / `.pdf` 输出名。

## 第 2 步：编排 `deck-spec.json`

标准学术叙事骨架：**标题与核心结论 → 研究痛点与科学缺口 → 实验/方法设计 → 核心定量证据（原生图/表/原图）→ 消融或机理洞察 → 局限边界与展望**。输入含模板时设 `mode: "from_template"` 与 `template_rel`，保留原生 `layout_index` 与母版色板。

以下为包含断言式标题、顶部 `kpi_cards`、双栏原生图表/表格/PDF 裁片、逐字 `source_anchors`、结构化 `speaker_notes`、时长 `seconds` 与 `contract_fields` 的标准片段（完整示例见 [assets/deck-spec-template.json](./assets/deck-spec-template.json)）：

```json
{
  "case_id": "CASE_01",
  "mode": "from_template",
  "template_rel": "conference_template.pptx",
  "output_pptx_name": "presentation.pptx",
  "deck_title": "Selective Cu-Ag Tandem Electroreduction",
  "audience": "Catalysis symposium (10 min)",
  "time_budget_minutes": 10,
  "slide_count_target": 8,
  "slides": [
    {
      "slide_number": 4,
      "layout_index": 1,
      "narrative_role": "core_quantitative_evidence",
      "title": "Tandem Cu-Ag doubles C2+ Faradaic efficiency to 88.4 ± 0.8%",
      "kpi_cards": [
        {"label": "C2+ FE", "value": "88.4 ± 0.8%", "delta": "+40.2 pp vs Bare Cu"},
        {"label": "95% CI", "value": "[87.6, 89.2]%", "delta": "n = 6 replicates"}
      ],
      "media_side": "right",
      "bullets": [
        "**Selectivity gain**: C2+ FE reaches 88.4 ± 0.8% (95% CI [87.6, 89.2]) at -0.85 V vs RHE.",
        "**Stability boundary**: 50 h continuous test performed only in 1 M KOH flow cell."
      ],
      "chart": {
        "source_rel": "metrics.csv",
        "category": "Catalyst",
        "series": ["C2_FE_pct"],
        "kind": "column",
        "axis_title": "C2+ FE (%)",
        "evidence": [{"label": "Cu-Ag", "series": "C2_FE_pct", "unit": "%", "anchor": 1}]
      },
      "seconds": 75,
      "speaker_notes": {
        "transition": "Having established the tandem site geometry, we now examine C2+ selectivity.",
        "emphasis": "Direct attention to the right bar: Cu-Ag reaches 88.4 ± 0.8% vs 48.2% on bare Cu.",
        "backup": "Note that durability beyond 50 h and neutral-pH media remain untested."
      },
      "source_anchors": [
        {"source_rel": "paper.pdf", "page": 4, "locator": "p. 4", "quote": "Cu-Ag achieved 88.4 ± 0.8% C2+ FE (95% CI [87.6, 89.2]) versus 48.2% on bare Cu over 50 h in 1 M KOH."}
      ],
      "uncertainty_note": "Tested at laboratory flow-cell scale (5 cm2) in alkaline electrolyte only."
    }
  ],
  "omitted_items": ["Extended XPS deconvolution tables deferred to backup slides due to 10-min limit."],
  "backup_qa": [
    {"question": "Does Ag leaching degrade performance past 50 h?", "answer": "ICP-MS post-50 h showed <1.2% Ag loss; longer 500 h industrial tests remain future work."}
  ],
  "contract_fields": {}
}
```

### 每页媒体组件四选一（至多一种）
- **`chart`**：绑定 CSV/TSV 生成带内嵌工作簿的原生可编辑图表，关键数据点可用 `chart.evidence` 绑定锚点防串数。
- **`table`**：`{"headers": [...], "rows": [...]}` 或 `{"source_rel": "results.csv", "columns": [...], "max_rows": 8}`，比例归一化列宽、主题色表头与斑马纹。
- **`image_rel` / `pdf_crop`**：绑定 `/input/` 真实实验原图或 `init` 发现的 PDF 裁片（`{"source_rel": "paper.pdf", "page": 3, "rect_pt": [x0, y0, x1, y1]}` + `caption` + 同页锚点），等比锁死不拉伸。
- **纯逻辑页**：精炼要点 + 顶部 `kpi_cards` + 自动页底来源脚注。

## 第 3 步：非阻断构建、PyMuPDF 几何审计与整册视觉验收（`build`）

```bash
S=/skills/weekly-skill/scripts/ppt_engine.py
python3 -B "$S" build --spec /app/work/deck-spec.json --index /app/work/material-index.json \
  --case /input/case.json --input /input --work /app/work --output /app/output
python3 -B /app/output/verify_pptx_deck.py /app/output /input
```

1. **非阻断落盘与自纠**：默认模式（不加 `--strict`）下始终产出可编辑 `.pptx`、真 PDF、逐页 PNG、`deck_contact_sheet.png`、`page-audit.json`、`evidence-map.md/.csv`、`claim-source-map.json`、`speaker-notes.md` 与 `result.json`（只要成稿有效且满足契约，`status` 保持 `"completed"`）。若 stdout 打印 `BUILD NEEDS_FIX`，按逐条 `[FIX]` 清单修订 `deck-spec.json` 重跑（最多 2 轮）。
2. **CI 区间与讲稿一致性审计**：引擎自动检测倒置/跨锚点拼凑的置信区间以及讲稿与正文/原文 `±` 误差冲突，作为非阻断 `warnings[]` 与 `claim-source-map.json["ci_notes_warnings"]` 输出，绝不阻断交付。
3. **PyMuPDF 渲染后几何审计与安全 `fixfit`**：若容器具备 LibreOffice 与 PyMuPDF，构建后自动检查真实 PDF 页面的文本-文本重叠、文本-前景图重叠、页边界裁切与过度拥挤，将结构化指标写入 `page-audit.json["pages"][i]["pdf_geometry"]` 与 `pdf_geometry_summary`；若正文出界，自动最多执行 2 轮标题/页脚零误伤 `fixfit`（保底 `>= 13 pt`）。
4. **整册目检**：查看 `/app/output/deck_contact_sheet.png` 与 `page-audit.json`，确认零遮挡、零裸露 Markdown、零缺失图元。

## `output_contract` 交付核对清单
- [ ] **主文件命名**：`/app/output/` 中的 `.pptx`（及要求的 `.pdf`）与 `output_contract` / `task.md` 指定文件名一致（引擎自动对齐 `presentation.pptx` 等契约名）。
- [ ] **契约字段**：核对 `result.json` 的 `case_id`、`status == "completed"`、`primary_pptx`、`actual_slide_count`、`deliverables` 与自定义 `contract_fields`。
- [ ] **溯源与校验**：确认 `evidence-map.md`、`claim-source-map.json`、`speaker-notes.md`、`page-audit.json` 与 `delivery-hashes.json` 齐全，且 `verify_pptx_deck.py` 返回 `VERIFY PASS`。
