#!/usr/bin/env python3
"""Reusable zero-dependency Bohrium Harbor runtime guardrails (Python 3.9+).

Provides:
  - try_import_pymupdf(): silent pymupdf/fitz fallback with stdout redirected to stderr
  - read_json_strict(): rejects duplicate JSON keys, NaN, and Infinity
  - write_json_lf(): deterministic UTF-8 LF JSON writer (forbids NaN/Infinity)
  - json_equal(): type-strict JSON equality (True != 1, False != 0)
  - write_early_checkpoint() / clear_checkpoint_marker(): honest partial checkpoint + .checkpoint_sha guard
  - parse_status_enum() / adapt_result_to_contract() / validate_harness_contract()
  - snap_quote_5level(): 5-level lossless quote grounding with double numeric boundary guard
  - extract_numeric_tokens() / check_literal_numbers_preserved()
  - safe_eval_arithmetic(): AST-whitelisted safe evaluator (bounded power, forbids eval())
"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import ast
import contextlib
import hashlib
import json
import math
import operator
import pathlib
import re
from typing import Any

CONTRACT_METADATA_KEYS = {
    "format",
    "output_file",
    "notes",
    "instructions",
    "description",
    "comment",
    "examples",
    "title",
    "$schema",
    "$id",
    "schema_version",
    "version",
    "required_files",
    "required_fields",
}
SCHEMA_WRAPPER_KEYS = ("output_contract", "result_schema", "json_schema", "output_schema", "schema")


def try_import_pymupdf():
    """Import pymupdf/fitz silently without leaking deprecation banners to stdout."""
    with contextlib.redirect_stdout(sys.stderr):
        try:
            import pymupdf  # type: ignore

            return pymupdf
        except ImportError:
            try:
                import fitz  # type: ignore

                return fitz
            except ImportError:
                return None


def try_import_optional(mod_name: str):
    """Import an optional third-party library silently with stdout redirected to stderr."""
    with contextlib.redirect_stdout(sys.stderr):
        try:
            return __import__(mod_name, fromlist=["*"])
        except Exception:
            return None


def read_json_strict(path_or_text: str | pathlib.Path) -> Any:
    """Parse JSON strictly: reject duplicate keys, NaN, and Infinity."""
    text = (
        path_or_text.read_text(encoding="utf-8-sig")
        if isinstance(path_or_text, pathlib.Path)
        else path_or_text
    )

    def no_dups(pairs):
        out = {}
        for k, v in pairs:
            if k in out:
                raise ValueError(f"Duplicate JSON key: {k!r}")
            out[k] = v
        return out

    def bad_const(val):
        raise ValueError(f"Non-finite JSON constant: {val}")

    def finite_float(val):
        num = float(val)
        if not math.isfinite(num):
            raise ValueError(f"Non-finite JSON float: {val}")
        return num

    return json.loads(
        text, object_pairs_hook=no_dups, parse_constant=bad_const, parse_float=finite_float
    )


def write_json_lf(path: pathlib.Path, obj: Any) -> str:
    """Write deterministic UTF-8 LF JSON (allow_nan=False) and return SHA-256."""
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = (json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")
    path.write_bytes(raw)
    return hashlib.sha256(raw).hexdigest()


def write_text_lf(path: pathlib.Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    clean = text.replace("\r\n", "\n").replace("\r", "\n")
    if clean and not clean.endswith("\n"):
        clean += "\n"
    path.write_bytes(clean.encode("utf-8"))


def json_equal(a: Any, b: Any) -> bool:
    """Type-strict JSON equality (prevents Python True == 1 / False == 0 bypass)."""
    if type(a) is bool or type(b) is bool:
        return type(a) is type(b) and a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return a == b
    if type(a) is not type(b):
        return False
    if isinstance(a, list):
        return len(a) == len(b) and all(json_equal(x, y) for x, y in zip(a, b))
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(json_equal(a[k], b[k]) for k in a)
    return a == b


def sha256_file(path: pathlib.Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def write_early_checkpoint(
    result_path: pathlib.Path, work_dir: pathlib.Path, payload: dict[str, Any]
) -> bool:
    """Write non-overwriting honest early partial checkpoint and record .checkpoint_sha."""
    if result_path.exists():
        return False
    work_dir.mkdir(parents=True, exist_ok=True)
    digest = write_json_lf(result_path, payload)
    write_text_lf(work_dir / ".checkpoint_sha", digest)
    return True


def clear_checkpoint_marker(work_dir: pathlib.Path) -> None:
    marker = work_dir / ".checkpoint_sha"
    if marker.exists():
        marker.unlink(missing_ok=True)


def extract_contract_schema(case_obj: dict[str, Any]) -> dict[str, Any]:
    cur: Any = case_obj
    for key in SCHEMA_WRAPPER_KEYS:
        if isinstance(cur, dict) and isinstance(cur.get(key), dict):
            cur = cur[key]
    return cur if isinstance(cur, dict) else {}


def parse_status_enum(contract: dict[str, Any]) -> list[str]:
    """Extract allowed status literals from JSON Schema enum or pipe-delimited string descriptor."""
    if not isinstance(contract, dict):
        return []
    props = contract.get("properties")
    if isinstance(props, dict) and isinstance(props.get("status"), dict):
        enum_vals = props["status"].get("enum")
        if isinstance(enum_vals, list) and all(isinstance(x, str) for x in enum_vals):
            return list(enum_vals)
    raw_st = contract.get("status")
    if isinstance(raw_st, str):
        m = re.search(r"([a-z][a-z0-9_]*(?:\|[a-z][a-z0-9_]*)+)", raw_st.strip())
        if m:
            return m.group(1).split("|")
    return []


def map_status_to_enum(desired: str, allowed: list[str]) -> str:
    """Map canonical status ('answered', 'partial', 'insufficient_evidence', 'input_error') to contract enum."""
    if not allowed or desired in allowed:
        return desired
    synonyms = {
        "answered": ["answered", "completed", "complete", "success", "ok", "done", "verified"],
        "partial": ["partial", "partially_completed", "incomplete", "needs_review"],
        "insufficient_evidence": [
            "insufficient_evidence",
            "unable_to_judge",
            "undeterminable",
            "unverifiable",
            "partial",
            "refused",
        ],
        "input_error": ["input_error", "failed", "error", "blocked", "invalid_input", "partial"],
    }
    for cand in synonyms.get(desired, [desired]):
        if cand in allowed:
            return cand
    return allowed[0]


def adapt_result_to_contract(payload: dict[str, Any], case_obj: dict[str, Any] | None) -> dict[str, Any]:
    """Ensure result.json preserves exact case_id, all declared contract keys, and additionalProperties=false."""
    out = dict(payload)
    if not isinstance(case_obj, dict):
        return out
    if "case_id" in case_obj:
        out["case_id"] = case_obj["case_id"]
    contract = extract_contract_schema(case_obj)
    if not contract:
        return out
    allowed_st = parse_status_enum(contract)
    if allowed_st and "status" in out and isinstance(out["status"], str):
        out["status"] = map_status_to_enum(out["status"], allowed_st)

    props = contract.get("properties") if isinstance(contract.get("properties"), dict) else None
    if props:
        for k, sub in props.items():
            if k not in out:
                t = sub.get("type") if isinstance(sub, dict) else None
                t0 = t[0] if isinstance(t, list) and t else t
                kl = k.lower()
                if kl in ("summary", "answer", "explanation", "report", "note") and t0 in (
                    None,
                    "string",
                ):
                    r_obj = out.get("result")
                    out[k] = (
                        str(r_obj.get("answer_markdown") or "")
                        if isinstance(r_obj, dict)
                        else str(out.get("executive_summary") or out.get("answer_markdown") or "")
                    )
                elif kl in ("figures", "plots") and t0 in (None, "array"):
                    out[k] = list(
                        out.get("figures") or out.get("charts") or out.get("exported_figures") or []
                    )
                elif kl in ("uncertainty", "limitations", "gaps"):
                    u_val = out.get("uncertainties") if "uncertainties" in out else []
                    if t0 == "string":
                        out[k] = (
                            "; ".join(str(x) for x in u_val) if isinstance(u_val, list) else str(u_val)
                        )
                    elif t0 == "object":
                        out[k] = (
                            {"items": u_val}
                            if isinstance(u_val, list)
                            else (u_val if isinstance(u_val, dict) else {})
                        )
                    else:
                        out[k] = list(u_val) if isinstance(u_val, list) else [str(u_val)]
                elif kl in ("artifacts", "files", "outputs") and t0 in (None, "array"):
                    r_obj = out.get("result")
                    out[k] = (
                        list(r_obj.get("artifacts") or [])
                        if isinstance(r_obj, dict)
                        else list(out.get("artifacts") or [])
                    )
                elif kl in ("change_log", "changes", "change_records") and t0 in (None, "array"):
                    r_obj = out.get("result")
                    out[k] = (
                        list(r_obj.get("change_log") or [])
                        if isinstance(r_obj, dict)
                        else list(out.get("change_log") or [])
                    )
                else:
                    out[k] = (
                        []
                        if t0 == "array"
                        else ({} if t0 == "object" else ("" if t0 == "string" else None))
                    )
        if contract.get("additionalProperties") is False:
            allowed_keys = set(props.keys()) | ({"case_id"} if "case_id" in case_obj else set())
            extras = {k: out.pop(k) for k in list(out.keys()) if k not in allowed_keys}
            if extras and "result" in out and isinstance(out["result"], dict):
                r_sub = props.get("result")
                if not (isinstance(r_sub, dict) and r_sub.get("additionalProperties") is False):
                    out["result"].setdefault("_extended_metadata", extras)
    else:
        target_keys = [k for k in contract if k not in CONTRACT_METADATA_KEYS]
        if isinstance(contract.get("required_fields"), list):
            for rf in contract["required_fields"]:
                if isinstance(rf, str) and rf and rf not in target_keys:
                    target_keys.append(rf)
        for k in target_keys:
            if k not in out:
                kl = k.lower()
                if kl in ("summary", "answer", "explanation", "report", "note"):
                    r_obj = out.get("result")
                    out[k] = (
                        str(r_obj.get("answer_markdown") or "")
                        if isinstance(r_obj, dict)
                        else str(out.get("executive_summary") or out.get("answer_markdown") or "")
                    )
                elif kl == "sources":
                    srcs, seen_s = [], set()
                    for cl in out.get("claims") or []:
                        if isinstance(cl, dict):
                            key_t = (str(cl.get("source_id") or ""), str(cl.get("location") or ""))
                            if any(key_t) and key_t not in seen_s:
                                seen_s.add(key_t)
                                srcs.append({"source_id": key_t[0], "location": key_t[1]})
                    out[k] = srcs
                elif kl in ("artifacts", "files", "outputs"):
                    r_obj = out.get("result")
                    out[k] = (
                        list(r_obj.get("artifacts") or [])
                        if isinstance(r_obj, dict)
                        else list(out.get("artifacts") or [])
                    )
                elif kl in ("figures", "plots"):
                    out[k] = list(
                        out.get("figures") or out.get("charts") or out.get("exported_figures") or []
                    )
                elif kl in ("change_log", "changes", "change_records"):
                    r_obj = out.get("result")
                    out[k] = (
                        list(r_obj.get("change_log") or [])
                        if isinstance(r_obj, dict)
                        else list(out.get("change_log") or [])
                    )
                elif kl in ("uncertainty", "limitations", "gaps"):
                    out[k] = out.get("uncertainties") if "uncertainties" in out else []
                else:
                    out[k] = [] if k.endswith("s") else {}
    return out


def _check_json_type(val: Any, expected: str | list[str]) -> bool:
    types = [expected] if isinstance(expected, str) else list(expected)
    for t in types:
        if t == "null" and val is None:
            return True
        if t == "boolean" and type(val) is bool:
            return True
        if t == "integer" and type(val) is int:
            return True
        if t == "number" and type(val) in (int, float):
            return True
        if t == "string" and isinstance(val, str):
            return True
        if t == "array" and isinstance(val, list):
            return True
        if t == "object" and isinstance(val, dict):
            return True
    return False


def _resolve_ref(ref: str, root_schema: dict[str, Any]) -> dict[str, Any]:
    if not ref.startswith("#/"):
        return {}
    cur: Any = root_schema
    for part in ref[2:].split("/"):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return {}
    return cur if isinstance(cur, dict) else {}


def _validate_schema_node(
    val: Any, schema: dict[str, Any], root_schema: dict[str, Any], path: str, errors: list[str]
) -> None:
    if not isinstance(schema, dict):
        return
    if "$ref" in schema:
        resolved = _resolve_ref(str(schema["$ref"]), root_schema)
        if resolved:
            _validate_schema_node(val, resolved, root_schema, path, errors)
            return
    if val is None and schema.get("nullable") is True:
        return
    if "type" in schema and not _check_json_type(val, schema["type"]):
        errors.append(f"{path}: expected type {schema['type']!r}, got {type(val).__name__}")
        return
    if "const" in schema and not json_equal(val, schema["const"]):
        errors.append(f"{path}: value {val!r} != const {schema['const']!r}")
    if "enum" in schema and not any(json_equal(val, opt) for opt in schema["enum"]):
        errors.append(f"{path}: value {val!r} not in enum {schema['enum']!r}")
    if isinstance(val, str):
        if "minLength" in schema and len(val) < int(schema["minLength"]):
            errors.append(f"{path}: string length {len(val)} < minLength {schema['minLength']}")
        if "pattern" in schema and not re.search(str(schema["pattern"]), val):
            errors.append(f"{path}: string does not match pattern {schema['pattern']!r}")
    if isinstance(val, dict):
        props = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
        for req in schema.get("required", []):
            if req not in val:
                errors.append(f"{path}: missing required key {req!r}")
        if schema.get("additionalProperties") is False and props:
            extras = sorted(k for k in val if k not in props and k != "case_id")
            if extras:
                errors.append(f"{path}: additionalProperties=false forbids keys {extras}")
        for k, sub_s in props.items():
            if k in val and isinstance(sub_s, dict):
                _validate_schema_node(val[k], sub_s, root_schema, f"{path}.{k}", errors)
    if isinstance(val, list) and isinstance(schema.get("items"), dict):
        for idx, elem in enumerate(val):
            _validate_schema_node(elem, schema["items"], root_schema, f"{path}[{idx}]", errors)
    if "anyOf" in schema and isinstance(schema["anyOf"], list):
        ok = False
        for branch in schema["anyOf"]:
            sub_e: list[str] = []
            _validate_schema_node(val, branch, root_schema, path, sub_e)
            if not sub_e:
                ok = True
                break
        if not ok:
            errors.append(f"{path}: failed all anyOf branches")
    if "oneOf" in schema and isinstance(schema["oneOf"], list):
        matches = 0
        for branch in schema["oneOf"]:
            sub_e = []
            _validate_schema_node(val, branch, root_schema, path, sub_e)
            if not sub_e:
                matches += 1
        if matches != 1:
            errors.append(f"{path}: expected exactly 1 oneOf match, got {matches}")


def validate_harness_contract(
    result_path: pathlib.Path,
    case_path: pathlib.Path | None = None,
    work_dir: pathlib.Path | None = None,
    harness_contract: bool = True,
) -> dict[str, Any]:
    """Validate result.json strictly against Bohrium harness contract & checkpoint anti-bypass."""
    errors: list[str] = []
    warnings: list[str] = []
    if not result_path.is_file():
        return {"valid": False, "errors": [f"Missing result file: {result_path}"], "warnings": []}

    try:
        res_obj = read_json_strict(result_path)
    except Exception as exc:
        return {"valid": False, "errors": [f"Strict JSON parse failed: {exc}"], "warnings": []}

    if not isinstance(res_obj, dict):
        return {"valid": False, "errors": ["result.json root must be a JSON object"], "warnings": []}

    if work_dir and (work_dir / ".checkpoint_sha").is_file():
        ckpt_sha = (work_dir / ".checkpoint_sha").read_text(encoding="utf-8").strip()
        if ckpt_sha and sha256_file(result_path) == ckpt_sha:
            errors.append(
                "result.json still matches unreplaced early partial checkpoint (.checkpoint_sha)"
            )

    if case_path and case_path.is_file():
        case_obj = read_json_strict(case_path)
        if isinstance(case_obj, dict):
            if "case_id" in case_obj:
                if "case_id" not in res_obj or not json_equal(res_obj["case_id"], case_obj["case_id"]):
                    errors.append(
                        f"case_id mismatch: expected {case_obj['case_id']!r}, got {res_obj.get('case_id')!r}"
                    )
            contract = extract_contract_schema(case_obj)
            if contract:
                if "properties" in contract and isinstance(contract["properties"], dict):
                    if harness_contract:
                        for prop_name in contract["properties"]:
                            if prop_name not in res_obj:
                                errors.append(
                                    f"--harness-contract requires all declared fields; missing {prop_name!r}"
                                )
                    _validate_schema_node(res_obj, contract, contract, "$", errors)
                else:
                    expected_keys = [k for k in contract if k not in CONTRACT_METADATA_KEYS]
                    if isinstance(contract.get("required_fields"), list):
                        for rf in contract["required_fields"]:
                            if isinstance(rf, str) and rf and rf not in expected_keys:
                                expected_keys.append(rf)
                    if harness_contract:
                        for k in expected_keys:
                            if k not in res_obj:
                                errors.append(
                                    f"--harness-contract missing declared contract field {k!r}"
                                )
                    allowed_st = parse_status_enum(contract)
                    if allowed_st and "status" in res_obj and res_obj["status"] not in allowed_st:
                        errors.append(
                            f"status {res_obj['status']!r} not in contract enum {allowed_st!r}"
                        )

    return {"valid": not errors, "errors": errors, "warnings": warnings}


_NUM_TOKEN_RE = re.compile(
    r"(?<![A-Za-z0-9_.])-?\d+(?:,\d{3})*(?:\.\d+)?(?:[eE][+-]?\d+)?(?![A-Za-z0-9_.])"
)


def extract_numeric_tokens(text: str) -> list[str]:
    """Extract numeric tokens preserving significant figures (stripping thousand commas only)."""
    cleaned = re.sub(r"\\[,;:! ]", " ", text)
    cleaned = re.sub(r"(?<=\d)\s*[\u2013\u2014-]\s*(?=\d)", " ", cleaned)
    return [m.group(0).replace(",", "") for m in _NUM_TOKEN_RE.finditer(cleaned)]


def check_literal_numbers_preserved(source_text: str, rendered_text: str) -> dict[str, Any]:
    """Compare numeric token multisets preserving significant digits (1.50 != 1.5)."""
    from collections import Counter

    src_c = Counter(extract_numeric_tokens(source_text))
    dst_c = Counter(extract_numeric_tokens(rendered_text))
    missing = sorted((src_c - dst_c).elements())
    added = sorted((dst_c - src_c).elements())
    return {
        "exact": (not missing and not added),
        "missing": missing,
        "added": added,
        "source_count": sum(src_c.values()),
    }


def _normalize_unicode(text: str) -> str:
    rep = {
        "\u2010": "-",
        "\u2011": "-",
        "\u2012": "-",
        "\u2013": "-",
        "\u2014": "-",
        "\u2212": "-",
        "\u2018": "'",
        "\u2019": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u00a0": " ",
        "\u00b5": "\u03bc",
    }
    for k, v in rep.items():
        text = text.replace(k, v)
    text = re.sub(r"([A-Za-z])-\s*\n\s*([A-Za-z])", r"\1\2", text)
    return re.sub(r"\s+", " ", text).strip()


def _find_with_numeric_boundary(needle: str, haystack: str) -> int:
    if not needle:
        return -1
    idx = haystack.find(needle)
    while idx != -1:
        before = haystack[idx - 1] if idx > 0 else " "
        after = haystack[idx + len(needle)] if idx + len(needle) < len(haystack) else " "
        bad_left = needle[0].isdigit() and (before.isdigit() or before == ".")
        bad_right = needle[-1].isdigit() and (after.isdigit() or after == ".")
        if not bad_left and not bad_right:
            return idx
        idx = haystack.find(needle, idx + 1)
    return -1


def snap_quote_5level(quote: str, source_text: str) -> dict[str, Any]:
    """5-level lossless quote grounding with double numeric boundary guard."""
    if not quote or not source_text:
        return {"matched": False, "level": None, "snapped_quote": None}

    idx = _find_with_numeric_boundary(quote, source_text)
    if idx != -1:
        return {
            "matched": True,
            "level": "L1_exact",
            "snapped_quote": source_text[idx : idx + len(quote)],
        }

    q_norm = _normalize_unicode(quote)
    s_norm = _normalize_unicode(source_text)
    if (
        q_norm
        and _find_with_numeric_boundary(q_norm, s_norm) != -1
        and extract_numeric_tokens(q_norm) == extract_numeric_tokens(quote)
    ):
        return {"matched": True, "level": "L2_unicode_norm", "snapped_quote": q_norm}

    def jats_compact(s: str) -> str:
        s = _normalize_unicode(s)
        s = re.sub(r"(?<=\d)\s+(?=\d)", "|", s)
        return re.sub(r"\s+", "", s).lower()

    qc = jats_compact(quote)
    sc = jats_compact(source_text)
    if len(qc) >= 3 and _find_with_numeric_boundary(qc, sc) != -1:
        for sent in re.split(r"(?<=[.!?。！？\n])\s*", source_text):
            if sent.strip() and _find_with_numeric_boundary(qc, jats_compact(sent)) != -1:
                return {"matched": True, "level": "L3_jats_spacing", "snapped_quote": sent.strip()}
        return {"matched": True, "level": "L3_jats_spacing", "snapped_quote": q_norm}

    if "..." in quote or "\u2026" in quote:
        segs = [seg.strip() for seg in re.split(r"\.\.\.|\u2026", quote) if len(seg.strip()) >= 8]
        for seg in sorted(segs, key=len, reverse=True):
            sub = snap_quote_5level(seg, source_text)
            if sub["matched"]:
                return {
                    "matched": True,
                    "level": "L4_ellipsis_anchor",
                    "snapped_quote": sub["snapped_quote"],
                }

    q_nums = extract_numeric_tokens(quote)
    q_words = set(re.findall(r"[A-Za-z0-9_\u4e00-\u9fff]{3,}", q_norm.lower()))
    if q_nums and len(q_words) >= 3:
        best_sent, best_ov = None, 0.0
        for sent in re.split(r"(?<=[.!?。！？\n])\s*", source_text):
            if not sent.strip():
                continue
            s_nums = extract_numeric_tokens(sent)
            if all(n in s_nums for n in q_nums):
                s_words = set(
                    re.findall(r"[A-Za-z0-9_\u4e00-\u9fff]{3,}", _normalize_unicode(sent).lower())
                )
                ov = len(q_words & s_words) / max(1, len(q_words))
                if ov >= 0.5 and ov > best_ov:
                    best_sent, best_ov = sent.strip(), ov
        if best_sent:
            return {"matched": True, "level": "L5_numeric_sentence", "snapped_quote": best_sent}

    return {"matched": False, "level": None, "snapped_quote": None}


_BIN_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
}
_UNARY_OPS = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}


def safe_eval_arithmetic(expr: str) -> float:
    """Safely evaluate basic arithmetic via AST whitelist (explicitly forbids ast.Pow DoS)."""
    tree = ast.parse(expr.strip(), mode="eval")

    def _eval(node):
        if isinstance(node, ast.Expression):
            return _eval(node.body)
        if isinstance(node, ast.Constant) and type(node.value) in (int, float):
            return float(node.value)
        if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY_OPS:
            return _UNARY_OPS[type(node.op)](_eval(node.operand))
        if isinstance(node, ast.BinOp) and type(node.op) in _BIN_OPS:
            return _BIN_OPS[type(node.op)](_eval(node.left), _eval(node.right))
        raise ValueError(f"Disallowed AST node in arithmetic expression: {type(node).__name__}")

    val = _eval(tree)
    if not math.isfinite(val):
        raise ValueError("Arithmetic result is non-finite")
    return val


def required_names(entries):
    """Normalize both string paths and path descriptors from a case."""
    if not isinstance(entries, list):
        return entries
    result = []
    for record in entries:
        if isinstance(record, dict):
            record = (
                record.get("path") or record.get("file") or record.get("name") or record.get("value")
            )
        if isinstance(record, str):
            record = record.strip().replace("\\", "/").removeprefix("/app/output/").removeprefix("./")
        result.append(record)
    return result


def run_checked(args, execute):
    """Write a source checkpoint, then seal only the files that belong to this run."""
    from pathlib import Path
    import csv

    init = getattr(args, "command", getattr(args, "cmd", None)) == "init"
    strict = bool(getattr(args, "strict", False))
    out = Path(args.output).resolve()
    work = Path(args.work).resolve()
    casepath = Path(args.case).resolve() if args.case else None
    inp = Path(args.input).resolve() if args.input else (casepath.parent if casepath else None)
    if not inp and not init and getattr(args, "spec", None):
        try:
            src = read_json_strict(Path(args.spec)).get("primary_source", {})
            locator = next(
                (
                    v
                    for v in (
                        src.get(k)
                        for k in (
                            "file",
                            "db",
                            "db_file",
                            "database",
                            "path",
                            "abs_path",
                            "absolute_path",
                        )
                    )
                    if v and Path(v).is_file()
                ),
                None,
            )
            if locator and Path(locator).is_file():
                inp = Path(locator).resolve().parent
        except (OSError, ValueError, TypeError, AttributeError):
            pass
    if (
        out == work
        or work.is_relative_to(out)
        or out.is_relative_to(work)
        or (inp and (inp.is_relative_to(out) or inp.is_relative_to(work)))
    ):
        print("Choose distinct, non-overlapping work and output folders outside the source files.")
        return 1
    out.mkdir(exist_ok=True, parents=True)
    work.mkdir(exist_ok=True, parents=True)

    def files(root):
        if not root:
            return {}
        return {
            p.relative_to(root).as_posix(): p
            for p in sorted(root.rglob("*"))
            if p.is_file() and p.resolve().is_relative_to(root) and "__pycache__" not in p.parts
        }

    def stamps():
        return {
            k: sha256_file(v)
            for k, v in files(inp).items()
            if not (v.is_relative_to(work) or v.is_relative_to(out))
        }

    def stamp(p):
        stat = p.stat()
        return (stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)

    marker = work / "source-snapshot.json"
    manifest = out / "run-manifest.json"
    state = out / "validation.json"
    result = out / "result.json"
    old_files = {n: stamp(p) for n, p in files(out).items()}
    prior = {}
    if manifest.is_file():
        try:
            candidate = read_json_strict(manifest)
            if isinstance(candidate, dict):
                prior = candidate
        except (OSError, ValueError):
            pass

    def previous_names(key, default=()):
        names = prior.get(key, default)
        return (
            {name for name in names if isinstance(name, str)}
            if isinstance(names, (list, dict, tuple))
            else set()
        )

    generated = previous_names("generated", prior.get("outputs", {})) | previous_names(
        "previous_generated"
    )
    for key in ("provided", "provided_for"):
        if not isinstance(prior.get(key), dict):
            prior[key] = {}
    excluded = [v.relative_to(inp).as_posix() for v in (out, work) if inp and v.is_relative_to(inp)]
    case = {}
    inputs = {}
    controls = {}

    def pending(stage):
        write_json_lf(
            manifest,
            dict(
                complete=False,
                stage=stage,
                inputs=inputs,
                outputs={},
                previous_generated=sorted(generated),
                provided=prior.get("provided", {}),
                provided_for=prior.get("provided_for", {}),
                controls=controls,
            ),
        )

    def fail(message):
        print("Review:", message[:700])
        write_json_lf(
            state,
            dict(
                status="FAIL",
                errors=[message],
                warnings=[],
                passed=False,
                valid=False,
                checks={"input_immutability_verified": "WARN"},
            ),
        )
        safe = case if isinstance(case, dict) else {}
        write_json_lf(
            result,
            adapt_result_to_contract(
                {
                    "case_id": safe.get("case_id", "UNKNOWN"),
                    "status": "partial",
                    "summary": message,
                    "exceptions": [message],
                },
                safe,
            ),
        )
        pending("failed")
        return 1

    try:
        if inp and not inp.is_dir():
            return fail("Input directory does not exist")
        if casepath:
            if casepath.is_file():
                case = read_json_strict(casepath)
            else:
                return fail("Missing case file")
        if not isinstance(case, dict):
            return fail("Use a JSON object for the case")
        inputs = stamps()
        for attr in ("case", "spec", "index", "answer_file", "report_template"):
            arg = getattr(args, attr, None)
            if arg and Path(arg).is_file():
                controls[attr] = sha256_file(Path(arg))
        if init:
            pending("initializing")
            rc = execute(args)
            if rc:
                return fail("The input inventory was not completed.")
            if inputs != stamps():
                return fail("The sources changed during inventory. Run init again.")
            material_index = work / "material-index.json"
            write_json_lf(
                marker,
                dict(
                    files=inputs,
                    case_id=case.get("case_id"),
                    case_sha256=controls.get("case"),
                    index_sha256=sha256_file(material_index) if material_index.is_file() else None,
                ),
            )
            if state.is_file():
                write_json_lf(
                    state, dict(status="INIT", passed=False, valid=False, warnings=[], errors=[])
                )
            pending("initialized")
            return 0
        pending("building")
        before = {}
        if marker.is_file():
            before = read_json_strict(marker)
            delta = [
                f for f in set(inputs) | set(before["files"]) if inputs.get(f) != before["files"].get(f)
            ]
            if (
                getattr(args, "index", None)
                and before.get("index_sha256")
                and before["index_sha256"] != controls.get("index")
            ):
                return fail("The material index changed. Refresh init and use the current index.")
            if (
                delta
                or before.get("case_id") != case.get("case_id")
                or (before.get("case_sha256") and before.get("case_sha256") != controls.get("case"))
            ):
                fail("Refresh init after input changes: " + ", ".join(sorted(delta)[:8]))
                return int(strict)
        spec = read_json_strict(Path(args.spec)) if getattr(args, "spec", None) else {}
        if not isinstance(spec, dict):
            return fail("Use a JSON object for the task specification")
        rc = execute(args)
        if not state.is_file() or stamp(state) == old_files.get("validation.json"):
            return fail("The run ended before validation was saved.")
        if not result.is_file() or stamp(result) == old_files.get("result.json"):
            return fail("No current result.json was produced.")
        val = read_json_strict(state)
        produced = {
            n: p
            for n, p in files(out).items()
            if n != "run-manifest.json" and old_files.get(n) != stamp(p)
        }
        generated_now = set(produced) | {"verify_delivery.py"}
        errs = []
        payload = read_json_strict(result)
        if case.get("case_id") and payload.get("case_id") and payload["case_id"] != case["case_id"]:
            errs.append("The result case_id differs from the task")
        if case.get("case_id") and spec.get("case_id") and spec["case_id"] != case["case_id"]:
            binding = val.get("plan_binding", {})
            if not (
                before.get("index_sha256")
                and binding.get("from") == spec["case_id"]
                and binding.get("to") == case["case_id"]
                and binding.get("verified") is True
            ):
                errs.append("The specification and case have different case_id values")
        if stamps() != inputs:
            errs.append("The source files changed during this run. Refresh init.")
        for attr, initial in controls.items():
            if (
                not Path(getattr(args, attr)).is_file()
                or sha256_file(Path(getattr(args, attr))) != initial
            ):
                errs.append(f"The {attr} changed during execution")
        schema = case.get("output_contract", {})
        required = (
            required_names(
                schema.get("required_files", extract_contract_schema(case).get("required_files", []))
            )
            if isinstance(schema, dict)
            else []
        )
        if not isinstance(required, list):
            errs.append("required_files should be a list")
            required = []
        # Hand-authored attachments are included only if the current task declares them.
        supplied = set()
        for key in ("provided_files", "delivered_figures"):
            entries = spec.get(key, [])
            if isinstance(entries, list):
                supplied.update(v for v in entries if isinstance(v, str))
        for chart in spec.get("charts", []) or []:
            if isinstance(chart, dict) and chart.get("chart_type") == "passthrough":
                supplied.update(x for x in chart.get("passthrough_files", []) if isinstance(x, str))
        provided = {}
        import hashlib, json

        context = hashlib.sha256(
            json.dumps([inputs, controls.get("case"), controls.get("spec")], sort_keys=True).encode()
        ).hexdigest()
        prior_context = prior.get("provided_for", {})
        for name in dict.fromkeys(
            str(x) if x is not None else "" for x in [*required, *sorted(supplied)]
        ):
            if name in {"verify_delivery.py", "run-manifest.json"}:
                continue
            path = (out / name).resolve()
            if (
                not name
                or not path.is_relative_to(out)
                or path == out
                or Path(name).is_absolute()
                or ".." in Path(name).parts
            ):
                errs.append("Review required output path " + repr(name))
                continue
            if path.is_dir() and any(
                k.startswith(name.rstrip("/") + "/") and p.stat().st_size for k, p in produced.items()
            ):
                continue
            flagged = any(
                "Missing required output" in str(t) and name in str(t) for t in val.get("warnings", [])
            )
            if not path.is_file() or not path.stat().st_size or flagged:
                errs.append("Missing required output: " + name)
                continue
            if name in produced:
                continue
            digest = sha256_file(path)
            was_provided = prior.get("provided", {}).get(name) == digest
            reserved = (
                name in generated
                or name.startswith(("diag_", "chart_", "cleaned/", "figures/", "correlation-matrix_"))
                or name
                in {
                    "deck_contact_sheet.png",
                    "series_contact_sheet.png",
                    "figure_composite.png",
                    "summary_figure.png",
                    "cleaned_table.csv",
                }
                or (
                    name.lower().endswith((".pptx", ".pdf", ".svg", ".png", ".xlsx"))
                    and name not in supplied
                )
            )
            if reserved or (
                was_provided and prior_context.get(name) != context and name not in supplied
            ):
                errs.append("Missing required output: " + name + " (earlier run)")
                continue
            produced[name] = path
            provided[name] = digest
        if errs:
            val.setdefault("warnings", []).extend(
                msg for msg in errs if not any(msg in str(m) for m in val.get("warnings", []))
            )
            val["passed"] = False
            if "valid" in val:
                val["valid"] = False
            if val.get("status") == "PASS":
                val["status"] = "WARN"
        ok = (
            val.get(
                "passed",
                val.get("valid", val.get("status") not in ("FAIL", "INIT")),
            )
            and not val.get("errors")
            and not rc
        )
        done = bool(ok)
        if not done:
            payload = read_json_strict(result)
            if isinstance(payload, dict) and "status" in payload:
                allowed = parse_status_enum(extract_contract_schema(case))
                partial = map_status_to_enum("partial", allowed) if allowed else "partial"
                if not allowed or partial in allowed:
                    payload["status"] = partial
                write_json_lf(result, payload)
            if not ok:
                val["passed"] = False
                if "valid" in val:
                    val["valid"] = False
                if val.get("status") == "PASS":
                    val["status"] = "FAIL"
                write_json_lf(state, val)
        check = out / "verify_delivery.py"
        write_text_lf(
            check,
            r'''#!/usr/bin/env python3
"""Verify a delivery from two folders, even after moving it."""
import sys
sys.dont_write_bytecode = True
import argparse,hashlib,json,subprocess
from pathlib import Path

def digest(file):
    h=hashlib.sha256()
    with file.open("rb") as f:
        for chunk in iter(lambda:f.read(1048576),b""):h.update(chunk)
    return h.hexdigest()

def read(file):
    def unique(items):
        if len(dict(items))!=len(items):raise ValueError("Repeated JSON key")
        return dict(items)
    return json.loads(file.read_text(encoding="utf8"),object_pairs_hook=unique)

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--output-dir",type=Path,default=Path(__file__).resolve().parent)
    ap.add_argument("--input-dir",type=Path,required=True)
    ap.add_argument("--report",type=Path,help="Save full verification details in the work folder")
    ap.add_argument("--with-domain",action="store_true",help="Run the generated subject checks after checking file hashes")
    args=ap.parse_args()
    errors=[]
    review=False
    detail=""
    try:
        info=read(args.output_dir/"run-manifest.json")
        if info.get("complete") is not True or info.get("stage")!="complete":errors.append("Inspect validation.json for items awaiting review")
        for key,root in [("inputs",args.input_dir),("outputs",args.output_dir)]:
            if not root.is_dir():errors.append("Missing "+key+" folder")
            if not isinstance(info[key],dict):raise ValueError("Missing file index")
            for rel,expected in info[key].items():
                p=(root/rel).resolve()
                if Path(rel).is_absolute() or not p.is_relative_to(root.resolve()) or not p.is_file() or digest(p)!=expected:
                    errors.append(key+" changed or missing: "+rel)
        root=args.input_dir.resolve()
        excluded=[(root/item).resolve() for item in info.get("excluded_input_directories",[])]
        if any(p==root or not p.is_relative_to(root) for p in excluded):
            errors.append("Invalid input subdirectory exclusion")
        if root.is_dir():
            for p in root.rglob("*"):
                if (p.is_file() and "__pycache__" not in p.parts and p.resolve().is_relative_to(root)
                        and not any(p.is_relative_to(skip) for skip in excluded)
                        and p.relative_to(root).as_posix() not in info["inputs"]):
                    errors.append("New input since inventory: "+p.relative_to(root).as_posix())
        if not {"validation.json","result.json","verify_delivery.py"}<=set(info["outputs"]):errors.append("Incomplete output list")
        if (set(info.get("generated",[]))|set(info.get("provided",{})))!=set(info["outputs"]):errors.append("Incomplete generated/provided file list")
        if any(info["outputs"].get(n)!=h for n,h in info.get("provided",{}).items()):errors.append("Changed supplied file")
        val=read(args.output_dir/"validation.json")
        if val.get("errors") or not val.get("passed",val.get("valid",val.get("status") not in ("FAIL","INIT"))):errors.append("Validation is incomplete")
        elif val.get("review_required"):review=True
        payload=read(args.output_dir/"result.json")
        if info.get("case_id") and payload.get("case_id") and payload["case_id"]!=info["case_id"]:errors.append("Case ID mismatch")
        if args.with_domain and not errors:
            name="verify_data_viz.py"
            script=args.output_dir/name
            if name not in info.get("generated",[]) or digest(script)!="__DOMAIN_DIGEST__":
                errors.append("Missing or changed domain verifier: "+name)
            else:
                try:
                    result=subprocess.run([sys.executable,"-I","-B",script]+["--output-dir",args.output_dir,"--input-dir",args.input_dir],
                        capture_output=True,text=True,encoding="utf8",errors="replace",timeout=90)
                    detail=(result.stdout+result.stderr).strip()
                    if result.returncode:errors.append("Domain checks failed: "+detail[:500])
                except subprocess.TimeoutExpired:
                    errors.append("Domain verification timed out")
    except (ValueError,KeyError,TypeError,AttributeError,OSError) as exc:
        errors.append("Unable to validate the package: "+str(exc))
    state="FAIL" if errors else "REVIEW" if review else "PASS"
    if args.report:
        path=args.report.resolve()
        if any(path.is_relative_to(folder.resolve()) for folder in (args.input_dir,args.output_dir)):
            print("Use a report path outside input and output")
            return 1
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_bytes((json.dumps(dict(status=state,errors=errors,domain=detail),ensure_ascii=False,indent=2)+"\n").encode("utf8"))
    if errors:
        print("Verification failed:",len(errors),"issue(s)")
        for msg in errors[:12]:print(" ".join(str(msg).splitlines())[:300])
        return 1
    if review:
        print("REVIEW: readable draft only. Check validation.json before approving the content.")
    else:
        print("Verified",len(info["inputs"]),"inputs and",len(info["outputs"]),"outputs")
    return 0
if __name__=="__main__":raise SystemExit(main())
'''.replace("__DOMAIN_DIGEST__", sha256_file(produced["verify_data_viz.py"]) if "verify_data_viz.py" in produced else "missing"),
        )
        produced.update({"result.json": result, "validation.json": state, "verify_delivery.py": check})
        data = {n: sha256_file(p) for n, p in sorted(produced.items()) if p.is_file()}
        sealed = out / "delivery-hashes.json"
        if "delivery-hashes.json" in produced and sealed.is_file():
            hashes = read_json_strict(sealed)
            for filename in ("result.json", "validation.json"):
                if filename in hashes:
                    hashes[filename] = data[filename]
            write_json_lf(sealed, hashes)
            data["delivery-hashes.json"] = sha256_file(sealed)
        payload = read_json_strict(result)
        write_json_lf(
            manifest,
            dict(
                case_id=case.get("case_id") or payload.get("case_id"),
                complete=done,
                stage="complete" if done else "review",
                inputs=inputs,
                excluded_input_directories=excluded,
                controls=controls,
                outputs=data,
                generated=sorted(generated_now),
                previous_generated=sorted((generated - generated_now) & set(old_files)),
                provided=provided,
                provided_for={k: context for k in provided},
            ),
        )
        if errs:
            print("Delivery review:", errs[:4])
        if not done and strict:
            return 1
        return int(rc or 0)
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
        IndexError,
        ArithmeticError,
        RuntimeError,
        csv.Error,
    ) as exc:
        return fail(type(exc).__name__ + ": " + str(exc))
