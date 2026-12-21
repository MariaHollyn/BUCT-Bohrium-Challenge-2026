# 本地修订引擎演进记录（v4.1.0）

## 4.1.0
- 彻底移除因弱锚点触发的页面修订暂缓逻辑（`withheld_pages`），所有合法结构化编辑忠实落盘，未核验锚点以 `anchor_status: "unverified_warning"` 与 `warnings[]` 透明记录。
- 清晰分离真实结构性错误与软性审阅提示：当成稿正常打开、回读通过且满足 `output_contract` 时，`result.json["status"]` 保持 `"completed"`，摘要客观呈现修订详情（无冗余待复核前缀）。
- 新增 PyMuPDF 渲染后 PDF 几何审计（逐行文本碰撞、文本-前景图碰撞、页外裁切与拥挤度），写入 `page-audit.json["pages"][i]["pdf_geometry"]` 与 `pdf_geometry_summary`；支持 Windows/Linux 自动定位 LibreOffice。
- 增强 `output_contract` / `task.md` 文件名与结果字段自动对齐，完善 `edit_existing` 与 `from_template` 双模式体验。

## 3.3.x 基线能力（完整保留）
- CSV 单元格依据核对（唯一键、目标字段与物理行定位）、跨格式 run 改字保护手动换行与动态页码域、`replace_paragraphs`、`replace_cell`、`replace_image`、原生图表缓存与内嵌 Excel 工作簿回读验真、未改页 XML 哈希守护及 `starting_deck_backup.pptx` 自动备份。
