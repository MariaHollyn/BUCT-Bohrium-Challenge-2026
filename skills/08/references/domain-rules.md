# 学术 PPT 工程领域规则与规格字段字典（v4.1.2）

## 1. 证据锚定与易混数据核对
- **物理定位规则**：PDF 锚点填 `page` 与 `locator: "p. 3"`（二者必须一致）；Markdown 填精确唯一章节标题或 `L8-L12`；CSV/纯文本填行号 `L3`；源 PPTX 填 `slide` 与 `locator: "Slide 2"`。同一范围内重复短句须补上下文消除歧义。
- **跨行断词与千分位**：引擎自动处理行尾连字符断词与出版商千位空格分组，但仍须人工对照原 PDF 复核化学名与表列。
- **逐项防串数绑定**：
  - 文本防串数：`claim_links: [{"text": "East: 3 mm", "anchor": 1}]`（`anchor` 为 1-based 索引，核查引文含对应数值、单位与不等号）；
  - 图表单元格溯源：`chart.evidence: [{"label": "East", "series": "Reading", "unit": "mm", "anchor": 1}]`（加 `require_all_cells: true` 核查全部单元格）；
  - 下溢保护：图表非零极小值若在 float 下溢为 0 会主动报错，须先按声明单位换算。

## 2. 视觉组件、媒体入口与对象级编辑 / 迁移约束
- **`kpi_cards`**：顶部定量摘要卡片条（最多 4 张），格式 `[{"label": "C2+ FE", "value": "88.4 ± 0.8%", "delta": "+40.2 pp vs Bare Cu"}]`，引擎自动依据标题占位符底边计算卡片位置并将正文/媒体下移防遮挡；卡片数值同样纳入证据核查。
- **`media_side`**：`"left"`（左图右结论）或 `"right"`（左要点右图表/表格，默认）；自动保留页眉与页底来源脚注安全带。
- **`table`**：`{"headers": [...], "rows": [...]}` 或 `{"source_rel": "results.csv", "columns": [...], "max_rows": 8}`；采用比例归一化列宽（`sum(widths) == total_w`，杜绝第 0 列压扁），并自动继承母版主题强调色。
- **`chart`**：`{"source_rel": "data.csv", "category": "Site", "series": ["Rainfall (mm)"], "kind": "column|bar|line", "axis_title": "...", "axis_format": "0.0%"}`。
- **`pdf_crop`**：`{"source_rel": "paper.pdf", "page": 3, "rect_pt": [40, 100, 490, 370]}`（未旋转页左上角为原点的 PDF 点坐标，须配 `caption` 与同文件同页锚点）。
- **`edit_existing` 局部编辑（`patches` + `chart`）**：
  - `patches`: `[{"shape_id": 5, "old": "完整含单位原短语", "new": "新短语"}]`（严禁截断更长数字或单位的一半；严禁与整页 `title`/`bullets` 重写混用）；
  - 改图默认锁分类顺序、系列名/单位与轴上下界，仅工单明确授权时开启 `allow_category_change` / `allow_series_rename` / `allow_axis_change`；未改页面由 XML/图表/图片 SHA-256 严格守护。
- **`transfer` 跨模板对象迁移**：
  - `{"slide": 2, "shape_id": 7, "preserve_crop": true, "direct_labels": false}`：支持原生简单图表（保留内嵌工作簿、图例位置与轴顺序）、无合并单元格表格与原图；裁剪图须确认后设 `preserve_crop: true`；旋转/翻转/蒙版图须人工复核。

## 3. 控时、结构化讲稿、非阻断构建与安全 `fixfit`
- **非阻断交付**：默认模式（无 `--strict`）下，所有非致命格式/密度/锚点提示降级为 `validation.json["warnings"]`，只要 `slides[]` 非空即完整输出 `.pptx`、PDF/PNG 预览、`deck_contact_sheet.png`、`evidence-map.md/.csv`、`speaker-notes.md` 与 `delivery-hashes.json`。
- **控时**：`time_budget_minutes >= 3` 时，`usable_seconds = time_budget_minutes * 60 - 60`，`page-audit.json` 同时核算计划秒数与口语语速估算时长（英文约 135 词/分、中文约 210 字/分）。
- **结构化讲稿**：`speaker_notes` 可填纯字符串，也可填 `{"transition": "承上启下句", "emphasis": "读图与核心结论强调", "backup": "延伸细节与边界提醒"}`；讲稿内计时提示（如 `60 seconds`、`Slide 2`）不会误触发论文数值报错；若讲稿与要点 Jaccard > 0.72 会给出非阻断去复读预警。
- **省略日志与敌对 Q&A**：顶层可写 `omitted_items: ["省略内容及原因"]` 与 `backup_qa: [{"question": "混杂因素/外推性提问", "answer": "有据回应"}]`，自动汇入 `speaker-notes.md` 与 `result.json`。
- **标题/页脚零误伤 `fixfit` 与 PyMuPDF PDF 几何审计**：`from_template` 模式下 LibreOffice 导出真 PDF 后，PyMuPDF 自动执行两项后验检查：(1) 排除页眉/页脚安全带检出正文区真实出界并最多执行 2 轮温和正文缩调（严禁触碰 `idx == 0` 标题、页脚/页码占位符与母版继承字号，正文保底 `>= 13 pt`）；(2) 实测每页真实文本块与前景图边界框，检测文本-文本重叠、文本-图像重叠、页外裁切与拥挤溢出，输出至 `page-audit.json["pages"][i]["pdf_geometry"]` 与 `pdf_geometry_summary`（均为非阻断提示，缺少 LibreOffice/PyMuPDF 时静默跳过）。
- **CI 区间与讲稿一致性非阻断审计**：自动核对显式置信区间（如 `95% CI [1.5, 2.7]`、`95% 置信区间（−2.5，−1.1）`）的端点顺序、置信水平及讲稿 `±` 误差与正文/原引的一致性，异常写入 `warnings[]` 与 `claim-source-map.json["ci_notes_warnings"]`，绝不阻断交付或降级为 `partial`。
