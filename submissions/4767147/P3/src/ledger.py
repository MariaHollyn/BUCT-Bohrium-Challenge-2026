#!/usr/bin/env python3
"""Append-only evidence ledger for multi-step scientific data analysis.

Standard library only. Every record is one JSON object on one line:

    {"step_id": "s03", "step_type": "tool_call", "timestamp": "2026-...Z",
     "tool_call_id": "tc-...", "body": {...}}

`tool_call` and `tool_result` records are emitted in pairs that share one
`tool_call_id`, so a reader can reconstruct what was asked and what actually
came back. `artifact` records pin files by sha256 so a later reader can prove a
figure or table is the one the report was computed from.

Design rules:
  * timestamps are taken when the event is recorded; nothing is back-filled;
  * paths are stored relative to the run directory, never absolute;
  * the ledger is append-only; sealing writes a trailing record with the
    sha256 of result.json, not a rewrite of history.
"""
from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

SCHEMA_VERSION = "1.2"
LEDGER_NAME = "run_ledger.jsonl"
RESULT_NAME = "result.json"
SEAL_NAME = "ledger_seal.json"

# Windows drive prefix, UNC prefix and POSIX absolute paths. Used only to make
# sure evidence always points at a relative, portable location.
_ABS_PATTERNS = (
    re.compile(r"[A-Za-z]:[\\/]"),
    re.compile(r"\\\\[A-Za-z0-9_.-]+\\"),
    re.compile(r"(?<![\w.])\/(?:home|Users|tmp|var|mnt|app)\/"),
)


def utc_now() -> str:
    """ISO-8601 UTC timestamp with a trailing Z."""
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def new_id(prefix: str, n: int = 12) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:n]}"


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: str | os.PathLike, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(chunk), b""):
            h.update(block)
    return h.hexdigest()


def file_facts(path: str | os.PathLike, root: str | os.PathLike | None = None) -> dict:
    """Portable fingerprint of a file: relative path, size, sha256."""
    p = Path(path)
    facts: dict = {"path": portable_path(p, root), "bytes": None, "sha256": None}
    if p.is_file():
        facts["bytes"] = p.stat().st_size
        facts["sha256"] = sha256_file(p)
    else:
        facts["status"] = "missing"
    return facts


def portable_path(path: str | os.PathLike, root: str | os.PathLike | None = None) -> str:
    """Return a forward-slash path relative to root (or just the name)."""
    p = Path(path)
    if root is not None:
        try:
            return p.resolve().relative_to(Path(root).resolve()).as_posix()
        except (OSError, ValueError):
            pass
    return p.name


def canonical_json(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def digest_obj(obj) -> str:
    return hashlib.sha256(canonical_json(obj).encode("utf-8")).hexdigest()


def round_floats(obj, digits: int = 10):
    """Make numeric output stable and JSON-friendly without losing meaning."""
    if isinstance(obj, float):
        if obj != obj or obj in (float("inf"), float("-inf")):
            return None if obj != obj else str(obj)
        return round(obj, digits)
    if isinstance(obj, dict):
        return {k: round_floats(v, digits) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [round_floats(v, digits) for v in obj]
    return obj


def looks_absolute(text: str) -> bool:
    return any(pat.search(text) for pat in _ABS_PATTERNS)


def environment_facts() -> dict:
    """What the analysis actually ran on. Recorded, never guessed."""
    facts: dict = {
        "python_version": platform.python_version(),
        "python_implementation": platform.python_implementation(),
        "system": platform.system(),
        "machine": platform.machine(),
        "recorded_at": utc_now(),
    }
    for module in ("numpy", "scipy", "pandas", "matplotlib"):
        try:
            mod = __import__(module)
            facts[f"{module}_version"] = getattr(mod, "__version__", "unknown")
        except Exception:
            facts[f"{module}_version"] = None
    return facts


class Ledger:
    """Append-only ledger writer bound to one run directory."""

    def __init__(self, workdir: str | os.PathLike, run_id: str | None = None):
        self.workdir = Path(workdir).resolve()
        self.workdir.mkdir(parents=True, exist_ok=True)
        self.run_id = run_id or new_id("run")
        self.path = self.workdir / LEDGER_NAME
        self._count = 0
        self._ids: set[str] = set()
        self.event("s00", "run_started", {
            "run_id": self.run_id,
            "schema_version": SCHEMA_VERSION,
            "environment": environment_facts(),
            "note": "ledger records are appended as steps run; timestamps are real",
        })

    # -- low level ---------------------------------------------------------
    def _scrub(self, payload) -> str:
        text = json.dumps(payload, ensure_ascii=False, default=str)
        return text.replace(str(self.workdir), "<workdir>").replace(
            str(self.workdir).replace("\\", "/"), "<workdir>"
        )

    def _append(self, record: dict) -> dict:
        line = self._scrub(record)
        with open(self.path, "a", encoding="utf-8", newline="\n") as fh:
            fh.write(line + "\n")
        self._count += 1
        return record

    # -- public API --------------------------------------------------------
    def event(self, step_id: str, step_type: str, body: dict, tool_call_id: str | None = None) -> dict:
        """Record one step-level event (observation, decision, status, ...)."""
        rec = {"step_id": step_id, "step_type": step_type, "timestamp": utc_now(), "body": body}
        if tool_call_id:
            rec["tool_call_id"] = tool_call_id
        return self._append(rec)

    def artifact(self, step_id: str, path: str | os.PathLike, extra: dict | None = None) -> dict:
        facts = file_facts(path, self.workdir)
        body = {"artifact": facts}
        if extra:
            body.update(extra)
        return self.event(step_id, "artifact", body)

    def step(self, step_id: str, step_type: str, status: str, **body) -> dict:
        payload = {"status": status, "step_type": step_type}
        payload.update(body)
        return self.event(step_id, "step_status", payload)

    def begin_call(self, step_id: str, tool: str, command: str | None = None, **body) -> str:
        """Record the intent of a tool call and return its pairing id."""
        call_id = new_id("tc")
        payload = {"tool": tool, "status": "requested", "started_at": utc_now()}
        if command is not None:
            payload["command"] = command
        payload.update(body)
        self.event(step_id, "tool_call", payload, tool_call_id=call_id)
        self._ids.add(call_id)
        return call_id

    def end_call(self, step_id: str, call_id: str, outcome: str, **body) -> dict:
        payload = {"status": outcome, "finished_at": utc_now()}
        payload.update(body)
        return self.event(step_id, "tool_result", payload, tool_call_id=call_id)

    def seal(self, result: dict, extra: dict | None = None) -> dict:
        """Write the seal record (hashes of the ledger and of result.json)."""
        result_bytes = canonical_json(round_floats(result)).encode("utf-8")
        seal = {
            "run_id": self.run_id,
            "schema_version": SCHEMA_VERSION,
            "sealed_at": utc_now(),
            "event_count": self._count + 1,
            "ledger_sha256": sha256_file(self.path) if self.path.is_file() else None,
            "result_sha256": sha256_bytes(result_bytes),
            "tool_call_ids": sorted(self._ids),
        }
        if extra:
            seal.update(extra)
        self._append({"step_id": "s99", "step_type": "seal", "timestamp": seal["sealed_at"], "body": seal})
        with open(self.workdir / SEAL_NAME, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(seal, fh, ensure_ascii=False, indent=2, sort_keys=True)
            fh.write("\n")
        return seal

    # -- reading back ------------------------------------------------------
    def records(self) -> list[dict]:
        if not self.path.is_file():
            return []
        out = []
        with open(self.path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line:
                    out.append(json.loads(line))
        return out

    def verify(self) -> dict:
        """Re-read the ledger and check the evidence invariants."""
        records = self.records()
        problems: list[str] = []
        calls: dict[str, dict] = {}
        results: dict[str, dict] = {}
        last_ts = ""
        ids_seen: set[str] = set()
        for rec in records:
            for key in ("step_id", "step_type", "timestamp", "body"):
                if key not in rec:
                    problems.append(f"record missing {key}: {rec.get('step_id')}")
            cid = rec.get("tool_call_id")
            if rec["step_type"] == "tool_call":
                if not cid:
                    problems.append(f"tool_call without id at {rec['timestamp']}")
                elif cid in ids_seen:
                    problems.append(f"duplicate tool_call_id {cid}")
                else:
                    ids_seen.add(cid)
                    calls[cid] = rec
            elif rec["step_type"] == "tool_result":
                if cid not in calls:
                    problems.append(f"tool_result without matching call: {cid}")
                else:
                    results[cid] = rec
            ts = rec.get("timestamp", "")
            if ts and ts < last_ts:
                problems.append(f"timestamp goes backwards at step {rec.get('step_id')}")
            last_ts = max(last_ts, ts or "")
            if looks_absolute(json.dumps(rec, ensure_ascii=False)):
                problems.append(f"absolute path in record at step {rec.get('step_id')}")
        unpaired = sorted(set(calls) - set(results))
        statuses: dict[str, str] = {}
        for rec in records:
            if rec["step_type"] == "step_status":
                statuses[rec["step_id"]] = rec["body"].get("status", "")
        return {
            "records": len(records),
            "tool_calls": len(calls),
            "tool_results": len(results),
            "unpaired_calls": unpaired,
            "step_statuses": statuses,
            "problems": problems,
            "ok": not problems,
        }
