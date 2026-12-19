"""Captions generated only from facts that were actually drawn.

Each sentence is backed by a field of the figure's audit record - nothing is
invented, and a requested-but-missing element is reported as missing.
"""
from __future__ import annotations

from .util import fmt_num

CHART_ZH = {"scatter": "散点图", "line": "折线图", "bar": "柱状图", "box": "箱线图",
            "strip": "点带图", "histogram": "直方图", "ecdf": "经验累积分布图",
            "counts": "计数条形图", "heatmap": "热图", "image": "图像面板"}
CHART_EN = {"scatter": "Scatter plot", "line": "Line plot", "bar": "Bar chart",
            "box": "Box plot", "strip": "Strip plot", "histogram": "Histogram",
            "ecdf": "ECDF", "counts": "Count bar chart", "heatmap": "Heatmap",
            "image": "Image panel"}


def _var(name, unit, table):
    if unit:
        return f"{name}（{unit}）"
    try:
        u = table.col(name).unit
        if u:
            return f"{name}（{u}）"
    except Exception:
        pass
    return name


def _n_text(n):
    return f"n = {n}"


def _panel_sentences(enc, table, spec, zh=True):
    out = []
    chart = enc.get("chart")
    xc = enc.get("x_col")
    yc = enc.get("y_col")
    xunit = spec.get("x_unit") or (table.col(xc).unit if xc else None)
    yunit = spec.get("y_unit") or (table.col(yc).unit if yc else None)
    if chart == "scatter":
        s = (f"{_var(xc, xunit, table)} 与 {_var(yc, yunit, table)} 的散点图"
             if zh else f"Scatter of {xc} against {yc}")
        tail = _n_text(enc["n_plotted"])
        distinct = len({tuple(p) for p in enc['points']})
        if distinct < enc['n_plotted']:
            tail += (f'；共 {distinct} 个不同坐标，重合记录均保留' if zh else
                     f'; {distinct} distinct coordinates, all ties retained')
        if enc.get("regression"):
            r = enc["regression"]
            tail += ("；虚线为最小二乘回归" if zh else "; dashed line = OLS")
            tail += f" r = {fmt_num(r['pearson_r'], 3)}, R2 = {fmt_num(r['r2'], 3)}, n = {r['n']}"
        if enc.get("correlation"):
            c = enc["correlation"]
            tail += ("；相关系数" if zh else "; correlation")
            tail += (f" Pearson r = {fmt_num(c['pearson_r'], 3)}, "
                     f"Spearman rho = {fmt_num(c['spearman_rho'], 3)}, n = {c['n']}")
        out.append((s, tail))
    elif chart == "line":
        s = (f"{_var(yc, yunit, table)} 随 {_var(xc, xunit, table)} 变化的折线图"
             if zh else f"Line plot of {yc} over {xc}")
        out.append((s, enc.get("aggregation", "")))
    elif chart == "bar":
        agg = {'mean':'均值','median':'中位数','sum':'合计','count':'计数'}[enc['aggregate']]
        s = (f"按 {xc} 分组的 {_var(yc, yunit, table)} {agg}"
             if zh else f"Bars of {enc['aggregate']} {enc['y_axis_label']} by {xc}")
        out.append((s, '; '.join(f"{key}: n={item['n']}" for key,item in enc['bars'].items())))
        if enc.get("error_type"):
            label = enc.get("error_label") or enc["error_type"]
            out.append(("误差线" if zh else "Error bars",
                        f"{label}" + ("（均值 ± 误差）" if zh else " (mean +/- error)")))
        else:
            out.append(("误差线" if zh else "Error bars", "未绘制" if zh else "none drawn"))
    elif chart == "box":
        s = (f"{_var(xc, xunit, table)} 分组的 {_var(yc, yunit, table)} 箱线图"
             if zh else f"Box plot of {yc} by {xc}")
        out.append((s, ("箱体为四分位数，须线为 1.5×IQR，须外点为单独圆点" if zh else
                        "box = IQR, whiskers = 1.5xIQR, fliers = dots")))
    elif chart == "strip":
        out.append((f"{_var(xc, xunit, table)} 分组的 {_var(yc, yunit, table)} 点带图"
                    if zh else f"Strip plot of {yc} by {xc}",
                    ("每点为一个观测，水平抖动仅为避免重叠，不编码数据；粗横线为均值" if zh else
                     "one point per observation, jitter does not encode data; thick line = mean")))
    elif chart == "histogram":
        rule = ('按计划分箱' if zh else 'specified bins') if spec.get('bins') else 'Freedman-Diaconis'
        out.append((f"{_var(xc, xunit, table)} 的分布" if zh else f"Distribution of {xc}",
                    (f"组距 {fmt_num(enc['bin_width'], 3)}，{rule}"
                     if zh else f"bin width {fmt_num(enc['bin_width'], 3)} ({rule})")))
        out.append(("中位数 / 均值" if zh else "median / mean",
                    f"{fmt_num(enc['median'], 4)} / {fmt_num(enc['mean'], 4)}"))
    elif chart == "counts":
        out.append((f"{_var(xc, xunit, table)} 的计数" if zh else f"Counts of {xc}",
                    ("按计数降序" if zh else "ordered by count") if enc.get("order") != "data (ordinal)"
                    else ("按数据原始顺序" if zh else "in data order")))
    elif chart == "heatmap":
        if enc["mode"] == "correlation":
            out.append(("数值变量间的 Pearson 相关矩阵" if zh else "Pearson correlation matrix",
                        ("色标固定为 [-1, 1]，n<3 的单元格留空" if zh else
                         "colour scale fixed to [-1, 1]; cells with n<3 left blank")))
        else:
            out.append(("分组均值矩阵" if zh else "Matrix of group means",
                        f"{len(enc['rows'])} x {len(enc['cols'])}"))
    elif chart == "image":
        sb = enc.get("scale_bar")
        if sb:
            out.append(("比例尺" if zh else "Scale bar",
                        f"{sb['length']:g} {sb['unit']} ({sb['pixels_per_unit']:g} px/unit)"))
    if enc.get("log", {}).get("x") or enc.get("log", {}).get("y"):
        which = "/".join(a for a in ("x", "y") if enc.get("log", {}).get(a))
        out.append((f"{which} 轴为对数刻度" if zh else f"Log scale on {which} axis", ""))
    if enc.get("n_excluded_missing"):
        out.append(("缺失值" if zh else "Missing values",
                    (f"{enc['n_excluded_missing']} 行因缺失未绘制，未做插补" if zh else
                     f"{enc['n_excluded_missing']} rows not drawn because of missing values; no imputation")))
    return out


def caption_for(figure_record, table, spec, *, number=1, files=None, footer=None):
    """Return {'zh': ..., 'en': ...} captions built from the audit record."""
    panels = figure_record["panels"]
    specs = spec.get("panels") or [spec]
    kinds = [CHART_ZH.get(p.encoded.get("chart"), p.encoded.get("chart")) for p in panels]
    kinds_en = [CHART_EN.get(p.encoded.get("chart"), p.encoded.get("chart")) for p in panels]
    zh = [f"图 {number}."]
    en = [f"Figure {number}."]
    if len(panels) == 1:
        zh.append(f"{kinds[0]}。")
        en.append(f"{kinds_en[0]}.")
    else:
        zh.append(f"多面板图（{'、'.join(kinds)}）。")
        en.append(f"Multi-panel figure ({', '.join(kinds_en)}).")
    details_zh, details_en = [], []
    for i, (p, pspec) in enumerate(zip(panels, specs)):
        letter = pspec.get("id") or chr(65 + i)
        for (head, tail) in _panel_sentences(p.encoded, table, pspec, zh=True):
            piece = f"{letter}: {head}" + (f"，{tail}" if tail else "")
            details_zh.append(piece)
        for (head, tail) in _panel_sentences(p.encoded, table, pspec, zh=False):
            piece = f"{letter}: {head}" + (f", {tail}" if tail else "")
            details_en.append(piece)
    if len(panels) > 1:
        zh.append("（" + "；".join(details_zh) + "）。")
        en.append(" (" + "; ".join(details_en) + ").")
    else:
        zh.append("，".join(details_zh) + "。")
        zh = [zh[0], zh[1], zh[2]]
        en.append(", ".join(details_en) + ".")
    src = table.source.get("id") or "input"
    zh.append(f"数据来源：{src}；由 figkit 从源表自动生成，图注中的数值均为实际绘制值。")
    en.append(f"Data: {src}; generated by figkit from the source table; "
              "all numbers in the caption are the values actually drawn.")
    if footer:
        zh.append(footer)
        en.append(footer)
    return {"zh": "".join(zh), "en": " ".join(en)}
