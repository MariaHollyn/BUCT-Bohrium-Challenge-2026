"""Minimal PDF 1.4 writer (pure stdlib) for vector figures.

Only the base-14 Helvetica fonts are used, with WinAnsiEncoding, so the PDF
opens everywhere without embedding a font.  Text outside the WinAnsi set
(e.g. CJK) raises :class:`PdfTextError` instead of silently producing a
PDF with garbage - the caller then falls back to SVG/PNG and says so.
"""
from __future__ import annotations

import math
import os
import zlib

from ..textmetrics import text_width


class PdfTextError(ValueError):
    def __init__(self, text, chars):
        self.text = text
        self.chars = chars
        super().__init__(
            f"PDF base-14 text cannot encode {chars!r} in {text!r}; "
            "use SVG or raster output for non-Latin scripts")


# WinAnsi specials for the 0x80-0x9F block that latin-1 leaves undefined.
_WINANSI = {
    "\u20ac": 0x80, "\u201a": 0x82, "\u0192": 0x83, "\u201e": 0x84, "\u2026": 0x85,
    "\u2020": 0x86, "\u2021": 0x87, "\u02c6": 0x88, "\u2030": 0x89, "\u0160": 0x8A,
    "\u2039": 0x8B, "\u0152": 0x8C, "\u017d": 0x8E, "\u2018": 0x91, "\u2019": 0x92,
    "\u201c": 0x93, "\u201d": 0x94, "\u2022": 0x95, "\u2013": 0x96, "\u2014": 0x97,
    "\u02dc": 0x98, "\u2122": 0x99, "\u0161": 0x9A, "\u203a": 0x9B, "\u0153": 0x9C,
    "\u017e": 0x9E, "\u0178": 0x9F,
}


def encode_winansi(s):
    out = bytearray()
    bad = []
    for ch in s:
        if ch in _WINANSI:
            out.append(_WINANSI[ch])
            continue
        code = ord(ch)
        if 32 <= code <= 126 or 160 <= code <= 255:
            out.append(code)
        elif ch == "\t":
            out.append(32)
        else:
            bad.append(ch)
    if bad:
        raise PdfTextError(s, "".join(sorted(set(bad))))
    return bytes(out)


def _esc(b):
    return b.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")


def _rgb(color):
    h = (color or "#000000").lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    return tuple(int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4))


def _fmt(v):
    s = f"{v:.3f}".rstrip("0").rstrip(".")
    return s if s not in ("", "-0") else "0"


class _Pdf:
    def __init__(self, width_pt, height_pt, title=None):
        self.W = float(width_pt)
        self.H = float(height_pt)
        self.ops = []
        self.xobjects = []  # (name, bytes data, w, h)
        self.title = title
        self.facts = {"n_text": 0, "n_ops": 0}

    # ----------------------------------------------------------- primitives
    def text(self, it):
        s = it["s"]
        if not s:
            return
        font = "F2" if it["weight"] == "bold" else "F1"
        size = it["size"]
        w = text_width(s, size, bold=(it["weight"] == "bold"))
        dx = {"start": 0.0, "middle": -w / 2.0, "end": -w}[it["anchor"]]
        baseline = it["y"]
        if it["valign"] == "top":
            baseline += size * 0.8
        elif it["valign"] == "middle":
            baseline += size * 0.35
        elif it["valign"] == "bottom":
            baseline -= size * 0.2
        x = it["x"] + dx
        y = self.H - baseline
        data = _esc(encode_winansi(s))
        r, g, b = _rgb(it["color"])
        rot = math.radians(it["rotate"])
        cos, sin = math.cos(rot), math.sin(rot)
        self.ops.append(
            f"BT /{font} {_fmt(size)} Tf {_fmt(r)} {_fmt(g)} {_fmt(b)} rg "
            f"{_fmt(cos)} {_fmt(sin)} {_fmt(-sin)} {_fmt(cos)} {_fmt(x)} {_fmt(y)} Tm "
            f"({data.decode('latin-1')}) Tj ET")
        self.facts["n_text"] += 1

    def _path(self, pts, closed):
        x0, y0 = pts[0]
        parts = [f"{_fmt(x0)} {_fmt(self.H - y0)} m"]
        for x, y in pts[1:]:
            parts.append(f"{_fmt(x)} {_fmt(self.H - y)} l")
        if closed:
            parts.append("h")
        return " ".join(parts)

    def _paint(self, fill, stroke):
        if fill and stroke:
            return "B"
        if fill:
            return "f"
        if stroke:
            return "S"
        return "n"

    def line(self, it):
        pts = it["pts"]
        if len(pts) < 2:
            return
        r, g, b = _rgb(it["color"])
        cap = {"butt": 0, "round": 1, "square": 2}.get(it["cap"], 0)
        dash = f"[{' '.join(_fmt(d) for d in it['dash'])}] 0 d" if it["dash"] else "[] 0 d"
        self.ops.append(f"{_fmt(it['width'])} w {cap} J {dash} {_fmt(r)} {_fmt(g)} {_fmt(b)} RG "
                        + self._path(pts, False) + " S")

    def rect(self, it):
        x, y = it["x"], it["y"]
        w, h = it["w"], it["h"]
        parts = []
        if it["fill"]:
            r, g, b = _rgb(it["fill"])
            parts.append(f"{_fmt(r)} {_fmt(g)} {_fmt(b)} rg")
        if it["stroke"]:
            r, g, b = _rgb(it["stroke"])
            parts.append(f"{_fmt(it['lw'])} w {_fmt(r)} {_fmt(g)} {_fmt(b)} RG")
        parts.append(f"{_fmt(x)} {_fmt(self.H - y - h)} {_fmt(w)} {_fmt(h)} re")
        parts.append(self._paint(bool(it["fill"]), bool(it["stroke"])))
        self.ops.append(" ".join(parts))

    def poly(self, it):
        parts = []
        if it["fill"]:
            r, g, b = _rgb(it["fill"])
            parts.append(f"{_fmt(r)} {_fmt(g)} {_fmt(b)} rg")
        if it["stroke"]:
            r, g, b = _rgb(it["stroke"])
            parts.append(f"{_fmt(it['lw'])} w {_fmt(r)} {_fmt(g)} {_fmt(b)} RG")
        parts.append(self._path(it["pts"], it["closed"]))
        parts.append(self._paint(bool(it["fill"]), bool(it["stroke"])))
        self.ops.append(" ".join(parts))

    def marker(self, it):
        x, y, s = it["x"], it["y"], it["size"] / 2.0
        fill, stroke = it["fill"], it["stroke"]
        shape = it["shape"]
        if shape == "circle":
            k = 0.5523 * s
            Y = self.H - y
            pts = [f"{_fmt(x + s)} {_fmt(Y)} m"]
            pts.append(f"{_fmt(x + s)} {_fmt(Y + k)} {_fmt(x + k)} {_fmt(Y + s)} {_fmt(x)} {_fmt(Y + s)} c")
            pts.append(f"{_fmt(x - k)} {_fmt(Y + s)} {_fmt(x - s)} {_fmt(Y + k)} {_fmt(x - s)} {_fmt(Y)} c")
            pts.append(f"{_fmt(x - s)} {_fmt(Y - k)} {_fmt(x - k)} {_fmt(Y - s)} {_fmt(x)} {_fmt(Y - s)} c")
            pts.append(f"{_fmt(x + k)} {_fmt(Y - s)} {_fmt(x + s)} {_fmt(Y - k)} {_fmt(x + s)} {_fmt(Y)} c")
            parts = []
            if fill:
                r, g, b = _rgb(fill)
                parts.append(f"{_fmt(r)} {_fmt(g)} {_fmt(b)} rg")
            if stroke:
                r, g, b = _rgb(stroke)
                parts.append(f"{_fmt(it['lw'])} w {_fmt(r)} {_fmt(g)} {_fmt(b)} RG")
            parts.append(" ".join(pts))
            parts.append(self._paint(bool(fill), bool(stroke)))
            self.ops.append(" ".join(parts))
        elif shape == "square":
            self.rect({"x": x - s, "y": y - s, "w": 2 * s, "h": 2 * s, "fill": fill,
                       "stroke": stroke, "lw": it["lw"]})
        elif shape == "triangle":
            self.poly({"pts": [(x, y - s), (x - s, y + s), (x + s, y + s)], "fill": fill,
                       "stroke": stroke, "lw": it["lw"], "closed": True})
        elif shape == "diamond":
            self.poly({"pts": [(x, y - s), (x + s, y), (x, y + s), (x - s, y)], "fill": fill,
                       "stroke": stroke, "lw": it["lw"], "closed": True})
        elif shape in ("plus", "x"):
            if shape == "plus":
                segs = [((x - s, y), (x + s, y)), ((x, y - s), (x, y + s))]
            else:
                segs = [((x - s, y - s), (x + s, y + s)), ((x - s, y + s), (x + s, y - s))]
            for a, b in segs:
                self.line({"pts": [a, b], "width": max(it["lw"], 0.8), "color": fill,
                           "dash": None, "cap": "round"})
        else:
            self.marker({"x": x, "y": y, "size": it["size"], "shape": "circle",
                         "fill": fill, "stroke": stroke, "lw": it["lw"]})

    def image(self, it):
        try:
            from PIL import Image
        except ImportError:
            return
        try:
            im = Image.open(it["path"]).convert("RGB")
        except OSError:
            return
        w, h = im.size
        raw = im.tobytes()
        data = zlib.compress(raw, 6)
        name = f"Im{len(self.xobjects) + 1}"
        self.xobjects.append((name, data, w, h))
        x, y = it["x"], it["y"]
        self.ops.append(f"q {_fmt(it['w'])} 0 0 {_fmt(it['h'])} {_fmt(x)} "
                        f"{_fmt(self.H - y - it['h'])} cm /{name} Do Q")

    # ----------------------------------------------------------- assembly
    def build(self):
        content = ("\n".join(self.ops) + "\n").encode("latin-1")
        objects = {}
        n_x = len(self.xobjects)
        font_ids = (4, 5)
        content_id = 6
        xobj_ids = {name: 7 + i for i, (name, *_rest) in enumerate(self.xobjects)}
        page_res = (f"<</Font<</F1 {font_ids[0]} 0 R/F2 {font_ids[1]} 0 R>>"
                    + ("<</XObject<<" + "".join(f"/{nm} {xobj_ids[nm]} 0 R" for nm, *_ in self.xobjects) + ">>>>"
                       if n_x else "") + ">>")
        objects[1] = b"<< /Type /Catalog /Pages 2 0 R >>"
        objects[2] = b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>"
        info_id = 7 + n_x
        objects[3] = (f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {_fmt(self.W)} {_fmt(self.H)}] "
                      f"/Resources {page_res} /Contents {content_id} 0 R >>").encode("latin-1")
        objects[4] = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"
        objects[5] = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>"
        objects[6] = (f"<< /Length {len(content)} >>\nstream\n".encode("latin-1")
                      + content + b"endstream")
        for i, (name, data, w, h) in enumerate(self.xobjects):
            objects[7 + i] = (f"<< /Type /XObject /Subtype /Image /Width {w} /Height {h} "
                              f"/ColorSpace /DeviceRGB /BitsPerComponent 8 "
                              f"/Filter /FlateDecode /Length {len(data)} >>\nstream\n").encode(
                                  "latin-1") + data + b"\nendstream"
        title = (self.title or "").encode("latin-1", "replace")
        objects[info_id] = (b"<< /Producer (figkit PDF writer) /Creator (figkit) "
                            b"/Title (" + _esc(title) + b") >>")

        out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
        offsets = {}
        for oid in sorted(objects):
            offsets[oid] = len(out)
            out += f"{oid} 0 obj\n".encode("latin-1") + objects[oid] + b"\nendobj\n"
        xref_at = len(out)
        max_id = max(objects) + 1
        out += f"xref\n0 {max_id}\n".encode("latin-1")
        out += b"0000000000 65535 f \n"
        for oid in range(1, max_id):
            if oid in offsets:
                out += f"{offsets[oid]:010d} 00000 n \n".encode("latin-1")
            else:
                out += b"0000000000 65535 f \n"
        out += (f"trailer\n<< /Size {max_id} /Root 1 0 R /Info {info_id} 0 R >>\n"
                f"startxref\n{xref_at}\n%%EOF\n").encode("latin-1")
        return bytes(out)


def render_pdf(scene, path, *, title=None, strict_text=True):
    """Write ``scene`` as a one-page PDF. Returns facts about the file."""
    pdf = _Pdf(scene.width_pt, scene.height_pt, title=title)
    unsupported = []
    for it in scene.items:
        op = it["op"]
        try:
            if op == "text":
                pdf.text(it)
            elif op == "line":
                pdf.line(it)
            elif op == "rect":
                pdf.rect(it)
            elif op == "poly":
                pdf.poly(it)
            elif op == "marker":
                pdf.marker(it)
            elif op == "image":
                pdf.image(it)
        except PdfTextError as exc:
            if strict_text:
                raise
            unsupported.append(str(exc))
    data = pdf.build()
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(data)
    return {"format": "pdf", "bytes": len(data), "n_text": pdf.facts["n_text"],
            "n_images": len(pdf.xobjects), "unsupported_text": unsupported,
            "page_pt": [scene.width_pt, scene.height_pt]}


def verify_pdf(path):
    """Structural verification: header, EOF, xref offsets, optional pypdf parse."""
    facts = {"ok": False, "problems": [], "parsed_by": None}
    with open(path, "rb") as fh:
        data = fh.read()
    if not data.startswith(b"%PDF-"):
        facts["problems"].append("missing %PDF header")
    if b"%%EOF" not in data[-16:]:
        facts["problems"].append("missing %%EOF trailer")
    try:
        start = int(data.rsplit(b"startxref", 1)[1].split()[0])
        if data[start:start + 4] != b"xref":
            facts["problems"].append("startxref does not point at xref")
    except (IndexError, ValueError):
        facts["problems"].append("startxref missing or unparsable")
    try:
        from pypdf import PdfReader
        reader = PdfReader(path)
        page = reader.pages[0]
        box = page.mediabox
        facts["parsed_by"] = "pypdf"
        facts["pages"] = len(reader.pages)
        facts["mediabox"] = [float(box.width), float(box.height)]
    except ImportError:
        facts["parsed_by"] = "byte-checks-only"
    except Exception as exc:  # pypdf raises many types for broken files
        facts["problems"].append(f"pypdf could not parse: {exc}")
    facts["ok"] = not facts["problems"]
    return facts
