"""Global configuration, paths and theme for EverCut Studio."""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

APP_NAME = "EverCut Studio"
APP_VERSION = "2.0.0"

ROOT = Path(__file__).resolve().parent.parent
APP_DIR = ROOT / "app"
ASSETS_DIR = ROOT / "assets"
CACHE_DIR = ROOT / ".cache"
FONT_CACHE_DIR = CACHE_DIR / "fonts"
TMP_DIR = CACHE_DIR / "tmp"
THUMB_DIR = CACHE_DIR / "thumbs"
PROJECTS_DIR = ROOT / "projects"
EXPORTS_DIR = ROOT / "exports"
PREVIEW_CACHE = CACHE_DIR / "preview" / "preview.mp4"
VOICE_DIR = ROOT / "projects" / "voiceovers"
TEMPLATES_DIR = ROOT / "projects" / "templates"
LUT_DIR = ASSETS_DIR / "luts"
FX_DIR = ASSETS_DIR / "fx"
MASK_DIR = ASSETS_DIR / "masks"
FRAME_DIR = CACHE_DIR / "frames"
MG_WORK_DIR = CACHE_DIR / "motion" / "textwork"
STORE_DIR = PROJECTS_DIR / "downloads"
MUSIC_DIR = PROJECTS_DIR / "ai_music"
SFX_DIR = PROJECTS_DIR / "ai_sfx"
SETTINGS_FILE = CACHE_DIR / "settings.json"

AI_VIDEO_DIR = PROJECTS_DIR / "ai_video"

for _d in (CACHE_DIR, FONT_CACHE_DIR, TMP_DIR, THUMB_DIR, PROJECTS_DIR, EXPORTS_DIR, PREVIEW_CACHE.parent,
           VOICE_DIR, TEMPLATES_DIR, FRAME_DIR, MG_WORK_DIR, STORE_DIR, MUSIC_DIR, SFX_DIR, AI_VIDEO_DIR):
    _d.mkdir(parents=True, exist_ok=True)

# AI / local agent settings (defaults — the live values live in .cache/settings.json
# and can be changed from Software Settings inside the app)
AI_WHISPER_MODEL = os.environ.get("EVERCUT_WHISPER_MODEL", "tiny")
AI_WHISPER_THREADS = int(os.environ.get("EVERCUT_WHISPER_THREADS", "4"))
AI_TTS_VOICE = os.environ.get("EVERCUT_TTS_VOICE", "Microsoft Zira Desktop")
MCP_HOST = os.environ.get("EVERCUT_MCP_HOST", "127.0.0.1")
MCP_PORT = int(os.environ.get("EVERCUT_MCP_PORT", "8765"))
MCP_TOKEN = os.environ.get("EVERCUT_MCP_TOKEN", "")

FFMPEG = shutil.which("ffmpeg") or "ffmpeg"
FFPROBE = shutil.which("ffprobe") or "ffprobe"

# ---------------------------------------------------------------------------
# Theme (original dark UI, inspired by the layout of modern desktop editors)
# ---------------------------------------------------------------------------
COLORS = {
    # Filmora-style palette: near-black surfaces, teal accent, muted grey text
    "bg": "#111214",
    "header": "#18191c",
    "panel": "#1b1c20",
    "panel2": "#232529",
    "panel3": "#2c2f35",
    "border": "#2e3138",
    "text": "#e6e8ec",
    "muted": "#8b919c",
    "accent": "#45b7f0",
    "accent_hover": "#8fd8ff",
    "accent_ink": "#052a42",
    "accent2": "#f0b429",
    "good": "#35c27a",
    "danger": "#ef5350",
    "ruler": "#1e2024",
    "ruler_text": "#b9c0cc",
    "track_bg": "#18191c",
    "track_bg2": "#1c1e22",
    "playhead": "#ff5a5f",
    "select": "#45b7f0",
    "button": "#2a2d33",
    "button_hover": "#353941",
    # clip fills
    "clip_video": "#2b6cb0",
    "clip_overlay": "#4f83cc",
    "clip_image": "#7c5cc4",
    "clip_text": "#b07a2a",
    "clip_audio": "#2e9e63",
    "clip_border": "#0e1014",
    "transition": "#ffd166",
}

# ---------------------------------------------------------------------------
# Fonts: only Windows system fonts (no third-party font files redistributed)
# ---------------------------------------------------------------------------
WIN_FONTS = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"

# display name -> (regular, bold, italic, bold-italic)
FONT_DEFS: dict[str, tuple[str, str, str, str]] = {
    "Segoe UI": ("segoeui.ttf", "segoeuib.ttf", "segoeuii.ttf", "segoeuiz.ttf"),
    "Segoe UI Semibold": ("seguisb.ttf", "seguisb.ttf", "seguisb.ttf", "seguisb.ttf"),
    "Arial": ("arial.ttf", "arialbd.ttf", "ariali.ttf", "arialbi.ttf"),
    "Arial Black": ("ariblk.ttf", "ariblk.ttf", "ariblk.ttf", "ariblk.ttf"),
    "Impact": ("impact.ttf", "impact.ttf", "impact.ttf", "impact.ttf"),
    "Georgia": ("georgia.ttf", "georgiab.ttf", "georgiai.ttf", "georgiaz.ttf"),
    "Times New Roman": ("times.ttf", "timesbd.ttf", "timesi.ttf", "timesbi.ttf"),
    "Courier New": ("cour.ttf", "courbd.ttf", "couri.ttf", "courbi.ttf"),
    "Consolas": ("consola.ttf", "consolab.ttf", "consolai.ttf", "consolaz.ttf"),
    "Verdana": ("verdana.ttf", "verdanab.ttf", "verdanai.ttf", "verdanaz.ttf"),
    "Tahoma": ("tahoma.ttf", "tahomabd.ttf", "tahoma.ttf", "tahomabd.ttf"),
    "Trebuchet MS": ("trebuc.ttf", "trebucbd.ttf", "trebucit.ttf", "trebucbi.ttf"),
    "Comic Sans MS": ("comic.ttf", "comicbd.ttf", "comici.ttf", "comicz.ttf"),
    "Bahnschrift": ("bahnschrift.ttf", "bahnschrift.ttf", "bahnschrift.ttf", "bahnschrift.ttf"),
    "Segoe Script": ("segoesc.ttf", "segoesc.ttf", "segoesc.ttf", "segoesc.ttf"),
    "Segoe Print": ("segoepr.ttf", "segoepr.ttf", "segoepr.ttf", "segoepr.ttf"),
    "Gabriola": ("gabriola.ttf", "gabriola.ttf", "gabriola.ttf", "gabriola.ttf"),
    "Rockwell": ("rockwell.ttf", "rockwellb.ttf", "rockwelli.ttf", "rockwellbi.ttf"),
    "Franklin Gothic": ("framd.ttf", "framd.ttf", "framdit.ttf", "framdit.ttf"),
    "Palatino Linotype": ("pala.ttf", "palab.ttf", "palai.ttf", "palabi.ttf"),
    "Candara": ("candara.ttf", "candarab.ttf", "candarai.ttf", "candarab.ttf"),
    "Calibri": ("calibri.ttf", "calibrib.ttf", "calibrii.ttf", "calibriz.ttf"),
    "Corbel": ("corbel.ttf", "corbelb.ttf", "corbeli.ttf", "corbelz.ttf"),
    "Constantia": ("constan.ttf", "constanb.ttf", "constanti.ttf", "constanz.ttf"),
    "Lucida Console": ("lucon.ttf", "lucon.ttf", "lucon.ttf", "lucon.ttf"),
    "Nirmala UI": ("nirmala.ttf", "nirmalab.ttf", "nirmala.ttf", "nirmalab.ttf"),
    "Lucida Sans": ("l_10646.ttf", "l_10646.ttf", "l_10646.ttf", "l_10646.ttf"),
}


def _available_fonts() -> dict[str, tuple[str, str, str, str]]:
    out = {}
    for name, files in FONT_DEFS.items():
        fixed = tuple(f if (WIN_FONTS / f).is_file() else files[0] for f in files)
        if (WIN_FONTS / fixed[0]).is_file():
            out[name] = fixed  # type: ignore[assignment]
    return out


FONTS = _available_fonts()
FONT_NAMES = list(FONTS.keys()) or ["Segoe UI"]


def resolve_font(name: str, bold: bool = False, italic: bool = False) -> Path:
    """Return the absolute path of the closest available Windows font file."""
    files = FONTS.get(name) or FONTS.get("Segoe UI") or next(iter(FONTS.values()), None)
    if files is None:
        # Last-resort scan of the Windows font directory
        for cand in ("segoeui.ttf", "arial.ttf", "tahoma.ttf"):
            p = WIN_FONTS / cand
            if p.is_file():
                return p
        raise FileNotFoundError("No usable system font found")
    idx = (1 if bold else 0) + (2 if italic else 0)
    return WIN_FONTS / files[idx]


# ---------------------------------------------------------------------------
# Project ratio presets (width, height)
# ---------------------------------------------------------------------------
RATIO_PRESETS = {
    "16:9 (1280x720)": (1280, 720),
    "16:9 Full HD (1920x1080)": (1920, 1080),
    "9:16 Vertical (720x1280)": (720, 1280),
    "1:1 Square (720x720)": (720, 720),
    "4:5 Portrait (720x900)": (720, 900),
    "4:3 Classic (960x720)": (960, 720),
}
DEFAULT_RATIO = "16:9 (1280x720)"

DEFAULT_EFFECTS = {
    "look": "Original",
    "brightness": 0.0,
    "contrast": 1.0,
    "saturation": 1.0,
    "temperature": 0.0,
    "tint": 0.0,
    "blur": 0.0,
    "sharpen": 0.0,
    "vignette": 0.0,
    "grain": 0.0,
    "lut": None,
}

DEFAULT_TRANSFORM = {"x": 0.5, "y": 0.5, "scale": 1.0, "rotation": 0.0, "opacity": 1.0}
DEFAULT_MASK = {"shape": "None", "x": 0.5, "y": 0.5, "size": 0.72, "feather": 0.12}
MASK_SHAPES = ["None", "Circle", "Ellipse", "Rounded", "Star", "Heart", "Linear Left", "Linear Right"]
KEYFRAME_PROPS = ["x", "y", "scale", "rotation"]
BLEND_MODES = ["Normal", "Screen", "Add", "Multiply", "Overlay"]
