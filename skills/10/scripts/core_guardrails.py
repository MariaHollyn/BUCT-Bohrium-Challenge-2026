#!/usr/bin/env python3
"""Read UTF-8 inputs, adapt output fields to the case, and validate the saved result."""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import contextlib
import hashlib
import json
import math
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
    if isinstance(case_obj.get("output_contract"), list):
        return {k: {} for k in case_obj["output_contract"] if isinstance(k, str)}
    if "case_id" in case_obj and not any(k in case_obj for k in SCHEMA_WRAPPER_KEYS):
        return {}
    cur: Any = case_obj
    for key in SCHEMA_WRAPPER_KEYS:
        if isinstance(cur, dict) and isinstance(cur.get(key), dict):
            cur = cur[key]
    if isinstance(cur, dict) and isinstance(cur.get("required_fields"), list):
        fields = {k: {} for k in cur["required_fields"]}
        if cur.get("status_enum"):
            fields["status"] = {"type": "string", "enum": cur["status_enum"]}
        return {"properties": fields, "required": cur["required_fields"]}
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
        "partial": ["partial", "partially_completed", "incomplete", "needs_review", "failed", "error"],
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
    for cand in synonyms.get("answered" if desired == "completed" else desired, [desired]):
        if cand in allowed:
            return cand
    return desired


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
                out[k] = (
                    [] if t0 == "array" else ({} if t0 == "object" else ("" if t0 == "string" else None))
                )
        if contract.get("additionalProperties") is False:
            allowed_keys = set(props.keys()) | ({"case_id"} if "case_id" in case_obj else set())
            extras = {k: out.pop(k) for k in list(out.keys()) if k not in allowed_keys}
            if extras and "result" in out and isinstance(out["result"], dict):
                r_sub = props.get("result")
                if not (isinstance(r_sub, dict) and r_sub.get("additionalProperties") is False):
                    out["result"].setdefault("_extended_metadata", extras)
    else:
        for k in contract:
            if k not in CONTRACT_METADATA_KEYS and k not in out:
                kl = k.lower()
                if kl in ("summary", "answer", "explanation", "report", "note"):
                    r_obj = out.get("result")
                    out[k] = str(r_obj.get("answer_markdown") or "") if isinstance(r_obj, dict) else ""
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
                    out[k] = list(r_obj.get("artifacts") or []) if isinstance(r_obj, dict) else []
                elif kl in ("change_log", "changes", "change_records"):
                    r_obj = out.get("result")
                    out[k] = list(r_obj.get("change_log") or []) if isinstance(r_obj, dict) else []
                elif kl in ("uncertainty", "limitations", "gaps"):
                    out[k] = out.get("uncertainties") if "uncertainties" in out else {}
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
        if t in ("string", "path") and isinstance(val, str):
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
    if isinstance(cur, dict) and isinstance(cur.get("required_fields"), list):
        fields = {k: {} for k in cur["required_fields"]}
        if cur.get("status_enum"):
            fields["status"] = {"type": "string", "enum": cur["status_enum"]}
        return {"properties": fields, "required": cur["required_fields"]}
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
