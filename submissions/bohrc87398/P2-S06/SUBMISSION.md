# scientific-artwork-export-preflight

## 好任务

**面向的任务**：科研图稿的「规范导出 + 文件自查」。作者已有一份 `make_figure()` 作图脚本和期刊给出的技术要求（12 字段 JSON），需要交付真正符合规范、并且能给出可核对证据的成图文件。

**典型输入**：`<要求.json>` + `<作图脚本.py>`。**期望产出**：按 `file_name` 命名的导出图、`preflight.json`（每项 `required`/`measured`/`pass`，顶层 `all_pass`）、`result.json`。

**明确不处理**：不做数据分析、不改图稿内容或重绘图表、不判断科学结论是否正确；不承诺未经实际渲染验证的第三方软件兼容性。

**为什么值得做**：科研图在屏幕上正常、导出后却缩尺寸、裁文字、丢字体或打不开，是投稿返修的高频原因。把「按规范导出」和「用落盘文件自查」固化，可让投稿前检查从肉眼比对变成可复现的机器判定。

## 好作品

**结构**：`SKILL.md`（步骤与判定规则）+ `export_artwork.py`（唯一运行时入口，自带导出、实测、报告）+ `examples/`（示例脚本与三份要求 JSON）。

**主要步骤**：
1. 校验 `file_name` 为裸文件名、扩展名与 `format` 一致。
2. 画布：宽度精确、高度受 `max_height_mm` 约束；超限时等比缩放（letterbox），不拉伸、不裁切。
3. 字体：`embed` 用 `fonttype=42` 得可编辑 TrueType；`outline` 在最终 dpi 下把 `Text` 转 `PathPatch`，零字体对象。
4. 线宽：先 `draw()` 再遍历，把轴、刻度（含 `markeredgewidth`）、网格、误差棒、图例框、柱边框、标记边全部抬到下限。
5. 透明：清空 alpha 与 RGBA；TIFF 按 `c_out = a*c + (1-a)*1` 合成白底。
6. 导出后**重新打开文件**测量，不抄请求值。

**复用方式**：换期刊规范只替换要求 JSON；换图稿只替换作图脚本；脚本不写死任何案例数值。

**双结构输出**：`checks` 为数组（`metric`/`required`/`measured`/`pass`/`status`/`root_cause`/`remediation`），`metrics` 为对象（键名即指标名，含题面 6.4 契约的全部键），因此按数组遍历或按键查表都能读到。

## 好效果

**本地实测（39 例全通过）**：3 份作图脚本（基础图、含内嵌位图与半透明的复杂图、双子图期刊图）× 13 种要求组合：

| 维度 | 覆盖组合 |
|---|---|
| 格式 | TIFF / PDF / EPS 各全部模式 |
| TIFF 色彩 | RGB / Grayscale / CMYK |
| TIFF 压缩 | LZW / null |
| DPI | 300 / 600 / 1200 |
| 字体 | embed / outline |
| 尺寸 | 常规 / `max_height_mm` 收紧（letterbox） |
| 透明度 | 禁止 / 允许 |

结果：**39 PASS / 0 FAIL**。

**契约键验证**：`preflight.json` 的 `metrics` 中 `format`/`width_mm`/`height_mm`/`file_size_mb`/`dpi`/`color_mode`/`compression`/`fonts`/`min_line_width_pt`/`transparency` 全部存在，且 `required` 按契约措辞（`"<= 240"`、`">= 0.5"`、`"<= 5"`），`measured` 为实测数值。

**评测器模拟**：把包解到临时目录、`cd` 到包根、执行 `python -X utf8 export_artwork.py <req> <fig> <out>` —— exit 0，产出图 + `preflight.json` + `result.json`，`all_pass=true`。

**异常场景（3/3 行为正确）**：脚本缺失、要求 JSON 损坏、脚本无 `make_figure()` —— 三者都仍写出 `preflight.json` 与 `result.json`（`status=failed`）并 exit 0，不崩溃、不留半套文件。

**性能**：1200 dpi 双子图 TIFF 最坏 6.2 秒（限时 120 秒）。

**开发中真实修掉的 6 个问题**（都是先复现再改）：
1. `fonts: "embed"` 被误当字体族名 → 判 `font_family` FAIL。改为识别为模式值。
2. `max_height_mm`/`transparency_allowed`/`journal` 不在识别表 → 判 `unmapped_requirement` FAIL。补入识别表并实现语义。
3. 内容流扫描的 `Tf` 分支要求 ≥2 个操作数，但 `/F1 8 Tf` 会因名字 token 重置列表只剩 `8`，导致字号恒为 null。改为只要求 ≥1。
4. `/Type0` 复合字体的 `/FontDescriptor` 在子字体上，原实现只查父级 → 误判「未嵌入」。改为沿 `/DescendantFonts` 解析，并区分 CIDFontType2 → TrueType。
5. EPS 的 `font_sizes_pt` 表达式把字面量 `b"selectfont"` 转 float → `ValueError` 直接失败。改为只取真实操作数。
6. `outline` 模式下文件本就无文字，却仍要求「必须有可选中文字」→ 自相矛盾。改为该模式下判「无可提取文字」为 PASS，字号判 not_applicable。

**仍存在的限制**：
- EPS 无 Ghostscript 时不做实际渲染，只做 DSC 与内容流测量，报告标 `WARN` 并写明「渲染未核验」。
- CMYK 用 Pillow 通用转换，ICC profile 本身未核验。
- 位图有效 DPI 是原生像素 ÷ 放置尺寸，不因改标签或插值而提高。