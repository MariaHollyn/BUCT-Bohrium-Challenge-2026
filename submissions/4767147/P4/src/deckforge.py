#!/usr/bin/env python3
"""DeckForge CLI: academic deck template adaptation end to end.

Subcommands: profile, digest, draft, plan-check, build, verify, render,
finalize, run.  ``run`` chains everything for one case directory.
"""
from __future__ import annotations

import argparse
import json
import sys
import traceback
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from df_build import build_deck  # noqa: E402
from df_common import ensure_dir, load_json, read_text_file, save_json  # noqa: E402
from df_finalize import build_result  # noqa: E402
from df_plan import (  # noqa: E402
    draft_from_deck, draft_from_source, finalize_plan, validate_plan,
)
from df_render import render_deck  # noqa: E402
from df_source import (  # noqa: E402
    build_source_digest, choose_template_and_deck, discover_inputs,
    parse_task_constraints,
)
from df_template import profile_template, summarize_template, type_ladder  # noqa: E402
from df_verify import verify_deck  # noqa: E402


def _stdout_utf8() -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


def _case_id(case: dict, case_path: Path) -> str:
    if isinstance(case, dict):
        for key in ("case_id", "caseId"):
            if isinstance(case.get(key), str) and case[key].strip():
                return case[key].strip()
        nested = case.get("case")
        if isinstance(nested, dict) and nested.get("id"):
            return str(nested["id"])
        if case.get("id") is not None:
            return str(case["id"])
    return case_path.stem or "case"


def _guess_title(digest: dict, case_id: str) -> str:
    old = digest.get("old_deck") or {}
    for slide in old.get("slides") or []:
        if slide.get("title"):
            return slide["title"]
    for unit in digest.get("units") or []:
        heading = (unit.get("heading") or "").strip()
        if heading and heading != "(preamble)":
            return heading
    for document in digest.get("documents") or []:
        for heading in (document.get("headings") or [])[:1]:
            if heading.get("heading"):
                return heading["heading"]
    return case_id


def _constraints_from_case(case: dict, task_constraints: dict) -> dict:
    result = dict(task_constraints)

    def walk(obj):
        if isinstance(obj, dict):
            for key, value in obj.items():
                low = key.lower()
                if isinstance(value, (str, int, float)) and not isinstance(value, bool):
                    if "audience" in low or "听众" in low:
                        result.setdefault("audience", value)
                    elif ("slide" in low or "page" in low) and \
                            ("count" in low or "limit" in low or "budget" in low) and \
                            isinstance(value, int) and not result.get("slide_count"):
                        result["slide_count"] = value
                    elif ("duration" in low or "minute" in low or "时长" in low) and \
                            isinstance(value, int) and not result.get("duration_min"):
                        result["duration_min"] = value
                    elif low in ("language", "lang") and not result.get("language"):
                        result["language"] = value
                walk(value)
        elif isinstance(obj, list):
            for value in obj:
                walk(value)

    walk(case)
    if result.get("slide_count") is not None and not result.get("exact_slide_count"):
        result["exact_slide_count"] = True
    return result


def _rel(base: Path, path: Path) -> str:
    try:
        return Path(path).resolve().relative_to(base.resolve()).as_posix()
    except (ValueError, OSError):
        return Path(path).name


def _rel_artifacts(out_dir: Path, files: dict) -> dict:
    artifacts = {}
    for key, value in files.items():
        if value is None:
            artifacts[key] = None
        elif isinstance(value, list):
            artifacts[key] = [_rel(out_dir, item) for item in value]
        else:
            artifacts[key] = _rel(out_dir, value)
    return artifacts


# --------------------------------------------------------------------------
# Subcommands
# --------------------------------------------------------------------------
def cmd_profile(args) -> int:
    profile = profile_template(args.template, detect_fonts=not args.no_fonts)
    save_json(args.out, profile)
    print("\n".join(summarize_template(profile)))
    for warning in profile.get("warnings", []):
        print(f"WARN {warning}")
    return 0


def cmd_digest(args) -> int:
    case_path = Path(args.case)
    case = load_json(case_path, {}) or {}
    task_text = read_text_file(args.task) if args.task and Path(args.task).exists() else ""
    roots = args.input_dir or [str(case_path.parent)]
    inputs = discover_inputs(case, task_text, roots)
    decision = choose_template_and_deck(inputs, args.template, args.deck)
    workdir = ensure_dir(args.work)
    digest = build_source_digest(inputs, decision, task_text, workdir)
    save_json(Path(workdir) / "source_digest.json", digest)
    save_json(Path(workdir) / "input_discovery.json", {"inputs": inputs, "decision": decision})
    print(json.dumps({"decision": decision, "documents": digest["documents"],
                      "old_deck_slides": (digest.get("old_deck") or {}).get("slide_count"),
                      "figures": len(digest["figures"]),
                      "warnings": len(digest["warnings"])}, ensure_ascii=False, indent=2))
    return 0


def cmd_draft(args) -> int:
    digest = load_json(args.digest)
    constraints = load_json(args.constraints, {}) if args.constraints else {}
    if digest.get("old_deck"):
        plan = draft_from_deck(digest, constraints, deck_title=args.title or "")
    else:
        plan = draft_from_source(digest, constraints, deck_title=args.title or "")
    if args.budget:
        plan = finalize_plan(plan, digest, constraints, {"file": {}, "layouts": []},
                             args.budget, exact=not args.no_exact)
    save_json(args.out, plan)
    print(f"draft: {len(plan['slides'])} slides -> {args.out}")
    return 0


def cmd_plan_check(args) -> int:
    plan = load_json(args.plan)
    digest = load_json(args.digest) if args.digest else None
    report = validate_plan(plan, digest, args.budget, figure_workdir=args.work)
    if args.out:
        save_json(args.out, report)
    else:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    for warning in report["warnings"][:50]:
        print(f"WARN {warning}")
    for error in report["errors"]:
        print(f"ERROR {error}")
    return 0 if report["ok"] else 1


def cmd_build(args) -> int:
    profile = load_json(args.profile)
    plan = load_json(args.plan)
    ladder = type_ladder(profile)
    report = build_deck(args.template, profile, plan, args.work, args.out, ladder)
    save_json(args.report, report)
    evidence = {
        "slides": [{"plan_id": s.get("plan_id"), "slide_index": s.get("slide_index"),
                    "role": s.get("role"), "layout": (s.get("layout") or {}).get("name"),
                    "evidence": s.get("evidence", []),
                    "figures": [{"label": f.get("label"), "status": f.get("status"),
                                 "path": f.get("path")} for f in s.get("figures", [])],
                    "tables": s.get("tables", []), "charts": s.get("charts", []),
                    "notes_chars": s.get("notes_chars")}
                   for s in report["slides"] if not s.get("omitted")],
        "totals": report.get("totals"),
    }
    save_json(args.evidence, evidence)
    print(json.dumps(report.get("totals"), ensure_ascii=False, indent=2))
    return 0


def cmd_verify(args) -> int:
    report = verify_deck(args.pptx, load_json(args.profile), load_json(args.plan),
                         load_json(args.digest), load_json(args.build_report), args.work)
    save_json(args.out, report)
    print(json.dumps(report["summary"], ensure_ascii=False, indent=2))
    for check in [c for c in report["checks"] if c["severity"] in ("fail", "warn")][:30]:
        print(f"{check['severity'].upper()} [{check['category']}] {check['message']}")
    return 0 if report["status"] != "fail" else 1


def cmd_render(args) -> int:
    profile = load_json(args.profile) if args.profile else {}
    report = render_deck(args.pptx, args.out, profile=profile, mode=args.mode, png_dpi=args.dpi)
    save_json(args.report, report)
    print(json.dumps({k: report.get(k) for k in ("status", "pdf", "png_backend", "renderer")},
                     ensure_ascii=False, indent=2))
    for warning in report.get("warnings", []):
        print(f"WARN {warning}")
    return 0 if report["status"] in ("rendered", "unavailable", "skipped") else 1


def cmd_finalize(args) -> int:
    out_dir = ensure_dir(args.out_dir)
    case = load_json(args.case, {}) or {}
    plan = load_json(args.plan, {}) or {}
    digest = load_json(args.digest, {}) or {}
    profile = load_json(args.profile, {}) or {}
    build_report = load_json(args.build_report, {}) or {}
    verification = load_json(args.verification, {}) or {}
    render = load_json(args.render, {}) or {}
    artifacts = load_json(args.artifacts, {}) if args.artifacts else {}
    result = build_result(case, args.case_id or _case_id(case, Path(args.case)), plan, digest,
                          profile, build_report, verification, render, artifacts,
                          args.slide_count or 0, args.status or "complete")
    save_json(Path(out_dir) / "result.json", result)
    print(json.dumps(result.get("summary"), ensure_ascii=False, indent=2))
    return 0


# --------------------------------------------------------------------------
# Full run
# --------------------------------------------------------------------------
def cmd_run(args) -> int:
    out_dir = ensure_dir(args.out)
    work = ensure_dir(args.work or (out_dir.parent / "work"))
    render_dir = ensure_dir(out_dir / "renders")
    case_path = Path(args.case)
    case = load_json(case_path, {}) or {}
    case_id = args.case_id or _case_id(case, case_path)
    task_path = Path(args.task) if args.task else None
    if task_path is None or not task_path.exists():
        for candidate in (case_path.parent / "task.md", Path("/input/task.md")):
            if candidate.exists():
                task_path = candidate
                break
    task_text = read_text_file(task_path) if task_path and task_path.exists() else ""
    constraints = _constraints_from_case(case, parse_task_constraints(task_text))
    budget = args.budget or constraints.get("slide_count")
    exact = (not args.no_exact) and bool(budget)

    plan: dict = {}
    digest: dict = {}
    profile: dict = {}
    build_report: dict = {}
    verification: dict = {}
    render: dict = {}
    slide_count = 0
    error = None
    status = "complete"
    try:
        roots = args.input_dir or [str(case_path.parent)]
        inputs = discover_inputs(case, task_text, roots)
        decision = choose_template_and_deck(inputs, args.template, args.deck)
        template_path = decision.get("template")
        if not template_path:
            raise RuntimeError("no template and no starting deck found in the case inputs")
        profile = profile_template(template_path, detect_fonts=not args.no_fonts)
        save_json(out_dir / "template_profile.json", profile)
        digest = build_source_digest(inputs, decision, task_text, work)
        save_json(out_dir / "source_digest.json", digest)
        save_json(out_dir / "input_discovery.json", {"inputs": inputs, "decision": decision})
        deck_title = args.title or _guess_title(digest, case_id)

        if args.plan:
            plan = load_json(args.plan)
            reviewed = bool(plan.get("draft_meta", {}).get("reviewed")) or args.reviewed
            plan.setdefault("draft_meta", {})["reviewed"] = reviewed
        elif digest.get("old_deck"):
            plan = draft_from_deck(digest, constraints, deck_title=deck_title)
        else:
            plan = draft_from_source(digest, constraints, deck_title=deck_title)
        if args.title:
            plan["deck_title"] = args.title
        plan = finalize_plan(plan, digest, constraints, profile, budget,
                             exact=exact and not args.plan)
        save_json(out_dir / "plan.json", plan)

        plan_check = validate_plan(plan, digest, budget, figure_workdir=work)
        save_json(out_dir / "plan_check.json", plan_check)
        if not plan_check["ok"]:
            raise RuntimeError("plan validation failed: " + "; ".join(plan_check["errors"][:5]))

        ladder = type_ladder(profile)
        pptx_path = out_dir / "deck.pptx"
        build_report = build_deck(template_path, profile, plan, work, pptx_path, ladder)
        save_json(out_dir / "build_report.json", build_report)
        evidence = {
            "case_id": case_id,
            "slides": [{"plan_id": s.get("plan_id"), "slide_index": s.get("slide_index"),
                        "role": s.get("role"), "layout": (s.get("layout") or {}).get("name"),
                        "evidence": s.get("evidence", []),
                        "figures": [{"label": f.get("label"), "status": f.get("status"),
                                     "path": f.get("path")} for f in s.get("figures", [])],
                        "tables": s.get("tables", []), "charts": s.get("charts", []),
                        "notes_chars": s.get("notes_chars")}
                       for s in build_report["slides"] if not s.get("omitted")],
            "sources": [{"name": f.get("name"), "sha256": f.get("sha256")}
                        for f in digest.get("files", [])],
        }
        save_json(out_dir / "evidence_map.json", evidence)
        slide_count = sum(1 for s in build_report.get("slides", []) if not s.get("omitted"))

        verification = verify_deck(pptx_path, profile, plan, digest, build_report, work)
        save_json(out_dir / "verification.json", verification)

        if args.render_mode == "skip":
            render = {"status": "skipped", "warnings": ["rendering skipped by --render-mode skip"],
                      "pdf": None, "png": [], "comparison": None}
        else:
            render = render_deck(pptx_path, render_dir, profile=profile,
                                 mode="require" if args.render_mode == "require" else "auto",
                                 png_dpi=args.dpi)
        save_json(out_dir / "render_report.json", render)

        if (verification.get("status") == "fail" or render.get("status") != "rendered"
                or not (render.get("comparison") or {}).get("consistent")
                or len(render.get("png", [])) != slide_count
                or (exact and slide_count != budget)
                or not (plan.get("draft_meta") or {}).get("reviewed")):
            status = "partial"
        elif verification.get("status") == "pass_with_warnings" or build_report.get("deviations"):
            status = "complete_with_warnings"
        else:
            status = "complete"
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
        status = "failed"
        (work / "deckforge_error.log").write_text(traceback.format_exc(), encoding="utf-8")

    artifacts = _rel_artifacts(out_dir, {
        "pptx": out_dir / "deck.pptx" if build_report else None,
        "pdf": render_dir / render["pdf"] if render.get("pdf") else None,
        "preview_dir": render_dir if render.get("png") else None,
        "png": [render_dir / name for name in render.get("png", [])],
        "evidence_map": out_dir / "evidence_map.json" if slide_count else None,
        "verification": out_dir / "verification.json" if verification else None,
        "plan": out_dir / "plan.json" if plan and (out_dir / "plan.json").exists() else None,
        "template_profile": out_dir / "template_profile.json" if profile else None,
        "source_digest": out_dir / "source_digest.json" if digest else None,
        "build_report": out_dir / "build_report.json" if build_report else None,
        "render_report": out_dir / "render_report.json" if render else None,
        "plan_check": out_dir / "plan_check.json" if plan and (out_dir / "plan_check.json").exists() else None,
    })
    result = build_result(case, case_id, plan, digest, profile, build_report,
                          verification, render, artifacts, slide_count, status)
    result["run"] = {"error": error, "work_dir": work.name, "render_mode": args.render_mode,
                     "budget": budget, "exact_budget": exact, "constraints": constraints}
    save_json(out_dir / "result.json", result)
    print(json.dumps({"status": status, "slides": slide_count,
                      "verification": verification.get("status"),
                      "render": render.get("status"),
                      "contract_fields": len(contract_fields_echo(case)),
                      "out": str(out_dir)}, ensure_ascii=False, indent=2))
    if error:
        print(f"ERROR {error}", file=sys.stderr)
        return 1
    return 0


def contract_fields_echo(case: dict) -> list:
    try:
        from df_finalize import contract_fields
        return contract_fields(case)
    except Exception:
        return []


# --------------------------------------------------------------------------
# Argument parsing
# --------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("profile", help="inspect a template pptx")
    p.add_argument("--template", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--no-fonts", action="store_true")
    p.set_defaults(func=cmd_profile)

    p = sub.add_parser("digest", help="read case inputs and source materials")
    p.add_argument("--case", required=True)
    p.add_argument("--task")
    p.add_argument("--input-dir", action="append")
    p.add_argument("--template")
    p.add_argument("--deck")
    p.add_argument("--work", required=True)
    p.set_defaults(func=cmd_digest)

    p = sub.add_parser("draft", help="heuristic content plan from a digest")
    p.add_argument("--digest", required=True)
    p.add_argument("--constraints")
    p.add_argument("--title")
    p.add_argument("--budget", type=int)
    p.add_argument("--no-exact", action="store_true")
    p.add_argument("--out", required=True)
    p.set_defaults(func=cmd_draft)

    p = sub.add_parser("plan-check", help="validate and ground a content plan")
    p.add_argument("--plan", required=True)
    p.add_argument("--digest")
    p.add_argument("--budget", type=int)
    p.add_argument("--work")
    p.add_argument("--out")
    p.set_defaults(func=cmd_plan_check)

    p = sub.add_parser("build", help="build the editable pptx")
    p.add_argument("--template", required=True)
    p.add_argument("--profile", required=True)
    p.add_argument("--plan", required=True)
    p.add_argument("--work", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--report", required=True)
    p.add_argument("--evidence", required=True)
    p.set_defaults(func=cmd_build)

    p = sub.add_parser("verify", help="verify the built pptx")
    p.add_argument("--pptx", required=True)
    p.add_argument("--profile", required=True)
    p.add_argument("--plan", required=True)
    p.add_argument("--digest", required=True)
    p.add_argument("--build-report", required=True)
    p.add_argument("--work", required=True)
    p.add_argument("--out", required=True)
    p.set_defaults(func=cmd_verify)

    p = sub.add_parser("render", help="render pptx to PDF/PNG and compare")
    p.add_argument("--pptx", required=True)
    p.add_argument("--profile")
    p.add_argument("--out", required=True)
    p.add_argument("--mode", choices=("auto", "require", "skip"), default="auto")
    p.add_argument("--dpi", type=int, default=110)
    p.add_argument("--report", required=True)
    p.set_defaults(func=cmd_render)

    p = sub.add_parser("finalize", help="write result.json")
    p.add_argument("--case", required=True)
    p.add_argument("--case-id")
    p.add_argument("--plan", required=True)
    p.add_argument("--digest", required=True)
    p.add_argument("--profile", required=True)
    p.add_argument("--build-report", required=True)
    p.add_argument("--verification", required=True)
    p.add_argument("--render", required=True)
    p.add_argument("--artifacts")
    p.add_argument("--slide-count", type=int)
    p.add_argument("--status")
    p.add_argument("--out-dir", required=True)
    p.set_defaults(func=cmd_finalize)

    p = sub.add_parser("run", help="full pipeline for one case")
    p.add_argument("--case", required=True)
    p.add_argument("--task")
    p.add_argument("--input-dir", action="append")
    p.add_argument("--template")
    p.add_argument("--deck")
    p.add_argument("--plan", help="reviewed content plan to use instead of a draft")
    p.add_argument("--reviewed", action="store_true", help="mark the supplied plan as reviewed")
    p.add_argument("--title")
    p.add_argument("--budget", type=int)
    p.add_argument("--no-exact", action="store_true")
    p.add_argument("--render-mode", choices=("auto", "require", "skip"), default="auto")
    p.add_argument("--dpi", type=int, default=110)
    p.add_argument("--no-fonts", action="store_true")
    p.add_argument("--case-id")
    p.add_argument("--work")
    p.add_argument("--out", required=True)
    p.set_defaults(func=cmd_run)
    return parser


def main(argv: list[str] | None = None) -> int:
    _stdout_utf8()
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
