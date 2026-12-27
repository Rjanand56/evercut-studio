"""NumPy + FFmpeg renderer for Motion Graphics compositions.

* Shapes are rasterised analytically from signed-distance fields.
* Text is rasterised once with FFmpeg's drawtext (white mask) and tinted.
* Layers are transformed (position / scale / rotation / opacity) with bilinear
  sampling and composited in premultiplied RGBA.
* Frames are piped to FFmpeg (libx264) for MP4 export.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import threading
from collections import OrderedDict
from pathlib import Path

import numpy as np

from ..config import FFMPEG, FFPROBE, MG_WORK_DIR, resolve_font
from . import model as M

# ---------------------------------------------------------------------------
# Caches
# ---------------------------------------------------------------------------
_RASTER_CACHE: "OrderedDict[str, tuple]" = OrderedDict()
_MASK_CACHE: "OrderedDict[str, object]" = OrderedDict()
_TILE_CACHE: "OrderedDict[tuple, object]" = OrderedDict()
_CACHE_LOCK = threading.Lock()
_RASTER_MAX = 72
_MASK_MAX = 48
_TILE_MAX = 20
_TEXTWORK = Path(MG_WORK_DIR)
_TEXTWORK.mkdir(parents=True, exist_ok=True)


def clear_caches():
    with _CACHE_LOCK:
        _RASTER_CACHE.clear()
        _MASK_CACHE.clear()
        _TILE_CACHE.clear()


# ---------------------------------------------------------------------------
# Colour helpers
# ---------------------------------------------------------------------------
def hex_rgb(color: str, default=(1.0, 1.0, 1.0)) -> np.ndarray:
    s = str(color or "").strip().lstrip("#")
    if len(s) == 3:
        s = "".join(c * 2 for c in s)
    try:
        if len(s) >= 6:
            return np.array([int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)], dtype=np.float32) / 255.0
    except Exception:
        pass
    return np.array(default, dtype=np.float32)


def rgb_hex(rgb) -> str:
    return "#%02x%02x%02x" % tuple(int(max(0, min(255, round(float(v) * 255)))) for v in rgb[:3])


# ---------------------------------------------------------------------------
# Blur / sampling helpers
# ---------------------------------------------------------------------------
def _box1d(a: np.ndarray, r: int, axis: int) -> np.ndarray:
    if r < 1:
        return a
    a = np.moveaxis(a, axis, 0)
    pad = np.concatenate([np.repeat(a[:1], r, axis=0), a, np.repeat(a[-1:], r + 1, axis=0)], axis=0)
    cs = np.cumsum(pad, axis=0, dtype=np.float32)
    out = (cs[2 * r + 1:] - cs[:-(2 * r + 1)]) / float(2 * r + 1)
    return np.moveaxis(out, 0, axis)


def gaussian_blur(a: np.ndarray, blur_px: float) -> np.ndarray:
    """Fast 3-pass box blur approximating a Gaussian of sigma ≈ blur_px / 2."""
    r = int(round(max(0.0, float(blur_px)) * 0.34))
    if r < 1:
        return a
    r = min(r, 90)
    out = a.astype(np.float32, copy=False)
    for _ in range(3):
        out = _box1d(out, r, 0)
        out = _box1d(out, r, 1)
    return out


def _shift2d(a: np.ndarray, dx: int, dy: int) -> np.ndarray:
    if dx == 0 and dy == 0:
        return a
    h, w = a.shape[:2]
    out = np.zeros_like(a)
    xs0, xs1 = max(0, -dx), min(w, w - dx)
    ys0, ys1 = max(0, -dy), min(h, h - dy)
    if xs0 < xs1 and ys0 < ys1:
        out[ys0 + dy:ys1 + dy, xs0 + dx:xs1 + dx] = a[ys0:ys1, xs0:xs1]
    return out


def _bilinear(rgba: np.ndarray, sx: np.ndarray, sy: np.ndarray) -> np.ndarray:
    h, w = rgba.shape[:2]
    x = sx - 0.5
    y = sy - 0.5
    valid = (x > -1.0) & (x < w) & (y > -1.0) & (y < h)
    x0 = np.floor(x).astype(np.int32)
    y0 = np.floor(y).astype(np.int32)
    fx = np.clip(x - x0, 0.0, 1.0).astype(np.float32)[..., None]
    fy = np.clip(y - y0, 0.0, 1.0).astype(np.float32)[..., None]
    x0c = np.clip(x0, 0, w - 1)
    x1c = np.clip(x0 + 1, 0, w - 1)
    y0c = np.clip(y0, 0, h - 1)
    y1c = np.clip(y0 + 1, 0, h - 1)
    c00 = rgba[y0c, x0c]
    c10 = rgba[y0c, x1c]
    c01 = rgba[y1c, x0c]
    c11 = rgba[y1c, x1c]
    out = (c00 * (1.0 - fx) + c10 * fx) * (1.0 - fy) + (c01 * (1.0 - fx) + c11 * fx) * fy
    out *= valid[..., None].astype(np.float32)
    return out


def _resize_rgba(premul: np.ndarray, tw: int, th: int) -> np.ndarray:
    h, w = premul.shape[:2]
    if (w, h) == (tw, th):
        return premul
    xs = (np.arange(tw, dtype=np.float32) + 0.5) * (w / float(tw))
    ys = (np.arange(th, dtype=np.float32) + 0.5) * (h / float(th))
    gx, gy = np.meshgrid(xs, ys)
    return _bilinear(premul, gx, gy)


def _bilinear_axis(premul: np.ndarray, lx: np.ndarray, ly: np.ndarray) -> np.ndarray:
    """Separable bilinear sampling for axis-aligned layers (rotation == 0).

    ``lx`` are local pixel coordinates along x (length = out width) and ``ly``
    along y (length = out height); pixel i spans [i, i+1].
    """
    h, w = premul.shape[:2]
    # --- columns
    xi = lx - 0.5
    x0 = np.floor(xi).astype(np.int32)
    fx = np.clip(xi - x0, 0.0, 1.0).astype(np.float32)
    valid_x = ((xi > -1.0) & (xi < w)).astype(np.float32)
    x0c = np.clip(x0, 0, w - 1)
    x1c = np.clip(x0 + 1, 0, w - 1)
    cols = premul[:, x0c, :] * (1.0 - fx)[None, :, None] + premul[:, x1c, :] * fx[None, :, None]
    cols *= valid_x[None, :, None]
    # --- rows
    yi = ly - 0.5
    y0 = np.floor(yi).astype(np.int32)
    fy = np.clip(yi - y0, 0.0, 1.0).astype(np.float32)
    valid_y = ((yi > -1.0) & (yi < h)).astype(np.float32)
    y0c = np.clip(y0, 0, h - 1)
    y1c = np.clip(y0 + 1, 0, h - 1)
    out = cols[y0c, :, :] * (1.0 - fy)[:, None, None] + cols[y1c, :, :] * fy[:, None, None]
    out *= valid_y[:, None, None]
    return out


def _composite_tile(canvas: np.ndarray, tile) -> None:
    if tile is None:
        return
    x0, y0, x1, y1, rgba = tile
    region = canvas[y0:y1, x0:x1, :]
    a = rgba[..., 3:4]
    region[:] = rgba[..., :3] + region * (1.0 - a)


# ---------------------------------------------------------------------------
# Signed distance functions
# ---------------------------------------------------------------------------
def _sd_round_box(x: np.ndarray, y: np.ndarray, hw: float, hh: float, r: float) -> np.ndarray:
    r = max(0.0, min(r, hw, hh))
    qx = np.abs(x) - (hw - r)
    qy = np.abs(y) - (hh - r)
    outside = np.sqrt(np.maximum(qx, 0.0) ** 2 + np.maximum(qy, 0.0) ** 2)
    inside = np.minimum(np.maximum(qx, qy), 0.0)
    return outside + inside - r


def _sd_ellipse(x: np.ndarray, y: np.ndarray, rx: float, ry: float) -> np.ndarray:
    rx = max(rx, 0.5)
    ry = max(ry, 0.5)
    k = np.sqrt((x / rx) ** 2 + (y / ry) ** 2)
    return (k - 1.0) * min(rx, ry)


def _sd_polygon(x: np.ndarray, y: np.ndarray, verts: list[tuple[float, float]]) -> np.ndarray:
    d = (x - verts[0][0]) ** 2 + (y - verts[0][1]) ** 2
    s = np.ones_like(x, dtype=np.float32)
    n = len(verts)
    for i in range(n):
        vix, viy = verts[i]
        vjx, vjy = verts[(i - 1) % n]
        ex, ey = vjx - vix, vjy - viy
        wx, wy = x - vix, y - viy
        t = np.clip((wx * ex + wy * ey) / max(1e-9, ex * ex + ey * ey), 0.0, 1.0)
        bx, by = wx - ex * t, wy - ey * t
        d = np.minimum(d, bx * bx + by * by)
        c1 = y >= viy
        c2 = y < vjy
        c3 = ex * wy > ey * wx
        flip = (c1 & c2 & c3) | (~c1 & ~c2 & ~c3)
        s = np.where(flip, -s, s)
    return s * np.sqrt(d)


def _gradient_t(x: np.ndarray, y: np.ndarray, W: float, H: float, angle_deg: float) -> np.ndarray:
    th = math.radians(float(angle_deg))
    gx = x / max(1.0, W / 2.0)
    gy = y / max(1.0, H / 2.0)
    t = 0.5 + 0.5 * (gx * math.cos(th) + gy * math.sin(th))
    return np.clip(t, 0.0, 1.0).astype(np.float32)


# ---------------------------------------------------------------------------
# Text rasterisation via FFmpeg drawtext (white mask)
# ---------------------------------------------------------------------------
def _ffmpeg_text_alpha(text: str, font_file: str, size: int, line_spacing: int,
                       border_px: int, canvas_w: int, canvas_h: int) -> np.ndarray | None:
    """Return float alpha mask (canvas_h, canvas_w) rendered by FFmpeg."""
    h = hashlib.md5(f"{text}|{font_file}|{size}|{line_spacing}|{border_px}|{canvas_w}|{canvas_h}".encode("utf-8")).hexdigest()[:16]
    txt_name = f"txt_{h}.txt"
    txt_path = _TEXTWORK / txt_name
    try:
        txt_path.write_bytes(text.encode("utf-8"))
    except Exception:
        return None
    border = f":borderw={int(border_px)}:bordercolor=white" if border_px > 0 else ""
    vf = (f"drawtext=fontfile={font_file}:textfile={txt_name}:fontcolor=white:fontsize={size}:"
          f"line_spacing={line_spacing}:expansion=none:x=(w-text_w)/2:y=(h-text_h)/2{border}")
    cmd = [FFMPEG, "-hide_banner", "-loglevel", "error", "-f", "lavfi",
           "-i", f"color=c=black@0.0:s={canvas_w}x{canvas_h}:r=1,format=rgba",
           "-vf", vf, "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgba", "pipe:1"]
    proc = subprocess.run(cmd, capture_output=True, cwd=str(_TEXTWORK))
    if proc.returncode != 0 or len(proc.stdout) != canvas_w * canvas_h * 4:
        raise RuntimeError("Text render failed: " + proc.stderr.decode("utf-8", "replace")[:240])
    arr = np.frombuffer(proc.stdout, dtype=np.uint8).reshape(canvas_h, canvas_w, 4)
    return arr[..., 3].astype(np.float32) / 255.0


def _text_masks(layer: dict) -> tuple[np.ndarray, np.ndarray | None, np.ndarray] | None:
    """Return (fill_mask, stroke_mask, total_mask) cropped to content bbox."""
    text = str(layer.get("text", "") or "")
    if not text.strip():
        return None
    size = max(6, int(round(float(layer.get("font_size", 96) or 96))))
    sw = max(0.0, float(layer.get("stroke_width", 0.0) or 0.0))
    bold = bool(layer.get("bold", False))
    italic = bool(layer.get("italic", False))
    font_name = str(layer.get("font", "Segoe UI") or "Segoe UI")
    try:
        font_path = resolve_font(font_name, bold, italic)
    except Exception:
        font_path = resolve_font("Segoe UI", bold, italic)
    font_file = font_path.name
    dst_font = _TEXTWORK / font_file
    if not dst_font.is_file():
        try:
            shutil.copyfile(font_path, dst_font)
        except Exception:
            pass
    line_spacing = int(round(max(0.0, float(layer.get("line_spacing", 1.08) or 1.08) - 1.0) * size))
    border_px = int(round(sw)) if sw >= 0.5 else 0
    key = json.dumps([text, font_file, size, line_spacing, border_px], ensure_ascii=False)
    with _CACHE_LOCK:
        hit = _MASK_CACHE.get(key)
        if hit is not None:
            _MASK_CACHE.move_to_end(key)
            return hit
    lines = text.split("\n")
    maxlen = max(1, max(len(ln) for ln in lines))
    canvas_w = int(min(3400, max(160, maxlen * size * 0.92 + 140 + border_px * 4)))
    canvas_h = int(min(3400, max(80, len(lines) * size * 1.55 + 100 + border_px * 4)))
    try:
        fill_full = _ffmpeg_text_alpha(text, font_file, size, line_spacing, 0, canvas_w, canvas_h)
        total_full = fill_full
        if border_px > 0:
            total_full = _ffmpeg_text_alpha(text, font_file, size, line_spacing, border_px, canvas_w, canvas_h)
    except Exception:
        return None
    if total_full is None:
        return None
    ys, xs = np.where(total_full > 0.004)
    if len(xs) == 0:
        return None
    pad = 2 + (6 if border_px > 0 else 0)
    x0, x1 = max(0, int(xs.min()) - pad), min(canvas_w, int(xs.max()) + pad + 1)
    y0, y1 = max(0, int(ys.min()) - pad), min(canvas_h, int(ys.max()) + pad + 1)
    fill = fill_full[y0:y1, x0:x1]
    total = total_full[y0:y1, x0:x1]
    if border_px > 0:
        stroke = np.clip(total - fill, 0.0, 1.0)
    else:
        stroke = None
    res = (fill.astype(np.float32), (stroke.astype(np.float32) if stroke is not None else None),
           total.astype(np.float32))
    with _CACHE_LOCK:
        _MASK_CACHE[key] = res
        while len(_MASK_CACHE) > _MASK_MAX:
            _MASK_CACHE.popitem(last=False)
    return res


# ---------------------------------------------------------------------------
# Effects compositing (glow + shadow) on premultiplied RGBA
# ---------------------------------------------------------------------------
def _finish_with_effects(premul: np.ndarray, layer: dict) -> np.ndarray:
    alpha = premul[..., 3].astype(np.float32)
    base_rgb = np.zeros(premul.shape[:2] + (3,), dtype=np.float32)
    base_a = np.zeros(premul.shape[:2], dtype=np.float32)
    if layer.get("shadow"):
        op = max(0.0, min(100.0, float(layer.get("shadow_opacity", 55.0) or 55.0))) / 100.0
        blur = float(layer.get("shadow_blur", 12.0) or 0.0)
        dx = int(round(float(layer.get("shadow_dx", 6.0) or 0.0)))
        dy = int(round(float(layer.get("shadow_dy", 6.0) or 0.0)))
        b = gaussian_blur(alpha, blur) if blur > 0.5 else alpha
        b = _shift2d(b, dx, dy)
        sa = np.clip(b * op * 1.25, 0.0, 1.0)
        col = hex_rgb(layer.get("shadow_color", "#000000"), (0, 0, 0))
        base_rgb = col[None, None, :] * sa[..., None]
        base_a = sa
    if layer.get("glow"):
        op = max(0.0, min(100.0, float(layer.get("glow_opacity", 85.0) or 85.0))) / 100.0
        blur = float(layer.get("glow_blur", 16.0) or 0.0)
        b = gaussian_blur(alpha, blur) if blur > 0.5 else alpha
        ga = np.clip(b * op * 1.55, 0.0, 1.0)
        col = hex_rgb(layer.get("glow_color", "#17c3b2"), (0.09, 0.76, 0.7))
        grgb = col[None, None, :] * ga[..., None]
        base_rgb = grgb + base_rgb * (1.0 - ga[..., None])
        base_a = ga + base_a * (1.0 - ga)
    if not layer.get("shadow") and not layer.get("glow"):
        return premul
    m_a = alpha[..., None]
    out = np.empty_like(premul)
    out[..., :3] = premul[..., :3] + base_rgb * (1.0 - m_a)
    out[..., 3] = alpha + base_a * (1.0 - alpha)
    return out


def _colorize_masks(fill_mask: np.ndarray, stroke_mask: np.ndarray | None, layer: dict,
                    W: float, H: float, pad_x: float, pad_y: float, total_mask: np.ndarray) -> np.ndarray:
    """Build premultiplied RGBA from fill + stroke masks over a WxH box inside the raster."""
    h, w = fill_mask.shape[:2]
    x0 = max(0, int(round(pad_x)))
    y0 = max(0, int(round(pad_y)))
    xs = (np.arange(w, dtype=np.float32) + 0.5 - pad_x - W / 2.0)
    ys = (np.arange(h, dtype=np.float32) + 0.5 - pad_y - H / 2.0)
    gx, gy = np.meshgrid(xs, ys)
    fill_col = hex_rgb(layer.get("fill", "#17c3b2"))
    if layer.get("gradient"):
        t = _gradient_t(gx, gy, W, H, float(layer.get("gradient_angle", 0.0) or 0.0))[..., None]
        col2 = hex_rgb(layer.get("fill2", "#7c4dff"))
        fill_rgb = fill_col[None, None, :] * (1.0 - t) + col2[None, None, :] * t
    else:
        fill_rgb = np.broadcast_to(fill_col[None, None, :], (h, w, 3)).astype(np.float32)
    rgb = fill_rgb * fill_mask[..., None]
    a = fill_mask.astype(np.float32)
    if stroke_mask is not None and float(layer.get("stroke_width", 0.0) or 0.0) > 0.05:
        scol = hex_rgb(layer.get("stroke", "#000000"), (0, 0, 0))
        sa = stroke_mask
        rgb = rgb * (1.0 - sa[..., None]) + scol[None, None, :] * sa[..., None]
        a = sa + a * (1.0 - sa)
    premul = np.empty((h, w, 4), dtype=np.float32)
    premul[..., :3] = rgb
    premul[..., 3] = a
    return _finish_with_effects(premul, layer)


# ---------------------------------------------------------------------------
# Shape raster builder
# ---------------------------------------------------------------------------
def _shape_raster(layer: dict) -> tuple[np.ndarray, float, float, tuple[float, float, float, float]] | None:
    ltype = layer.get("type")
    W = max(1.0, float(layer.get("width", 100.0) or 1.0))
    H = max(1.0, float(layer.get("height", 100.0) or 1.0))
    sw = max(0.0, float(layer.get("stroke_width", 0.0) or 0.0))
    gb = float(layer.get("glow_blur", 16.0) or 0.0)
    sb = float(layer.get("shadow_blur", 12.0) or 0.0)
    sdx = float(layer.get("shadow_dx", 6.0) or 0.0)
    sdy = float(layer.get("shadow_dy", 8.0) or 0.0)
    pad_glow = (gb * 2.6 + 6.0) if layer.get("glow") else 0.0
    pad_shadow = (max(abs(sdx), abs(sdy)) + sb * 2.6 + 6.0) if layer.get("shadow") else 0.0
    pad = int(math.ceil(min(150.0, max(2.0 + sw / 2.0, pad_glow, pad_shadow, 2.0))))
    rw, rh = int(math.ceil(W + 2 * pad)), int(math.ceil(H + 2 * pad))
    if rw > 3600 or rh > 3600:
        # scale down huge shapes to keep memory in check
        scale = 3600.0 / max(rw, rh)
        W, H, pad = W * scale, H * scale, pad * scale
        rw, rh = int(math.ceil(W + 2 * pad)), int(math.ceil(H + 2 * pad))
    xs = (np.arange(rw, dtype=np.float32) + 0.5 - pad - W / 2.0)
    ys = (np.arange(rh, dtype=np.float32) + 0.5 - pad - H / 2.0)
    X, Y = np.meshgrid(xs, ys)
    if ltype == "ellipse":
        d = _sd_ellipse(X, Y, W / 2.0, H / 2.0)
    elif ltype == "triangle":
        verts = [(0.0, -H / 2.0), (W / 2.0, H / 2.0), (-W / 2.0, H / 2.0)]
        d = _sd_polygon(X, Y, verts)
    elif ltype == "star":
        pts = max(3, int(layer.get("points", 5) or 5))
        inner = max(0.05, min(0.95, float(layer.get("inner", 0.42) or 0.42)))
        rx, ry = W / 2.0, H / 2.0
        verts = []
        for i in range(pts * 2):
            ang = -math.pi / 2.0 + i * math.pi / pts
            rr = 1.0 if i % 2 == 0 else inner
            verts.append((rx * rr * math.cos(ang), ry * rr * math.sin(ang)))
        d = _sd_polygon(X, Y, verts)
    elif ltype == "line":
        r = max(1.0, min(W, H) / 2.0)
        half = max(0.0, W / 2.0 - r)
        dx = np.maximum(np.abs(X) - half, 0.0)
        d = np.sqrt(dx * dx + Y * Y) - r
    else:  # rect / solid / fallback
        radius = float(layer.get("radius", 0.0) or 0.0) if ltype != "solid" else 0.0
        d = _sd_round_box(X, Y, W / 2.0, H / 2.0, radius)
    fill_mask = np.clip(0.5 - d, 0.0, 1.0).astype(np.float32)
    stroke_mask = np.clip(0.5 - (np.abs(d) - sw / 2.0), 0.0, 1.0).astype(np.float32) if sw > 0.05 else None
    premul = _colorize_masks(fill_mask, stroke_mask, layer, W, H, pad, pad, fill_mask)
    ax = pad + float(layer.get("anchor_x", 0.5)) * W
    ay = pad + float(layer.get("anchor_y", 0.5)) * H
    box = (pad, pad, pad + W, pad + H)
    return premul, ax, ay, box


def image_dimensions(path: str | Path) -> tuple[int, int]:
    try:
        r = subprocess.run([FFPROBE, "-v", "error", "-select_streams", "v:0", "-show_entries",
                            "stream=width,height", "-of", "csv=s=x:p=0", str(path)],
                           capture_output=True, text=True, timeout=15)
        m = re.search(r"(\d+)\s*x\s*(\d+)", r.stdout or "")
        if m:
            return int(m.group(1)), int(m.group(2))
    except Exception:
        pass
    return 0, 0


def _image_raster(layer: dict) -> tuple[np.ndarray, float, float, tuple[float, float, float, float]] | None:
    path = str(layer.get("path", "") or "")
    if not path or not Path(path).is_file():
        # friendly placeholder box when no image is selected
        W = max(40.0, float(layer.get("width", 320.0) or 320.0))
        H = max(40.0, float(layer.get("height", 200.0) or 200.0))
        tmp = dict(layer)
        tmp.update({"type": "rect", "radius": 16.0, "fill": layer.get("fill", "#2a3040"), "stroke": "#5c667a",
                    "stroke_width": 2.0, "glow": False, "shadow": False})
        res = _shape_raster(tmp)
        if res is None:
            return None
        premul, ax, ay, box = res
        return premul, ax, ay, box
    nat_w, nat_h = image_dimensions(path)
    if nat_w <= 0 or nat_h <= 0:
        return None
    req_w = float(layer.get("width", 0.0) or 0.0)
    req_h = float(layer.get("height", 0.0) or 0.0)
    if req_w > 0 and req_h > 0:
        tw, th = req_w, req_h
    elif req_w > 0:
        tw, th = req_w, req_w * nat_h / nat_w
    elif req_h > 0:
        th, tw = req_h, req_h * nat_w / nat_h
    else:
        tw, th = float(nat_w), float(nat_h)
    tiw, tih = max(1, int(round(tw))), max(1, int(round(th)))
    r = subprocess.run([FFMPEG, "-hide_banner", "-loglevel", "error", "-i", path, "-frames:v", "1",
                        "-f", "rawvideo", "-pix_fmt", "rgba", "pipe:1"], capture_output=True, timeout=30)
    if r.returncode != 0 or len(r.stdout) < nat_w * nat_h * 4:
        return None
    arr = np.frombuffer(r.stdout[: nat_w * nat_h * 4], dtype=np.uint8).reshape(nat_h, nat_w, 4).astype(np.float32) / 255.0
    arr[..., :3] *= arr[..., 3:4]  # premultiply
    premul = _resize_rgba(arr, tiw, tih).astype(np.float32)
    premul = _finish_with_effects(premul, layer)
    w = premul.shape[1]
    h = premul.shape[0]
    return premul, w / 2.0, h / 2.0, (0.0, 0.0, float(w), float(h))


def _text_raster(layer: dict) -> tuple[np.ndarray, float, float, tuple[float, float, float, float]] | None:
    masks = _text_masks(layer)
    if masks is None:
        return None
    fill_mask, stroke_mask, total_mask = masks
    h, w = fill_mask.shape[:2]
    premul = _colorize_masks(fill_mask, stroke_mask, layer, float(w), float(h), 0.0, 0.0, total_mask)
    return premul, w / 2.0, h / 2.0, (0.0, 0.0, float(w), float(h))


def _raster_key(layer: dict) -> str:
    keys = ("type", "text", "font", "font_size", "bold", "italic", "line_spacing", "fill", "fill2", "gradient",
            "gradient_angle", "stroke", "stroke_width", "radius", "width", "height", "points", "inner",
            "shadow", "shadow_color", "shadow_blur", "shadow_dx", "shadow_dy", "shadow_opacity", "glow",
            "glow_color", "glow_blur", "glow_opacity", "anchor_x", "anchor_y", "path", "scale_x", "scale_y")
    data = [layer.get(k) for k in keys]
    if layer.get("type") == "image":
        p = str(layer.get("path", "") or "")
        try:
            st = Path(p).stat()
            data.append((st.st_size, st.st_mtime))
        except Exception:
            data.append(None)
    return hashlib.md5(json.dumps(data, default=str, sort_keys=True).encode("utf-8")).hexdigest()


def get_raster(layer: dict, cache: dict | None = None):
    """Return (premultiplied RGBA float32, anchor_x, anchor_y, content box) or None."""
    key = _raster_key(layer)
    if cache is not None:
        if key in cache:
            return cache[key]
    else:
        with _CACHE_LOCK:
            if key in _RASTER_CACHE:
                _RASTER_CACHE.move_to_end(key)
                return _RASTER_CACHE[key]
    ltype = layer.get("type", "rect")
    try:
        if ltype == "text":
            res = _text_raster(layer)
        elif ltype == "image":
            res = _image_raster(layer)
        else:
            res = _shape_raster(layer)
    except Exception:
        res = None
    if cache is not None:
        cache[key] = res
        if len(cache) > 120:
            cache.pop(next(iter(cache)))
    else:
        with _CACHE_LOCK:
            _RASTER_CACHE[key] = res
            while len(_RASTER_CACHE) > _RASTER_MAX:
                _RASTER_CACHE.popitem(last=False)
    return res


# ---------------------------------------------------------------------------
# Frame compositing
# ---------------------------------------------------------------------------
def _transform_corner(dx: float, dy: float, x: float, y: float, kx: float, ky: float, cos_t: float, sin_t: float):
    return (x + (dx * kx) * cos_t - (dy * ky) * sin_t, y + (dx * kx) * sin_t + (dy * ky) * cos_t)


def layer_bbox(comp: dict, layer: dict, t: float, cache: dict | None = None):
    """Axis-aligned bounding box of the layer content in composition coordinates."""
    r = get_raster(layer, cache)
    if r is None:
        return None
    premul, ax, ay, box = r
    x = float(M.prop_value(layer, "x", t))
    y = float(M.prop_value(layer, "y", t))
    kx = float(M.prop_value(layer, "scale_x", t)) / 100.0
    ky = float(M.prop_value(layer, "scale_y", t)) / 100.0
    theta = math.radians(float(M.prop_value(layer, "rotation", t)))
    cos_t, sin_t = math.cos(theta), math.sin(theta)
    pts = []
    for dx, dy in ((box[0] - ax, box[1] - ay), (box[2] - ax, box[1] - ay),
                   (box[2] - ax, box[3] - ay), (box[0] - ax, box[3] - ay)):
        pts.append(_transform_corner(dx, dy, x, y, kx, ky, cos_t, sin_t))
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return (min(xs), min(ys), max(xs), max(ys))


_STATIC_PROPS = ("x", "y", "scale_x", "scale_y", "rotation", "opacity")


def _is_static_layer(layer: dict) -> bool:
    for p in _STATIC_PROPS:
        if M.kf_list(layer, p):
            return False
    return True


def _store_tile(key: tuple, tile):
    with _CACHE_LOCK:
        _TILE_CACHE[key] = tile
        _TILE_CACHE.move_to_end(key)
        while len(_TILE_CACHE) > _TILE_MAX:
            _TILE_CACHE.popitem(last=False)


def _build_tile(premul: np.ndarray, ax: float, ay: float, x: float, y: float, kx: float, ky: float,
                opacity: float, sx: float, sy: float, canvas_w: int, canvas_h: int):
    """Create an axis-aligned (rotation == 0) canvas-space tile, cropped to the canvas."""
    h, w = premul.shape[:2]
    left = (x - ax * kx) * sx
    top = (y - ay * ky) * sy
    tw = max(1, int(round(w * kx * sx)))
    th = max(1, int(round(h * ky * sy)))
    x0 = int(round(left))
    y0 = int(round(top))
    x1, y1 = x0 + tw, y0 + th
    if x1 <= 0 or y1 <= 0 or x0 >= canvas_w or y0 >= canvas_h:
        return None
    if tw == w and th == h and abs(left - x0) < 0.01 and abs(top - y0) < 0.01:
        res = premul
    else:
        lx = (np.arange(tw, dtype=np.float32) + 0.5 - left) / max(1e-6, kx * sx)
        ly = (np.arange(th, dtype=np.float32) + 0.5 - top) / max(1e-6, ky * sy)
        res = _bilinear_axis(premul, lx, ly)
    if opacity < 0.998:
        res = res * opacity
    cx0, cy0 = max(0, x0), max(0, y0)
    cx1, cy1 = min(canvas_w, x1), min(canvas_h, y1)
    if cx0 >= cx1 or cy0 >= cy1:
        return None
    sub = res[cy0 - y0:cy1 - y0, cx0 - x0:cx1 - x0]
    if sub is res:
        sub = sub.copy()
    return (cx0, cy0, cx1, cy1, np.ascontiguousarray(sub, dtype=np.float32))


def _draw_layer(canvas: np.ndarray, layer: dict, t: float, sx: float, sy: float, cache: dict | None = None):
    x = float(M.prop_value(layer, "x", t))
    y = float(M.prop_value(layer, "y", t))
    kx = float(M.prop_value(layer, "scale_x", t)) / 100.0
    ky = float(M.prop_value(layer, "scale_y", t)) / 100.0
    theta = math.radians(float(M.prop_value(layer, "rotation", t)))
    opacity = max(0.0, min(100.0, float(M.prop_value(layer, "opacity", t)))) / 100.0
    if opacity <= 0.002 or abs(kx) < 1e-4 or abs(ky) < 1e-4:
        return
    canvas_h, canvas_w = canvas.shape[:2]

    # --- Static layer fast path: build the finished tile once, then composite repeatedly
    static = _is_static_layer(layer)
    tile_key = None
    if static:
        tile_key = (_raster_key(layer), round(sx, 6), round(sy, 6), canvas_w, canvas_h)
        with _CACHE_LOCK:
            tile = _TILE_CACHE.get(tile_key)
            if tile is not None:
                _TILE_CACHE.move_to_end(tile_key)
        if tile is not None:
            _composite_tile(canvas, tile)
            return

    r = get_raster(layer, cache)
    if r is None:
        return
    premul, ax, ay, _box = r

    if abs(theta) < 1e-6:
        tile = _build_tile(premul, ax, ay, x, y, kx, ky, opacity, sx, sy, canvas_w, canvas_h)
        _composite_tile(canvas, tile)
        if static and tile_key is not None and tile is not None:
            _store_tile(tile_key, tile)
        return

    h, w = premul.shape[:2]
    cos_t, sin_t = math.cos(theta), math.sin(theta)
    corners = []
    for dx, dy in ((-ax, -ay), (w - ax, -ay), (w - ax, h - ay), (-ax, h - ay)):
        cx, cy = _transform_corner(dx, dy, x, y, kx, ky, cos_t, sin_t)
        corners.append((cx * sx, cy * sy))
    u0 = max(0, int(math.floor(min(c[0] for c in corners))) - 1)
    u1 = min(canvas_w, int(math.ceil(max(c[0] for c in corners))) + 1)
    v0 = max(0, int(math.floor(min(c[1] for c in corners))) - 1)
    v1 = min(canvas_h, int(math.ceil(max(c[1] for c in corners))) + 1)
    if u0 >= u1 or v0 >= v1:
        return
    us = np.arange(u0, u1, dtype=np.float32) + 0.5
    vs = np.arange(v0, v1, dtype=np.float32) + 0.5
    U, V = np.meshgrid(us, vs)
    rx = U / sx - x
    ry = V / sy - y
    qx = rx * cos_t + ry * sin_t
    qy = -rx * sin_t + ry * cos_t
    lu = qx / kx + ax
    lv = qy / ky + ay
    sample = _bilinear(premul, lu, lv)
    a = sample[..., 3:4] * opacity
    region = canvas[v0:v1, u0:u1, :]
    canvas[v0:v1, u0:u1, :] = sample[..., :3] * opacity + region * (1.0 - a)


def render_frame(comp: dict, t: float, width: int | None = None, height: int | None = None,
                 cache: dict | None = None) -> np.ndarray:
    """Render the composition at time ``t`` -> uint8 RGB array (h, w, 3)."""
    cw, ch = float(comp.get("width", 1280)), float(comp.get("height", 720))
    ow = int(width or cw)
    oh = int(height if height else round(ow * ch / max(1.0, cw)))
    ow = max(2, ow)
    oh = max(2, oh)
    sx, sy = ow / cw, oh / ch
    bg = hex_rgb(comp.get("bg", "#0c0f14"), (0.05, 0.06, 0.08))
    canvas = np.empty((oh, ow, 3), dtype=np.float32)
    canvas[:] = bg[None, None, :]
    t = float(t)
    for layer in comp.get("layers", []):
        if layer.get("type") == "audio":
            continue
        if not M.is_layer_active(layer, t):
            continue
        try:
            _draw_layer(canvas, layer, t, sx, sy, cache)
        except Exception:
            continue
    return np.clip(canvas * 255.0 + 0.5, 0.0, 255.0).astype(np.uint8)


def render_ppm(comp: dict, t: float, width: int, height: int) -> bytes:
    """Render a frame as binary PPM bytes (for tk.PhotoImage)."""
    frame = render_frame(comp, t, width, height)
    h, w = frame.shape[:2]
    return b"P6\n%d %d\n255\n" % (w, h) + frame.tobytes()


def export_video(comp: dict, path: str | Path, *, width: int | None = None, height: int | None = None,
                 fps: int | None = None, progress=None, cancel_event=None) -> Path:
    """Render the whole composition to an H.264 MP4 using an FFmpeg pipe."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    cw = int(width or comp.get("width", 1280))
    ch = int(height or comp.get("height", 720))
    cw -= cw % 2
    ch -= ch % 2
    fps_i = int(fps or comp.get("fps", 30) or 30)
    dur = float(comp.get("duration", 6.0) or 6.0)
    total = max(1, int(round(dur * fps_i)))
    cmd = [FFMPEG, "-y", "-hide_banner", "-loglevel", "error",
           "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{cw}x{ch}", "-r", str(fps_i), "-i", "-",
           "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "18",
           "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(path)]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
    cache: dict = {}
    try:
        for i in range(total):
            if cancel_event is not None and cancel_event.is_set():
                raise RuntimeError("Render cancelled")
            frame = render_frame(comp, i / float(fps_i), cw, ch, cache)
            proc.stdin.write(frame.tobytes())
            if progress is not None:
                try:
                    progress((i + 1) / float(total), i + 1, total)
                except Exception:
                    pass
        proc.stdin.close()
        err = proc.stderr.read().decode("utf-8", "replace")
        rc = proc.wait()
        if rc != 0:
            raise RuntimeError(err.strip()[:400] or f"ffmpeg exited with {rc}")
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass
        try:
            if path.exists():
                path.unlink()
        except Exception:
            pass
        raise
    return path


__all__ = ["render_frame", "render_ppm", "export_video", "layer_bbox", "get_raster", "clear_caches",
           "image_dimensions", "hex_rgb", "rgb_hex"]
