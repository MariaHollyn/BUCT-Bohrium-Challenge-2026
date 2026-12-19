"""Colour palettes that survive grayscale printing and colour-vision deficiency."""
from __future__ import annotations

# Okabe & Ito (2018) - designed to be distinguishable for the three common
# types of colour-vision deficiency.  Order puts dark blue first (best on white).
# Ordered to alternate light and dark so the first 3-4 series also differ in
# luminance (grayscale printing), not only in hue.
CATEGORICAL = ["#0072B2", "#E69F00", "#009E73", "#CC79A7", "#56B4E9",
               "#D55E00", "#F0E442", "#000000", "#999999"]

SEQUENTIAL_STOPS = ["#440154", "#414487", "#2A788E", "#22A884", "#7AD151", "#FDE725"]
DIVERGING_STOPS = ["#2166AC", "#67A9CF", "#D1E5F0", "#F7F7F7", "#FDDBC7", "#EF8A62", "#B2182B"]
GRAYSCALE_STOPS = ["#FFFFFF", "#000000"]


def _hex_rgb(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4))


def _rgb_hex(rgb):
    return "#" + "".join(f"{max(0, min(255, round(c * 255))):02X}" for c in rgb)


def interpolate(stops, t):
    """Linear interpolation across a stop list, t in [0, 1]."""
    t = max(0.0, min(1.0, t))
    if len(stops) == 1:
        return stops[0]
    pos = t * (len(stops) - 1)
    i = min(int(pos), len(stops) - 2)
    frac = pos - i
    a, b = _hex_rgb(stops[i]), _hex_rgb(stops[i + 1])
    return _rgb_hex(tuple(a[k] + (b[k] - a[k]) * frac for k in range(3)))


def sequential(t):
    return interpolate(SEQUENTIAL_STOPS, t)


def diverging(t):
    return interpolate(DIVERGING_STOPS, t)


def grayscale(t):
    return interpolate(GRAYSCALE_STOPS, t)


def categorical(n):
    """n colours, cycling only after the designed palette is exhausted."""
    out = []
    for i in range(n):
        out.append(CATEGORICAL[i] if i < len(CATEGORICAL) else interpolate(SEQUENTIAL_STOPS, (i % 9) / 8))
    return out


def luminance(hex_color):
    """WCAG relative luminance."""
    r, g, b = _hex_rgb(hex_color)
    def lin(c):
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b)


def min_gray_gap(colors):
    """Smallest luminance gap between any two colours (print check)."""
    lums = sorted(luminance(c) for c in colors)
    if len(lums) < 2:
        return 1.0
    return min(b - a for a, b in zip(lums, lums[1:]))


def is_light(hex_color, threshold=0.6):
    return luminance(hex_color) > threshold
