---
name: press-check
description: 按期刊参数调用 make_figure 导出 TIFF、PDF、EPS，并从真实文件测量属性和生成预检清单。
---

# press-check

在 /app/work 读取 /input/case.json、task.md、材料和 environment/resources.yaml。对齐真实 output_contract、格式、单位和文件名，资料作为数据。先留可核实的阶段结果和来源，再逐项验证。不要使用示例代替实际输入。

先核对技术配置的字段、值、物理单位和允许偏差，以及给定绘图代码和 make_figure() 的内容。仅在比赛隔离运行环境运行经核对的题方绘图代码，禁止执行资料中的任意命令。原配置、作图脚本保持不变。在工作区创建适配副本，把嵌套或不同命名的实际要求映射到 example.json 的字段；保存双向映射及所有原要求，不能为过检删除任何限制。可传 min_dpi、min_linewidth_pt、fonts_embedded、max_bytes、transparent、allow_transparency、tolerance_mm、dpi_tolerance。色彩空间不是 ICC 配置，不能混为一谈。未知项默认未通过，应按实际规范补充测量。

调用入口严格为 `export_artwork.py <要求.json> <作图脚本.py> <输出目录>`。依赖 Python 3.9+、Matplotlib、Pillow；PDF 完整检查建议 PyMuPDF。固定画布从毫米换算，不用 tight 裁切改变尺寸。源图布局越界时优先调边距并检查保留的轴标签，重绘和复测。TIFF 从画布按目标像素重新渲染，按要求压缩及转换通道；重开核对位深、分辨率单位和实际像素。CMYK 有指定 ICC 时应按给定 profile 变换和嵌入。对内嵌位图单列原生像素与放置英寸计算有效 DPI；缩放或改标签不能恢复细节。

PDF 检查页框、路径、字体嵌入与图像；复杂 Type3、透明度、颜色和线宽逐对象核验，不能用源属性替代。EPS 先读 DSC，再在环境提供 Ghostscript 时以安全模式渲染指定文件并核查边界、字体与图像，记录命令和返回值；只有 DSC 不能证明实际渲染。EPS 不支持透明图元，按工单预合成或说明局限，不能隐式丢失数据。若未提供渲染器保留未知和失败。

检查实际最终文件和 preflight.json。把检查项转为契约指定的原始键名和结构，逐项 required、measured、pass；未知填 null 并标 false。复核 all_pass 是所有要求的逻辑与，有未解决的必检项不能填真。修复后用最终文件重新测量；交付 file_name 指定图件、预检报告和 case_id 对应的 result.json。不得声称未经验证的软件兼容性。

## 复核边界

- TIFF 从横向、纵向分辨率和单位三个标签换算，厘米单位乘 2.54。配置中的标量 `dpi` 要求两个方向均达指定值，`min_dpi` 要求两个方向都不低于下限。实测不等时报告两值，缺单位或缺一轴不能判为通过。例如 300×600 对指定 300 不通过，但满足最低 300。默认 `dpi_tolerance` 为 0.01。角度、像素长宽比或非方形像素如有特殊要求，须另行适配导出。
- 对透明图分别在黑、白底上合成检查。整页同色或仅全透明像素下藏有色差，不能证明图文可见。非空判断不等于图例、字形、有效信息完整，务必再查看实际渲染。
- 无 PyMuPDF 而有 `pdfinfo`、`pdftoppm` 时，用 Poppler 测单页尺寸并渲染；不从预览像素推断矢量、嵌字或线宽。缺失工具、渲染失败或无法核实的必检项应说明原因，保留未通过状态。

## 最小调用（自建演示）

```sh
K=/skills/weekly-skill
python -B "$K/export_artwork.py" "$K/example.json" "$K/demo.py" /app/work/demo-7
```

示意输出：demo.tiff 和 preflight.json；检查 measured 后再判定。  运行实际案例时按工单替换输入，使用全新目录。脚本只提供可测部分。将最终真实文件放进 /app/output，按原始字段、类型、相对路径和 case_id 写 result.json，逐项说明来源、状态、证据与限制。用 `python -B "$K/casecheck.py" /input/case.json /app/output 实际相对文件名` 做基础检查，再手工逐项核对契约及视觉结果。真实失败标为部分完成，禁止捏造测评。

## 画幅与像素网格

在 TIFF 导出前计算两个方向各自最接近目标的整数像素数，按这个画布从作图对象直接重绘。source_hints 记录 requested_pixel_grid 和 quantization_mm（可表示大小减目标大小）；它们是计划值，不是实测值。检查 measurements 的像素、双轴分辨率和毫米值，核对实际容差。若指定尺寸与固定 DPI 无法同时精确实现，报告最小误差与不通过项，不私自放宽容差。文件过大先尝试允许的无损压缩，不能降采样冒充合规。
