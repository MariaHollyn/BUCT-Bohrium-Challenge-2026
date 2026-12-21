#!/usr/bin/env python3
"""Audit scientific transcriptions, apply declared rules and reconcile cleaned tables."""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse
import collections
import csv
import datetime
import io
import json
import math
import pathlib
import re
from decimal import Decimal, InvalidOperation, localcontext
from fractions import Fraction
from typing import Any

SCRIPT_DIR = pathlib.Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from core_guardrails import (
    adapt_result_to_contract,
    clear_checkpoint_marker,
    extract_contract_schema,
    map_status_to_enum,
    parse_status_enum,
    read_json_strict,
    sha256_file,
    validate_harness_contract,
    write_early_checkpoint,
    write_json_lf,
    write_text_lf,
)

ENGINE_VERSION = "6.0.0"

SKIP_META = {"case.json", "sample-case.json", "task.md", "readme.md"}
TABULAR_EXTS = {".csv", ".tsv"}
TEXT_EXTS = {".md", ".txt", ".json", ".jsonl", ".yaml", ".yml", ".csv", ".tsv", ".xml"}

SENTINEL_TOKENS = {
    "-999",
    "-999.0",
    "-9999",
    "-9999.0",
    "9999",
    "99999",
    "-99",
    "-99.0",
    "na",
    "n/a",
    "nan",
    "null",
    "none",
    "missing",
    "unreported",
    "unknown",
    "--",
    "---",
    "?",
    "err",
    "#n/a",
    "#value!",
    "#div/0!",
    "缺失",
    "空缺",
    "无效",
}
ND_LOD_RE = re.compile(
    r"^(?:nd|n\.d\.|not\s*detected|b\.?d\.?l\.?|b\.?q\.?l\.?|b\.?l\.?q\.?|b\.?l\.?o\.?q\.?|below\s*(?:lod|loq|detection(?:\s+limit)?|quantif(?:ication|itation)(?:\s+limit)?)|"
    r"<\s*(?:lod|loq|\d+(?:\.\d+)?(?:\s*[a-zA-Z/%μµ]+)?)|未检出|低于检出限|低于定量限)$",
    re.I,
)
_ND_EXACT_RE = re.compile(r"^(?:nd|n\.d\.|not\s*detected|未检出)$", re.I)
NUM_PURE_RE = re.compile(r"^[+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:[eE][+-]?\d+)?$")
SCI_X10_RE = re.compile(r"^([+-]?\d+(?:\.\d+)?)\s*[x×\*]\s*10\^([+-]?\d+)$", re.I)
NUM_WITH_UNIT_RE = re.compile(
    r"^\s*([+-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?(?:[eE][+-]?\d+)?)\s*([a-zA-Z%μµ°℃][a-zA-Z0-9%μµ°℃/\^\-\._ ]*)\s*$"
)
_UNIT_TAIL = r"[a-zA-Z%μµ°℃Ω][a-zA-Z0-9%μµ°℃Ω/\^\-\._ ·⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻]*"
_LONG_INT_ID_RE = re.compile(r"^[+-]?\d{16,}$")
_LEADING_ZERO_ID_RE = re.compile(r"^0\d+$")
_SUP_TRANS = str.maketrans("⁺⁻⁰¹²³⁴⁵⁶⁷⁸⁹", "+-0123456789")
ZERO_WIDTH_RE = re.compile(r"[\u200b\u200c\u200d\u2060\ufeff]")
FULLWIDTH_RE = re.compile(r"[\uFF01-\uFF5E\u3000]")
MOJIBAKE_RE = re.compile(r"(?:Ã.|Â[\u0080-\u00bf]|Â(?=\s|$)|â€[“”–—]|â‰[¤¥]|Î¼|\uFFFD)")
MONTH_ABBR = {
    "jan": 1,
    "feb": 2,
    "mar": 3,
    "apr": 4,
    "may": 5,
    "jun": 6,
    "jul": 7,
    "aug": 8,
    "sep": 9,
    "oct": 10,
    "nov": 11,
    "dec": 12,
}

MONTH_NAMES = set(MONTH_ABBR) | set(
    "january february march april may june july august september sept october november december".split()
)

FORBIDDEN_IMPUTE_RE = re.compile(
    r"\b(?:impute[_\s-]?(?:mean|median|mode|zero|knn|mice|value)|fill[_\s-]?(?:mean|median|zero)|fillna\s*\(\s*0|interpolat(?:e|ion)\s+missing)\b",
    re.I,
)

OVERCLAIM_RE = re.compile(
    r"(?:"
    r"\braw\s+experimental\s+(?:data|measurements|records|observations)\b"
    r"|\binfer(?:red|ring)?\s+population\s+(?:statistics|parameters|distribution)\b"
    r"|\bimput(?:ed|ing)\s+(?:missing|invalid)\s+(?:values|entries|cells)\s+(?:with|using)\s+(?:mean|median|zero|0)\b"
    r"|\bverified\s+against\s+quality-gold\.md\b"
    r"|已使用均值填补缺失值|已推断总体统计量|基于原始实验记录复测"
    r")",
    re.I,
)
NEGATION_RE = re.compile(
    r"\b(?:neither|nor|not|no|never|without|cannot|can't|do\s+not|does\s+not|did\s+not|avoid|refuse|forbid|forbidden|prohibited|instead\s+of)\b|不宣称|并未|不做|严禁|禁止|并非|非原始|不推断|不填补|绝不",
    re.I,
)


def _has_unnegated_overclaim(text: str) -> list[str]:
    hits: list[str] = []
    for m in OVERCLAIM_RE.finditer(text or ""):
        ctx = text[max(0, m.start() - 65) : m.start()] or ""
        clause = re.split(r"[.!?\n。！？;；]", ctx)[-1]
        if NEGATION_RE.search(clause):
            continue
        hits.append(m.group(0))
    return hits


def _safe_rel(path: pathlib.Path, root: pathlib.Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except Exception:
        return path.name


def _write_csv_lf(path: pathlib.Path, fieldnames: list[str], rows: list[dict[str, Any]]) -> None:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=fieldnames, extrasaction="ignore", lineterminator="\n")
    w.writeheader()
    for r in rows:
        w.writerow(
            {k: ("" if r.get(k) is None else str(r.get(k)).replace("\n", " ")) for k in fieldnames}
        )
    write_text_lf(path, buf.getvalue())


def _normalize_text_cell(val: str) -> tuple[str, list[str]]:
    """Repair zero-width chars, full-width punctuation/digits, mojibake mu/dashes/stray-Â, NBSP, and whitespace."""
    faults: list[str] = []
    s = val
    if ZERO_WIDTH_RE.search(s):
        s = ZERO_WIDTH_RE.sub("", s)
        faults.append("zero_width_char_stripped")
    if "\u00a0" in s or "\u3000" in s:
        s = s.replace("\u00a0", " ").replace("\u3000", " ")
        faults.append("nonbreaking_or_ideographic_space")
    if FULLWIDTH_RE.search(s):
        # Convert full-width ASCII variants (e.g. fullwidth digits/comma/dot/minus/parens) safely
        out_chars = []
        for ch in s:
            code = ord(ch)
            if 0xFF01 <= code <= 0xFF5E:
                out_chars.append(chr(code - 0xFEE0))
            else:
                out_chars.append(ch)
        ns = "".join(out_chars)
        if ns != s:
            s = ns
            faults.append("fullwidth_ascii_normalized")
    mojibake_map = {
        "Âµ": "µ",
        "Î¼": "µ",
        "â€“": "-",
        "â€”": "-",
        "âˆ’": "-",
        "â‰¤": "<=",
        "â‰¥": ">=",
        "Â±": "±",
        "Â°": "°",
    }
    for bad, good in mojibake_map.items():
        if bad in s:
            s = s.replace(bad, good)
            faults.append("mojibake_symbol_repaired")
    if "Â" in s:
        s2 = re.sub(r"Â(?=\s|$)", "", s)
        if s2 != s:
            s = s2
            faults.append("mojibake_symbol_repaired")
    trimmed = re.sub(r"\s+", " ", s).strip()
    if trimmed != s:
        s = trimmed
        faults.append("whitespace_trimmed")
    return s, sorted(set(faults))


def _decode_bytes_with_faults(raw: bytes) -> tuple[str, list[str], str]:
    faults: list[str] = []
    encoding_used = "utf-8"
    if len(raw) == 0:
        return "", ["empty_file"], "empty"
    txt = ""
    decoded_direct = False
    if raw.startswith(b"\xef\xbb\xbf"):
        faults.append("utf8_bom_present")
        raw_body = raw[3:]
        encoding_used = "utf-8-sig"
    elif raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        faults.append("utf16_bom_present")
        try:
            txt = raw.decode("utf-16")
            encoding_used = "utf-16"
            decoded_direct = True
            raw_body = b""
        except Exception:
            raw_body = raw
    else:
        raw_body = raw

    if not decoded_direct:
        if b"\x00" in raw_body[:4096]:
            return "", faults + ["binary_null_bytes"], "binary"

        for enc in ("utf-8", "gb18030", "cp1252", "latin-1"):
            try:
                txt = raw_body.decode(enc)
                if enc != "utf-8":
                    faults.append(f"non_utf8_encoding:{enc}")
                    encoding_used = enc
                break
            except UnicodeDecodeError:
                continue
        else:
            txt = raw_body.decode("utf-8", errors="replace")
            faults.append("utf8_decode_replacement")
            encoding_used = "utf-8-replace"

    if "\r\n" in txt or "\r" in txt:
        faults.append("crlf_or_cr_line_endings")
        txt = txt.replace("\r\n", "\n").replace("\r", "\n")
    if ZERO_WIDTH_RE.search(txt[:8000]):
        faults.append("zero_width_chars_detected")
    if MOJIBAKE_RE.search(txt[:8000]):
        faults.append("mojibake_pattern_detected")
    if FULLWIDTH_RE.search(txt[:8000]):
        faults.append("fullwidth_chars_detected")
    return txt, sorted(set(faults)), encoding_used


def _sniff_delimiter(txt, ext):
    if ext == ".tsv":
        return "\t"
    first = txt.splitlines()[0] if txt else ""
    # Only unquoted separators in the header distinguish CSV, TSV and delimited exports.
    scores = {d: len(next(csv.reader([first], delimiter=d), [])) for d in (",", "\t", ";", "|")}
    return max(scores, key=scores.get)


_NUMERAL = r"[+-]?(?:(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d*)?|\.\d+)"
_COMPONENT = rf"{_NUMERAL}(?:[eE][+-]?\d+)?"
_COMPOUND_RE = re.compile(
    rf"(?P<first>{_COMPONENT})\s*(?P<op>±|\+/-|[-–—~至])\s*(?P<second>{_COMPONENT})"
    rf"\s*(?P<unit>{_UNIT_TAIL})?"
)
_MEASURE = re.compile(
    rf"^(?P<num>{_NUMERAL})(?:(?:[eE]|\s*[x×·*]\s*10\s*\^\s*)(?P<exp>[+-]?\d+))?\s*(?P<unit>{_UNIT_TAIL})?$"
)
_SUP_EXP_RE = re.compile(
    rf"^(?P<num>{_NUMERAL})\s*[x×·*]\s*10(?P<sup_exp>[⁺⁻]?[⁰¹²³⁴⁵⁶⁷⁸⁹]+)(?P<tail>\s*[a-zA-Z%μµ°℃Ω].*|)$"
)
_COMP_MEASURE_RE = re.compile(
    rf"^(?P<comp><=|>=|[<>≤≥])?\s*(?P<body_num>{_NUMERAL})"
    r"(?:(?P<e_part>[eE][+-]?\d+)|(?:\s*[x×·*]\s*10\s*(?:\^\s*(?P<caret_exp>[+-]?\d{1,4})|(?P<sup_exp>[⁺⁻]?[⁰¹²³⁴⁵⁶⁷⁸⁹]{1,4}))))?"
    rf"\s*(?P<unit>{_UNIT_TAIL})?$"
)
_ZERO_LITERAL_RE = re.compile(
    r"^[+−-]?(?:0+(?:\.0*)?|\.0+)"
    r"(?:(?:[eE][+−-]?\d+)|(?:\s*[x×·*]\s*10\s*(?:\^\s*[+−-]?\d{1,4}|[⁺⁻]?[⁰¹²³⁴⁵⁶⁷⁸⁹]{1,4})))?"
    rf"\s*(?P<unit>{_UNIT_TAIL})?$"
)


def _number(s):
    try:
        token = str(s).strip().replace("−", "-")
        if not re.fullmatch(_NUMERAL + r"(?:[eE][+-]?\d+)?", token):
            return None
        x = Decimal(token.replace(",", ""))
        if not x.is_finite() or abs(x.adjusted()) > 50000:
            return None
        return x
    except (InvalidOperation, ValueError, TypeError):
        return None


DEFAULT_TEXT_MARKERS = {s for s in SENTINEL_TOKENS if _number(s) is None}


def _is_zero_like_token(token: str) -> tuple[bool, str]:
    """Lexically inspect whether a token represents zero (plain, scientific, or unit-bearing) without float underflow."""
    norm_s, _ = _normalize_text_cell(str(token or ""))
    if not norm_s:
        return False, ""
    m = _ZERO_LITERAL_RE.fullmatch(norm_s)
    if not m:
        return False, ""
    return True, (m.group("unit") or "").strip()


def _is_long_numeric_id(token: str) -> bool:
    return bool(_LONG_INT_ID_RE.fullmatch(str(token or "").strip()))


def _is_leading_zero_id(token: str) -> bool:
    return bool(_LEADING_ZERO_ID_RE.fullmatch(str(token or "").strip()))


def parse_reversible_measurement(raw_val: str) -> dict[str, Any] | None:
    """Parse comparator + printed/ASCII scientific notation + unit into exact reversible Decimal parts."""
    s, norm_faults = _normalize_text_cell(str(raw_val or ""))
    if not s:
        return None
    literal = s.replace("−", "-")
    m = _COMP_MEASURE_RE.fullmatch(literal)
    if not m:
        return None
    comp = (m.group("comp") or "").strip()
    mantissa = m.group("body_num").replace(",", "")
    e_part = m.group("e_part")
    caret_exp = m.group("caret_exp")
    sup_exp = m.group("sup_exp")
    unit = (m.group("unit") or "").strip()
    if sup_exp is not None:
        exp_str = sup_exp.translate(_SUP_TRANS)
        dec_token = f"{mantissa}e{exp_str}"
        notation = "superscript"
    elif caret_exp is not None:
        dec_token = f"{mantissa}e{caret_exp}"
        notation = "caret"
    elif e_part is not None:
        dec_token = f"{mantissa}{e_part}"
        notation = "E"
    else:
        dec_token = mantissa
        notation = "plain"
    dec_val = _number(dec_token)
    if dec_val is None or abs(dec_val.adjusted()) > 50000:
        return None
    source_step = Decimal(1).scaleb(dec_val.as_tuple().exponent)
    return {
        "raw": raw_val,
        "normalized": s,
        "comparator": comp,
        "notation": notation,
        "decimal_token": dec_token,
        "decimal": dec_val,
        "unit": unit,
        "source_step": source_step,
        "faults": norm_faults,
    }


def _exact_inverse_verified(
    orig: Decimal, conv: Decimal, factor: Decimal, offset: Decimal = Decimal(0)
) -> bool:
    if factor <= 0:
        return False
    try:
        return (Fraction(conv) - Fraction(offset)) / Fraction(factor) == Fraction(orig)
    except Exception:
        return False


def _format_power10_preserving(orig: Decimal, factor: Decimal, offset: Decimal) -> str:
    if offset == 0 and factor > 0 and factor.normalize().as_tuple().digits == (1,):
        shifted = orig.scaleb(factor.normalize().as_tuple().exponent)
        return format(shifted, "f")
    return ""


def roundtrip_convert_measurement(
    raw_val: str,
    target_unit: str = "",
    unit_conversions: dict[str, Any] | None = None,
    unit_aliases: dict[str, Any] | None = None,
    paired_unit: str = "",
) -> dict[str, Any]:
    """Convert a numeric or comparator-bounded measurement with exact Decimal arithmetic and rational inverse check."""
    parsed = parse_reversible_measurement(raw_val)
    if parsed is None:
        return {"ok": False, "reason": "unparseable_measurement", "raw": raw_val}
    rule = {
        "target_unit": target_unit,
        "unit_conversions": unit_conversions or {},
        "unit_aliases": unit_aliases or {},
    }
    inline_u = parsed["unit"]
    paired_clean = _normalize_text_cell(paired_unit)[0] if paired_unit else ""
    if inline_u and paired_clean and _identified_unit(inline_u, rule) != _identified_unit(paired_clean, rule):
        return {
            "ok": False,
            "reason": "unit_conflict",
            "raw": raw_val,
            "inline_unit": inline_u,
            "paired_unit": paired_clean,
        }
    resolved_u = _identified_unit(inline_u or paired_clean, rule)
    unit_mapping: dict[str, tuple[Decimal, Decimal]] = {
        _norm_unit_key(uk): _conversion(uv) for uk, uv in (unit_conversions or {}).items()
    }
    if target_unit:
        unit_mapping.setdefault(_norm_unit_key(target_unit), (Decimal(1), Decimal(0)))
    if resolved_u and _norm_unit_key(resolved_u) not in unit_mapping:
        return {"ok": False, "reason": f"unmapped_unit:{resolved_u}", "raw": raw_val, "from_unit": resolved_u}
    factor, offset = unit_mapping.get(_norm_unit_key(resolved_u), (Decimal(1), Decimal(0)))
    orig = parsed["decimal"]
    with localcontext() as ctx:
        ctx.prec = max(
            60,
            len(orig.as_tuple().digits)
            + len(factor.as_tuple().digits)
            + len(offset.as_tuple().digits)
            + abs(orig.adjusted() + factor.adjusted() - offset.adjusted())
            + 8,
        )
        conv = orig * factor + offset
        target_step = parsed["source_step"] * factor
    fixed_render = _format_power10_preserving(orig, factor, offset)
    comp = parsed["comparator"]
    rendered_num = fixed_render or _format_number(conv)
    out_unit = target_unit or resolved_u
    reconstructed = f"{comp} {rendered_num}".strip() if comp else rendered_num
    reconstructed_with_unit = f"{reconstructed} {out_unit}".strip() if out_unit else reconstructed
    inv_ok = _exact_inverse_verified(orig, conv, factor, offset)
    return {
        "ok": True,
        "comparator": comp,
        "notation": parsed["notation"],
        "decimal_token": parsed["decimal_token"],
        "original_decimal": orig,
        "converted_decimal": conv,
        "from_unit": resolved_u,
        "to_unit": out_unit,
        "factor": str(factor),
        "offset": str(offset),
        "source_step": format(parsed["source_step"], "f"),
        "target_step": format(target_step, "f"),
        "fixed_render": fixed_render,
        "rendered_value": reconstructed,
        "rendered_with_unit": reconstructed_with_unit,
        "inverse_roundtrip_exact": inv_ok,
    }


def _classify_cell(raw_val, sentinels=None, explicit_zero_confirmed: bool = False):
    s, faults = _normalize_text_cell(raw_val)
    sl = s.casefold()

    def tagged(kind, n=None, unit="", norm=None):
        # Profiles use finite floats only. Cleaning always uses the exact decimal.
        is_long_id = n is not None and not unit and _is_long_numeric_id(s)
        fl = float(n) if (n is not None and not is_long_id) else None
        if fl is not None and (not math.isfinite(fl) or (fl == 0 and n != 0)):
            fl = None
        return dict(
            kind=kind,
            norm=s if norm is None else norm,
            num=fl,
            unit=unit,
            faults=list(faults),
            decimal=n,
            long_numeric_id=is_long_id,
        )

    if not s:
        return tagged("blank_missing")
    is_zero_tok, _zero_u = _is_zero_like_token(s)
    if sentinels is not None and (sl in sentinels or s in sentinels):
        if is_zero_tok:
            if explicit_zero_confirmed:
                return tagged("invalid_sentinel")
        else:
            return tagged("invalid_sentinel")
    if ND_LOD_RE.fullmatch(s):
        return tagged("not_detected" if _ND_EXACT_RE.fullmatch(sl) else "below_LOD")
    if sentinels is None and sl in SENTINEL_TOKENS:
        return tagged("invalid_sentinel")
    literal = s.replace("−", "-")
    # Convert only the exponent of an explicit mantissa × 10. Keep powers in units intact.
    power = _SUP_EXP_RE.fullmatch(literal)
    if power:
        exponent = power.group("sup_exp").translate(_SUP_TRANS)
        literal = f"{power.group('num')}×10^{exponent}{power.group('tail')}"
    compound = _COMPOUND_RE.fullmatch(literal)
    if compound:
        first, second = _number(compound["first"]), _number(compound["second"])
        spread = compound["op"] in ("±", "+/-")
        if first is None or second is None or second < (0 if spread else first):
            return tagged("text")
        return {
            **tagged("uncertainty" if spread else "interval", unit=(compound["unit"] or "").strip()),
            "components": (first, second),
        }
    m = _MEASURE.fullmatch(literal)
    if not m:
        return tagged("text")
    num = m["num"].replace(",", "")
    token = num + ("e" + m["exp"] if m["exp"] else "")
    val = _number(token)
    if val is None or abs(val.adjusted()) > 50000:
        return tagged("text")
    if m["exp"] and not re.match(rf"^{_NUMERAL}[eE]", s):
        faults.append("sci_notation_x10_normalized")
    if m["unit"]:
        return tagged("numeric_with_unit", val, m["unit"].strip())
    return tagged("true_zero" if val == 0 else "numeric", val, norm=token)


def _norm_key_token(s: str, strip_chars: str = "") -> str:
    s2, _ = _normalize_text_cell(str(s or ""))
    pat = r"[\s\-_" + re.escape(strip_chars) + r"]+" if strip_chars else r"[\s\-_]+"
    return re.sub(pat, "", s2.lower())


def _parse_csv_table(txt: str, ext: str) -> tuple[list[str], list[dict[str, str]], str]:
    delim = _sniff_delimiter(txt, ext)
    reader = csv.reader(io.StringIO(txt, newline=""), delimiter=delim, strict=True)
    first = next(reader, None)
    if not first:
        return [], [], delim
    headers = [_normalize_text_cell(h)[0] for h in first]
    if not all(headers) or len(set(headers)) != len(headers):
        raise ValueError("Empty or repeated normalized header")
    rows = []
    for row in reader:
        if not row:
            continue
        if len(row) != len(headers):
            raise ValueError(f"Line {reader.line_num} has {len(row)} fields. Expected {len(headers)}.")
        rows.append(dict(zip(headers, row)))
    return headers, rows, delim


def _profile_table(
    rel: str, headers: list[str], rows: list[dict[str, str]], delim: str, file_faults: list[str]
) -> dict[str, Any]:
    col_profiles: list[dict[str, Any]] = []
    for h in headers:
        cnt = collections.Counter()
        units_seen: collections.Counter[str] = collections.Counter()
        sentinels_seen: set[str] = set()
        nd_seen: set[str] = set()
        fault_cells = 0
        nums: list[float] = []
        long_id_cnt = 0
        leading_zero_cnt = 0
        for r in rows:
            raw_cell = r.get(h, "")
            norm_cell = _normalize_text_cell(raw_cell)[0]
            if _is_long_numeric_id(norm_cell):
                long_id_cnt += 1
            if _is_leading_zero_id(norm_cell):
                leading_zero_cnt += 1
            info = _classify_cell(raw_cell)
            cnt[info["kind"]] += 1
            if info["faults"]:
                fault_cells += 1
            if info["unit"]:
                units_seen[info["unit"]] += 1
            if info["kind"] == "invalid_sentinel":
                sentinels_seen.add(info["norm"])
            if info["kind"] in {"not_detected", "below_LOD"}:
                nd_seen.add(info["norm"])
            if info["num"] is not None:
                nums.append(info["num"])
        col_profiles.append(
            {
                "column": h,
                "counts": dict(cnt),
                "true_zero_count": cnt["true_zero"],
                "blank_missing_count": cnt["blank_missing"],
                "invalid_sentinel_count": cnt["invalid_sentinel"],
                "not_detected_count": cnt["not_detected"],
                "below_lod_count": cnt["below_LOD"],
                "numeric_with_unit_count": cnt["numeric_with_unit"],
                "text_normalization_fault_cells": fault_cells,
                "has_long_numeric_id": long_id_cnt > 0,
                "has_leading_zero_id": leading_zero_cnt > 0,
                "units_observed": dict(units_seen),
                "sentinels_observed": sorted(sentinels_seen),
                "nd_lod_observed": sorted(nd_seen),
                "numeric_min": min(nums) if nums else None,
                "numeric_max": max(nums) if nums else None,
            }
        )

    # Candidate primary key heuristic + exact/near duplicate detection
    key_cols = [
        h
        for h in headers
        if re.search(
            r"(?:^|_)(?:id|sample|record|study|subject|compound|row|key|code|编号|样品|条目)", h, re.I
        )
    ]

    pk_cols = key_cols

    exact_seen: dict[tuple[str, ...], list[int]] = collections.defaultdict(list)
    near_seen: dict[tuple[str, ...], list[int]] = collections.defaultdict(list)
    for idx, r in enumerate(rows, start=1):
        exact_k = tuple(r.get(c, "").strip() for c in pk_cols)
        near_k = tuple(_norm_key_token(r.get(c, "")) for c in pk_cols)
        if exact_k and all(exact_k):
            exact_seen[exact_k].append(idx)
        if near_k and all(near_k):
            near_seen[near_k].append(idx)
    dup_groups = []
    for nk, idxs in near_seen.items():
        if len(idxs) > 1:
            raw_keys = [" | ".join(rows[i - 1].get(c, "") for c in pk_cols) for i in idxs]
            exact_match = len(set(raw_keys)) == 1
            dup_groups.append(
                {
                    "key_columns": pk_cols,
                    "normalized_key": " | ".join(nk),
                    "row_indices": idxs,
                    "raw_keys": raw_keys,
                    "match_type": "exact_key_duplicate" if exact_match else "near_key_duplicate",
                }
            )

    return {
        "table_rel": rel,
        "delimiter": delim,
        "file_faults": file_faults,
        "row_count": len(rows),
        "column_count": len(headers),
        "headers": headers,
        "suggested_primary_key": pk_cols,
        "duplicate_groups": dup_groups,
        "column_profiles": col_profiles,
        "sample_rows": rows[:5],
    }


def cmd_init(args: argparse.Namespace) -> int:
    case_path = pathlib.Path(args.case)
    input_dir = pathlib.Path(args.input)
    work_dir = pathlib.Path(args.work)
    output_dir = pathlib.Path(args.output)
    work_dir.mkdir(parents=True, exist_ok=True)
    output_dir.mkdir(parents=True, exist_ok=True)

    case_obj = read_json_strict(case_path) if case_path.exists() else {}
    task_md_path = input_dir / "task.md"
    task_md = task_md_path.read_text(encoding="utf-8", errors="replace") if task_md_path.exists() else ""

    inventory: list[dict[str, Any]] = []
    tables: list[dict[str, Any]] = []
    aux_docs: list[dict[str, Any]] = []
    unreadable_files: list[dict[str, Any]] = []

    for p in sorted(input_dir.rglob("*")):
        if not p.is_file() or p.name.lower() in SKIP_META:
            continue
        rel = _safe_rel(p, input_dir)
        sha = sha256_file(p)
        ext = p.suffix.lower()
        raw = p.read_bytes()
        if ext in TEXT_EXTS:
            txt, file_faults, enc_used = _decode_bytes_with_faults(raw)
            readable = bool(txt) and ("binary_null_bytes" not in file_faults)
            issue = "" if readable else ("; ".join(file_faults) or "empty_or_binary")
        else:
            txt, file_faults, enc_used, readable, issue = (
                "",
                [f"non_text_ext:{ext}"],
                "binary",
                False,
                f"unsupported_binary:{ext}",
            )

        rec = {
            "source_rel": rel,
            "ext": ext,
            "bytes": len(raw),
            "sha256": sha,
            "encoding_detected": enc_used,
            "file_faults": file_faults,
            "readable": readable,
            "issue": issue,
        }
        inventory.append(rec)
        if not readable:
            unreadable_files.append(rec)
            continue

        if ext in TABULAR_EXTS:
            try:
                headers, rows, delim = _parse_csv_table(txt, ext)
            except (ValueError, csv.Error) as e:
                rec.update(readable=False, issue=str(e))
                unreadable_files.append(rec)
                continue
            if headers:
                tables.append(_profile_table(rel, headers, rows, delim, file_faults))
            else:
                unreadable_files.append({**rec, "issue": "empty_tabular_file"})
        else:
            aux_docs.append(
                {
                    "source_rel": rel,
                    "ext": ext,
                    "is_rule_or_dict": bool(
                        re.search(
                            r"dict|schema|rule|qc|unit|workorder|spec|meta|readme|protocol|clean|guide",
                            rel,
                            re.I,
                        )
                    ),
                    "text": txt,
                }
            )

    m_index = {
        "case_sha256": sha256_file(case_path) if case_path.is_file() else None,
        "engine_version": ENGINE_VERSION,
        "case_id": case_obj.get("case_id", "UNKNOWN_CASE"),
        "files_count": len(inventory),
        "tables_count": len(tables),
        "aux_docs_count": len(aux_docs),
        "unreadable_count": len(unreadable_files),
        "inventory": inventory,
        "tables": tables,
        "unreadable_files": unreadable_files,
    }
    write_json_lf(work_dir / "material-index.json", m_index)

    # 32 KB sweet-spot corpus-digest.md (exact case.json + full dictionary/rules/workorder + table profiles)
    digest = [
        f"# Scientific Data Cleaning Corpus Digest — `{m_index['case_id']}`",
        "",
        "## Exact `/input/case.json` Contract & Inputs",
        "```json",
        json.dumps(case_obj, ensure_ascii=False, indent=2)[:7500],
        "```",
        "",
        f"## File Inventory ({len(inventory)} files | {len(tables)} tables | {len(aux_docs)} docs | {len(unreadable_files)} unreadable)",
        "",
    ]
    if task_md.strip():
        digest.extend(["## `/input/task.md` Excerpt", task_md.strip()[:2500], ""])
    budget = 32000
    cur_len = sum(len(x) + 1 for x in digest)

    # Prioritize data dictionary, unit/QC rules, and cleaning workorders first!
    for doc in sorted(aux_docs, key=lambda d: (0 if d["is_rule_or_dict"] else 1, d["source_rel"])):
        rem = max(0, budget - cur_len - 8000)
        if rem > 300:
            sec = f"## Reference / Dictionary / Workorder: `{doc['source_rel']}`\n```\n{doc['text'][: min(6000, rem)]}\n```\n"
            digest.append(sec)
            cur_len += len(sec)

    for tbl in tables:
        lines = [
            f"## Table Profile: `{tbl['table_rel']}` (rows={tbl['row_count']}, cols={tbl['column_count']}, delim={tbl['delimiter']!r}, faults={tbl['file_faults']})",
            f"- Headers: `{tbl['headers']}`",
            f"- Suggested Primary Key: `{tbl['suggested_primary_key']}` | Detected Duplicate Groups: `{len(tbl['duplicate_groups'])}`",
        ]
        for dg in tbl["duplicate_groups"][:8]:
            lines.append(
                f"  - Dup `{dg['normalized_key']}` ({dg['match_type']}): rows `{dg['row_indices']}` raw=`{dg['raw_keys']}`"
            )
        for cp in tbl["column_profiles"]:
            lines.append(
                f"  - Col `{cp['column']}`: zero={cp['true_zero_count']}, blank={cp['blank_missing_count']}, "
                f"sentinel={cp['invalid_sentinel_count']} {cp['sentinels_observed']}, nd={cp['not_detected_count']}, "
                f"lod={cp['below_lod_count']} {cp['nd_lod_observed']}, num+unit={cp['numeric_with_unit_count']} {cp['units_observed']}, "
                f"norm_faults={cp['text_normalization_fault_cells']}, range=[{cp['numeric_min']}, {cp['numeric_max']}]"
            )
        lines.append("- Sample Rows (first 3):")
        for sr in tbl["sample_rows"][:3]:
            lines.append(f"  - `{json.dumps(sr, ensure_ascii=False)[:350]}`")
        blk = "\n".join(lines) + "\n"
        if cur_len + len(blk) <= budget:
            digest.append(blk)
            cur_len += len(blk)
        else:
            digest.append(blk[: max(400, budget - cur_len)])
            cur_len = budget
    write_text_lf(work_dir / "corpus-digest.md", "\n".join(digest))

    # Profile summary cheat sheet
    ps = [f"# Table Fault Profile Summary — `{m_index['case_id']}`", ""]
    for tbl in tables:
        ps.append(
            f"- `{tbl['table_rel']}`: {tbl['row_count']} rows × {tbl['column_count']} cols | file_faults={tbl['file_faults']} | dup_groups={len(tbl['duplicate_groups'])}"
        )
    write_text_lf(work_dir / "profile-summary.md", "\n".join(ps))

    # Starter declarative cleaning spec
    starter = {
        "case_id": m_index["case_id"],
        "status": "answered",
        "scope_boundary": "Published table transcriptions. Values, units, detection status and source identifiers are tracked separately.",
        "executive_summary": "",
        "table_rules": [
            {
                "table_rel": tbl["table_rel"],
                "output_name": f"{pathlib.Path(tbl['table_rel']).stem}_cleaned.csv",
                "normalize_encoding_and_text": True,
                "column_rename_map": {},
                "primary_key_columns": tbl["suggested_primary_key"],
                "dedup_policy": {
                    "enabled": bool(tbl["duplicate_groups"]) and len(tbl["suggested_primary_key"]) >= 2,
                    "normalize_key": False,
                    "match_case_variants_with_identical_data": True,
                    "rule_id": "DEDUP-01",
                    "rationale": "For composite keys, match case and outer whitespace only when all other cleaned values and flags agree. Check key definitions against the dictionary.",
                },
                "column_rules": [
                    {
                        "column": cp["column"],
                        "role": (
                            "identifier_or_text"
                            if (
                                cp["column"] in tbl["suggested_primary_key"]
                                or cp.get("has_long_numeric_id")
                                or cp.get("has_leading_zero_id")
                            )
                            else (
                                "date"
                                if "date" in cp["column"].lower() and cp["numeric_min"] is None
                                else (
                                    "numeric_metric"
                                    if (cp["numeric_min"] is not None or cp["numeric_with_unit_count"] > 0)
                                    else "identifier_or_text"
                                )
                            )
                        ),
                        "preserve_true_zero": True,
                        "missing_strategy": "tag_only_no_imputation",
                        "sentinel_values": [],
                        "review_sentinel_candidates": cp["sentinels_observed"],
                        "target_unit": "",
                        "unit_column": "",
                        "unit_conversions": {},
                        "significant_digits": None,
                        "physical_min": None,
                        "physical_max": None,
                        "outlier_action": "flag_only",
                        "rule_id": f"COL-{ci:02d}",
                        "rationale": "Apply data dictionary semantics without imputing missing/invalid entries.",
                    }
                    for ci, cp in enumerate(tbl["column_profiles"], start=1)
                ],
            }
            for tbl in tables
        ],
        "exceptions": [
            {
                "source_rel": u["source_rel"],
                "issue": u["issue"],
                "impact": "Review the file and its source encoding.",
            }
            for u in unreadable_files
        ],
        "uncertainties": [
            "Missing entries, invalid codes and detection limits are recorded in the corresponding status columns."
        ],
        "change_log": [
            "Profiled all input files, recorded immutable SHA-256 checksums, and initialized declarative cleaning rules."
        ],
        "contract_fields": {},
    }
    write_json_lf(work_dir / "clean-spec.starter.json", starter)

    ckpt_payload = adapt_result_to_contract(
        {
            "case_id": m_index["case_id"],
            "status": "partial",
            "executive_summary": f"Profiled {len(tables)} tabular file(s) and {len(aux_docs)} reference/dictionary doc(s) across {len(inventory)} input files. Awaiting declarative cleaning build.",
            "sources": [{"source_id": r["source_rel"], "sha256": r["sha256"]} for r in inventory],
            "uncertainties": [
                "Early init checkpoint only; declarative cleaning pipeline not yet executed."
            ],
            "artifacts": ["result.json"],
        },
        case_obj,
    )
    write_early_checkpoint(output_dir / "result.json", work_dir, ckpt_payload)
    print(
        f"INIT OK | case_id={m_index['case_id']} | files={len(inventory)} | tables={len(tables)} | aux_docs={len(aux_docs)} | unreadable={len(unreadable_files)}"
    )
    return 0


def _format_number(val, sig_digits=None):
    if not val:
        return "0"
    val = Decimal(str(val))
    if sig_digits is not None:
        with localcontext() as ctx:
            ctx.prec = int(sig_digits)
            val = +val
    if -7 <= val.adjusted() <= 12:
        result = format(val, "f")
        return result.rstrip("0").rstrip(".") if "." in result else result
    return format(val, "E").replace("E", "e")


def _norm_unit_key(u):
    return re.sub(r"\s+", "", str(u or "").replace("μ", "µ").replace("℃", "°C").strip())


def _conversion(v):
    factor = _number(v.get("factor", 1) if isinstance(v, dict) else v)
    offset = _number(v.get("offset", 0) if isinstance(v, dict) else 0)
    if (
        factor is None
        or factor <= 0
        or offset is None
        or (isinstance(v, dict) and set(v) - {"factor", "offset"})
    ):
        raise ValueError("Supply a positive finite unit factor and a finite offset")
    return factor, offset


def _identified_unit(text, rule):
    """Apply only unambiguous column aliases. SI prefix case remains significant."""
    key = _norm_unit_key(text)
    aliases = rule.get("unit_aliases") or {}
    if not key or not isinstance(aliases, dict):
        return key
    targets = {_norm_unit_key(v) for k, v in aliases.items()
               if isinstance(v, str) and _norm_unit_key(k) == key}
    if len(targets) != 1 or "" in targets:
        return key
    target = next(iter(targets))
    known = {_norm_unit_key(k): _conversion(v)
             for k, v in (rule.get("unit_conversions") or {}).items()}
    known.setdefault(_norm_unit_key(rule.get("target_unit")), (Decimal(1), Decimal(0)))
    if target not in known or (key in known and known[key] != known[target]):
        return key
    return target


def _same_scale_label(label, rule):
    """A missing result can take an equivalent label, never an assumed value or scale."""
    key = _identified_unit(label, rule)
    if not key:
        return False
    if key == _norm_unit_key(rule.get("target_unit")):
        return True
    return any(_norm_unit_key(k) == key and _conversion(v) == (Decimal(1), Decimal(0))
               for k, v in (rule.get("unit_conversions") or {}).items())


def _find_unit_conversion_conflicts(unit_conv):
    seen = {}
    conflicts = []
    for unit, rule in unit_conv.items():
        k = _norm_unit_key(unit)
        val = _conversion(rule)
        if k in seen and seen[k] != val:
            conflicts.append(unit)
        seen[k] = val
    return conflicts


def _check_rule(trule, headers):
    if not headers:
        raise ValueError("No readable header")
    rename = trule.get("column_rename_map") or {}
    renamed = [rename.get(h, h) for h in headers]
    pk = trule.get("primary_key_columns") or []
    dedup = trule.get("dedup_policy") or {}
    if set(rename) - set(headers) or any(not isinstance(h, str) or not h.strip() for h in renamed):
        raise ValueError("Check the original and renamed column names")
    if len(set(renamed)) != len(headers):
        raise ValueError("Duplicate destination column")
    if set(pk) - set(headers) or len(set(pk)) != len(pk) or (dedup.get("enabled") and not pk):
        raise ValueError("Specify complete primary_key_columns using source names")
    if any(type(dedup[key]) != bool for key in ("enabled", "normalize_key") if key in dedup):
        raise ValueError("Use true or false for deduplication options")
    dedup_policy_mode = str(dedup.get("mode") or dedup.get("keep") or "most_complete").lower()
    if dedup_policy_mode not in ("first", "last", "most_complete", "authority", "consistent_superset", "hold"):
        raise ValueError("Unknown deduplication policy")
    seen = set()
    bound = {}
    units = {}
    for cr in trule.get("column_rules", []):
        c = cr["column"]
        if c not in headers and c not in renamed:
            raise ValueError(f"Unknown column {c!r}")
        src = c if c in headers else headers[renamed.index(c)]
        if src in seen:
            raise ValueError(f"Repeated rule for {c}")
        seen.add(src)
        bound[src] = dict(cr, column=src)
        uc = cr.get("unit_column")
        if uc and (uc not in headers or uc == src):
            raise ValueError(f"{c}: unknown or self-referential unit_column")
        if uc and not cr.get("preserve_raw_unit_column"):
            if uc in units and units[uc] != cr.get("target_unit"):
                raise ValueError(f"Different targets for shared unit field {uc}")
            units[uc] = cr.get("target_unit")
        conv = cr.get("unit_conversions") or {}
        if _find_unit_conversion_conflicts(conv):
            raise ValueError(f"{c}: conflicting unit aliases")
        target = _norm_unit_key(cr.get("target_unit"))
        if conv and not target:
            raise ValueError(f"{c}: give target_unit")
        if any(
            not _norm_unit_key(k)
            or (_norm_unit_key(k) == target and _conversion(v) != (Decimal(1), Decimal(0)))
            for k, v in conv.items()
        ):
            raise ValueError(f"{c}: the target unit must map to itself")
        if cr.get("role") not in (
            None,
            "",
            "text",
            "identifier",
            "identifier_or_text",
            "unit",
            "primary_key",
            "date",
            "numeric_metric",
            "numeric",
            "measurement",
            "metric",
            "id",
            "categorical",
        ):
            raise ValueError(f"{c}: unknown column role {cr.get('role')}")
        if cr.get("unit_column") and not target:
            raise ValueError(f"{c}: set target_unit when converting a unit column")
        if cr.get("significant_digits") is not None and (
            type(cr["significant_digits"]) != int or not 1 <= cr["significant_digits"] <= 100
        ):
            raise ValueError(f"{c}: check significant_digits")
        low, high = cr.get("physical_min"), cr.get("physical_max")
        if any(x is not None and _number(x) is None for x in (low, high)) or (
            low is not None and high is not None and _number(low) > _number(high)
        ):
            raise ValueError(f"{c}: check physical bounds")
        if "sentinel_values" in cr and not isinstance(cr["sentinel_values"], list):
            raise ValueError(f"{c}: sentinel_values must be an array")
        if "missing_codes" in cr and not isinstance(cr["missing_codes"], list):
            raise ValueError(f"{c}: missing_codes must be an array")
        if "review_sentinel_candidates" in cr and not isinstance(cr["review_sentinel_candidates"], list):
            raise ValueError(f"{c}: candidate markers must be an array")
        for field in (
            "preserve_raw_unit_column",
            "assume_target_if_unit_missing",
            "documented_zero_code",
            "confirm_zero_sentinel",
            "preserve_trailing_zeros",
            "preserve_censored_bound",
        ):
            if field in cr and type(cr[field]) is not bool:
                raise ValueError(f"{c}: {field} must be true or false")
    # Resolve each rule once. For a swap or a rename chain, the input header takes precedence.
    return bound


def _normalize_iso_date(val: str) -> tuple[str, str]:
    """Normalize strictly unambiguous dates to ISO YYYY-MM-DD; flag ambiguous slash dates without guessing."""
    s = val.strip()
    if not s:
        return "", ""
    chinese = re.fullmatch(r"(\d{4})年\s*(\d{1,2})月\s*(\d{1,2})日", s)
    if chinese:
        try:
            return datetime.date(*map(int, chinese.groups())).isoformat(), "date_normalized_iso"
        except ValueError:
            return s, "invalid_calendar_date"
    m_ymd = re.fullmatch(r"(\d{4})[./-](\d{1,2})[./-](\d{1,2})", s)
    if m_ymd:
        y, mo, d = int(m_ymd.group(1)), int(m_ymd.group(2)), int(m_ymd.group(3))
        try:
            iso = datetime.date(y, mo, d).isoformat()
            return iso, ("date_normalized_iso" if iso != s else "")
        except ValueError:
            return s, "invalid_calendar_date"
    m_dmy_txt = re.fullmatch(r"(\d{1,2})[\s/-]+([A-Za-z]{3,9})[\s,/-]+(\d{4})", s)
    if m_dmy_txt and m_dmy_txt.group(2).lower() in MONTH_NAMES:
        d, mo, y = (
            int(m_dmy_txt.group(1)),
            MONTH_ABBR[m_dmy_txt.group(2)[:3].lower()],
            int(m_dmy_txt.group(3)),
        )
        try:
            return datetime.date(y, mo, d).isoformat(), "date_normalized_iso"
        except ValueError:
            return s, "invalid_calendar_date"
    m_mdy_txt = re.fullmatch(r"([A-Za-z]{3,9})\s+(\d{1,2}),?\s+(\d{4})", s)
    if m_mdy_txt and m_mdy_txt.group(1).lower() in MONTH_NAMES:
        mo, d, y = (
            MONTH_ABBR[m_mdy_txt.group(1)[:3].lower()],
            int(m_mdy_txt.group(2)),
            int(m_mdy_txt.group(3)),
        )
        try:
            return datetime.date(y, mo, d).isoformat(), "date_normalized_iso"
        except ValueError:
            return s, "invalid_calendar_date"
    m_amb = re.fullmatch(r"(\d{1,2})[/-](\d{1,2})[/-](\d{4})", s)
    if m_amb:
        a, b, y = int(m_amb.group(1)), int(m_amb.group(2)), int(m_amb.group(3))
        if a > 12 and b <= 12:
            try:
                return datetime.date(y, b, a).isoformat(), "date_normalized_iso"
            except ValueError:
                return s, "invalid_calendar_date"
        if b > 12 and a <= 12:
            try:
                return datetime.date(y, a, b).isoformat(), "date_normalized_iso"
            except ValueError:
                return s, "invalid_calendar_date"
        if (a > 12 and b > 12) or min(a, b, y) == 0:
            return s, "invalid_calendar_date"
        if a == b:
            return datetime.date(y, a, b).isoformat(), "date_normalized_iso"
        return s, "ambiguous_date"
    return s, "unrecognized_date"


def _execute_table_cleaning(
    input_dir: pathlib.Path,
    output_cleaned_dir: pathlib.Path,
    trule: dict[str, Any],
    audit_rows: list[dict[str, Any]],
) -> dict[str, Any]:
    rel = str(trule["table_rel"])
    src_path = input_dir / rel
    raw_bytes = src_path.read_bytes()
    txt, file_faults, enc_used = _decode_bytes_with_faults(raw_bytes)
    headers, rows, delim = _parse_csv_table(txt, src_path.suffix.lower())
    col_rule_map = _check_rule(trule, headers)
    rename_map = {str(k): str(v) for k, v in (trule.get("column_rename_map") or {}).items()}
    norm_text = bool(trule.get("normalize_encoding_and_text", True))

    if file_faults:
        audit_rows.append(
            {
                "table": rel,
                "row_index": 0,
                "row_key": "__FILE__",
                "column": "__ENCODING__",
                "raw_value": enc_used,
                "cleaned_value": "utf-8-lf-no-bom",
                "fault_type": ";".join(file_faults),
                "rule_id": "ENC-01",
                "action": "encoding_normalized",
                "rationale": "Normalized file encoding/BOM/line-endings into clean UTF-8 LF copy without modifying /input/.",
            }
        )

    # Determine companion tag columns only for columns that actually trigger status tags or QC flags
    out_headers: list[str] = []
    for h in headers:
        out_headers.append(rename_map.get(h, h))

    pk_cols_raw = list(trule.get("primary_key_columns") or [])
    cleaned_candidates: list[dict[str, Any]] = []
    status_cols_needed: set[str] = set()
    qc_cols_needed: set[str] = set()
    bound_cols_needed: set[str] = set()
    table_warnings: list[str] = []
    conversion_audit: list[dict[str, Any]] = []
    zero_warned_cols: set[str] = set()

    for r_idx, row in enumerate(rows, start=1):
        row_key_str = (
            " | ".join(_normalize_text_cell(row.get(c, ""))[0] for c in pk_cols_raw) or f"row_{r_idx}"
        )
        clean_row: dict[str, str] = {}
        paired_unit_updates: dict[str, str] = {}
        non_empty_score = 0

        for h in headers:
            dst_h = rename_map.get(h, h)
            raw_val = row.get(h, "")
            cr = col_rule_map.get(h) or {}
            rule_id = str(cr.get("rule_id") or f"RULE-{dst_h}")
            raw_declared_codes = list(cr.get("sentinel_values") or []) + list(cr.get("missing_codes") or [])
            zero_confirmed = bool(cr.get("documented_zero_code") is True or cr.get("confirm_zero_sentinel") is True)
            extra_sentinels: set[str] = set()
            zero_codes_declared: list[str] = []
            for x in raw_declared_codes:
                sx = _normalize_text_cell(str(x))[0]
                if not sx:
                    continue
                is_z, _zu = _is_zero_like_token(sx)
                if is_z:
                    zero_codes_declared.append(sx)
                    if zero_confirmed:
                        extra_sentinels.add(sx)
                        extra_sentinels.add(sx.casefold())
                else:
                    extra_sentinels.add(sx)
                    extra_sentinels.add(sx.casefold())
            if zero_codes_declared and not zero_confirmed and dst_h not in zero_warned_cols:
                zero_warned_cols.add(dst_h)
                table_warnings.append(
                    f"[zero_sentinel_guard] {rel}.{dst_h} listed zero token(s) {sorted(set(zero_codes_declared))} "
                    f"in sentinel_values/missing_codes without documented_zero_code=true; zero measurements preserved as valid."
                )
            unit_conv = cr.get("unit_conversions") or {}
            target_unit = str(cr.get("target_unit") or "").strip()
            sig_digits = cr.get("significant_digits")
            preserve_trailing = bool(cr.get("preserve_trailing_zeros", False))
            preserve_bound = bool(cr.get("preserve_censored_bound", False))
            pmin = cr.get("physical_min")
            pmax = cr.get("physical_max")
            role = str(cr.get("role") or "")
            role = {
                "id": "identifier",
                "categorical": "text",
                "numeric": "numeric_metric",
                "metric": "numeric_metric",
                "measurement": "numeric_metric",
            }.get(role, role)
            if not role and (
                unit_conv or cr.get("unit_column") or target_unit or sig_digits or pmin is not None or pmax is not None
            ):
                role = "numeric_metric"

            id_field = role in {"identifier_or_text", "primary_key", "identifier", "text", "unit"} or (
                h in pk_cols_raw and role != "numeric_metric"
            )
            text, faults = _normalize_text_cell(raw_val) if norm_text else (raw_val, [])
            numeric = role == "numeric_metric"
            has_declared_sentinels = ("sentinel_values" in cr) or ("missing_codes" in cr)
            markers = extra_sentinels if has_declared_sentinels or id_field else DEFAULT_TEXT_MARKERS
            if (
                numeric
                and cr.get("review_sentinel_candidates")
                and (pmin is not None or pmax is not None)
            ):
                # Apply only candidate codes outside the supplied physical range.
                markers = set(markers)
                for candidate in cr["review_sentinel_candidates"]:
                    possible = _number(candidate)
                    if possible is not None and possible != 0 and (
                        (pmin is not None and possible < _number(pmin))
                        or (pmax is not None and possible > _number(pmax))
                    ):
                        markers.add(str(candidate).casefold())
            info = _classify_cell(text, markers, explicit_zero_confirmed=zero_confirmed)
            kind = info["kind"]
            if (
                id_field
                or role == "date"
                or not role
                or (not numeric and (_is_long_numeric_id(text) or _is_leading_zero_id(text)))
            ):
                is_z_txt, _ = _is_zero_like_token(text)
                kind = (
                    "blank_missing"
                    if text == ""
                    else (
                        "invalid_sentinel"
                        if (text.casefold() in extra_sentinels or text in extra_sentinels)
                        and (not is_z_txt or zero_confirmed)
                        else "text"
                    )
                )
            # Numeric-equality sentinel match applies ONLY to non-zero sentinels;
            # zero sentinels require documented_zero_code=true AND exact token match (protects 0 mW / 0.00 mg/L).
            if numeric and info.get("decimal") is not None and info["decimal"] != 0:
                coded = any(
                    _number(k) == info["decimal"]
                    for k in markers
                    if _number(k) is not None and _number(k) != 0
                )
                if coded:
                    kind = "invalid_sentinel"

            def audit(action, fault, after, why, before=raw_val, column=dst_h):
                audit_rows.append(
                    dict(
                        table=rel,
                        row_index=r_idx,
                        row_key=row_key_str,
                        column=column,
                        raw_value=before,
                        cleaned_value=after,
                        fault_type=fault,
                        rule_id=rule_id,
                        action=action,
                        rationale=why,
                    )
                )

            def qc(flag, fault, action, reason):
                key = dst_h + "_qc_flag"
                if key in out_headers:
                    raise ValueError(f"Companion column already present: {key}")
                clean_row[key] = " | ".join(filter(None, (clean_row.get(key), flag)))
                qc_cols_needed.add(key)
                audit(action, fault, clean_row[dst_h], reason)

            if faults:
                audit(
                    "text_normalized",
                    ";".join(faults),
                    text,
                    "Normalized display characters and spacing.",
                )
            clean_row[dst_h] = text
            unit_col = str(cr.get("unit_column") or "").strip()
            paired = _normalize_text_cell(row[unit_col])[0] if unit_col else ""
            rev_parsed = parse_reversible_measurement(text) if numeric else None
            if (
                numeric
                and rev_parsed
                and rev_parsed["comparator"]
                and kind in {"below_LOD", "text"}
            ):
                comp = rev_parsed["comparator"]
                tag = "below_LOD" if comp in {"<", "<=", "≤"} else "above_ULOQ"
                key = dst_h + "_status"
                if key in out_headers:
                    raise ValueError(f"Companion column already present: {key}")
                clean_row[dst_h] = ""
                clean_row[key] = tag
                status_cols_needed.add(key)
                rt = roundtrip_convert_measurement(
                    text,
                    target_unit=target_unit,
                    unit_conversions=unit_conv,
                    unit_aliases=cr.get("unit_aliases") or {},
                    paired_unit=paired,
                )
                if rt.get("ok"):
                    conversion_audit.append(
                        {
                            "row_index": r_idx,
                            "row_key": row_key_str,
                            "column": dst_h,
                            "state": tag,
                            "raw_value": raw_val,
                            "comparator": rt["comparator"],
                            "notation": rt["notation"],
                            "decimal_token": rt["decimal_token"],
                            "from_unit": rt["from_unit"],
                            "to_unit": rt["to_unit"],
                            "factor": rt["factor"],
                            "offset": rt["offset"],
                            "converted_value": rt["rendered_value"],
                            "rendered_with_unit": rt["rendered_with_unit"],
                            "inverse_roundtrip_exact": rt["inverse_roundtrip_exact"],
                        }
                    )
                    if preserve_bound:
                        bcol = dst_h + "_bound"
                        if bcol in out_headers:
                            raise ValueError(f"Companion column already present: {bcol}")
                        clean_row[bcol] = rt["rendered_with_unit"] if rt["to_unit"] else rt["rendered_value"]
                        bound_cols_needed.add(bcol)
                audit("tagged_missing_no_imputation", tag, "", f"Stored {tag} ({comp}) in {key} with reversible Decimal audit.")
                if unit_col and target_unit and not cr.get("preserve_raw_unit_column"):
                    if paired != target_unit and _same_scale_label(paired, cr):
                        paired_unit_updates[rename_map.get(unit_col, unit_col)] = (
                            target_unit, rule_id, unit_col
                        )
                continue
            if kind in {"blank_missing", "invalid_sentinel", "not_detected", "below_LOD"}:
                tag = "missing_entry" if kind == "blank_missing" else kind
                key = dst_h + "_status"
                if key in out_headers:
                    raise ValueError(f"Companion column already present: {key}")
                clean_row[dst_h] = ""
                clean_row[key] = tag
                status_cols_needed.add(key)
                audit("tagged_missing_no_imputation", tag, "", f"Stored {tag} in {key}.")
                if numeric and unit_col and target_unit and not cr.get("preserve_raw_unit_column"):
                    if paired != target_unit and _same_scale_label(paired, cr):
                        paired_unit_updates[rename_map.get(unit_col, unit_col)] = (
                            target_unit, rule_id, unit_col
                        )
                continue
            if (
                numeric
                and not has_declared_sentinels
                and text in SENTINEL_TOKENS
                and _number(text) is not None
            ):
                qc(
                    "CHECK_SENTINEL",
                    "possible_sentinel",
                    "retained_possible_sentinel",
                    "Confirm numeric codes against the column dictionary.",
                )
            if role == "date":
                d_out, d_fault = _normalize_iso_date(text)
                clean_row[dst_h] = d_out
                if d_fault == "date_normalized_iso":
                    audit(
                        "iso_date_normalized",
                        "date_format_normalized",
                        d_out,
                        "Unambiguous calendar date.",
                    )
                elif d_fault:
                    qc(
                        d_fault.upper(),
                        d_fault,
                        "flagged_date_preserved",
                        "Confirm the original date format.",
                    )
                non_empty_score += 1
                continue
            if kind == "text":
                if numeric:
                    qc(
                        "NON_NUMERIC_IN_METRIC",
                        "non_numeric_string",
                        "flagged_non_numeric_preserved",
                        "Check the transcription against the source.",
                    )
                else:
                    non_empty_score += 1
                continue
            components = info.get("components")
            if components:
                # Never collapse ranges to midpoints or interpret a ± uncertainty as an endpoint.
                if not numeric or not target_unit or not (info["unit"] or unit_col):
                    clean_row[dst_h] = text
                    non_empty_score += 1
                    if numeric:
                        qc(kind.upper(), kind, "compound_preserved", "Retained both components without assuming a unit.")
                    continue
                val = components[0]
            else:
                val = info["decimal"]
            inline = info["unit"]
            if inline and paired and _identified_unit(inline, cr) != _identified_unit(paired, cr):
                qc(
                    f"UNIT_CONFLICT:{inline}|{paired}",
                    "unit_conflict",
                    "flagged_unmapped_unit_preserved",
                    "Cell suffix and unit column differ. Both values were retained.",
                )
                continue
            u = _identified_unit(inline or paired, cr)
            mapping = {_norm_unit_key(k): _conversion(v) for k, v in unit_conv.items()}
            if target_unit:
                mapping.setdefault(_norm_unit_key(target_unit), (Decimal(1), Decimal(0)))
            if unit_col and target_unit and not u and not cr.get("assume_target_if_unit_missing"):
                qc(
                    "MISSING_UNIT",
                    "missing_unit",
                    "flagged_unmapped_unit_preserved",
                    "Confirm the measurement unit.",
                )
                continue
            if val == 0 and not inline and not components and not preserve_trailing:
                clean_row[dst_h] = "0"
            if u and _norm_unit_key(u) not in mapping:
                qc(
                    f"UNMAPPED_UNIT:{u}",
                    f"unmapped_unit:{u}",
                    "flagged_unmapped_unit_preserved",
                    f"Source unit {u} is outside the conversion table.",
                )
                continue
            factor, offset = mapping.get(_norm_unit_key(u), (Decimal(1), Decimal(0)))
            with localcontext() as ctx:
                ctx.prec = max(
                    60,
                    len(val.as_tuple().digits)
                    + len(factor.as_tuple().digits)
                    + len(offset.as_tuple().digits)
                    + abs(val.adjusted() + factor.adjusted() - offset.adjusted())
                    + 8,
                )
                converted = val * factor + offset
                if components:
                    other = components[1]
                    ctx.prec = max(
                        ctx.prec,
                        len(other.as_tuple().digits)
                        + len(factor.as_tuple().digits)
                        + len(offset.as_tuple().digits)
                        + abs(other.adjusted() + factor.adjusted() - offset.adjusted())
                        + 8,
                    )
                    # Offsets apply to interval endpoints, NEVER to the spread of a ± uncertainty.
                    converted_other = other * factor + (offset if kind == "interval" else Decimal(0))
            fixed_p10 = _format_power10_preserving(val, factor, offset) if (preserve_trailing and not components) else ""
            if components:
                joiner = " ± " if kind == "uncertainty" else " – "
                fmt = joiner.join(_format_number(v, sig_digits) for v in (converted, converted_other))
            elif info.get("long_numeric_id") and factor == 1 and offset == 0 and not sig_digits:
                fmt = text
            elif fixed_p10 and not sig_digits:
                fmt = fixed_p10
            elif (
                u
                or sig_digits
                or (val == 0 and not preserve_trailing)
                or "sci_notation_x10_normalized" in info["faults"]
                or "," in text
                or "−" in text
            ):
                fmt = _format_number(converted, sig_digits)
            else:
                fmt = text
            inv_ok = _exact_inverse_verified(val, converted, factor, offset)
            if (
                not components
                and (
                    u
                    or "sci_notation_x10_normalized" in info["faults"]
                    or (rev_parsed and rev_parsed["notation"] in {"E", "caret", "superscript"})
                )
            ):
                conversion_audit.append(
                    {
                        "row_index": r_idx,
                        "row_key": row_key_str,
                        "column": dst_h,
                        "state": "ok",
                        "raw_value": raw_val,
                        "comparator": "",
                        "notation": rev_parsed["notation"] if rev_parsed else "plain",
                        "decimal_token": rev_parsed["decimal_token"] if rev_parsed else str(val),
                        "from_unit": u,
                        "to_unit": target_unit or u,
                        "factor": str(factor),
                        "offset": str(offset),
                        "converted_value": fmt,
                        "rendered_with_unit": f"{fmt} {target_unit or u}".strip(),
                        "inverse_roundtrip_exact": inv_ok,
                    }
                )
            clean_row[dst_h] = fmt
            non_empty_score += 1
            if u and (
                inline or _norm_unit_key(u) != _norm_unit_key(target_unit) or factor != 1 or offset
            ):
                prefix = "mixed_unit" if inline else "paired_unit"
                audit(
                    f"unit_converted_x{factor}",
                    f"{prefix}:{u}->{target_unit}",
                    fmt,
                    f"{u} → {target_unit}. Multiply by {factor}, then add {offset} (inverse_exact={inv_ok}).",
                )
            elif fmt != text:
                audit(
                    "numeric_normalized",
                    "number_format",
                    fmt,
                    "Apply the declared precision or standard notation.",
                )
            if unit_col and u and target_unit and not cr.get("preserve_raw_unit_column"):
                ud = rename_map.get(unit_col, unit_col)
                if paired != target_unit:
                    paired_unit_updates[ud] = (target_unit, rule_id, unit_col)
            if components:
                qc(kind.upper(), kind, "compound_retained", "Both values retained. Only interval endpoints receive affine offsets.")
            bound_high = converted_other if (components and kind == "interval") else converted
            if (pmin is not None and converted < _number(pmin)) or (
                pmax is not None and bound_high > _number(pmax)
            ):
                qc(
                    f"OUT_OF_BOUNDS[{pmin},{pmax}]",
                    "physical_bound_outlier",
                    "flagged_outlier_retained",
                    f"Compare the unrounded value with [{pmin}, {pmax}].",
                )
        for ud, (target, origin_id, src_col) in paired_unit_updates.items():
            for rule in col_rule_map.values():
                if rule.get("unit_column") != src_col:
                    continue
                colleague = rename_map.get(rule["column"], rule["column"])
                flagged = clean_row.get(colleague + "_qc_flag", "")
                if any(
                    k in flagged
                    for k in ("UNIT_CONFLICT", "UNMAPPED_UNIT", "MISSING_UNIT", "NON_NUMERIC")
                ):
                    raise ValueError(
                        f"Row {r_idx}: shared unit {src_col} would mislabel {colleague}. Give it a separate unit column."
                    )
            clean_row[ud] = target
            clean_row.pop(ud + "_status", None)
            audit_rows.append(
                dict(
                    table=rel,
                    row_index=r_idx,
                    row_key=row_key_str,
                    column=ud,
                    raw_value=row[src_col],
                    cleaned_value=target,
                    fault_type="paired_unit_label",
                    rule_id=origin_id,
                    action="unit_label_updated",
                    rationale="Standardized a same-scale label or recorded an explicit measurement conversion.",
                )
            )

        dedup_cfg_row = trule.get("dedup_policy") or {}
        extra_strip = str(dedup_cfg_row.get("strip_chars") or "")
        cleaned_candidates.append(
            {
                "orig_row_index": r_idx,
                "row_key_str": row_key_str,
                "raw_row": dict(row),
                "norm_pk": tuple(_norm_key_token(row.get(c, ""), extra_strip) for c in pk_cols_raw),
                "exact_pk": tuple(_normalize_text_cell(row.get(c, ""))[0] for c in pk_cols_raw),
                "non_empty_score": non_empty_score,
                "data": clean_row,
            }
        )

    # Order-independent deterministic duplicate-key resolution with per-field diffs, conflict ledger & record-map
    dedup_cfg = trule.get("dedup_policy") or {}
    dedup_enabled = bool(dedup_cfg.get("enabled", False)) and bool(pk_cols_raw)
    keep_mode = str(dedup_cfg.get("mode") or dedup_cfg.get("keep") or "most_complete").lower()
    use_norm_key = bool(dedup_cfg.get("normalize_key", False))
    dedup_rule_id = str(dedup_cfg.get("rule_id") or "DEDUP-01")
    extra_strip_global = str(dedup_cfg.get("strip_chars") or "")
    key_rules = dedup_cfg.get("key_rules") if isinstance(dedup_cfg.get("key_rules"), dict) else {}
    key_aliases_cfg = dedup_cfg.get("key_aliases") if isinstance(dedup_cfg.get("key_aliases"), dict) else {}
    auth_col = str(dedup_cfg.get("authority_column") or dedup_cfg.get("field") or "").strip()
    auth_order = [
        _normalize_text_cell(str(v))[0]
        for v in (dedup_cfg.get("authority_order") or dedup_cfg.get("order") or [])
        if str(v).strip()
    ]
    has_key_mapping = bool(key_rules or key_aliases_cfg)

    def _resolve_pk_token(col_name: str, raw_cell: str) -> str:
        tok = _normalize_text_cell(raw_cell)[0]
        col_alias = (
            key_aliases_cfg.get(col_name)
            if isinstance(key_aliases_cfg.get(col_name), dict)
            else (
                key_aliases_cfg
                if len(pk_cols_raw) == 1 and all(isinstance(v, str) for v in key_aliases_cfg.values())
                else {}
            )
        )
        kr = key_rules.get(col_name) if isinstance(key_rules.get(col_name), dict) else {}
        kr_aliases = kr.get("aliases") if isinstance(kr.get("aliases"), dict) else {}
        merged_aliases = {**col_alias, **kr_aliases}
        if tok in merged_aliases:
            tok = _normalize_text_cell(str(merged_aliases[tok]))[0]
        elif merged_aliases:
            ci_map = {k.casefold(): v for k, v in merged_aliases.items()}
            if tok.casefold() in ci_map:
                tok = _normalize_text_cell(str(ci_map[tok.casefold()]))[0]
        for sep in (kr.get("remove") or []):
            tok = tok.replace(str(sep), "")
        if use_norm_key and not _is_long_numeric_id(tok):
            return _norm_key_token(tok, extra_strip_global)
        return tok

    pk_dst_set = {rename_map.get(c, c) for c in pk_cols_raw}
    non_pk_out_cols = [h for h in out_headers if h not in pk_dst_set]

    def _clean_obs_sig(item: dict[str, Any]) -> tuple[tuple[str, str, str, str], ...]:
        d = item["data"]
        return tuple(
            (c, d.get(c, ""), d.get(f"{c}_status", ""), d.get(f"{c}_qc_flag", ""))
            for c in non_pk_out_cols
        )

    def _canonical_content_sort_key(item: dict[str, Any]) -> tuple[Any, ...]:
        """Strictly order-independent tie-breaker based ONLY on record content (never row index)."""
        d = item["data"]
        pk_vals = tuple(d.get(rename_map.get(c, c), "") for c in pk_cols_raw)
        is_alias_source = any(
            _normalize_text_cell(item["raw_row"].get(c, ""))[0]
            in (
                key_aliases_cfg.get(c)
                if isinstance(key_aliases_cfg.get(c), dict)
                else (key_aliases_cfg if len(pk_cols_raw) == 1 else {})
            )
            for c in pk_cols_raw
        )
        clean_tuple = tuple((c, d.get(c, ""), d.get(f"{c}_status", "")) for c in out_headers)
        raw_tuple = tuple((h, _normalize_text_cell(item["raw_row"].get(h, ""))[0]) for h in headers)
        return (-item["non_empty_score"], 1 if is_alias_source else 0, pk_vals, clean_tuple, raw_tuple)

    def _field_diffs_between(
        loser: dict[str, Any], winner: dict[str, Any], mode_lbl: str, reason: str
    ) -> list[dict[str, Any]]:
        diffs: list[dict[str, Any]] = []
        for h in headers:
            dst_h = rename_map.get(h, h)
            raw_l = loser["raw_row"].get(h, "")
            raw_w = winner["raw_row"].get(h, "")
            cln_l = loser["data"].get(dst_h, "")
            cln_w = winner["data"].get(dst_h, "")
            st_l = loser["data"].get(f"{dst_h}_status", "")
            st_w = winner["data"].get(f"{dst_h}_status", "")
            if raw_l == raw_w and cln_l == cln_w and st_l == st_w:
                continue
            diffs.append(
                {
                    "source_row": loser["orig_row_index"],
                    "representative_row": winner["orig_row_index"],
                    "column": dst_h,
                    "raw_source": raw_l,
                    "raw_representative": raw_w,
                    "cleaned_source": cln_l if cln_l != "" else (f"NA ({st_l})" if st_l else ""),
                    "cleaned_representative": cln_w if cln_w != "" else (f"NA ({st_w})" if st_w else ""),
                    "rule": mode_lbl,
                    "reason": reason,
                }
            )
        return diffs

    final_rows: list[dict[str, str]] = []
    dedup_removed = 0
    retained = {}
    linked = {}
    conflicts = 0
    dup_groups_total = 0
    dup_equivalent = 0
    dup_resolved = 0
    unresolved_conflict_groups: list[dict[str, Any]] = []
    field_diffs_all: list[dict[str, Any]] = []
    representative_records: list[dict[str, Any]] = []

    if dedup_enabled:
        groups: dict[tuple[Any, ...], list[dict[str, Any]]] = collections.OrderedDict()
        for item in cleaned_candidates:
            if has_key_mapping:
                k: tuple[Any, ...] = tuple(
                    _resolve_pk_token(c, item["raw_row"].get(c, "")) for c in pk_cols_raw
                )
            else:
                k = item["norm_pk"] if use_norm_key else item["exact_pk"]
            if dedup_cfg.get("match_case_variants_with_identical_data") and not use_norm_key and not has_key_mapping:
                k = tuple(v.casefold() for v in k)
            # Sentinel / empty PK guard: never collapse rows whose cleaned PK is blank or invalid_sentinel!
            if not all(k) or not all(item["data"].get(rename_map.get(c, c), "") for c in pk_cols_raw):
                k = (None, item["orig_row_index"])
                audit_rows.append(
                    dict(
                        table=rel,
                        row_index=item["orig_row_index"],
                        row_key=item["row_key_str"],
                        column="|".join(pk_cols_raw),
                        raw_value=item["row_key_str"],
                        cleaned_value=item["row_key_str"],
                        fault_type="incomplete_primary_key",
                        rule_id=dedup_rule_id,
                        action="retained_incomplete_key",
                        rationale="Kept as a distinct record because part of its primary key is blank or sentinel-tagged.",
                    )
                )
            groups.setdefault(k, []).append(item)
        for k, grp in groups.items():
            if len(grp) == 1:
                final_rows.append(grp[0]["data"])
                continue
            if dedup_cfg.get("match_case_variants_with_identical_data") and not use_norm_key and not has_key_mapping:
                excluded = {rename_map.get(c, c) for c in pk_cols_raw}
                snapshots = {
                    tuple(sorted((col, v) for col, v in x["data"].items() if col not in excluded))
                    for x in grp
                }
                if len(snapshots) > 1:
                    final_rows.extend(item["data"] for item in grp)
                    continue
            dup_groups_total += 1
            if "keep" not in dedup_cfg and "mode" not in dedup_cfg:
                compare = [col for col in out_headers if col not in pk_dst_set]
                differing = [
                    col
                    for col in compare
                    if len({r["data"].get(col) for r in grp if r["data"].get(col)}) > 1
                ]
                # Censored and not-detected entries cannot be considered interchangeable with a measured value.
                for col in sorted(status_cols_needed | qc_cols_needed):
                    statuses = {item["data"].get(col, "") for item in grp}
                    if len(statuses) > 1 and statuses - {"", "missing_entry"}:
                        differing.append(col)
                if differing:
                    conflicts += 1
                    unresolved_conflict_groups.append(
                        {
                            "group_key": " | ".join(str(x) for x in k),
                            "rule_mode": "unspecified_hold",
                            "reason": "conflicting_values_without_keep_policy",
                            "conflicting_columns": differing,
                            "member_row_indices": [x["orig_row_index"] for x in grp],
                            "member_keys": [x["row_key_str"] for x in grp],
                        }
                    )
                    for item in grp:
                        final_rows.append(item["data"])
                        audit_rows.append(
                            dict(
                                table=rel,
                                row_index=item["orig_row_index"],
                                row_key=item["row_key_str"],
                                column="|".join(differing),
                                raw_value=item["row_key_str"],
                                cleaned_value=item["row_key_str"],
                                fault_type="conflicting_values",
                                rule_id=dedup_rule_id,
                                action="retained_conflict",
                                rationale="Different measurements share a key. Check the grouping or specify a keep/mode policy.",
                            )
                        )
                    continue
            winner: dict[str, Any] | None = None
            why = ""
            resolved_rule = keep_mode
            all_equiv = len({_clean_obs_sig(x) for x in grp}) == 1
            conflicting_cols: list[str] = []

            if all_equiv and keep_mode not in {"first", "last"}:
                winner = min(grp, key=_canonical_content_sort_key)
                why = "equivalent_after_declared_conversions"
                resolved_rule = "equivalent"
                dup_equivalent += 1
            elif keep_mode == "first":
                winner = grp[0]
                why = "positional_first"
                dup_resolved += 1
            elif keep_mode == "last":
                winner = grp[-1]
                why = "positional_last"
                dup_resolved += 1
            elif keep_mode == "authority":
                if not auth_col or not auth_order:
                    why = "authority_rule_incomplete"
                else:
                    auth_dst = rename_map.get(auth_col, auth_col)
                    labels = [
                        _normalize_text_cell(x["data"].get(auth_dst, x["raw_row"].get(auth_col, "")))[0]
                        for x in grp
                    ]
                    order_map = {lbl: idx for idx, lbl in enumerate(auth_order)}
                    if not all(lbl in order_map for lbl in labels):
                        why = "authority_level_absent_from_dictionary"
                        conflicting_cols = [auth_dst]
                    else:
                        best_rank = min(order_map[lbl] for lbl in labels)
                        top_rows = [x for x, lbl in zip(grp, labels) if order_map[lbl] == best_rank]
                        if len(top_rows) == 1:
                            winner = top_rows[0]
                            why = f"unique_authority:{auth_order[best_rank]}"
                            dup_resolved += 1
                        elif len({_clean_obs_sig(x) for x in top_rows}) == 1:
                            winner = min(top_rows, key=_canonical_content_sort_key)
                            why = f"equivalent_top_authority:{auth_order[best_rank]}"
                            dup_resolved += 1
                        else:
                            why = f"authority_tied:{auth_order[best_rank]}"
                            conflicting_cols = [
                                c
                                for c in non_pk_out_cols
                                if len({(x["data"].get(c, ""), x["data"].get(f"{c}_status", "")) for x in top_rows}) > 1
                            ]
            elif keep_mode == "consistent_superset":
                observed: dict[str, tuple[str, str]] = {}
                for c in non_pk_out_cols:
                    vals = {
                        (x["data"].get(c, ""), x["data"].get(f"{c}_status", ""))
                        for x in grp
                        if x["data"].get(c, "") != "" or x["data"].get(f"{c}_status", "") not in {"", "missing_entry"}
                    }
                    if len(vals) > 1:
                        conflicting_cols.append(c)
                    elif len(vals) == 1:
                        observed[c] = next(iter(vals))
                if conflicting_cols:
                    why = f"incompatible_observed_values:{','.join(conflicting_cols)}"
                else:
                    covers = [
                        x
                        for x in grp
                        if all((x["data"].get(c, ""), x["data"].get(f"{c}_status", "")) == v for c, v in observed.items())
                    ]
                    if covers and len({_clean_obs_sig(x) for x in covers}) == 1:
                        winner = min(covers, key=_canonical_content_sort_key)
                        why = "unique_compatible_fuller_record"
                        dup_resolved += 1
                    else:
                        why = "no_single_record_contains_all_observations"
            elif keep_mode == "hold":
                why = "contradictory_duplicate_held_for_review"
                conflicting_cols = [
                    c
                    for c in non_pk_out_cols
                    if len({(x["data"].get(c, ""), x["data"].get(f"{c}_status", "")) for x in grp}) > 1
                ]
            else:
                # Default `most_complete` — strictly order-independent content tie-breaker
                winner = min(grp, key=_canonical_content_sort_key)
                why = "most_complete_canonical"
                dup_resolved += 1

            if winner is None:
                conflicts += 1
                qc_cols_needed.add("dedup_qc_flag")
                unresolved_conflict_groups.append(
                    {
                        "group_key": " | ".join(str(x) for x in k),
                        "rule_mode": keep_mode,
                        "reason": why,
                        "conflicting_columns": conflicting_cols,
                        "member_row_indices": [x["orig_row_index"] for x in grp],
                        "member_keys": [x["row_key_str"] for x in grp],
                    }
                )
                table_warnings.append(
                    f"[dedup_conflict] {rel} duplicate group {' | '.join(str(x) for x in k)!r} unresolved ({why}); "
                    f"retained {len(grp)} rows flagged for review without fabricating a merged row."
                )
                for member in grp:
                    existing_f = member["data"].get("dedup_qc_flag", "")
                    member["data"]["dedup_qc_flag"] = " | ".join(
                        filter(None, (existing_f, "UNRESOLVED_DUPLICATE_CONFLICT"))
                    )
                    final_rows.append(member["data"])
                    audit_rows.append(
                        dict(
                            table=rel,
                            row_index=member["orig_row_index"],
                            row_key=member["row_key_str"],
                            column="|".join(pk_cols_raw),
                            raw_value=member["row_key_str"],
                            cleaned_value="RETAINED_CONFLICT_FOR_REVIEW",
                            fault_type="unresolved_duplicate_conflict",
                            rule_id=dedup_rule_id,
                            action="flagged_conflict_retained",
                            rationale=f"Unresolved duplicate conflict ({why}) on PK {pk_cols_raw}; preserved member row without fabricating hybrid merge.",
                        )
                    )
                continue

            final_rows.append(winner["data"])
            grp_diffs: list[dict[str, Any]] = []
            for loser in grp:
                if loser is winner:
                    continue
                dedup_removed += 1
                linked[loser["orig_row_index"]] = winner["orig_row_index"]
                diffs = _field_diffs_between(loser, winner, resolved_rule, why)
                grp_diffs.extend(diffs)
                field_diffs_all.extend(diffs)
                keys = pk_dst_set
                changed = [
                    c
                    for c in sorted((set(loser["data"]) | set(winner["data"])) - keys)
                    if loser["data"].get(c, "") != winner["data"].get(c, "")
                ]
                is_exact = (
                    not changed and rows[loser["orig_row_index"] - 1] == rows[winner["orig_row_index"] - 1]
                )
                for col in changed:
                    base = col
                    if col in status_cols_needed or col in qc_cols_needed:
                        base = (
                            col.removesuffix("_status")
                            if col in status_cols_needed
                            else col.removesuffix("_qc_flag")
                        )
                    original = headers[out_headers.index(base)] if base in out_headers else base
                    audit_rows.append(
                        dict(
                            table=rel,
                            row_index=loser["orig_row_index"],
                            row_key=loser["row_key_str"],
                            column=col,
                            raw_value=rows[loser["orig_row_index"] - 1].get(original, ""),
                            cleaned_value=winner["data"].get(col, ""),
                            fault_type="different_values_same_key",
                            rule_id=dedup_rule_id,
                            action=f"field_reconciled_keep_{keep_mode}",
                            rationale=f"Source field {original} in row {loser['orig_row_index']} replaced by "
                            f"the cleaned value from row {winner['orig_row_index']} under keep={keep_mode} ({why}).",
                        )
                    )
                audit_rows.append(
                    {
                        "table": rel,
                        "row_index": loser["orig_row_index"],
                        "row_key": loser["row_key_str"],
                        "column": "|".join(pk_cols_raw),
                        "raw_value": loser["row_key_str"],
                        "cleaned_value": f"MERGED_INTO_ROW_{winner['orig_row_index']}",
                        "fault_type": (
                            "different_values_same_key"
                            if changed
                            else "exact_duplicate" if is_exact else "near_duplicate_primary_key"
                        ),
                        "rule_id": dedup_rule_id,
                        "action": f"dedup_removed_keep_{keep_mode}",
                        "rationale": f"Kept representative row {winner['orig_row_index']} (completeness={winner['non_empty_score']}, reason={why}) over row {loser['orig_row_index']} (completeness={loser['non_empty_score']}) on PK {pk_cols_raw}.",
                    }
                )
            representative_records.append(
                {
                    "group_key": " | ".join(str(x) for x in k),
                    "representative_row": winner["orig_row_index"],
                    "representative_key": winner["row_key_str"],
                    "member_rows": [x["orig_row_index"] for x in grp],
                    "rule": resolved_rule,
                    "reason": why,
                    "field_diffs_count": len(grp_diffs),
                }
            )
    else:
        final_rows = [item["data"] for item in cleaned_candidates]

    # Assemble deterministic final column order (base columns + sorted status/bound/qc companion columns)
    # Keep canonical records in source order and map each discarded record to the retained row.
    kept = {id(r) for r in final_rows}
    final_rows = []
    for item in cleaned_candidates:
        if id(item["data"]) in kept:
            final_rows.append(item["data"])
            retained[item["orig_row_index"]] = len(final_rows)
    record_map = []
    for i in range(1, len(rows) + 1):
        target = linked.get(i, i)
        record_map.append(
            dict(
                table=rel,
                source_record=i,
                canonical_record=target,
                clean_record=retained[target],
                action="consolidated" if i in linked else "retained",
            )
        )
    if len(rows) != len(record_map) or len(retained) + len(linked) != len(rows):
        raise ValueError("Row reconciliation failed")
    final_headers = list(out_headers)
    for extra_col in sorted(status_cols_needed) + sorted(bound_cols_needed) + sorted(qc_cols_needed):
        if extra_col not in final_headers:
            final_headers.append(extra_col)
    for fr in final_rows:
        for h in final_headers:
            fr.setdefault(h, "")

    out_name = pathlib.Path(
        str(trule.get("output_name") or f"{pathlib.Path(rel).stem}_cleaned.csv")
    ).name
    out_path = output_cleaned_dir / out_name
    _write_csv_lf(out_path, final_headers, final_rows)

    # Re-read the WRITTEN cleaned CSV to compute 100% zero-drift post-clean statistics!
    written_txt = out_path.read_text(encoding="utf-8")
    reader = csv.DictReader(io.StringIO(written_txt, newline=""), strict=True)
    r_headers, r_rows = reader.fieldnames, list(reader)
    if r_headers != final_headers or r_rows != final_rows:
        raise ValueError("Cleaned table differs on readback")
    post_col_stats: list[dict[str, Any]] = []
    for h in out_headers:
        st_col = f"{h}_status"
        qc_col = f"{h}_qc_flag"
        valid_num = 0
        compounds = collections.Counter()
        true_zero = 0
        missing_empty = 0
        sentinel_tagged = 0
        nd_lod_tagged = 0
        outlier_flagged = 0
        for rr in r_rows:
            v = rr.get(h, "").strip()
            st = rr.get(st_col, "").strip() if st_col in r_headers else ""
            qc = rr.get(qc_col, "").strip() if qc_col in r_headers else ""
            if qc:
                outlier_flagged += 1
            if v == "":
                missing_empty += 1
                if st == "invalid_sentinel":
                    sentinel_tagged += 1
                elif st in {"not_detected", "below_LOD", "above_ULOQ"}:
                    nd_lod_tagged += 1
            elif _number(v) is not None and not (
                h in {rename_map.get(c, c) for c in pk_cols_raw}
                or any(q in qc for q in ("UNIT_CONFLICT", "UNMAPPED_UNIT", "MISSING_UNIT"))
            ):
                valid_num += 1
                if _number(v) == 0:
                    true_zero += 1
            elif qc:
                compounds.update(qc.split(" | "))
        post_col_stats.append(
            {
                "column": h,
                "rows_cleaned": len(r_rows),
                "valid_numeric_count": valid_num,
                "interval_count": compounds["INTERVAL"],
                "uncertainty_count": compounds["UNCERTAINTY"],
                "true_zero_count": true_zero,
                "empty_or_missing_count": missing_empty,
                "invalid_sentinel_tagged": sentinel_tagged,
                "not_detected_or_lod_tagged": nd_lod_tagged,
                "qc_flagged_count": outlier_flagged,
                "missing_rate": round(missing_empty / max(1, len(r_rows)), 4),
            }
        )

    post_pk_dups = 0
    if pk_cols_raw and dedup_enabled:
        pk_dst_cols = [rename_map.get(c, c) for c in pk_cols_raw]
        seen_post_pk: set[tuple[str, ...]] = set()
        for rr in r_rows:
            pk_t = tuple(rr.get(c, "").strip() for c in pk_dst_cols)
            if not all(pk_t):
                continue
            if pk_t in seen_post_pk:
                post_pk_dups += 1
            else:
                seen_post_pk.add(pk_t)

    return {
        "table_rel": rel,
        "cleaned_rel": f"cleaned/{out_name}",
        "cleaned_sha256": sha256_file(out_path),
        "rows_raw": len(rows),
        "dedup_removed": dedup_removed,
        "rows_cleaned": len(r_rows),
        "row_accounting_exact": (len(rows) - dedup_removed == len(r_rows)),
        "post_clean_pk_duplicates": post_pk_dups,
        "key_conflicts": conflicts,
        "record_map": record_map,
        "columns_cleaned": r_headers,
        "file_faults_repaired": file_faults,
        "post_clean_column_stats": post_col_stats,
        "duplicate_resolution": {
            "mode": keep_mode if dedup_enabled else "disabled",
            "duplicate_groups": dup_groups_total,
            "equivalent_groups": dup_equivalent,
            "resolved_groups": dup_resolved,
            "unresolved_conflict_count": len(unresolved_conflict_groups),
            "unresolved_conflict_groups": unresolved_conflict_groups,
            "representative_records": representative_records,
            "field_diffs": field_diffs_all,
        },
        "conversion_audit": {
            "total_verified": sum(1 for x in conversion_audit if x.get("inverse_roundtrip_exact")),
            "total_records": len(conversion_audit),
            "all_inverse_exact": all(x.get("inverse_roundtrip_exact") for x in conversion_audit),
            "entries": conversion_audit,
        },
        "table_warnings": table_warnings,
    }


def _emit_reproduce_clean_py(output_dir: pathlib.Path) -> None:
    script = '''#!/usr/bin/env python3
"""Standalone verification & zero-drift reconciliation CLI for cleaned scientific tables.

Usage:
  python3 reproduce_clean.py [--output-dir .] [--input-dir /input]
"""
from __future__ import annotations
import sys
sys.dont_write_bytecode = True
import argparse, csv, hashlib, json, pathlib


def sha256_file(p: pathlib.Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser(description="Verify input immutability, cleaned CSV hashes, and report-to-table numeric reconciliation.")
    ap.add_argument("--output-dir", default=str(pathlib.Path(__file__).resolve().parent))
    ap.add_argument("--input-dir", default="")
    ap.add_argument("--rebuild-dir",default="")
    args = ap.parse_args()
    out_dir = pathlib.Path(args.output_dir)
    rules = json.loads((out_dir / "cleaning-rules.json").read_text(encoding="utf-8"))
    summary = json.loads((out_dir / "quality-summary.json").read_text(encoding="utf-8"))
    errors = []

    # 1. Verify input immutability when --input-dir provided
    if args.input_dir:
        in_dir = pathlib.Path(args.input_dir)
        for item in rules.get("input_manifest") or []:
            p = in_dir / item["source_rel"]
            if not p.exists():
                errors.append(f"Missing input file: {item['source_rel']}")
            elif sha256_file(p) != item["sha256"]:
                errors.append(f"Input file mutated: {item['source_rel']}")

    # 2. Verify every cleaned CSV SHA-256 and exact row/missing counts match quality-summary.json
    for trep in summary.get("table_reports") or []:
        cp = out_dir / trep["cleaned_rel"]
        if not cp.exists():
            errors.append(f"Missing cleaned CSV: {trep['cleaned_rel']}")
            continue
        if sha256_file(cp) != trep["cleaned_sha256"]:
            errors.append(f"SHA mismatch on {trep['cleaned_rel']}")
        with cp.open("r", encoding="utf-8", newline="") as fh:
            rows = list(csv.DictReader(fh))
        if len(rows) != trep["rows_cleaned"]:
            errors.append(f"Row count mismatch on {trep['cleaned_rel']}: csv={len(rows)} vs report={trep['rows_cleaned']}")
        if trep["rows_raw"] - trep["dedup_removed"] != len(rows):
            errors.append(f"Row accounting error on {trep['cleaned_rel']}: {trep['rows_raw']}-{trep['dedup_removed']}!={len(rows)}")
        for cs in trep.get("post_clean_column_stats") or []:
            col = cs["column"]
            empty_cnt = sum(1 for r in rows if (r.get(col) or "").strip() == "")
            if empty_cnt != cs["empty_or_missing_count"]:
                errors.append(f"Missing count mismatch on {trep['cleaned_rel']}.{col}: csv={empty_cnt} vs report={cs['empty_or_missing_count']}")

    # 3. Verify optional root cleaned_table.csv mirror when present
    mirror_p = out_dir / "cleaned_table.csv"
    if mirror_p.exists() and len(summary.get("table_reports") or []) == 1:
        prim_p = out_dir / summary["table_reports"][0]["cleaned_rel"]
        if prim_p.exists() and sha256_file(mirror_p) != sha256_file(prim_p):
            errors.append("SHA mismatch between cleaned_table.csv mirror and primary cleaned CSV")

    if args.rebuild_dir and not errors:
        import subprocess,tempfile
        if not args.input_dir:ap.error("--rebuild-dir requires --input-dir")
        out=pathlib.Path(args.rebuild_dir).resolve()
        if out.exists() and any(out.iterdir()):ap.error("Select an empty rebuild directory")
        runtime=out_dir/"clean_runtime"
        with tempfile.TemporaryDirectory() as temp:
            base=[sys.executable,"-B",str(runtime/"clean_engine.py")]
            common=["--input",str(in_dir),"--case",str(runtime/"case.json"),"--work",temp,"--output",str(out)]
            subprocess.run(base+["init"]+common,check=True)
            subprocess.run(base+["build","--index",str(pathlib.Path(temp)/"material-index.json"),"--spec",str(runtime/"spec.json")]+common,check=True)
            for name in ["cleaning-audit-log.csv","quality-summary.json","record-map.csv"]+[t["cleaned_rel"] for t in summary["table_reports"]]:
                if not (out/name).is_file() or sha256_file(out/name)!=sha256_file(out_dir/name):errors.append("Replay differs: "+name)
    print(f"REPRODUCE_CLEAN | tables={len(summary.get('table_reports') or [])} | errors={len(errors)}")
    for e in errors[:12]:
        print("  ERROR:", " ".join(str(e).splitlines())[:300])
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
'''
    write_text_lf(output_dir / "reproduce_clean.py", script)


def cmd_build(args: argparse.Namespace) -> int:
    spec = read_json_strict(pathlib.Path(args.spec))
    case_path = pathlib.Path(args.case)
    input_dir = pathlib.Path(args.input)
    work_dir = pathlib.Path(args.work)
    output_dir = pathlib.Path(args.output)
    output_cleaned_dir = output_dir / "cleaned"
    output_cleaned_dir.mkdir(parents=True, exist_ok=True)

    case_obj = read_json_strict(case_path) if case_path.exists() else {}
    m_index = read_json_strict(pathlib.Path(args.index)) if pathlib.Path(args.index).exists() else {}
    answer_md = ""
    if args.answer_file and pathlib.Path(args.answer_file).exists():
        answer_md = pathlib.Path(args.answer_file).read_text(encoding="utf-8", errors="replace")

    warnings: list[str] = []
    checks: dict[str, str] = {}

    # Guardrail 1: Input immutability SHA-256 verification
    mutated_inputs: list[str] = []
    if not m_index or str(m_index.get("case_id")) != str(case_obj.get("case_id", "UNKNOWN_CASE")):
        mutated_inputs.append("missing index or different case")
    if m_index.get("case_sha256") and m_index["case_sha256"] != sha256_file(case_path):
        mutated_inputs.append("case file")
    for item in m_index.get("inventory") or []:
        p = input_dir / item["source_rel"]
        if not p.exists() or sha256_file(p) != item["sha256"]:
            mutated_inputs.append(item["source_rel"])
    if mutated_inputs:
        warnings.append(f"[immutability] input file(s) modified or missing since init: {mutated_inputs}")

    # Guardrail 3a: Forbid silent imputation in declarative cleaning rules
    imputation_violations: list[str] = []
    for tr in spec.get("table_rules") or []:
        if not isinstance(tr, dict):
            continue
        for cr in tr.get("column_rules") or []:
            if not isinstance(cr, dict):
                continue
            ms = str(cr.get("missing_strategy") or "").lower()
            if (
                any(
                    bad in ms
                    for bad in ("impute", "mean", "median", "mode", "fill_zero", "fillna", "interpolate")
                )
                and "no_imputation" not in ms
                and "never_impute" not in ms
            ):
                imputation_violations.append(
                    f"{tr.get('table_rel')}.{cr.get('column')}: missing_strategy={ms!r}"
                )
            try:
                u_conf = _find_unit_conversion_conflicts(cr.get("unit_conversions") or {})
            except (ValueError, AttributeError):
                u_conf = ["invalid conversion"]
            if u_conf:
                warnings.append(
                    f"[unit_conflict] conflicting normalized unit_conversions on {tr.get('table_rel')}.{cr.get('column')}: {u_conf}"
                )
    if imputation_violations:
        warnings.append(
            f"[no_imputation] forbidden missing-value imputation strategy declared: {imputation_violations}"
        )

    # Execute declarative table cleaning deterministically
    audit_rows: list[dict[str, Any]] = []
    table_reports: list[dict[str, Any]] = []
    all_mappings = []
    processed_tables: set[str] = set()
    zero_vs_missing_violations = 0
    unmapped_unit_warnings = 0
    table_errors = []
    claimed = set()
    input_tables = {a["table_rel"] for a in m_index.get("tables", [])}

    for tr in spec.get("table_rules") or []:
        if not isinstance(tr, dict):
            continue
        rel = str(tr.get("table_rel") or tr.get("source_rel") or tr.get("source_file") or "").strip()
        if not rel:
            continue
        if not tr.get("table_rel"):
            tr = dict(tr, table_rel=rel)
        if not (input_dir / rel).is_file():
            warnings.append(f"[table] declared table_rel not found under /input/: {rel}")
            continue
        name = str(tr.get("output_name") or (pathlib.Path(rel).stem + "_cleaned.csv"))
        try:
            if mutated_inputs:
                raise ValueError("Run init again with current input files")
            if rel not in input_tables or not (input_dir / rel).resolve().is_relative_to(
                input_dir.resolve()
            ):
                raise ValueError("Choose a readable table listed by init")
            if rel in processed_tables:
                raise ValueError("Duplicate input table")
            if (
                name.casefold() in claimed
                or name != pathlib.Path(name).name
                or not name.lower().endswith(".csv")
                or "\\" in name
            ):
                raise ValueError("Use a unique CSV output basename: " + name)
            current = []
            trep = _execute_table_cleaning(input_dir, output_cleaned_dir, tr, current)
            claimed.add(name.casefold())
            audit_rows.extend(current)
        except (
            ValueError,
            TypeError,
            KeyError,
            AttributeError,
            csv.Error,
            ArithmeticError,
            OSError,
        ) as exc:
            table_errors.append(f"{rel}: {exc}")
            warnings.append(f"[table] {rel}: {exc}")
            continue
        table_reports.append(trep)
        all_mappings.extend(trep.pop("record_map"))
        for tw in trep.get("table_warnings") or []:
            warnings.append(tw)
        processed_tables.add(rel)

        # A declared affine conversion can move a zero. Confirm the final values at CSV readback.
    if not table_reports and not table_errors:
        warnings.append("Select at least one readable source table.")
    checks["table_rules"] = "WARN" if table_errors else "PASS"

    # Guardrail 2: All tabular files covered
    expected_tables = {t["table_rel"] for t in (m_index.get("tables") or [])}
    exc_list = list(spec.get("exceptions") or [])
    exc_rels = {str(e.get("source_rel") or "") for e in exc_list if isinstance(e, dict)}
    missing_tables = sorted(expected_tables - processed_tables - exc_rels)
    if missing_tables:
        warnings.append(f"[coverage] tabular input file(s) omitted from table_rules[]: {missing_tables}")

    # Check unreadable quarantine
    unreadable_set = {u["source_rel"] for u in (m_index.get("unreadable_files") or [])}
    missing_unr = sorted(unreadable_set - exc_rels)
    if missing_unr:
        warnings.append(f"[exceptions] unreadable file(s) omitted from exceptions[]: {missing_unr}")

    # Guardrail 4/6/8: Audit log integrity & report-to-table reconciliation check
    reconcile_errors = 0
    for trep in table_reports:
        if not trep["row_accounting_exact"]:
            reconcile_errors += 1
            warnings.append(f"[reconcile] row accounting mismatch on {trep['table_rel']}")
        if trep.get("post_clean_pk_duplicates", 0) > 0:
            warnings.append(
                f"[pk_uniqueness] {trep['post_clean_pk_duplicates']} duplicate primary key(s) detected in cleaned output {trep['cleaned_rel']}"
            )
    for ar in audit_rows:
        if ar["action"] == "flagged_unmapped_unit_preserved":
            unmapped_unit_warnings += 1
            warnings.append(
                f"[unit] unmapped unit preserved on {ar['table']}.{ar['column']} row {ar['row_index']}: {ar['raw_value']!r}"
            )
        if ar["fault_type"] in {"missing_entry", "invalid_sentinel", "not_detected", "below_LOD"} and ar[
            "cleaned_value"
        ] in {"0", "0.0"}:
            zero_vs_missing_violations += 1
            warnings.append(
                f"[zero_vs_missing] missing/sentinel cell coerced to 0 on {ar['table']}.{ar['column']}"
            )

    # Check user-supplied manual summary_claims drift if present in spec
    if isinstance(spec.get("expected_cleaned_row_counts"), dict):
        actual_map = {t["table_rel"]: t["rows_cleaned"] for t in table_reports}
        for k, v in spec["expected_cleaned_row_counts"].items():
            if k in actual_map and int(v) != actual_map[k]:
                reconcile_errors += 1
                warnings.append(
                    f"[reconcile] claimed cleaned row count for {k} ({v}) != actual cleaned CSV ({actual_map[k]})"
                )

    # Guardrail 9: Unnegated overclaim guard (no raw experiments / population inference / silent imputation)
    overclaim_blob = "\n".join([str(spec.get("executive_summary") or ""), answer_md])
    overclaims = _has_unnegated_overclaim(overclaim_blob)
    if overclaims:
        warnings.append(
            f"[overclaim] unnegated raw-experiment/population-inference/imputation overclaim(s): {overclaims[:5]}"
        )

    checks["input_immutability_verified"] = "PASS" if not mutated_inputs else "WARN"
    checks["all_tables_processed"] = "PASS" if (table_reports and not missing_tables) else "WARN"
    checks["no_silent_imputation_guard"] = "PASS" if not imputation_violations else "WARN"
    checks["zero_vs_missing_separation"] = "PASS" if zero_vs_missing_violations == 0 else "WARN"
    checks["unit_and_encoding_traceability"] = "PASS" if unmapped_unit_warnings == 0 else "WARN"
    checks["report_table_reconciliation"] = "PASS" if reconcile_errors == 0 else "WARN"
    checks["no_raw_experiment_or_population_overclaim"] = "PASS" if not overclaims else "WARN"
    checks["unreadable_quarantine_honesty"] = "PASS" if not missing_unr else "WARN"
    checks["zero_sentinel_guard"] = "PASS" if not any("[zero_sentinel_guard]" in w for w in warnings) else "WARN"
    all_conv_exact = all((t.get("conversion_audit") or {}).get("all_inverse_exact", True) for t in table_reports)
    checks["conversion_roundtrip_verified"] = "PASS" if all_conv_exact else "WARN"

    # Write machine-readable rules, cell-level audit log, quality summary, and reproduce_clean.py
    cid_str = str(case_obj.get("case_id", spec.get("case_id", "UNKNOWN_CASE")))
    write_json_lf(
        output_dir / "cleaning-rules.json",
        {
            "engine_version": ENGINE_VERSION,
            "case_id": cid_str,
            "scope_boundary": spec.get("scope_boundary", ""),
            "input_manifest": [
                {
                    "source_rel": r["source_rel"],
                    "sha256": r["sha256"],
                    "encoding_detected": r["encoding_detected"],
                }
                for r in (m_index.get("inventory") or [])
            ],
            "table_rules": spec.get("table_rules") or [],
        },
    )
    _write_csv_lf(
        output_dir / "cleaning-audit-log.csv",
        [
            "table",
            "row_index",
            "row_key",
            "column",
            "raw_value",
            "cleaned_value",
            "fault_type",
            "rule_id",
            "action",
            "rationale",
        ],
        audit_rows,
    )
    fault_counts: dict[str, int] = dict(
        sorted(collections.Counter(ar["fault_type"] for ar in audit_rows).items())
    )

    quality_summary = {
        "engine_version": ENGINE_VERSION,
        "case_id": cid_str,
        "tables_cleaned": len(table_reports),
        "total_rows_raw": sum(t["rows_raw"] for t in table_reports),
        "total_dedup_removed": sum(t["dedup_removed"] for t in table_reports),
        "total_rows_cleaned": sum(t["rows_cleaned"] for t in table_reports),
        "audit_actions_logged": len(audit_rows),
        "unresolved_conflict_groups_count": sum(
            (t.get("duplicate_resolution") or {}).get("unresolved_conflict_count", 0)
            for t in table_reports
        ),
        "conversion_roundtrip_verified": sum(
            (t.get("conversion_audit") or {}).get("total_verified", 0) for t in table_reports
        ),
        "fault_counts": fault_counts,
        "imputation_performed": False,
        "rejected_imputation_policies": imputation_violations,
        "reconciliation_passed": bool(table_reports)
        and not table_errors
        and not missing_tables
        and reconcile_errors == 0,
        "table_reports": table_reports,
    }
    _write_csv_lf(
        output_dir / "record-map.csv",
        ["table", "source_record", "canonical_record", "clean_record", "action"],
        all_mappings,
    )
    write_json_lf(output_dir / "quality-summary.json", quality_summary)
    _emit_reproduce_clean_py(output_dir)
    import shutil

    runtime = output_dir / "clean_runtime"
    runtime.mkdir(exist_ok=True)
    for filename in ("clean_engine.py", "core_guardrails.py"):
        shutil.copyfile(SCRIPT_DIR / filename, runtime / filename)
    write_json_lf(runtime / "spec.json", spec)
    (runtime / "case.json").write_bytes(case_path.read_bytes() if case_path.exists() else b"{}")

    # Human-readable Data Quality Report (100% derived from actual cleaned CSVs!)
    exec_sum = str(
        spec.get("executive_summary")
        or answer_md.strip()[:1200]
        or (
            f"Cleaned {len(table_reports)} published aggregate table(s) ({quality_summary['total_rows_raw']} raw rows -> "
            f"{quality_summary['total_rows_cleaned']} cleaned rows, {quality_summary['total_dedup_removed']} duplicate rows consolidated, "
            f"{len(audit_rows)} cell/file audit actions logged)."
        )
    ).strip()

    rep = [
        f"# Scientific Data Quality & Cleaning Reconciliation Report — `{cid_str}`",
        "",
        f"- **Tables Cleaned**: `{len(table_reports)}` | **Raw Rows**: `{quality_summary['total_rows_raw']}` | **Dedup Removed**: `{quality_summary['total_dedup_removed']}` | **Cleaned Rows**: `{quality_summary['total_rows_cleaned']}` | **Audit Actions**: `{len(audit_rows)}`",
        f"- **Scope Boundary**: {spec.get('scope_boundary', 'Published table transcriptions and data dictionary.')}",
        "",
        "## 1. Executive Summary",
        "",
        exec_sum,
        "",
        "## 2. Table-Level Reconciliation (Recomputed Directly from Written Cleaned CSVs)",
        "",
        "| Raw Table | Cleaned Output | Raw Rows | Dedup Removed | Cleaned Rows | Accounting Exact | File Faults Repaired |",
        "|---|---|---:|---:|---:|---|---|",
    ]
    for trep in table_reports:
        rep.append(
            f"| `{trep['table_rel']}` | `{trep['cleaned_rel']}` | {trep['rows_raw']} | {trep['dedup_removed']} | "
            f"{trep['rows_cleaned']} | `{trep['row_accounting_exact']}` | `{', '.join(trep['file_faults_repaired']) or 'none'}` |"
        )
    rep.extend(["", "## 3. Column-Level Post-Clean Quality Statistics", ""])
    for trep in table_reports:
        rep.append(f"### `{trep['table_rel']}` -> `{trep['cleaned_rel']}`")
        rep.append(
            "| Column | Valid Numeric | True Zero | Empty/Missing | Sentinel Tagged | ND/LOD Tagged | QC Flagged | Missing Rate |"
        )
        rep.append("|---|---:|---:|---:|---:|---:|---:|---:|")
        for cs in trep["post_clean_column_stats"]:
            rep.append(
                f"| `{cs['column']}` | {cs['valid_numeric_count']} | {cs['true_zero_count']} | {cs['empty_or_missing_count']} | "
                f"{cs['invalid_sentinel_tagged']} | {cs['not_detected_or_lod_tagged']} | {cs['qc_flagged_count']} | {cs['missing_rate']:.4f} |"
            )
        rep.append("")
    if fault_counts:
        rep.extend(
            [
                "## 3b. Fault Category Audit Summary",
                "",
                "| Fault Type | Logged Actions |",
                "|---|---:|",
                *[f"| `{fk}` | {fv} |" for fk, fv in fault_counts.items()],
                "",
            ]
        )
    if answer_md.strip():
        rep.extend(["## 4. Detailed Workorder Narrative", "", answer_md.strip(), ""])
    write_text_lf(output_dir / "data-quality-report.md", "\n".join(rep))

    artifacts = [
        "result.json",
        "data-quality-report.md",
        "quality-summary.json",
        "record-map.csv",
        "cleaning-rules.json",
        "cleaning-audit-log.csv",
        "reproduce_clean.py",
        "clean_runtime/clean_engine.py",
        "clean_runtime/core_guardrails.py",
        "clean_runtime/spec.json",
        "clean_runtime/case.json",
        "validation.json",
    ] + [t["cleaned_rel"] for t in table_reports]

    contract = extract_contract_schema(case_obj)
    raw_contract = case_obj.get("output_contract", {}) if isinstance(case_obj, dict) else {}
    req_files_raw = (
        raw_contract.get("required_files", contract.get("required_files", []))
        if isinstance(raw_contract, dict)
        else []
    )
    from core_guardrails import required_names

    req_files_raw = required_names(req_files_raw)
    req_files = req_files_raw if isinstance(req_files_raw, list) else []
    if audit_rows or "cleaning-audit-log.json" in req_files:
        write_json_lf(
            output_dir / "cleaning-audit-log.json",
            {
                "engine_version": ENGINE_VERSION,
                "case_id": cid_str,
                "total_actions": len(audit_rows),
                "fault_counts": fault_counts,
                "entries": audit_rows,
            },
        )
        if "cleaning-audit-log.json" not in artifacts:
            artifacts.append("cleaning-audit-log.json")
    if len(table_reports) == 1:
        src_c = output_dir / table_reports[0]["cleaned_rel"]
        if src_c.is_file():
            for alias_nm in ("cleaned_table.csv", "cleaned.csv"):
                if alias_nm in req_files:
                    (output_dir / alias_nm).write_bytes(src_c.read_bytes())
                    if alias_nm not in artifacts:
                        artifacts.append(alias_nm)
    if isinstance(spec.get("file_map"), dict):
        for dst_rel, src_rel in spec["file_map"].items():
            if not isinstance(dst_rel, str) or not isinstance(src_rel, str):
                continue
            dst_clean = dst_rel.strip().replace("\\", "/").removeprefix("/app/output/").removeprefix("./")
            src_clean = src_rel.strip().replace("\\", "/").removeprefix("/app/output/").removeprefix("./")
            if not dst_clean or not src_clean or ".." in pathlib.Path(dst_clean).parts:
                continue
            dst_p = (output_dir / dst_clean).resolve()
            src_p = (output_dir / src_clean).resolve()
            if (
                dst_p.is_relative_to(output_dir.resolve())
                and src_p.is_relative_to(output_dir.resolve())
                and src_p.is_file()
                and dst_p != src_p
            ):
                dst_p.parent.mkdir(parents=True, exist_ok=True)
                dst_p.write_bytes(src_p.read_bytes())
                if dst_clean not in artifacts:
                    artifacts.append(dst_clean)
    engine_owned = {
        "result.json",
        "validation.json",
        "data-quality-report.md",
        "quality-summary.json",
        "cleaning-rules.json",
        "cleaning-audit-log.csv",
        "cleaning-audit-log.json",
        "reproduce_clean.py",
        "cleaned_table.csv",
    } | {t["cleaned_rel"] for t in table_reports}
    file_warnings: list[str] = []
    if not isinstance(req_files_raw, list):
        file_warnings.append("output_contract.required_files must be a list of filenames")
    else:
        pending_files = {"result.json", "validation.json", "verify_delivery.py", "run-manifest.json"}
        produced_files = {a for a in artifacts if a not in pending_files and (output_dir / a).is_file()}
        for item in req_files:
            if not isinstance(item, str) or not item.strip():
                file_warnings.append(f"Invalid required filename: {item!r}")
                continue
            nm = item.strip().removeprefix("/app/output/").removeprefix("./")
            if nm in pending_files or nm in produced_files:
                continue
            # Reject stale engine-owned leftovers, but accept non-empty agent-created custom files
            if (
                nm not in engine_owned
                and (output_dir / nm).is_file()
                and (output_dir / nm).stat().st_size > 0
            ):
                if nm not in artifacts:
                    artifacts.append(nm)
                continue
            file_warnings.append(f"Missing required output: {item}")
    for fe in file_warnings:
        warnings.append(f"[required_files] {fe}")
    checks["required_output_files"] = "PASS" if not file_warnings else "WARN"
    status_enum = parse_status_enum(contract)
    mapped_status = map_status_to_enum(str(spec.get("status") or "answered"), status_enum)

    raw_result: dict[str, Any] = {
        "case_id": cid_str,
        "status": mapped_status,
        "scope_boundary": spec.get("scope_boundary", ""),
        "executive_summary": exec_sum,
        "answer_markdown": answer_md.strip() or "\n".join(rep[:140]),
        "quality_summary": quality_summary,
        "faults_detected": fault_counts,
        "imputation_performed": False,
        "rejected_imputation_policies": imputation_violations,
        "reconciliation_passed": bool(table_reports)
        and not table_errors
        and not missing_tables
        and reconcile_errors == 0,
        "cleaned_tables": [t["cleaned_rel"] for t in table_reports],
        "audit_actions_count": len(audit_rows),
        "sources": [
            {"source_id": r["source_rel"], "sha256": r["sha256"]}
            for r in (m_index.get("inventory") or [])
        ],
        "uncertainties": list(spec.get("uncertainties") or []),
        "uncertainty": list(spec.get("uncertainties") or []),
        "exceptions": exc_list,
        "change_log": list(spec.get("change_log") or []),
        "artifacts": artifacts,
        "quality_scorecard": {
            "checks_passed": sum(1 for v in checks.values() if v == "PASS"),
            "checks_total": len(checks),
            "tables_cleaned": len(table_reports),
            "audit_actions": len(audit_rows),
            "warnings_count": len(warnings),
        },
    }
    for extra_key in ("contract_fields", "result_extra"):
        extra_map = spec.get(extra_key)
        if isinstance(extra_map, dict):
            protected = {
                "case_id",
                "quality_summary",
                "faults_detected",
                "imputation_performed",
                "reconciliation_passed",
                "cleaned_tables",
                "audit_actions_count",
            }
            for k, v in extra_map.items():
                if k not in protected:
                    raw_result[k] = v

    review_cells = collections.Counter(
        ar["action"]
        for ar in audit_rows
        if ar.get("action")
        in {
            "retained_conflict",
            "retained_possible_sentinel",
            "flagged_date_preserved",
            "flagged_non_numeric_preserved",
        }
    )
    if review_cells:
        warnings.append("Review retained source fields: " + str(dict(review_cells)))
    fatal_incomplete = bool(
        not table_reports
        or mutated_inputs
        or table_errors
        or missing_tables
        or file_warnings
        or imputation_violations
        or reconcile_errors
    )
    if fatal_incomplete:
        raw_result.update(
            status=map_status_to_enum("partial", status_enum), exceptions=[*exc_list, *table_errors]
        )
    final_result = adapt_result_to_contract(raw_result, case_obj)
    write_json_lf(output_dir / "result.json", final_result)
    clear_checkpoint_marker(work_dir)

    hc = validate_harness_contract(
        output_dir / "result.json",
        case_path if case_path.exists() else None,
        work_dir,
        harness_contract=True,
    )
    for ce in hc["errors"]:
        warnings.append(f"[contract] {ce}")
    checks["harness_output_contract"] = "PASS" if hc["valid"] else "WARN"

    if not hc["valid"]:
        raw_result["status"] = map_status_to_enum("partial", status_enum)
        write_json_lf(output_dir / "result.json", adapt_result_to_contract(raw_result, case_obj))
    val = {
        "passed": bool(not fatal_incomplete and hc["valid"]),
        "engine_version": ENGINE_VERSION,
        "case_id": cid_str,
        "status": "PASS" if not warnings else "WARN",
        "checks": checks,
        "quality_summary": {
            "tables_cleaned": len(table_reports),
            "rows_raw": quality_summary["total_rows_raw"],
            "dedup_removed": quality_summary["total_dedup_removed"],
            "rows_cleaned": quality_summary["total_rows_cleaned"],
            "audit_actions": len(audit_rows),
        },
        "warnings": warnings,
        "artifacts": artifacts,
    }
    write_json_lf(output_dir / "validation.json", val)
    print(
        f"BUILD {'PASS' if not warnings else 'WARN'} | case_id={cid_str} | tables={len(table_reports)} | rows={quality_summary['total_rows_raw']}->{quality_summary['total_rows_cleaned']} (dedup={quality_summary['total_dedup_removed']}) | audit={len(audit_rows)} | warnings={len(warnings)}"
    )
    if args.strict and warnings:
        for w in warnings[:12]:
            print("  STRICT FAIL:", " ".join(str(w).splitlines())[:300])
        if len(warnings) > 12:
            print("See validation.json for the full warning list.")
        return 1
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="Clean scientific tables and reconcile cell-level changes (v6.0.0)."
    )
    sub = p.add_subparsers(dest="cmd", required=True)
    p_init = sub.add_parser(
        "init",
        help="Profile encoding/storage faults, sentinels, units, duplicates, and dump 32 KB digest & starter rules.",
    )
    p_init.add_argument("--case", required=True)
    p_init.add_argument("--input", required=True)
    p_init.add_argument("--work", required=True)
    p_init.add_argument("--output", required=True)
    p_init.set_defaults(func=cmd_init)

    p_bld = sub.add_parser(
        "build",
        help="Execute declarative cleaning rules, write cleaned CSVs, reconcile rows and values, and emit reproduce_clean.py.",
    )
    p_bld.add_argument("--spec", required=True)
    p_bld.add_argument("--answer-file", default="")
    p_bld.add_argument("--case", required=True)
    p_bld.add_argument("--input", required=True)
    p_bld.add_argument("--index", required=True)
    p_bld.add_argument("--work", required=True)
    p_bld.add_argument("--output", required=True)
    p_bld.add_argument("--strict", action="store_true")
    p_bld.set_defaults(func=cmd_build)
    return p


def main() -> int:
    args = build_parser().parse_args()
    places = [pathlib.Path(x).resolve() for x in (args.input, args.work, args.output)]
    if any(a.is_relative_to(b) for i, a in enumerate(places) for j, b in enumerate(places) if i != j):
        print("Choose separate input, work and output directories.")
        return 1
    from core_guardrails import run_checked

    return run_checked(args, args.func)


if __name__ == "__main__":
    raise SystemExit(main())
