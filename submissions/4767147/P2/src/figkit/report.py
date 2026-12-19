"""Assemble the structured result document (result.json)."""
from __future__ import annotations

import datetime as dt
import os
import platform
import sys

from . import __version__, SKILL_NAME
from .util import sha256_text


def code_fingerprint(src_dir):
    """sha256 over the sorted (relative path, file hash) of the figkit package."""
    import hashlib
    entries = []
    for root, _dirs, files in os.walk(src_dir):
        for f in sorted(files):
            if f.endswith(".py"):
                p = os.path.join(root, f)
                rel = os.path.relpath(p, src_dir).replace(os.sep, "/")
                with open(p, "rb") as fh:
                    entries.append((rel, hashlib.sha256(fh.read()).hexdigest()))
    text = "\n".join(f"{r} {h}" for r, h in sorted(entries))
    return {"sha256": sha256_text(text), "n_files": len(entries),
            "files": [r for r, _h in sorted(entries)]}


def environment_facts(fonts=None):
    from importlib import metadata

    def dist_version(name):
        """Version of an installed distribution without importing it
        (importing numpy just to read its version can be expensive)."""
        try:
            return metadata.version(name)
        except Exception:
            return None

    facts = {
        "python": sys.version.split()[0],
        "implementation": platform.python_implementation(),
        "platform": platform.system(),
        "machine": platform.machine(),
        "figkit_version": __version__,
        "skill": SKILL_NAME,
        "third_party": {},
    }
    facts["third_party"]["Pillow"] = dist_version("pillow")
    facts["third_party"]["numpy"] = dist_version("numpy")
    facts["third_party"]["pandas"] = dist_version("pandas")
    facts["matplotlib"] = "not required and not used"
    if fonts is not None:
        d = fonts.as_dict()
        facts["fonts"] = {k: (os.path.basename(v) if isinstance(v, str) else v)
                          for k, v in d.items()}
        facts["fonts"]["note"] = ("full paths are machine specific and intentionally omitted; "
                                  "set FIGKIT_FONT_DIR to override the search path")
    return facts


def build_result(*, case_id, status, plan, figures, inputs, environment, commands,
                 uncertainty, changes, contract=None, issues=None, started_at=None,
                 notes=None):
    """One structured result with the platform contract fields echoed back."""
    now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()
    result = {
        "case_id": case_id,
        "task": "scientific data visualisation - publication-grade figures",
        "skill": {"name": SKILL_NAME, "version": __version__},
        "status": status,          # ok | partial | failed
        "started_at": started_at,
        "finished_at": now,
        "inputs": inputs,
        "plan": plan,
        "figures": figures,
        "environment": environment,
        "commands": commands,
        "uncertainty": uncertainty,
        "changes": changes,
        "issues": issues or [],
        "notes": notes or [],
    }
    if contract is not None:
        result["output_contract"] = contract
        for name, val in contract.items():
            if name != '__unfilled_fields': result.setdefault(name,val)
        if contract.get('__unfilled_fields') and result['status']=='ok':
            result['status']='partial'
            result['uncertainty'].append('Resolve remaining contract fields from the actual materials before delivery.')
            if isinstance(result.get('summary'),dict): result['summary']['status']='partial'
    return result


def contract_echo(contracts, produced):
    """Fill the platform's output contract, marking anything unknown honestly.

    ``contracts`` is whatever was found in case.json; ``produced`` maps
    field names to values we can actually provide.
    """
    if not contracts:
        return None
    fields = []

    def collect(spec):
        if isinstance(spec, dict):
            if "properties" in spec and isinstance(spec["properties"], dict):
                for k, v in spec["properties"].items():
                    fields.append((k, v))
            elif "fields" in spec and isinstance(spec["fields"], list):
                for f in spec["fields"]:
                    if isinstance(f, dict) and "name" in f:
                        fields.append((f["name"], f))
                    elif isinstance(f, str):
                        fields.append((f, {}))
            else:
                for k, v in spec.items():
                    if k not in ("type", "required"):
                        fields.append((k, v))
        elif isinstance(spec, list):
            for s in spec:
                if isinstance(s,str): fields.append((s,{}))
                elif isinstance(s,dict) and 'name' in s: fields.append((s['name'],s))
                else: collect(s)

    for c in contracts:
        collect(c)
    out = {}
    missing = []
    for name, desc in fields:
        if name in produced:
            out[name] = produced[name]
        else:
            out[name] = None
            missing.append({"field": name, "reason": "not produced by this run",
                            "schema_hint": desc if isinstance(desc, (str, dict)) else None})
    if missing:
        out.setdefault("__unfilled_fields", []).extend(missing)
    return out
