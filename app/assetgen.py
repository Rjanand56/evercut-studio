"""Procedural asset generator for EverCut Studio.

Generates every bundled asset locally so no third-party (or proprietary) media
is redistributed:

  * assets/stickers/*.png   vector-style RGBA stickers with transparency
  * assets/icon.png         application icon
  * assets/sounds/*.wav     synthesized SFX and music loops (48 kHz stereo 16-bit)
  * assets/samples/*.mp4    short demo clips rendered with FFmpeg lavfi sources

Run directly (``python -m app.assetgen``) or call :func:`ensure_assets` at
startup; generation is skipped when the manifest is current.
"""
from __future__ import annotations

import json
import math
import struct
import subprocess
import sys
import wave
import zlib
from pathlib import Path

import numpy as np

from . import catalog
from .config import ASSETS_DIR, CACHE_DIR, FFMPEG

MANIFEST = ASSETS_DIR / ".assets_manifest.json"
ASSET_VERSION = 6

# ===========================================================================
# PNG helpers
# ===========================================================================


def write_png(path: Path, rgba: np.ndarray) -> None:
    """Write an HxWx4 uint8 RGBA array as a PNG (stdlib zlib only)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    h, w, _ = rgba.shape
    raw = b"".join(b"\x00" + rgba[y].tobytes() for y in range(h))

    def chunk(tag: bytes, data: bytes) -> bytes:
        return (struct.pack(">I", len(data)) + tag + data +
                struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    ihdr = struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)
    png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) +
           chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))
    path.write_bytes(png)


def hexc(c: str) -> np.ndarray:
    c = c.lstrip("#")
    return np.array([int(c[i:i + 2], 16) for i in (0, 2, 4)], dtype=np.float64) / 255.0


# ===========================================================================
# Tiny vector rasterizer (premultiplied straight-over compositing)
# ===========================================================================
SS = 2
SIZE = 256


class Layer:
    def __init__(self, n: int):
        self.n = n
        self.rgb = np.zeros((n, n, 3))
        self.a = np.zeros((n, n))

    def paint(self, mask, color, alpha: float = 1.0) -> None:
        sa = np.asarray(mask, dtype=np.float64) * alpha
        col = color if isinstance(color, np.ndarray) else np.array(color, dtype=np.float64)
        self.rgb = col * sa[..., None] + self.rgb * (1.0 - sa)[..., None]
        self.a = sa + self.a * (1.0 - sa)

    def to_rgba(self, size: int = SIZE) -> np.ndarray:
        ss = self.n // size
        pm = np.concatenate([np.clip(self.rgb, 0, 1), np.clip(self.a, 0, 1)[..., None]], axis=-1)
        small = pm.reshape(size, ss, size, ss, 4).mean(axis=(1, 3))
        a = small[..., 3]
        rgb = np.where(a[..., None] > 1e-6, small[..., :3] / np.maximum(a[..., None], 1e-6), 0.0)
        out = np.dstack([np.clip(rgb, 0, 1), a])
        return (out * 255.0 + 0.5).astype(np.uint8)


def grid(n: int):
    c = (np.arange(n) + 0.5) / n * 2.0 - 1.0
    X, Y = np.meshgrid(c, -c)  # Y points up
    return X, Y


def grad(X, Y, c0: str, c1: str, y0: float = -1.0, y1: float = 1.0) -> np.ndarray:
    t = np.clip((Y - y0) / (y1 - y0), 0.0, 1.0)[..., None]
    return hexc(c0) * (1.0 - t) + hexc(c1) * t


def poly(X, Y, pts) -> np.ndarray:
    inside = np.zeros(X.shape, dtype=bool)
    n = len(pts)
    j = n - 1
    for i in range(n):
        xi, yi = pts[i]
        xj, yj = pts[j]
        cond = ((yi > Y) != (yj > Y)) & (X < (xj - xi) * (Y - yi) / (yj - yi + 1e-12) + xi)
        inside ^= cond
        j = i
    return inside


def circ(X, Y, cx, cy, r) -> np.ndarray:
    return (X - cx) ** 2 + (Y - cy) ** 2 <= r * r


def ell(X, Y, cx, cy, rx, ry, deg: float = 0.0) -> np.ndarray:
    a = math.radians(deg)
    ca, sa = math.cos(a), math.sin(a)
    u = (X - cx) * ca + (Y - cy) * sa
    v = -(X - cx) * sa + (Y - cy) * ca
    return (u / rx) ** 2 + (v / ry) ** 2 <= 1.0


def rrect(X, Y, x0, x1, y0, y1, r) -> np.ndarray:
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    hw, hh = (x1 - x0) / 2, (y1 - y0) / 2
    qx = np.abs(X - cx) - (hw - r)
    qy = np.abs(Y - cy) - (hh - r)
    return np.maximum(qx, 0) ** 2 + np.maximum(qy, 0) ** 2 <= r * r


def capsule(X, Y, p1, p2, r) -> np.ndarray:
    x1, y1 = p1
    x2, y2 = p2
    dx, dy = x2 - x1, y2 - y1
    l2 = dx * dx + dy * dy or 1e-9
    t = np.clip(((X - x1) * dx + (Y - y1) * dy) / l2, 0.0, 1.0)
    return (X - (x1 + t * dx)) ** 2 + (Y - (y1 + t * dy)) ** 2 <= r * r


def ring(X, Y, cx, cy, r, w) -> np.ndarray:
    return circ(X, Y, cx, cy, r) & ~circ(X, Y, cx, cy, r - w)


def star_pts(n: int, R: float, r: float, rot: float = 90.0, cx=0.0, cy=0.0):
    pts = []
    for i in range(2 * n):
        ang = math.radians(rot + i * 180.0 / n)
        rad = R if i % 2 == 0 else r
        pts.append((cx + rad * math.cos(ang), cy + rad * math.sin(ang)))
    return pts


def fwd(pts, deg: float, sx: float = 1.0, sy: float = 1.0, tx: float = 0.0, ty: float = 0.0):
    """Scale, rotate (deg CCW) then translate normalised points."""
    a = math.radians(deg)
    ca, sa = math.cos(a), math.sin(a)
    out = []
    for x, y in pts:
        x, y = x * sx, y * sy
        out.append((x * ca - y * sa + tx, x * sa + y * ca + ty))
    return out


# ===========================================================================
# Stickers (all original vector compositions)
# ===========================================================================


def s_star(X, Y):
    L = Layer(X.shape[0])
    L.paint(poly(X, Y, star_pts(5, 0.88, 0.40, 90, 0, -0.05)), grad(X, Y, "#fff3b0", "#ffb703"))
    L.paint(poly(X, Y, star_pts(5, 0.52, 0.23, 90, 0, -0.05)), (1, 1, 1), 0.20)
    return L


def s_heart(X, Y):
    L = Layer(X.shape[0])
    x = X / 0.93
    y = (Y - 0.02) / 0.93
    m = ((x * x + y * y - 1) ** 3 - x * x * y ** 3) <= 0
    L.paint(m, grad(X, Y, "#ff7ba9", "#d90429"))
    L.paint(ell(X, Y, -0.33, 0.34, 0.13, 0.075, -38), (1, 1, 1), 0.45)
    L.paint(circ(X, Y, -0.46, 0.20, 0.035), (1, 1, 1), 0.4)
    return L


def s_sparkle(X, Y):
    L = Layer(X.shape[0])
    big = star_pts(4, 0.86, 0.20, 90, -0.06, 0.0)
    L.paint(poly(X, Y, big), grad(X, Y, "#d9f8ff", "#4cc9f0"))
    sm = star_pts(4, 0.32, 0.075, 90, 0.56, 0.56)
    L.paint(poly(X, Y, sm), grad(X, Y, "#fff3b0", "#f0a202"))
    sm2 = star_pts(4, 0.2, 0.05, 90, 0.58, -0.58)
    L.paint(poly(X, Y, sm2), grad(X, Y, "#ffffff", "#b8c0ff"))
    return L


def s_crown(X, Y):
    L = Layer(X.shape[0])
    pts = [(-0.82, -0.42), (-0.9, 0.44), (-0.45, 0.0), (0.0, 0.66), (0.45, 0.0), (0.9, 0.44), (0.82, -0.42)]
    L.paint(poly(X, Y, pts), grad(X, Y, "#fff08a", "#f0a202"))
    L.paint(rrect(X, Y, -0.8, 0.8, -0.42, -0.2, 0.05), grad(X, Y, "#e89005", "#c77400", -0.42, -0.2))
    for cx, cy, rr, col in ((-0.9, 0.44, 0.085, "#ff5d8f"), (0.0, 0.66, 0.095, "#ff5d8f"),
                            (0.9, 0.44, 0.085, "#ff5d8f"), (0.0, -0.06, 0.115, "#4cc9f0"),
                            (-0.42, -0.31, 0.05, "#fff3b0"), (0.42, -0.31, 0.05, "#fff3b0"),
                            (-0.14, -0.31, 0.035, "#ff5d8f"), (0.14, -0.31, 0.035, "#ff5d8f")):
        L.paint(circ(X, Y, cx, cy, rr), hexc(col))
    L.paint(circ(X, Y, -0.035, 0.045, 0.04), (1, 1, 1), 0.55)
    L.paint(circ(X, Y, -0.02, 0.70, 0.025), (1, 1, 1), 0.55)
    return L


def s_fire(X, Y):
    L = Layer(X.shape[0])
    outer = [(-0.40, -0.18), (-0.52, -0.48), (-0.36, -0.72), (0.0, -0.86), (0.36, -0.72), (0.52, -0.48),
             (0.42, -0.18), (0.34, 0.12), (0.18, 0.42), (0.08, 0.68), (-0.03, 0.90), (-0.17, 0.58), (-0.34, 0.16)]
    L.paint(poly(X, Y, outer), grad(X, Y, "#ffb703", "#e63900"))
    inner = [(-0.24, -0.34), (-0.31, -0.5), (-0.2, -0.68), (0.0, -0.77), (0.2, -0.68), (0.31, -0.5),
             (0.24, -0.3), (0.16, -0.08), (0.05, 0.14), (-0.02, 0.36), (-0.11, 0.1), (-0.21, -0.12)]
    L.paint(poly(X, Y, inner), grad(X, Y, "#fff8c9", "#ffc300", -0.77, 0.36))
    L.paint(poly(X, Y, [(-0.1, -0.42), (-0.12, -0.56), (0.0, -0.68), (0.12, -0.56), (0.08, -0.4), (0.0, -0.5)]), (1, 1, 1), 0.65)
    return L


def _arrow(X, Y, deg):
    L = Layer(X.shape[0])
    pts = [(-0.82, 0.2), (0.08, 0.2), (0.08, 0.52), (0.86, 0.0), (0.08, -0.52), (0.08, -0.2), (-0.82, -0.2)]
    L.paint(poly(X, Y, fwd(pts, deg)), grad(X, Y, "#8ad8ff", "#2f6bff"))
    hi = [(-0.72, 0.12), (0.04, 0.12), (0.04, 0.04), (-0.72, 0.04)]
    L.paint(poly(X, Y, fwd(hi, deg)), (1, 1, 1), 0.22)
    return L


def s_arrow_right(X, Y):
    return _arrow(X, Y, 0)


def s_arrow_left(X, Y):
    return _arrow(X, Y, 180)


def s_arrow_up(X, Y):
    return _arrow(X, Y, 90)


def s_bubble(X, Y):
    L = Layer(X.shape[0])
    body = rrect(X, Y, -0.84, 0.84, -0.58, 0.72, 0.34) | poly(X, Y, [(-0.46, -0.46), (-0.16, -0.5), (-0.52, -0.9)])
    L.paint(body, grad(X, Y, "#ffffff", "#cfe0ff"))
    for x in (-0.38, 0.0, 0.38):
        L.paint(circ(X, Y, x, 0.06, 0.105), grad(X, Y, "#6ad0ff", "#3d8bfd", 0.16, -0.05))
    L.paint(rrect(X, Y, -0.66, 0.66, 0.38, 0.46, 0.04), (1, 1, 1), 0.75)
    return L


def s_check(X, Y):
    L = Layer(X.shape[0])
    L.paint(circ(X, Y, 0, 0, 0.86), grad(X, Y, "#5ee6a0", "#159a5b"))
    m = capsule(X, Y, (-0.42, 0.02), (-0.12, -0.3), 0.105) | capsule(X, Y, (-0.12, -0.3), (0.46, 0.38), 0.105)
    L.paint(m, (1, 1, 1))
    L.paint(ell(X, Y, -0.3, 0.46, 0.26, 0.12, 35), (1, 1, 1), 0.16)
    return L


def s_cross(X, Y):
    L = Layer(X.shape[0])
    L.paint(circ(X, Y, 0, 0, 0.86), grad(X, Y, "#ff7b7b", "#c62828"))
    m = capsule(X, Y, (-0.35, 0.35), (0.35, -0.35), 0.105) | capsule(X, Y, (-0.35, -0.35), (0.35, 0.35), 0.105)
    L.paint(m, (1, 1, 1))
    L.paint(ell(X, Y, -0.3, 0.46, 0.26, 0.12, 35), (1, 1, 1), 0.16)
    return L


def s_lightning(X, Y):
    L = Layer(X.shape[0])
    pts = [(0.24, 0.9), (-0.52, 0.06), (-0.08, 0.06), (-0.24, -0.9), (0.52, 0.1), (0.06, 0.1)]
    L.paint(poly(X, Y, pts), grad(X, Y, "#fff3b0", "#ffb703"))
    L.paint(poly(X, Y, [(0.1, 0.68), (-0.26, 0.12), (-0.02, 0.12)]), (1, 1, 1), 0.35)
    return L


def s_music(X, Y):
    L = Layer(X.shape[0])
    L.paint(ell(X, Y, -0.24, -0.52, 0.3, 0.21, -18), grad(X, Y, "#d0bfff", "#7c4dff"))
    L.paint(capsule(X, Y, (0.03, -0.46), (0.03, 0.78), 0.06), grad(X, Y, "#d0bfff", "#7c4dff"))
    flag = [(0.0, 0.82), (0.5, 0.68), (0.64, 0.32), (0.58, 0.04), (0.42, 0.34), (0.0, 0.46)]
    L.paint(poly(X, Y, flag), grad(X, Y, "#d0bfff", "#7c4dff"))
    L.paint(ell(X, Y, -0.32, -0.45, 0.11, 0.055, -18), (1, 1, 1), 0.45)
    return L


def s_play(X, Y):
    L = Layer(X.shape[0])
    L.paint(circ(X, Y, 0, 0, 0.86), grad(X, Y, "#ff8fab", "#c9184a"))
    L.paint(poly(X, Y, [(-0.26, 0.44), (0.52, 0.0), (-0.26, -0.44)]), (1, 1, 1))
    L.paint(ell(X, Y, -0.3, 0.46, 0.26, 0.12, 35), (1, 1, 1), 0.18)
    return L


def s_smiley(X, Y):
    L = Layer(X.shape[0])
    L.paint(circ(X, Y, 0, 0, 0.86), grad(X, Y, "#ffe066", "#ffa703"))
    L.paint(ell(X, Y, -0.3, 0.24, 0.085, 0.135), hexc("#4a2c00"))
    L.paint(ell(X, Y, 0.3, 0.24, 0.085, 0.135), hexc("#4a2c00"))
    L.paint(ring(X, Y, 0.0, 0.04, 0.5, 0.105) & (Y < -0.1), hexc("#4a2c00"))
    L.paint(ell(X, Y, -0.3, 0.46, 0.25, 0.115, 35), (1, 1, 1), 0.2)
    return L


def s_question(X, Y):
    L = Layer(X.shape[0])
    L.paint(circ(X, Y, 0, 0, 0.86), grad(X, Y, "#b3a5ff", "#5b3df5"))
    arc = ring(X, Y, 0.0, 0.3, 0.27, 0.1) & ((Y > 0.12) | (X > 0.05))
    stem = capsule(X, Y, (0.0, 0.22), (0.0, -0.2), 0.075)
    L.paint(arc | stem, (1, 1, 1))
    L.paint(circ(X, Y, 0.0, -0.52, 0.1), (1, 1, 1))
    L.paint(ell(X, Y, -0.3, 0.46, 0.26, 0.12, 35), (1, 1, 1), 0.16)
    return L


def s_exclaim(X, Y):
    L = Layer(X.shape[0])
    L.paint(circ(X, Y, 0, 0, 0.86), grad(X, Y, "#ff8f8f", "#b71c1c"))
    L.paint(capsule(X, Y, (0.0, 0.5), (0.0, -0.02), 0.11), (1, 1, 1))
    L.paint(circ(X, Y, 0.0, -0.44, 0.115), (1, 1, 1))
    L.paint(ell(X, Y, -0.3, 0.46, 0.26, 0.12, 35), (1, 1, 1), 0.16)
    return L


def s_burst(X, Y):
    L = Layer(X.shape[0])
    L.paint(poly(X, Y, star_pts(16, 0.92, 0.64, 90)), grad(X, Y, "#ffe066", "#ff7b54"))
    L.paint(poly(X, Y, star_pts(12, 0.58, 0.36, 90)), grad(X, Y, "#ffffff", "#fff3b0"), 0.92)
    L.paint(circ(X, Y, 0, 0, 0.26), grad(X, Y, "#ffd166", "#f08c00"))
    return L


def s_circle(X, Y):
    L = Layer(X.shape[0])
    L.paint(circ(X, Y, 0, 0, 0.86), grad(X, Y, "#8be0ff", "#2f6bff"))
    L.paint(ell(X, Y, -0.28, 0.32, 0.3, 0.16, -30), (1, 1, 1), 0.28)
    L.paint(ring(X, Y, 0, 0, 0.72, 0.05), (1, 1, 1), 0.25)
    return L


def s_underline(X, Y):
    L = Layer(X.shape[0])
    m = capsule(X, Y, (-0.78, -0.08), (0.78, -0.08), 0.095) | circ(X, Y, -0.84, -0.08, 0.15) | circ(X, Y, 0.84, -0.08, 0.15)
    L.paint(m, grad(X, Y, "#ffa8e2", "#f0b429"))
    L.paint(capsule(X, Y, (-0.74, -0.035), (0.74, -0.035), 0.035), (1, 1, 1), 0.35)
    return L


def s_pin(X, Y):
    L = Layer(X.shape[0])
    m = ell(X, Y, 0, 0.26, 0.52, 0.52) | poly(X, Y, [(-0.46, 0.02), (0.46, 0.02), (0.0, -0.9)])
    L.paint(m, grad(X, Y, "#ff7b7b", "#c62828"))
    L.paint(ell(X, Y, 0, 0.28, 0.2, 0.2), (1, 1, 1))
    L.paint(ell(X, Y, -0.2, 0.46, 0.16, 0.09, 30), (1, 1, 1), 0.28)
    return L


def s_bell(X, Y):
    L = Layer(X.shape[0])
    body = ell(X, Y, 0, 0.08, 0.56, 0.6) | rrect(X, Y, -0.72, 0.72, -0.58, 0.08, 0.2)
    L.paint(body, grad(X, Y, "#ffe066", "#f0a500"))
    L.paint(circ(X, Y, 0, 0.68, 0.19), grad(X, Y, "#ffcf4d", "#c77800"))
    L.paint(rring := ring(X, Y, 0, -0.74, 0.14, 0.07), hexc("#c77800"))
    L.paint(ell(X, Y, -0.26, 0.2, 0.14, 0.28, 18), (1, 1, 1), 0.32)
    return L


def s_trophy(X, Y):
    L = Layer(X.shape[0])
    cup = rrect(X, Y, -0.46, 0.46, -0.08, 0.82, 0.3) | ell(X, Y, 0, -0.1, 0.62, 0.42)
    L.paint(ring(X, Y, -0.5, 0.22, 0.26, 0.075), grad(X, Y, "#ffe066", "#d99a00"))
    L.paint(ring(X, Y, 0.5, 0.22, 0.26, 0.075), grad(X, Y, "#ffe066", "#d99a00"))
    L.paint(cup, grad(X, Y, "#fff3b0", "#f0b429"))
    L.paint(rrect(X, Y, -0.13, 0.13, -0.66, -0.25, 0.05), grad(X, Y, "#ffd166", "#d99a00"))
    L.paint(rrect(X, Y, -0.44, 0.44, -0.88, -0.64, 0.09), grad(X, Y, "#b8860b", "#8a6100"))
    L.paint(ell(X, Y, -0.2, 0.3, 0.1, 0.26, 14), (1, 1, 1), 0.35)
    return L


def s_rocket(X, Y):
    L = Layer(X.shape[0])
    L.paint(poly(X, Y, [(-0.3, -0.2), (-0.74, -0.62), (-0.42, -0.42), (-0.22, -0.62)]), grad(X, Y, "#ff6b6b", "#c62828"))
    L.paint(poly(X, Y, [(0.3, -0.2), (0.74, -0.62), (0.42, -0.42), (0.22, -0.62)]), grad(X, Y, "#ff6b6b", "#c62828"))
    L.paint(ell(X, Y, 0, 0.04, 0.38, 0.76), grad(X, Y, "#ffffff", "#b8c4d6"))
    L.paint(ell(X, Y, 0, -0.2, 0.19, 0.19), grad(X, Y, "#6ad0ff", "#1b4f9c"))
    L.paint(ell(X, Y, -0.12, 0.2, 0.06, 0.3, 10), (1, 1, 1), 0.6)
    L.paint(poly(X, Y, [(-0.2, 0.72), (0.2, 0.72), (0.0, 0.98)]), grad(X, Y, "#ffd166", "#ff5d2e"))
    return L


def s_gift(X, Y):
    L = Layer(X.shape[0])
    L.paint(rrect(X, Y, -0.74, 0.74, -0.66, 0.72, 0.1), grad(X, Y, "#ff8fb3", "#d6336c"))
    L.paint(rrect(X, Y, -0.82, 0.82, -0.28, 0.04, 0.06), grad(X, Y, "#ffb3c9", "#e64980"))
    L.paint(rrect(X, Y, -0.12, 0.12, -0.66, 0.72, 0.02), grad(X, Y, "#ffe066", "#f0a500"))
    L.paint(ell(X, Y, -0.3, 0.36, 0.3, 0.19, 30), grad(X, Y, "#ffe066", "#f0a500"))
    L.paint(ell(X, Y, 0.3, 0.36, 0.3, 0.19, -30), grad(X, Y, "#ffe066", "#f0a500"))
    L.paint(circ(X, Y, 0, 0.22, 0.11), hexc("#ffd43b"))
    return L


def s_camera(X, Y):
    L = Layer(X.shape[0])
    L.paint(rrect(X, Y, -0.56, 0.2, -0.56, -0.24, 0.1), grad(X, Y, "#9aa3b2", "#495057"))
    L.paint(rrect(X, Y, -0.86, 0.86, -0.44, 0.56, 0.16), grad(X, Y, "#5c677d", "#2b2f3a"))
    L.paint(poly(X, Y, [(0.6, 0.02), (0.98, -0.3), (0.98, 0.44), (0.6, 0.14)]), grad(X, Y, "#ff6b6b", "#c92a2a"))
    L.paint(circ(X, Y, -0.1, 0.06, 0.36), grad(X, Y, "#dee2e6", "#adb5bd"))
    L.paint(circ(X, Y, -0.1, 0.06, 0.26), grad(X, Y, "#4dabf7", "#0b4f9c"))
    L.paint(circ(X, Y, -0.19, -0.03, 0.08), (1, 1, 1), 0.85)
    L.paint(circ(X, Y, 0.58, -0.28, 0.055), hexc("#ff8787"))
    return L


STICKER_FUNCS = {
    "star": s_star, "heart": s_heart, "sparkle": s_sparkle, "crown": s_crown, "fire": s_fire,
    "arrow_right": s_arrow_right, "arrow_left": s_arrow_left, "arrow_up": s_arrow_up,
    "bubble": s_bubble, "check": s_check, "cross": s_cross, "lightning": s_lightning,
    "music": s_music, "play": s_play, "smiley": s_smiley, "question": s_question,
    "exclaim": s_exclaim, "burst": s_burst, "circle": s_circle, "underline": s_underline,
    "pin": s_pin, "bell": s_bell, "trophy": s_trophy, "rocket": s_rocket, "gift": s_gift, "camera": s_camera,
}


def make_icon(path: Path, size: int = 256) -> None:
    n = size * SS
    X, Y = grid(n)
    L = Layer(n)
    L.paint(rrect(X, Y, -0.94, 0.94, -0.94, 0.94, 0.34), grad(X, Y, "#6ad0ff", "#5b3df5"))
    L.paint(poly(X, Y, star_pts(4, 0.7, 0.16, 90, 0.3, 0.32)), grad(X, Y, "#fff3b0", "#ffb703"), 0.95)
    L.paint(circ(X, Y, -0.06, -0.06, 0.44), hexc("#101425"), 0.85)
    L.paint(poly(X, Y, [(-0.22, 0.2), (0.28, -0.06), (-0.22, -0.32)]), (1, 1, 1))
    write_png(path, L.to_rgba(size))


def generate_stickers() -> None:
    n = SIZE * SS
    X, Y = grid(n)
    out = ASSETS_DIR / "stickers"
    out.mkdir(parents=True, exist_ok=True)
    for st in catalog.STICKERS:
        stem = Path(st["file"]).stem
        L = STICKER_FUNCS[stem](X, Y)
        write_png(ASSETS_DIR / st["file"], L.to_rgba(SIZE))


# ===========================================================================
# Audio synthesis (original SFX + music loops, 48 kHz stereo)
# ===========================================================================
SR = 48000
_rng = np.random.default_rng(20261225)


def nsamp(dur: float) -> int:
    return int(round(dur * SR))


def tarr(dur: float) -> np.ndarray:
    return np.arange(nsamp(dur), dtype=np.float64) / SR


def noise(dur: float) -> np.ndarray:
    return _rng.standard_normal(nsamp(dur))


def fft_filter(x, low=None, high=None, order=2):
    n = len(x)
    X = np.fft.rfft(x)
    f = np.fft.rfftfreq(n, 1.0 / SR)
    H = np.ones_like(f)
    if low:
        H *= 1.0 / (1.0 + (low / np.maximum(f, 1e-6)) ** (2 * order))
    if high:
        H *= 1.0 / (1.0 + (f / high) ** (2 * order))
    return np.fft.irfft(X * H, n)


def norm(x, peak=0.9):
    m = float(np.max(np.abs(x))) if len(x) else 0.0
    return x * (peak / m) if m > 1e-12 else x


def fade(x, fi=0.005, fo=0.01):
    y = np.array(x, dtype=np.float64, copy=True)
    n = len(y)
    a = min(n, nsamp(fi))
    b = min(n, nsamp(fo))
    if a > 1:
        ramp = np.linspace(0.0, 1.0, a)
        y[:a] *= ramp[:, None] if y.ndim > 1 else ramp
    if b > 1:
        ramp = np.linspace(1.0, 0.0, b)
        y[-b:] *= ramp[:, None] if y.ndim > 1 else ramp
    return y


def pan(x, p=0.0, gain=1.0):
    a = (max(-1.0, min(1.0, p)) + 1.0) * math.pi / 4.0
    return np.stack([x * math.cos(a) * 1.41421356, x * math.sin(a) * 1.41421356], axis=1) * gain


def add_stereo(buf, x, start, p=0.0, gain=1.0):
    i0 = int(round(start * SR))
    if i0 >= len(buf):
        return
    s = pan(x, p, gain) if x.ndim == 1 else x * gain
    if i0 < 0:
        s = s[-i0:]
        i0 = 0
    n = min(len(s), len(buf) - i0)
    if n > 0:
        buf[i0:i0 + n] += s[:n]


def midi(m):
    return 440.0 * 2.0 ** ((m - 69) / 12.0)


def bell(t, f, decay, partials=((1.0, 1.0, 1.0), (2.0, 0.45, 0.7), (2.76, 0.3, 0.5), (5.4, 0.16, 0.3))):
    out = np.zeros_like(t)
    for ratio, amp, dscale in partials:
        out += amp * np.sin(2 * np.pi * f * ratio * t) * np.exp(-t / (decay * dscale))
    return out


def saw_voice(t, f, det=0.0, harm=6, rolloff=1.6, phase=0.0):
    f = f * (1.0 + det)
    out = np.zeros_like(t)
    for h in range(1, harm + 1):
        out += np.sin(2 * np.pi * f * h * t + phase * h) / (h ** rolloff)
    return out


# --------------------------------------------------------------------- SFX
def sfx_whoosh():
    d = 0.7
    t = tarr(d)
    x = np.zeros_like(t)
    bands = ((0.2, 0.1, 0.5, 250, 900), (0.34, 0.12, 1.0, 500, 2400),
             (0.48, 0.13, 0.8, 1200, 5000), (0.6, 0.08, 0.4, 2500, 8000))
    for c, w, g, lo, hi in bands:
        n = norm(fft_filter(noise(d), low=lo, high=hi), 1.0)
        x += n * np.exp(-((t - c) / w) ** 2) * g
    x += 0.3 * np.sin(2 * np.pi * (170 * t + 300 * t * t)) * np.exp(-((t - 0.34) / 0.15) ** 2)
    return fade(norm(pan(x, 0.15), 0.85), 0.02, 0.06)


def sfx_pop():
    d = 0.25
    t = tarr(d)
    f = 150 + 480 * np.exp(-t / 0.04)
    ph = 2 * np.pi * np.cumsum(f) / SR
    env = np.minimum(t / 0.003, 1.0) * np.exp(-t / 0.065)
    x = np.sin(ph) * env + 0.25 * norm(fft_filter(noise(d), low=1500), 1.0) * np.exp(-t / 0.006)
    return fade(norm(pan(x, 0.0), 0.85), 0.002, 0.03)


def sfx_click():
    d = 0.12
    t = tarr(d)
    x = (0.8 * norm(fft_filter(noise(d), low=1400), 1.0) * np.exp(-t / 0.007) +
         0.6 * np.sin(2 * np.pi * 2300 * t) * np.exp(-t / 0.012) +
         0.4 * np.sin(2 * np.pi * 190 * t) * np.exp(-t / 0.03))
    return fade(norm(pan(x, 0.0), 0.8), 0.001, 0.02)


def sfx_ding():
    d = 1.0
    t = tarr(d)
    x = bell(t, 1046.5, 0.5) + 0.22 * np.sin(2 * np.pi * 1568.0 * t) * np.exp(-t / 0.35)
    return fade(norm(pan(x, 0.0), 0.8), 0.002, 0.12)


def sfx_chime():
    d = 1.4
    buf = np.zeros((nsamp(d), 2))
    for i, f in enumerate((523.25, 659.25, 783.99, 1046.5, 1318.51)):
        st = i * 0.12
        tt = tarr(min(1.0, d - st))
        tone = bell(tt, f, 0.42) * np.minimum(tt / 0.003, 1.0)
        add_stereo(buf, tone, st, (-0.35 + 0.175 * i), 0.32)
    return fade(norm(buf, 0.8), 0.003, 0.2)


def sfx_riser():
    d = 1.5
    t = tarr(d)
    k = 1.55
    f0 = 180.0
    ph = 2 * np.pi * f0 / k * (np.exp(k * t) - 1.0)
    x = np.zeros_like(t)
    for h in range(1, 7):
        x += np.sin(h * ph) / h
    x *= 0.45
    x += 0.55 * norm(fft_filter(noise(d), low=400, high=6000), 1.0) * (t / d) ** 1.5
    x *= (t / d) ** 1.6 * np.minimum((d - t) / 0.03, 1.0)
    x *= 0.75 + 0.25 * np.sin(2 * np.pi * (6 + 18 * t / d) * t)
    return fade(norm(pan(x, 0.1), 0.8), 0.02, 0.02)


def sfx_impact():
    d = 1.1
    t = tarr(d)
    f = 34 + 80 * np.exp(-t / 0.09)
    ph = 2 * np.pi * np.cumsum(f) / SR
    x = np.tanh(2.0 * np.sin(ph)) * np.exp(-t / 0.32)
    x += 0.8 * norm(fft_filter(noise(d), low=60, high=450), 1.0) * np.exp(-t / 0.07)
    x += 0.3 * norm(fft_filter(noise(d), low=2000), 1.0) * np.exp(-t / 0.012)
    return fade(norm(pan(x, 0.0), 0.9), 0.002, 0.1)


def sfx_sparkle():
    d = 1.2
    buf = np.zeros((nsamp(d), 2))
    for i in range(26):
        st = float(_rng.uniform(0.0, 0.75)) * (0.4 if i < 8 else 1.0)
        fr = float(_rng.uniform(1800, 6500))
        dec = float(_rng.uniform(0.05, 0.2))
        tt = tarr(min(0.6, d - st))
        tone = (np.sin(2 * np.pi * fr * tt) + 0.4 * np.sin(2 * np.pi * fr * 2.01 * tt))
        tone *= np.exp(-tt / dec) * np.minimum(tt / 0.002, 1.0)
        add_stereo(buf, tone, st, float(_rng.uniform(-0.8, 0.8)), 0.5 + 0.5 * math.exp(-st / 0.5))
    return fade(norm(buf, 0.8), 0.01, 0.15)


def sfx_shutter():
    d = 0.35
    t = tarr(d)
    n = norm(fft_filter(noise(d), low=1300), 1.0)
    x = n * (np.exp(-((t - 0.035) / 0.012) ** 2) + 0.8 * np.exp(-((t - 0.15) / 0.014) ** 2))
    x += 0.4 * np.sin(2 * np.pi * 900 * t) * np.exp(-((t - 0.15) / 0.02) ** 2)
    return fade(norm(pan(x, 0.0), 0.8), 0.002, 0.03)


def sfx_bass_drop():
    d = 1.2
    t = tarr(d)
    f = 30 + 75 * np.exp(-t / 0.16)
    ph = 2 * np.pi * np.cumsum(f) / SR
    x = np.tanh(2.2 * np.sin(ph) + 0.5 * np.sin(2 * ph)) * np.exp(-t / 0.5)
    x += 0.3 * norm(fft_filter(noise(d), low=1200), 1.0) * np.exp(-t / 0.02)
    return fade(norm(pan(x, 0.0), 0.9), 0.002, 0.12)


def sfx_success():
    d = 1.1
    buf = np.zeros((nsamp(d), 2))
    for st, f, dc in ((0.0, 523.25, 0.3), (0.09, 659.25, 0.3), (0.18, 783.99, 0.3), (0.27, 1046.5, 0.5)):
        tt = tarr(min(0.9, d - st))
        tone = bell(tt, f, dc) * np.minimum(tt / 0.004, 1.0)
        add_stereo(buf, tone, st, 0.0, 0.36)
    return fade(norm(buf, 0.82), 0.003, 0.15)


def sfx_swipe():
    d = 0.4
    t = tarr(d)
    e1 = np.exp(-((t - 0.1) / 0.05) ** 2)
    e2 = np.exp(-((t - 0.26) / 0.07) ** 2)
    x = norm(fft_filter(noise(d), low=900, high=3500), 1.0) * e1
    x += 0.8 * norm(fft_filter(noise(d), low=1800, high=6500), 1.0) * e2
    x += 0.3 * np.sin(2 * np.pi * (400 + 2500 * t) * t) * np.exp(-((t - 0.18) / 0.12) ** 2)
    return fade(norm(pan(x, -0.1), 0.8), 0.01, 0.05)


# ------------------------------------------------------------------- Music
def mus_ambient_sky():
    d = 16.0
    buf = np.zeros((nsamp(d), 2))
    chords = [[48, 52, 55, 59], [45, 52, 55, 60], [41, 48, 52, 57], [43, 50, 55, 59]]
    gains = [0.95, 0.68, 0.62, 0.58]
    for ci, ch in enumerate(chords):
        st = ci * 4.0
        dur = 5.4
        tt = tarr(dur)
        env = np.minimum(tt / 1.5, 1.0) * np.minimum((dur - tt) / 1.8, 1.0)
        env = np.clip(env, 0.0, 1.0)
        for ni, m in enumerate(ch):
            f = midi(m)
            left = saw_voice(tt, f, -0.0035, 5, 1.7, 0.3 * ni)
            right = saw_voice(tt, f, 0.0035, 5, 1.7, 0.7 * ni + 0.4)
            lfo = 0.8 + 0.2 * np.sin(2 * np.pi * 0.11 * (tt + ci) + ni)
            add_stereo(buf, np.stack([left, right], axis=1) * (env * lfo)[:, None], st, 0.0, 0.075 * gains[ni])
    arp = [84, 88, 91, 93, 96, 93, 91, 88]
    for i in range(30):
        st = 0.6 + i * 0.5
        if st > d - 1.0:
            break
        tt = tarr(1.2)
        tone = (np.sin(2 * np.pi * midi(arp[i % len(arp)]) * tt) + 0.25 * np.sin(2 * np.pi * midi(arp[i % len(arp)]) * 2 * tt))
        tone *= np.minimum(tt / 0.01, 1.0) * np.exp(-tt / 0.42)
        add_stereo(buf, tone, st, 0.45 if i % 2 else -0.45, 0.095)
    air = np.stack([fft_filter(noise(d), low=3500, high=9000), fft_filter(noise(d), low=3500, high=9000)], axis=1)
    air *= (0.5 + 0.5 * np.sin(2 * np.pi * 0.07 * tarr(d)))[:, None]
    buf += norm(air, 1.0) * 0.018
    return fade(norm(buf, 0.62), 0.3, 0.8)


def mus_upbeat_pulse():
    d = 12.0
    buf = np.zeros((nsamp(d), 2))
    beat = 0.5
    for b in range(24):
        tt = tarr(0.3)
        f = 46 + 95 * np.exp(-tt / 0.035)
        ph = 2 * np.pi * np.cumsum(f) / SR
        k = np.tanh(1.8 * np.sin(ph)) * np.exp(-tt / 0.1)
        add_stereo(buf, k, b * beat, 0.0, 0.5)
    for bar in range(6):
        for off in (1, 3):
            tt = tarr(0.22)
            n = norm(fft_filter(noise(0.22), low=900, high=4200), 1.0)
            env = np.zeros_like(tt)
            for o, w in ((0.0, 1.0), (0.018, 0.7), (0.04, 0.9)):
                env += np.exp(-((tt - o) / 0.018) ** 2) * w
            add_stereo(buf, n * env, bar * 4 * beat + off * beat, 0.05, 0.3)
    for i in range(48):
        tt = tarr(0.06)
        n = norm(fft_filter(noise(0.06), low=6500), 1.0)
        g = 0.15 if i % 2 else 0.085
        add_stereo(buf, n * np.exp(-tt / 0.018), i * 0.25, 0.22 if i % 2 else -0.22, g)
    roots = [36, 33, 41, 43, 36, 43]
    stabs = [[60, 64, 67], [57, 60, 64], [53, 57, 60], [55, 59, 62], [60, 64, 67], [55, 59, 62]]
    for bar in range(6):
        root = roots[bar]
        pattern = [0, 0, 0, 12, 0, 0, 7, 0]
        for e in range(8):
            tt = tarr(0.24)
            f = midi(root + pattern[e])
            tone = np.zeros_like(tt)
            for h in range(1, 6):
                tone += np.sin(2 * np.pi * f * h * tt) / (h ** 1.4)
            tone *= np.minimum(tt / 0.005, 1.0) * np.exp(-tt / 0.11)
            add_stereo(buf, tone, bar * 2.0 + e * 0.25, 0.0, 0.3 * (1.0 if e % 2 == 0 else 0.8))
        for e in (1, 3, 5, 7):
            tt = tarr(0.25)
            for m in stabs[bar]:
                f = midi(m)
                tone = sum(np.sin(2 * np.pi * f * h * tt) for h in range(1, 5)) / 4.0
                tone *= np.minimum(tt / 0.004, 1.0) * np.exp(-tt / 0.085)
                add_stereo(buf, tone, bar * 2.0 + e * 0.25 - 0.25, 0.25 if e % 4 == 1 else -0.25, 0.07)
    return fade(norm(buf, 0.72), 0.01, 0.06)


def mus_lofi_chill():
    d, beat, bar = 16.0, 0.8, 3.2
    buf = np.zeros((nsamp(d), 2))
    chords = [[53, 57, 60, 64], [53, 57, 60, 64], [52, 55, 59, 62], [50, 53, 57, 60], [48, 52, 55, 59]]
    roots = [41, 41, 40, 38, 36]
    for bi, ch in enumerate(chords):
        base = bi * bar
        for hit_t, vel in ((0.0, 1.0), (1.25, 0.72)):
            for ni, m in enumerate(ch):
                f = midi(m) * (1.002 if ni % 2 else 0.998)
                tt = tarr(2.6)
                w = 2 * np.pi * f * tt
                tone = np.sin(w + 1.3 * np.exp(-tt / 0.35) * np.sin(2 * w)) + 0.25 * np.sin(2 * w)
                env = np.minimum(tt / 0.012, 1.0) * np.exp(-tt / 1.25)
                trem = 1.0 + 0.1 * np.sin(2 * np.pi * 4.3 * tt)
                add_stereo(buf, tone * env * trem, base + hit_t, (-0.3 if ni % 2 else 0.3), 0.075 * vel)
        for kt in (0.0, 2.0):
            tt = tarr(0.3)
            f = 42 + 80 * np.exp(-tt / 0.04)
            ph = 2 * np.pi * np.cumsum(f) / SR
            add_stereo(buf, np.tanh(1.5 * np.sin(ph)) * np.exp(-tt / 0.12), base + kt, 0.0, 0.42)
        for st_ in (0.8, 2.4):
            tt = tarr(0.25)
            n = norm(fft_filter(noise(0.25), low=700, high=2600), 1.0)
            env = np.exp(-tt / 0.055) + 0.5 * np.exp(-((tt - 0.03) / 0.02) ** 2)
            add_stereo(buf, n * env + 0.35 * np.sin(2 * np.pi * 190 * tt) * np.exp(-tt / 0.04), base + st_, 0.05, 0.22)
        for e in range(8):
            tt = tarr(0.07)
            n = norm(fft_filter(noise(0.07), low=7000), 1.0)
            add_stereo(buf, n * np.exp(-tt / 0.02), base + e * 0.4, 0.25 if e % 2 else -0.25, 0.07)
        f = midi(roots[bi])
        for bt in (0.0, 1.9):
            tt = tarr(2.0)
            tone = np.sin(2 * np.pi * f * tt) + 0.3 * np.sin(2 * np.pi * 2 * f * tt)
            tone *= np.minimum(tt / 0.02, 1.0) * np.exp(-tt / 1.05)
            add_stereo(buf, tone, base + bt, 0.0, 0.26)
    for chn in range(2):
        n = noise(d)
        imp = (np.random.default_rng(77 + chn).random(nsamp(d)) > 0.9996) * np.random.default_rng(99 + chn).standard_normal(nsamp(d))
        crack = fft_filter(imp, low=1200, high=5500)
        hiss = fft_filter(n, low=800, high=6000)
        buf[:, chn] += norm(crack, 1.0) * 0.05 + norm(hiss, 1.0) * 0.012
    return fade(norm(buf, 0.62), 0.05, 0.3)


def mus_cinematic_rise():
    d = 16.0
    t = tarr(d)
    buf = np.zeros((nsamp(d), 2))
    rise = np.clip(t / 11.0, 0.0, 1.0) ** 1.5
    rel = np.where(t < 13.2, 1.0, np.exp(-(t - 13.2) / 0.85))
    env = rise * rel
    for ni, m in enumerate((36, 48, 55)):
        f = midi(m)
        left = saw_voice(t, f, -0.003, 7, 1.9, 0.2 * ni)
        right = saw_voice(t, f, 0.003, 7, 1.9, 0.5 + 0.3 * ni)
        lfo = 0.82 + 0.18 * np.sin(2 * np.pi * 0.09 * t + ni)
        add_stereo(buf, np.stack([left, right], axis=1) * (env * lfo)[:, None], 0.0, 0.0, 0.13 if ni == 0 else 0.085)
    for i, ht in enumerate((0.15, 4.15, 8.15, 12.15)):
        tt = tarr(2.8 if i == 3 else 2.0)
        f = 48 + 45 * np.exp(-tt / 0.05)
        ph = 2 * np.pi * np.cumsum(f) / SR
        tone = np.tanh(1.3 * np.sin(ph)) * np.exp(-tt / 0.55)
        tone += 0.5 * norm(fft_filter(noise(len(tt) / SR), low=60, high=320), 1.0) * np.exp(-tt / 0.12)
        add_stereo(buf, tone, ht, 0.0, 0.62 if i == 3 else 0.46)
    rd = 4.3
    rt = tarr(rd)
    renv = (rt / rd) ** 2.2 * np.minimum((rd - rt) / 0.06, 1.0)
    rn = norm(fft_filter(noise(rd), low=300, high=5000), 1.0) * renv
    add_stereo(buf, rn, 8.0, -0.2, 0.36)
    sd = 6.0
    st = tarr(sd)
    senv = np.clip(st / 3.6, 0.0, 1.0) ** 1.6 * np.where(st < 4.2, 1.0, np.exp(-(st - 4.2) / 0.9))
    trem = 0.68 + 0.32 * np.sin(2 * np.pi * 11.0 * st)
    for ni, m in enumerate((60, 67, 72, 76)):
        f = midi(m)
        left = saw_voice(st, f, -0.004, 6, 1.8, 0.3 * ni)
        right = saw_voice(st, f, 0.004, 6, 1.8, 0.6 + 0.2 * ni)
        add_stereo(buf, np.stack([left, right], axis=1) * (senv * trem)[:, None], 8.5, 0.0, 0.085)
    for m, p in ((84, -0.3), (91, 0.3)):
        tt = tarr(2.2)
        tone = np.sin(2 * np.pi * midi(m) * tt) * np.minimum(tt / 0.02, 1.0) * np.exp(-tt / 0.8)
        add_stereo(buf, tone, 12.15, p, 0.09)
    return fade(norm(buf, 0.72), 0.02, 1.0)


def ks_pluck(freq, dur=0.6, bright=0.5, damp=0.9972):
    n = nsamp(dur)
    N = max(2, int(round(SR / freq)))
    burst = fft_filter(noise(N / SR + 0.01), high=1500 + 3500 * bright, order=1)[:N]
    burst = burst / (np.max(np.abs(burst)) + 1e-9)
    out = np.zeros(n)
    prev = burst.copy()
    pos = 0
    while pos < n:
        take = min(N, n - pos)
        out[pos:pos + take] = prev[:take]
        prev = damp * 0.5 * (prev + np.roll(prev, 1))
        pos += N
    out *= np.minimum(np.arange(n) / (0.0015 * SR), 1.0)
    out = fft_filter(out, low=max(60.0, freq * 0.6), order=1)
    return out


def mus_acoustic_breeze():
    d = 12.0
    buf = np.zeros((nsamp(d), 2))
    chords = [[55, 59, 62, 67], [50, 54, 57, 62], [52, 55, 59, 64], [48, 52, 55, 60], [55, 59, 62, 67]]
    for bi, ch in enumerate(chords):
        base = bi * 2.4
        for e, idx in enumerate([0, 1, 2, 3, 2, 1, 2, 3]):
            m = ch[idx] + (12 if idx == 3 else 0)
            tone = ks_pluck(midi(m), 0.7, 0.45 + 0.1 * (e % 2))
            add_stereo(buf, tone, base + e * 0.3, 0.25 if e % 2 else -0.25, 0.3 if e else 0.36)
        for bt in (0.0, 1.2):
            tone = ks_pluck(midi(ch[0] - 12), 0.9, 0.25, 0.998)
            add_stereo(buf, tone, base + bt, 0.0, 0.34)
        for e in range(8):
            tt = tarr(0.06)
            n = norm(fft_filter(noise(0.06), low=5500), 1.0)
            add_stereo(buf, n * np.exp(-tt / 0.018), base + e * 0.3, 0.3 if e % 2 else -0.3, 0.055)
    return fade(norm(buf, 0.72), 0.02, 0.25)


def sfx_notification():
    d = 0.7
    buf = np.zeros((nsamp(d), 2))
    for st, f, dc in ((0.0, 880.0, 0.26), (0.17, 1174.66, 0.42)):
        tt = tarr(min(d - st, 0.55))
        tone = bell(tt, f, dc) * np.minimum(tt / 0.004, 1.0)
        add_stereo(buf, tone, st, 0.12, 0.42)
    return fade(norm(buf, 0.8), 0.003, 0.12)


def sfx_laser():
    d = 0.5
    t = tarr(d)
    f = 190.0 + 2600.0 * np.exp(-t * 9.0)
    phase = 2 * np.pi * np.cumsum(f) / SR
    x = np.sin(phase) + 0.25 * np.sin(2 * phase)
    env = np.exp(-t * 5.5) * np.minimum(t / 0.004, 1.0)
    return fade(norm(pan(x * env, 0.15), 0.78), 0.003, 0.06)


def sfx_buzzer():
    d = 0.6
    t = tarr(d)
    x = sum(np.sign(np.sin(2 * np.pi * f * t + p)) for f, p in ((98.0, 0.0), (104.0, 0.4), (196.0, 1.1))) / 3.0
    gate = ((t % 0.16) < 0.11).astype(np.float64)
    env = np.minimum(t / 0.006, 1.0) * np.minimum((d - t) / 0.05, 1.0)
    return fade(norm(pan(x * gate * env, 0.0), 0.72), 0.004, 0.03)


def sfx_boom():
    d = 1.4
    t = tarr(d)
    f = 34.0 + 70.0 * np.exp(-t * 10.0)
    sub = np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t * 2.6)
    hit = norm(fft_filter(noise(d), low=90, high=900), 1.0) * np.exp(-t * 9.0)
    x = sub * 0.95 + hit * 0.4
    return fade(norm(pan(x, 0.0), 0.92), 0.003, 0.3)


def sfx_glitch():
    d = 0.4
    t = tarr(d)
    rng = np.random.default_rng(77)
    x = np.zeros_like(t)
    seg = int(SR * 0.028)
    for i in range(0, len(t), seg):
        k = rng.integers(0, 4)
        tt = t[i:i + seg]
        if k == 0:
            chunk = np.zeros_like(tt)
        elif k == 1:
            f = rng.uniform(300, 2400)
            chunk = np.sign(np.sin(2 * np.pi * f * tt))
        elif k == 2:
            chunk = rng.choice([-1.0, 1.0], size=len(tt))
        else:
            chunk = np.round(np.sin(2 * np.pi * rng.uniform(80, 500) * tt) * 4) / 4
        x[i:i + seg] = chunk * rng.uniform(0.4, 1.0)
    x = norm(fft_filter(x, low=180, high=7000), 1.0)
    return fade(norm(pan(x, 0.1), 0.7), 0.002, 0.03)


SFX_SYNTH = {
    "whoosh": sfx_whoosh, "pop": sfx_pop, "click": sfx_click, "ding": sfx_ding, "chime": sfx_chime,
    "riser": sfx_riser, "impact": sfx_impact, "sparkle": sfx_sparkle, "shutter": sfx_shutter,
    "bass_drop": sfx_bass_drop, "success": sfx_success, "swipe": sfx_swipe,
    "notification": sfx_notification, "laser": sfx_laser, "buzzer": sfx_buzzer, "boom": sfx_boom, "glitch": sfx_glitch,
}
MUSIC_SYNTH = {
    "ambient_sky": mus_ambient_sky, "upbeat_pulse": mus_upbeat_pulse, "lofi_chill": mus_lofi_chill,
    "cinematic_rise": mus_cinematic_rise, "acoustic_breeze": mus_acoustic_breeze,
}


def write_wav(path: Path, stereo: np.ndarray) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    x = np.clip(stereo, -1.0, 1.0)
    pcm = (x * 32767.0).astype("<i2")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(pcm.tobytes())


def generate_sounds(log=print) -> None:
    for s in catalog.SOUNDS:
        p = ASSETS_DIR / s["file"]
        stem = Path(s["file"]).stem
        fn = SFX_SYNTH.get(stem) or MUSIC_SYNTH.get(stem)
        if fn is None:
            continue
        if log:
            log(f"  synth {s['file']}")
        write_wav(p, fn())


# ===========================================================================
# Sample media (short lavfi clips rendered with FFmpeg)
# ===========================================================================
SAMPLES = [
    ("samples/ocean_gradient.mp4", "gradients=s=640x360:r=30:d=6:c0=0x05264f:c1=0x1481ba:c2=0x8ee3f5:speed=0.04"),
    ("samples/sunset_gradient.mp4", "gradients=s=640x360:r=30:d=6:c0=0x3a0ca3:c1=0xf72585:c2=0xffb703:speed=0.05"),
    ("samples/test_pattern.mp4", "testsrc2=size=640x360:rate=30:duration=6"),
]


def _render_sample(rel: str, src: str) -> None:
    out = ASSETS_DIR / rel
    out.parent.mkdir(parents=True, exist_ok=True)
    base = [FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", src, "-t", "6", "-an",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "24", "-pix_fmt", "yuv420p",
            "-movflags", "+faststart", str(out)]
    r = subprocess.run(base, capture_output=True, text=True)
    if r.returncode != 0 or not out.is_file():
        fallback = [FFMPEG, "-y", "-v", "error", "-f", "lavfi",
                    "-i", "testsrc2=size=640x360:rate=30:duration=6", "-t", "6", "-an",
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "24", "-pix_fmt", "yuv420p",
                    "-movflags", "+faststart", str(out)]
        subprocess.run(fallback, capture_output=True, text=True)


def generate_samples(log=print) -> None:
    for rel, src in SAMPLES:
        if log:
            log(f"  render {rel}")
        _render_sample(rel, src)


# ===========================================================================
# 3D LUT packs (procedural .cube files applied with FFmpeg lut3d)
# ===========================================================================
LUT_SIZE = 17


def _luma(v):
    return v[..., 0:1] * 0.2126 + v[..., 1:2] * 0.7152 + v[..., 2:3] * 0.0722


def _sat(v, s):
    y = _luma(v)
    return y + (v - y) * s


def _con(v, c, pivot=0.5):
    return (v - pivot) * c + pivot


def _tone(v, shadows, highlights):
    y = _luma(v)
    return v + np.array(shadows, dtype=np.float64) * (1 - y) ** 2 + np.array(highlights, dtype=np.float64) * y ** 2


def _lut_teal_orange(v):
    v = _con(_sat(v, 1.07), 1.09)
    return _tone(v, (-0.06, 0.02, 0.075), (0.10, 0.035, -0.055))


def _lut_bleach_bypass(v):
    v = _sat(v, 0.52)
    v = _con(v, 1.24)
    return _tone(v, (-0.02, 0.0, 0.03), (0.03, 0.025, 0.01)) + 0.015


def _lut_kodak_gold(v):
    v = _sat(v, 1.12)
    v = _con(v, 1.05)
    v = v * np.array([1.07, 1.01, 0.90]) + np.array([0.025, 0.008, 0.0])
    return _tone(v, (0.02, 0.012, 0.0), (0.03, 0.025, -0.02))


def _lut_cold_steel(v):
    v = _sat(v, 0.84)
    v = _con(v, 1.12)
    v = v * np.array([0.93, 1.0, 1.09]) + np.array([-0.01, 0.0, 0.03])
    return _tone(v, (-0.03, 0.0, 0.05), (0.0, 0.01, 0.03))


def _lut_emerald(v):
    v = _sat(v, 1.08)
    v = _con(v, 1.06)
    v = v * np.array([0.92, 1.08, 0.95]) + np.array([-0.01, 0.025, 0.0])
    return _tone(v, (-0.04, 0.05, 0.01), (0.02, 0.04, -0.03))


def _lut_violet_dream(v):
    v = _sat(v, 1.1)
    v = _con(v, 1.04)
    return _tone(v, (0.04, -0.01, 0.10), (0.09, 0.02, 0.0)) * np.array([1.0, 0.97, 1.03])


def _lut_sunset_film(v):
    v = _sat(v, 1.05)
    v = _con(v, 1.03)
    v = v * np.array([1.08, 0.99, 0.93]) + np.array([0.025, 0.0, 0.02])
    return _tone(v, (0.05, -0.015, 0.04), (0.05, 0.035, -0.03))


def _lut_matrix(v):
    y = _luma(v)
    y = _con(y, 1.18)
    g = np.clip(y * 1.22 + 0.03, 0, 1)
    return np.concatenate([g * 0.24, g, g * 0.32], axis=-1)


def _lut_silver_screen(v):
    y = _con(_luma(v), 1.3)
    return np.concatenate([y * 0.97, y, y * 1.04], axis=-1)


def _lut_copper_glow(v):
    v = _sat(v, 1.04)
    v = np.clip(v, 0, 1) ** 0.94
    v = v * np.array([1.10, 0.97, 0.84]) + np.array([0.02, 0.012, 0.0])
    return _tone(v, (0.03, 0.0, -0.01), (0.05, 0.03, 0.0))


def _lut_nordic(v):
    v = _sat(v, 0.84)
    v = _con(v, 0.95)
    v = v * np.array([0.95, 1.0, 1.06]) + np.array([0.025, 0.03, 0.045])
    return _tone(v, (-0.02, 0.0, 0.035), (0.01, 0.01, 0.02))


def _lut_candy_pop(v):
    v = _sat(v, 1.24)
    v = _con(v, 1.03)
    return _tone(v, (0.03, -0.01, 0.06), (0.05, 0.015, 0.03))


LUT_FUNCS = {
    "teal_orange": _lut_teal_orange, "bleach_bypass": _lut_bleach_bypass, "kodak_gold": _lut_kodak_gold,
    "cold_steel": _lut_cold_steel, "emerald": _lut_emerald, "violet_dream": _lut_violet_dream,
    "sunset_film": _lut_sunset_film, "matrix": _lut_matrix, "silver_screen": _lut_silver_screen,
    "copper_glow": _lut_copper_glow, "nordic": _lut_nordic, "candy_pop": _lut_candy_pop,
}


def _write_cube(path: Path, fn, name: str, size: int = LUT_SIZE) -> None:
    r = np.linspace(0.0, 1.0, size)
    b, g, rr = np.meshgrid(r, r, r, indexing="ij")  # red varies fastest
    v = np.stack([rr, g, b], axis=-1).reshape(-1, 3)
    out = np.clip(fn(v.copy()), 0.0, 1.0)
    lines = [f'TITLE "EverCut {name}"', f"LUT_3D_SIZE {size}", "DOMAIN_MIN 0.0 0.0 0.0",
             "DOMAIN_MAX 1.0 1.0 1.0"]
    lines += [f"{a:.6f} {c:.6f} {e:.6f}" for a, c, e in out]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def generate_luts(log=print) -> None:
    for look in catalog.LOOKS:
        rel = look.get("lut")
        if not rel:
            continue
        stem = Path(rel).stem
        fn = LUT_FUNCS.get(stem)
        if fn is None:
            continue
        if log:
            log(f"  lut {rel}")
        _write_cube(ASSETS_DIR / rel, fn, look["name"])


# ===========================================================================
# Mask shapes (white RGBA PNGs, alpha = coverage)
# ===========================================================================
MASK_FILES = ["masks/circle.png", "masks/ellipse.png", "masks/rounded.png", "masks/star.png",
              "masks/heart.png", "masks/linear_left.png", "masks/linear_right.png"]


def generate_masks() -> None:
    n = SIZE * SS
    X, Y = grid(n)
    out = ASSETS_DIR / "masks"
    out.mkdir(parents=True, exist_ok=True)

    def white(mask) -> np.ndarray:
        L = Layer(n)
        L.paint(mask, (1.0, 1.0, 1.0))
        return L.to_rgba(SIZE)

    shapes = {
        "circle": circ(X, Y, 0, 0, 0.80),
        "ellipse": ell(X, Y, 0, 0, 0.88, 0.62),
        "rounded": rrect(X, Y, -0.82, 0.82, -0.82, 0.82, 0.26),
        "star": poly(X, Y, star_pts(5, 0.88, 0.42, 90)),
        "heart": s_heart(X, Y).a,
        "linear_left": np.clip((0.32 - X) / 0.75 + 0.5, 0.0, 1.0),
        "linear_right": np.clip((0.32 + X) / 0.75 + 0.5, 0.0, 1.0),
    }
    for name, mask in shapes.items():
        write_png(out / f"{name}.png", white(mask))


# ===========================================================================
# Alpha-blended FX overlays (light leaks, particles, optics; RGBA PNGs)
# ===========================================================================
class _FxCanvas:
    def __init__(self, w: int = 480, h: int = 270):
        self.w, self.h = w, h
        self.rgb = np.zeros((h, w, 3))
        self.a = np.zeros((h, w))
        xs = (np.arange(w) + 0.5) / w * 2.0 - 1.0
        ys = (np.arange(h) + 0.5) / h * 2.0 - 1.0
        X, Y = np.meshgrid(xs, ys)
        aspect = w / float(h)
        self.X, self.Y = X * aspect, Y      # half-height units: X in [-a, a], Y in [-1, 1]
        self.aspect = aspect

    def paint(self, mask, color, alpha: float = 1.0) -> None:
        sa = np.clip(np.asarray(mask, dtype=np.float64), 0.0, 1.0) * alpha
        col = np.asarray(color, dtype=np.float64)
        if col.ndim == 1:
            col = np.broadcast_to(col, (self.h, self.w, 3))
        self.rgb = col * sa[..., None] + self.rgb * (1.0 - sa)[..., None]
        self.a = sa + self.a * (1.0 - sa)

    def rgba8(self) -> np.ndarray:
        a = np.clip(self.a, 0, 1)
        rgb = np.where(a[..., None] > 1e-6, self.rgb / np.maximum(a[..., None], 1e-6), 0.0)
        out = np.dstack([np.clip(rgb, 0, 1), a])
        return (out * 255.0 + 0.5).astype(np.uint8)


def _glow(cv: _FxCanvas, cx: float, cy: float, rx: float, ry: float, power: float = 1.0):
    g = np.exp(-(((cv.X - cx) / rx) ** 2 + ((cv.Y - cy) / ry) ** 2) ** power)
    return g


def _disc(cv: _FxCanvas, cx: float, cy: float, r: float, soft: float = 0.35):
    d = np.sqrt((cv.X - cx) ** 2 + (cv.Y - cy) ** 2)
    return np.clip((r - d) / max(1e-4, r * soft), 0.0, 1.0)


def fx_light_leak_warm() -> _FxCanvas:
    cv = _FxCanvas()
    a = cv.aspect
    cv.paint(_glow(cv, -a * 0.95, 0.1, 0.75, 1.25) * 1.5, hexc("#ff7a18"), 0.78)
    cv.paint(_glow(cv, -a * 0.7, -0.3, 0.35, 0.6) * 1.4, hexc("#ffd166"), 0.55)
    cv.paint(_glow(cv, a * 0.92, -0.35, 0.45, 0.9) * 1.4, hexc("#ff4d2e"), 0.6)
    cv.paint(_glow(cv, a * 0.82, 0.55, 0.3, 0.45) * 1.3, hexc("#ffb347"), 0.42)
    return cv


def fx_light_leak_red() -> _FxCanvas:
    cv = _FxCanvas()
    a = cv.aspect
    cv.paint(_glow(cv, a * 0.9, -0.65, 0.85, 0.95) * 1.5, hexc("#ff1744"), 0.72)
    cv.paint(_glow(cv, a * 0.55, -0.1, 0.5, 0.55) * 1.3, hexc("#ff5e7a"), 0.45)
    cv.paint(_glow(cv, -a * 0.95, 0.35, 0.5, 0.9) * 1.4, hexc("#c9184a"), 0.58)
    cv.paint(_glow(cv, 0.0, -1.0, 1.3, 0.3) * 1.2, hexc("#ff8fa3"), 0.3)
    return cv


def fx_light_leak_blue() -> _FxCanvas:
    cv = _FxCanvas()
    a = cv.aspect
    cv.paint(_glow(cv, -a * 0.9, 0.4, 0.8, 1.2) * 1.5, hexc("#1e90ff"), 0.68)
    cv.paint(_glow(cv, -a * 0.6, 0.6, 0.35, 0.5) * 1.3, hexc("#7df9ff"), 0.45)
    cv.paint(_glow(cv, a * 0.95, -0.4, 0.6, 0.9) * 1.4, hexc("#5b3df5"), 0.55)
    cv.paint(_glow(cv, a * 0.5, 0.8, 0.6, 0.35) * 1.2, hexc("#48cae4"), 0.35)
    return cv


def fx_bokeh_gold() -> _FxCanvas:
    cv = _FxCanvas()
    rng = np.random.default_rng(101)
    a = cv.aspect
    palette = ["#ffd166", "#ffe8a3", "#ffb703", "#ffc857", "#fff3b0"]
    blobs = []
    for _ in range(52):
        cx, cy = rng.uniform(-a, a), rng.uniform(-1, 1)
        r = rng.uniform(0.035, 0.15)
        blobs.append((r, cx, cy, rng.uniform(0.1, 0.36), palette[int(rng.integers(0, len(palette)))]))
    for r, cx, cy, al, col in sorted(blobs, reverse=True):
        d = np.sqrt((cv.X - cx) ** 2 + (cv.Y - cy) ** 2)
        m = np.clip((r - d) / (r * 0.22), 0, 1) * (0.65 + 0.35 * np.clip(d / r, 0, 1) ** 3)
        cv.paint(m, hexc(col), al)
    return cv


def fx_dust_particles() -> _FxCanvas:
    cv = _FxCanvas()
    rng = np.random.default_rng(202)
    a = cv.aspect
    for _ in range(240):
        cx, cy = rng.uniform(-a, a), rng.uniform(-1, 1)
        r = rng.uniform(0.004, 0.014)
        m = np.exp(-(((cv.X - cx) ** 2 + (cv.Y - cy) ** 2) / (r * r)))
        cv.paint(m, hexc("#ffe8c2"), rng.uniform(0.25, 0.85))
    for cx, cy, r, al in ((a * 0.4, -0.4, 0.11, 0.35), (-a * 0.5, 0.3, 0.15, 0.3), (a * 0.7, 0.5, 0.07, 0.3)):
        cv.paint(_disc(cv, cx, cy, r, 0.9) ** 2, hexc("#fff1d6"), al)
    return cv


def fx_snowfall() -> _FxCanvas:
    cv = _FxCanvas()
    rng = np.random.default_rng(303)
    a = cv.aspect
    for _ in range(190):
        cx, cy = rng.uniform(-a, a), rng.uniform(-1, 1)
        r = rng.uniform(0.012, 0.042)
        m = _disc(cv, cx, cy, r, 0.55) * rng.uniform(0.55, 1.0)
        cv.paint(m, hexc("#ffffff"), 0.9)
    for cx, cy, r in ((a * 0.6, 0.2, 0.09), (-a * 0.7, -0.4, 0.07), (0.2, 0.7, 0.06)):
        cv.paint(np.clip(_glow(cv, cx, cy, r, r) * 1.3, 0, 1), hexc("#e8f4ff"), 0.85)
    return cv


def fx_film_burn() -> _FxCanvas:
    cv = _FxCanvas()
    rng = np.random.default_rng(404)
    d = np.sqrt((cv.X / cv.aspect) ** 2 + cv.Y ** 2)
    edge = np.clip((d - 0.42) / 0.42, 0.0, 1.3)
    edge = edge ** 1.6
    # ragged burn blobs around the frame border
    rag = np.zeros_like(edge)
    for _ in range(26):
        ang = rng.uniform(0, 2 * np.pi)
        rr = rng.uniform(0.82, 1.08)
        rag += _glow(cv, np.cos(ang) * rr * cv.aspect, np.sin(ang) * rr, rng.uniform(0.12, 0.28), rng.uniform(0.12, 0.28))
    burn = np.clip(edge * 0.85 + rag * 0.5, 0, 1.2)
    hot = np.clip(burn * 1.1, 0, 1)
    col = hexc("#b71c1c")[None, None, :] * (1 - hot[..., None]) + hexc("#ff7a18")[None, None, :] * hot[..., None]
    hottest = np.clip((burn - 0.8) * 2.0, 0, 1)[..., None]
    col = col * (1 - hottest) + hexc("#fff3b0")[None, None, :] * hottest
    cv.paint(np.clip(burn * 0.95, 0, 1), col, 0.9)
    return cv


def fx_prism_rainbow() -> _FxCanvas:
    cv = _FxCanvas()
    t = (cv.X / (2 * cv.aspect) + 0.5) + 0.32 * cv.Y
    hue = (t * 1.1) % 1.0
    h6 = hue * 6.0
    cols = np.zeros((cv.h, cv.w, 3))
    for i in range(6):
        m = ((h6 >= i) & (h6 < i + 1)).astype(np.float64)
        f = h6 - i
        if i == 0:
            c = np.stack([np.ones_like(f), f, np.zeros_like(f)], -1)
        elif i == 1:
            c = np.stack([1 - f, np.ones_like(f), np.zeros_like(f)], -1)
        elif i == 2:
            c = np.stack([np.zeros_like(f), np.ones_like(f), f], -1)
        elif i == 3:
            c = np.stack([np.zeros_like(f), 1 - f, np.ones_like(f)], -1)
        elif i == 4:
            c = np.stack([f, np.zeros_like(f), np.ones_like(f)], -1)
        else:
            c = np.stack([np.ones_like(f), np.zeros_like(f), 1 - f], -1)
        cols += c * m[..., None]
    band = np.exp(-(((cv.Y + 0.22 * cv.X - 0.02) / 0.42) ** 2))
    streak = 0.75 + 0.25 * np.sin(cv.X * 22.0 + cv.Y * 5.0)
    cv.paint(np.clip(band * streak * 0.9, 0, 1), cols, 0.42)
    return cv


def fx_confetti() -> _FxCanvas:
    cv = _FxCanvas()
    rng = np.random.default_rng(505)
    a = cv.aspect
    pal = ["#ff5fa2", "#5ce1e6", "#ffe066", "#8a6cff", "#35c27a", "#ff8c42", "#ffffff"]
    for _ in range(150):
        cx, cy = rng.uniform(-a, a), rng.uniform(-1, 1)
        w, h = rng.uniform(0.018, 0.05), rng.uniform(0.01, 0.028)
        ang = rng.uniform(0, np.pi)
        ca, sa = math.cos(ang), math.sin(ang)
        u = (cv.X - cx) * ca + (cv.Y - cy) * sa
        v = -(cv.X - cx) * sa + (cv.Y - cy) * ca
        m = (np.abs(u) <= w) & (np.abs(v) <= h)
        cv.paint(m.astype(np.float64), hexc(pal[int(rng.integers(0, len(pal)))]), rng.uniform(0.65, 0.95))
    return cv


def fx_glitch_streaks() -> _FxCanvas:
    cv = _FxCanvas()
    rng = np.random.default_rng(606)
    a = cv.aspect
    pal = ["#00f5ff", "#ff2e88", "#ffffff", "#ff3b3b", "#5cff8f", "#3d8bfd", "#ffe066"]
    for _ in range(34):
        y0 = rng.uniform(-1, 1)
        hh = rng.uniform(0.006, 0.035)
        x0 = rng.uniform(-a, a * 0.4)
        ww = rng.uniform(0.2, 1.8)
        m = (np.abs(cv.Y - y0) <= hh) & (cv.X >= x0) & (cv.X <= x0 + ww)
        cv.paint(m.astype(np.float64), hexc(pal[int(rng.integers(0, len(pal)))]), rng.uniform(0.25, 0.7))
    for _ in range(14):
        x0, y0 = rng.uniform(-a, a), rng.uniform(-1, 1)
        ww, hh = rng.uniform(0.04, 0.2), rng.uniform(0.03, 0.12)
        m = (np.abs(cv.X - x0) <= ww) & (np.abs(cv.Y - y0) <= hh)
        cv.paint(m.astype(np.float64), hexc(pal[int(rng.integers(0, len(pal)))]), rng.uniform(0.2, 0.5))
    return cv


FX_FUNCS = {
    "light_leak_warm": fx_light_leak_warm, "light_leak_red": fx_light_leak_red,
    "light_leak_blue": fx_light_leak_blue, "bokeh_gold": fx_bokeh_gold,
    "dust_particles": fx_dust_particles, "snowfall": fx_snowfall, "film_burn": fx_film_burn,
    "prism_rainbow": fx_prism_rainbow, "confetti": fx_confetti, "glitch_streaks": fx_glitch_streaks,
}


def generate_fx() -> None:
    out = ASSETS_DIR / "fx"
    out.mkdir(parents=True, exist_ok=True)
    for item in catalog.FX_OVERLAYS:
        stem = Path(item["file"]).stem
        fn = FX_FUNCS.get(stem)
        if fn is None:
            continue
        cv = fn()
        p = ASSETS_DIR / item["file"]
        p.parent.mkdir(parents=True, exist_ok=True)
        write_png(p, cv.rgba8())


# ===========================================================================
# Orchestration
# ===========================================================================
def expected_files() -> list[str]:
    files = [st["file"] for st in catalog.STICKERS]
    files += ["icon.png"]
    files += [s["file"] for s in catalog.SOUNDS]
    files += [rel for rel, _ in SAMPLES]
    files += [lk["lut"] for lk in catalog.LOOKS if lk.get("lut")]
    files += MASK_FILES
    files += [fx["file"] for fx in catalog.FX_OVERLAYS]
    return files


def _up_to_date() -> bool:
    if not MANIFEST.is_file():
        return False
    try:
        m = json.loads(MANIFEST.read_text(encoding="utf-8"))
    except Exception:
        return False
    if m.get("version") != ASSET_VERSION:
        return False
    for rel in expected_files():
        if not (ASSETS_DIR / rel).is_file():
            return False
    return set(m.get("files", [])) >= set(expected_files())


def generate_all(log=print) -> None:
    ASSETS_DIR.mkdir(parents=True, exist_ok=True)
    (ASSETS_DIR / "stickers").mkdir(exist_ok=True)
    (ASSETS_DIR / "sounds").mkdir(exist_ok=True)
    (ASSETS_DIR / "samples").mkdir(exist_ok=True)
    if log:
        log("Generating stickers ...")
    generate_stickers()
    make_icon(ASSETS_DIR / "icon.png")
    if log:
        log("Generating sounds ...")
    generate_sounds(log=None)
    if log:
        log("Rendering sample media ...")
    generate_samples(log=None)
    if log:
        log("Generating 3D LUT packs ...")
    generate_luts(log=None)
    if log:
        log("Generating mask shapes ...")
    generate_masks()
    if log:
        log("Generating FX overlays ...")
    generate_fx()
    MANIFEST.write_text(json.dumps({"version": ASSET_VERSION, "files": expected_files()}, indent=1),
                        encoding="utf-8")


def ensure_assets(log=print, force: bool = False) -> bool:
    """Generate bundled assets if missing or stale. Returns True if generated."""
    if not force and _up_to_date():
        return False
    generate_all(log=log)
    return True


if __name__ == "__main__":
    force = "--force" in sys.argv
    print("EverCut asset generator")
    made = ensure_assets(force=force)
    if not made:
        print("Assets are up to date.")
    else:
        total = sum(p.stat().st_size for p in ASSETS_DIR.rglob("*") if p.is_file())
        print(f"Assets generated: {len(expected_files())} files, {total / 1e6:.1f} MB in {ASSETS_DIR}")


