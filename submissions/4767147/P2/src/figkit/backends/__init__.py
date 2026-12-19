"""Backend dispatch: one Scene -> SVG / PDF / PNG / TIFF."""
from .svg import render_svg
from .pdf import render_pdf, PdfTextError
from .raster import render_raster, RasterUnavailable

FORMATS = ("svg", "pdf", "png", "tif", "tiff")

__all__ = ["render_svg", "render_pdf", "render_raster", "PdfTextError",
           "RasterUnavailable", "FORMATS"]
