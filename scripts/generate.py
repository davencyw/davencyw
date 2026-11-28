#!/usr/bin/env python3
"""Render the profile README cards as SVGs.

Reads profile.json and writes assets/header.svg, assets/project-<n>.svg and
README.md. Only the look is generated; all wording comes from profile.json.
Stdlib only.
"""

import hashlib
import json
import math
import random
from pathlib import Path
from xml.sax.saxutils import escape

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets"

SANS = "-apple-system, BlinkMacSystemFont, 'Segoe UI', 'Helvetica Neue', Helvetica, Arial, sans-serif"
MONO = "ui-monospace, SFMono-Regular, 'SF Mono', Menlo, Consolas, 'Liberation Mono', monospace"

# palette
BG = "#0a0e15"
PANEL = "#0e131c"
BAR = "#111823"
LINE = "#1f2937"
TEXT = "#e6edf3"
DIM = "#7d8ba1"
SOFT = "#aab6c6"
ACCENT = "#8cc4f2"
ACCENT_INK = "#071a3d"

# halftone colour ramp, dark -> light (sampled from the reference wallpaper)
RAMP = [
    (0.00, (5, 8, 14)),
    (0.14, (7, 20, 48)),
    (0.30, (10, 42, 104)),
    (0.48, (24, 86, 164)),
    (0.64, (80, 146, 205)),
    (0.80, (166, 205, 232)),
    (1.00, (228, 236, 234)),
]
LEVELS = 14


# ---------------------------------------------------------------- noise

class Noise:
    """Smooth 2D value noise."""

    def __init__(self, seed, size=64):
        rnd = random.Random(seed)
        self.n = size
        self.g = [[rnd.random() for _ in range(size)] for _ in range(size)]

    def __call__(self, x, y):
        n = self.n
        x0, y0 = math.floor(x), math.floor(y)
        fx, fy = x - x0, y - y0
        fx, fy = fx * fx * (3 - 2 * fx), fy * fy * (3 - 2 * fy)
        g = self.g
        a = g[y0 % n][x0 % n]
        b = g[y0 % n][(x0 + 1) % n]
        c = g[(y0 + 1) % n][x0 % n]
        d = g[(y0 + 1) % n][(x0 + 1) % n]
        return (a * (1 - fx) + b * fx) * (1 - fy) + (c * (1 - fx) + d * fx) * fy

    def fbm(self, x, y, octaves=3):
        s, amp, tot = 0.0, 1.0, 0.0
        for i in range(octaves):
            s += amp * self(x * 2 ** i + i * 17.3, y * 2 ** i + i * 9.1)
            tot += amp
            amp *= 0.5
        return s / tot


def clamp(v, lo=0.0, hi=1.0):
    return lo if v < lo else hi if v > hi else v


def smooth(e0, e1, v):
    t = clamp((v - e0) / (e1 - e0))
    return t * t * (3 - 2 * t)


def ramp(v):
    for (p0, c0), (p1, c1) in zip(RAMP, RAMP[1:]):
        if v <= p1:
            t = (v - p0) / (p1 - p0)
            return "#%02x%02x%02x" % tuple(round(a + (b - a) * t) for a, b in zip(c0, c1))
    return "#%02x%02x%02x" % RAMP[-1][1]


# ---------------------------------------------------------------- fields
# Each field maps pixel coords (x, y) in a w*h box to brightness in [0, 1].

def field_diag(w, h, seed, slope=1.3, offset=0.16):
    nz = Noise(seed)

    def f(x, y):
        u, v = x / w, y / h
        warp = (nz.fbm(u * 2.2, v * 2.2) - 0.5) * 0.55
        # distance along the diagonal: light top-left, deep blue then black bottom-right
        d = (u * w + v * h * slope) / (w + h * slope) - offset + warp
        val = 1.0 - smooth(-0.3, 0.6, d)
        # glossy light-blue band riding just ahead of the edge
        val += 0.18 * math.exp(-((d - 0.06) / 0.08) ** 2)
        # pale blue streak inside the light region, like the wallpaper
        val -= 0.2 * math.exp(-((d + 0.2) / 0.06) ** 2)
        return clamp(val)

    return f


def field_denoise(w, h, seed):
    """Random static on the left that resolves into a clean band on the right."""
    rnd = random.Random(seed)
    nz = Noise(seed)
    cache = {}

    def f(x, y):
        u = x / w
        clean = smooth(0.25, 0.75, u)
        key = (round(x), round(y))
        if key not in cache:
            cache[key] = rnd.random()
        static = cache[key] ** 2.2
        centre = h * (0.5 + 0.12 * math.sin(u * math.pi * 1.6 + 0.6))
        band = math.exp(-((y - centre) / (h * 0.16)) ** 2)
        band = band * (0.75 + 0.25 * nz.fbm(x / 40, y / 40))
        return clamp(static * (1 - clean) * 0.9 + band * clean)

    return f


FIELDS = {"diag": field_diag, "denoise": field_denoise}


# ---------------------------------------------------------------- halftone

def halftone(x0, y0, w, h, field, pitch, fade_bottom=0.0, min_level=1):
    """Square-grid halftone dots. Returns SVG paths, one per brightness level.

    Each dot is a zero-length segment with a round cap, which keeps files small.
    """
    buckets = {}
    cols, rows = int(w // pitch), int(h // pitch)
    ox = x0 + (w - cols * pitch) / 2 + pitch / 2
    oy = y0 + (h - rows * pitch) / 2 + pitch / 2
    for j in range(rows):
        cy = oy + j * pitch
        fade = 1.0
        if fade_bottom:
            fade = 1.0 - smooth(1.0 - fade_bottom, 1.0, j / max(rows - 1, 1))
        for i in range(cols):
            cx = ox + i * pitch
            v = field(cx - x0, cy - y0) * fade
            lvl = round(v * (LEVELS - 1))
            if lvl < min_level:
                continue
            buckets.setdefault(lvl, []).append(f"M{cx:g} {cy:g}h0")
    out = []
    for lvl in sorted(buckets):
        v = lvl / (LEVELS - 1)
        dia = pitch * (0.42 + 0.48 * v)
        out.append(
            f'<path stroke="{ramp(v)}" stroke-width="{dia:.2f}" stroke-linecap="round" '
            f'd="{"".join(buckets[lvl])}"/>'
        )
    return "\n".join(out)


# ---------------------------------------------------------------- svg bits

def style():
    return f"""<style>
  .s {{ font-family: {SANS}; }}
  .m {{ font-family: {MONO}; }}
  .lbl {{ font-family: {MONO}; font-size: 10.5px; letter-spacing: 1.2px; fill: {DIM}; }}
  .val {{ font-family: {MONO}; font-size: 14px; font-weight: 700; fill: {TEXT}; }}
</style>"""


def t(x, y, s, cls="", size=None, fill=None, weight=None, anchor=None, extra=""):
    attrs = [f'x="{x}"', f'y="{y}"']
    if cls:
        attrs.append(f'class="{cls}"')
    if size:
        attrs.append(f'font-size="{size}"')
    if fill:
        attrs.append(f'fill="{fill}"')
    if weight:
        attrs.append(f'font-weight="{weight}"')
    if anchor:
        attrs.append(f'text-anchor="{anchor}"')
    if extra:
        attrs.append(extra)
    return f"<text {' '.join(attrs)}>{escape(str(s))}</text>"


def wrap(text, width):
    words, lines, cur = text.split(), [], ""
    for w in words:
        if len(cur) + len(w) + (1 if cur else 0) > width:
            lines.append(cur)
            cur = w
        else:
            cur = f"{cur} {w}" if cur else w
    if cur:
        lines.append(cur)
    return lines


def mark(x, y):
    """The little 2x2 dot logo next to the status word, one dot blinking."""
    d = []
    for i, (dx, dy) in enumerate([(0, 0), (6, 0), (0, 6), (6, 6)]):
        anim = ""
        if i == 3:
            anim = '<animate attributeName="opacity" values="1;0.15;1" dur="1.6s" repeatCount="indefinite"/>'
        d.append(f'<rect x="{x + dx}" y="{y + dy}" width="4" height="4" rx="1" fill="{ACCENT}">{anim}</rect>')
    return "".join(d)


# ---------------------------------------------------------------- svg bits

def style():
    return f"""<style>
  .s {{ font-family: {SANS}; }}
  .m {{ font-family: {MONO}; }}
</style>"""


def t(x, y, s, cls="", size=None, fill=None, weight=None, anchor=None, extra=""):
    attrs = [f'x="{x}"', f'y="{y}"']
    if cls:
        attrs.append(f'class="{cls}"')
    if size:
        attrs.append(f'font-size="{size}"')
    if fill:
        attrs.append(f'fill="{fill}"')
    if weight:
        attrs.append(f'font-weight="{weight}"')
    if anchor:
        attrs.append(f'text-anchor="{anchor}"')
    if extra:
        attrs.append(extra)
    return f"<text {' '.join(attrs)}>{escape(str(s))}</text>"


def mark(x, y):
    """Little 2x2 dot logo, one dot blinking."""
    d = []
    for i, (dx, dy) in enumerate([(0, 0), (6, 0), (0, 6), (6, 6)]):
        anim = ""
        if i == 3:
            anim = '<animate attributeName="opacity" values="1;0.15;1" dur="1.6s" repeatCount="indefinite"/>'
        d.append(f'<rect x="{x + dx}" y="{y + dy}" width="4" height="4" rx="1" fill="{ACCENT}">{anim}</rect>')
    return "".join(d)


def frame_open(W, H, label):
    return [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" role="img" aria-label="{escape(label)}">',
        style(),
        f'<defs><clipPath id="clip"><rect width="{W}" height="{H}" rx="8"/></clipPath></defs>',
        '<g clip-path="url(#clip)">',
        f'<rect width="{W}" height="{H}" fill="{BG}"/>',
    ]


def frame_close(W, H):
    return [
        "</g>",
        f'<rect x="0.5" y="0.5" width="{W - 1}" height="{H - 1}" rx="8" fill="none" stroke="{LINE}"/>',
        "</svg>",
    ]


def top_bar(W, TOP, left, right=""):
    p = [
        f'<rect width="{W}" height="{TOP}" fill="{BAR}"/>',
        mark(14, 13),
        t(32, 23, left, "m", 13, TEXT, 700),
        f'<line x1="0" y1="{TOP}" x2="{W}" y2="{TOP}" stroke="{LINE}"/>',
    ]
    if right:
        p.append(t(W - 14, 23, right, "m", 11.5, DIM, anchor="end"))
    return p


# ---------------------------------------------------------------- header

def header(cfg):
    W, TOP, BAN, PAN = 840, 0, 220, 150
    H = TOP + BAN + PAN
    banner = halftone(0, TOP, W, BAN, field_diag(W, BAN, seed=7), pitch=6, fade_bottom=0.35)

    p = frame_open(W, H, f'{cfg["greeting"]} {cfg["role"]}')
    p += [
        f"""<defs>
  <linearGradient id="sheen" gradientUnits="userSpaceOnUse" x1="0" y1="{TOP}" x2="{W}" y2="{TOP + BAN}">
    <stop offset="0" stop-color="#fff" stop-opacity="0"/>
    <stop offset="0.45" stop-color="#fff" stop-opacity="0"/>
    <stop offset="0.5" stop-color="#fff" stop-opacity="0.55"/>
    <stop offset="0.55" stop-color="#fff" stop-opacity="0"/>
    <stop offset="1" stop-color="#fff" stop-opacity="0"/>
    <animateTransform attributeName="gradientTransform" type="translate"
      values="-{W} 0; {W} 0" dur="7s" repeatCount="indefinite"/>
  </linearGradient>
  <mask id="dots" maskUnits="userSpaceOnUse" x="0" y="{TOP}" width="{W}" height="{BAN}">
    <use href="#banner"/>
  </mask>
</defs>""",
        f'<g id="banner">{banner}</g>',
        f'<rect x="0" y="{TOP}" width="{W}" height="{BAN}" fill="url(#sheen)" mask="url(#dots)"/>',
        f'<rect x="0" y="{TOP + BAN}" width="{W}" height="{PAN}" fill="{PANEL}"/>',
        f'<line x1="0" y1="{TOP + BAN}" x2="{W}" y2="{TOP + BAN}" stroke="{LINE}"/>',
        t(28, TOP + BAN + 52, cfg["greeting"], "s", 22, SOFT),
        t(26, TOP + BAN + 112, cfg["role"], "s", 52, TEXT, 500, extra='letter-spacing="-1.2"'),
    ]
    p += frame_close(W, H)
    return "\n".join(p)


# ---------------------------------------------------------------- project card

def project_card(section, proj, seed):
    W, TOP, PRE, BODY = 840, 36, 150, 118
    H = TOP + PRE + BODY
    field = FIELDS[proj.get("pattern", "diag")](W, PRE, seed)
    dots = halftone(0, TOP, W, PRE, field, pitch=5)
    y = TOP + PRE
    title = f'{proj["emoji"]} {proj["title"]}' if proj.get("emoji") else proj["title"]

    bx, by, bs = W - 24 - 44, y + BODY / 2 - 22, 44
    p = frame_open(W, H, f'{proj["title"]} - {proj["description"]}')
    p += top_bar(W, TOP, section)
    p += [
        dots,
        f'<rect x="0" y="{y}" width="{W}" height="{BODY}" fill="{PANEL}"/>',
        f'<line x1="0" y1="{y}" x2="{W}" y2="{y}" stroke="{LINE}"/>',
        t(26, y + 52, title, "s", 30, TEXT, 600, extra='letter-spacing="-0.6"'),
        t(28, y + 84, proj["description"], "s", 17, SOFT),
        # arrow button
        f'<rect x="{bx}" y="{by:g}" width="{bs}" height="{bs}" rx="3" fill="{ACCENT}"/>',
        f'<path d="M{bx + 15} {by + 29:g}L{bx + 29} {by + 15:g}M{bx + 18} {by + 15:g}H{bx + 29}V{by + 26:g}" '
        f'stroke="{ACCENT_INK}" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round" fill="none"/>',
    ]
    p += frame_close(W, H)
    return "\n".join(p)


# ---------------------------------------------------------------- readme

def asset_url(fname):
    """Relative asset path with a content hash, so browsers and GitHub's cache refetch on change."""
    digest = hashlib.sha256((ASSETS / fname).read_bytes()).hexdigest()[:10]
    return f"assets/{fname}?v={digest}"


def readme(cfg, files):
    out = [
        "<!-- generated by scripts/generate.py from profile.json, edit those instead -->",
        f'<p><img src="{asset_url('header.svg')}" width="100%" alt="{escape(cfg["greeting"])} {escape(cfg["role"])}"></p>',
        "",
    ]
    for proj, fname in files:
        alt = f'{proj.get("emoji", "")} {proj["title"]} - {proj["description"]}'.strip()
        out.append(f'<p><a href="{proj["link"]}"><img src="{asset_url(fname)}" width="100%" alt="{escape(alt)}"></a></p>')
        out.append("")
    return "\n".join(out)


def main():
    cfg = json.loads((ROOT / "profile.json").read_text())
    ASSETS.mkdir(exist_ok=True)
    for old in ASSETS.glob("*.svg"):
        old.unlink()
    (ASSETS / "header.svg").write_text(header(cfg))

    files = []
    for k, proj in enumerate(cfg["projects"]):
        fname = f"project-{k + 1}.svg"
        (ASSETS / fname).write_text(project_card(cfg["section"], proj, seed=101 + k * 13))
        files.append((proj, fname))

    (ROOT / "README.md").write_text(readme(cfg, files))
    for f in sorted(ASSETS.iterdir()):
        print(f"{f.stat().st_size / 1024:7.1f} KB  {f.name}")


if __name__ == "__main__":
    main()
