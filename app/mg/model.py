"""EverCut Motion Graphics engine (After Effects-style composition model).

Compositions are plain JSON-serialisable dicts so they are easy to save,
undo and render.  Nothing in this module imports Tk.
"""
from __future__ import annotations

import copy
import json
import re
import time
from pathlib import Path

from ..config import CACHE_DIR

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
MG_DIR = CACHE_DIR / "motion"
MG_DIR.mkdir(parents=True, exist_ok=True)
LAST_COMP = MG_DIR / "last_comp.json"

EASES = ["ease", "linear", "ease_in", "ease_out", "ease_in_out", "hold"]
EASE_LABELS = {
    "ease": "Smooth",
    "linear": "Linear",
    "ease_in": "Ease In",
    "ease_out": "Ease Out",
    "ease_in_out": "Ease In-Out",
    "hold": "Hold",
}
ANIMATABLE = ["x", "y", "scale_x", "scale_y", "rotation", "opacity"]
ANIM_LABELS = {
    "x": "Position X", "y": "Position Y", "scale_x": "Scale X", "scale_y": "Scale Y",
    "rotation": "Rotation", "opacity": "Opacity",
}
ANIM_RANGES = {
    "x": (-2000.0, 4000.0, 1.0, "%.0f px"),
    "y": (-2000.0, 4000.0, 1.0, "%.0f px"),
    "scale_x": (1.0, 500.0, 1.0, "%.0f%%"),
    "scale_y": (1.0, 500.0, 1.0, "%.0f%%"),
    "rotation": (-720.0, 720.0, 1.0, "%.1f°"),
    "opacity": (0.0, 100.0, 1.0, "%.0f%%"),
}
LAYER_TYPES = ["text", "rect", "ellipse", "solid", "triangle", "star", "line", "image"]
TYPE_LABELS = {
    "text": "Text", "rect": "Rectangle", "ellipse": "Ellipse", "solid": "Solid",
    "triangle": "Triangle", "star": "Star", "line": "Line", "image": "Image",
}

PALETTE = ["#17c3b2", "#7c4dff", "#ff4d8d", "#ffd166", "#4da3ff", "#ff7a59", "#5fe9db", "#b388ff"]

DEFAULT_FONT = "Segoe UI"
FONT_CHOICES = ["Segoe UI", "Segoe UI Semibold", "Arial", "Arial Black", "Impact",
                "Bahnschrift", "Georgia", "Verdana", "Trebuchet MS", "Franklin Gothic",
                "Rockwell", "Consolas", "Tahoma"]


def new_layer_id() -> str:
    return "ly_" + format(int(time.time() * 1000) % 0xFFFFFFF, "07x") + format(
        int((time.perf_counter() * 1e6)) % 0xFFFF, "04x")


# ---------------------------------------------------------------------------
# Easing + keyframe evaluation
# ---------------------------------------------------------------------------
def ease_factor(u: float, ease: str = "ease") -> float:
    u = max(0.0, min(1.0, float(u)))
    if ease == "linear":
        return u
    if ease == "ease_in":
        return u ** 2.2
    if ease == "ease_out":
        return 1.0 - (1.0 - u) ** 2.2
    if ease == "ease_in_out":
        return u * u * (3.0 - 2.0 * u)
    if ease == "hold":
        return 0.0 if u < 0.999999 else 1.0
    # smootherstep — pleasant default
    return u * u * u * (u * (u * 6.0 - 15.0) + 10.0)


def kf_list(layer: dict, prop: str) -> list:
    kfs = (layer.get("keyframes") or {}).get(prop)
    return kfs if kfs else []


def prop_value(layer: dict, prop: str, t: float) -> float:
    """Value of an animatable property at composition time ``t``."""
    base = float(layer.get(prop, 0.0) or 0.0)
    kfs = kf_list(layer, prop)
    if not kfs:
        return base
    if t <= float(kfs[0][0]):
        return float(kfs[0][1])
    if t >= float(kfs[-1][0]):
        return float(kfs[-1][1])
    for i in range(len(kfs) - 1):
        t0, v0 = float(kfs[i][0]), float(kfs[i][1])
        t1, v1 = float(kfs[i + 1][0]), float(kfs[i + 1][1])
        if t0 <= t <= t1:
            if t1 - t0 < 1e-9:
                return v1
            ease = kfs[i][2] if len(kfs[i]) > 2 else "ease"
            f = ease_factor((t - t0) / (t1 - t0), ease)
            return v0 + (v1 - v0) * f
    return base


def kf_near_index(layer: dict, prop: str, t: float, tol: float = 0.025) -> int | None:
    for i, k in enumerate(kf_list(layer, prop)):
        if abs(float(k[0]) - float(t)) <= tol:
            return i
    return None


def has_kf_at(layer: dict, prop: str, t: float) -> bool:
    return kf_near_index(layer, prop, t) is not None


def kf_toggle(layer: dict, prop: str, t: float, ease: str | None = None) -> str:
    """Add a keyframe at ``t`` (capturing the evaluated value) or remove it."""
    kfs = layer.setdefault("keyframes", {}).setdefault(prop, [])
    idx = kf_near_index(layer, prop, t)
    if idx is not None:
        kfs.pop(idx)
        if not kfs:
            layer["keyframes"].pop(prop, None)
        return "removed"
    val = prop_value(layer, prop, t) if kfs else float(layer.get(prop, 0.0) or 0.0)
    kfs.append([round(float(t), 3), round(float(val), 3), ease or "ease"])
    kfs.sort(key=lambda k: float(k[0]))
    return "added"


def kf_set_at(layer: dict, prop: str, t: float, value: float, ease: str | None = None) -> list:
    kfs = layer.setdefault("keyframes", {}).setdefault(prop, [])
    idx = kf_near_index(layer, prop, t)
    if idx is not None:
        kfs[idx][1] = round(float(value), 3)
        if ease:
            kfs[idx][2] = ease
        return kfs[idx]
    item = [round(float(t), 3), round(float(value), 3), ease or "ease"]
    kfs.append(item)
    kfs.sort(key=lambda k: float(k[0]))
    return item


def kf_move(layer: dict, prop: str, index: int, new_t: float, lo: float = 0.0, hi: float | None = None) -> int:
    kfs = kf_list(layer, prop)
    if not (0 <= index < len(kfs)):
        return index
    new_t = max(lo, float(new_t))
    if hi is not None:
        new_t = min(hi, new_t)
    kfs[index][0] = round(new_t, 3)
    kfs.sort(key=lambda k: float(k[0]))
    for i, k in enumerate(kfs):
        if abs(float(k[0]) - round(new_t, 3)) < 1e-6:
            return i
    return index


def kf_delete(layer: dict, prop: str, index: int):
    kfs = layer.setdefault("keyframes", {}).setdefault(prop, [])
    if 0 <= index < len(kfs):
        kfs.pop(index)
    if not kfs:
        layer["keyframes"].pop(prop, None)


def set_prop(layer: dict, prop: str, value: float, t: float | None = None):
    """Set a property.  If the property is animated and ``t`` is given, write a
    keyframe at ``t`` instead of changing the static base value."""
    value = float(value)
    if t is not None and kf_list(layer, prop):
        kf_set_at(layer, prop, t, value)
        return
    lo, hi, _step, _fmt = ANIM_RANGES.get(prop, (-1e9, 1e9, 1.0, "%.1f"))
    if prop in ("x", "y"):
        value = max(lo, min(hi, value))
    elif prop == "opacity":
        value = max(0.0, min(100.0, value))
    elif prop in ("scale_x", "scale_y"):
        value = max(1.0, min(500.0, value))
    layer[prop] = round(value, 3)


def clear_animation(layer: dict):
    layer["keyframes"] = {}


def animated_props(layer: dict) -> list[str]:
    return [p for p in ANIMATABLE if kf_list(layer, p)]


# ---------------------------------------------------------------------------
# Composition helpers
# ---------------------------------------------------------------------------
def new_comp(name: str = "Untitled Composition", width: int = 1280, height: int = 720,
             fps: int = 30, duration: float = 6.0, bg: str = "#0c0f14") -> dict:
    return {
        "version": 1, "name": str(name), "width": int(width), "height": int(height),
        "fps": int(fps), "duration": float(duration), "bg": bg, "layers": [],
    }


def comp_duration(comp: dict) -> float:
    d = float(comp.get("duration", 6.0) or 6.0)
    for ly in comp.get("layers", []):
        d = max(d, float(ly.get("end", 0.0)))
    return max(0.5, d)


def is_layer_active(layer: dict, t: float) -> bool:
    """True when the layer is visible and ``t`` lies inside its in/out range."""
    return bool(layer.get("visible", True)) and float(layer.get("start", 0.0)) - 1e-6 <= t <= float(layer.get("end", 1e9)) + 1e-6


def layer_times(layer: dict, comp: dict) -> tuple[float, float]:
    s = max(0.0, float(layer.get("start", 0.0)))
    e = min(float(comp.get("duration", 6.0)), float(layer.get("end", comp.get("duration", 6.0))))
    e = max(s + 0.1, e)
    return s, e


# ---------------------------------------------------------------------------
# Layer factory
# ---------------------------------------------------------------------------
def layer_new(ltype: str, comp: dict, name: str | None = None, **kw) -> dict:
    W, H = float(comp["width"]), float(comp["height"])
    s = min(W, H) / 720.0
    n = len(comp.get("layers", []))
    base = {
        "id": new_layer_id(), "type": ltype, "name": name or TYPE_LABELS.get(ltype, "Layer"),
        "visible": True, "locked": False,
        "start": 0.0, "end": round(float(comp.get("duration", 6.0)), 3),
        "x": round(W / 2.0, 2), "y": round(H / 2.0, 2),
        "scale_x": 100.0, "scale_y": 100.0, "rotation": 0.0, "opacity": 100.0,
        "fill": PALETTE[n % len(PALETTE)], "fill2": "#7c4dff", "gradient": False, "gradient_angle": 0.0,
        "stroke": "#000000", "stroke_width": 0.0,
        "shadow": False, "shadow_color": "#000000", "shadow_blur": 12.0 * s,
        "shadow_dx": 6.0 * s, "shadow_dy": 8.0 * s, "shadow_opacity": 55.0,
        "glow": False, "glow_color": "#17c3b2", "glow_blur": 16.0 * s, "glow_opacity": 85.0,
        "keyframes": {},
    }
    if ltype == "text":
        base.update({"text": "MOTION TITLE", "font": DEFAULT_FONT, "font_size": round(96.0 * s, 1),
                     "bold": True, "italic": False, "line_spacing": 1.08, "fill": "#ffffff"})
    elif ltype in ("rect", "solid"):
        base.update({"width": round(360.0 * s, 1), "height": round(200.0 * s, 1), "radius": round(24.0 * s, 1)})
    elif ltype == "ellipse":
        base.update({"width": round(220.0 * s, 1), "height": round(220.0 * s, 1), "radius": 0.0})
    elif ltype == "triangle":
        base.update({"width": round(220.0 * s, 1), "height": round(190.0 * s, 1), "radius": 0.0})
    elif ltype == "star":
        base.update({"width": round(220.0 * s, 1), "height": round(220.0 * s, 1), "points": 5,
                     "inner": 0.42, "radius": 0.0})
    elif ltype == "line":
        base.update({"width": round(320.0 * s, 1), "height": max(4.0, round(10.0 * s, 1)), "radius": 0.0})
    elif ltype == "image":
        base.update({"width": 420.0, "height": 0.0, "path": "", "radius": 0.0, "fill": "#000000"})
    base.update(kw)
    return base


def add_layer(comp: dict, ltype: str, name: str | None = None, **kw) -> dict:
    layer = layer_new(ltype, comp, name=name, **kw)
    comp.setdefault("layers", []).append(layer)
    return layer


def add_solid(comp: dict, fill: str = "#10141c", fill2: str | None = None, name: str = "Background",
              **kw) -> dict:
    W, H = float(comp["width"]), float(comp["height"])
    layer = add_layer(comp, "rect", name=name, x=W / 2, y=H / 2, width=W, height=H, radius=0,
                      fill=fill, fill2=fill2 or fill, gradient=bool(fill2 and fill2 != fill), **kw)
    return layer


def duplicate_layer(comp: dict, layer: dict) -> dict:
    new = copy.deepcopy(layer)
    new["id"] = new_layer_id()
    new["name"] = layer.get("name", "Layer") + " copy"
    idx = comp["layers"].index(layer)
    comp["layers"].insert(idx + 1, new)
    return new


def remove_layer(comp: dict, layer: dict) -> bool:
    try:
        comp["layers"].remove(layer)
        return True
    except ValueError:
        return False


# ---------------------------------------------------------------------------
# Animation presets (one-click keyframes on a layer)
# ---------------------------------------------------------------------------
ANIM_PRESETS = [
    ("fade_in", "Fade In"), ("fade_out", "Fade Out"), ("slide_left", "Slide In Left"),
    ("slide_right", "Slide In Right"), ("slide_up", "Slide In Up"), ("slide_down", "Drop In"),
    ("pop_in", "Pop In"), ("spin_in", "Spin In"), ("pulse", "Pulse"), ("float", "Float"),
    ("bounce", "Bounce"), ("grow", "Grow In"),
]


def apply_animation_preset(layer: dict, preset: str, comp: dict):
    """Replace the layer's keyframes with a ready-made animation."""
    s, e = layer_times(layer, comp)
    span = max(0.2, e - s)
    x0, y0 = float(layer.get("x", 0.0)), float(layer.get("y", 0.0))
    sx0, sy0 = float(layer.get("scale_x", 100.0)), float(layer.get("scale_y", 100.0))
    rot0 = float(layer.get("rotation", 0.0))
    kf = layer.setdefault("keyframes", {})
    if preset == "clear":
        layer["keyframes"] = {}
        return

    def setk(prop, items):
        kf[prop] = [[round(s + dt, 3), round(val, 3), ease] for dt, val, ease in items]

    if preset == "fade_in":
        d = min(0.6, span * 0.45)
        setk("opacity", [(0, 0.0, "ease_out"), (d, 100.0, "ease")])
    elif preset == "fade_out":
        d = min(0.6, span * 0.45)
        setk("opacity", [(span - d, 100.0, "ease_in"), (span, 0.0, "ease")])
    elif preset == "slide_left":
        d = min(0.65, span * 0.5)
        off = min(240.0, comp["width"] * 0.25)
        setk("x", [(0, x0 - off, "ease_out"), (d, x0, "ease")])
        setk("opacity", [(0, 0.0, "ease_out"), (min(0.3, d), 100.0, "ease")])
    elif preset == "slide_right":
        d = min(0.65, span * 0.5)
        off = min(240.0, comp["width"] * 0.25)
        setk("x", [(0, x0 + off, "ease_out"), (d, x0, "ease")])
        setk("opacity", [(0, 0.0, "ease_out"), (min(0.3, d), 100.0, "ease")])
    elif preset == "slide_up":
        d = min(0.65, span * 0.5)
        off = min(180.0, comp["height"] * 0.3)
        setk("y", [(0, y0 + off, "ease_out"), (d, y0, "ease")])
        setk("opacity", [(0, 0.0, "ease_out"), (min(0.3, d), 100.0, "ease")])
    elif preset == "slide_down":
        d = min(0.65, span * 0.5)
        off = min(180.0, comp["height"] * 0.3)
        setk("y", [(0, y0 - off, "ease_out"), (d, y0, "ease")])
        setk("opacity", [(0, 0.0, "ease_out"), (min(0.3, d), 100.0, "ease")])
    elif preset == "pop_in":
        d = min(0.6, span * 0.5)
        setk("scale_x", [(0, sx0 * 0.35, "ease_out"), (d * 0.65, sx0 * 1.10, "ease_in_out"),
                         (d * 0.85, sx0 * 0.96, "ease_in_out"), (d, sx0, "ease")])
        setk("scale_y", [(0, sy0 * 0.35, "ease_out"), (d * 0.65, sy0 * 1.10, "ease_in_out"),
                         (d * 0.85, sy0 * 0.96, "ease_in_out"), (d, sy0, "ease")])
        setk("opacity", [(0, 0.0, "ease_out"), (min(0.22, d * 0.5), 100.0, "ease")])
    elif preset == "spin_in":
        d = min(0.8, span * 0.6)
        setk("rotation", [(0, rot0 - 180.0, "ease_out"), (d, rot0, "ease")])
        setk("scale_x", [(0, sx0 * 0.5, "ease_out"), (d, sx0, "ease")])
        setk("scale_y", [(0, sy0 * 0.5, "ease_out"), (d, sy0, "ease")])
        setk("opacity", [(0, 0.0, "ease_out"), (min(0.3, d * 0.5), 100.0, "ease")])
    elif preset == "pulse":
        items = []
        t = 0.0
        while t <= span + 1e-6:
            items.append((t, sx0 * (1.08 if int(round(t / 0.5)) % 2 else 1.0), "ease_in_out"))
            t += 0.5
        if items[-1][0] < span:
            items.append((span, sx0, "ease"))
        setk("scale_x", items)
        setk("scale_y", [(dt, sy0 * (v / max(1e-6, sx0)), ez) for dt, v, ez in items])
    elif preset == "float":
        items_x, items_y = [(0.0, x0, "ease_in_out")], [(0.0, y0, "ease_in_out")]
        n = max(2, int(span / 1.0) + 1)
        for i in range(1, n + 1):
            t = span * i / n
            sgn = 1 if i % 2 else -1
            items_y.append((t, y0 + sgn * 14.0, "ease_in_out"))
            items_x.append((t, x0 + sgn * 6.0, "ease_in_out"))
        setk("x", items_x)
        setk("y", items_y)
    elif preset == "bounce":
        d = min(1.0, span * 0.6)
        off = min(220.0, comp["height"] * 0.35)
        setk("y", [(0, y0 - off, "ease_in"), (d * 0.42, y0, "ease_out"),
                   (d * 0.62, y0 - off * 0.38, "ease_in"), (d * 0.8, y0, "ease_out"),
                   (d * 0.9, y0 - off * 0.13, "ease_in"), (d, y0, "ease")])
        setk("opacity", [(0, 0.0, "ease_out"), (min(0.18, d * 0.25), 100.0, "ease")])
    elif preset == "grow":
        d = min(0.7, span * 0.55)
        setk("scale_x", [(0, sx0 * 0.02, "ease_out"), (d, sx0, "ease")])
        setk("scale_y", [(0, sy0 * 0.02, "ease_out"), (d, sy0, "ease")])
        setk("opacity", [(0, 0.0, "ease_out"), (min(0.2, d * 0.4), 100.0, "ease")])


def apply_ease_to_layer(layer: dict, ease: str):
    for prop, kfs in (layer.get("keyframes") or {}).items():
        for k in kfs:
            if len(k) < 3:
                k.append(ease)
            else:
                k[2] = ease


# ---------------------------------------------------------------------------
# Built-in motion-graphics templates
# ---------------------------------------------------------------------------
TEMPLATES = [
    ("kinetic_title", "Kinetic Title", "Bold animated headline with accent bar and subtitle.", "ttl"),
    ("lower_third", "Lower Third", "Name + role bar that slides in at the bottom of frame.", "l3"),
    ("logo_reveal", "Logo Reveal", "EverCut logo scales & spins in with orbiting accents.", "logo"),
    ("neon_glow", "Neon Glow Title", "Glowing cyber title with animated light bars.", "neon"),
    ("stat_card", "Stat Card", "Animated number callout card with label and accent strip.", "stat"),
    ("bar_chart", "Bar Chart", "Animated bar chart with title — great for data stories.", "chart"),
    ("bouncing_shapes", "Bouncing Shapes", "Playful bouncing circles, star and title.", "fun"),
    ("minimal_opener", "Minimal Opener", "Clean centered title with soft fades and underline.", "min"),
]

TEMPLATE_DESCS = {k: (label, desc, glyph) for k, label, desc, glyph in TEMPLATES}


def _strip_kw(text: str) -> str:
    text = str(text or "").strip()
    text = re.sub(r"^(make|create|generate|build|design|animate|do)\s+(me\s+)?(a|an|the)?\s*", "", text, flags=re.I)
    return text.strip() or "MOTION"


def _extract_text(prompt: str, default: str) -> str:
    p = str(prompt or "")
    m = re.search(r'["“”\']([^"“”\']{1,48})["“”\']', p)
    if m:
        return m.group(1).strip().upper() if m.group(1).isupper() or len(m.group(1)) <= 14 else m.group(1).strip()
    m = re.search(r"\b(?:saying|titled|titled\s+as|called|with\s+text|text)\s*[:\-]?\s*([A-Za-z0-9 ,.!?&'\-]{2,48})", p, re.I)
    if m:
        val = m.group(1).strip(" .")
        if val:
            return val
    return default


def _prompt_palette(prompt: str) -> dict:
    p = str(prompt or "").lower()
    if any(k in p for k in ("neon", "cyber", "tech", "gaming", "game", "futuristic", "sci-fi", "matrix")):
        return {"accent": "#17c3b2", "accent2": "#8b5cff", "bg": "#060a13", "bg2": "#101a35",
                "text": "#f4faff", "glow": True, "font": "Bahnschrift", "bold": True}
    if any(k in p for k in ("warm", "sunset", "autumn", "food", "cozy", "orange")):
        return {"accent": "#ff8a4c", "accent2": "#ffd166", "bg": "#190d0a", "bg2": "#3a1a12",
                "text": "#fff7ec", "glow": False, "font": "Segoe UI", "bold": True}
    if any(k in p for k in ("luxury", "gold", "elegant", "premium", "wedding")):
        return {"accent": "#d9b45b", "accent2": "#fff1c4", "bg": "#0b0b0d", "bg2": "#1c1810",
                "text": "#f9f2df", "glow": False, "font": "Georgia", "bold": True}
    if any(k in p for k in ("minimal", "clean", "corporate", "business", "professional", "blue")):
        return {"accent": "#4da3ff", "accent2": "#9bd0ff", "bg": "#0a101c", "bg2": "#14233d",
                "text": "#f5f9ff", "glow": False, "font": "Segoe UI", "bold": True}
    if any(k in p for k in ("fun", "playful", "colorful", "party", "kids", "candy", "pop")):
        return {"accent": "#ff4d8d", "accent2": "#ffd166", "bg": "#160c22", "bg2": "#3a1554",
                "text": "#ffffff", "glow": False, "font": "Trebuchet MS", "bold": True}
    if any(k in p for k in ("nature", "green", "eco", "emerald", "fresh")):
        return {"accent": "#2fe28b", "accent2": "#8ff0c0", "bg": "#06140f", "bg2": "#0e3024",
                "text": "#f2fff8", "glow": False, "font": "Segoe UI", "bold": True}
    return {"accent": "#17c3b2", "accent2": "#8b5cff", "bg": "#0b0e14", "bg2": "#1b1638",
            "text": "#ffffff", "glow": False, "font": "Segoe UI", "bold": True}


def _pal_apply(layer: dict, **kw):
    for k, v in kw.items():
        layer[k] = v


def _tpl_common_bg(comp: dict, pal: dict, duration: float | None = None) -> dict:
    W, H = float(comp["width"]), float(comp["height"])
    s = min(W, H) / 720.0
    bg = add_solid(comp, pal["bg"], pal["bg2"], name="Background", locked=True)
    bg["gradient"] = True
    bg["gradient_angle"] = 135.0
    bg["end"] = float(comp["duration"])
    # soft floating accent circle
    c1 = add_layer(comp, "ellipse", "Glow Orb", x=W * 0.18, y=H * 0.22, width=260 * s, height=260 * s,
                   fill=pal["accent"], opacity=14.0, scale_x=100.0, scale_y=100.0)
    c1["fill2"] = pal["accent"]
    c1["end"] = float(comp["duration"])
    c2 = add_layer(comp, "ellipse", "Glow Orb 2", x=W * 0.84, y=H * 0.8, width=320 * s, height=320 * s,
                   fill=pal["accent2"], opacity=12.0)
    c2["end"] = float(comp["duration"])
    for orb, dx, ph in ((c1, 40 * s, 0.0), (c2, -50 * s, 0.6)):
        orb["keyframes"] = {"x": [[0.0, orb["x"], "ease_in_out"], [round(comp["duration"] / 2, 3), orb["x"] + dx, "ease_in_out"],
                                  [round(comp["duration"], 3), orb["x"], "ease_in_out"]]}
    return bg


def _tpl_kinetic_title(comp: dict, text: str, pal: dict):
    W, H = float(comp["width"]), float(comp["height"])
    s = min(W, H) / 720.0
    D = float(comp["duration"])
    _tpl_common_bg(comp, pal)
    bar = add_layer(comp, "rect", "Accent Bar", x=W * 0.14, y=H * 0.5, width=10 * s, height=H * 0.34,
                    radius=5 * s, fill=pal["accent"], anchor_y=0.5)
    bar["scale_y"] = 100.0
    bar["keyframes"] = {"scale_y": [[0.0, 4.0, "ease_out"], [0.7, 100.0, "ease"]]}
    title = add_layer(comp, "text", "Headline", x=W * 0.54, y=H * 0.46, text=text, font=pal["font"],
                      font_size=104 * s, bold=pal["bold"], fill=pal["text"], glow=bool(pal["glow"]),
                      glow_color=pal["accent"], glow_blur=18 * s, glow_opacity=70.0)
    title["keyframes"] = {
        "x": [[0.1, W * 0.62, "ease_out"], [0.85, W * 0.54, "ease"]],
        "opacity": [[0.1, 0.0, "ease_out"], [0.55, 100.0, "ease"]],
        "scale_x": [[0.1, 92.0, "ease_out"], [0.85, 100.0, "ease"]],
        "scale_y": [[0.1, 92.0, "ease_out"], [0.85, 100.0, "ease"]],
    }
    sub = add_layer(comp, "text", "Subtitle", x=W * 0.5, y=H * 0.66, text="EVERCUT STUDIO  ·  MOTION GRAPHICS",
                    font="Segoe UI", font_size=24 * s, bold=False, fill=pal["accent2"])
    sub["keyframes"] = {"opacity": [[0.75, 0.0, "ease_out"], [1.35, 100.0, "ease"]],
                        "y": [[0.75, H * 0.69, "ease_out"], [1.35, H * 0.66, "ease"]]}
    line = add_layer(comp, "rect", "Underline", x=W * 0.5, y=H * 0.6, width=W * 0.34, height=4 * s,
                     radius=2 * s, fill=pal["accent"], opacity=80.0, anchor_x=0.5)
    line["keyframes"] = {"scale_x": [[0.35, 2.0, "ease_out"], [1.1, 100.0, "ease"]],
                         "opacity": [[0.35, 0.0, "ease_out"], [0.6, 80.0, "ease"]]}
    for ly in (line, title, sub, bar):
        ly["end"] = D


def _tpl_lower_third(comp: dict, text: str, pal: dict):
    W, H = float(comp["width"]), float(comp["height"])
    s = min(W, H) / 720.0
    D = float(comp["duration"])
    _tpl_common_bg(comp, pal)
    # dim the background slightly so the lower third reads well
    name = text if text and text != "MOTION" else "JORDAN REEVES"
    base_y = H * 0.8
    panel = add_layer(comp, "rect", "Lower Third Panel", x=W * 0.34, y=base_y + 8 * s,
                      width=W * 0.56, height=104 * s, radius=12 * s, fill="#0b0d12", opacity=88.0,
                      anchor_x=0.0, shadow=True, shadow_blur=18 * s, shadow_opacity=60.0)
    panel["keyframes"] = {"x": [[0.2, W * 0.34 - 520 * s, "ease_out"], [0.9, W * 0.34, "ease"]]}
    strip = add_layer(comp, "rect", "Accent Strip", x=W * 0.34, y=base_y + 8 * s, width=8 * s,
                      height=104 * s, radius=4 * s, fill=pal["accent"], anchor_x=0.0)
    strip["keyframes"] = {"x": [[0.3, W * 0.34 - 520 * s, "ease_out"], [1.0, W * 0.34, "ease"]]}
    nm = add_layer(comp, "text", "Name", x=W * 0.34 + 30 * s, y=base_y - 10 * s, text=name.title() if name.isupper() else name,
                   font=pal["font"], font_size=40 * s, bold=True, fill=pal["text"], anchor_x=0.0)
    nm["x"] = W * 0.34 + 30 * s
    nm["keyframes"] = {"x": [[0.5, W * 0.34 + 30 * s - 420 * s, "ease_out"], [1.1, W * 0.34 + 30 * s, "ease"]],
                       "opacity": [[0.5, 0.0, "ease_out"], [0.85, 100.0, "ease"]]}
    role = add_layer(comp, "text", "Role", x=W * 0.34 + 30 * s, y=base_y + 28 * s, text="CREATIVE DIRECTOR  ·  EVERCUT STUDIO",
                     font="Segoe UI", font_size=19 * s, bold=False, fill=pal["accent"])
    role["keyframes"] = {"x": [[0.65, W * 0.34 + 30 * s - 420 * s, "ease_out"], [1.25, W * 0.34 + 30 * s, "ease"]],
                         "opacity": [[0.65, 0.0, "ease_out"], [1.0, 100.0, "ease"]]}
    dot = add_layer(comp, "ellipse", "Accent Dot", x=W * 0.34 - 0, y=base_y - 30 * s, width=26 * s, height=26 * s,
                    fill=pal["accent2"])
    dot["keyframes"] = {"scale_x": [[1.25, 20.0, "ease_out"], [1.6, 100.0, "ease"]],
                        "scale_y": [[1.25, 20.0, "ease_out"], [1.6, 100.0, "ease"]],
                        "opacity": [[1.25, 0.0, "ease_out"], [1.45, 100.0, "ease"]]}
    for ly in (panel, strip, nm, role, dot):
        ly["end"] = D


def _tpl_logo_reveal(comp: dict, text: str, pal: dict):
    W, H = float(comp["width"]), float(comp["height"])
    s = min(W, H) / 720.0
    D = float(comp["duration"])
    _tpl_common_bg(comp, pal)
    logo_path = Path(__file__).resolve().parent.parent.parent / "assets" / "branding" / "logo_512.png"
    ring = add_layer(comp, "ellipse", "Orbit Ring", x=W / 2, y=H * 0.46, width=430 * s, height=430 * s,
                     fill=pal["bg"], stroke=pal["accent"], stroke_width=3.0 * s, opacity=85.0)
    ring["fill"] = pal["bg2"]
    ring["keyframes"] = {"rotation": [[0.0, 0.0, "ease_out"], [D, 120.0, "linear"]],
                         "scale_x": [[0.0, 30.0, "ease_out"], [0.8, 100.0, "ease"]],
                         "scale_y": [[0.0, 30.0, "ease_out"], [0.8, 100.0, "ease"]],
                         "opacity": [[0.0, 0.0, "ease_out"], [0.5, 85.0, "ease"]]}
    logo = add_layer(comp, "image", "EverCut Logo", x=W / 2, y=H * 0.46, path=str(logo_path) if logo_path.is_file() else "",
                     width=400 * s, height=240 * s, shadow=True, shadow_blur=24 * s, shadow_opacity=70.0)
    logo["keyframes"] = {"scale_x": [[0.15, 25.0, "ease_out"], [0.8, 112.0, "ease_in_out"], [1.05, 100.0, "ease"]],
                         "scale_y": [[0.15, 25.0, "ease_out"], [0.8, 112.0, "ease_in_out"], [1.05, 100.0, "ease"]],
                         "rotation": [[0.15, -22.0, "ease_out"], [0.95, 0.0, "ease"]],
                         "opacity": [[0.15, 0.0, "ease_out"], [0.55, 100.0, "ease"]]}
    title = add_layer(comp, "text", "Brand Name", x=W / 2, y=H * 0.78, text=text if text and text != "MOTION" else "EVERCUT STUDIO",
                      font=pal["font"], font_size=42 * s, bold=True, fill=pal["text"])
    title["keyframes"] = {"opacity": [[0.9, 0.0, "ease_out"], [1.4, 100.0, "ease"]],
                          "y": [[0.9, H * 0.81, "ease_out"], [1.4, H * 0.78, "ease"]]}
    tag = add_layer(comp, "text", "Tagline", x=W / 2, y=H * 0.86, text="EDIT  ·  CREATE  ·  MOVE", font="Segoe UI",
                    font_size=18 * s, bold=False, fill=pal["accent"])
    tag["keyframes"] = {"opacity": [[1.2, 0.0, "ease_out"], [1.7, 100.0, "ease"]]}
    for ly in (ring, logo, title, tag):
        ly["end"] = D


def _tpl_neon_glow(comp: dict, text: str, pal: dict):
    W, H = float(comp["width"]), float(comp["height"])
    s = min(W, H) / 720.0
    D = float(comp["duration"])
    pal = dict(pal)
    pal.update({"bg": "#05070f", "bg2": "#0b1730", "accent": "#17c3b2", "accent2": "#a06bff", "glow": True, "font": "Bahnschrift"})
    _tpl_common_bg(comp, pal)
    # horizon grid lines
    for i, yf in enumerate((0.72, 0.78, 0.85, 0.93)):
        ln = add_layer(comp, "line", f"Grid Line {i + 1}", x=W / 2, y=H * yf, width=W * 0.94, height=2 * s,
                       fill=pal["accent"], opacity=22.0 + i * 6)
        ln["keyframes"] = {"opacity": [[0.0, 0.0, "ease_out"], [0.8 + i * 0.1, 22.0 + i * 6, "ease"]],
                           "scale_x": [[0.0, 5.0, "ease_out"], [1.1 + i * 0.1, 100.0, "ease"]]}
        ln["end"] = D
    t1 = add_layer(comp, "text", "Neon Title", x=W / 2, y=H * 0.43, text=text if text and text != "MOTION" else "MOTION",
                   font="Bahnschrift", font_size=130 * s, bold=True, fill="#eafffb", glow=True,
                   glow_color=pal["accent"], glow_blur=28 * s, glow_opacity=100.0)
    t1["keyframes"] = {"opacity": [[0.25, 0.0, "ease_out"], [0.75, 100.0, "ease"]],
                       "scale_x": [[0.25, 80.0, "ease_out"], [1.0, 100.0, "ease"]],
                       "scale_y": [[0.25, 80.0, "ease_out"], [1.0, 100.0, "ease"]]}
    t2 = add_layer(comp, "text", "Neon Sub", x=W / 2, y=H * 0.585, text="MOTION  ·  GRAPHICS  ·  STUDIO",
                   font="Segoe UI", font_size=28 * s, bold=True, fill="#d9d0ff", glow=True,
                   glow_color=pal["accent2"], glow_blur=16 * s, glow_opacity=90.0)
    t2["keyframes"] = {"opacity": [[0.75, 0.0, "ease_out"], [1.3, 100.0, "ease"]],
                       "y": [[0.75, H * 0.62, "ease_out"], [1.3, H * 0.585, "ease"]]}
    bar = add_layer(comp, "rect", "Neon Bar", x=W / 2, y=H * 0.675, width=300 * s, height=6 * s,
                    radius=3 * s, fill=pal["accent"], glow=True, glow_color=pal["accent"], glow_blur=14 * s)
    bar["keyframes"] = {"scale_x": [[0.55, 2.0, "ease_out"], [1.2, 100.0, "ease"]],
                        "opacity": [[0.55, 0.0, "ease_out"], [0.8, 100.0, "ease"]]}
    for ly in (bar, t1, t2):
        ly["end"] = D


def _tpl_stat_card(comp: dict, text: str, pal: dict):
    W, H = float(comp["width"]), float(comp["height"])
    s = min(W, H) / 720.0
    D = float(comp["duration"])
    _tpl_common_bg(comp, pal)
    card = add_layer(comp, "rect", "Card", x=W / 2, y=H / 2, width=W * 0.52, height=H * 0.56, radius=28 * s,
                     fill="#10141d", opacity=96.0, stroke=pal["accent"], stroke_width=2.0 * s, shadow=True,
                     shadow_blur=30 * s, shadow_opacity=70.0)
    card["scale_x"] = 86.0
    card["scale_y"] = 86.0
    card["keyframes"] = {"scale_x": [[0.0, 70.0, "ease_out"], [0.7, 100.0, "ease"]],
                         "scale_y": [[0.0, 70.0, "ease_out"], [0.7, 100.0, "ease"]],
                         "opacity": [[0.0, 0.0, "ease_out"], [0.45, 96.0, "ease"]]}
    strip = add_layer(comp, "rect", "Top Strip", x=W / 2, y=H / 2 - H * 0.28 + 4 * s, width=W * 0.52 * 0.9, height=6 * s,
                      radius=3 * s, fill=pal["accent"], anchor_y=0.0)
    strip["fill2"] = pal["accent2"]
    strip["gradient"] = True
    strip["keyframes"] = {"scale_x": [[0.3, 4.0, "ease_out"], [0.95, 100.0, "ease"]],
                          "opacity": [[0.3, 0.0, "ease_out"], [0.55, 100.0, "ease"]]}
    big = add_layer(comp, "text", "Number", x=W / 2, y=H * 0.42, text=text if text and text != "MOTION" else "250%",
                    font="Bahnschrift", font_size=150 * s, bold=True, fill=pal["accent"],
                    glow=bool(pal["glow"]), glow_color=pal["accent"], glow_blur=20 * s, glow_opacity=70.0)
    big["keyframes"] = {"scale_x": [[0.25, 40.0, "ease_out"], [0.8, 106.0, "ease_in_out"], [1.0, 100.0, "ease"]],
                        "scale_y": [[0.25, 40.0, "ease_out"], [0.8, 106.0, "ease_in_out"], [1.0, 100.0, "ease"]],
                        "opacity": [[0.25, 0.0, "ease_out"], [0.65, 100.0, "ease"]]}
    lab = add_layer(comp, "text", "Label", x=W / 2, y=H * 0.6, text="MORE  ENGAGEMENT", font="Segoe UI",
                    font_size=30 * s, bold=True, fill=pal["text"])
    lab["keyframes"] = {"opacity": [[0.65, 0.0, "ease_out"], [1.1, 100.0, "ease"]],
                        "y": [[0.65, H * 0.63, "ease_out"], [1.1, H * 0.60, "ease"]]}
    sub = add_layer(comp, "text", "Sub Label", x=W / 2, y=H * 0.665, text="Powered by EverCut Studio motion graphics",
                    font="Segoe UI", font_size=18 * s, bold=False, fill="#9aa3b5")
    sub["keyframes"] = {"opacity": [[0.9, 0.0, "ease_out"], [1.35, 100.0, "ease"]]}
    for ly in (card, strip, big, lab, sub):
        ly["end"] = D


def _tpl_bar_chart(comp: dict, text: str, pal: dict):
    W, H = float(comp["width"]), float(comp["height"])
    s = min(W, H) / 720.0
    D = float(comp["duration"])
    _tpl_common_bg(comp, pal)
    title = add_layer(comp, "text", "Chart Title", x=W * 0.5, y=H * 0.2,
                      text=text if text and text != "MOTION" else "GROWTH IN 2026", font=pal["font"],
                      font_size=52 * s, bold=True, fill=pal["text"])
    title["keyframes"] = {"opacity": [[0.0, 0.0, "ease_out"], [0.5, 100.0, "ease"]],
                          "y": [[0.0, H * 0.23, "ease_out"], [0.5, H * 0.2, "ease"]]}
    title["end"] = D
    base_y = H * 0.8
    axis = add_layer(comp, "line", "Baseline", x=W / 2, y=base_y, width=W * 0.72, height=3 * s,
                     fill="#5c667a", opacity=80)
    axis["end"] = D
    vals = [0.46, 0.68, 0.52, 0.88, 0.74]
    labels = ["Q1", "Q2", "Q3", "Q4", "Q5"]
    cols = [pal["accent"], pal["accent2"], "#ffd166", "#ff7a59", "#5fe9db"]
    x0 = W * 0.5 - W * 0.72 / 2 + W * 0.06
    step = (W * 0.72 - W * 0.12) / len(vals)
    for i, (v, lb) in enumerate(zip(vals, labels)):
        bar_h = (base_y - H * 0.3) * v
        bx = x0 + step * i + step * 0.12
        bar = add_layer(comp, "rect", f"Bar {lb}", x=bx, y=base_y - 4 * s, width=step * 0.68, height=bar_h,
                        radius=10 * s, fill=cols[i % len(cols)], anchor_y=1.0,
                        gradient=True, fill2=pal["accent2"] if i % 2 else pal["accent"])
        bar["fill"] = cols[i % len(cols)]
        bar["fill2"] = pal["accent"] if i % 2 else pal["accent2"]
        bar["keyframes"] = {"scale_y": [[0.25 + i * 0.12, 2.0, "ease_out"], [0.95 + i * 0.12, 100.0, "ease_in_out"]],
                            "opacity": [[0.15 + i * 0.12, 0.0, "ease_out"], [0.35 + i * 0.12, 100.0, "ease"]]}
        bar["end"] = D
        lab = add_layer(comp, "text", f"Label {lb}", x=bx, y=base_y + 26 * s, text=lb, font="Segoe UI",
                        font_size=20 * s, bold=True, fill="#cbd3e1")
        lab["keyframes"] = {"opacity": [[0.4 + i * 0.12, 0.0, "ease_out"], [0.8 + i * 0.12, 100.0, "ease"]]}
        lab["end"] = D
        val = add_layer(comp, "text", f"Value {lb}", x=bx, y=base_y - bar_h - 22 * s, text=f"{int(v * 100)}",
                        font="Bahnschrift", font_size=22 * s, bold=True, fill=cols[i % len(cols)])
        val["keyframes"] = {"opacity": [[0.85 + i * 0.12, 0.0, "ease_out"], [1.2 + i * 0.12, 100.0, "ease"]]}
        val["end"] = D


def _tpl_bouncing_shapes(comp: dict, text: str, pal: dict):
    W, H = float(comp["width"]), float(comp["height"])
    s = min(W, H) / 720.0
    D = float(comp["duration"])
    _tpl_common_bg(comp, pal)
    balls = [
        ("ellipse", W * 0.2, H * 0.36, 130 * s, 130 * s, pal["accent"], 0.05, 200 * s),
        ("ellipse", W * 0.8, H * 0.32, 90 * s, 90 * s, pal["accent2"], 0.22, 240 * s),
        ("star", W * 0.7, H * 0.5, 120 * s, 120 * s, "#ffd166", 0.38, 180 * s),
        ("triangle", W * 0.3, H * 0.55, 110 * s, 100 * s, "#ff4d8d", 0.5, 150 * s),
    ]
    for ltype, x, y, w, h, col, delay, drop in balls:
        ly = add_layer(comp, ltype, f"Bouncy {ltype.title()}", x=x, y=y, width=w, height=h, fill=col,
                       rotation=12.0 if ltype != "ellipse" else 0.0, shadow=True, shadow_blur=14 * s)
        ly["keyframes"] = {
            "y": [[delay, y - drop, "ease_in"], [delay + 0.42, y, "ease_out"],
                  [delay + 0.66, y - drop * 0.45, "ease_in"], [delay + 0.86, y, "ease_out"],
                  [delay + 1.0, y - drop * 0.18, "ease_in"], [delay + 1.12, y, "ease"]],
            "opacity": [[delay, 0.0, "ease_out"], [delay + 0.18, 100.0, "ease"]],
            "rotation": [[delay, ly["rotation"] - 40.0, "ease_out"], [delay + 1.12, ly["rotation"], "ease"]],
        }
        ly["end"] = D
    title = add_layer(comp, "text", "Play Title", x=W / 2, y=H * 0.76,
                      text=text if text and text != "MOTION" else "HAVE FUN!", font=pal["font"],
                      font_size=86 * s, bold=True, fill=pal["text"], shadow=True, shadow_blur=12 * s)
    apply_animation_preset(title, "pop_in", comp)
    title["start"] = 0.55
    title["end"] = D
    apply_animation_preset(title, "pop_in", comp)


def _tpl_minimal_opener(comp: dict, text: str, pal: dict):
    W, H = float(comp["width"]), float(comp["height"])
    s = min(W, H) / 720.0
    D = float(comp["duration"])
    pal = dict(pal)
    pal.update({"bg": "#0c0e12", "bg2": "#171b23", "accent": "#e8edf5", "accent2": "#8f9bb0"})
    _tpl_common_bg(comp, pal)
    title = add_layer(comp, "text", "Title", x=W / 2, y=H * 0.47,
                      text=text if text and text != "MOTION" else "LESS, BUT BETTER", font="Segoe UI",
                      font_size=68 * s, bold=False, fill="#f4f6fa")
    title["keyframes"] = {"opacity": [[0.2, 0.0, "ease_out"], [1.0, 100.0, "ease"]],
                          "y": [[0.2, H * 0.5, "ease_out"], [1.0, H * 0.47, "ease"]]}
    title["end"] = D
    line = add_layer(comp, "line", "Thin Line", x=W / 2, y=H * 0.565, width=W * 0.18, height=2 * s,
                     fill="#9aa6ba", opacity=80)
    line["keyframes"] = {"scale_x": [[0.6, 3.0, "ease_out"], [1.25, 100.0, "ease"]],
                         "opacity": [[0.6, 0.0, "ease_out"], [0.9, 80.0, "ease"]]}
    line["end"] = D
    sub = add_layer(comp, "text", "Subtitle", x=W / 2, y=H * 0.61, text="A  F I L M  B Y  E V E R C U T", font="Segoe UI",
                    font_size=17 * s, bold=False, fill="#9aa6ba")
    sub["keyframes"] = {"opacity": [[0.95, 0.0, "ease_out"], [1.5, 100.0, "ease"]]}
    sub["end"] = D


_TEMPLATE_FUNCS = {
    "kinetic_title": _tpl_kinetic_title, "lower_third": _tpl_lower_third, "logo_reveal": _tpl_logo_reveal,
    "neon_glow": _tpl_neon_glow, "stat_card": _tpl_stat_card, "bar_chart": _tpl_bar_chart,
    "bouncing_shapes": _tpl_bouncing_shapes, "minimal_opener": _tpl_minimal_opener,
}


def apply_template(comp: dict, template: str, text: str | None = None, pal: dict | None = None):
    """Fill ``comp`` with the layers of a built-in template (replaces layers)."""
    fn = _TEMPLATE_FUNCS.get(template) or _tpl_kinetic_title
    pal = pal or _prompt_palette(template)
    comp["layers"] = []
    fn(comp, text or "", pal)
    comp["name"] = TEMPLATE_DESCS.get(template, ("Motion", "", ""))[0] if not comp.get("name") else comp.get("name")
    return comp


def make_template_comp(template: str = "kinetic_title", text: str | None = None,
                       width: int = 1280, height: int = 720, fps: int = 30, duration: float = 6.0) -> dict:
    comp = new_comp(TEMPLATE_DESCS.get(template, ("Motion Graphics",))[0], width, height, fps, duration)
    apply_template(comp, template, text)
    return comp


# ---------------------------------------------------------------------------
# AI motion generator (local, offline rule-based director)
# ---------------------------------------------------------------------------
AI_EXAMPLES = [
    "Neon cyber title saying \"LEVEL UP\"",
    "Lower third for Alex Morgan, Video Editor",
    "Bar chart about Q4 growth",
    "Luxury logo reveal",
    "Playful bouncing shapes for kids",
    "Minimal clean opener saying \"Less, but better\"",
    "Stat card showing 250%",
]


def ai_make_comp(prompt: str, width: int = 1280, height: int = 720, fps: int = 30,
                 duration: float = 6.0, name: str | None = None) -> dict:
    """Turn a natural-language prompt into a finished animated composition."""
    p = str(prompt or "").strip()
    low = p.lower()
    pal = _prompt_palette(p)
    text = _extract_text(p, "")
    if not text:
        # derive a headline from keywords in the prompt
        cleaned = re.sub(
            r"\b(make|create|generate|build|design|animate|me|a|an|the|for|with|about|of|on|in|to|title|video|motion|graphics|"
            r"animation|animated|card|promo|intro|opener|text|style|styled|template|please|can|you|that|showing|shows|says|"
            r"neon|glowing|glow|cyber|cyberpunk|minimal|minimalist|clean|modern|luxury|gold|elegant|fun|playful|colorful|"
            r"warm|sunset|corporate|blue|green|nature|logo|reveal|lower|third|stat|chart|bar|graph|data|bouncing|shapes|"
            r"opener|kinetic|corporate|professional|retro|vintage)\b", " ", low)
        cleaned = " ".join(cleaned.split()).strip(" .,!?:;\"'")
        if cleaned:
            text = cleaned.upper()[:26]
    if "lower third" in low or "name plate" in low or "nameplate" in low or "nametag" in low:
        tpl = "lower_third"
        if not text:
            m = re.search(r"\bfor\s+([A-Z][a-zA-Z]+(?:\s+[A-Z][a-zA-Z]+)?)", p)
            text = m.group(1) if m else "JORDAN REEVES"
    elif "logo" in low or "brand reveal" in low:
        tpl = "logo_reveal"
    elif any(k in low for k in ("neon", "glow", "cyber", "gaming", "sci-fi", "futuristic", "level up")):
        tpl = "neon_glow"
    elif any(k in low for k in ("chart", "bar graph", "bars", "graph", "data")):
        tpl = "bar_chart"
    elif any(k in low for k in ("stat", "percentage", "%", "number", "callout", "offer", "sale", "discount", "promo")):
        tpl = "stat_card"
    elif any(k in low for k in ("bounce", "ball", "shapes", "playful", "kids", "fun")):
        tpl = "bouncing_shapes"
    elif any(k in low for k in ("minimal", "clean", "opener", "elegant quote", "less")):
        tpl = "minimal_opener"
    else:
        tpl = "kinetic_title"
    if not text:
        defaults = {"kinetic_title": "MOTION TITLE", "lower_third": "JORDAN REEVES", "neon_glow": "MOTION",
                    "bar_chart": "GROWTH IN 2026", "stat_card": "250%", "bouncing_shapes": "HAVE FUN!",
                    "minimal_opener": "LESS, BUT BETTER", "logo_reveal": "EVERCUT STUDIO"}
        text = defaults.get(tpl, "MOTION")
    comp = new_comp(name or f"AI Motion — {TEMPLATE_DESCS.get(tpl, ('Motion',))[0]}", width, height, fps, duration)
    apply_template(comp, tpl, text, pal=pal)
    comp["ai_prompt"] = p
    return comp


# ---------------------------------------------------------------------------
# Persistence
# ---------------------------------------------------------------------------
def save_comp(comp: dict, path: Path | str | None = None) -> Path:
    target = Path(path) if path else LAST_COMP
    target.parent.mkdir(parents=True, exist_ok=True)
    data = {k: v for k, v in comp.items() if not k.startswith("_")}
    target.write_text(json.dumps(data, indent=1), encoding="utf-8")
    return target


def load_comp(path: Path | str | None = None) -> dict | None:
    target = Path(path) if path else LAST_COMP
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or "layers" not in data:
            return None
        base = new_comp(data.get("name", "Untitled Composition"), int(data.get("width", 1280)),
                        int(data.get("height", 720)), int(data.get("fps", 30)),
                        float(data.get("duration", 6.0)), data.get("bg", "#0c0f14"))
        base.update(data)
        base.setdefault("layers", [])
        for ly in base["layers"]:
            ly.setdefault("keyframes", {})
            if "id" not in ly:
                ly["id"] = new_layer_id()
        return base
    except Exception:
        return None


def default_comp() -> dict:
    """Composition shown the first time the Motion Graphics page opens."""
    comp = make_template_comp("kinetic_title", "MOTION GRAPHICS", duration=6.0)
    comp["name"] = "Welcome — Kinetic Title"
    return comp
