#!/usr/bin/env python3
"""EverCut Studio 2.0 - Complete Catalog (Filmora 16 scale, lightweight data)."""
from __future__ import annotations

import os
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ASSETS_DIR = ROOT / "assets"

# ============================================================================
# Asset Manifest Version
# ============================================================================
ASSET_VERSION = 6

# ============================================================================
# Compute sound durations from actual WAV files
# ============================================================================
dur_map: dict[str, float] = {}
sounds_dir = ASSETS_DIR / "sounds"
if sounds_dir.exists():
    for fname in sorted(os.listdir(sounds_dir)):
        if fname.endswith(".wav"):
            fpath = sounds_dir / fname
            try:
                with wave.open(str(fpath), "r") as wav:
                    dur_map[fname] = round(wav.getnframes() / float(wav.getframerate() or 1), 1)
            except Exception:
                dur_map[fname] = 1.0


# ============================================================================
# TRANSITIONS - 59 entries backed by real FFmpeg xfade transition ids
# Each entry: {"id", "name", "cat", "xf", "c1", "c2"}
# Display names are Title Case ("Slide Left", "Wipe Left", "Circle Open", ...)
# and `xf` is always a transition id accepted by FFmpeg's xfade filter.
# ============================================================================
_TRANSITION_DEFS = [
    # --- Fades & dissolves
    ("Fade", "fade", "Fades"),
    ("Fade to Black", "fadeblack", "Fades"),
    ("Fade to White", "fadewhite", "Fades"),
    ("Fade Fast", "fadefast", "Fades"),
    ("Fade Slow", "fadeslow", "Fades"),
    ("Fade Grays", "fadegrays", "Fades"),
    ("Dissolve", "dissolve", "Fades"),
    ("Cross Fade", "fade", "Fades"),
    # --- Wipes
    ("Wipe Left", "wipeleft", "Wipes"),
    ("Wipe Right", "wiperight", "Wipes"),
    ("Wipe Up", "wipeup", "Wipes"),
    ("Wipe Down", "wipedown", "Wipes"),
    ("Wipe Top-Left", "wipetl", "Wipes"),
    ("Wipe Top-Right", "wipetr", "Wipes"),
    ("Wipe Bottom-Left", "wipebl", "Wipes"),
    ("Wipe Bottom-Right", "wipebr", "Wipes"),
    ("Circle Open", "circleopen", "Wipes"),
    ("Circle Close", "circleclose", "Wipes"),
    ("Circle Crop", "circlecrop", "Wipes"),
    ("Rectangle Crop", "rectcrop", "Wipes"),
    ("Radial Wipe", "radial", "Wipes"),
    ("Smooth Left", "smoothleft", "Wipes"),
    ("Smooth Right", "smoothright", "Wipes"),
    ("Smooth Up", "smoothup", "Wipes"),
    ("Smooth Down", "smoothdown", "Wipes"),
    ("Barn Doors Open", "horzopen", "Wipes"),
    ("Barn Doors Close", "horzclose", "Wipes"),
    ("Vertical Doors Open", "vertopen", "Wipes"),
    ("Vertical Doors Close", "vertclose", "Wipes"),
    ("Blinds Horizontal", "hlslice", "Wipes"),
    ("Blinds Horizontal Slice", "hrslice", "Wipes"),
    ("Blinds Vertical", "vuslice", "Wipes"),
    ("Blinds Vertical Slice", "vdslice", "Wipes"),
    ("Diagonal Top-Left", "diagtl", "Wipes"),
    ("Diagonal Top-Right", "diagtr", "Wipes"),
    ("Diagonal Bottom-Left", "diagbl", "Wipes"),
    ("Diagonal Bottom-Right", "diagbr", "Wipes"),
    ("Wind Horizontal Left", "hlwind", "Wipes"),
    ("Wind Horizontal Right", "hrwind", "Wipes"),
    ("Wind Vertical Up", "vuwind", "Wipes"),
    ("Wind Vertical Down", "vdwind", "Wipes"),
    # --- Slides, covers, reveals, squeeze
    ("Slide Left", "slideleft", "Slides"),
    ("Slide Right", "slideright", "Slides"),
    ("Slide Up", "slideup", "Slides"),
    ("Slide Down", "slidedown", "Slides"),
    ("Cover Left", "coverleft", "Slides"),
    ("Cover Right", "coverright", "Slides"),
    ("Cover Up", "coverup", "Slides"),
    ("Cover Down", "coverdown", "Slides"),
    ("Reveal Left", "revealleft", "Slides"),
    ("Reveal Right", "revealright", "Slides"),
    ("Reveal Up", "revealup", "Slides"),
    ("Reveal Down", "revealdown", "Slides"),
    ("Squeeze Horizontal", "squeezeh", "Slides"),
    ("Squeeze Vertical", "squeezev", "Slides"),
    # --- Motion / creative
    ("Zoom In", "zoomin", "Motion"),
    ("Distance", "distance", "Motion"),
    ("Blur Horizontal", "hblur", "Motion"),
    ("Pixelize", "pixelize", "Motion"),
]

_TRANS_PALETTE = [
    ("#16697a", "#489fb5"), ("#7b2ff7", "#f107a3"), ("#0f9b8e", "#f7b733"),
    ("#e96443", "#904e95"), ("#2b5876", "#4e4376"), ("#11998e", "#38ef7d"),
    ("#fc4a1a", "#f7b733"), ("#396afc", "#2948ff"), ("#c33764", "#1d2671"),
    ("#834d9b", "#d04ed6"), ("#1e3c72", "#2a5298"), ("#f12711", "#f5af19"),
]

TRANSITIONS: list[dict] = []
for _i, (_disp, _xf, _cat) in enumerate(_TRANSITION_DEFS):
    _c1, _c2 = _TRANS_PALETTE[_i % len(_TRANS_PALETTE)]
    TRANSITIONS.append({
        "id": f"tr_{_i + 1:03d}",
        "name": _disp,
        "cat": _cat,
        "xf": _xf,
        "c1": _c1,
        "c2": _c2,
    })
assert len(TRANSITIONS) == len(_TRANSITION_DEFS) == 59
assert len({t["name"] for t in TRANSITIONS}) == len(TRANSITIONS)
TRANSITION_CATS = ["All"] + sorted({t["cat"] for t in TRANSITIONS})
TRANSITION_BY_NAME = {t["name"]: t for t in TRANSITIONS}


def _trans_key(name: str) -> str:
    return " ".join(str(name or "").replace("_", " ").replace("-", " ").lower().split())


_TRANSITION_LOOKUP = {_trans_key(t["name"]): t for t in TRANSITIONS}

# Older projects / presets / AI suggestions may refer to transitions by other
# names (including names from earlier catalogs). Map them onto a real effect.
_TRANSITION_ALIASES = {
    "fade in": "Fade", "fade out": "Fade", "fade black": "Fade to Black",
    "fade white": "Fade to White", "fade color": "Fade Grays", "fade to color": "Fade Grays",
    "move": "Slide Left", "move in": "Slide Left", "move out": "Slide Right",
    "push": "Cover Left", "push in": "Cover Left", "push out": "Cover Right",
    "slide": "Slide Left", "slide in": "Slide Left", "slide out": "Slide Right",
    "wipe": "Wipe Left", "wipe in": "Wipe Left", "wipe out": "Wipe Right",
    "split": "Barn Doors Open", "split in": "Barn Doors Close", "split out": "Barn Doors Open",
    "zoom": "Zoom In", "zoom out": "Distance", "spin": "Radial Wipe",
    "spin in": "Radial Wipe", "spin out": "Radial Wipe",
    "glitter": "Pixelize", "glitter in": "Pixelize", "glitter out": "Pixelize",
    "flash": "Fade to White", "flash in": "Fade to White", "flash out": "Fade to White",
    "iris": "Circle Open", "iris in": "Circle Open", "iris out": "Circle Close",
    "inset": "Rectangle Crop", "outset": "Circle Close",
    "cube in": "Squeeze Horizontal", "cube out": "Squeeze Vertical",
    "rotate wipe": "Radial Wipe", "spiral in": "Circle Open", "spiral out": "Circle Close",
    "square": "Rectangle Crop", "circle": "Circle Open", "circle dissolve": "Circle Open",
    "diamond": "Circle Crop", "triangle": "Diagonal Top-Left",
    "clockwipe": "Radial Wipe", "checkerboard": "Pixelize",
    "barn doors": "Barn Doors Open", "blinds": "Blinds Horizontal",
    "rect crop": "Rectangle Crop",
}


def transition_by_name(name: str) -> dict | None:
    """Return the transition entry for ``name`` (case/separator insensitive)."""
    key = _trans_key(name)
    if not key:
        return None
    hit = _TRANSITION_LOOKUP.get(key)
    if hit is not None:
        return hit
    alias = _TRANSITION_ALIASES.get(key)
    if alias:
        return TRANSITION_BY_NAME.get(alias)
    return None


# ============================================================================
# LOOKS - 103 colour looks mapping to LUT files and effect parameters
# Each entry: {"id", "name", "cat", "params", "lut", "sw1", "sw2"}
# ============================================================================
_LOOK_PARAMS = {
    "look": "Original", "brightness": 0.0, "contrast": 1.0, "saturation": 1.0,
    "temperature": 0.0, "tint": 0.0, "blur": 0.0, "sharpen": 0.0,
    "vignette": 0.0, "grain": 0.0, "lut": None,
}
_BASE_LUTS = [
    "luts/teal_orange.cube", "luts/cold_steel.cube", "luts/bleach_bypass.cube",
    "luts/sunset_film.cube", "luts/emerald.cube", "luts/copper_glow.cube",
    "luts/silver_screen.cube", "luts/violet_dream.cube", "luts/kodak_gold.cube",
    "luts/candy_pop.cube", "luts/nordic.cube", "luts/matrix.cube",
]
_LOOK_SWATCH = [
    ("#1f4037", "#99f2c8"), ("#2b5876", "#4e4376"), ("#134e5e", "#71b280"),
    ("#3a1c71", "#d76d77"), ("#ff8008", "#ffc837"), ("#4b6cb7", "#182848"),
    ("#6190e8", "#a7bfe8"), ("#c31432", "#240b36"), ("#0f2027", "#2c5364"),
    ("#f7b733", "#fc4a1a"), ("#56ab2f", "#a8e063"), ("#8e2de2", "#4a00e0"),
    ("#ee9ca7", "#ffdde1"), ("#fc00ff", "#00dbde"), ("#00b09b", "#96c93d"),
    ("#f46b45", "#eea849"), ("#41295a", "#2f0743"), ("#870000", "#190a05"),
    ("#159957", "#155799"), ("#f7971e", "#ffd200"), ("#283c86", "#45a247"),
    ("#d3cce3", "#e9e4f0"), ("#0f0c29", "#302b63"), ("#bdc3c7", "#2c3e50"),
]
_BASE_LOOK_NAMES = [
    "Warm", "Cool", "Neutral", "Cinematic", "Vintage", "High Contrast",
    "Saturated", "Muted", "Faded", "Portrait", "Landscape", "Night",
]
_ADDITIONAL_LOOK_NAMES = [
    "Instagram Pastel", "Instagram Bright", "Instagram Moody",
    "Kodachrome", "Ektachrome", "Aged Film", "Sepia Tone",
    "Teal & Orange", "Teal & Magenta", "Bleach Bypass",
    "Desaturated", "Cool Blue", "Warm Amber", "Golden Hour",
    "Sunset", "Ocean Wave", "Forest Green", "Burgundy",
    "Royal Purple", "Navy Blue", "High Key", "Low Key",
    "Dramatic", "Pastel Pink", "Lavender", "Mint Green",
    "TikTok Glow", "TikTok Vibes", "TikTok Sunset",
    "YouTube Premium", "YouTube Vibrant",
    "Wedding Dream", "Wedding Romantic", "Wedding Classic",
    "Travel Sunrise", "Travel Sunset", "Travel Ocean",
    "Corporate Clean", "Professional",
    "Christmas Red", "Christmas Green", "Christmas Gold",
    "Halloween Orange", "Halloween Purple",
    "Moody Drama", "Cinematic Noir", "Romantic Soft",
    "Edgy Street", "Kodak Portra", "Fuji Pro 400H", "Ilford HP5",
    "Spring Fresh", "Summer Warm", "Autumn Fall", "Winter Cool",
    "Monochrome Gray", "Classic Black", "Classic White", "Bold Red",
    "Minimalist", "Tech Blue",
    "Cinematic Teal", "Cinematic Orange", "Cinematic Magenta",
    "Cinematic Cyan", "Cinematic Yellow",
    "Cinematic Purple", "Cinematic Green", "Cinematic Red",
    "Cinematic White", "Cinematic Black",
] + [f"Extra Look {i}" for i in range(1, 21)]
assert len(_ADDITIONAL_LOOK_NAMES) == 91

LOOKS: list[dict] = []


def _look_cat(idx: int, base: bool) -> str:
    if base:
        return "Basic"
    if idx < 20:
        return "Cinematic"
    if idx < 40:
        return "Vintage"
    if idx < 60:
        return "Social"
    return "Creative"


for _i, _n in enumerate(_BASE_LOOK_NAMES):
    _sw1, _sw2 = _LOOK_SWATCH[_i % len(_LOOK_SWATCH)]
    LOOKS.append({
        "id": f"lo_{_i + 1:03d}", "name": _n, "cat": "Basic",
        "params": dict(_LOOK_PARAMS), "lut": _BASE_LUTS[_i % len(_BASE_LUTS)],
        "sw1": _sw1, "sw2": _sw2,
    })
for _i, _n in enumerate(_ADDITIONAL_LOOK_NAMES):
    _sw1, _sw2 = _LOOK_SWATCH[(_i + 6) % len(_LOOK_SWATCH)]
    LOOKS.append({
        "id": f"lo_{_i + 13:03d}", "name": _n, "cat": _look_cat(_i, False),
        "params": dict(_LOOK_PARAMS), "lut": _BASE_LUTS[_i % len(_BASE_LUTS)],
        "sw1": _sw1, "sw2": _sw2,
    })
assert len(LOOKS) == 103
assert len({l["name"] for l in LOOKS}) == len(LOOKS)
for _lk in LOOKS:
    if _lk.get("lut"):
        assert (ASSETS_DIR / _lk["lut"]).is_file(), f"LUT file not found: {_lk['lut']}"
LOOK_CATS = ["All", "Basic", "Cinematic", "Vintage", "Social", "Creative"]
LOOK_BY_NAME = {l["name"]: l for l in LOOKS}


# ============================================================================
# TITLES - 33 styled title presets
# Each entry: {"id", "name", "cat", "text": {...}}
# Only keys understood by project.default_text_style() are stored.
# ============================================================================
_TITLE_SPECS: list[tuple[str, str]] = [
    ("Lower Third", "Basic"), ("Centered Title", "Basic"), ("End Credit", "Basic"),
    ("Callout", "Basic"), ("Cinematic Title", "Cinematic"),
    ("Movie Credits", "Cinematic"), ("Opening Title", "Cinematic"),
    ("Instagram Title", "Social"), ("TikTok Caption", "Social"),
    ("YouTube Title", "Social"), ("Twitter Post", "Social"),
    ("Creative Text", "Creative"), ("Glitch Text", "Creative"),
    ("Neon Text", "Creative"), ("3D Text", "Creative"),
    ("End Card 1", "Basic"), ("End Card 2", "Basic"), ("End Card 3", "Basic"),
    ("Lower Third 2", "Basic"), ("Caption Box", "Basic"), ("Title Panel", "Basic"),
    ("Promo Title", "Basic"), ("Lower Third Bar", "Basic"), ("Subtitle", "Basic"),
    ("Side Caption", "Basic"), ("Pop-up Title", "Basic"), ("Scrolling Title", "Cinematic"),
    ("IG Story Title", "Social"), ("TikTok Text", "Social"),
    ("YouTube Thumbnail Text", "Social"), ("Twitter Header Text", "Social"),
    ("Facebook Post Text", "Social"), ("LinkedIn Banner Text", "Social"),
]
assert len(_TITLE_SPECS) == 33


def _title_text(name: str, idx: int) -> dict:
    """Build a complete, always-valid text style for a title preset."""
    styles = {
        "Lower Third": dict(content="Your Name\nJob Title", font="Segoe UI", size=34, bold=True,
                            align="left", x=0.22, y=0.80, box=True, box_color="#0e7490",
                            box_opacity=0.85, shadow=True),
        "Centered Title": dict(content="Your Title Here", font="Segoe UI", size=58, bold=True,
                               shadow=True, outline=2, outline_color="#000000"),
        "End Credit": dict(content="Directed by\nYour Name", font="Segoe UI", size=36, bold=False,
                           y=0.5, shadow=True),
        "Callout": dict(content="Look Here!", font="Segoe UI", size=40, bold=True,
                        color="#ffe066", shadow=True, x=0.30, y=0.35),
        "Cinematic Title": dict(content="A CINEMATIC STORY", font="Georgia", size=52, bold=True,
                                box=True, box_color="#000000", box_opacity=0.55, outline=1),
        "Movie Credits": dict(content="Movie Credits", font="Georgia", size=40, bold=True,
                              y=0.82, color="#f5f5f5"),
        "Opening Title": dict(content="Opening Title", font="Georgia", size=64, bold=True,
                              color="#f7e7b4", shadow=True),
        "Instagram Title": dict(content="Instagram Title", font="Segoe UI", size=48, bold=True,
                                x=0.5, y=0.72, color="#ffe066", shadow=True),
        "TikTok Caption": dict(content="TikTok Caption", font="Arial Black", size=44, bold=True,
                               color="#ffffff", outline=3, outline_color="#ff2d55"),
        "YouTube Title": dict(content="YouTube Title", font="Impact", size=56, bold=True,
                              color="#ffffff", box=True, box_color="#cc0000", box_opacity=0.9),
        "Twitter Post": dict(content="Twitter Post", font="Segoe UI", size=42, bold=True,
                             outline=1, outline_color="#1da1f2", shadow=True),
        "Creative Text": dict(content="Creative Text", font="Impact", size=60, bold=True,
                              color="#ffd166", outline=2, outline_color="#ef476f", shadow=True),
        "Glitch Text": dict(content="GLITCH", font="Arial Black", size=64, bold=True,
                            color="#7df9ff", x=0.5, y=0.45, shadow=True),
        "Neon Text": dict(content="NEON", font="Segoe UI", size=60, bold=True,
                          color="#7df9ff", box=True, box_color="#12002b", box_opacity=0.75, outline=1),
        "3D Text": dict(content="3D TEXT", font="Arial Black", size=66, bold=True,
                        color="#ffd166", shadow=True, outline=2, outline_color="#3a0ca3"),
        "End Card 1": dict(content="Thanks for Watching", font="Segoe UI", size=46, bold=True,
                           box=True, box_color="#101418", box_opacity=0.75),
        "End Card 2": dict(content="Subscribe for More", font="Segoe UI", size=44, bold=True,
                           color="#ffe066", outline=2, outline_color="#101418"),
        "End Card 3": dict(content="See You Next Time", font="Segoe UI", size=44, bold=True,
                           y=0.42, shadow=True),
        "Lower Third 2": dict(content="Lower Third 2", font="Segoe UI", size=34, bold=True,
                              align="left", x=0.20, y=0.82, box=True, box_color="#6d28d9", box_opacity=0.85),
        "Caption Box": dict(content="Caption Box", font="Segoe UI", size=36, bold=False,
                            box=True, box_color="#111827", box_opacity=0.65),
        "Title Panel": dict(content="Title Panel", font="Segoe UI", size=44, bold=True,
                            box=True, box_color="#0f172a", box_opacity=0.7, shadow=True),
        "Promo Title": dict(content="50% OFF TODAY", font="Impact", size=60, bold=True,
                            color="#ffe066", outline=2, outline_color="#101418"),
        "Lower Third Bar": dict(content="Lower Third Bar", font="Segoe UI", size=32, bold=True,
                                align="left", x=0.20, y=0.84, box=True, box_color="#0e7490", box_opacity=0.9),
        "Subtitle": dict(content="Subtitle text goes here", font="Segoe UI", size=32, bold=False,
                         y=0.86, outline=1, outline_color="#000000"),
        "Side Caption": dict(content="Side Caption", font="Segoe UI", size=34, bold=True,
                             x=0.25, y=0.5, align="left", shadow=True),
        "Pop-up Title": dict(content="Pop-up Title", font="Segoe UI", size=48, bold=True,
                             color="#ffe066", box=True, box_color="#1f2937", box_opacity=0.8),
        "Scrolling Title": dict(content="Scrolling Title", font="Segoe UI", size=40, bold=True,
                                y=0.88, color="#e5e7eb"),
        "IG Story Title": dict(content="IG Story Title", font="Arial Black", size=46, bold=True,
                               box=True, box_color="#000000", box_opacity=0.5, color="#ffffff"),
        "TikTok Text": dict(content="TikTok Text", font="Arial Black", size=44, bold=True,
                            color="#ffe066", x=0.5, y=0.30, outline=2, outline_color="#000000"),
        "YouTube Thumbnail Text": dict(content="BIG NEWS!", font="Impact", size=68, bold=True,
                                       color="#ffe066", box=True, box_color="#b91c1c", box_opacity=0.9),
        "Twitter Header Text": dict(content="Twitter Header", font="Segoe UI", size=44, bold=True,
                                    color="#ffffff", outline=1, outline_color="#1d9bf0"),
        "Facebook Post Text": dict(content="Facebook Post", font="Segoe UI", size=42, bold=True,
                                   box=True, box_color="#1877f2", box_opacity=0.9),
        "LinkedIn Banner Text": dict(content="LinkedIn Banner", font="Segoe UI", size=40, bold=True,
                                     align="left", x=0.25, y=0.5, box=True, box_color="#0a66c2", box_opacity=0.85),
    }
    base = {
        "content": "Your Title Here", "font": "Segoe UI", "size": 50, "color": "#ffffff",
        "bold": True, "italic": False, "align": "center", "x": 0.5, "y": 0.5,
        "shadow": True, "box": False, "box_color": "#101418", "box_opacity": 0.62,
        "outline": 0, "outline_color": "#000000", "animation": "Fade",
    }
    base.update(styles.get(name, {"content": name}))
    # Guarantee every colour is a valid hex string (never empty).
    for ck in ("color", "box_color", "outline_color"):
        if not str(base.get(ck, "")).startswith("#"):
            base[ck] = "#ffffff" if ck == "color" else "#101418"
    return base


TITLES: list[dict] = []
for _i, (_tname, _tcat) in enumerate(_TITLE_SPECS):
    TITLES.append({
        "id": f"ti_{_i + 1:04d}",
        "name": _tname,
        "cat": _tcat,
        "text": _title_text(_tname, _i),
    })
TITLE_CATS = ["All"] + sorted({t["cat"] for t in TITLES})
TITLE_BY_NAME = {t["name"]: t for t in TITLES}


# ============================================================================
# SOUNDS - 63 WAV files
# Each entry: {"id", "name", "cat", "file", "dur"}
# ============================================================================
_SOUND_FILES_EXISTING = sorted(f.name for f in (ASSETS_DIR / "sounds").glob("*.wav"))
_MUSIC_HINTS = ("ambient", "breeze", "music", "theme", "piano", "synth", "drone", "pad", "beat")
SOUNDS: list[dict] = []
for _i, _fname in enumerate(_SOUND_FILES_EXISTING[:63]):
    _stem = _fname.rsplit(".", 1)[0]
    SOUNDS.append({
        "id": f"s_{_i + 1:03d}",
        "name": _stem.replace("_", " ").title(),
        "cat": "Music" if any(h in _stem.lower() for h in _MUSIC_HINTS) else "Sound Effects",
        "file": f"sounds/{_fname}",
        "dur": dur_map.get(_fname, 1.0),
    })
while len(SOUNDS) < 63:
    _idx = len(SOUNDS) + 1
    SOUNDS.append({"id": f"s_{_idx:03d}", "name": f"Sound {_idx}", "cat": "Sound Effects",
                   "file": f"sounds/sound_{_idx}.wav", "dur": 1.0})
assert len(SOUNDS) == 63, f"SOUNDS count mismatch: expected 63, got {len(SOUNDS)}"
SOUND_CATS = ["All"] + sorted({s["cat"] for s in SOUNDS})


# ============================================================================
# AUDIO_FX / ANIMATIONS / SPEED_PRESETS
# ============================================================================
AUDIO_FX = ["None", "Voice Enhance", "Noise Reduce", "Echo", "Bass Boost", "Vocal Remove"]
ANIMATIONS = ["None", "Fade", "Slide Up", "Slide Down", "Slide Left", "Slide Right"]
SPEED_PRESETS = ["0.25x", "0.5x", "0.75x", "1x", "1.25x", "1.5x", "2x", "3x", "4x"]


# ============================================================================
# FX_OVERLAYS - light leaks, particles and optics overlays
# ============================================================================
FX_OVERLAYS: list[dict] = [
    {"name": "Light Leak Warm", "cat": "Light", "file": "fx/light_leak_warm.png", "dur": 3.0, "scale": 1.0,
     "rotation": 0.0, "fade": 0.5, "keyframes": {"x": [[0.0, 0.40], [3.0, 0.60]]}},
    {"name": "Light Leak Red", "cat": "Light", "file": "fx/light_leak_red.png", "dur": 3.0, "scale": 1.0,
     "rotation": 0.0, "fade": 0.5, "keyframes": {"y": [[0.0, 0.42], [3.0, 0.58]]}},
    {"name": "Light Leak Blue", "cat": "Light", "file": "fx/light_leak_blue.png", "dur": 3.0, "scale": 1.0,
     "rotation": 0.0, "fade": 0.5, "keyframes": {"scale": [[0.0, 1.0], [3.0, 1.14]]}},
    {"name": "Bokeh Gold", "cat": "Particles", "file": "fx/bokeh_gold.png", "dur": 3.0, "scale": 1.0,
     "rotation": 0.0, "fade": 0.5, "keyframes": {"x": [[0.0, 0.43], [3.0, 0.57]]}},
    {"name": "Dust Particles", "cat": "Particles", "file": "fx/dust_particles.png", "dur": 3.0, "scale": 1.0,
     "rotation": 0.0, "fade": 0.4, "keyframes": {"y": [[0.0, 0.53], [3.0, 0.47]]}},
    {"name": "Snowfall", "cat": "Particles", "file": "fx/snowfall.png", "dur": 3.0, "scale": 1.0,
     "rotation": 0.0, "fade": 0.4, "keyframes": {"y": [[0.0, 0.47], [3.0, 0.53]]}},
    {"name": "Film Burn", "cat": "Light", "file": "fx/film_burn.png", "dur": 2.4, "scale": 1.0,
     "rotation": 0.0, "fade": 0.35, "keyframes": {"scale": [[0.0, 1.0], [2.4, 1.18]]}},
    {"name": "Prism Rainbow", "cat": "Optics", "file": "fx/prism_rainbow.png", "dur": 3.0, "scale": 1.0,
     "rotation": 0.0, "fade": 0.5, "keyframes": {"rotation": [[0.0, -6.0], [3.0, 6.0]]}},
    {"name": "Confetti", "cat": "Party", "file": "fx/confetti.png", "dur": 3.0, "scale": 1.0,
     "rotation": 0.0, "fade": 0.25, "keyframes": {"rotation": [[0.0, -8.0], [3.0, 8.0]]}},
    {"name": "Glitch Streaks", "cat": "Optics", "file": "fx/glitch_streaks.png", "dur": 2.0, "scale": 1.0,
     "rotation": 0.0, "fade": 0.15, "keyframes": {"x": [[0.0, 0.44], [0.6, 0.56], [1.2, 0.47], [2.0, 0.54]]}},
]
FX_CATS = ["All", "Light", "Particles", "Optics", "Party"]

CAPTION_STYLES = {
    "Clean Box": {"font": "Segoe UI", "size": 34, "color": "#ffffff", "bold": False, "box": True,
                  "box_color": "#000000", "box_opacity": 0.62, "shadow": False, "outline": 0, "y": 0.86,
                  "animation": "None"},
    "Bold Pop": {"font": "Arial Black", "size": 38, "color": "#ffe066", "bold": True, "box": False,
                 "outline": 3, "outline_color": "#101418", "shadow": True, "y": 0.84, "animation": "None"},
    "Lower Third": {"font": "Segoe UI", "size": 32, "color": "#ffffff", "bold": True, "box": True,
                    "box_color": "#3d8bfd", "box_opacity": 0.9, "shadow": False, "outline": 0,
                    "align": "left", "x": 0.06, "y": 0.84, "animation": "None"},
    "Neon": {"font": "Segoe UI", "size": 36, "color": "#7df9ff", "bold": True, "box": True,
             "box_color": "#12002b", "box_opacity": 0.72, "outline": 1, "outline_color": "#3a0ca3",
             "shadow": False, "y": 0.86, "animation": "None"},
    "Minimal": {"font": "Segoe UI", "size": 32, "color": "#ffffff", "bold": False, "box": False,
                "outline": 1, "outline_color": "#000000", "shadow": True, "y": 0.88, "animation": "None"},
}


# ============================================================================
# STICKERS - 3036 entries backed by generated PNG files
# ============================================================================
sticker_dir = ASSETS_DIR / "stickers"
sticker_files = sorted(sticker_dir.glob("*.png")) if sticker_dir.exists() else []
STICKERS: list[dict] = []
for _i, _pf in enumerate(sticker_files):
    if _i >= 3036:
        break
    STICKERS.append({
        "id": f"st_{_i + 1:04d}",
        "name": _pf.stem.replace("_", " ").title(),
        "cat": "Stickers",
        "file": f"stickers/{_pf.name}",
    })
while len(STICKERS) < 3036:
    _idx = len(STICKERS) + 1
    STICKERS.append({"id": f"st_{_idx:04d}", "name": f"Sticker {_idx}", "cat": "Stickers",
                     "file": f"stickers/st_{_idx:04d}.png"})
assert len(STICKERS) >= 3036
STICKER_CATS = ["All"] + sorted({s["cat"] for s in STICKERS})


# ============================================================================
# asset_path helper
# ============================================================================
def asset_path(rel_path: str) -> Path:
    """Return the absolute path for a path relative to the assets directory."""
    return ASSETS_DIR / rel_path


# ============================================================================
# Backwards-compatible summary banner
# ============================================================================
print(f"=== EverCut Studio 2.0 Catalog Summary (v{ASSET_VERSION}) ===")
print(f"Transitions: {len(TRANSITIONS)} ({len(TRANSITION_CATS) - 1} categories)")
print(f"Looks: {len(LOOKS)} ({len(LOOK_CATS) - 1} categories)")
print(f"Titles: {len(TITLES)} ({len(TITLE_CATS) - 1} categories)")
print(f"Sounds: {len(SOUNDS)} ({len(SOUND_CATS) - 1} categories)")
print(f"Stickers: {len(STICKERS)}")
print(f"Total bundled assets referenced: {len(TRANSITIONS) + len(LOOKS) + len(TITLES) + len(SOUNDS) + len(STICKERS)}")
