#!/usr/bin/env python3
"""Run the synthetic example end to end in a separate directory."""

from pathlib import Path
import argparse
import shutil
import subprocess
import sys

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]


def run(*args):
    subprocess.run([sys.executable, "-B", *map(str, args)], check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path, help="New or empty directory for the example")

    args = parser.parse_args()
    folder = args.destination.resolve()
    if folder.is_relative_to(ROOT) or (
        folder.exists() and (not folder.is_dir() or any(folder.iterdir()))
    ):
        parser.error("Choose a new or empty folder outside this package.")
    src, work, out = (folder / name for name in ("input", "work", "output"))
    shutil.copytree(ROOT / "examples" / "minimal-demo", src)

    engine = ROOT / "scripts" / "pipeline_engine.py"
    spec = ROOT / "assets" / "pipeline-template.json"
    opts = ["--case", src / "sample-case.json", "--input", src, "--work", work, "--output", out]
    run(engine, "init", *opts)
    build = ["run", *opts, "--spec", spec, "--strict"]
    build.extend(["--report-template", ROOT / "assets" / "report-template.md"])
    run(engine, *build)
    run(out / "verify_delivery.py", "--input-dir", src)
    run(
        out / "reproduce_pipeline.py",
        "--input",
        src,
        "--work",
        folder / "replay-work",
        "--output",
        folder / "replay",
    )
    print("Synthetic example verified.", out)


if __name__ == "__main__":
    main()
