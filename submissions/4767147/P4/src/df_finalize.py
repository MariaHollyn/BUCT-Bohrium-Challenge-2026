#!/usr/bin/env python3
"""Assemble result.json: case_id, every output_contract field, provenance,
limits and change records."""
from __future__ import annotations

import re


def contract_fields(case: dict) -> list[dict]:
    """Collect declared output fields from flexible case.json shapes."""
    fields: list[dict] = []
    seen = set()
    candidates = []
    for key in ("output_contract", "outputs", "deliverables", "expected_outputs", "output_schema"):
        if isinstance(case, dict) and key in case:
            candidates.append((key, case[key]))

    def add(name: str, source: str, spec=None):
        name = str(name).strip()
        if not name or name in seen:
            return
        seen.add(name)
        entry = {"field": name, "source": source, "required": True}
        if isinstance(spec, dict):
            for key in ("type", "description", "format", "required", "path", "filename"):
                if key in spec:
                    entry[key] = spec[key]
            if spec.get("required") is False:
                entry["required"] = False
        elif isinstance(spec, str) and spec and spec != name:
            entry["description"] = spec[:300]
        fields.append(entry)

    for source, value in candidates:
        if isinstance(value,dict) and isinstance(value.get('properties'),dict):
            for key in value.get('required',[]):
                add(key,source,value['properties'].get(key))
            value=value['properties']
        elif isinstance(value,dict) and isinstance(value.get('fields'),(dict,list)):
            value=value['fields']
        if isinstance(value, dict):
            for name, spec in value.items():
                add(name, source, spec)
        elif isinstance(value, list):
            for item in value:
                if isinstance(item, str):
                    add(item, source)
                elif isinstance(item, dict):
                    name = item.get("field") or item.get("name") or item.get("id") or item.get("key") or item.get("path")
                    add(name or "unnamed", source, item)
        elif isinstance(value, str):
            for token in re.split(r"[,;\n]+", value):
                add(token.strip(), source)
    return fields


ROLE_PATTERNS = [
    ("pptx", ("pptx", "deck", "presentation", "slides", "editable", "演示", "slide_file", "office")),
    ("pdf", ("pdf", "export", "rendered", "导出", "render_file")),
    ("preview", ("png", "preview", "image", "thumbnail", "预览")),
    ("evidence", ("evidence", "mapping", "provenance", "source_map", "citation", "证据", "定位")),
    ("verification", ("verification", "verify", "check", "qa", "validation", "校验", "检查")),
    ("notes", ("notes", "speaker", "讲稿", "备注")),
    ("limitations", ("limitation", "uncertainty", "risk", "限制", "不确定")),
    ("changes", ("change", "changelog", "diff", "变更")),
    ("sources", ("source", "input", "fingerprint", "来源")),
    ("coverage", ("coverage", "omission", "outline", "page_type", "覆盖", "省略")),
    ("template", ("template", "layout", "master", "inheritance", "母版", "版式")),
    ("fonts", ("font", "font_fallback", "字体")),
    ("slide_count", ("slide_count", "pages", "page_count", "num_slides", "页数")),
    ("language", ("language", "lang", "语言")),
    ("title", ("title", "deck_title", "标题")),
    ("status", ("status", "state", "状态")),
    ("case_id", ("case_id", "caseid", "id")),
]


def _role_for(field: str) -> str | None:
    key = field.lower()
    for role, patterns in ROLE_PATTERNS:
        if key == role or key in patterns:
            return role
    for role, patterns in ROLE_PATTERNS:
        if any(pattern != "id" and pattern in key for pattern in patterns):
            return role
    return None


def _value_for(role: str | None, field: str, context: dict):
    artifacts = context["artifacts"]
    plan = context["plan"]
    verification = context["verification"]
    render = context["render"]
    changes = context["changes"]
    limits = context["limits"]
    digest = context["digest"]
    profile = context["template_profile"]
    if role == "pptx":
        return {"path": artifacts.get("pptx"), "slide_count": context["slide_count"],
                "editable": bool(artifacts.get("pptx")), "format": "pptx"}
    if role == "pdf":
        return {"path": artifacts.get("pdf"), "status": render.get("status"),
                "pages": (render.get("comparison") or {}).get("pdf_pages")}
    if role == "preview":
        return {"directory": artifacts.get("preview_dir"), "files": artifacts.get("png", []),
                "status": render.get("status"), "png_backend": render.get("png_backend")}
    if role == "evidence":
        return {"path": artifacts.get("evidence_map"),
                "slides": len([s for s in plan.get("slides", []) if not s.get("omit")]),
                "sources_located": len(context["sources"])}
    if role == "verification":
        return {"path": artifacts.get("verification"), "status": verification.get("status"),
                "summary": verification.get("summary")}
    if role == "notes":
        return {"embedded_in_pptx": bool(context.get("slides_with_notes")),
                "slides_with_notes": context.get("slides_with_notes", 0),
                "evidence_appended": bool(context.get("slides_with_notes")) and not
                any(c["category"] == "notes" and c["severity"] == "fail" for c in verification.get("checks", []))}
    if role == "limitations":
        return limits
    if role == "changes":
        return changes
    if role == "sources":
        return context["sources"]
    if role == "coverage":
        return {"coverage": plan.get("coverage"), "omissions": plan.get("omissions", [])[:40]}
    if role == "template":
        return {"template": profile.get("file", {}).get("name"),
                "layouts": len(profile.get("layouts", [])),
                "inheritance": verification.get("inheritance"),
                "role_map": {k: v.get("layout_name") for k, v in profile.get("role_map", {}).items()}}
    if role == "fonts":
        return {"theme_fonts": profile.get("theme", {}).get("fonts"),
                "availability": {k: v.get("available") for k, v in (profile.get("fonts", {}).get("theme") or {}).items()},
                "pdf_fonts": (render.get("comparison") or {}).get("fonts_in_pdf"),
                "theme_fonts_not_found_in_pdf": (render.get("comparison") or {}).get("theme_fonts_not_found_in_pdf")}
    if role == "slide_count":
        return context["slide_count"]
    if role == "language":
        return plan.get("language") or digest.get("language")
    if role == "title":
        return plan.get("deck_title")
    if role == "status":
        return context["status"]
    if role == "case_id":
        return context["case_id"]
    return {"resolved": False, "note": "no semantic mapping for this contract field; see artifacts",
            "artifacts": artifacts}


def build_result(case: dict, case_id: str, plan: dict, digest: dict, profile: dict,
                 build_report: dict, verification: dict, render: dict,
                 artifacts: dict, slide_count: int, status: str) -> dict:
    changes = _changes(plan, digest, profile, build_report, verification, render)
    limits = _limits(plan, digest, profile, build_report, verification, render)
    uncertainty = _uncertainty(plan, build_report, verification, render, digest)
    sources = _sources(digest, plan)
    slides_with_notes = sum(1 for s in verification.get("per_slide", []) if s.get("notes_chars"))
    context = {
        "artifacts": artifacts, "plan": plan, "verification": verification,
        "render": render, "changes": changes, "limits": limits,
        "uncertainty": uncertainty, "digest": digest, "template_profile": profile,
        "sources": sources, "slide_count": slide_count, "status": status,
        "case_id": case_id, "slides_with_notes": slides_with_notes,
    }
    fields = contract_fields(case)
    contract_values = {}
    contract_coverage = []
    for entry in fields:
        role = _role_for(entry["field"])
        value = _value_for(role, entry["field"], context)
        if entry.get('type') in ('path','file','string') and isinstance(value,dict) and 'path' in value:
            value = value['path']
        if entry.get('type') == 'array' and role=='preview' and isinstance(value,dict):
            value=value.get('files',[])
        contract_values[entry["field"]] = value
        contract_coverage.append({
            "field": entry["field"], "source": entry.get("source"),
            "required": entry.get("required", True),
            "resolved": not (isinstance(value, dict) and value.get("resolved") is False),
            "mapping": role or "unmapped",
        })

    result = {
        "case_id": case_id,
        "schema": "deckforge.result/1",
        "status": status,
        "summary": {
            "deck_title": plan.get("deck_title"),
            "slides": slide_count,
            "language": plan.get("language") or digest.get("language"),
            "page_types": (plan.get("coverage") or {}).get("page_types", []),
            "verification": verification.get("status"),
            "render": render.get("status"),
            "figures": (build_report.get("totals") or {}).get("figures_placed", 0),
            "charts": (build_report.get("totals") or {}).get("charts_placed", 0),
            "tables": (build_report.get("totals") or {}).get("tables_placed", 0),
        },
        "artifacts": artifacts,
        "sources": sources,
        "source_index": {
            "documents": digest.get("documents", []),
            "files": [{"name": f.get("name"), "sha256": f.get("sha256"), "size": f.get("size")}
                      for f in digest.get("files", [])],
            "figures": [{"label": f.get("label"), "caption": (f.get("caption") or "")[:160],
                         "source": f.get("source"), "locator": f.get("locator")}
                        for f in digest.get("figures", [])][:80],
        },
        "coverage": plan.get("coverage"),
        "omissions": plan.get("omissions", []),
        "migration": plan.get("migration_map", []),
        "template_inheritance": verification.get("inheritance"),
        "checks": verification.get("summary"),
        "changes": changes,
        "limits": limits,
        "uncertainty": uncertainty,
        "output_contract_coverage": contract_coverage,
        "unresolved_contract_fields": [c["field"] for c in contract_coverage if not c["resolved"]],
    }
    # Declared fields are placed at the top level so any consumer can read them.
    for name, value in contract_values.items():
        result.setdefault(name, value)
    if result['unresolved_contract_fields'] and str(result['status']).startswith('complete'):
        result['status']='partial'
    return result


def _sources(digest: dict, plan: dict) -> list[dict]:
    locators: dict[str, list[str]] = {}
    for unit in digest.get("units", []):
        source = unit.get("source") or "?"
        locators.setdefault(source, [])
        if unit.get("locator") and unit["locator"] not in locators[source]:
            locators[source].append(unit["locator"])
    for slide in plan.get("slides", []):
        for evidence in slide.get("evidence", []):
            source = evidence.get("source") or "?"
            locators.setdefault(source, [])
            if evidence.get("locator") and evidence["locator"] not in locators[source]:
                locators[source].append(evidence["locator"])
    result = []
    for item in digest.get("files", []):
        result.append({"name": item.get("name"), "sha256": item.get("sha256"),
                       "size": item.get("size"),
                       "locators_used": locators.get(item.get("name"), [])[:40]})
    for name, used in locators.items():
        if name and name not in {r["name"] for r in result}:
            result.append({"name": name, "sha256": None, "size": None,
                           "locators_used": used[:40]})
    return result


def _changes(plan: dict, digest: dict, profile: dict, build_report: dict,
             verification: dict, render: dict) -> list[dict]:
    changes = []
    if digest.get("old_deck") and build_report.get("slides"):
        changes.append({"kind": "migration",
                        "detail": f"starting deck {digest['old_deck'].get('file', {}).get('name')} "
                                  f"({digest['old_deck'].get('slide_count')} slides) migrated into the template"})
    if build_report.get("slides"):
        changes.append({"kind": "template_applied",
                        "detail": f"template {profile.get('file', {}).get('name')} with "
                                  f"{len(profile.get('layouts', []))} layouts; "
                                  f"{build_report.get('removed_template_slides', 0)} template slide(s) removed"})
    for deviation in build_report.get("deviations", [])[:60]:
        changes.append({"kind": "deviation", "slide": deviation.get("slide"),
                        "detail": deviation.get("kind"),
                        "data": {k: v for k, v in deviation.items() if k not in ("slide", "kind")}})
    for item in plan.get("omissions", [])[:40]:
        changes.append({"kind": "omission", "detail": item.get("item"),
                        "reason": item.get("reason"), "preserved_in": item.get("preserved_in")})
    return changes


def _limits(plan: dict, digest: dict, profile: dict, build_report: dict,
            verification: dict, render: dict) -> list[dict]:
    limits = []
    if not (plan.get("draft_meta") or {}).get("reviewed"):
        limits.append({"kind": "draft", "detail": "Unreviewed plan: verify claims, sources, timing and omissions before delivery."})
    if render.get("status") != "rendered":
        limits.append({"kind": "render",
                       "detail": "no real PDF/PNG render was produced by the CLI renderer",
                       "reason": render.get("warnings", ["renderer unavailable"])[:2],
                       "mitigation": "run in an environment with LibreOffice, or render the delivered pptx "
                                     "with a host document_render tool and record the preview paths"})
    comparison = render.get("comparison") or {}
    if render.get("status") == "rendered" and not comparison.get("consistent"):
        limits.append({"kind": "render", "detail": "PDF comparison unavailable or inconsistent; inspect pages before delivery."})
    if render.get("status") == "rendered" and len(render.get("png", [])) != len(verification.get("per_slide", [])):
        limits.append({"kind": "render", "detail": "Missing or incomplete PNG previews."})
    if comparison and not comparison.get("page_count_matches", True):
        limits.append({"kind": "render", "detail": "PDF page count differs from pptx slide count"})
    if comparison.get("theme_fonts_not_found_in_pdf"):
        limits.append({"kind": "fonts",
                       "detail": "theme fonts not found in the PDF font list",
                       "fonts": comparison["theme_fonts_not_found_in_pdf"],
                       "reason": "renderer may substitute fonts; template fonts may be absent on this host"})
    if profile.get("warnings"):
        limits.extend({"kind": "template", "detail": warning} for warning in profile["warnings"][:10])
    for warning in digest.get("warnings", [])[:10]:
        limits.append({"kind": "source", "detail": f"{warning.get('source')}: {warning.get('issue')}"})
    for slide in build_report.get("slides", []):
        if slide.get("omitted"):
            continue
        for figure in slide.get("figures", []):
            if figure.get("status") == "missing":
                limits.append({"kind": "figure", "slide": slide.get("plan_id"),
                               "detail": f"figure source missing: {figure.get('path')}"})
        for deviation in slide.get("deviations", []):
            limits.append({"kind": "layout", "slide": slide.get("plan_id"),
                           "detail": deviation.get("kind"),
                           "reason": deviation.get("reason")})
    if verification.get("status") == "fail":
        limits.append({"kind": "verification", "detail": "verification reported failures",
                       "checks": [c["message"] for c in verification.get("checks", [])
                                  if c["severity"] == "fail"][:10]})
    if not limits:
        limits.append({"kind": "general",
                       "detail": "no blocking limitation; text fitting is an estimate and rendered "
                                 "output should still be inspected"})
    return limits


def _uncertainty(plan: dict, build_report: dict, verification: dict,
                 render: dict, digest: dict) -> list[dict]:
    items = list(plan.get('review_limits',[]))
    for check in verification.get("checks", []):
        if check["severity"] in ("warn", "fail") and check["category"] in (
                "numbers", "aspect", "overlap", "overflow", "contrast", "figures", "coverage"):
            items.append({"category": check["category"], "slide": check.get("slide"),
                          "detail": check["message"]})
    for deviation in build_report.get("deviations", [])[:30]:
        items.append({"category": "build_deviation", "slide": deviation.get("slide"),
                      "detail": deviation.get("kind")})
    if render.get("status") != "rendered":
        items.append({"category": "render", "detail": "visual output not verified by a real render"})
    seen = set()
    unique = []
    for item in items:
        key = (item["category"], item.get("slide"), item["detail"])
        if key not in seen:
            seen.add(key)
            unique.append(item)
    return unique[:60]
