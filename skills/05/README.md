# Figure Series Style Unifier (`figure-series-style-unifier` v4.1.1)

面向 **G01 科研绘图·系列图的素材与风格统一** 的轻量双脚本引擎（`scripts/series_style_engine.py` + `scripts/core_guardrails.py`），在一个简洁闭环内统一支持 **Path A 矢量重排**、**Path B 锁定配置新图编排** 与 **Path C 缺失必选图生图请求与无摩擦回填**，并支持增量 `inherit-config` 沿用。

## 核心能力
- **`init` 智能盘点与区分**：自动区分同目录 `series_*.svg` 与素材 SVG，解析多形态 `assets_map.json`（含 `required_counts` / `stage_to_asset`）、`style.json`、`terms.csv` 与 `resources.yaml`，自动识别 `output_contract` 中缺失的必选新图。
- **`inherit-config` 增量复用**：不可变继承既有 `style_config.json` 与 `asset_mapping.json`，支撑新增/替换单图 100% 风格一致。
- **`build` 三路径统一与交付**：CSS `<style>` 剥离内联（含 `:root` 变量、`var()`、`rgba()`/`hsl()`/命名色）、严格色板/字体/线宽/圆角锁、`<symbol>`/`<use>` 复用（含组内标签保留与 `label_ancestor` 回退及 `required_counts` 核验）、Path B `compose_figures` 编排、Path C `image_model_requests.json` 与回填、扁平/嵌套契约路径自动路由、色卡联图 `series_contact_sheet.png` 及全套可复用交付产物（`style_config.json`、`asset_mapping.json`、`series-style-guide.md`、`panel-audit.csv`、`label-changes.csv`、`result.json`）。

## 离线复核
```bash
python3 -B -m unittest discover -s tests -v
python3 -B benchmarks/run_ablation.py
```
