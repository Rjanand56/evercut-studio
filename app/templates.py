"""Prebuilt template projects for EverCut Studio.

Each template returns a fully-populated project dict ready for
Project.load() or direct use with Project().

Templates are designed to be lightweight (procedural assets only)
and work on the target hardware (3.5 GB RAM, AMD A6-7310 APU).
"""

from __future__ import annotations

import json
from pathlib import Path
from copy import deepcopy

from app import project as proj_mod
from app.project import new_project, _track, new_id, DEFAULT_EFFECTS, DEFAULT_TRANSFORM
from app.catalog import TITLES, SOUNDS, STICKERS, LOOKS, FX_OVERLAYS, TRANSITIONS
from app.config import ASSETS_DIR, DEFAULT_RATIO, RATIO_PRESETS, TEMPLATES_DIR
from app.motion import MOTION_PRESETS


# ---------------------------------------------------------------------------
# Clip-creation helper (builds a plain clip dict — no method calls)
# ---------------------------------------------------------------------------

def _make_clip(**kwargs) -> dict:
    """Build a clip dict using the same schema as Project.make_clip_for_media.

    Accepts any clip-field keyword; unknown keys are stored as-is.
    """
    # Extract known fields with defaults
    media_id = kwargs.get("media_id")
    start = kwargs.get("start", 0.0)
    duration = kwargs.get("duration", 4.0)
    speed = kwargs.get("speed", 1.0)
    reverse = kwargs.get("reverse", False)
    volume = kwargs.get("volume", 1.0)
    muted = kwargs.get("muted", False)
    fade_in = kwargs.get("fade_in", 0.0)
    fade_out = kwargs.get("fade_out", 0.0)
    audio_fx = kwargs.get("audio_fx", "None")
    transform = kwargs.get(
        "transform", {"x": 0.5, "y": 0.5, "scale": 1.0, "rotation": 0.0, "opacity": 1.0}
    )
    effects = kwargs.get("effects", DEFAULT_EFFECTS)
    chroma = kwargs.get("chroma")
    transition_out = kwargs.get("transition_out")
    crop = kwargs.get("crop")
    mask = kwargs.get("mask")
    keyframes = kwargs.get("keyframes")
    blend = kwargs.get("blend")
    text = kwargs.get("text")

    # Build text sub-dict if content was given without a pre-built text dict
    if "content" in kwargs and not text:
        content = kwargs["content"]
        text = {
            "content": content,
            "font": kwargs.get("font", "Segoe UI"),
            "size": kwargs.get("size", 58),
            "color": kwargs.get("color", "#ffffff"),
            "bold": kwargs.get("bold", False),
            "italic": kwargs.get("italic", False),
            "align": kwargs.get("align", "center"),
            "x": kwargs.get("x", 0.5),
            "y": kwargs.get("y", 0.5),
            "box": kwargs.get("box", False),
            "box_color": kwargs.get("box_color", "#000000"),
            "box_opacity": kwargs.get("box_opacity", 0.55),
            "outline": kwargs.get("outline", 0),
            "outline_color": kwargs.get("outline_color", "#000000"),
        }

    clip = {
        "id": new_id("c"),
        "type": "media" if media_id else "text",
        "media_id": media_id,
        "start": float(max(0.0, start)),
        "in": float(max(0.0, 0.0)),
        "duration": float(max(0.05, duration)),
        "speed": float(speed),
        "reverse": bool(reverse),
        "volume": float(volume),
        "muted": bool(muted),
        "fade_in": float(fade_in),
        "fade_out": float(fade_out),
        "audio_fx": audio_fx,
        "transform": transform,
        "effects": effects,
        "chroma": chroma,
        "transition_out": transition_out,
        "crop": crop,
        "mask": mask,
        "keyframes": keyframes,
        "blend": blend,
    }
    if text:
        clip["text"] = text
    # Pass through any extra kwargs not explicitly consumed
    for k, v in kwargs.items():
        if k not in clip and k not in {"media_id", "start", "duration", "speed",
                                        "reverse", "volume", "muted", "fade_in",
                                        "fade_out", "audio_fx", "transform",
                                        "effects", "chroma", "transition_out",
                                        "crop", "mask", "keyframes", "blend",
                                        "content", "font", "size", "color", "bold",
                                        "italic", "align", "x", "y"}:
            clip[k] = v
    return clip


def _add_clip(tracks, kind, media_id=None, start=0.0, duration=4.0, **over):
    """Add a clip to the first matching track kind.

    Parameters
    ----------
    tracks : list[dict]
    kind : str — track kind: "video", "audio", "text", "overlay"
    media_id : str|None — passed through to _make_clip
    start : float
    duration : float
    **over : dict
        Any additional clip fields (font, color, content, etc.)
    """
    # Remove any duplicate media_id from over to avoid conflict
    over.pop("media_id", None)

    for t in tracks:
        if t["kind"] == kind:
            clip = _make_clip(media_id=media_id, start=start, duration=duration, **over)
            t["clips"].append(clip)
            t["clips"].sort(key=lambda c: c["start"])
            return clip

    # create new track if not found
    n = sum(1 for tr in tracks if tr["kind"] == kind) + 1
    new_t = _track(kind, f"{kind.title()} {n}")
    clip = _make_clip(media_id=media_id, start=start, duration=duration, **over)
    new_t["clips"].append(clip)
    tracks.append(new_t)
    return clip


# ---------------------------------------------------------------------------
# Template functions
# ---------------------------------------------------------------------------


def wedding_template() -> dict:
    """Romantic wedding highlight reel ~50 s.

    Tracks: video (main + overlay), text (titles), audio (music + SFX).
    Enhanced with motion graphics: opening crawl, lower thirds, end crawl.
    """
    p = deepcopy(new_project())
    p["name"] = "Wedding Highlights"
    tracks = p["tracks"]

    # Opening title at 0s using catalog title preset
    _add_clip(tracks, "text", start=0.0, duration=5.0,
              content="Our Story", font="Georgia", size=48)

    # Motion graphics: opening crawl (crawl preset)
    # Crawl across the screen over 5 seconds starting at 0s
    _add_clip(tracks, "text", start=0.0, duration=5.0,
              content=MOTION_PRESETS["crawl"]["description"],
              font="Segoe UI", size=48,
              keyframes=MOTION_PRESETS["crawl"]["default_kf"],
              x=0.5, y=0.5,
              box=True, box_color="#000000", box_opacity=0.55)

    # Clip 1: romantic intro
    _add_clip(tracks, "video", start=5.0, duration=8.0)

    # Clip 2: ceremony
    _add_clip(tracks, "video", start=13.0, duration=12.0)

    # Clip 3: first dance
    _add_clip(tracks, "video", start=25.0, duration=10.0)

    # Clip 4: ceremony ending
    _add_clip(tracks, "video", start=35.0, duration=8.0)

    # Title: "Happy Anniversary" at 40s
    _add_clip(tracks, "text", start=40.0, duration=3.0,
              content="Happy Anniversary")

    # Audio: first dance song from catalog
    _add_clip(tracks, "audio", start=5.0, duration=35.0,
              media_id="m_wedding_song")

    # SFX at key moments
    _add_clip(tracks, "audio", start=8.0, duration=0.5,
              media_id="m_splash")
    _add_clip(tracks, "audio", start=28.0, duration=0.5,
              media_id="m_chime")
    _add_clip(tracks, "audio", start=38.0, duration=0.5,
              media_id="m_applause")

    # Transition between major clips
    if len(tracks[0]["clips"]) >= 2:
        tracks[0]["clips"][1]["transition_out"] = {"name": "Fade", "duration": 0.8}

    return p


def travel_template() -> dict:
    """Adventure travel montage ~60 s.

    Tracks: video (main + overlay), text (locations), audio (action music).
    Enhanced with motion graphics: spin title at key locations, pop lower thirds.
    """
    p = deepcopy(new_project())
    p["name"] = "Travel Montage"
    tracks = p["tracks"]

    # Opening title
    _add_clip(tracks, "text", start=0.0, duration=4.0,
              content="Wanderlust")

    # Motion graphics: spin title at 4s (at departure)
    _add_clip(tracks, "text", start=4.0, duration=3.0,
              content=MOTION_PRESETS["spin"]["description"],
              font="Segoe UI", size=40,
              keyframes=MOTION_PRESETS["spin"]["default_kf"],
              x=0.5, y=0.5,
              box=True, box_color="#000000", box_opacity=0.55)

    # Clip 1: airport departure
    _add_clip(tracks, "video", start=4.0, duration=7.0)

    # Clip 2: scenic drive
    _add_clip(tracks, "video", start=11.0, duration=9.0)

    # Clip 3: city exploration
    _add_clip(tracks, "video", start=20.0, duration=10.0)

    # Clip 4: mountain hike
    _add_clip(tracks, "video", start=30.0, duration=12.0)

    # Clip 5: sunset return
    _add_clip(tracks, "video", start=42.0, duration=10.0)

    # Location titles using catalog titles
    _add_clip(tracks, "text", start=11.0, duration=2.0,
              content="Paris, France")
    _add_clip(tracks, "text", start=20.0, duration=2.0,
              content="Rome, Italy")
    _add_clip(tracks, "text", start=30.0, duration=2.0,
              content="Interlaken, CH")
    _add_clip(tracks, "text", start=42.0, duration=2.0,
              content="Barcelona, ES")

    # Action music bed from catalog
    _add_clip(tracks, "audio", start=0.0, duration=55.0,
              media_id="m_action_travel")

    # Motion graphics: pop title at end
    _add_clip(tracks, "text", start=52.0, duration=4.0,
              content=MOTION_PRESETS["pop"]["description"],
              font="Segoe UI", size=48, bold=True,
              color="#ffe066",
              keyframes=MOTION_PRESETS["pop"]["default_kf"],
              x=0.5, y=0.5,
              box=True, box_color="#000000", box_opacity=0.55)

    # Transition - use wipe transitions
    for i, tr in enumerate(tracks[0]["clips"][:-1]):
        tr["transition_out"] = {"name": "Slide Right", "duration": 0.5}

    return p


def social_media_template(ratio: str = "16:9 (1280x720)") -> dict:
    """Quick social-media clip ~30 s for Instagram/TikTok.

    Parameters
    ----------
    ratio : str
        Ratio preset key from RATIO_PRESETS (e.g. "16:9 (1280x720)",
        "9:16 Vertical (720x1280)", etc.). Defaults to "16:9 (1280x720)".
    """
    w, h = RATIO_PRESETS[ratio]
    p = deepcopy(new_project(name="Social Clip"))
    p["settings"]["width"] = w
    p["settings"]["height"] = h

    tracks = p["tracks"]

    # Title: hook at 0s
    _add_clip(tracks, "text", start=0.0, duration=3.0,
              content="Watch Next!", font="Arial Black",
              size=int(h * 0.06), color="#ffffff", bold=True,
              box=True, box_color="#000000", box_opacity=0.7)

    # Motion graphics: pop title at 0s
    _add_clip(tracks, "text", start=0.0, duration=3.0,
              content=MOTION_PRESETS["pop"]["description"],
              font="Segoe UI", size=int(h * 0.05), color="#ff6b6b",
              keyframes=MOTION_PRESETS["pop"]["default_kf"],
              x=0.5, y=0.5,
              box=True, box_color="#000000", box_opacity=0.7)

    # Media clip
    _add_clip(tracks, "video", start=3.0, duration=20.0)

    # Lower third at 18s
    _add_clip(tracks, "text", start=18.0, duration=3.0,
              content="— Creator Name —", font="Segoe UI",
              size=int(h * 0.04), color="#ffffff", align="left",
              x=0.05, y=0.85)

    # Motion graphics: spin lower third at 18s
    _add_clip(tracks, "text", start=18.0, duration=3.0,
              content=MOTION_PRESETS["spin"]["description"],
              font="Segoe UI", size=int(h * 0.04), color="#ffffff", align="left",
              x=0.05, y=0.85,
              keyframes=MOTION_PRESETS["spin"]["default_kf"],
              box=True, box_color="#000000", box_opacity=0.7)

    # Music bed from catalog
    _add_clip(tracks, "audio", start=0.0, duration=28.0,
              media_id="m_upbeat_pulse")

    # Transition
    if len(tracks[0]["clips"]) > 1:
        tracks[0]["clips"][1]["transition_out"] = {"name": "Fade", "duration": 0.3}

    return p


def family_template() -> dict:
    """Family slideshow ~45 s with photos + titles + music.

    Designed for the 'New from Template → Family' use case.
    Enhanced with motion graphics: opening crawl, chapter pops, end fade.
    """
    p = deepcopy(new_project(name="Family Slideshow"))
    tracks = p["tracks"]

    # Intro title
    _add_clip(tracks, "text", start=0.0, duration=5.0,
              content="Our Family Album", font="Georgia", size=48)

    # Motion graphics: opening crawl at 0s
    _add_clip(tracks, "text", start=0.0, duration=5.0,
              content=MOTION_PRESETS["crawl"]["description"],
              font="Segoe UI", size=48,
              keyframes=MOTION_PRESETS["crawl"]["default_kf"],
              x=0.5, y=0.5,
              box=True, box_color="#000000", box_opacity=0.55)

    # Photo/video clips spaced across the timeline
    for idx, (lbl, dur) in enumerate([
        ("Baby", 4.0), ("First Steps", 5.0),
        ("School Day", 4.0), ("Graduation", 5.0),
        ("Wedding", 4.0), ("New Baby", 5.0),
    ]):
        start = idx * 6.0 + 5.0
        _add_clip(tracks, "video", start=start, duration=dur,
                  media_id=None)  # placeholder; user replaces with own media

    # Title cards between sections with motion
    _add_clip(tracks, "text", start=5.0, duration=2.0,
              content="Chapter 1",
              keyframes=MOTION_PRESETS["pop"]["default_kf"],
              font="Segoe UI", size=36,
              color="#ffffff", box=True, box_color="#3d8bfd", box_opacity=0.6)

    _add_clip(tracks, "text", start=15.0, duration=2.0,
              content="Chapter 2",
              keyframes=MOTION_PRESETS["pop"]["default_kf"],
              font="Segoe UI", size=36,
              color="#ffffff", box=True, box_color="#3d8bfd", box_opacity=0.6)

    _add_clip(tracks, "text", start=25.0, duration=2.0,
              content="Chapter 3",
              keyframes=MOTION_PRESETS["pop"]["default_kf"],
              font="Segoe UI", size=36,
              color="#ffffff", box=True, box_color="#3d8bfd", box_opacity=0.6)

    _add_clip(tracks, "text", start=35.0, duration=2.0,
              content="Chapter 4",
              keyframes=MOTION_PRESETS["pop"]["default_kf"],
              font="Segoe UI", size=36,
              color="#ffffff", box=True, box_color="#3d8bfd", box_opacity=0.6)

    # Audio: sentimental music bed from catalog
    _add_clip(tracks, "audio", start=0.0, duration=40.0,
              media_id="m_cinematic_rise")

    # Fade transitions between all video clips
    for tr in tracks[0]["clips"]:
        tr["fade_out"] = 0.2
        tr["fade_in"] = 0.2

    # Motion graphics: end crawl at 42s
    _add_clip(tracks, "text", start=42.0, duration=3.0,
              content=MOTION_PRESETS["crawl"]["description"],
              font="Segoe UI", size=40,
              keyframes=MOTION_PRESETS["crawl"]["default_kf"],
              x=0.5, y=0.5,
              box=True, box_color="#000000", box_opacity=0.55)

    # End title
    _add_clip(tracks, "text", start=42.0, duration=3.0,
              content="Made with EverCut Studio", font="Segoe UI", size=38,
              color="#ffffff", box=True, box_color="#3d8bfd")

    return p


# ---------------------------------------------------------------------------
# Template factory
# ---------------------------------------------------------------------------

_TEMPLATES: dict[str, callable] = {
    "wedding": wedding_template,
    "travel": travel_template,
    "social": social_media_template,
    "family": family_template,
}


def _file_templates() -> dict[str, Path]:
    """User-saved project templates living in projects/templates/*.evercut."""
    out: dict[str, Path] = {}
    try:
        if TEMPLATES_DIR.is_dir():
            for p in sorted(TEMPLATES_DIR.glob("*.evercut")):
                out[p.stem] = p
    except Exception:
        pass
    return out


def list_templates() -> list[str]:
    """Return template names available for 'File → New from Template'.

    Includes the built-in code templates plus any user projects saved with
    *Save Project As Template* into projects/templates/.
    """
    return sorted(set(_TEMPLATES.keys()) | set(_file_templates().keys()))


def make_template(name: str, **over) -> dict:
    """Build a template project by name.

    Additional ``over`` kwargs are passed to the template function
    (e.g. ``ratio="4:3"`` for the social template).  Saved file templates
    are loaded from projects/templates/<name>.evercut.
    """
    if name in _TEMPLATES:
        return _TEMPLATES[name](**over)
    files = _file_templates()
    if name in files:
        data = json.loads(files[name].read_text(encoding="utf-8"))
        if isinstance(data, dict) and "settings" in data:
            return data
        raise ValueError(f"Template file '{name}' is not a valid EverCut project")
    raise ValueError(f"Unknown template '{name}'. Available: {list_templates()}")


# ---------------------------------------------------------------------------
# Manifest / asset integration
# ---------------------------------------------------------------------------

def _ensure_templates_dir(ROOT: Path) -> Path:
    """Create and return the templates project directory."""
    d = ROOT / "projects" / "templates"
    d.mkdir(parents=True, exist_ok=True)
    return d


def write_template_examples(ROOT: Path) -> None:
    """Write out .evercut example files for each template (one per template).

    These are procedural — no stock media embedded — so the files are tiny.
    """
    tdir = _ensure_templates_dir(ROOT)
    for name in _TEMPLATES.keys():
        p = make_template(name)
        out = tdir / f"{name}.evercut"
        out.write_text(json.dumps(p, indent=1), encoding="utf-8")
    # also write an index
    idx = tdir / "README.txt"
    idx.write_text(
        "EverCut Template Projects\n"
        "========================\n"
        "Each .evercut file is a complete project you can open and edit.\n"
        "Run `python -m app.assetgen` to regenerate bundled assets.\n"
        f"\nAvailable templates: {', '.join(list_templates())}",
        encoding="utf-8",
    )