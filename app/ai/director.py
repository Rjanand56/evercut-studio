"""Creative assist director for EverCut Studio.

AI-driven features:
- Auto captions (speech-to-text)
- Storyboard from brief (text prompt → project clips)
- Smart cut (scene-aware trimming)
- Highlight reel generation
- Color match / LUT recommendation
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ..ai.analysis import (
    detect_scenes,
    build_highlight_reel,
    generate_auto_captions,
    recommend_lut,
    detect_beat_times,
)
from ..ai.speech import write_srt
from ..config import APP_NAME, ASSETS_DIR


# ---------------------------------------------------------------------------
# Storyboard from brief (text prompt → structured project clips)
# ---------------------------------------------------------------------------

_BRIEF_KEYWORDS: Dict[str, Dict[str, Any]] = {
    "wedding": {
        "scene_themes": ["ceremony", "vows", "first_dance", "exit"],
        "music_style": "sentimental piano",
        "target_duration": 60,
    },
    "travel": {
        "scene_themes": ["departure", "scenic", "exploration", "return"],
        "music_style": "upbeat folk",
        "target_duration": 90,
    },
    "social": {
        "scene_themes": ["hook", "product", "call_to_action", "outro"],
        "music_style": " energetic pop",
        "target_duration": 30,
    },
    "family": {
        "scene_themes": ["intro", "milestone1", "milestone2", "conclusion"],
        "music_style": "cinematic rise",
        "target_duration": 60,
    },
}


def storyboard_from_brief(
    brief: str,
    width: int = 1280,
    height: int = 720,
    fps: int = 30,
) -> dict:
    """Generate a prebuilt project structure from a natural-language brief.

    Parameters
    ----------
    brief : str
        User prompt describing the desired video (e.g. "wedding highlight reel",
        "travel montage", "social media ad", "family slideshow").
    width : int
        Project width in pixels.
    height : int
        Project height in pixels.
    fps : int
        Frames per second.

    Returns
    -------
    dict
        A complete EverCut project dict ready for ``Project()`` or ``load()``.
    """
    brief_lower = brief.lower()

    # Match brief to a known template type
    template_key: Optional[str] = None
    for key in _BRIEF_KEYWORDS:
        if key in brief_lower:
            template_key = key
            break

    if template_key is None:
        # Default to "social" style
        template_key = "social"

    kwargs = _BRIEF_KEYWORDS[template_key]

    # Build a project using the template engine
    from .. import templates
    p = templates.make_template(template_key)

    # Override dimensions and FPS
    p["settings"]["width"] = width
    p["settings"]["height"] = height
    p["settings"]["fps_num"] = fps
    p["settings"]["fps_den"] = 1

    # Inject a title card at the top with the brief summary
    from ..project import new_id
    summary_clip = {
        "id": new_id("c"),
        "type": "text",
        "media_id": None,
        "start": 0.0,
        "in": 0.0,
        "duration": 5.0,
        "speed": 1.0,
        "volume": 1.0,
        "muted": False,
        "fade_in": 0.5,
        "fade_out": 0.5,
        "audio_fx": "None",
        "transform": {"x": 0.5, "y": 0.5, "scale": 1.0, "rotation": 0.0, "opacity": 1.0},
        "effects": [],
        "chroma": None,
        "transition_out": None,
        "crop": None,
        "mask": None,
        "keyframes": None,
        "blend": None,
        "text": {
            "content": f"Brief: {brief}",
            "font": "Segoe UI",
            "size": 42,
            "color": "#ffffff",
            "bold": True,
            "italic": False,
            "align": "center",
            "x": 0.5,
            "y": 0.5,
            "box": True,
            "box_color": "#3d8bfd",
            "box_opacity": 0.85,
            "outline": 2,
            "outline_color": "#000000",
        },
    }
    # Insert as the first text clip on the text track
    if p["tracks"]:
        # Find a text track or create one
        text_track = next((t for t in p["tracks"] if t["kind"] == "text"), None)
        if text_track is None:
            text_track = {"id": new_id("t"), "kind": "text", "name": "Text 1", "clips": []}
            p["tracks"].append(text_track)
        text_track["clips"].append(summary_clip)
        text_track["clips"].sort(key=lambda c: c["start"])

    # Add a music bed based on the template's music style
    from .. import catalog
    # Sounds have: name, cat, file, dur, icon — use "file" as the media_id reference
    music_entry = next(
        (s for s in catalog.SOUNDS if s.get("cat") == "Music"),
        None,
    )
    music_id = music_entry["file"] if music_entry else None
    if music_id:
        # Find first audio track and attach music bed
        audio_track = next((t for t in p["tracks"] if t["kind"] == "audio"), None)
        if audio_track is None:
            from ..project import _track
            audio_track = {"id": new_id("t"), "kind": "audio", "name": "Audio 1", "clips": []}
            p["tracks"].append(audio_track)
        # Append a music bed clip covering most of the timeline
        # Estimate duration from template
        audio_clip = {
            "id": new_id("c"),
            "type": "media",
            "media_id": music_id,
            "start": 0.0,
            "in": 0.0,
            "duration": kwargs["target_duration"],
            "speed": 1.0,
            "volume": 0.7,
            "muted": False,
            "fade_in": 0.5,
            "fade_out": 0.5,
            "audio_fx": "None",
            "transform": {"x": 0.5, "y": 0.5, "scale": 1.0, "rotation": 0.0, "opacity": 1.0},
            "effects": [],
            "chroma": None,
            "transition_out": None,
            "crop": None,
            "mask": None,
            "keyframes": None,
            "blend": None,
        }
        audio_track["clips"].append(audio_clip)

    # Add scene-delineation text markers
    if template_key in ("wedding", "travel", "family"):
        scene_themes = kwargs["scene_themes"]
        text_track = next((t for t in p["tracks"] if t["kind"] == "text"), None)
        if text_track is None:
            from ..project import _track
            text_track = {"id": new_id("t"), "kind": "text", "name": "Text 1", "clips": []}
            p["tracks"].append(text_track)
        for i, theme in enumerate(scene_themes):
            start = (i + 1) * 8.0  # 8s spacing
            marker_clip = {
                "id": new_id("c"),
                "type": "text",
                "media_id": None,
                "start": start,
                "in": 0.0,
                "duration": 2.0,
                "speed": 1.0,
                "volume": 1.0,
                "muted": False,
                "fade_in": 0.3,
                "fade_out": 0.3,
                "audio_fx": "None",
                "transform": {"x": 0.5, "y": 0.5, "scale": 1.0, "rotation": 0.0, "opacity": 1.0},
                "effects": [],
                "chroma": None,
                "transition_out": None,
                "crop": None,
                "mask": None,
                "keyframes": None,
                "blend": None,
                "text": {
                    "content": theme.title(),
                    "font": "Segoe UI",
                    "size": 36,
                    "color": "#ffe066",
                    "bold": False,
                    "italic": False,
                    "align": "center",
                    "x": 0.5,
                    "y": 0.15 + i * 0.12,
                    "box": False,
                    "box_color": "#000000",
                    "box_opacity": 0.0,
                    "outline": 0,
                    "outline_color": "#000000",
                },
            }
            text_track["clips"].append(marker_clip)

    return p


# ---------------------------------------------------------------------------
# Smart cut (scene-aware trimming of a source video into a project)
# ---------------------------------------------------------------------------

def smart_cut(
    source_video: Path,
    target_duration: float = 60.0,
    scene_threshold: float = 25.0,
    min_scene_len: float = 1.0,
) -> dict:
    """Produce a smart-cut project from a single source video.

    Detects scenes, ranks them by duration/energy, and returns a clip list
    that fits within *target_duration*.

    Returns a project-dict-compatible structure with clips ordered by
    perceived importance.
    """
    # Detect scenes
    scenes = detect_scenes(source_video, threshold=scene_threshold, min_scene_len=min_scene_len)

    # Sort scenes by duration (longer first), then by "importance" heuristic
    scored: List[Tuple[float, float, dict]] = []  # (duration, start, clip_dict)
    for s_start, s_end in scenes:
        dur = s_end - s_start
        # Simple importance: longer scenes + scenes near start/get higher score
        importance = dur * (1.0 if s_start < 30.0 else 0.7)
        scored.append((importance, s_start, {"start": s_start, "duration": dur}))

    # Sort descending by importance score
    scored.sort(key=lambda x: x[0], reverse=True)

    # Build clip list filling up to target_duration
    clips: List[dict] = []
    accumulated = 0.0
    for _importance, s_start, s_info in scored:
        if accumulated >= target_duration:
            break
        clip_len = min(s_info["duration"], target_duration - accumulated)
        clip = {
            "id": None,  # assigned by Project
            "type": "media",
            "media_id": None,
            "start": s_start,
            "in": 0.0,
            "duration": clip_len,
            "speed": 1.0,
            "volume": 1.0,
            "muted": False,
            "fade_in": 0.2,
            "fade_out": 0.2,
            "audio_fx": "None",
            "transform": {"x": 0.5, "y": 0.5, "scale": 1.0, "rotation": 0.0, "opacity": 1.0},
            "effects": [],
            "chroma": None,
            "transition_out": None,
            "crop": None,
            "mask": None,
            "keyframes": None,
            "blend": None,
        }
        clips.append(clip)
        accumulated += clip_len

    return {
        "source_video": str(source_video),
        "scenes": scenes,
        "smart_clips": clips,
        "target_duration": target_duration,
        "accumulated_duration": accumulated,
    }


# ---------------------------------------------------------------------------
# Highlight reel (auto-generated from source + optional audio)
# ---------------------------------------------------------------------------

def make_highlight_reel(
    source_video: Path,
    target_duration: float = 60.0,
    style: str = "teal_orange",
    with_captions: bool = True,
) -> dict:
    """Generate a highlight reel project from a source video.

    Combines scene detection, optional beat-aware selection, LUT application,
    and auto-caption generation into one structured output.

    Parameters
    ----------
    source_video : Path
        Path to the source video file.
    target_duration : float
        Desired highlight reel length in seconds.
    style : str
        LUT style name (see ``recommend_lut``).
    with_captions : bool
        Whether to generate auto captions via faster-whisper.

    Returns
    -------
    dict
        Full project structure ready for EverCut to open and edit.
    """
    # 1. Scene detection
    scenes = detect_scenes(source_video, threshold=25.0, min_scene_len=1.0)

    # 2. Build highlight reel clip list
    highlight = build_highlight_reel(source_video, scenes, duration=target_duration)

    # 3. Recommend LUT
    lut_name = recommend_lut(source_video, style=style)

    # 4. Optional auto-caption generation
    captions: List[Tuple[float, float, str]] = []
    if with_captions:
        try:
            captions, _ = generate_auto_captions(source_video)
        except Exception as e:
            # Non-fatal: captions optional
            print(f"[warn] Auto-caption generation failed: {e}")

    # 5. Write SRT if captions available
    srt_path: Optional[Path] = None
    if captions:
        # Use the first clip's ID as base for SRT name; fallback to source stem
        srt_path = source_video.with_name(source_video.stem + ".srt")
        try:
            write_srt(str(source_video.stem), captions)  # simplified
            # Actually write to the proper path
            from ..ai.speech import write_srt as write_srt_fn
            srt_path = write_srt_fn(
                clip_id=source_video.stem,
                segments=captions,
            )
        except Exception:
            srt_path = None

    # 6. Assemble the final project dict
    from ..project import new_project, _track, new_id, DEFAULT_EFFECTS, DEFAULT_TRANSFORM
    from .. import catalog

    p = deepcopy(new_project())
    p["settings"]["width"] = 1280
    p["settings"]["height"] = 720
    p["settings"]["fps_num"] = 30
    p["settings"]["fps_den"] = 1

    tracks = p["tracks"]

    # Add highlight clips to the video track
    for i, clip_data in enumerate(highlight["highlight_clips"]):
        # Ensure we have a video track
        video_track = next((t for t in tracks if t["kind"] == "video"), None)
        if video_track is None:
            video_track = {"id": new_id("t"), "kind": "video", "name": "Main Video", "clips": []}
            tracks.append(video_track)

        clip = {
            "id": new_id("c"),
            "type": "media",
            "media_id": None,
            "start": clip_data["start"],
            "in": 0.0,
            "duration": clip_data["duration"],
            "speed": clip_data.get("speed", 1.0),
            "volume": 1.0,
            "muted": False,
            "fade_in": clip_data.get("fade_in", 0.2),
            "fade_out": clip_data.get("fade_out", 0.2),
            "audio_fx": clip_data.get("audio_fx", "None"),
            "transform": clip_data.get("transform", DEFAULT_TRANSFORM),
            "effects": clip_data.get("effects", DEFAULT_EFFECTS),
            "chroma": clip_data.get("chroma"),
            "transition_out": clip_data.get("transition_out"),
            "crop": clip_data.get("crop"),
            "mask": clip_data.get("mask"),
            "keyframes": clip_data.get("keyframes"),
            "blend": clip_data.get("blend"),
            "text": clip_data.get("text"),
        }
        video_track["clips"].append(clip)

    # Add a music bed if the source has notable audio energy
    audio_track = next((t for t in tracks if t["kind"] == "audio"), None)
    if audio_track is None:
        audio_track = {"id": new_id("t"), "kind": "audio", "name": "Audio 1", "clips": []}
        tracks.append(audio_track)

    # Add a music bed clip covering the target duration
    music_clip = {
        "id": new_id("c"),
        "type": "media",
        "media_id": None,
        "start": 0.0,
        "in": 0.0,
        "duration": target_duration,
        "speed": 1.0,
        "volume": 0.6,
        "muted": False,
        "fade_in": 0.5,
        "fade_out": 0.5,
        "audio_fx": "None",
        "transform": DEFAULT_TRANSFORM,
        "effects": DEFAULT_EFFECTS,
        "chroma": None,
        "transition_out": None,
        "crop": None,
        "mask": None,
        "keyframes": None,
        "blend": None,
    }
    audio_track["clips"].append(music_clip)

    # Optionally add caption text clips
    if with_captions and captions:
        text_track = next((t for t in tracks if t["kind"] == "text"), None)
        if text_track is None:
            text_track = {"id": new_id("t"), "kind": "text", "name": "Captions", "clips": []}
            tracks.append(text_track)

        for seg_idx, (start, end, text) in enumerate(captions[:10]):  # limit to first 10 segments
            cap_clip = {
                "id": new_id("c"),
                "type": "text",
                "media_id": None,
                "start": start,
                "in": 0.0,
                "duration": end - start,
                "speed": 1.0,
                "volume": 1.0,
                "muted": False,
                "fade_in": 0.3,
                "fade_out": 0.3,
                "audio_fx": "None",
                "transform": DEFAULT_TRANSFORM,
                "effects": DEFAULT_EFFECTS,
                "chroma": None,
                "transition_out": None,
                "crop": None,
                "mask": None,
                "keyframes": None,
                "blend": None,
                "text": {
                    "content": text,
                    "font": "Segoe UI",
                    "size": 24,
                    "color": "#ffffff",
                    "bold": False,
                    "italic": False,
                    "align": "center",
                    "x": 0.5,
                    "y": 0.85 + seg_idx * 0.05,
                    "box": True,
                    "box_color": "#000000",
                    "box_opacity": 0.6,
                    "outline": 1,
                    "outline_color": "#000000",
                },
            }
            text_track["clips"].append(cap_clip)

    # Attach LUT note to the first video clip if available
    if highlight["highlight_clips"]:
        highlight["highlight_clips"][0]["lut"] = lut_name

    # Append metadata at the project level
    p["metadata"] = {
        "director": "AI",
        "highlight_style": lut_name,
        "target_duration": target_duration,
        "source_video": str(source_video),
        "auto_captions": bool(captions),
        "srt_path": str(srt_path) if srt_path else None,
        "scene_count": len(scenes),
    }

    return p
