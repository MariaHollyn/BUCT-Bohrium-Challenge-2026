# 论文转学术 PPT 引擎（`paper-to-slides-architect` v4.1.2）

本次修订（v4.1.2）导入表格时校验重复表头、缺列和异常行宽。按实际导出文件报告预览状态，统一测试子进程的文本编码。

## 好任务
将长篇学术论文（PDF/Markdown/DOCX）、定量数据表（CSV/TSV）与实验原图转化为面向指定听众、页数和汇报时长的可编辑学术 PPT，是科研组会、学术会议与答辩中的高频刚需。通用 Agent 常出现文字墙堆砌、数值/单位/置信区间串写、破坏母版样式、讲稿照念要点以及因软告警阻断交付等问题。本 Skill 提供「全量盘点 → 循证编排 → 非阻断渲染与几何审计 → 独立验真」的端到端确定性流水线。

## 好作品
本 Skill 采用 `init → build + verify` 闭环（入口 [SKILL.md](SKILL.md)，完整字段与规则见 [references/domain-rules.md](references/domain-rules.md)），v4.1.1 在久经验证的精简稳定架构上完成四项精准升级：
1. **全量盘点与契约自动对齐（`init`）**：解析 `/input/` 论文、数据表、原图与 `.pptx` 模板，自动发现 PDF 嵌入图 `rect_pt` 与邻近图注，自动识别 `output_contract` / `task.md` 要求的 `.pptx` 输出文件名并预填 `deck-spec.starter.json`。
2. **母版隔离与非阻断高信噪比构建（`build`）**：逐页隔离 KPI 卡片、媒体、页脚与讲稿异常防止整册退化；支持顶部 `kpi_cards`、左右双栏 `media_side`、比例归一化原生表格、内嵌工作簿 CSV 图表、等比锁定原图/`pdf_crop`、结构化讲稿与 `usable_seconds` 控时；只要 PPTX 可打开且满足契约，`result.json["status"]` 始终保持 `"completed"`。
3. **非阻断 CI 区间与讲稿一致性审计**：自动识别倒置区间、跨锚点拼接区间、置信水平错配以及讲稿与正文/原文 `±` 误差冲突，输出至 `warnings[]` 与 `claim-source-map.json["ci_notes_warnings"]`，绝不阻断交付或降级为 `partial`。
4. **PyMuPDF 渲染后 PDF 几何审计 + 安全 `fixfit`**：当容器具备 LibreOffice 与 PyMuPDF 时，实测渲染 PDF 每页的真实文本块与前景图外框，检出文本-文本重叠、文本-图像重叠、页边界裁切与拥挤溢出，将结构化指标写入 `page-audit.json["pages"][i]["pdf_geometry"]` 与 `pdf_geometry_summary`；无 LibreOffice/PyMuPDF 时优雅降级为空操作。

## 好效果
- **全离线回归与对抗消融**：所有单元测试（覆盖逐页隔离、非阻断 CI/讲稿审计、PyMuPDF 真实 PDF 几何审计、CSV 图表/表格回读、安全 `fixfit` 与端到端契约对齐）与 8 项对抗消融探针 100% 通过。
- **真实渲染端到端实测**：在临时靶场完成 `init → build → verify` 全流程，真实调用 LibreOffice 导出 PDF、PyMuPDF 几何审计与 `deck_contact_sheet.png` 联图拼接，`status == "completed"` 且 `preflight_skill.py` 零错误零警告通过。
- **适用边界**：技术检查仅核验文件可打开性、几何边界与来源溯源，不替代同行评审对科学有效性的判断。
