# G01 系列图素材复用与风格统一 — 领域规则、三路径参考与生图锚定模板（v4.1）

## 1. CSS `<style>` 剥离内联与色板锁规则
1. **完整 CSS 解析与剥离**：`harmonize()` 先解析全部 `<style>` 块（含 `:root` 自定义属性、`var(--x, fallback)`、元素/类/ID/属性选择器以及后代 `A B` 与直接子代 `A > B` 作用域），将匹配声明按 CSS 优先级内联至元素后移除旧 `<style>` 节点，杜绝旧 CSS 类覆盖或 off-palette 颜色泄漏。
2. **多格式色值归一**：自动将 `#rgb`、`#rgba`、`#rrggbbaa`、`rgb()`、`rgba()`（保留半透明 `fill-opacity`/`stroke-opacity`）、`hsl()`/`hsla()` 与 CSS 命名色归一为标准 6 位小写十六进制；显式 `color_remapping` 优先，其余非中性杂色在锁定调色板下自动按角色（背景/正文/箭头）或最近感知色映射，始终保留 `none`/`transparent`/`url(...)`、`stroke-dasharray`、`viewBox` 与 `<g>` 变换。
3. **圆角与线宽锁**：当 `style_tokens` 声明 `corner_radius`（或 `node_corner_radius`）时仅统一已圆角节点的 `rx`/`ry`（不改动全画布背景矩形与 `<ellipse>` 几何）；`stroke_width` 与 `connector_width` 分别锁定普通描边与带箭头连接线。

## 2. 同目录区分、多形态 `assets_map` 与 `<symbol>`/`<use>` 复用
1. **同目录智能区分**：即使 `sample_tube.svg` 等素材与 `series_a.svg` 位于同一目录，`init` 仍依据 `assets_map.json` 引用、路径关键词（`assets/`/`icons/`）及 `series_*`/`output_contract` 命名精准区分系列图与素材文件。
2. **多形态 `assets_map.json`**：同时支持扁平字典（`{"tube": "tube.svg"}`）、富对象字典（`{"tube": {"file": "...", "required_counts": {"series_a": 1}, "label": "Sample Tube", "aliases": [...]}}`）、嵌套结构（`{"assets": {...}, "stage_to_asset": {...}}`）与列表数组（`[{"id": "...", "file": "..."}]`）。
3. **标签回退与 `<symbol>`/`<use>` 注入**：优先按 `id` / `data-object` / `class` / `stage_to_asset` 匹配 `<g>`；若对象组缺少属性，则按组内 `<text>` 标签回退定位（`match: "label_ancestor"`），保留原有 `<text>` 标签、父级 `transform` 与外部箭头，将素材统一注册为 `<defs><symbol id="sym_..." viewBox="0 0 vw vh">` 并通过兼容 PyMuPDF 与 SVG 2.0 的 `<use href="#sym_..." xlink:href="#sym_..." width="vw" height="vh" transform="matrix(...)"/>` 复用，并核对 `required_counts`。

## 3. 科学符号不变量与优雅降级
1. **逐标签不变量**：`panel_check()` 严格核查每个 `<text>` 的数值、科学计数法、比较符（`<=`/`>=`/`≤`/`≥`/`±`）、反应箭头（`→`/`⇌`）、上下标、单位大小写（`mW`≠`MW`、`mg`≠`Mg`）以及 `protected_by_file` 整词片段。
2. **PNG 预览渲染链**：含 `<marker>`/`<pattern>`/`<mask>` 时优先 `rsvg-convert`，随后回退 `cairosvg` → `pymupdf`；若容器无任何 SVG 光栅化依赖，记录软告警而不阻断 SVG 交付。

## 4. 生图模型风格锁定提示词模板（Path C）
当存在输入缺失且无法仅靠 `compose_figures` 表达的必选新图时，先查看 `/app/work/image_model_requests.json`，按如下模板调用 `environment/resources.yaml` 声明的平台生图模型并附带 `--ref` 锚点图与素材图：

```text
Generate/update Figure <figure_id> in a unified scientific figure series matching the attached Style Reference
and reusing the exact supplied icon assets (<asset_list>).

Locked Series Style Rules (MUST stay 100% consistent across all figures):
- Visual style: clean scientific vector diagram, consistent stroke weight (<stroke_width>) & corner radius
- Color palette: <role=hex swatches from style_config.json>, Background=<background>
- Typography: <font_family>, crisp readable labels, zero overlap or clipping
- Shared object icons: keep identical shape, color, and proportions for <assets_to_reuse>

Exact Scientific Content to Preserve (DO NOT alter counts, order, directions, numbers, or units):
- Stages/Nodes (exact count & order): <...>
- Arrows & flow directions: <A -> B -> C>
- Exact labels & units: <...>
```

## 5. 位图可选自检配置（`raster_checks`）
```json
{
  "raster_checks": {
    "panel.png": {
      "size": [1536, 1024],
      "regions": [{"name": "module_a", "box": [120, 200, 480, 460], "min_ink": 0.01}],
      "arrows": [{"box": [490, 310, 610, 360], "direction": "right", "threshold": 100}]
    }
  }
}
```
