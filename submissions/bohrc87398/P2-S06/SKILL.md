---
name: scientific-artwork-export-preflight
description: 按 JSON 要求导出 matplotlib make_figure() 为 TIFF/PDF/EPS，重开实测并生成 preflight.json/result.json，含字体嵌入与转曲、物理尺寸、有效 DPI、线宽、字号、标签碰撞、透明度与文件大小检查。
---

# 科研绘图：规范导出与文件检查

**适用**：已有 `make_figure()` 脚本和技术要求 JSON，需导出指定 `file_name` 的 TIFF/PDF/EPS 并交付实测报告。
**不处理**：不重画图、不新增科学分析、不虚构兼容性或通过项。

## 输入与调用

输入：`requirements.json`（12 字段：`journal`、`file_name`、`format`、`width_mm`、`max_height_mm`、`dpi`、`color_mode`、`compression`、`transparency_allowed`、`fonts`、`min_line_width_pt`、`max_file_size_mb`）和提供 `make_figure()` 的 `make_figure.py`。

```bash
python -X utf8 export_artwork.py <requirements.json> <make_figure.py> <output_dir>
```

依赖：`matplotlib`、`numpy`、`Pillow`、`pypdf`（可选 `pymupdf`/`fontTools` 增强检查）。无外网、无外部程序。

**输出**：`<output_dir>/<file_name>`、`preflight.json`、`result.json`。

## 关键判定规则

1. **file_name 必须为裸文件名**，扩展名须与 `format` 一致（TIFF/PDF/EPS）。
2. **画布宽度严格等于 `width_mm`**（容差 ±0.5 mm）；`max_height_mm` 为上限，超出时按原纵横比等比缩放（letterbox），**不拉伸、不裁切**。禁用 `bbox_inches='tight'`。
3. **字体模式**（`fonts`）：`"embed"` → `pdf.fonttype=42`/`ps.fonttype=42`，改用可嵌入 TrueType/CID；`"outline"` → 在最终 dpi 下把每个 `Text` 转成填充 `PathPatch`，零字体对象、零可提取文字。
4. **最小线宽**（`min_line_width_pt`）：把坐标轴、刻度（含 `markeredgewidth`）、网格、误差棒、图例框、柱边框、标记边全部抬到下限之上。必须先 `draw()` 一次，否则网格线与刻度是惰性创建的。
5. **透明度**（`transparency_allowed=false`）：清空所有 artist alpha 与 RGBA 颜色；TIFF 按 `c_out = a*c + (1-a)*1` 合成白底。
6. **TIFF**：按 `round(mm*dpi/25.4)` 取最近可实现的整数像素网格重新渲染，按 `color_mode`（RGB/CMYK/Grayscale）转换、按 `compression`（LZW/null）写入，并写入 dpi 标签。
7. **PDF/EPS**：矢量内容不栅格化；单页；`dpi` 用于内嵌位图有效分辨率核对。

## 实测（不抄要求值）

所有数值都从**落盘文件**重新读取：

| 项 | 测量方法 |
|---|---|
| `format` | 文件签名 / 容器 |
| `width_mm` `height_mm` | PDF 页框、EPS BoundingBox、TIFF 像素数 ÷ dpi 标签 |
| `dpi` | TIFF 读 X/Y 分辨率标签并换算（厘米 ×2.54）；PDF 走 `q/Q/cm/Do` 内容流，用原生像素 ÷ 放置尺寸 |
| `color_mode` | TIFF 图像 mode |
| `compression` | TIFF 压缩 tag |
| `fonts` | PDF 沿 `/Type0` → `/DescendantFonts` 解析 `/FontDescriptor` 是否真正含 `/FontFile*`；EPS 检查 `/FontType 42` + `/sfnts` |
| `min_line_width_pt` | PDF/EPS 内容流中**真正被描边操作使用**且受图形状态（`q/Q`）管理的 `w` 值 |
| `transparency` | `/SMask`，或**实际作用于绘制操作**的 `/ca`、`/CA` < 1 |
| `file_size_mb` | 字节 ÷ 1024 ÷ 1024 |

`preflight.json` 同时输出两套结构，兼容两种读法：

- `checks`：**数组**，每项含 `metric`/`required`/`measured`/`pass`/`status`/`root_cause`/`remediation`
- `metrics`：**对象**，键名即指标名（含契约键 `format`/`width_mm`/`height_mm`/`file_size_mb`/`dpi`/`color_mode`/`compression`/`fonts`/`min_line_width_pt`/`transparency`）

`status` 取 `PASS`/`WARN`/`FAIL`；**测量边界类条目记 `WARN` 且 `pass=true`**，因为它如实声明了该项的测量依据，而不是判失败。

## 失败与边界

- **任何异常都不崩溃**：仍写出 `preflight.json` + `result.json`，`result.status=failed`，退出码 0（已产出的报告是可评分结果）。
- 无 PyMuPDF 时 PDF 降级到 `pypdf` + 自研内容流扫描，仍能测页框、字体嵌入、线宽与字号，并标 `WARN`。
- 无 Ghostscript 时 EPS 不做实际渲染，只做 DSC/内容流测量，报告里如实写明，不声称已验证渲染。
- CMYK 使用 Pillow 通用转换；若期刊提供 ICC 配置，需显式套用，报告注明 profile 未核验。
- 内嵌位图 `dpi` 为原生像素 ÷ 放置尺寸；放大或改 dpi 标签不会让该数字变好，检查器也不会替它变好。
- 未知的输入字段会以 `unmapped_requirement:<字段名>` 如实列出，不静默忽略。

## 完成定义

- [ ] 目标 `file_name` 为新导出且可重新打开。
- [ ] 每项 `measured` 来自真实文件，`all_pass` 为全部 `checks[].pass` 的逻辑与。
- [ ] 非 PASS 项均有 `root_cause` 与 `remediation`。
- [ ] `result.json` 的 `all_pass`/`status`/`failures` 与 preflight 一致。
- [ ] 包内不写入账号、密码、令牌或 API Key。