---
name: figure-series-style-unifier
description: Unify scientific figure series with shared reusable vector assets, locked palette/typography/strokes/corner-radii, and canonical terminology (G01). Supports three execution paths in one lightweight engine — Path A deterministic SVG restyling (CSS <style> strip/inline, same-dir asset/series disambiguation, <symbol>/<use> binding with object-label fallback and required_counts audit), Path B editable new-figure composition from locked configs, and Path C missing-figure image-model prompt & seamless backfill — plus incremental inherit-config, flat/nested output_contract routing, swatch contact-sheet review, and reusable style/asset delivery.
license: MIT
metadata:
  version: "4.1.1"
  compatibility: "Python 3.9+ with Pillow (optional cairosvg / pymupdf / rsvg-convert)"
---

# 科研绘图｜G01 系列图素材复用与风格统一（v4.1）

> 预算护栏：**64 请求 / 900 秒 / 16,384 tokens**。基于轻量双脚本引擎（`series_style_engine.py` + `core_guardrails.py`），按 **盘点锁规 (`init` / `inherit-config`) → 三路径统一与增补 (`Path A / B / C`) → 量化复核与契约交付 (`build` + `verify`)** 三步闭环执行。详尽规则与提示词模板见 [references/domain-rules.md](references/domain-rules.md)。

## 不可违背的 4 条硬红线

1. **科学内容与拓扑零篡改**：完整保留原有对象数量、阶段顺序、布局朝向、箭头起点/方向/虚实线、数值、单位大小写（`mW`≠`MW`、`mg`≠`Mg`）、比较符、上下标与限定语；绝不臆造科学内容。
2. **指定素材与样式真复用**：同一对象跨图使用案例提供的同一素材（`<symbol>`/`<use>` 复用）与同一套锁定视觉规则（`style_tokens` + `color_remapping` + `term_replacements` + `assets_map`），禁止用粗糙自绘替代给定素材。
3. **零旧样式残留**：统一后的 SVG 必须剥离并内联旧 `<style>` CSS（含 `:root` 变量、`var()`、`rgba()`、`hsl()` 与命名色），不留 off-palette 杂色或未统一字体。
4. **如实交付与契约对齐**：文件名（扁平或嵌套如 `figures/series_a.svg`）与 `result.json` 顶层字段严格对齐 `/input/case.json` 的 `output_contract`；交付真实图稿与可复用配置，不虚报生图调用。

---

## 第 1 步：盘点输入、区分素材与系列、锁定复用配置

```bash
SKILL_DIR="${SKILL_DIR:-/skills/weekly-skill}"
python3 -B "$SKILL_DIR/scripts/series_style_engine.py" init \
  --case /input/case.json --input /input --work /app/work --output /app/output
cp /app/work/series-spec.starter.json /app/work/series-spec.json
```

> 仅首次复制 starter 规格，后续直接在 `/app/work/series-spec.json` 编辑，勿覆盖。

阅读 `/app/work/corpus-digest.md`（已汇集 `environment/resources.yaml`、自动区分同目录 `series_*.svg` 与独立素材 SVG、`style.json`、`assets_map.json`（支持扁平/嵌套/列表与 `required_counts`）、`terms.csv`、各图 `off_palette` 偏差以及 `output_contract` 中输入缺失的必选新图 `missing_required_figures`）。

- **增量新增/替换场景**：若输入已提供既有系列的 `style_config.json` 与 `asset_mapping.json`，先运行不可变继承，确保新增/替换图 100% 沿用锁定配置：

```bash
SKILL_DIR="${SKILL_DIR:-/skills/weekly-skill}"
python3 -B "$SKILL_DIR/scripts/series_style_engine.py" inherit-config \
  --style /input/style_config.json --mapping /input/asset_mapping.json \
  --out-style /app/work/style_config.json --out-mapping /app/work/asset_mapping.json \
  --spec /app/work/series-spec.json
```

---

## 第 2 步：按需选择三路径写入 `/app/work/series-spec.json`

### Path A — 现有 SVG 系列原地统一（默认主路径）
- 填写 `target_svgs`（仅列系列主图，排除素材 SVG）、`style_tokens`（锁定 `font_family`、`palette`、`stroke_width`、`corner_radius`、`background`）、`color_remapping`、`term_replacements`（自动幂等应用）与 `protected_by_file`。
- **素材自动绑定**：设 `"auto_bind_assets": true`（默认开启，可设 `false` 或指定列表）时，引擎自动通过 `id` / `class` / `data-object` / `stage_to_asset` 匹配 `<g>` 槽位；若 `<g>` 缺少属性，自动按组内 `<text>` 标签回退匹配（如 `"Sample Tube"` ↔ `sample_tube`），注入统一着色的 `<defs><symbol>` + `<use>`，同时完整保留原有文字标签、坐标变换与箭头，并自动核验 `required_counts`。显式槽位绑定仍可通过 `asset_bindings` 指定。

### Path B — 基于锁定配置编排全新可编辑 SVG（`compose_figures`）
若任务要求新增一张可由给定素材与节点关系表达的系列图（如缺失的 `series_c`），在 `/app/work/series-spec.json` 添加 `compose_figures`（支持 `row` / `column` / `grid` 布局、`count` 多实例与自定义 `edges`）：

```json
{
  "compose_figures": [
    {
      "id": "series_c",
      "title": "Lab workflow: integrated assay",
      "caption": "Series C — composed from locked assets",
      "layout": {"type": "row", "canvas": [1100, 640], "connect_sequence": true, "margin": 80, "gap": 90},
      "objects": [
        {"id": "sample_tube", "asset": "sample_tube", "label": "Sample Tube", "count": 1},
        {"id": "incubator", "asset": "incubator", "label": "Incubator"},
        {"id": "plate_reader", "asset": "plate_reader", "label": "Microplate reader"}
      ],
      "output_svg": "figures/series_c.svg",
      "output_png": "figures/series_c.png"
    }
  ]
}
```

### Path C — 缺失必选图自动探测、平台生图与无摩擦回填
当输入为位图，或 `missing_required_figures` 需要生图模型新绘制（无法仅用 `compose_figures` 表达）时：
1. 先运行一次 `build`：引擎自动生成已统一系列图，并为每张仍缺失的契约图输出 `/app/work/image_model_requests.json`（含锁定色板 hex、字体、对象素材列表、`--ref` 参考图路径与风格锚定提示词）。
2. 按 `environment/resources.yaml` 调用平台生图模型（同时传入已统一参考图与给定素材图），将成图写入 `/app/work/generated/`，然后在 `series-spec.json` 的 `external_figures` 登记回填（优先 `generated_svg`，位图填 `generated_image`，无需手工粘贴任何校验哈希）：

```json
{
  "external_figures": [
    {"id": "series_c", "generated_svg": "/app/work/generated/series_c.svg"}
  ]
}
```

---

## 第 3 步：构建交付、联图色卡复核与独立验收（`build` + `verify`）

```bash
SKILL_DIR="${SKILL_DIR:-/skills/weekly-skill}"
python3 -B "$SKILL_DIR/scripts/series_style_engine.py" build \
  --spec /app/work/series-spec.json --case /input/case.json \
  --input /input --work /app/work --output /app/output
python3 -B /app/output/verify_series_style.py /app/output
```

打开 `/app/work/series_contact_sheet.png`（顶部带锁定色板色卡条 + 全系列并排缩略图）逐图完成终检，再对照以下清单收口：

### `output_contract` 与质量终检清单
- [ ] **路径与产物齐全**：所有系列图已按契约路由至扁平（`series_a.svg`）或嵌套（`figures/series_a.svg`）路径，并生成可复用 `style_config.json` / `unified-style-config.json`、`asset_mapping.json` / `assets-mapping.json`、`series-style-guide.md`、`panel-audit.csv`、`label-changes.csv` 与 `result.json`。
- [ ] **零样式/素材漂移**：`consistency_audit` 确认 `uniform_font_family == true`、`remaining_style_blocks == []`、`off_palette_colors_by_panel == {}`、`remaining_source_terms == {}` 且 `asset_count_audit.passed == true`。
- [ ] **科学保真无损**：对象数量、阶段顺序、箭头方向与虚实、数值与单位大小写 100% 保持原样；若发现单图偏差，仅定点修正后重跑至 `BUILD PASS`（软警告不阻断交付），在最终回复中简明汇总改动、复用配置与交付路径。
