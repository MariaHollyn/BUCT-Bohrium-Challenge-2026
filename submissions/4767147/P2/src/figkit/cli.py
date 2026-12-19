"""Command line interface for figkit.

    python -m figkit.cli profile    --data FILE
    python -m figkit.cli recommend  --data FILE [--task task.md] [--intent auto]
    python -m figkit.cli plot       --data FILE --spec plan.json --outdir DIR
    python -m figkit.cli validate   --data FILE --spec plan.json --outdir DIR
    python -m figkit.cli analyze    --case case.json --outdir DIR

Exit codes: 0 ok, 1 partial (figures written but some checks failed),
2 failed (nothing usable written).  All commands print a JSON summary.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
import traceback

from . import __version__, SKILL_NAME
from .case_loader import load_case, mentioned_columns
from .caption import caption_for
from .errors import FigkitError, InputError
from .export import export_figure
from .figure import build_figure, summary_facts
from .ingest import load_table
from .profile import profile_table
from .recommend import auto_plan, recommend
from .report import (build_result, code_fingerprint, contract_echo, environment_facts)
from .textmetrics import discover_fonts
from .util import safe_name, sha256_file, write_json, write_text
from .validate import validate_figure

HERE = os.path.dirname(os.path.abspath(__file__))
SRC_ROOT = os.path.dirname(HERE)


def _now():
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()


def _load(data, table=None):
    path = data
    if os.path.isdir(data):
        from .ingest import find_data_files
        files = find_data_files(data)
        if not files:
            raise InputError(f"no tabular data file found in {data}", code="no_data")
        path = files[0]
    return load_table(path, sqlite_table=table)


def _outdir(args):
    d = getattr(args, "outdir", None) or os.path.join("output")
    os.makedirs(d, exist_ok=True)
    return d


def _print(obj):
    print(json.dumps(obj, ensure_ascii=False, indent=2))


# ---------------------------------------------------------------- commands
def cmd_profile(args):
    table = _load(args.data, args.table)
    prof = profile_table(table)
    prof["source"] = table.source
    if args.out:
        write_json(args.out, prof)
    _print({"status": "ok", "source": table.source, "n_rows": table.n_rows,
            "n_cols": table.n_cols, "columns": [{"name": c["name"], "kind": c["kind"]}
                                                 for c in prof["columns"]],
            "n_warnings": len(prof["warnings"]), "warnings": prof["warnings"][:8],
            "n_issues": len(prof["issues"])})
    return 0


def cmd_recommend(args):
    table = _load(args.data, args.table)
    intent = args.intent
    task_text = ""
    if args.task:
        with open(args.task, encoding="utf-8-sig", errors="replace") as fh:
            task_text = fh.read()
        if intent == "auto":
            from .case_loader import infer_intent
            intent, _scores = infer_intent(task_text)
    rec = recommend(table, intent, x=args.x, y=args.y, color=args.color)
    rec.pop("profile", None)
    if task_text:
        rec["columns_mentioned_in_task"] = mentioned_columns(task_text, table.column_names())
    if args.out:
        write_json(args.out, rec)
    _print(rec)
    return 0


def _load_spec(path):
    with open(path, encoding="utf-8-sig") as fh:
        spec = json.load(fh)
    if "figures" in spec:
        return spec["figures"]
    return [spec]


def cmd_plot(args):
    table = _load(args.data, args.table)
    outdir = _outdir(args)
    specs = _load_spec(args.spec)
    report = {"status": "ok", "data": table.source, "figures": [], "failures": []}
    for spec in specs:
        fid = safe_name(spec.get("id", "fig1"))
        try:
            scene, record = build_figure(spec, table)
            export = spec.get("export") or {}
            formats = export.get("formats") or ["pdf", "png", "svg"]
            dpi = int(export.get("dpi", 300))
            facts = export_figure(scene, outdir, fid, formats, dpi,
                                  title=spec.get("title"))
            caps = caption_for(record, table, spec, number=spec.get("number", 1))
            write_text(os.path.join(outdir, f"{fid}.caption.zh.txt"), caps["zh"] + "\n")
            write_text(os.path.join(outdir, f"{fid}.caption.en.txt"), caps["en"] + "\n")
            checks = validate_figure(record, table, spec, facts)
            audit = {"figure_id": fid, "spec": spec, "summary": summary_facts(record),
                     "encoded": [p.encoded for p in record["panels"]],
                     "caption": caps, "export": facts, "checks": checks,
                     "source_sha256": table.source["sha256"]}
            write_json(os.path.join(outdir, f"{fid}.audit.json"), audit)
            n_fail = sum(1 for c in checks if c["status"] == "fail")
            if n_fail:
                report["status"] = "partial"
            report["figures"].append({
                "figure_id": fid, "files": {k: os.path.basename(v["path"])
                                            for k, v in facts["files"].items()},
                "export_failures": facts["failures"], "n_checks_failed": n_fail,
                "checks": [c for c in checks if c["status"] != "pass"][:20],
                "caption_zh": caps["zh"]})
        except (FigkitError, ValueError) as exc:
            report["failures"].append({"figure_id": fid, "error": str(exc)})
            report["status"] = "partial" if report["figures"] else "failed"
        except Exception as exc:  # keep going, but never hide it
            report["failures"].append({"figure_id": fid, "error": f"{type(exc).__name__}: {exc}"})
            report["status"] = "partial" if report["figures"] else "failed"
    if report["status"] == "failed":
        _print(report)
        return 2
    _print(report)
    return 1 if report["status"] == "partial" else 0


def cmd_validate(args):
    table = _load(args.data, args.table)
    specs = _load_spec(args.spec)
    out = {"figures": []}
    worst = 0
    for spec in specs:
        fid = safe_name(spec.get("id", "fig1"))
        scene, record = build_figure(spec, table)
        checks = validate_figure(record, table, spec, None)
        n_fail = sum(1 for c in checks if c["status"] == "fail")
        n_warn = sum(1 for c in checks if c["status"] == "warn")
        out["figures"].append({"figure_id": fid, "n_checks": len(checks),
                               "n_failed": n_fail, "n_warnings": n_warn,
                               "failed": [c for c in checks if c["status"] == "fail"],
                               "warnings": [c for c in checks if c["status"] == "warn"]})
        worst = max(worst, 1 if n_fail else 0)
    out["status"] = "ok" if worst == 0 else "fail"
    _print(out)
    return worst


HINTS_BY_CHART = {
    "bar": ["误差线", "error bar", "均值", "mean", "平均", "标准差", "sem", "sd",
            "置信", "ci", "柱状"],
    "box": ["箱线", "box", "中位数", "median", "四分位"],
    "strip": ["原始点", "每个观测", "individual", "点带", "strip"],
    "histogram": ["分布", "distribut", "直方", "histogram", "频率"],
    "scatter": ["关系", "相关", "correlation", "scatter", "散点", "关联"],
    "line": ["趋势", "随时间", "时间序列", "trend", "over time", "time series"],
    "counts": ["计数", "count", "频数", "构成", "占比"],
    "heatmap": ["热图", "相关矩阵", "heatmap", "matrix"],
    "ecdf": ["累积", "ecdf", "cumulative"],
}


def _hint_score(sug, task_text, mentioned):
    """How well a suggestion matches the task wording and named columns."""
    text = (task_text or "").lower()
    chart_hits = sum(text.count(k.lower()) for k in HINTS_BY_CHART.get(sug["chart"], []))
    col_hits = sum(1 for c in (sug.get("x"), sug.get("y"), sug.get("color")) if c in mentioned)
    return chart_hits * 2 + col_hits


def _auto_specs(table, case, task_text, max_figures=2):
    """Build default figure specs from the table + task text.

    Every suggestion comes with its reasons and caveats; the figure spec keeps
    them so a reviewer can see why this chart was chosen.  One figure per
    chart type, ordered by how well the wording matches the task.
    """
    mentioned = mentioned_columns(task_text, table.column_names())
    rec = recommend(table, "auto", prefer=mentioned)
    sug_list = rec["suggestions"]
    if not sug_list:
        return [], rec
    ordered = sorted(enumerate(sug_list),
                     key=lambda p: (-_hint_score(p[1], task_text, mentioned), p[0]))
    specs = []
    used_charts = set()
    for _idx, sug in ordered:
        if len(specs) >= max_figures:
            break
        if sug["chart"] in used_charts:
            continue
        used_charts.add(sug["chart"])
        i = len(specs)
        panel = {"id": chr(65 + i), "chart": sug["chart"],
                 "x": sug.get("x"), "y": sug.get("y"), "color": sug.get("color")}
        if sug["chart"] == "bar":
            panel["aggregate"] = "mean"
            if 'sem' in (task_text or '').lower() or '标准误' in (task_text or ''):
                panel['error']={'type':'sem'}
        specs.append({
            "id": f"fig{i + 1}_{sug['chart']}", "number": i + 1, "panels": [panel],
            "export": {"formats": ["svg", "pdf", "png"], "dpi": 300, "journal": "single"},
            "recommendation": {"reasons": sug.get("reasons", []),
                               "caveats": sug.get("caveats", [])},
        })
    return specs, rec


def cmd_analyze(args):
    started = _now()
    outdir = _outdir(args)
    fonts = discover_fonts()
    env = environment_facts(fonts)
    case = load_case(args.case)
    result = {"case_id": case["case_id"], "case_file": case["case_file"],
              "task_md": case["task_md"], "intent": case["intent"],
              "intent_scores": case["intent_scores"], "data_files": case["data_files"]}
    write_json(os.path.join(outdir, "case_loaded.json"), result)
    if not case["data_files"]:
        write_json(os.path.join(outdir, "result.json"), {
            "case_id": case["case_id"], "status": "failed",
            "error": "no data file found in the case bundle",
            "environment": env})
        _print({"status": "failed", "reason": "no data file found"})
        return 2

    tables = []
    table_reports = []
    for p in case["data_files"]:
        try:
            t = load_table(p)
            tables.append(t)
            table_reports.append({"path": p, "ok": True, "source": t.source,
                                  "profile": profile_table(t)})
        except (FigkitError, OSError, sqlite3_error()) as exc:
            table_reports.append({"path": p, "ok": False, "error": str(exc)})
    write_json(os.path.join(outdir, "data_profile.json"), table_reports)
    if not tables:
        res = build_result(case_id=case["case_id"], status="failed",
                           plan={"reason": "no readable data table"},
                           figures=[], inputs={"data_files": case["data_files"]},
                           environment=env, commands=["analyze"],
                           uncertainty=["none of the data files could be read"],
                           changes=[], started_at=started,
                           contract=contract_echo(case["output_contracts"], {}),
                           issues=table_reports)
        write_json(os.path.join(outdir, "result.json"), res)
        _print({"status": "failed", "reason": "no readable data"})
        return 2

    # main table: the one with the most rows that also has numeric columns
    main = max(tables, key=lambda t: (len(t.numeric_columns()) > 1, t.n_rows))
    fig_reports = []
    all_checks = []
    uncertainty = []
    changes = []
    specs_out = []
    if args.spec:
        specs = _load_spec(args.spec)
        rec = None
    else:
        specs, rec = _auto_specs(main, case, case["task_text"],
                                max_figures=args.max_figures)
        if rec:
            write_json(os.path.join(outdir, "recommendation.json"), {
                "suggestions": rec["suggestions"], "rejected": rec["rejected"],
                "notes": rec["notes"]})
    if not specs:
        uncertainty.append("no chart recommendation was possible for the main table")
    effective_plan = {"case_id": case["case_id"], "intent": case["intent"],
                      "main_data_file": main.source.get("path"),
                      "figures": specs}
    write_json(os.path.join(outdir, "plan.json"), effective_plan)
    for spec in specs:
        fid = safe_name(spec.get("id") or f"fig{len(fig_reports) + 1}")
        spec.setdefault("id", fid)
        if not spec.get("export"):
            spec["export"] = {"formats": ["svg", "pdf", "png"], "dpi": 300, "journal": "single"}
        try:
            scene, record = build_figure(spec, main)
            formats = spec["export"].get("formats", ["svg", "pdf", "png"])
            dpi = int(spec["export"].get("dpi", 300))
            facts = export_figure(scene, outdir, fid, formats, dpi, title=spec.get("title"))
            caps = caption_for(record, main, spec, number=spec.get("number", 1))
            write_text(os.path.join(outdir, f"{fid}.caption.zh.txt"), caps["zh"] + "\n")
            write_text(os.path.join(outdir, f"{fid}.caption.en.txt"), caps["en"] + "\n")
            checks = validate_figure(record, main, spec, facts)
            write_json(os.path.join(outdir, f"{fid}.audit.json"), {
                "figure_id": fid, "spec": spec, "summary": summary_facts(record),
                "encoded": [p.encoded for p in record["panels"]],
                "caption": caps, "export": facts, "checks": checks,
                "source_sha256": main.source["sha256"]})
            all_checks.extend(checks)
            for f in facts["failures"]:
                uncertainty.append(f"{fid}: {f['format']} export failed ({f['code']}): {f['reason']}")
                changes.append({"what": f"{fid}.{f['format']}", "why": f["code"],
                                "mitigation": f.get("mitigation")})
            fig_reports.append({
                "figure_id": fid, "spec": spec, "summary": summary_facts(record),
                "files": {k: {"path": os.path.basename(v["path"]), "bytes": v.get("bytes"),
                              "sha256": sha256_file(v["path"])} for k, v in facts["files"].items()},
                "captions": caps, "checks": checks, "export_failures": facts["failures"],
                "encoded": [p.encoded for p in record["panels"]]})
        except (FigkitError, ValueError) as exc:
            uncertainty.append(f"{fid}: figure failed: {exc}")
            changes.append({"what": fid, "why": str(exc),
                            "mitigation": "inspect the spec against the data profile"})
            fig_reports.append({"figure_id": fid, "spec": spec, "error": str(exc)})
        except Exception as exc:  # unexpected: keep the trace, report honestly
            uncertainty.append(f"{fid}: unexpected {type(exc).__name__}: {exc}")
            fig_reports.append({"figure_id": fid, "spec": spec,
                                "error": f"{type(exc).__name__}: {exc}",
                                "trace": traceback.format_exc().splitlines()[-3:]})
        specs_out.append(spec)

    n_fail = sum(1 for c in all_checks if c["status"] == "fail")
    n_warn = sum(1 for c in all_checks if c["status"] == "warn")
    ok_figs = [f for f in fig_reports if f.get('files')]
    status = "ok" if ok_figs and n_fail == 0 and len(ok_figs) == len(specs) and specs else (
        "partial" if ok_figs else "failed")
    for rep in table_reports:
        if rep["ok"]:
            for w in rep["profile"]["warnings"]:
                uncertainty.append(f"data: {w['message']}")
            for issue in rep["profile"]["issues"]:
                uncertainty.append(f"data issue {issue['code']}: {issue['message']}")
        else:
            uncertainty.append(f"data file unreadable: {rep['path']}: {rep['error']}")
    for issue in main.issues:
        if not any(issue["message"] in u for u in uncertainty):
            uncertainty.append(f"data issue {issue['code']}: {issue['message']}")
    if not main.numeric_columns():
        uncertainty.append("main table has no numeric column; no quantitative chart was made")

    produced = {
        "case_id": case["case_id"],
        "figures": [f for f in fig_reports],
        "captions": {f["figure_id"]: f.get("captions") for f in fig_reports},
        "cleaning_log": [i for i in main.issues],
        "data_profile": [{"path": r["path"], "ok": r["ok"],
                          "n_rows": r.get("profile", {}).get("n_rows"),
                          "warnings": r.get("profile", {}).get("warnings", [])}
                         for r in table_reports],
        "summary": {"status": status, "n_figures": len(ok_figs),
                    "n_checks_failed": n_fail, "n_checks_warned": n_warn},
    }
    result = build_result(
        case_id=case["case_id"], status=status,
        plan={"intent": case["intent"], "specs": specs_out,
              "recommendation": (rec["suggestions"][:4] if rec else None),
              "rejected_charts": (rec["rejected"] if rec else None)},
        figures=fig_reports,
        inputs={"case_file": case["case_file"], "task_md": case["task_md"],
                "data": [t.source for t in tables]},
        environment=env,
        commands=["python -m figkit.cli analyze --case <case.json> --outdir <dir>"],
        uncertainty=uncertainty, changes=changes, started_at=started,
        contract=contract_echo(case["output_contracts"], produced),
        issues=[{"code": "checks", "failed": [c for c in all_checks if c["status"] == "fail"],
                 "warnings": [c for c in all_checks if c["status"] == "warn"]}],
        notes=[f"skill {SKILL_NAME} {__version__}",
               f"code fingerprint {code_fingerprint(SRC_ROOT)['sha256'][:16]}"])
    status=result['status']
    write_json(os.path.join(outdir, "result.json"), result)
    _print({"status": status, "case_id": case["case_id"], "figures": [f["figure_id"] for f in ok_figs],
            "n_checks_failed": n_fail, "n_checks_warned": n_warn,
            "uncertainty": uncertainty[:12]})
    return 0 if status == "ok" else (1 if status == "partial" else 2)


def sqlite3_error():
    import sqlite3
    return sqlite3.Error


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        self.print_usage(sys.stderr)
        print(json.dumps({"status": "failed", "error": message,
                          "hint": "run with --help for the interface"}, ensure_ascii=False),
              file=sys.stderr)
        raise SystemExit(2)


def build_parser():
    p = _Parser(prog="figkit", description="publication-grade scientific figures from tabular data")
    p.add_argument("--version", action="version", version=f"{SKILL_NAME} {__version__}")
    sub = p.add_subparsers(dest="command")
    d = sub.add_parser("profile", help="type/missingness profile of a data file")
    d.add_argument("--data", required=True)
    d.add_argument("--table", default=None, help="SQLite table / xlsx sheet (default: largest)")
    d.add_argument("--out", default=None)
    d.set_defaults(func=cmd_profile)
    r = sub.add_parser("recommend", help="chart recommendations with reasons and rejections")
    r.add_argument("--data", required=True)
    r.add_argument("--table", default=None)
    r.add_argument("--task", default=None, help="task.md to detect intent and mentioned columns")
    r.add_argument("--intent", default="auto")
    r.add_argument("--x", default=None)
    r.add_argument("--y", default=None)
    r.add_argument("--color", default=None)
    r.add_argument("--out", default=None)
    r.set_defaults(func=cmd_recommend)
    pl = sub.add_parser("plot", help="render a figure plan (JSON)")
    pl.add_argument("--data", required=True)
    pl.add_argument("--table", default=None)
    pl.add_argument("--spec", required=True)
    pl.add_argument("--outdir", default="output")
    pl.set_defaults(func=cmd_plot)
    v = sub.add_parser("validate", help="recompute every drawn element from the source table")
    v.add_argument("--data", required=True)
    v.add_argument("--table", default=None)
    v.add_argument("--spec", required=True)
    v.set_defaults(func=cmd_validate)
    a = sub.add_parser("analyze", help="full flow over a case bundle (case.json + task.md + data)")
    a.add_argument("--case", required=True)
    a.add_argument("--spec", default=None, help="optional explicit plan (JSON)")
    a.add_argument("--outdir", default="output")
    a.add_argument("--max-figures", type=int, default=2)
    a.set_defaults(func=cmd_analyze)
    return p


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "command", None):
        parser.print_help()
        return 0
    try:
        return args.func(args)
    except FigkitError as exc:
        print(json.dumps({"status": "failed", **exc.as_dict()}, ensure_ascii=False, indent=2),
              file=sys.stderr)
        return 2
    except BrokenPipeError:
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
