#!/usr/bin/env python3
"""Content plan: role taxonomy, heuristic drafting and plan validation.

The plan is the reviewable contract between the source material, the template
profile and the builder.  A heuristic draft is produced first; a human or the
agent can edit it before building.
"""
from __future__ import annotations

import re
import math
from pathlib import Path

from df_common import extract_numbers, jaccard, normalize_for_match, token_set
from df_source import locate_number, locate_text

ROLES = ("cover", "outline", "section", "content", "data_figure", "data_table",
         "comparison", "conclusion", "references", "appendix")

ROLE_LABELS = {
    "cover": "封面", "outline": "目录", "section": "章节页", "content": "要点页",
    "data_figure": "图表页", "data_table": "表格/数据页", "comparison": "对比页",
    "conclusion": "结论页", "references": "参考文献", "appendix": "附录/备份",
}

SECTION_WORDS = ("目录", "大纲", "outline", "agenda", "overview", "汇报提纲")
CONCLUSION_WORDS = ("结论", "总结", "小结", "讨论与结论", "conclusion", "summary", "takeaway")
REFERENCE_WORDS = ("参考文献", "references", "bibliography", "致谢", "acknowledg")
COVER_WORDS = ("汇报人", "答辩人", "作者", "导师", "单位", "大学", "学院", "日期",
               "author", "institute", "university")


# --------------------------------------------------------------------------
# Small helpers
# --------------------------------------------------------------------------
def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "")).strip()


def _shorten(text: str, limit: int = 150) -> str:
    text = _clean(text)
    if len(text) <= limit:
        return text
    cut = text[:limit]
    for sep in ("。", "；", "，", ". ", "; "):
        position = cut.rfind(sep)
        if position > limit * 0.5:
            return cut[:position + len(sep)].strip()
    return cut.rstrip() + "…"


def _sentences(text: str) -> list[str]:
    text = re.sub(r"\s+", " ", text or "")
    parts = re.split(r"(?<=[。！？!?])\s*|(?<=\.)\s+(?=[A-Z0-9\u4e00-\u9fff])", text)
    return [p.strip() for p in parts if len(p.strip()) >= 8]


def _locator_pages(locator: str) -> set[int]:
    if not locator:
        return set()
    if "page" in locator.lower():
        match = re.search(r"(\d+)", locator)
        return {int(match.group(1))} if match else set()
    match = re.search(r"lines?\s+(\d+)-(\d+)", locator)
    if match:
        return set(range(int(match.group(1)), int(match.group(2)) + 1))
    return set()


def _rel(path: str | Path, workdir: Path) -> str:
    path = Path(path)
    try:
        return path.resolve().relative_to(workdir.resolve()).as_posix()
    except (ValueError, OSError):
        return path.name


def _figure_entry(figure: dict, workdir: Path) -> dict:
    stored = figure.get("rel_path")
    return {
        "path": stored or (_rel(figure["path"], workdir) if figure.get("path") else None),
        "label": figure.get("label"),
        "caption": _shorten(figure.get("caption") or "", 160),
        "fit": "contain",
        "source": {"source": figure.get("source"), "locator": figure.get("locator")},
        "sha256": figure.get("sha256"),
        "status": "ok" if figure.get("path") and Path(figure["path"]).exists() else "missing_source",
    }


# --------------------------------------------------------------------------
# Draft from the starting deck
# --------------------------------------------------------------------------
def _slide_role_old(slide: dict, index: int, total: int) -> str:
    title = (slide.get("title") or "").lower()
    layout = (slide.get("layout_name") or "").lower()
    text = " ".join(p["text"] for block in slide["texts"] for p in block["paragraphs"]).lower()
    if any(word in title or word in text[:120] for word in REFERENCE_WORDS):
        return "references"
    if any(word in title for word in CONCLUSION_WORDS):
        return "conclusion"
    if index == 1:
        return "cover"
    if any(word in title for word in SECTION_WORDS):
        return "outline"
    if "section" in layout or (not slide["texts"] and not slide["pictures"]):
        return "section"
    if slide["charts"] or slide["tables"]:
        return "data_table"
    if any(p["role_guess"] == "content" and p["bbox"]["w"] * p["bbox"]["h"] > 0.08 for p in slide["pictures"]):
        return "data_figure"
    if index == total and not title:
        return "conclusion"
    return "content"


def _evidence_for_text(digest: dict, text: str, limit: int = 3) -> list[dict]:
    evidence: list[dict] = []
    seen = set()
    for number in extract_numbers(text)[:6]:
        for hit in locate_number(digest, number)[:2]:
            key = (hit["source"], hit["locator"])
            if key in seen:
                continue
            seen.add(key)
            evidence.append({"source": hit["source"], "locator": hit["locator"],
                             "note": f"number {number}: {hit['snippet'][:120]}", "kind": "number"})
    if not evidence:
        for hit in locate_text(digest, _clean(text)[:40], limit=limit):
            key = (hit["source"], hit["locator"])
            if key in seen:
                continue
            seen.add(key)
            evidence.append({"source": hit["source"], "locator": hit["locator"],
                             "note": hit["snippet"][:120], "kind": "text"})
    return evidence[:limit]


def draft_from_deck(digest: dict, constraints: dict, deck_title: str = "") -> dict:
    deck = digest.get("old_deck") or {}
    slides = deck.get("slides") or []
    plan_slides = []
    migration_map = []
    omissions = []
    title_seen = False
    rel_by_path = {}
    for figure in digest.get("figures", []):
        if figure.get("path"):
            rel_by_path[str(Path(figure["path"]).resolve())] = figure.get("rel_path")
    for index, slide in enumerate(slides, start=1):
        role = _slide_role_old(slide, index, len(slides))
        title = _clean(slide.get("title") or "")
        bullets = []
        for block in slide["texts"]:
            if block["placeholder_type"] and "TITLE" in block["placeholder_type"] and \
                    _clean(" ".join(p["text"] for p in block["paragraphs"])) == title:
                continue
            if role == "cover" and block["placeholder_type"] and "SUBTITLE" in block["placeholder_type"]:
                # The subtitle placeholder becomes slide.subtitle, not a bullet.
                continue
            for para in block["paragraphs"]:
                text = _clean(para["text"])
                if not text or text == title:
                    continue
                bullets.append({"text": text, "level": min(int(para.get("level") or 0), 2),
                                "origin": "placeholder" if block["is_placeholder"] else "textbox"})
        if role == "cover" and title:
            title_seen = True
        figures = [_figure_entry({"path": pic["file"],
                                  "rel_path": rel_by_path.get(str(Path(pic["file"]).resolve())),
                                  "label": None,
                                  "caption": f"旧稿第 {index} 页图片",
                                  "source": deck.get("file", {}).get("name"),
                                  "locator": f"slide {index}",
                                  "sha256": pic.get("sha256")}, Path("."))
                   for pic in slide["pictures"] if pic["role_guess"] == "content"]
        tables = [{"rows": table["data"]["rows"], "caption": "",
                   "source": {"source": deck.get("file", {}).get("name"),
                              "locator": f"slide {index} table"}}
                  for table in slide["tables"]]
        charts = []
        for chart in slide["charts"]:
            data = chart["data"]
            if data.get("categories") and data.get("series"):
                chart_type = "column"
                raw_type = data.get("chart_type", "").upper()
                if "PIE" in raw_type:
                    chart_type = "pie"
                elif "LINE" in raw_type:
                    chart_type = "line"
                elif "BAR" in raw_type:
                    chart_type = "bar"
                charts.append({"chart_type": chart_type, "categories": data["categories"],
                               "series": data["series"], "title": data.get("title"),
                               "source": {"source": deck.get("file", {}).get("name"),
                                          "locator": f"slide {index} chart"}})
        text_all = " ".join([title] + [b["text"] for b in bullets])
        evidence = _evidence_for_text(digest, text_all)
        if digest.get("old_deck"):
            evidence.append({"source": deck.get("file", {}).get("name"), "locator": f"slide {index}",
                             "note": "starting deck page", "kind": "deck"})
        if slide.get("notes"):
            for match in re.finditer(r"(?:p\.?|page|页)\s*(\d+)", slide["notes"], re.I):
                evidence.append({"source": "speaker notes", "locator": f"page {match.group(1)}",
                                 "note": _shorten(slide["notes"], 100), "kind": "notes_hint"})
        plan_slides.append({
            "plan_id": f"s{len(plan_slides) + 1:02d}",
            "role": role,
            "title": title or (deck_title if role == "cover" else f"第 {index} 页"),
            "subtitle": "" if role != "cover" else _cover_subtitle(slide, constraints),
            "bullets": bullets,
            "takeaway": "",
            "figures": figures,
            "tables": tables,
            "charts": charts,
            "notes": slide.get("notes") or "",
            "evidence": evidence,
            "claim": _shorten(bullets[0]["text"], 120) if bullets else title,
            "migrated_from": [index],
            "status": "draft",
        })
        migration_map.append({
            "from_slide": index, "from_layout": slide.get("layout_name"),
            "to_plan_id": plan_slides[-1]["plan_id"], "role": role,
            "moved": {"texts": len(bullets), "figures": len(figures),
                      "tables": len(tables), "charts": len(charts),
                      "notes": bool(slide.get("notes"))},
            "dropped_pictures": [p["shape"] for p in slide["pictures"] if p["role_guess"] != "content"],
            "status": "migrated",
        })
    for item in deck.get("omitted_shapes", []):
        omissions.append({"item": f"slide {item['slide']} shape {item['shape']}",
                          "reason": item["reason"],
                          "preserved_in": "migration_map.dropped/omitted_shapes"})
    if not title_seen and plan_slides:
        plan_slides[0]["title"] = plan_slides[0]["title"] or deck_title
    if not any(s["role"] == "conclusion" for s in plan_slides) and plan_slides:
        plan_slides.append({
            "plan_id": f"s{len(plan_slides) + 1:02d}", "role": "conclusion",
            "title": "结论与展望",
            "bullets": [{"text": "本页由草稿器补齐：请依据原文核对结论要点。", "level": 0}],
            "takeaway": "", "figures": [], "tables": [], "charts": [],
            "notes": "草稿器未在旧稿中找到结论页，补齐占位结论页，需人工/Agent 核对。",
            "evidence": [], "claim": "", "migrated_from": [], "status": "draft",
        })
        omissions.append({"item": "conclusion",
                          "reason": "starting deck had no conclusion slide; a placeholder conclusion slide was added for review",
                          "preserved_in": "plan slide with status draft"})
    return {
        "schema": "deckforge.plan/1",
        "deck_title": deck_title,
        "slides": plan_slides,
        "omissions": omissions,
        "migration_map": migration_map,
        "draft_meta": {"generator": "draft-from-deck",
                       "source_deck": deck.get("file", {}).get("name"),
                       "reviewed": False,
                       "warnings": ["草稿由旧稿逐页启发式迁移，标题/要点/证据需核对后再定稿"]},
    }


def _cover_subtitle(slide: dict, constraints: dict) -> str:
    lines = []
    for block in slide["texts"]:
        if block["placeholder_type"] and "SUBTITLE" in block["placeholder_type"]:
            lines.extend(p["text"] for p in block["paragraphs"])
    if not lines:
        lines = [p["text"] for block in slide["texts"] for p in block["paragraphs"]
                 if any(word in p["text"].lower() for word in COVER_WORDS)][:3]
    subtitle = " · ".join(_clean(x) for x in lines[:3] if _clean(x))
    if constraints.get("audience") and not subtitle:
        subtitle = constraints["audience"]
    return _shorten(subtitle, 120)


# --------------------------------------------------------------------------
# Draft from paper material only
# --------------------------------------------------------------------------
def _figures_for_section(section: dict, digest: dict) -> list[dict]:
    section_text = section.get("text") or ""
    section_tokens = token_set(section_text)
    section_pages = _locator_pages(section.get("locator", ""))
    matched = []
    for figure in digest.get("figures", []):
        pages = _locator_pages(figure.get("locator", ""))
        caption = figure.get("caption") or ""
        score = 0.0
        if pages & section_pages:
            score += 0.6
        score += jaccard(token_set(caption), section_tokens) * 1.4
        if figure.get("label") and figure["label"] in section_text.lower():
            score += 0.8
        if score >= 0.65:
            matched.append((score, figure))
    matched.sort(key=lambda pair: pair[0], reverse=True)
    return [figure for _, figure in matched[:4]]


def _tables_for_section(section: dict, digest: dict) -> list[dict]:
    section_text = normalize_for_match(section.get("text") or "")
    result = []
    for table in digest.get("tables", []):
        rows = table.get("rows") or (table.get("sheets", [{}])[0].get("rows") if table.get("sheets") else [])
        if not rows:
            continue
        header = " ".join(str(cell) for cell in rows[0])
        key = normalize_for_match(header)[:12]
        if key and key in section_text:
            result.append({"rows": rows[:12], "caption": header[:120],
                           "source": {"source": table.get("source"), "locator": "table"}})
    return result[:2]


def draft_from_source(digest: dict, constraints: dict, deck_title: str = "") -> dict:
    units = digest.get("units", [])
    language = digest.get("language", "zh")
    headings = []
    for unit in units:
        heading = _clean(unit.get("heading") or "")
        if heading and heading != "(preamble)" and not heading.startswith("#"):
            headings.append((heading, unit))
    if not headings and units:
        headings = [("正文", units[0])]
    title = deck_title or (headings[0][0] if headings else "学术汇报")
    preamble = next((u for u in units if u.get("heading") == "(preamble)"), None)
    subtitle_lines = []
    if preamble:
        for line in preamble["text"].splitlines():
            if any(word in line.lower() for word in COVER_WORDS):
                subtitle_lines.append(_clean(line))
    slides = [{
        "plan_id": "s01", "role": "cover", "title": title,
        "subtitle": _shorten(" · ".join(subtitle_lines[:3]), 120),
        "bullets": [], "takeaway": "", "figures": [], "tables": [], "charts": [],
        "notes": "封面。标题取自源材料首个一级标题。",
        "evidence": ([{"source": preamble["source"], "locator": preamble["locator"],
                       "note": "title/author block", "kind": "section"}] if preamble else []),
        "claim": "", "migrated_from": [], "status": "draft",
    }]
    outline_items = [{"text": h, "level": 0} for h, _ in headings[:8]]
    if len(outline_items) >= 2:
        slides.append({
            "plan_id": f"s{len(slides) + 1:02d}", "role": "outline", "title": "汇报提纲",
            "bullets": outline_items, "takeaway": "", "figures": [], "tables": [], "charts": [],
            "notes": "目录页：按源材料章节顺序组织。",
            "evidence": [{"source": h_unit["source"], "locator": h_unit["locator"],
                          "note": h, "kind": "section"} for h, h_unit in headings[:8]],
            "claim": "", "migrated_from": [], "status": "draft",
        })
    conclusion_added = False
    for heading, unit in headings:
        heading_l = heading.lower()
        if any(word in heading_l for word in REFERENCE_WORDS):
            lines = [_clean(line) for line in unit["text"].splitlines() if len(_clean(line)) > 20]
            slides.append({
                "plan_id": f"s{len(slides) + 1:02d}", "role": "references", "title": heading,
                "bullets": [{"text": _shorten(line, 180), "level": 0} for line in lines[:8]],
                "takeaway": "", "figures": [], "tables": [], "charts": [],
                "notes": "参考文献页，逐条保留源材料定位。",
                "evidence": [{"source": unit["source"], "locator": unit["locator"],
                              "note": heading, "kind": "section"}],
                "claim": "", "migrated_from": [], "status": "draft",
            })
            continue
        sentences = _sentences(unit["text"])
        numeric = [s for s in sentences if extract_numbers(s)]
        chosen = (numeric[:3] + [s for s in sentences if s not in numeric][:2])[:4]
        if not chosen:
            continue
        figures = _figures_for_section(unit, digest)
        tables = _tables_for_section(unit, digest)
        is_conclusion = any(word in heading_l for word in CONCLUSION_WORDS)
        role = "conclusion" if is_conclusion else ("data_figure" if figures else
                                                  ("data_table" if tables else "content"))
        if is_conclusion:
            conclusion_added = True
        slides.append({
            "plan_id": f"s{len(slides) + 1:02d}", "role": role, "title": heading,
            "bullets": [{"text": _shorten(s, 150), "level": 0} for s in chosen],
            "takeaway": _shorten(numeric[0], 110) if numeric else "",
            "figures": [_figure_entry(figure, Path(".")) for figure in figures],
            "tables": tables,
            "charts": [],
            "notes": unit["text"][:900],
            "evidence": [{"source": unit["source"], "locator": unit["locator"],
                          "note": heading, "kind": "section"}] +
                        [{"source": f.get("source"), "locator": f.get("locator"),
                          "note": (f.get("caption") or "")[:100], "kind": "figure"} for f in figures],
            "claim": _shorten(numeric[0], 120) if numeric else _shorten(chosen[0], 120),
            "migrated_from": [], "status": "draft",
        })
    if not conclusion_added:
        tail = units[-3:] if units else []
        bullets = []
        for unit in tail:
            for sentence in _sentences(unit["text"]):
                if extract_numbers(sentence):
                    bullets.append({"text": _shorten(sentence, 140), "level": 0})
                if len(bullets) >= 3:
                    break
        slides.append({
            "plan_id": f"s{len(slides) + 1:02d}", "role": "conclusion", "title": "结论",
            "bullets": bullets or [{"text": "源材料未识别出结论段，请依据末章核对。", "level": 0}],
            "takeaway": "", "figures": [], "tables": [], "charts": [],
            "notes": "结论页由末段带数字句子汇总，需核对。",
            "evidence": [{"source": u["source"], "locator": u["locator"],
                          "note": "tail section", "kind": "section"} for u in tail],
            "claim": "", "migrated_from": [], "status": "draft",
        })
    return {
        "schema": "deckforge.plan/1", "deck_title": title, "slides": slides,
        "omissions": [], "migration_map": [],
        "draft_meta": {"generator": "draft-from-source", "language": language,
                       "reviewed": False,
                       "warnings": ["草稿由章节启发式生成；要点为原文句子截取，需核对是否忠实"]},
    }


# --------------------------------------------------------------------------
# Budget, merge, validate
# --------------------------------------------------------------------------
PRIORITY = {"cover": 100, "conclusion": 95, "outline": 82, "data_figure": 72,
            "data_table": 70, "comparison": 68, "content": 62, "section": 40,
            "references": 30, "appendix": 20}


def enforce_budget(plan: dict, budget: int | None, exact: bool = False) -> dict:
    slides = plan.get("slides", [])
    if not budget or len(slides) <= budget:
        if exact and budget and len(slides) < budget:
            _fill_budget(plan, budget)
        return plan
    indexed = list(enumerate(slides))
    keep: list[int] = []
    dropped: list[dict] = []
    for position in sorted(indexed, key=lambda pair: (PRIORITY.get(pair[1]["role"], 50), -pair[0]),
                           reverse=True):
        if len(keep) < budget:
            keep.append(position[0])
        else:
            dropped.append({"index": position[0], "slide": position[1]})
    keep.sort()
    dropped.sort(key=lambda item: item["index"])
    if not any(slides[i]["role"] == "conclusion" for i in keep):
        # The conclusion is the one page that must survive a budget cut.
        conclusion = next((i for i, s in indexed if s["role"] == "conclusion"), None)
        if conclusion is not None and keep:
            victim = min(keep, key=lambda i: PRIORITY.get(slides[i]["role"], 50))
            keep[keep.index(victim)] = conclusion
            keep = sorted(set(keep))
            dropped = [d for d in dropped if d["index"] != conclusion]
    plan["slides"] = [slides[i] for i in keep]
    for item in dropped:
        slide = item["slide"]
        target = _nearest_kept(plan["slides"], slide)
        note = f"[省略页 {slide.get('plan_id')} {slide.get('title')!r}] 原因: 页数预算 {budget}；内容保留于本页备注。"
        if target is not None:
            target["notes"] = (target.get("notes") or "") + "\n" + note + "\n" + \
                "\n".join(b["text"] for b in slide.get("bullets", []))
            preserved = f"notes of {target['plan_id']}"
        else:
            preserved = "plan.omissions"
        plan.setdefault("omissions", []).append({
            "item": slide.get("title") or slide.get("plan_id"),
            "reason": f"slide budget {budget} exceeded; lower-priority page dropped by draft heuristics",
            "preserved_in": preserved, "source_role": slide.get("role"),
            "evidence": slide.get("evidence", []),
        })
    plan.setdefault("draft_meta", {})["budget"] = {"limit": budget, "kept": len(plan["slides"]),
                                                   "dropped": len(dropped), "exact": exact}
    return plan


def _nearest_kept(kept: list[dict], dropped: dict) -> dict | None:
    if not kept:
        return None
    same_role = [s for s in kept if s["role"] == dropped["role"]]
    return (same_role or kept)[-1]


def _fill_budget(plan: dict, budget: int) -> None:
    """Reach an exact slide budget with real content only.

    Order of preference: split a dense bullet page into a continuation page,
    then give an already extracted figure its own page.  Nothing is invented.
    """
    slides = plan.get("slides", [])
    splits = 0
    while len(slides) < budget:
        split_weight = {"content": 3, "conclusion": 2, "data_table": 2, "outline": 1}
        candidates = [(split_weight.get(s.get("role"), 0), len(s.get("bullets") or []), index)
                      for index, s in enumerate(slides)
                      if s.get("role") in split_weight
                      and len(s.get("bullets") or []) >= 5 and not s.get("omit")]
        if not candidates:
            break
        _, _, index = max(candidates)
        original = slides[index]
        bullets = original["bullets"]
        half = len(bullets) // 2
        continuation = {
            "plan_id": f"b{len(slides) + 1:02d}",
            "role": original["role"],
            "title": (original.get("title") or "") + "（续）",
            "subtitle": "", "bullets": bullets[half:], "takeaway": "",
            "figures": [], "tables": [], "charts": [],
            "notes": f"由 {original.get('plan_id')} 拆分：原页要点较多，按可读性拆为两页。",
            "evidence": original.get("evidence", []),
            "claim": original.get("claim", ""),
            "migrated_from": original.get("migrated_from", []),
            "status": "draft",
        }
        original["bullets"] = bullets[:half]
        slides.insert(index + 1, continuation)
        plan.setdefault("draft_meta", {}).setdefault("budget_splits", []).append(
            {"from": original.get("plan_id"), "to": continuation["plan_id"]})
        splits += 1
    used = {json_fingerprint(figure) for slide in slides for figure in slide.get("figures", [])}
    figures = []
    seen_figure = set()
    for slide in slides:
        for figure in slide.get("figures", []):
            key = json_fingerprint(figure)
            if key not in seen_figure:
                seen_figure.add(key)
                figures.append(figure)
    figure_pages = 0
    for figure in figures:
        if len(slides) >= budget:
            break
        duplicate = json_fingerprint(figure) in used
        slides.insert(max(1, len(slides) - 1), {
            "plan_id": f"f{len(slides) + 1:02d}", "role": "data_figure",
            "title": figure.get("caption") or "补充图表",
            "bullets": [], "takeaway": "", "figures": [figure], "tables": [], "charts": [],
            "notes": ("预算补齐页：复用已抽取的图表，不新增内容。"
                      + ("（该图已在其他页出现）" if duplicate else "")),
            "evidence": [{"source": (figure.get("source") or {}).get("source"),
                          "locator": (figure.get("source") or {}).get("locator"),
                          "note": "figure reuse", "kind": "figure"}],
            "claim": "", "migrated_from": [], "status": "draft",
        })
        used.add(json_fingerprint(figure))
        plan.setdefault("omissions", []).append({
            "item": f"budget fill {figure.get('label') or figure.get('caption')}",
            "reason": "exact slide count requested; an existing figure page was added instead of inventing content",
            "preserved_in": "new data_figure slide"})
        figure_pages += 1
    meta = plan.setdefault("draft_meta", {})
    meta["budget_fill"] = {"figure_pages": figure_pages, "split_pages": splits,
                           "reached": len(slides), "target": budget}


def json_fingerprint(value) -> str:
    import json
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def validate_plan(plan: dict, digest: dict | None = None, budget: int | None = None,
                  figure_workdir: Path | None = None) -> dict:
    errors, warnings = [], []
    slides = plan.get("slides") or []
    if not slides:
        errors.append("plan has no slides")
        return {"errors": errors, "warnings": warnings, "ok": False, "slide_count": 0}
    if budget and len([s for s in slides if not s.get("omit")]) > budget:
        warnings.append(f"plan has {len(slides)} slides, budget is {budget}; build will still run but the budget check fails")
    live = [s for s in slides if not s.get('omit')]
    if any('seconds' in s for s in live):
        if any(type(s.get('seconds')) is not int or s['seconds'] <= 0 for s in live):
            errors.append('give every presented page a positive integer duration in seconds')
        else:
            minutes = (plan.get('constraints') or {}).get('duration_min')
            if minutes and sum(s['seconds'] for s in live) > float(minutes)*60:
                errors.append('planned speech exceeds the time budget')
    ids = set()
    for index, slide in enumerate(slides, start=1):
        sid = slide.get("plan_id") or f"#{index}"
        if sid in ids:
            errors.append(f"duplicate plan_id {sid!r}")
        ids.add(sid)
        role = slide.get("role")
        if role not in ROLES:
            errors.append(f"{sid}: unknown role {role!r}")
            continue
        title = _clean(slide.get("title") or "")
        if not title:
            errors.append(f"{sid}: missing title")
        if role in ("content", "outline", "conclusion", "references", "appendix", "comparison") \
                and not slide.get("bullets") and not slide.get("tables") and not slide.get("charts") \
                and not slide.get("figures"):
            warnings.append(f"{sid}: {role} slide has no bullets, figures, tables or charts")
        if role == "data_figure" and not slide.get("figures"):
            warnings.append(f"{sid}: data_figure slide has no figure")
        for table in slide.get('tables',[]):
            rows = table.get('rows') or []
            if not rows or not rows[0] or len(rows)>8 or len(rows[0])>6 or any(len(r)!=len(rows[0]) for r in rows):
                errors.append(f'{sid}: split large tables or correct ragged cells before transfer')
        for chart in slide.get('charts',[]):
            n = len(chart.get('categories') or [])
            if not n or not chart.get('series') or chart.get('chart_type','column') not in {'column','line','bar','pie'}:
                errors.append(f'{sid}: inspect chart categories, series and chart type')
            for series in chart.get('series',[]):
                vals=series.get('values') or []
                if len(vals)!=n or any(v is not None and (type(v) not in (int,float) or not math.isfinite(v)) for v in vals):
                    errors.append(f'{sid}: chart data must be aligned finite numbers or explicit nulls')
        for figure in slide.get("figures", []):
            if not figure.get("path"):
                warnings.append(f"{sid}: figure has no source path (caption={figure.get('caption')!r})")
            elif figure_workdir is not None and not (Path(figure_workdir) / figure["path"]).exists():
                warnings.append(f"{sid}: figure path not found: {figure['path']}")
        if not slide.get("evidence") and role not in ("cover", "section"):
            warnings.append(f"{sid}: no evidence locator attached")
        if slide.get("omit") and not slide.get("omission_reason"):
            warnings.append(f"{sid}: omitted slide without omission_reason")
        if len(title) > 70:
            warnings.append(f"{sid}: title is long ({len(title)} chars); fitting will shrink it")
    if digest is not None:
        for slide in slides:
            text = " ".join([slide.get("title") or "", slide.get("takeaway") or ""] +
                            [b.get("text", "") if isinstance(b, dict) else str(b)
                             for b in slide.get("bullets", [])])
            for number in extract_numbers(text):
                if not locate_number(digest, number):
                    warnings.append(f"{slide.get('plan_id')}: number {number!r} not found in source digest")
    return {"errors": errors, "warnings": warnings, "ok": not errors, "slide_count": len(slides)}


def finalize_plan(plan: dict, digest: dict, constraints: dict, template_profile: dict,
                  budget: int | None, exact: bool) -> dict:
    plan.setdefault("schema", "deckforge.plan/1")
    plan["language"] = plan.get("language") or digest.get("language") or constraints.get("language") or "zh"
    plan["constraints"] = constraints
    plan["template"] = {
        "file": template_profile.get("file", {}).get("name"),
        "sha256": template_profile.get("file", {}).get("sha256"),
        "slide_size": template_profile.get("slide_size"),
    }
    plan = enforce_budget(plan, budget, exact=exact)
    for index, slide in enumerate(plan["slides"], start=1):
        slide["plan_id"] = slide.get("plan_id") or f"s{index:02d}"
        slide.setdefault("figures", [])
        slide.setdefault("tables", [])
        slide.setdefault("charts", [])
        slide.setdefault("bullets", [])
        slide.setdefault("evidence", [])
        slide.setdefault("notes", "")
        slide.setdefault("takeaway", "")
        slide.setdefault("subtitle", "")
        slide.setdefault("migrated_from", [])
        normalized = []
        for bullet in slide["bullets"]:
            if isinstance(bullet, str):
                normalized.append({"text": bullet, "level": 0})
            else:
                normalized.append(bullet)
        slide["bullets"] = normalized
    plan["coverage"] = {
        "roles": {role: sum(1 for s in plan["slides"] if s["role"] == role) for role in ROLES
                 if any(s["role"] == role for s in plan["slides"])},
        "page_types": [ROLE_LABELS[s["role"]] for s in plan["slides"]],
        "omitted": len(plan.get("omissions", [])),
    }
    return plan
