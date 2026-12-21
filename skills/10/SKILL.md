---
name: slide-template-adapter
description: Native academic PPTX template migration and template-based deck builder with cover/picture-aware layout selection, hybrid placeholder inheritance (zero ghost placeholders), non-invasive 2D edge-band probing, card/group/table/theme-aware WCAG contrast adaptation, 4:3/16:9 narrow-canvas scaling, internal slide hyperlink rebinding, single-pass auto-reverting font micro-refit (titles/body/tables), SVG & rotated PDF support, batch-consistency & active-font-substitution audit, and per-slide adaptation/evidence reports.
license: MIT
metadata:
  version: "7.1.0"
  compatibility: "Python 3.9+ with python-pptx, Pillow (optional PyMuPDF / LibreOffice)"
---

# 学术演示稿模板适配引擎（Slide Template Adapter v7.1.0）

> 预算护栏：**64 请求 / 900 秒 / 16,384 tokens**。两命令闭环：**盘点 (`init`) → 选定模式编排 (`deck-spec.json`) → 原生构建、实测微调与验收 (`build`)**；样例见 [assets/deck-spec-template.json](./assets/deck-spec-template.json)，字段字典见 [references/domain-rules.md](./references/domain-rules.md)。

## 核心原则
1. **真实母版/占位符继承 + 零模板改写**：直接基于目标 `template.pptx` 真实母版、色板与版式成稿（保存后核验 `template_xml_changed == []`）；封面页自动匹配 `Title Slide` 副标题版式，内容页优先继承原生占位符（对象多于占位符时先将核心正文绑入占位符并清理多余空占位符，杜绝幽灵空框），安全边距内的干净框保持零扰动。
2. **智能对比度与非侵入式页眉避让**：深浅背景翻色同时覆盖模式 A/B 的文本框、卡片/组合、背景图 `blipFill`、母版 `txStyles` 与**透明单元格表格**，仅对真实低对比度（WCAG < 3.0）文字翻色；具备 LibreOffice+PyMuPDF 时实测母版/版式页眉页脚（缺失时自动平滑回退 XML），模式 B 媒体与正文同样严格避让页眉页脚并优先自动绑定第二原生占位符。
3. **单次安全字号微调（不优即回退）**：仅当实测标题/正文/表头/表体越框（`> 3.5 pt`）或触及页边且未列于 `lock_size_ids` 时执行最多 1 轮微调（保底：标题 `>= 16 pt`、正文 `>= 11 pt`、表头 `>= 9.5 pt`、表体 `>= 9.0 pt`）；未严格降溢出即自动回退初稿。
4. **100% 原生保真 + 批量一致性与证据可核验**：完整保留精确页数、原生图表与内嵌 `.xlsx`（负值柱安全）、合并单元格表格、图片裁切、`.svg` 光栅化、旋转 PDF 裁图、组合图形、跨页内部链接与讲稿；自动输出 `template-adaptation-audit.json`（含 `batch_consistency`）、`template-adaptation-report.md`（逐页偏差记录）与 `evidence-map.md`。

## 第 1 步：盘点目标模板、原稿与材料（`init`）

```bash
S=/skills/weekly-skill/scripts/ppt_engine.py
python3 -B "$S" init --case /input/case.json --input /input --work /app/work --output /app/output
cp /app/work/deck-spec.starter.json /app/work/deck-spec.json
```

仅首次复制草稿。阅读 `/app/work/corpus-digest.md` 与 `/app/work/pptx-inventory.json`，核对目标模板 `masters[].layouts[].placeholders`（索引、`name`、占位符 `idx` 与边界）及源稿每页对象的整数 `shape_id`。

## 第 2 步：编排 `deck-spec.json`（双模式任选其一）

### 模式 A：原稿迁入目标模板（同时提供 `starting_deck_rel` + `template_rel`）
- **A1 零配置全册自动迁移（首选）**：设 `"mode": "from_template"` 与 `"slides": []`，引擎自动按原页序迁移全部页面、智能匹配封面/图文版式、执行窄画布比例适配，并原样保留页数、讲稿、图表/工作簿、合并表与裁切图：
```json
{"case_id": "ADAPT_01", "mode": "from_template", "template_rel": "target_template.pptx", "starting_deck_rel": "starting.pptx", "output_pptx_name": "presentation.pptx", "slides": []}
```
- **A2 显式版式/槽位与论文证据映射**：当输入同时提供源论文/CSV 或需定点指定版式时，列出 `source_slide`、`master_index`/`layout_index`/`layout_name`、可选 `lock_size_ids`、`slots` 与 `source_anchors[]`（自动同步写入 `evidence-map.md`）。
- *(兜底：仅当必须完全保留复杂相对组合构图而跳过目标占位符时，才使用 `"mode": "adapt_existing"`。)*

### 模式 B：无原稿，基于论文/数据套模板新建（仅 `template_rel`，省略 `starting_deck_rel`）
```json
{
  "case_id": "BUILD_01", "mode": "from_template", "template_rel": "target_template.pptx",
  "output_pptx_name": "presentation.pptx", "audience": "同行评审", "time_budget_minutes": 8,
  "slides": [
    {"slide_number": 1, "layout_index": 0, "narrative_role": "title", "title": "研究主标题", "bullets": ["副标题与作者单位"], "seconds": 45, "speaker_notes": "开场导引。", "source_anchors": [{"source_rel": "paper.pdf", "locator": "p1", "quote": "关键原句"}]},
    {"slide_number": 2, "layout_index": 1, "narrative_role": "results", "title": "核心实验结果", "bullets": ["结论要点：保留精确数值与单位"], "seconds": 90, "chart": {"kind": "column", "source_rel": "metrics.csv", "category": "Method", "series": ["Score"]}, "speaker_notes": "解读图 1 数据。", "source_anchors": [{"source_rel": "metrics.csv", "locator": "row2", "quote": "Method,Score"}]}
  ],
  "omitted_items": ["补充消融细节移入备份"], "backup_qa": [{"question": "鲁棒性边界？", "answer": "见附录表。"}]
}
```
*(每页可选 `table` / `chart` / `image_rel` / `pdf_crop` 四选一，支持 `.svg` 与旋转页 PDF 裁图，也可用 `layout_name` 替代 `layout_index`。)*

## 第 3 步：构建、实测微调与验收（`build`）

```bash
S=/skills/weekly-skill/scripts/ppt_engine.py
python3 -B "$S" build --spec /app/work/deck-spec.json --index /app/work/material-index.json \
  --case /input/case.json --input /input --work /app/work --output /app/output
python3 -B /app/output/verify_pptx_deck.py /app/output /input
```

1. **适配台账与逐页偏差**：核查 `template-adaptation-audit.json`（`template_xml_changed == []`、`batch_consistency`、`edge_band_probe`、`micro_refit`、`contrast_adaptations`、`font_substitution_audit`、`pdf_geometry_summary`）、`template-adaptation-report.md`、`evidence-map.md` 与 `slide-diff-ledger.json`（`reopened_verified: true`）。
2. **视觉目检**：查看 `/app/work/before_after_diff.png` 与 `/app/output/deck_contact_sheet.png`（无 LibreOffice/PyMuPDF 时加 `--no-preview` 仍正常成稿）。

## `output_contract` 交付核对清单
- [ ] **主文件命名**：`/app/output/` 中的 `.pptx`（默认 `presentation.pptx`）与 `.pdf` 与 `output_contract` / `task.md` 一致。
- [ ] **状态与保真**：确认 `result.json["status"] == "completed"`、`template_xml_changed == []`、`batch_consistency` 健康、页数与讲稿完整无损。
- [ ] **完整性验证**：确认 `template-adaptation-audit.json`、`template-adaptation-report.md`、`evidence-map.md`、`slide-diff-ledger.json`、`validation.json` 齐全，且 `verify_pptx_deck.py` 返回 `VERIFY PASS`。
