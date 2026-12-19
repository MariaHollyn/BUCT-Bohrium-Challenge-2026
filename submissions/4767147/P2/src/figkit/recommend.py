"""Chart recommendation from data structure + analysis intent.

Every suggestion carries *reasons* (why this chart) and *rejected* (which
chart was considered and why it was refused).  Rules encode the classic
failure modes: pie charts for many categories, lines through unordered
categories, bars hiding a distribution, log axes over non-positive data.
"""
from __future__ import annotations

from .util import unique_in_order

INTENTS = ("auto", "distribution", "comparison", "relationship", "trend",
           "composition", "matrix")


def _levels(col):
    out = []
    for v in col.present():
        s = str(int(v)) if isinstance(v, float) and v.is_integer() else str(v)
        if s not in out:
            out.append(s)
    return out


def _is_groupish(col):
    """A column that can act as a grouping variable.

    Genuine categories and booleans qualify, and so do integer columns with
    2-12 distinct values (UCI tables code class/group as 1/2/3 integers).
    """
    if col.kind in ("categorical", "boolean"):
        return True
    if col.kind == "integer":
        return 2 <= len(set(col.present())) <= 12
    return False


def _group_sizes(col):
    counts = {}
    for v in col.present():
        counts[str(v)] = counts.get(str(v), 0) + 1
    return counts


def _id_like(col):
    vals = col.present()
    if not vals:
        return False
    if len(set(vals)) != len(vals):
        return False
    if col.kind == "id":
        return True
    if col.is_numeric and len(vals) > 10:
        sv = sorted(set(vals))
        diffs = {round(b - a, 9) for a, b in zip(sv, sv[1:])}
        return len(diffs) == 1 and len(sv) == len(vals)
    return False


def _numeric_score(col):
    vals = col.present()
    score = len(vals) / max(1, len(col.values))
    if col.meta.get("mixed_units"):
        score -= 3.0
    if _id_like(col):
        score -= 2.0
    if len(set(vals)) <= 1:
        score -= 2.0
    if col.unit:
        score += 0.2
    return score


def _pick_numeric(table, exclude=()):
    cands = [c for c in table.columns.values() if c.is_numeric and c.name not in exclude]
    if not cands:
        return None
    return max(cands, key=_numeric_score)


def _pick_category(table, *, max_levels=12, prefer_ordinal=False):
    cands = [c for c in table.columns.values()
             if _is_groupish(c) and 2 <= len(_levels(c)) <= max_levels]
    if not cands:
        return None
    def score(c):
        lv = _levels(c)
        s = 1.0 / (1 + abs(len(lv) - 4))
        if c.kind in ("categorical", "boolean"):
            s += 0.3
        s -= 0.5 * (c.n_missing / max(1, len(c.values)))
        if prefer_ordinal and c.meta.get("ordinal"):
            s += 0.5
        return s
    return max(cands, key=score)


def _pick_datetime(table):
    cands = [c for c in table.columns.values() if c.kind == "datetime" and len(c.present()) >= 2]
    if not cands:
        return None
    return max(cands, key=lambda c: len(set(c.present())))


def recommend(table, intent="auto", *, x=None, y=None, color=None, top_k=None, prefer=()):
    """Return ``{"intent":..., "suggestions":[...], "notes":[...]}``.

    Each suggestion: chart, x, y, color, reasons, caveats.
    """
    profile = table.summary()
    notes = []
    cols = table.columns
    if x is not None:
        table.col(x)
    if y is not None:
        table.col(y)
    if color is not None:
        table.col(color)

    cat = cols[color] if color else _pick_category(table)
    num = table.col(y) if y else _pick_numeric(table)
    cat_x = table.col(x) if x else cat
    dtc = _pick_datetime(table)
    n = table.n_rows
    prefer = [c for c in (prefer or ()) if c in cols]

    suggestions = []

    def add(**kw):
        suggestions.append(kw)

    # ---------- relationship: two continuous variables
    if intent in ("auto", "relationship") and len([c for c in cols.values() if c.is_numeric]) >= 2:
        xn = table.col(x) if x and table.col(x).is_numeric else None
        yn = table.col(y) if y and table.col(y).is_numeric else None
        pref_num = [c for c in prefer if cols[c].is_numeric]
        if xn is None and len(pref_num) >= 2:
            xn, yn = cols[pref_num[0]], cols[pref_num[1]]
            notes.append(f"x/y taken from columns named in the task: {pref_num[:2]}")
        if xn is None:
            nums = sorted([c for c in cols.values() if c.is_numeric], key=_numeric_score, reverse=True)
            xn, yn = (nums[0], nums[1]) if yn is None else (nums[0], yn)
            if yn is xn:
                yn = nums[1]
        elif yn is None:
            others = [c for c in cols.values() if c.is_numeric and c is not xn]
            yn = max(others, key=_numeric_score) if others else None
        if yn is not None and yn is not xn:
            reasons = [f"two continuous variables ({xn.name!r}, {yn.name!r})",
                       "position encodes exact values - scatter does not imply an ordering"]
            caveats = []
            n_pairs = sum(1 for a, b in zip(xn.values, yn.values) if a is not None and b is not None)
            if n_pairs > 2000:
                caveats.append(f"{n_pairs} points will overplot: consider 2D density/hexbin or alpha")
            if _id_like(xn) or _id_like(yn):
                caveats.append("one axis looks like an identifier")
            add(chart="scatter", x=xn.name, y=yn.name, color=cat.name if cat else None,
                reasons=reasons, caveats=caveats, intent="relationship")
        else:
            notes.append("relationship chart skipped: fewer than two usable numeric columns")

    # ---------- trend: ordered x (datetime or numeric sequence)
    if intent in ("auto", "trend") and dtc is not None and num is not None:
        n_uniq = len(set(dtc.present()))
        dup = len(dtc.present()) - n_uniq
        add(chart="line", x=dtc.name, y=num.name, color=cat.name if cat else None,
            reasons=["time is a real ordered variable - line segments are meaningful",
                     f"{n_uniq} distinct timestamps"],
            caveats=([f"{dup} repeated timestamp(s): points will be aggregated (mean) "
                      "before joining"] if dup else []) + ["no smoothing is applied by default"],
            intent="trend")
        if cat is not None and len(_levels(cat)) <= 6:
            add(chart="line", x=dtc.name, y=num.name, color=cat.name,
                reasons=["one line per series reveals group trajectories"],
                caveats=["series with gaps are not interpolated across missing timestamps"],
                intent="trend")

    # ---------- comparison: category vs numeric
    if cat is not None and num is cat:
        num = _pick_numeric(table, exclude={cat.name})
        if num is None:
            notes.append("no numeric column left besides the grouping column")
    if intent in ("auto", "comparison") and cat is not None and num is not None:
        sizes = _group_sizes(cat)
        k = len(sizes)
        min_n = min(sizes.values()) if sizes else 0
        reasons = [f"{k} groups on {cat.name!r}, values from {num.name!r}"]
        if min_n >= 8 and k <= 8:
            add(chart="box", x=cat.name, y=num.name,
                reasons=reasons + ["median/IQR is robust and n>=8 per group supports a box"],
                caveats=(["whiskers = 1.5xIQR; points beyond are drawn individually"]
                         if min_n >= 8 else []), intent="comparison")
        add(chart="strip", x=cat.name, y=num.name,
            reasons=reasons + ["every observation stays visible; honest for small groups"],
            caveats=[f"smallest group n={min_n}"] if min_n < 8 else [],
            intent="comparison")
        add(chart="bar", x=cat.name, y=num.name, aggregate="mean",
            reasons=["mean per group with SEM is the usual summary for a bar chart"],
            caveats=["a bar hides the spread: interpret only together with an error bar "
                     "and n labels"] + (["n<3 in some group: no error bar shown"]
                                        if min_n < 3 else []),
            intent="comparison")
        if k > 8:
            for s in suggestions:
                if s["chart"] in ("box", "bar"):
                    s["caveats"].append(f"{k} categories: prefer a horizontal layout or facets")

    # ---------- distribution: one numeric variable
    if intent in ("auto", "distribution") and num is not None:
        vals = num.present()
        add(chart="histogram", x=num.name, y=None,
            reasons=["one continuous variable: shape of the distribution",
                     f"n={len(vals)}; bin count from Freedman-Diaconis"],
            caveats=(["n<10: the histogram is illustrative only"] if len(vals) < 10 else []),
            intent="distribution")
        if cat is not None and len(_levels(cat)) <= 6:
            add(chart="histogram", x=num.name, y=None, color=cat.name,
                reasons=["grouped distributions compared on shared bins"],
                caveats=["grouped histograms need transparency; small groups are noisy"],
                intent="distribution")

    # ---------- composition: categorical counts
    if intent in ("auto", "composition") and cat is not None:
        k = len(_levels(cat))
        add(chart="counts", x=cat.name, y=None,
            reasons=[f"{k} categories: length encoding is the accurate choice"],
            caveats=(["too many categories for one legend"] if k > 8 else []),
            intent="composition")

    # ---------- matrix: many numeric columns
    if intent in ("auto", "matrix") and len([c for c in cols.values() if c.is_numeric]) >= 3:
        add(chart="heatmap", x=None, y=None,
            reasons=[">=3 numeric columns: a correlation matrix shows which pairs co-vary"],
            caveats=["Pearson r is sensitive to outliers; the matrix is not a test of causality",
                     "pairs with n<3 are left blank, never filled with 0"],
            intent="matrix")

    # ---------- explicit rejections (always reported)
    rejected = []
    if cat is not None and len(_levels(cat)) > 5:
        rejected.append({"chart": "pie", "reason": f"{len(_levels(cat))} categories: angles are "
                          "hard to compare and would need >5 slices"})
    if cat is not None:
        rejected.append({"chart": "line", "x": cat.name,
                         "reason": "unordered categories must never be connected by a line "
                                   "unless they are an ordered sequence"})
    if any(c.meta.get("constant_after_filter") for c in cols.values()):
        pass
    if num is not None and len(num.present()) < 5:
        rejected.append({"chart": "box", "reason": "needs >=5 values per group to be meaningful"})

    order = {"scatter": 0, "line": 1, "box": 2, "strip": 3, "bar": 4, "histogram": 5,
             "counts": 6, "heatmap": 7}
    suggestions.sort(key=lambda s: order.get(s["chart"], 99))
    # de-duplicate identical chart/x/y/color suggestions
    seen = set()
    uniq = []
    for s in suggestions:
        key = (s["chart"], s.get("x"), s.get("y"), s.get("color"))
        if key in seen:
            continue
        seen.add(key)
        uniq.append(s)
    if not uniq:
        notes.append("no suggestion could be built from this table; check column kinds")
    return {"intent": intent, "n_rows": n, "suggestions": uniq[:6],
            "rejected": rejected, "notes": notes, "profile": profile}


def auto_plan(table, intent="auto", *, x=None, y=None, color=None, title=None,
              top_k=None, error=None, regression=False):
    """Build one FigureSpec dict from the best suggestion."""
    rec = recommend(table, intent, x=x, y=y, color=color)
    sug = rec["suggestions"][0] if rec["suggestions"] else None
    if sug is None:
        raise ValueError("no chart could be recommended for this table")
    panel = {
        "id": "A",
        "chart": sug["chart"],
        "x": sug.get("x"),
        "y": sug.get("y"),
        "color": sug.get("color"),
    }
    if sug["chart"] == "bar":
        panel["aggregate"] = "mean"
        panel["error"] = error or {"type": "sem"}
    if sug["chart"] == "scatter" and regression:
        panel["regression"] = True
    if top_k is not None:
        panel["top_k"] = top_k
    fig = {
        "id": "fig1",
        "title": title,
        "intent": rec["intent"] if rec["intent"] != "auto" else sug.get("intent", "comparison"),
        "panels": [panel],
        "export": {"formats": ["pdf", "png"], "dpi": 300, "journal": "single"},
        "recommendation": {"reasons": sug.get("reasons", []), "caveats": sug.get("caveats", []),
                           "rejected": rec["rejected"]},
    }
    return fig
