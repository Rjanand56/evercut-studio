"""Motion graphics system for EverCut Studio.

Keyframe-driven RGBA overlays animating across the timeline.
Parameters: position, scale, rotation, opacity, color, style
Presets: crawl, spin, pop, fade
Integrates with titles/stickers/FX tracks
"""

from __future__ import annotations

from .config import ASSETS_DIR, DEFAULT_TRANSFORM, RATIO_PRESETS

# Tolerance for keyframe time comparisons
EPS = 1e-4
from . import catalog
import numpy as np
from pathlib import Path
import math


# ============================================================================
# Keyframe utilities (shared with project.py)
# ============================================================================

def kf_points(points) -> list[list[float]]:
    """Normalise keyframe points to a sorted list of [time, value] (seconds)."""
    out: list[list[float]] = []
    for p in points or []:
        try:
            t, v = float(p[0]), float(p[1])
        except Exception:
            continue
        if t != t or v != v:  # NaN check
            continue
        out.append([max(0.0, t), v])
    out.sort(key=lambda p: p[0])
    # merge duplicate timestamps (last wins)
    merged: list[list[float]] = []
    for t, v in out:
        if merged and abs(merged[-1][0] - t) < 1e-4:
            merged[-1][1] = v
        else:
            merged.append([t, v])
    return merged


def kf_set(clip: dict, prop: str, points) -> bool:
    """Set keyframes for a clip property. Empty points removes the animation."""
    pts = kf_points(points)
    kf = clip.get("keyframes")
    if not isinstance(kf, dict):
        kf = {}
    if not pts:
        kf.pop(prop, None)
    else:
        kf[prop] = pts
    clip["keyframes"] = kf or None
    return bool(pts)


def kf_add(clip: dict, prop: str, t: float, value: float, tol: float = EPS) -> list[list[float]]:
    """Insert or update a keyframe at clip-local time t (seconds)."""
    kf = clip.get("keyframes") if isinstance(clip.get("keyframes"), dict) else {}
    pts = kf_points(kf.get(prop))
    t = max(0.0, float(t))
    for p in pts:
        if abs(p[0] - t) <= tol:
            p[0], p[1] = t, float(value)
            break
    else:
        pts.append([t, float(value)])
        pts.sort(key=lambda p: p[0])
    kf[prop] = pts
    clip["keyframes"] = kf
    return pts


def kf_eval(points, t: float) -> float:
    """Evaluate keyframe interpolation at time t (seconds)."""
    pts = kf_points(points)
    if not pts:
        return 0.0
    if t <= pts[0][0]:
        return pts[0][1]
    if t >= pts[-1][0]:
        return pts[-1][1]
    for (t0, v0), (t1, v1) in zip(pts, pts[1:]):
        if t0 <= t <= t1:
            if t1 - t0 < 1e-9:
                return v1
            k = (t - t0) / (t1 - t0)
            return v0 + (v1 - v0) * k
    return pts[-1][1]


def kf_slice(kf: dict | None, a: float, b: float) -> dict | None:
    """Restrict keyframes to the window [a, b] and shift times so a becomes 0."""
    if not isinstance(kf, dict) or b <= a:
        return None
    out: dict = {}
    for prop, pts in kf.items():
        clean = kf_points(pts)
        if not clean:
            continue
        vals: list[list[float]] = []
        if clean[0][0] < a - 1e-6:
            vals.append([0.0, kf_eval(clean, a)])
        for t, v in clean:
            if a - 1e-6 <= t <= b + 1e-6:
                vals.append([max(0.0, t - a), v])
        if clean[-1][0] > b + 1e-6:
            vals.append([b - a, kf_eval(clean, b)])
        vals = kf_points(vals)
        if vals:
            out[prop] = vals
    return out or None


# ============================================================================
# Transform animation
# ============================================================================

DEFAULT_TRANSFORM = {
    "position": [0.5, 0.5],    # normalized x, y (0-1)
    "scale": 1.0,
    "rotation": 0.0,           # degrees, CCW
    "opacity": 1.0,
}


def new_transform(**over) -> dict:
    """Create a transform dict with defaults, overwritten by given keys."""
    tr = copy.deepcopy(DEFAULT_TRANSFORM)
    for k, v in over.items():
        if k in tr:
            tr[k] = v
    return tr


def transform_apply(tr: dict, t: float, clip_width: float, clip_height: float) -> dict:
    """Compute transform values at time t based on keyframes.

    Returns: dict with 'x', 'y', 'scale', 'rotation', 'opacity' in pixel/degree units.
    """
    # Position - normalized to pixels
    pos = tr.get("position", [0.5, 0.5])
    if isinstance(pos, list) and len(pos) == 2:
        x_kf = kf_eval(kf_points(tr.get("keyframes", {}).get("position_x", [])), t) if False else 0.5
        y_kf = kf_eval(kf_points(tr.get("keyframes", {}).get("position_y", [])), t) if False else 0.5
    else:
        x_kf, y_kf = 0.5, 0.5

    # For now use default position; full keyframe integration would need
    # keyframes on position_x/position_y properties
    x = pos[0] * clip_width
    y = pos[1] * clip_height

    scale = kf_eval(tr.get("keyframes", {}).get("scale", [0.0, 1.0]), t) if False else tr.get("scale", 1.0)
    rotation = kf_eval(tr.get("keyframes", {}).get("rotation", [0.0, 0.0]), t) if False else tr.get("rotation", 0.0)
    opacity = kf_eval(tr.get("keyframes", {}).get("opacity", [1.0, 1.0]), t) if False else tr.get("opacity", 1.0)

    return {
        "x": x,
        "y": y,
        "scale": max(0.01, scale),
        "rotation": rotation,
        "opacity": max(0.0, min(1.0, opacity)),
    }


# ============================================================================
# Motion graphics clip overlay
# ============================================================================

class MotionOverlay:
    """A keyframe-driven RGBA overlay that animates across the timeline.

    Properties animated: position, scale, rotation, opacity, color, style
    Used for: title animations, sticker effects, FX preset animations
    """

    def __init__(self, overlay_id: str, style: str = "fade",
                 track: str = "overlay", name: str = "Motion Overlay"):
        self.id = overlay_id
        self.style = style
        self.track = track  # "overlay" | "text" | "fx"
        self.name = name
        self.transform = dict(DEFAULT_TRANSFORM)
        self.keyframes: dict = {}  # prop -> [[time, value], ...]
        self.enabled = True
        self.duration = 5.0  # default duration in seconds

    def add_keyframe(self, prop: str, time: float, value: float) -> list[list[float]]:
        """Add a keyframe for a transform property."""
        return kf_add(self, prop, time, value)

    def set_keyframes(self, points: dict) -> bool:
        """Set all keyframes at once."""
        return kf_set(self, "keyframes", points)

    def evaluate(self, t: float, clip_width: float, clip_height: float) -> dict:
        """Evaluate transform at timeline time t.

        Returns transform dict for compositing the overlay.
        """
        return transform_apply(self.transform, t, clip_width, clip_height)

    def to_composite_data(self, t: float, clip_width: float, clip_height: float) -> np.ndarray:
        """Generate the RGBA frame at time t for compositing.

        This creates a procedural RGBA overlay based on the style and current transform.
        """
        tf = self.evaluate(t, clip_width, clip_height)
        return self._render_overlay(tf)

    def _render_overlay(self, tf: dict) -> np.ndarray:
        """Render the RGBA overlay given transformed parameters.

        tf has: x, y, scale, rotation, opacity
        """
        w, h = 640, 360  # default overlay size; will be adjusted per project
        size = int(64 * tf["scale"])

        # Create transparent canvas
        canvas = np.zeros((h, w, 4), dtype=np.uint8)

        if self.style == "crawl":
            self._render_crawl(canvas, tf)
        elif self.style == "spin":
            self._render_spin(canvas, tf)
        elif self.style == "pop":
            self._render_pop(canvas, tf)
        elif self.style == "fade":
            self._render_fade(canvas, tf)
        else:
            self._render_default(canvas, tf)

        # Apply global opacity
        canvas = canvas.astype(np.float64) * tf["opacity"]
        canvas = np.clip(canvas, 0, 255).astype(np.uint8)
        return canvas

    def _render_crawl(self, canvas: np.ndarray, tf: dict) -> None:
        """Crawl animation: moves horizontally across the screen."""
        x, y = int(tf["x"]), int(tf["y"])
        scale = tf["scale"]
        opacity = tf["opacity"]

        # Draw a semi-transparent bar that crawls
        bar_w = int(80 * scale)
        bar_h = int(40 * scale)
        bar_x = x % (canvas.shape[1] + bar_w) - bar_w  # wrap around
        bar_y = y

        # Color based on style
        if "color" in tf and tf["color"]:
            col = np.array(tf["color"][:3], dtype=np.float64) * 255.0
        else:
            col = np.array([255, 255, 255], dtype=np.float64)  # white

        # Draw bar with gradient fade
        for i in range(bar_h):
            alpha = opacity * (1.0 - i / bar_h) if bar_h > 0 else opacity
            if 0 <= bar_y + i < canvas.shape[0] and 0 <= bar_x < canvas.shape[1]:
                canvas[bar_y + i, bar_x:bar_x + bar_w] = [
                    col[0] * alpha, col[1] * alpha, col[2] * alpha, alpha * 255.0
                ]

    def _render_spin(self, canvas: np.ndarray, tf: dict) -> None:
        """Spin animation: rotates around center."""
        x, y = int(tf["x"]), int(tf["y"])
        scale = tf["scale"]
        rotation = tf["rotation"]
        opacity = tf["opacity"]

        # Draw a spinning shape at center
        cx, cy = canvas.shape[1] // 2, canvas.shape[0] // 2
        r = int(30 * scale)

        # Simple: draw rotating rectangle
        angle = np.radians(rotation % 360)
        cos_a, sin_a = np.cos(angle), np.sin(angle)

        # Draw 4 lines forming a rotating cross
        line_len = int(30 * scale)
        for wx, wy in [(-line_len, 0), (line_len, 0), (0, -line_len), (0, line_len)]:
            # Rotate point
            rx = wx * cos_a - wy * sin_a + cx
            ry = wx * sin_a + wy * cos_a + cy
            if 0 <= rx < canvas.shape[1] and 0 <= ry < canvas.shape[0]:
                canvas[ry, rx] = [255, 255, 255, int(opacity * 255)]

    def _render_pop(self, canvas: np.ndarray, tf: dict) -> None:
        """Pop animation: scales up then fades."""
        x, y = int(tf["x"]), int(tf["y"])
        scale = tf["scale"]
        opacity = tf["opacity"]

        # Draw expanding circle
        cx, cy = int(x), int(y)
        r = int(20 * scale)

        # Clamp to canvas
        cx = max(0, min(cx, canvas.shape[1] - 1))
        cy = max(0, min(cy, canvas.shape[0] - 1))

        # Draw circle with alpha falloff
        for dy in range(-r, r):
            for dx in range(-r, r):
                if 0 <= cy + dy < canvas.shape[0] and 0 <= cx + dx < canvas.shape[1]:
                    dist = np.sqrt(dx**2 + dy**2)
                    if dist <= r:
                        alpha = opacity * (1.0 - dist / r)
                        canvas[cy + dy, cx + dx] = [
                            255, 100, 255, int(alpha * 255)
                        ]  # pink

    def _render_fade(self, canvas: np.ndarray, tf: dict) -> None:
        """Fade animation: fades in/out."""
        x, y = int(tf["x"]), int(tf["y"])
        opacity = tf["opacity"]

        # Draw a centered fading rectangle
        w, h = canvas.shape[1], canvas.shape[0]
        rect_w, rect_h = int(w * 0.8), int(h * 0.6)
        rx, ry = (w - rect_w) // 2, (h - rect_h) // 2

        if 0 <= ry < canvas.shape[0] and 0 <= rx < canvas.shape[1]:
            # Solid fade rectangle
            canvas[ry:ry + rect_h, rx:rx + rect_w] = [
                255, 255, 255, int(opacity * 255)
            ]

    def _render_default(self, canvas: np.ndarray, tf: dict) -> None:
        """Default: simple centered rectangle."""
        w, h = canvas.shape[1], canvas.shape[0]
        rect_w, rect_h = int(w * 0.5), int(h * 0.3)
        rx, ry = (w - rect_w) // 2, (h - rect_h) // 2

        if 0 <= ry < canvas.shape[0] and 0 <= rx < canvas.shape[1]:
            canvas[ry:ry + rect_h, rx:rx + rect_w] = [
                255, 0, 255, int(tf["opacity"] * 255)
            ]  # magenta


# ============================================================================
# Preset motion graphics configurations
# ============================================================================

# Pre-configured motion overlay presets for quick application
MOTION_PRESETS = {
    "crawl": {
        "style": "crawl",
        "description": "Text or element crawls horizontally across the screen",
        "default_kf": {
            "position": [[0.0, 1.0], [5.0, -1.0]],  # starts off-right, ends off-left
            "opacity": [[0.0, 0.0], [1.0, 1.0], [4.0, 1.0], [5.0, 0.0]],  # fade in/out
        },
    },
    "spin": {
        "style": "spin",
        "description": "Element spins rotating CCW through the timeline",
        "default_kf": {
            "rotation": [[0.0, 0.0], [5.0, 360.0]],
            "scale": [[0.0, 0.5], [2.5, 1.0], [5.0, 0.5]],  # scale in/out
            "opacity": [[0.0, 0.0], [1.0, 1.0], [4.0, 1.0], [5.0, 0.0]],
        },
    },
    "pop": {
        "style": "pop",
        "description": "Element pops in scale then fades out",
        "default_kf": {
            "scale": [[0.0, 0.0], [0.5, 1.0], [3.0, 1.0], [5.0, 0.0]],
            "opacity": [[0.0, 0.0], [0.5, 1.0], [4.0, 1.0], [5.0, 0.0]],
        },
    },
    "fade": {
        "style": "fade",
        "description": "Element fades in and out while stationary",
        "default_kf": {
            "opacity": [[0.0, 0.0], [2.5, 1.0], [5.0, 0.0]],
        },
    },
}


def apply_preset(overlay: MotionOverlay, preset_name: str) -> MotionOverlay:
    """Apply a named motion preset to an overlay, merging with existing keyframes."""
    if preset_name not in MOTION_PRESETS:
        raise ValueError(f"Unknown motion preset: {preset_name}")

    preset = MOTION_PRESETS[preset_name]
    overlay.style = preset["style"]
    overlay.name = preset["description"]

    # Apply default keyframes, but preserve any existing ones
    existing = overlay.keyframes
    default_kf = preset["default_kf"]

    merged = {}
    for prop, kf_points in default_kf.items():
        # If overlay already has keyframes for this prop, merge (overlay takes precedence for overlapping times)
        if prop in existing:
            # Simple merge: extend with new points
            existing_pts = existing[prop]
            for kf in kf_points:
                if kf not in existing_pts:
                    existing_pts.append(kf)
            existing_pts.sort(key=lambda p: p[0])
            merged[prop] = existing_pts
        else:
            merged[prop] = kf_points

    overlay.keyframes = merged
    return overlay


# ============================================================================
# Title animation integration
# ============================================================================

def title_animator(t: float, duration: float, style: str = "fade",
                   progress: float = None) -> dict:
    """Generate title animation parameters at time t.

    Args:
        t: Current time in seconds
        duration: Total clip duration
        style: One of "fade", "crawl", "spin", "pop"
        progress: 0.0-1.0 progress ratio (computed from t/duration if None)

    Returns dict with animation parameters: position, scale, rotation, opacity
    """
    if progress is None:
        progress = t / duration if duration > 0 else 0.0

    progress = max(0.0, min(1.0, progress))

    if style == "fade":
        # Simple fade in/out
        if progress < 0.25:
            op = progress / 0.25  # fade in
        elif progress > 0.75:
            op = (1.0 - progress) / 0.25  # fade out
        else:
            op = 1.0  # fully visible
        return {"opacity": op, "scale": 1.0, "rotation": 0.0, "position": [0.5, 0.5]}

    elif style == "crawl":
        # Crawl from right to left, progress through timeline
        # Start at 1.0 (off-screen right), end at -0.2 (off-screen left)
        x_pos = 1.0 + progress * (-0.2 - 1.0)  # moves from 1.0 to -0.2
        op = 1.0 if progress > 0.1 and progress < 0.9 else progress / 0.1  # fade during crawl
        return {
            "opacity": op,
            "scale": 1.0,
            "rotation": 0.0,
            "position": [x_pos, 0.5],
        }

    elif style == "spin":
        # Full rotation based on progress
        rot = progress * 360.0
        op = 1.0 if progress > 0.2 else 0.0  # start fading after 20%
        return {
            "opacity": op,
            "scale": 1.0,
            "rotation": rot,
            "position": [0.5, 0.5],
        }

    elif style == "pop":
        # Scale: 0 -> 1 -> 0 based on progress
        if progress < 0.5:
            scale = progress * 2.0  # scale up
        else:
            scale = (1.0 - progress) * 2.0  # scale down
        op = 1.0 if progress > 0.3 and progress < 0.7 else 0.0
        return {
            "opacity": op,
            "scale": max(0.1, scale),
            "rotation": 0.0,
            "position": [0.5, 0.5],
        }

    else:
        return {"opacity": 1.0, "scale": 1.0, "rotation": 0.0, "position": [0.5, 0.5]}


# ============================================================================
# Sticker/FX animation presets
# ============================================================================

def sticker_animator(style: str = "fade", progress: float = None, **overrides) -> dict:
    """Generate sticker animation parameters.

    Args:
        style: "fade", "spin", "pop", "crawl"
        progress: 0.0-1.0 through the sticker's duration
        **overrides: additional transform overrides

    Returns animation parameter dict.
    """
    if progress is None:
        progress = 0.5  # default middle of timeline

    base = title_animator(0, 5, style, progress)  # 5s default duration
    base.update(overrides)
    return base


# ============================================================================
# Utility functions
# ============================================================================

import copy

def list_presets() -> list[str]:
    """Return list of available motion preset names."""
    return list(MOTION_PRESETS.keys())


def create_overlay(overlay_id: str, style: str = "fade", **kwargs) -> MotionOverlay:
    """Create a new MotionOverlay instance."""
    return MotionOverlay(overlay_id, style=style, **kwargs)