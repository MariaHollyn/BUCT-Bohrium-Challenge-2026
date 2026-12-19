#!/usr/bin/env python3
"""Generate a fully synthetic demo case for DeckForge self-testing.

All scientific content is invented for pipeline testing.  The script writes
only runtime inputs (pptx, PNG, CSV, MD, JSON) into --out; the generated
files are NOT part of the Skill submission.

Usage:
  python make_demo_case.py --out /app/work/demo_case
  python make_demo_case.py --out /app/work/demo_degraded --degraded
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from lxml import etree
from PIL import Image, ImageDraw, ImageFont
from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.enum.chart import XL_CHART_TYPE
from pptx.enum.shapes import MSO_SHAPE
from pptx.util import Emu, Inches, Pt

A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"

PALETTE = {
    "dk1": "1F2937", "lt1": "FFFFFF", "dk2": "374151", "lt2": "F3F4F6",
    "accent1": "1D4ED8", "accent2": "0F766E", "accent3": "B45309",
    "accent4": "7C3AED", "accent5": "BE123C", "accent6": "0E7490",
    "hlink": "1D4ED8", "folHlink": "7C3AED",
}


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# --------------------------------------------------------------------------
# Synthetic figures
# --------------------------------------------------------------------------
def _font(size: int):
    try:
        return ImageFont.load_default(size=size)
    except Exception:
        return ImageFont.load_default()


def make_bar_chart(path: Path, title: str, labels: list[str], values: list[float]) -> None:
    width, height = 960, 540
    image = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(image)
    margin_l, margin_b, margin_t = 90, 90, 70
    plot_w, plot_h = width - margin_l - 50, height - margin_b - margin_t
    draw.text((margin_l, 24), title, fill="#1F2937", font=_font(26))
    max_value = max(values) * 1.15 or 1
    bar_w = plot_w / max(1, len(values)) * 0.55
    for index, (label, value) in enumerate(zip(labels, values)):
        x = margin_l + (index + 0.5) * plot_w / len(values) - bar_w / 2
        bar_h = value / max_value * plot_h
        y = margin_t + plot_h - bar_h
        color = "#1D4ED8" if index % 2 == 0 else "#0F766E"
        draw.rectangle([x, y, x + bar_w, margin_t + plot_h], fill=color)
        draw.text((x, y - 26), f"{value:.3f}", fill="#1F2937", font=_font(18))
        draw.text((x - 8, margin_t + plot_h + 10), label, fill="#374151", font=_font(17))
    draw.line([margin_l, margin_t + plot_h, width - 40, margin_t + plot_h], fill="#9CA3AF", width=2)
    draw.line([margin_l, margin_t, margin_l, margin_t + plot_h], fill="#9CA3AF", width=2)
    image.save(path)


def make_line_chart(path: Path, title: str, labels: list[str], values: list[float]) -> None:
    width, height = 960, 540
    image = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(image)
    margin_l, margin_b, margin_t = 90, 90, 70
    plot_w, plot_h = width - margin_l - 50, height - margin_b - margin_t
    draw.text((margin_l, 24), title, fill="#1F2937", font=_font(26))
    max_value = max(values) * 1.15 or 1
    points = []
    for index, value in enumerate(values):
        x = margin_l + index * plot_w / max(1, len(values) - 1)
        y = margin_t + plot_h - value / max_value * plot_h
        points.append((x, y))
    draw.line(points, fill="#1D4ED8", width=4)
    for index, (point, value, label) in enumerate(zip(points, values, labels)):
        draw.ellipse([point[0] - 6, point[1] - 6, point[0] + 6, point[1] + 6], fill="#BE123C")
        draw.text((point[0] - 12, point[1] - 30), f"{value:.2f}", fill="#1F2937", font=_font(16))
        draw.text((point[0] - 18, margin_t + plot_h + 10), label, fill="#374151", font=_font(16))
    draw.line([margin_l, margin_t + plot_h, width - 40, margin_t + plot_h], fill="#9CA3AF", width=2)
    draw.line([margin_l, margin_t, margin_l, margin_t + plot_h], fill="#9CA3AF", width=2)
    image.save(path)


def make_pipeline(path: Path) -> None:
    width, height = 1080, 480
    image = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(image)
    steps = ["Input\nimage", "Encoder", "Fusion\nblock", "Decoder", "Mask"]
    box_w, box_h, gap = 170, 110, 32
    start_x = 60
    y = 190
    for index, step in enumerate(steps):
        x = start_x + index * (box_w + gap)
        color = "#DBEAFE" if index % 2 == 0 else "#CCFBF1"
        draw.rounded_rectangle([x, y, x + box_w, y + box_h], radius=14, fill=color, outline="#1D4ED8", width=2)
        lines = step.split("\n")
        for line_index, line in enumerate(lines):
            draw.text((x + 18, y + 30 + line_index * 24), line, fill="#1F2937", font=_font(19))
        if index < len(steps) - 1:
            draw.line([x + box_w + 4, y + box_h / 2, x + box_w + gap - 6, y + box_h / 2], fill="#374151", width=3)
            draw.polygon([(x + box_w + gap - 6, y + box_h / 2),
                          (x + box_w + gap - 18, y + box_h / 2 - 7),
                          (x + box_w + gap - 18, y + box_h / 2 + 7)], fill="#374151")
    draw.text((60, 40), "LightSeg pipeline (synthetic figure)", fill="#1F2937", font=_font(28))
    draw.text((60, 370), "All numbers and module names are invented for testing.", fill="#6B7280", font=_font(17))
    image.save(path)


def make_background(path: Path) -> None:
    width, height = 640, 480
    image = Image.new("RGB", (width, height), "#EEF2FF")
    draw = ImageDraw.Draw(image)
    for index in range(height):
        shade = 240 - int(index / height * 40)
        draw.line([(0, index), (width, index)], fill=(shade, shade, 250))
    image.save(path)


def make_logo(path: Path) -> None:
    image = Image.new("RGB", (160, 160), "white")
    draw = ImageDraw.Draw(image)
    draw.ellipse([10, 10, 150, 150], fill="#1D4ED8")
    draw.text((44, 64), "DF", fill="white", font=_font(34))
    image.save(path)


# --------------------------------------------------------------------------
# Template
# --------------------------------------------------------------------------
def _theme_part(master):
    for rel in master.part.rels.values():
        try:
            if "theme" in str(rel.target_part.partname):
                return rel.target_part
        except AttributeError:
            continue
    return None


def _retune_theme(prs) -> None:
    master = prs.slide_masters[0]
    theme_part = _theme_part(master)
    if theme_part is None:
        return
    root = etree.fromstring(theme_part.blob)
    scheme = root.find(f".//{A}clrScheme")
    if scheme is not None:
        for child in list(scheme):
            name = child.tag.split("}")[-1]
            if name not in PALETTE:
                continue
            for sub in list(child):
                child.remove(sub)
            color = etree.SubElement(child, f"{A}srgbClr")
            color.set("val", PALETTE[name])
    font_scheme = root.find(f".//{A}fontScheme")
    if font_scheme is not None:
        for group, latin_name, ea_name in (("majorFont", "Georgia", "Microsoft YaHei"),
                                           ("minorFont", "Calibri", "Microsoft YaHei")):
            group_el = font_scheme.find(f"{A}{group}")
            if group_el is None:
                continue
            latin = group_el.find(f"{A}latin")
            if latin is not None:
                latin.set("typeface", latin_name)
            ea = group_el.find(f"{A}ea")
            if ea is not None:
                ea.set("typeface", ea_name)
    theme_part._blob = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)


def _place(placeholder, x, y, w, h) -> None:
    placeholder.left = Inches(x)
    placeholder.top = Inches(y)
    placeholder.width = Inches(w)
    placeholder.height = Inches(h)


def _tune_layouts(prs) -> None:
    for layout in prs.slide_layouts:
        name = layout.name
        title = next((p for p in layout.placeholders if "TITLE" in str(p.placeholder_format.type)), None)
        content = [p for p in layout.placeholders
                   if "TITLE" not in str(p.placeholder_format.type)
                   and str(p.placeholder_format.type).split(" ")[0] not in ("DATE", "FOOTER", "SLIDE_NUMBER")]
        if name.startswith("Title Slide"):
            if title:
                _place(title, 0.9, 2.0, 11.6, 1.4)
            if content:
                _place(content[0], 0.9, 3.6, 11.6, 1.4)
        elif name.startswith("Title and Content"):
            if title:
                _place(title, 0.55, 0.35, 12.25, 0.95)
            if content:
                _place(content[0], 0.55, 1.45, 12.25, 5.35)
        elif name.startswith("Section Header"):
            if title:
                _place(title, 0.8, 2.4, 11.8, 1.3)
            if content:
                _place(content[0], 0.8, 1.4, 11.8, 0.9)
        elif name.startswith("Two Content"):
            if title:
                _place(title, 0.55, 0.35, 12.25, 0.95)
            if content:
                _place(content[0], 0.55, 1.45, 6.0, 5.35)
            if len(content) > 1:
                _place(content[1], 6.8, 1.45, 6.0, 5.35)
        elif name.startswith("Title Only"):
            if title:
                _place(title, 0.55, 0.35, 12.25, 0.95)
        elif name.startswith("Picture with Caption"):
            if title:
                _place(title, 0.55, 0.35, 12.25, 0.95)
            pictures = [p for p in content if "PICTURE" in str(p.placeholder_format.type)]
            bodies = [p for p in content if p not in pictures]
            if pictures:
                _place(pictures[0], 0.55, 1.45, 8.5, 5.0)
            if bodies:
                _place(bodies[0], 9.35, 1.45, 3.45, 5.0)
        elif name.startswith("Content with Caption"):
            if title:
                _place(title, 0.55, 0.35, 6.6, 0.95)
            objects = [p for p in content if "OBJECT" in str(p.placeholder_format.type)]
            bodies = [p for p in content if p not in objects]
            if objects:
                _place(objects[0], 7.3, 1.45, 5.5, 5.35)
            if bodies:
                _place(bodies[0], 0.55, 1.45, 6.4, 5.35)
        elif name.startswith("Comparison"):
            if title:
                _place(title, 0.55, 0.35, 12.25, 0.95)


def _rename_layouts(prs) -> None:
    renames = {
        "Title Slide": "封面 Cover",
        "Title and Content": "正文 Content",
        "Section Header": "章节 Section",
        "Two Content": "双栏 Two Column",
        "Comparison": "对照 Comparison",
        "Title Only": "仅有标题 Title Only",
        "Blank": "空白 Blank",
        "Content with Caption": "图文 Content with Caption",
        "Picture with Caption": "图表 Figure",
    }
    for layout in prs.slide_layouts:
        if layout.name in renames:
            layout._element.cSld.set("name", renames[layout.name])


def _degrade_layouts(prs) -> list[str]:
    master = prs.slide_masters[0]
    layout_list = master._element.find(f"{P}sldLayoutIdLst")
    keep_names = {"封面 Cover", "仅有标题 Title Only", "空白 Blank"}
    decisions = []
    for sld_layout_id, layout in zip(list(layout_list), list(master.slide_layouts)):
        decisions.append((sld_layout_id, layout.name, layout.name in keep_names))
    removed = []
    for sld_layout_id, name, keep in decisions:
        if keep:
            continue
        r_id = sld_layout_id.rId
        master.part.drop_rel(r_id)
        layout_list.remove(sld_layout_id)
        removed.append(name)
    return removed


def build_template(path: Path, degraded: bool = False) -> list[str]:
    prs = Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)
    _retune_theme(prs)
    _rename_layouts(prs)
    _tune_layouts(prs)
    removed = _degrade_layouts(prs) if degraded else []
    prs.save(path)
    return removed


# --------------------------------------------------------------------------
# Starting deck
# --------------------------------------------------------------------------
def build_starting_deck(path: Path, figures: dict[str, Path]) -> None:
    prs = Presentation()  # deliberately 4:3 to exercise reflow into 16:9
    layouts = prs.slide_layouts

    slide = prs.slides.add_slide(layouts[0])
    slide.shapes.title.text = "小样本医学影像分割：轻量方法"
    slide.placeholders[1].text = "张三 · 李四\n示例大学 计算机学院 · 2026-12-19"
    slide.notes_slide.notes_text_frame.text = "开场：说明这是一个合成演示，所有数据均为虚构。"

    slide = prs.slides.add_slide(layouts[1])
    slide.shapes.title.text = "汇报提纲"
    body = slide.placeholders[1].text_frame
    body.text = "研究背景与问题"
    for item in ("方法：LightSeg 流程", "实验设置与结果", "讨论与局限", "结论"):
        paragraph = body.add_paragraph()
        paragraph.text = item
    slide.notes_slide.notes_text_frame.text = "目录页，对应论文第 1-6 节。"

    slide = prs.slides.add_slide(layouts[1])
    slide.shapes.title.text = "研究背景：标注稀缺与算力受限"
    body = slide.placeholders[1].text_frame
    body.text = "医学影像标注成本高，单个中心样本通常只有数百例"
    for item in ("公开数据集样本量可达 1,248 例，但跨中心差异明显",
                 "轻量模型参数量 24.7M，更适合部署",
                 "目标：在有限标注下保持 Dice 稳定"):
        paragraph = body.add_paragraph()
        paragraph.text = item
    slide.shapes.add_picture(str(figures["pipeline"]), Inches(5.6), Inches(3.5), Inches(6.0), Inches(2.0))
    # full-bleed decorative background picture (must be dropped, not migrated)
    slide.shapes.add_picture(str(figures["background"]), 0, 0, prs.slide_width, prs.slide_height)
    slide.shapes.add_picture(str(figures["logo"]), prs.slide_width - Inches(0.9), Inches(0.2),
                             Inches(0.65), Inches(0.65))
    slide.notes_slide.notes_text_frame.text = "背景页，图片来自 Fig. 1 / page 2。"

    slide = prs.slides.add_slide(layouts[1])
    slide.shapes.title.text = "方法：三阶段融合"
    body = slide.placeholders[1].text_frame
    body.text = "输入统一重采样到 0.8 mm 体素间距"
    for item in ("编码器共享权重，融合块聚合多尺度特征", "解码器输出概率图，阈值 0.5 二值化"):
        paragraph = body.add_paragraph()
        paragraph.text = item
    chart_data = CategoryChartData()
    chart_data.categories = ["Fold 1", "Fold 2", "Fold 3", "Fold 4"]
    chart_data.add_series("Dice", (0.856, 0.881, 0.902, 0.924))
    slide.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, Inches(5.4), Inches(3.2),
                           Inches(6.2), Inches(3.2), chart_data)
    slide.notes_slide.notes_text_frame.text = "方法页，含原生图表；四折 Dice 依次为 0.856/0.881/0.902/0.924。"

    slide = prs.slides.add_slide(layouts[1])
    slide.shapes.title.text = "结果：Dice 达到 92.4%"
    body = slide.placeholders[1].text_frame
    body.text = "在 1,248 例样本上，平均 Dice 为 92.4%"
    for item in ("相较基线提升 6.8 个百分点（p < 0.01）", "参数量 24.7M，推理延迟降低 18.5%"):
        paragraph = body.add_paragraph()
        paragraph.text = item
    slide.shapes.add_picture(str(figures["results"]), Inches(5.2), Inches(3.3), Inches(4.6), Inches(3.1))
    table = slide.shapes.add_table(3, 3, Inches(0.6), Inches(4.7), Inches(4.4), Inches(1.4)).table
    for row, values in enumerate((("方法", "Dice", "参数量"),
                                 ("U-Net", "0.856", "31.2M"),
                                 ("LightSeg", "0.924", "24.7M"))):
        for col, value in enumerate(values):
            table.cell(row, col).text = value
    slide.notes_slide.notes_text_frame.text = "结果页：数字来自论文第 4 节与表 1。"

    slide = prs.slides.add_slide(layouts[1])
    slide.shapes.title.text = "讨论：优势与失效边界"
    body = slide.placeholders[1].text_frame
    body.text = "优势：参数更少，在 4 折交叉验证上方差更小"
    for item in ("失效边界：小目标与低对比度区域仍易漏分",
                 "消融：去掉融合块后 Dice 降至 0.862"):
        paragraph = body.add_paragraph()
        paragraph.text = item
    slide.shapes.add_picture(str(figures["ablation"]), Inches(6.0), Inches(3.4), Inches(5.6), Inches(3.0))
    slide.notes_slide.notes_text_frame.text = "讨论页，含 Fig. 3 消融曲线。"

    slide = prs.slides.add_slide(layouts[1])
    slide.shapes.title.text = "结论"
    body = slide.placeholders[1].text_frame
    body.text = "LightSeg 在 1,248 例样本上达到 92.4% Dice，参数量仅 24.7M"
    for item in ("下一步：多中心外部验证与不确定性估计", "局限：合成演示数据，不能代表真实临床效果"):
        paragraph = body.add_paragraph()
        paragraph.text = item
    slide.notes_slide.notes_text_frame.text = "结论页，回扣研究问题。"
    prs.save(path)


# --------------------------------------------------------------------------
# Paper material, tables, case
# --------------------------------------------------------------------------
PAPER = """\
# 小样本医学影像分割：轻量方法（合成演示）

> 合成演示材料：本文档由 DeckForge 示例生成器虚构，仅用于测试排版与迁移管线，不代表真实研究。

作者：张三，李四
单位：示例大学 计算机学院
日期：2026-12-19

## 摘要

医学影像分割依赖大量像素级标注，标注成本限制了跨中心推广。我们提出 LightSeg：一个参数量 24.7M 的轻量分割网络，通过三阶段融合块聚合多尺度特征。在 1,248 例合成样本上，4 折交叉验证的平均 Dice 为 92.4%，相较 U-Net 基线提升 6.8 个百分点（p < 0.01），推理延迟降低 18.5%。消融显示融合块贡献最大：去掉后 Dice 降至 0.862。局限是数据为合成演示，尚缺多中心外部验证。

## 1 研究背景与问题

单个中心的标注样本通常只有数百例，公开数据集可达 1,248 例，但中心间成像协议差异明显。现有模型参数量常在 31.2M 以上，部署成本高。研究问题是：在有限标注与受限算力下，能否保持稳定的分割精度？

## 2 方法

![方法流程](figures/fig1_pipeline.png)

Figure 1: LightSeg 方法流程。输入图像经编码器、融合块、解码器得到掩膜。

输入统一重采样到 0.8 mm 体素间距，随机裁剪 128×128×64。编码器共享权重；融合块在三个尺度上做门控加权；解码器输出概率图，以阈值 0.5 二值化。训练使用 3 个随机种子，学习率 1e-4，批量大小 8。

## 3 实验设置

数据集为 1,248 例合成样本，按 4 折交叉验证划分。评价指标为 Dice 与参数量。对照方法为 U-Net 基线（31.2M）。

| 方法 | Dice | 参数量(M) |
|---|---|---|
| U-Net 基线 | 0.856 | 31.2 |
| LightSeg（本文） | 0.924 | 24.7 |

Table 1: 主结果对比。注意所有数值均为合成演示。

## 4 结果

![结果对比](figures/fig2_results.png)

Figure 2: 不同方法的 Dice 对比。

LightSeg 在 4 折上的 Dice 分别为 0.856、0.881、0.902、0.924，均值 92.4%，标准差 0.024。相较基线提升 6.8 个百分点，配对检验 p < 0.01。推理延迟降低 18.5%。

![消融曲线](figures/fig3_ablation.png)

Figure 3: 融合块消融。横轴为被移除的模块数量。

去掉融合块后 Dice 降至 0.862；移除多尺度监督后为 0.891。说明融合块是主要增益来源。

## 5 讨论与局限

优势是参数更少且在 4 折上方差更小。失效边界是小目标与低对比度区域仍易漏分。局限包括：数据为合成演示、缺少多中心外部验证、未评估不确定性估计。

## 6 结论

LightSeg 在 1,248 例合成样本上达到 92.4% Dice，参数量仅 24.7M。下一步是多中心外部验证与不确定性估计。

## 参考文献

[1] 示例作者. 示例论文标题. 示例期刊, 2025.
[2] 示例作者. 另一个示例标题. 示例会议, 2024.
"""


def write_materials(root: Path, figures: dict[str, Path]) -> None:
    (root / "paper.md").write_text(PAPER, encoding="utf-8")
    (root / "tables").mkdir(exist_ok=True)
    (root / "tables" / "results.csv").write_text(
        "method,dice,params_m\nU-Net baseline,0.856,31.2\nLightSeg (ours),0.924,24.7\n",
        encoding="utf-8")


def write_case(root: Path, degraded: bool) -> None:
    template_name = "template_degraded.pptx" if degraded else "template.pptx"
    case = {
        "case_id": "demo-academic-ppt-001",
        "task": "把已有学术汇报稿逐页迁入指定模板，保持图表比例、母版继承与全稿一致。",
        "inputs": {
            "template": template_name,
            "starting_deck": "starting_deck.pptx",
            "paper": "paper.md",
            "figures": ["figures/fig1_pipeline.png", "figures/fig2_results.png",
                        "figures/fig3_ablation.png"],
            "tables": ["tables/results.csv"],
        },
        "constraints": {
            "slide_count": 10,
            "audience": "学术会议听众（方向相近的研究者与研究生）",
            "duration_min": 12,
            "language": "zh",
        },
        "output_contract": [
            "pptx", "pdf", "png_previews", "evidence_map", "verification_report",
            "speaker_notes", "source_locator", "limitations", "change_log",
            "template_inheritance", "slide_count", "status",
        ],
    }
    (root / "case.json").write_text(json.dumps(case, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    task = """\
# 学术汇报模板适配（合成演示任务）

把 `starting_deck.pptx` 逐页迁入 `template.pptx`。面向学术会议听众，固定 10 页，讲解 12 分钟。

要求：

1. 使用模板真实的母版、版式与占位符，不要把内容整段粘进默认模板。
2. 页内文字与数字必须与 `paper.md` 和原稿一致；图表保持原始纵横比。
3. 每页保留来源定位（论文图/表/章节），并在备注中写讲解要点。
4. 模板缺少所需版式或占位符时要给出替代方案并记录。
5. 交付可编辑 pptx、导出 PDF/PNG 预览、逐页证据映射、限制与变更记录。

模板版式不足时（合成降级模板）允许合成标题/正文区域，但必须记录。
"""
    (root / "task.md").write_text(task + ("\n（本次使用降级模板，仅保留 3 个版式。）\n" if degraded else ""),
                                 encoding="utf-8")


def generate(root: Path, degraded: bool = False) -> dict:
    root = Path(root)
    figure_dir = root / "figures"
    figure_dir.mkdir(parents=True, exist_ok=True)
    figures = {
        "pipeline": figure_dir / "fig1_pipeline.png",
        "results": figure_dir / "fig2_results.png",
        "ablation": figure_dir / "fig3_ablation.png",
        "background": figure_dir / "background.png",
        "logo": figure_dir / "logo.png",
    }
    make_pipeline(figures["pipeline"])
    make_bar_chart(figures["results"], "Dice by method (synthetic)",
                   ["U-Net", "LightSeg"], [0.856, 0.924])
    make_line_chart(figures["ablation"], "Ablation: removed modules (synthetic)",
                    ["0", "1", "2", "3"], [0.924, 0.891, 0.874, 0.862])
    make_background(figures["background"])
    make_logo(figures["logo"])
    template = root / ("template_degraded.pptx" if degraded else "template.pptx")
    removed = build_template(template, degraded=degraded)
    build_starting_deck(root / "starting_deck.pptx", figures)
    write_materials(root, figures)
    write_case(root, degraded)
    manifest = {"synthetic": True,
                "note": "All content is invented for pipeline testing; not a real paper.",
                "template": template.name, "degraded_layouts_removed": removed,
                "files": []}
    for path in sorted(root.rglob("*")):
        if path.is_file() and path.name != "demo_manifest.json":
            manifest["files"].append({"name": path.relative_to(root).as_posix(),
                                      "size": path.stat().st_size,
                                      "sha256": sha256(path)})
    (root / "demo_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
                                            encoding="utf-8")
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True)
    parser.add_argument("--degraded", action="store_true")
    args = parser.parse_args()
    manifest = generate(Path(args.out), degraded=args.degraded)
    print(json.dumps({"out": args.out, "files": len(manifest["files"]),
                      "template": manifest["template"],
                      "removed_layouts": manifest["degraded_layouts_removed"]},
                     ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
