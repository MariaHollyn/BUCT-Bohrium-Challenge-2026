"""Discover inputs from an unknown case bundle (case.json + task.md + files).

The platform schema is not fixed, so the loader walks the JSON for file-like
strings, falls back to scanning the case directory, and records every
decision it made.  Nothing is assumed from a label: files are read and
profiled later.
"""
from __future__ import annotations

import json
import os

from .errors import InputError

DATA_EXTS = {".csv", ".tsv", ".txt", ".json", ".jsonl", ".ndjson", ".db", ".sqlite",
             ".sqlite3", ".xlsx", ".psv"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".tif", ".tiff"}
DOC_EXTS = {".md"}

INTENT_KEYWORDS = {
    "relationship": ["相关", "关系", "散点", "correlation", "relationship", "scatter", "关联"],
    "comparison": ["比较", "差异", "各组", "对比", "显著", "compare", "difference", "group", "versus", "vs"],
    "trend": ["趋势", "随时间", "时间序列", "trend", "over time", "time series", "变化"],
    "distribution": ["分布", "直方", "distribution", "histogram", "频率"],
    "composition": ["构成", "占比", "比例", "组成", "composition", "proportion", "share", "百分比"],
    "matrix": ["矩阵", "热图", "相关矩阵", "heatmap", "matrix", "correlation matrix"],
}


def _walk_strings(obj, out):
    if isinstance(obj, str):
        out.append(obj)
    elif isinstance(obj, dict):
        for v in obj.values():
            _walk_strings(v, out)
    elif isinstance(obj, list):
        for v in obj:
            _walk_strings(v, out)


def _walk_contract(obj, out):
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k == "output_contract" and isinstance(v, (dict, list)):
                out.append(v)
            else:
                _walk_contract(v, out)
    elif isinstance(obj, list):
        for v in obj:
            _walk_contract(v, out)


def infer_intent(task_text):
    """Keyword vote over the task statement; returns (intent, scores)."""
    text = (task_text or "").lower()
    scores = {}
    for intent, words in INTENT_KEYWORDS.items():
        scores[intent] = sum(text.count(w.lower()) for w in words)
    best = max(scores, key=scores.get) if scores else None
    if not best or scores[best] == 0:
        return "auto", scores
    return best, scores


def mentioned_columns(task_text, column_names):
    """Columns whose name (or a distinctive part) appears in the task text."""
    text = (task_text or "")
    hits = []
    for name in column_names:
        if name and name in text:
            hits.append(name)
            continue
        parts = [p for p in str(name).replace("_", " ").replace("-", " ").split() if len(p) >= 3]
        if any(p in text for p in parts):
            hits.append(name)
    return hits


def load_case(path):
    """Return a dict describing the case bundle."""
    if not os.path.exists(path):
        raise InputError(f"case file not found: {path}", code="file_not_found")
    case_dir = os.path.dirname(os.path.abspath(path))
    with open(path, encoding="utf-8-sig") as fh:
        try:
            obj = json.load(fh)
        except json.JSONDecodeError as exc:
            raise InputError(f"case.json is not valid JSON: {exc}", code="bad_case_json")
    strings = []
    _walk_strings(obj, strings)
    contracts = []
    _walk_contract(obj, contracts)
    case_id = None
    for key in ("case_id", "id", "name", "task_id"):
        if isinstance(obj.get(key), (str, int)):
            case_id = obj[key]
            break
    data, docs, images = [], [], []
    for s in strings:
        ext = os.path.splitext(s.lower())[1]
        cand = s if os.path.isabs(s) else os.path.normpath(os.path.join(case_dir, s))
        if ext in DATA_EXTS:
            data.append(cand)
        elif ext in IMAGE_EXTS:
            images.append(cand)
        elif ext in DOC_EXTS:
            docs.append(cand)
    # fall back to a directory scan for anything not mentioned in the JSON
    if not data:
        for root, _dirs, files in os.walk(case_dir):
            for f in sorted(files):
                ext = os.path.splitext(f.lower())[1]
                p = os.path.join(root, f)
                if ext in DATA_EXTS and p != os.path.abspath(path):
                    data.append(p)
                elif ext in DOC_EXTS:
                    docs.append(p)
    data = [p for p in dict.fromkeys(data) if p != os.path.abspath(path)]
    docs = list(dict.fromkeys(docs))
    task_md = None
    for d in docs:
        if os.path.basename(d).lower() == "task.md":
            task_md = d
            break
    if task_md is None and os.path.isfile(os.path.join(case_dir,'task.md')):
        task_md = os.path.join(case_dir,'task.md')
    if task_md is None and docs:
        task_md = docs[0]
    task_text = ""
    if task_md and os.path.exists(task_md):
        with open(task_md, encoding="utf-8-sig", errors="replace") as fh:
            task_text = fh.read()
    intent, scores = infer_intent(task_text)
    dictionary = None
    for d in data:
        if "dict" in os.path.basename(d).lower() and os.path.splitext(d)[1] in (".json", ".csv", ".tsv"):
            dictionary = d
            break
    return {
        "case_id": case_id if case_id is not None else os.path.splitext(os.path.basename(path))[0],
        "case_file": path,
        "case_dir": case_dir,
        "task_md": task_md,
        "task_text": task_text,
        "intent": intent,
        "intent_scores": scores,
        "data_files": data,
        "image_files": images,
        "doc_files": docs,
        "dictionary": dictionary,
        "output_contracts": contracts,
        "raw_keys": sorted(obj.keys()) if isinstance(obj, dict) else [],
    }
