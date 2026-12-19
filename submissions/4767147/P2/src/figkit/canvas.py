"""A tiny retained-mode drawing scene in points (1/72 inch), y axis downwards.

Backends consume the same primitive list, which is what keeps the SVG, PDF
and PNG renderings geometrically identical.
"""
from __future__ import annotations

from .textmetrics import text_height, text_width


class Scene:
    def __init__(self, width_pt, height_pt, background="#FFFFFF"):
        self.width_pt = float(width_pt)
        self.height_pt = float(height_pt)
        self.background = background
        self.items = []
        self.meta = {}

    # ------------------------------------------------------------ primitives
    def text(self, x, y, s, size=8.0, anchor="start", valign="baseline",
             color="#000000", weight="normal", rotate=0.0, family="sans", opacity=1.0):
        s = "" if s is None else str(s)
        item = {"op": "text", "x": float(x), "y": float(y), "s": s, "size": float(size),
                "anchor": anchor, "valign": valign, "color": color, "weight": weight,
                "rotate": float(rotate), "family": family, "opacity": opacity,
                "width": text_width(s, size, bold=(weight == "bold")),
                "height": text_height(size)}
        self.items.append(item)
        return item

    def line(self, pts, width=0.75, color="#000000", dash=None, cap="butt", opacity=1.0):
        self.items.append({"op": "line", "pts": [(float(a), float(b)) for a, b in pts],
                           "width": float(width), "color": color, "dash": dash,
                           "cap": cap, "opacity": opacity})

    def rect(self, x, y, w, h, fill=None, stroke=None, lw=0.75, dash=None):
        fill = None if fill in ("none", "") else fill
        stroke = None if stroke in ("none", "") else stroke
        self.items.append({"op": "rect", "x": float(x), "y": float(y), "w": float(w),
                           "h": float(h), "fill": fill, "stroke": stroke,
                           "lw": float(lw), "dash": dash})

    def poly(self, pts, fill=None, stroke=None, lw=0.75, closed=False, dash=None, opacity=1.0):
        fill = None if fill in ("none", "") else fill
        stroke = None if stroke in ("none", "") else stroke
        self.items.append({"op": "poly", "pts": [(float(a), float(b)) for a, b in pts],
                           "fill": fill, "stroke": stroke, "lw": float(lw),
                           "closed": closed, "dash": dash, "opacity": opacity})

    def marker(self, x, y, shape="circle", size=4.0, fill="#000000", stroke=None,
               lw=0.6, opacity=1.0):
        fill = None if fill in ("none", "") else fill
        stroke = None if stroke in ("none", "") else stroke
        self.items.append({"op": "marker", "x": float(x), "y": float(y), "shape": shape,
                           "size": float(size), "fill": fill, "stroke": stroke,
                           "lw": float(lw), "opacity": opacity})

    def image(self, x, y, w, h, path):
        self.items.append({"op": "image", "x": float(x), "y": float(y), "w": float(w),
                           "h": float(h), "path": path})

    # ------------------------------------------------------------ bookkeeping
    def bbox(self):
        return (0.0, 0.0, self.width_pt, self.height_pt)

    def n_items(self):
        return len(self.items)

    def text_items(self):
        return [it for it in self.items if it["op"] == "text"]
