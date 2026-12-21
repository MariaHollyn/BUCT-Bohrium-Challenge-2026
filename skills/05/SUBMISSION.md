# 科研绘图·系列图的素材与风格统一（v4.1.1）

## 好任务

论文与汇报中的系列插图常出现同类对象画法不统一、旧 CSS 样式泄漏杂色、术语不规范，以及新增/替换单图时难以沿用既有风格与素材的问题。本 Skill 在保持轻量双脚本架构的前提下，覆盖“现有 SVG 系列统一（Path A）”、“基于锁定配置编排新图（Path B）”与“缺失必选图生图请求与回填（Path C）”三大场景，并支持 `inherit-config` 增量复用，在完整保留科学内容、对象数量、布局朝向、箭头方向与数值单位的前提下交付统一图稿与可复用配置。

## 好作品

以 [SKILL.md](SKILL.md) 为入口、双脚本引擎 `scripts/series_style_engine.py` + `scripts/core_guardrails.py` 驱动：
1. **零样式泄漏的 CSS 剥离内联与视觉锁**：解析并内联全部 `<style>`（支持作用域选择器、`:root` 变量、`var()`、`rgba()`/`hsl()` 与命名色）后剥离旧 `<style>` 块，统一锁定调色板、字体、线宽与圆角，同时保留 `viewBox`、`<g>` 变换、虚线、透明填充与科学文本。
2. **同目录素材区分与 `<symbol>`/`<use>` 智能复用**：自动区分同目录 `series_*.svg` 与素材 SVG，兼容扁平/嵌套/列表 `assets_map.json`（含 `required_counts` 与 `stage_to_asset`），支持含 `<text>` 的对象组与无属性标签回退（`label_ancestor`）注入兼容 PyMuPDF 与 SVG 2.0 的 `<symbol>`/`<use>`。
3. **三路径与契约原生对齐**：内置 `compose_figures` 新图编排、缺失契约图自动生成 `/app/work/image_model_requests.json` 与无校验摩擦回填、`inherit-config` 不可变继承、扁平/嵌套路径自动路由、顶部带色卡条的 `series_contact_sheet.png`，以及 `style_config.json`、`asset_mapping.json`、`series-style-guide.md`、`panel-audit.csv`、`label-changes.csv` 与 `result.json` 完整交付。

## 好效果

全部验证基于本地合成 SVG 与合成位图离线完成（0 失败、0 跳过）：
- 覆盖 CSS `<style>` 剥离与零杂色泄漏、同目录素材与系列区分、`label_ancestor` 标签回退绑定与 `required_counts` 校验、Path B `compose_figures` 新图编排、Path C 缺失图自动识别与无 `review.sha256` 回填、`inherit-config` 增量复用、扁平/嵌套契约路径路由、色卡联审图及 6 项反作弊消融探针。
- 限制说明：复杂滤镜或外部生图位图仍需结合 `/app/work/series_contact_sheet.png` 做人工目视复核。
