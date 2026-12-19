"""Deterministic text width estimation and font discovery.

Layout must be identical in every backend, so the *estimator* is always used
for layout - never backend-specific font metrics.  Widths are in em units.
"""
from __future__ import annotations

import os
import unicodedata

_NARROW = set("iljtfr.,;:!|'`\"()[]{}")
_WIDE = set("mwMW@%&")


def char_em(ch):
    o = ord(ch)
    if unicodedata.east_asian_width(ch) in ("W", "F") or o > 0x2E7F:
        return 1.0
    if ch == " ":
        return 0.28
    if ch.isdigit():
        return 0.556
    if ch.isupper():
        return 0.68
    if ch.islower():
        return 0.52 if ch not in _NARROW else 0.30
    if ch in _NARROW:
        return 0.30
    if ch in _WIDE:
        return 0.88
    if ch in "−–—×÷±≤≥µμ°":
        return 0.6
    return 0.55


def text_width(s, size_pt, bold=False):
    """Estimated width of ``s`` in points."""
    if not s:
        return 0.0
    em = sum(char_em(ch) for ch in str(s))
    if bold:
        em *= 1.05
    return em * size_pt


def text_height(size_pt):
    """Nominal line height (cap height + descender margin) in points."""
    return size_pt * 1.2


def has_wide_chars(s):
    return any(unicodedata.east_asian_width(ch) in ("W", "F") or ord(ch) > 0x2E7F
               for ch in str(s))


# --------------------------------------------------------------- font discovery
SANS_CANDIDATES = ["DejaVuSans.ttf", "arial.ttf", "segoeui.ttf", "LiberationSans-Regular.ttf",
                   "NotoSans-Regular.ttf", "FreeSans.ttf", "Helvetica.ttc", "Verdana.ttf"]
BOLD_CANDIDATES = ["DejaVuSans-Bold.ttf", "arialbd.ttf", "segoeuib.ttf",
                   "LiberationSans-Bold.ttf", "NotoSans-Bold.ttf", "FreeSansBold.ttf"]
CJK_CANDIDATES = ["msyh.ttc", "msyh.ttf", "simhei.ttf", "simsun.ttc", "msjh.ttc",
                  "NotoSansCJK-Regular.ttc", "NotoSansSC-Regular.otf", "NotoSansCJKsc-Regular.otf",
                  "SourceHanSansSC-Regular.otf", "wqy-microhei.ttc", "wqy-zenhei.ttc",
                  "DroidSansFallbackFull.ttf", "PingFang.ttc", "hiragino.ttc"]


def _font_dirs():
    dirs = []
    env = os.environ.get("FIGKIT_FONT_DIR")
    if env:
        dirs.extend(p for p in env.split(os.pathsep) if p)
    if os.name == "nt":
        windir = os.environ.get("WINDIR", r"C:\Windows")
        dirs.append(os.path.join(windir, "Fonts"))
    else:
        dirs += ["/usr/share/fonts", "/usr/local/share/fonts",
                 os.path.expanduser("~/.fonts"), os.path.expanduser("~/.local/share/fonts")]
    if os.uname().sysname == "Darwin" if hasattr(os, "uname") else False:
        dirs += ["/System/Library/Fonts", "/Library/Fonts"]
    return [d for d in dirs if os.path.isdir(d)]


class FontSet:
    """Resolved font file paths for raster text (None when unavailable)."""

    def __init__(self, regular=None, bold=None, cjk=None, searched=0):
        self.regular = regular
        self.bold = bold
        self.cjk = cjk
        self.searched = searched

    def for_text(self, s, bold=False, prefer_cjk=False):
        if prefer_cjk or has_wide_chars(s):
            return self.cjk or self.regular
        return (self.bold if bold else None) or self.regular

    def covers(self, s):
        """True when every wide character can be drawn by some resolved font."""
        if not has_wide_chars(s):
            return self.regular is not None
        return self.cjk is not None

    def as_dict(self):
        return {"regular": self.regular, "bold": self.bold, "cjk": self.cjk,
                "n_files_searched": self.searched}


_CACHE = {}


def _walk_fonts(dirs):
    found = {}
    n = 0
    for d in dirs:
        for root, _dirs, files in os.walk(d):
            for f in files:
                if f.lower().endswith((".ttf", ".ttc", ".otf")):
                    n += 1
                    found.setdefault(f.lower(), os.path.join(root, f))
    return found, n


def discover_fonts(extra_dirs=None):
    key = tuple(extra_dirs or ())
    if key in _CACHE:
        return _CACHE[key]
    dirs = _font_dirs() + list(extra_dirs or [])
    found, n = _walk_fonts(dirs)

    def first(cands):
        for c in cands:
            if c.lower() in found:
                return found[c.lower()]
        return None

    fs = FontSet(regular=first(SANS_CANDIDATES), bold=first(BOLD_CANDIDATES),
                 cjk=first(CJK_CANDIDATES), searched=n)
    _CACHE[key] = fs
    return fs
