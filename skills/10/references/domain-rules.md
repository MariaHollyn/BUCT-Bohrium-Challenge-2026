# 学术演示稿模板适配操作细节（v6.1.0）

## 1. 模式 A：已有源稿迁入目标模板（`starting_deck_rel` + `template_rel`）

- **零配置自动迁移 (`slides: []`)**：指定 `mode: "from_template"`、`starting_deck_rel` 与 `template_rel` 且 `slides` 留空时，引擎自动按原顺序映射源稿全部页面、自动对齐 `slide_count_target`、择优匹配目标版式并分配对象与讲稿。
- **显式版式与槽位映射**：按成稿顺序列出每个 `source_slide` 一次，可用 `master_index`、`layout_index`、`layout_name` 选版式，用 `slots: [{"shape_id": ..., "idx": ... | "box": [l, t, w, h]}]` 精细摆放，自由文本标题可用 `title_shape_id` 标明；支持 `lock_size_ids` 锁定指定对象字号。
- **整页等比迁移 (`adapt_existing`)**：需要保留源页整体相对坐标、组合图与裁切位置时使用 `mode: "adapt_existing"`，可配 `layout_map`（页码字符串映射目标版式索引）。
- **非侵入式真 PDF 整行页眉/页脚实测与窄画布自动收进**：具备 LibreOffice 与 PyMuPDF 时，自动渲染空白目标版式并按词级 2D 边界框实测母版/版式固定页眉与页脚的真实渲染范围；仅当页眉/页脚与目标占位框存在真实水平重叠或占位框越出画布时才执行局部成组收进（已在画布内且无碰撞的干净模板占位框保持原始坐标零扰动），目标母版、版式与主题 XML 保持 100% 原样；无预览或 `--no-preview`/`--skip-preview` 时平滑回退至 XML 几何测量。
- **卡片/组合/母版继承感知的深浅背景对比度适配**：自动识别目标页背景（跳过背景图 `blipFill` 防盲翻）、形状自身填充、`style/fillRef`、同页/同组底层包围卡片底色及母版 `txStyles` 继承字色；仅对真实低对比度（WCAG < 3.0）迁移文字自适应翻色并记入 `contrast_adaptations`，绝不误翻白色卡片上的深色文字。
- **原生对象保真与字体替换审计**：保留原生图表及内嵌 Excel 工作簿（新建柱/条图写 `invertIfNegative=0` 与 `autoZero`）、合并单元格表格、图片裁切、组合图形、外部与跨页内部超链接及全部原稿演讲者备注；导出后非阻断核查 `font_substitution_audit`。

## 2. 模式 B：基于论文与数据套模板新建（仅 `template_rel`）

省略 `starting_deck_rel`，指定 `mode: "from_template"` 与 `template_rel`，逐页提供 `slide_number`、`narrative_role`、`title`、`bullets`、`speaker_notes`、`source_anchors` 及可选媒体（`image_rel`、`table`、`chart`、`pdf_crop` 四选一）。目标模板原生页脚与页码完整保留，且自动启用窄画布收进、真 PDF 页眉页脚实测与单次字号微调。

## 3. 单次渲染后安全字号微调（Micro-Refit）与防退化回退

- 初次构建并渲染 PDF 后，逐页实测标题、正文与表头单元格的 PDF 字形边界框相对容器边界的溢出量（忽略旋转、竖排、含动态域或列于 `lock_size_ids` 的对象）。
- 默认安全字体下限：标题 `>= 16pt`（`title_min_pt`）、正文 `>= 11pt`（`body_min_pt`）、表头 `>= 9.5pt`（`table_header_min_pt`）。
- 检出越框时在临时目录执行**至多一次**有界降字号微调并重渲染复测：仅当实测溢出严格下降、零新增文本/图文碰撞、零突破字号下限且页眉页脚继承零退化时才采纳；否则干净回退初稿并将原因透明写入 `warnings[]` 与 `micro_refit` 台账。

## 4. 依据锚定、整行页眉页脚验真与非阻断交付

- `source_anchors` 支持 Markdown 章节标题、纯文本 `L3-L5`、PDF `Page 4` + `page: 4`、PPTX `Slide 2` + `slide: 2`。
- **整行页眉/页脚验真**：成稿 PDF 逐页校验实测页眉/页脚文本是否作为完整物理行留存在其原实测区域内，拒绝正文子串误匹配与碰撞行，异常仅记入 `warnings[]` 与 `edge_text_verification`。
- **默认模式（非 `--strict`）**：健康成稿（PPTX 可打开、回读通过、满足 `output_contract`）统一输出 `result.json["status"] == "completed"` 与 `withheld_pages == []`；所有软性审阅提示透明记入 `warnings[]`。
- **严格模式（`--strict`）**：用于自动化测试与对抗消融，将软性审阅告警升级为阻断错误。
