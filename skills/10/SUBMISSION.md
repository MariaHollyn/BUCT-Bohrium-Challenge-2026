# 学术演示稿模板适配引擎（`slide-template-adapter` v7.1.0）

## 好任务
研究者需要将已有演示稿批量迁入会议或机构指定模板（常伴随 4:3 ↔ 16:9 画布比例变化、深浅主题切换、超大固定页眉/页脚横幅、文字越框与表格/卡片变形），或直接基于论文、数据表与实验图（含位图/SVG/PDF 裁图）套用目标模板新建整册演示稿。核心难点在于既要**真实继承目标模板的母版、版式与占位符**（绝不改写模板 XML），又要确保整册批量一致性、图文与源材料严格可追溯、以及导出 PDF/PNG 与 PPTX 渲染一致且可独立复核。

## 好作品
本 Skill 采用 `init → deck-spec.json → build + verify` 确定性闭环（入口 [SKILL.md](SKILL.md)，完整规则与字段见 [references/domain-rules.md](references/domain-rules.md)），由 `ppt_engine.py`、`adapter.py`、`geometry.py`、`native_deck.py`、`evidence.py` 与 `core_guardrails.py` 分工协作：
1. **智能版式选择与混合占位符继承**：封面页自动优先选择 `Title Slide` 副标题版式，图文页智能匹配图片占位符；当某页对象多于可用占位符时，先将核心正文绑入原生占位符（真正继承母版字号/字体/配色），再将其余对象分区排布并清理多余空占位符，彻底杜绝幽灵空框；保存后强制校验 `template_xml_changed == []`。
2. **2D 非侵入式页眉页脚探测与全对象对比度自适应**：利用 LibreOffice+PyMuPDF 实测母版/版式真实渲染页眉页脚边界（无渲染器时自动回退 XML 探测），模式 A 与模式 B 均严格尊重安全带（模式 B 自动绑定第二原生占位符）；深浅背景对比度自适应覆盖文本框、卡片/组合、背景图 `blipFill`、母版 `txStyles` 与**透明单元格表格**，仅对 WCAG < 3.0 真实低对比度文字翻色。
3. **单次安全字号微调（含表体）与全原生对象保真**：对标题/正文/表头/表体实测 PDF 字形边界框，越框 `> 3.5 pt` 且未锁定对象执行至多 1 轮有界微缩（未严格降溢出自动回退初稿）；16:9→4:3 窄画布缩放同步对表格与自选图形做有界字号联动缩放；完整保留原生图表与内嵌 `.xlsx`（负值柱安全）、合并单元格表格、图片裁切、`.svg` 光栅化、旋转页 PDF 裁图、跨页内部链接与全部讲稿。
4. **批量一致性、活跃字体替换与逐页偏差报告**：输出 `template-adaptation-audit.json`（含 `batch_consistency`、`font_substitution_audit`、`pdf_geometry_summary`）、`template-adaptation-report.md`（逐页偏差记录）、`evidence-map.md/.csv`、`before_after_diff.png` 与 `deck_contact_sheet.png`。

### 与基础 Agent / 通用工具的能力对照
| 维度 | 基础 Agent / 手动复制粘贴 | `slide-template-adapter` v7.1.0 |
|---|---|---|
| 母版与占位符继承 | 仅换封面或贴满自由文本框、遗留空占位符 | 封面/内容/图片智能选版 + 混合占位符继承 + 清理幽灵框 + `template_xml_changed == []` |
| 跨比例与深浅主题 | 4:3/16:9 越框压扁、深底黑字不可读 | 2D 页眉避让 + 卡片/透明表对比度自适应 + 有界缩放与单次防回退微调 |
| 批量一致性与导出核验 | 无整册一致性或字体替换记录 | 自动输出 `batch_consistency`、活跃字体替换审计、逐页偏差表与前后对比图 |

## 好效果
- **全量离线单元测试与 6 项对抗消融**：在本目录执行 `python -B -m unittest discover -s tests -v`（覆盖封面版式选择、3 对象入 2 占位符混合继承与零幽灵框、深色模板透明表与模式 B 翻色、高页眉避让、SVG 与旋转 PDF 裁图、4:3↔16:9 缩放与单次微调回退、原生图表工作簿/合并表/内部超链接回读、`batch_consistency` 与活跃字体审计）及 `benchmarks/run_ablation.py`（6/6 护栏探针），全部实测通过。
- **适用边界与已知限制**：需要标准可打开的 `.pptx` 模板；组合图/3D 特效图需人工复核；缺少 LibreOffice/PyMuPDF 时渲染预览与 PDF 几何审计自动平滑降级为 XML 探测并如实告警；本地测试仅验证工程能力，平台固定 3 案例与白板对照由组织方独立评测。
