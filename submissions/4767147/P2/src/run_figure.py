#!/usr/bin/env python3
"""Entry point for the publication-figure skill.

    python run_figure.py profile   --data data.csv
    python run_figure.py recommend --data data.csv --task task.md
    python run_figure.py plot      --data data.csv --spec plan.json --outdir figures
    python run_figure.py analyze   --case case.json --outdir out

The script only adds its own directory to sys.path so the figkit package next
to it is importable without installation.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from figkit.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
