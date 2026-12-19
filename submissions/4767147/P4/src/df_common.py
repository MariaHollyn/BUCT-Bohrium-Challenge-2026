#!/usr/bin/env python3
"""Shared helpers for DeckForge: text metrics, numbers, colors, fonts, IO.

Only the Python standard library is required here.  Optional third-party
modules are imported lazily so the Skill still runs in a bare environment.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import sys
import time
import unicodedata
from pathlib import Path

EMU_PER_INCH = 914400
EMU_PER_PT = 12700


# --------------------------------------------------------------------------
# IO
# --------------------------------------------------------------------------
def ensure_dir(path: str | Path) -> Path:
    path = Path(path)
    path.mkdir(parents=True, exist_ok=True)
    return path


def load_json(path: str | Path, default=None):
    path = Path(path)
    if not path.exists():
        return default
    with path.open("r", encoding="utf-8-sig") as handle:
        return json.load(handle)


def save_json(path: str | Path, data) -> Path:
    path = Path(path)
    ensure_dir(path.parent)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2, sort_keys=False)
        handle.write("\n")
    return path


def save_text(path: str | Path, text: str) -> Path:
    path = Path(path)
    ensure_dir(path.parent)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
    return path


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def is_picture(shape) -> bool:
    # A filled PowerPoint picture placeholder is a p:pic but python-pptx
    # still reports shape_type=PLACEHOLDER. Empty placeholders are p:sp.
    return shape._element.tag == "{http://schemas.openxmlformats.org/presentationml/2006/main}pic"


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def fingerprint(path: str | Path) -> dict:
    """Content fingerprint used in the traceable source records."""
    path = Path(path)
    info = {"name": path.name, "size": path.stat().st_size, "sha256": sha256_file(path)}
    return info


def display_path(path: str | Path, roots: list[str | Path] | None = None) -> str:
    """Return a portable path label: relative to a known root when possible."""
    path = Path(path).resolve()
    for root in roots or []:
        try:
            return path.relative_to(Path(root).resolve()).as_posix()
        except ValueError:
            continue
    return path.name


def slugify(text: str, limit: int = 60) -> str:
    text = unicodedata.normalize("NFKC", text or "")
    text = re.sub(r"[^\w\u4e00-\u9fff-]+", "-", text, flags=re.UNICODE)
    text = re.sub(r"-{2,}", "-", text).strip("-")
    return (text or "slide")[:limit]


# --------------------------------------------------------------------------
# Units
# --------------------------------------------------------------------------
def emu_to_in(value) -> float:
    return round((value or 0) / EMU_PER_INCH, 4)


def in_to_emu(value: float) -> int:
    return int(round(value * EMU_PER_INCH))


def emu_to_pt(value) -> float:
    return round((value or 0) / EMU_PER_PT, 2)


def pt_to_emu(value: float) -> int:
    return int(round(value * EMU_PER_PT))


# --------------------------------------------------------------------------
# Text metrics (deterministic, font-file independent)
# --------------------------------------------------------------------------
# Per-character advance width in em units.  Conservative on purpose: a
# slightly wider estimate shrinks text a little early instead of overflowing.
_NARROW = set("iljtfrI.,:;'|!()[]{}")
_WIDE = set("mwMW@%&")


def char_width_em(ch: str) -> float:
    if ch == "\t":
        return 2.0
    if ch == " ":
        return 0.30
    if ch == "\u3000":
        return 1.0
    if unicodedata.east_asian_width(ch) in ("W", "F"):
        return 1.0
    if ch.isdigit():
        return 0.56
    if ch.isupper():
        return 0.66
    if ch.islower():
        return 0.52
    if ch in _NARROW:
        return 0.28
    if ch in _WIDE:
        return 0.86
    if ch in "\\/":
        return 0.45
    if ord(ch) < 32:
        return 0.0
    return 0.42


def measure_text_pt(text: str, size_pt: float, bold: bool = False) -> float:
    width = sum(char_width_em(ch) for ch in text) * size_pt
    return width * (1.05 if bold else 1.0)


def wrap_line_count(text: str, size_pt: float, width_pt: float, bold: bool = False) -> int:
    """Greedy line count: CJK breaks per character, Latin breaks on spaces."""
    if width_pt <= 0:
        return 1
    if not text:
        return 1
    tokens = re.findall(r"[\u2e80-\u9fff\uf900-\ufaff\uff00-\uffef]|[^\s\u2e80-\u9fff\uf900-\ufaff\uff00-\uffef]+|\s+", text)
    lines, current = 1, 0.0
    for token in tokens:
        token_width = measure_text_pt(token, size_pt, bold)
        if token.isspace():
            current += token_width
            continue
        if current + token_width > width_pt and current > 0:
            lines += 1
            current = token_width
        else:
            current += token_width
        # A single token wider than the line still needs one line per chunk.
        while current > width_pt and lines < 200:
            lines += 1
            current -= width_pt
    return lines


def paragraph_height_pt(size_pt: float, lines: int, line_spacing: float = 1.0,
                        space_before_pt: float = 0.0, space_after_pt: float = 0.0) -> float:
    # PowerPoint single spacing is roughly 1.2 em for typical fonts.
    return lines * size_pt * 1.2 * line_spacing + space_before_pt + space_after_pt


def block_height_pt(paragraphs: list[dict], width_pt: float) -> float:
    """Estimate rendered height of a paragraph list.

    Each paragraph: {text, size, level?, bold?, line_spacing?, space_before?,
    space_after?, indent_pt?}
    """
    total = 0.0
    for para in paragraphs:
        size = float(para.get("size") or 18)
        indent = float(para.get("indent_pt") or 0)
        lines = wrap_line_count(para.get("text") or "", size, width_pt - indent, bool(para.get("bold")))
        total += paragraph_height_pt(
            size, lines,
            line_spacing=float(para.get("line_spacing") or 1.0),
            space_before_pt=float(para.get("space_before") or 0),
            space_after_pt=float(para.get("space_after") or 0),
        )
    return total


# --------------------------------------------------------------------------
# Numbers
# --------------------------------------------------------------------------
_NUM_RE = re.compile(r"(?<![\w.])[-+\u2212]?\d{1,3}(?:,\d{3})+(?:\.\d+)?%?|(?<![\w.])[-+\u2212]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?%?")


def normalize_number(token: str) -> str:
    token = token.replace("\u2212", "-").replace("\u2013", "-").replace("\u2014", "-")
    token = unicodedata.normalize("NFKC", token).replace(",", "")
    token = token.rstrip(".")
    try:
        if token.endswith("%"):
            value = float(token[:-1])
            return _trim_float(value) + "%"
        value = float(token)
        return _trim_float(value)
    except ValueError:
        return token


def _trim_float(value: float) -> str:
    if value == int(value) and abs(value) < 1e15:
        return str(int(value))
    text = f"{value:.6f}".rstrip("0").rstrip(".")
    return text


def number_variants(normalized: str) -> set[str]:
    """Matching variants: 35% also matches 0.35 and vice versa."""
    variants = {normalized}
    try:
        if normalized.endswith("%"):
            frac = float(normalized[:-1]) / 100.0
            variants.add(_trim_float(frac))
        else:
            frac = float(normalized)
            variants.add(_trim_float(frac * 100) + "%")
    except ValueError:
        pass
    return variants


def extract_numbers(text: str) -> list[str]:
    return [normalize_number(m.group(0)) for m in _NUM_RE.finditer(text or "")]


# --------------------------------------------------------------------------
# Text normalisation for matching / verification
# --------------------------------------------------------------------------
def normalize_for_match(text: str) -> str:
    text = unicodedata.normalize("NFKC", text or "")
    text = re.sub(r"\s+", "", text)
    return text.lower()


def token_set(text: str) -> set[str]:
    text = unicodedata.normalize("NFKC", text or "").lower()
    latin = re.findall(r"[a-z0-9][a-z0-9._-]*", text)
    cjk = re.findall(r"[\u4e00-\u9fff]", text)
    return set(latin) | set(cjk)


def jaccard(a: set, b: set) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


# --------------------------------------------------------------------------
# Colors
# --------------------------------------------------------------------------
def hex_to_rgb(value: str) -> tuple[int, int, int]:
    value = (value or "").strip().lstrip("#")
    if len(value) == 3:
        value = "".join(ch * 2 for ch in value)
    if len(value) != 6:
        return (0, 0, 0)
    return tuple(int(value[i:i + 2], 16) for i in (0, 2, 4))


def relative_luminance(rgb: tuple[int, int, int]) -> float:
    def channel(c: int) -> float:
        c = c / 255.0
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (channel(c) for c in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast_ratio(fg: str, bg: str) -> float:
    l1 = relative_luminance(hex_to_rgb(fg))
    l2 = relative_luminance(hex_to_rgb(bg))
    light, dark = max(l1, l2), min(l1, l2)
    return round((light + 0.05) / (dark + 0.05), 2)


def best_text_color(bg_hex: str, candidates: dict[str, str]) -> tuple[str, str, float]:
    """Pick the candidate (name, hex) with the best contrast on bg_hex."""
    scored = []
    for name, value in candidates.items():
        score = contrast_ratio(value, bg_hex)
        scored.append((score, name, value))
    scored.sort(reverse=True)
    score, name, value = scored[0]
    return name, value, score


# --------------------------------------------------------------------------
# Fonts
# --------------------------------------------------------------------------
THEME_FONT_REF = {"major_latin": "+mj-lt", "major_ea": "+mj-ea",
                  "minor_latin": "+mn-lt", "minor_ea": "+mn-ea"}

# Declared, documented fallback chain used when the template font is absent.
FONT_FALLBACK = {
    "microsoft yahei": ["Noto Sans CJK SC", "Source Han Sans SC", "SimHei", "Arial Unicode MS", "DejaVu Sans"],
    "微软雅黑": ["Noto Sans CJK SC", "Source Han Sans SC", "SimHei", "Arial Unicode MS", "DejaVu Sans"],
    "simsun": ["Noto Serif CJK SC", "Source Han Serif SC", "SimSun", "Times New Roman"],
    "宋体": ["Noto Serif CJK SC", "Source Han Serif SC", "Times New Roman"],
    "simhei": ["Noto Sans CJK SC", "Source Han Sans SC", "DejaVu Sans"],
    "黑体": ["Noto Sans CJK SC", "Source Han Sans SC", "DejaVu Sans"],
    "arial": ["Liberation Sans", "DejaVu Sans"],
    "calibri": ["Carlito", "Liberation Sans", "DejaVu Sans"],
    "times new roman": ["Liberation Serif", "DejaVu Serif"],
    "cambria": ["Caladea", "Liberation Serif"],
    "consolas": ["DejaVu Sans Mono", "Liberation Mono"],
}

# Family name -> file-stem aliases (font files rarely carry the marketing name).
FONT_FILE_ALIASES = {
    "microsoft yahei": ["msyh", "msyhbd", "msyhl"],
    "微软雅黑": ["msyh", "msyhbd", "msyhl"],
    "simsun": ["simsun"],
    "宋体": ["simsun"],
    "simhei": ["simhei"],
    "黑体": ["simhei"],
    "arial": ["arial", "ariblk"],
    "calibri": ["calibri"],
    "georgia": ["georgia"],
    "times new roman": ["times"],
    "cambria": ["cambria"],
    "consolas": ["consola"],
    "noto sans cjk sc": ["notosanscjk", "notosanssc"],
    "source han sans sc": ["sourcehansans", "sourcehansanssc"],
}


def font_search_dirs() -> list[Path]:
    dirs: list[Path] = []
    env = os.environ.get("DECKFORGE_FONT_DIRS")
    if env:
        dirs.extend(Path(p) for p in env.split(os.pathsep) if p)
    if sys.platform.startswith("win"):
        windir = os.environ.get("WINDIR", r"C:\Windows")
        dirs.append(Path(windir) / "Fonts")
        local = os.environ.get("LOCALAPPDATA")
        if local:
            dirs.append(Path(local) / "Microsoft" / "Windows" / "Fonts")
    else:
        dirs.extend([Path("/usr/share/fonts"), Path("/usr/local/share/fonts"),
                     Path.home() / ".fonts", Path.home() / ".local/share/fonts"])
    return [d for d in dirs if d.is_dir()]


def installed_font_files() -> list[str]:
    names: list[str] = []
    for directory in font_search_dirs():
        try:
            for path in directory.rglob("*"):
                if path.suffix.lower() in {".ttf", ".ttc", ".otf", ".otc", ".pfb", ".dfont"}:
                    names.append(path.name.lower())
        except OSError:
            continue
    return sorted(set(names))


def font_available(family: str, font_files: list[str]) -> bool | None:
    """True/False when decidable, None when the font list is unavailable."""
    if not font_files:
        return None
    key = re.sub(r"[^a-z0-9]+", "", (family or "").lower())
    if not key:
        return None
    aliases = FONT_FILE_ALIASES.get((family or "").strip().lower(), [])
    for name in font_files:
        stem = re.sub(r"[^a-z0-9]+", "", Path(name).stem.lower())
        if key and (key in stem or stem in key) and len(stem) > 2:
            return True
        if any(alias and alias in stem for alias in aliases):
            return True
    return False


def fallback_chain(family: str) -> list[str]:
    key = (family or "").strip().lower()
    return FONT_FALLBACK.get(key, ["Noto Sans", "DejaVu Sans", "Arial"])


# --------------------------------------------------------------------------
# External commands
# --------------------------------------------------------------------------
def which(name: str) -> str | None:
    return shutil.which(name)


def find_soffice() -> str | None:
    for env_name in ("DECKFORGE_SOFFICE", "SOFFICE_BIN"):
        value = os.environ.get(env_name)
        if value and Path(value).exists():
            return value
    for candidate in ("soffice", "libreoffice", "soffice.exe"):
        found = shutil.which(candidate)
        if found:
            return found
    common = [
        r"C:\Program Files\LibreOffice\program\soffice.exe",
        r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
        "/usr/bin/soffice", "/usr/bin/libreoffice", "/opt/libreoffice/program/soffice",
        "/Applications/LibreOffice.app/Contents/MacOS/soffice",
    ]
    for candidate in common:
        if Path(candidate).exists():
            return candidate
    return None


def find_pdftoppm() -> str | None:
    return shutil.which("pdftoppm") or shutil.which("pdftoppm.exe")


def run_command(cmd: list[str], timeout: int = 180, cwd: str | Path | None = None) -> dict:
    started = time.time()
    try:
        with tempfile.TemporaryFile() as stdout, tempfile.TemporaryFile() as stderr:
            proc = subprocess.run(cmd, cwd=str(cwd) if cwd else None, stdin=subprocess.DEVNULL,
                                  stdout=stdout, stderr=stderr, timeout=timeout)
            stdout.seek(0)
            stderr.seek(0)
            out_text = stdout.read().decode('utf-8', 'replace')
            err_text = stderr.read().decode('utf-8', 'replace')
        return {
            "cmd": [Path(cmd[0]).name] + [str(c) for c in cmd[1:]],
            "returncode": proc.returncode,
            "stdout": out_text[-4000:],
            "stderr": err_text[-4000:],
            "duration_s": round(time.time() - started, 2),
            "timed_out": False,
        }
    except subprocess.TimeoutExpired:
        return {"cmd": [Path(cmd[0]).name] + [str(c) for c in cmd[1:]], "returncode": -1,
                "stdout": "", "stderr": f"timeout after {timeout}s", "duration_s": round(time.time() - started, 2),
                "timed_out": True}
    except OSError as exc:
        return {"cmd": [Path(cmd[0]).name] + [str(c) for c in cmd[1:]], "returncode": -2,
                "stdout": "", "stderr": str(exc), "duration_s": round(time.time() - started, 2),
                "timed_out": False}


def read_text_file(path: str | Path) -> str:
    data = Path(path).read_bytes()
    for encoding in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def xml_attr(value) -> str:
    return "" if value is None else str(value)


def median(values: list[float]) -> float:
    if not values:
        return 0.0
    values = sorted(values)
    mid = len(values) // 2
    if len(values) % 2:
        return values[mid]
    return (values[mid - 1] + values[mid]) / 2


def clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def round_half(value: float) -> float:
    return math.floor(value * 2 + 0.5) / 2
