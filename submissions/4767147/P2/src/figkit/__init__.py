"""figkit - publication-grade scientific figures from tabular data.

Zero third-party dependency for the vector backends (SVG, PDF);
Pillow is used only for raster export (PNG/TIFF).
"""
__version__ = "1.0.0"
SKILL_NAME = "publication-figure"

from .errors import FigkitError, InputError, PlanError, ExportError  # noqa: F401
