"""Project data model and timeline editing helpers (pure Python, no Tk)."""
from __future__ import annotations

import copy
import json
import time
import uuid
from pathlib import Path

from .config import DEFAULT_EFFECTS, DEFAULT_RATIO, DEFAULT_TRANSFORM, RATIO_PRESETS

PROJECT_EXT = ".evercut"
LEGACY_EXTS = (".cfproj",)
APP_TAG = "EverCut Studio"
EPS = 0.01


def new_id(prefix: str = "id") -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}"


def kf_points(points) -> list[list[float]]:
    """Normalise keyframe points to a sorted list of [time, value] (seconds)."""
    out: list[list[float]] = []
    for p in points or []:
        try:
            t, v = float(p[0]), float(p[1])
        except Exception:
            continue
        if t != t or v != v:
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
    """Set keyframes for a clip property.  Empty points removes the animation."""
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


def kf_add(clip: dict, prop: str, t: float, value: float, tol: float = 0.04) -> list[list[float]]:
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


def _kf_slice(kf: dict | None, a: float, b: float) -> dict | None:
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


def kf_eval(points, t: float) -> float:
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


def default_text_style(**over) -> dict:
    style = {
        "content": "Your Title Here",
        "font": "Segoe UI",
        "size": 58,
        "color": "#ffffff",
        "bold": False,
        "italic": False,
        "align": "center",
        "x": 0.5,
        "y": 0.5,
        "shadow": True,
        "box": False,
        "box_color": "#000000",
        "box_opacity": 0.55,
        "outline": 0,
        "outline_color": "#000000",
        "animation": "Fade",
    }
    for k, v in over.items():
        if k in style:
            style[k] = v
    return style


def new_effects(**over) -> dict:
    eff = copy.deepcopy(DEFAULT_EFFECTS)
    for k, v in over.items():
        if k in eff:
            eff[k] = v
    return eff


def new_transform(**over) -> dict:
    tr = copy.deepcopy(DEFAULT_TRANSFORM)
    for k, v in over.items():
        if k in tr:
            tr[k] = v
    return tr


def _track(kind: str, name: str) -> dict:
    return {
        "id": new_id("t"),
        "kind": kind,  # video (main) | overlay | text | audio
        "name": name,
        "muted": False,
        "hidden": False,
        "locked": False,
        "duck": False,
        "clips": [],
    }


def new_project(name: str = "Untitled") -> dict:
    w, h = RATIO_PRESETS[DEFAULT_RATIO]
    return {
        "app": APP_TAG,
        "version": 2,
        "name": name,
        "settings": {
            "width": w,
            "height": h,
            "fps_num": 30,
            "fps_den": 1,
            "sample_rate": 48000,
            "background": "#000000",
            "ducking": False,
        },
        "media": {},
        "tracks": [
            _track("video", "Main Video"),
            _track("overlay", "Overlay 1"),
            _track("text", "Text 1"),
            _track("audio", "Audio 1"),
            _track("audio", "Music"),
        ],
        "markers": [],
    }


class Project:
    def __init__(self, data: dict | None = None, path: str | Path | None = None):
        self.data: dict = data if data is not None else new_project()
        self.path: Path | None = Path(path) if path else None
        self.dirty: bool = False

    # ------------------------------------------------------------------ basics
    @property
    def name(self) -> str:
        return self.data.get("name", "Untitled")

    @name.setter
    def name(self, v: str) -> None:
        self.data["name"] = v or "Untitled"

    @property
    def settings(self) -> dict:
        return self.data["settings"]

    @property
    def width(self) -> int:
        return int(self.settings["width"])

    @property
    def height(self) -> int:
        return int(self.settings["height"])

    @property
    def fps(self) -> float:
        return float(self.settings["fps_num"]) / float(self.settings.get("fps_den", 1) or 1)

    @property
    def fps_pair(self) -> tuple[int, int]:
        return int(self.settings["fps_num"]), int(self.settings.get("fps_den", 1))

    @property
    def sample_rate(self) -> int:
        return int(self.settings.get("sample_rate", 48000))

    @property
    def media(self) -> dict:
        return self.data["media"]

    @property
    def tracks(self) -> list[dict]:
        return self.data["tracks"]

    def snapshot(self) -> dict:
        return copy.deepcopy(self.data)

    def restore(self, snap: dict) -> None:
        self.data = copy.deepcopy(snap)

    # ------------------------------------------------------------- persistence
    def save(self, path: str | Path | None = None) -> Path:
        p = Path(path) if path else self.path
        if p is None:
            raise ValueError("No path for saving")
        if p.suffix.lower() not in (PROJECT_EXT,) + LEGACY_EXTS:
            p = p.with_suffix(PROJECT_EXT)
        p.parent.mkdir(parents=True, exist_ok=True)
        self.data["app"] = APP_TAG
        self.data["version"] = 2
        tmp = p.with_suffix(p.suffix + ".tmp")
        tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(p)
        self.path = p
        self.dirty = False
        return p

    @classmethod
    def load(cls, path: str | Path) -> "Project":
        p = Path(path)
        data = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or "tracks" not in data:
            raise ValueError("Not an EverCut project file (.evercut)")
        # Forward-compatible defaults
        data.setdefault("settings", {})
        data.setdefault("media", {})
        data.setdefault("markers", [])
        data["settings"].setdefault("width", 1280)
        data["settings"].setdefault("height", 720)
        data["settings"].setdefault("fps_num", 30)
        data["settings"].setdefault("fps_den", 1)
        data["settings"].setdefault("sample_rate", 48000)
        data["settings"].setdefault("background", "#000000")
        data["settings"].setdefault("ducking", False)
        for t in data["tracks"]:
            if isinstance(t, dict):
                t.setdefault("clips", [])
                t.setdefault("muted", False)
                t.setdefault("hidden", False)
                t.setdefault("locked", False)
                t.setdefault("duck", False)
        pr = cls(data, p)
        pr.dirty = False
        return pr

    # ---------------------------------------------------------------- tracks
    def track(self, track_id: str) -> dict | None:
        for t in self.tracks:
            if t["id"] == track_id:
                return t
        return None

    def tracks_of(self, *kinds: str) -> list[dict]:
        return [t for t in self.tracks if t["kind"] in kinds]

    def video_tracks(self) -> list[dict]:
        """Tracks that render video, bottom -> top."""
        return [t for t in self.tracks if t["kind"] in ("video", "overlay", "text")]

    def main_video(self) -> dict:
        for t in self.tracks:
            if t["kind"] == "video":
                return t
        t = _track("video", "Main Video")
        self.tracks.insert(0, t)
        return t

    def add_overlay_track(self) -> dict:
        n = sum(1 for t in self.tracks if t["kind"] == "overlay") + 1
        t = _track("overlay", f"Overlay {n}")
        idx = 0
        for i, tr in enumerate(self.tracks):
            if tr["kind"] in ("video", "overlay"):
                idx = i + 1
        self.tracks.insert(idx, t)
        return t

    def add_text_track(self) -> dict:
        n = sum(1 for t in self.tracks if t["kind"] == "text") + 1
        t = _track("text", f"Text {n}")
        idx = 0
        for i, tr in enumerate(self.tracks):
            if tr["kind"] in ("video", "overlay", "text"):
                idx = i + 1
        self.tracks.insert(idx, t)
        return t

    def add_audio_track(self, name: str | None = None) -> dict:
        n = sum(1 for t in self.tracks if t["kind"] == "audio") + 1
        t = _track("audio", name or f"Audio {n}")
        self.tracks.append(t)
        return t

    def ui_tracks_top_down(self) -> list[dict]:
        """Display order in the timeline: overlays/text on top, main video, audio."""
        vid = [t for t in self.tracks if t["kind"] in ("video", "overlay", "text")]
        aud = [t for t in self.tracks if t["kind"] == "audio"]
        return list(reversed(vid)) + aud

    # ------------------------------------------------------------------ clips
    def find_clip(self, clip_id: str) -> tuple[dict, int, dict] | None:
        for t in self.tracks:
            for i, c in enumerate(t["clips"]):
                if c["id"] == clip_id:
                    return t, i, c
        return None

    def clip_by_id(self, clip_id: str) -> dict | None:
        f = self.find_clip(clip_id)
        return f[2] if f else None

    def timeline_duration(self) -> float:
        d = 0.0
        for t in self.tracks:
            for c in t["clips"]:
                d = max(d, float(c["start"]) + float(c["duration"]))
        return d

    def clip_end(self, clip: dict) -> float:
        return float(clip["start"]) + float(clip["duration"])

    def sorted_clips(self, track: dict) -> list[dict]:
        return sorted(track["clips"], key=lambda c: (float(c["start"]), float(c["duration"])))

    def media_info(self, media_id: str | None) -> dict | None:
        if not media_id:
            return None
        return self.media.get(media_id)

    def src_duration(self, clip: dict) -> float:
        return float(clip["duration"]) * float(clip.get("speed", 1.0) or 1.0)

    def make_clip_for_media(self, media: dict, start: float = 0.0, in_: float = 0.0,
                            duration: float | None = None, **over) -> dict:
        mtype = media.get("type", "video")
        if duration is None:
            md = float(media.get("duration") or 0.0)
            if mtype == "image" or md <= 0.05:
                duration = 4.0
            else:
                duration = max(0.1, md - in_)
        clip = {
            "id": new_id("c"),
            "type": "media",
            "media_id": media["id"],
            "start": float(max(0.0, start)),
            "in": float(max(0.0, in_)),
            "duration": float(max(0.05, duration)),
            "speed": 1.0,
            "reverse": False,
            "volume": 1.0,
            "muted": False,
            "fade_in": 0.0,
            "fade_out": 0.0,
            "audio_fx": "None",
            "transform": new_transform(),
            "effects": new_effects(),
            "chroma": None,
            "transition_out": None,
            "crop": None,
            "mask": None,
            "keyframes": None,
            "blend": None,
        }
        for k, v in over.items():
            clip[k] = v
        return clip

    def make_text_clip(self, start: float, duration: float = 4.0, text: dict | None = None, **over) -> dict:
        clip = {
            "id": new_id("c"),
            "type": "text",
            "media_id": None,
            "start": float(max(0.0, start)),
            "in": 0.0,
            "duration": float(max(0.1, duration)),
            "speed": 1.0,
            "reverse": False,
            "volume": 1.0,
            "muted": True,
            "fade_in": 0.0,
            "fade_out": 0.0,
            "audio_fx": "None",
            "transform": new_transform(),
            "effects": new_effects(),
            "chroma": None,
            "transition_out": None,
            "crop": None,
            "mask": None,
            "keyframes": None,
            "blend": None,
            "text": default_text_style(**(text or {})),
        }
        for k, v in over.items():
            clip[k] = v
        return clip

    def add_clip(self, track: dict, clip: dict) -> dict:
        track["clips"].append(clip)
        track["clips"].sort(key=lambda c: (float(c["start"]), float(c["duration"])))
        return clip

    def remove_clip(self, clip_id: str) -> dict | None:
        f = self.find_clip(clip_id)
        if not f:
            return None
        t, i, c = f
        t["clips"].pop(i)
        return c

    # ------------------------------------------------------------- collisions
    def overlaps(self, track: dict, start: float, duration: float, ignore_id: str | None = None) -> bool:
        end = start + duration
        for c in track["clips"]:
            if c["id"] == ignore_id:
                continue
            cs, ce = float(c["start"]), float(c["start"]) + float(c["duration"])
            if start < ce - 0.005 and end > cs + 0.005:
                return True
        return False

    def find_free_start(self, track: dict, desired: float, duration: float, ignore_id: str | None = None) -> float:
        start = max(0.0, float(desired))
        for c in self.sorted_clips(track):
            if c["id"] == ignore_id:
                continue
            cs, ce = float(c["start"]), float(c["start"]) + float(c["duration"])
            if ce <= start + 0.005:
                continue
            if cs >= start + duration - 0.005:
                break
            start = ce
        return start

    def compatible_kinds(self, clip: dict) -> tuple[str, ...]:
        if clip["type"] == "text":
            return ("text",)
        m = self.media_info(clip.get("media_id")) or {}
        if m.get("type") == "audio":
            return ("audio",)
        return ("video", "overlay")

    # --------------------------------------------------------------- editing
    def split_clip(self, clip_id: str, t: float) -> str | None:
        f = self.find_clip(clip_id)
        if not f:
            return None
        track, idx, clip = f
        start, dur = float(clip["start"]), float(clip["duration"])
        if not (start + 0.03 < t < start + dur - 0.03):
            return None
        left_dur = t - start
        right_dur = start + dur - t
        right = copy.deepcopy(clip)
        right["id"] = new_id("c")
        right["start"] = t
        right["duration"] = right_dur
        right["fade_in"] = 0.0
        right["transition_out"] = copy.deepcopy(clip.get("transition_out"))
        if isinstance(clip.get("keyframes"), dict):
            kf = clip["keyframes"]
            right["keyframes"] = _kf_slice(kf, left_dur, dur)
            clip["keyframes"] = _kf_slice(kf, 0.0, left_dur)
        clip["duration"] = left_dur
        clip["fade_out"] = 0.0
        clip["transition_out"] = None
        if clip["type"] != "text":
            right["in"] = float(clip.get("in", 0.0)) + left_dur * float(clip.get("speed", 1.0) or 1.0)
        track["clips"].insert(idx + 1, right)
        return right["id"]

    def ripple_delete(self, clip_id: str) -> bool:
        f = self.find_clip(clip_id)
        if not f:
            return False
        track, idx, clip = f
        start, dur = float(clip["start"]), float(clip["duration"])
        track["clips"].pop(idx)
        for c in track["clips"]:
            if float(c["start"]) >= start - 0.001:
                c["start"] = max(0.0, float(c["start"]) - dur)
        track["clips"].sort(key=lambda c: (float(c["start"]), float(c["duration"])))
        return True

    def close_gap(self, clip_id: str) -> float:
        f = self.find_clip(clip_id)
        if not f:
            return 0.0
        track, idx, clip = f
        start = float(clip["start"])
        prev_end = 0.0
        for c in track["clips"]:
            if c["id"] == clip_id:
                continue
            ce = float(c["start"]) + float(c["duration"])
            if ce <= start + 0.005 and ce > prev_end:
                prev_end = ce
        gap = start - prev_end
        if gap > 0.002:
            for c in track["clips"]:
                if float(c["start"]) >= start - 0.001:
                    c["start"] = max(0.0, float(c["start"]) - gap)
        return max(0.0, gap)

    def next_clip_on_track(self, track: dict, clip: dict) -> dict | None:
        later = [c for c in self.sorted_clips(track)
                 if c["id"] != clip["id"] and float(c["start"]) >= float(clip["start"]) + 0.001]
        return later[0] if later else None

    def adjacent_next(self, track: dict, clip: dict) -> dict | None:
        nxt = self.next_clip_on_track(track, clip)
        if nxt and abs(float(nxt["start"]) - (float(clip["start"]) + float(clip["duration"]))) < 0.06:
            return nxt
        return None

    # --------------------------------------------------------------- cleanup
    def validate_and_fix(self) -> None:
        for t in self.tracks:
            for c in t["clips"]:
                c["start"] = max(0.0, float(c.get("start", 0.0)))
                c["duration"] = max(0.05, float(c.get("duration", 0.05)))
                c.setdefault("speed", 1.0)
                c.setdefault("fade_in", 0.0)
                c.setdefault("fade_out", 0.0)
                c.setdefault("audio_fx", "None")
                c.setdefault("mask", None)
                c.setdefault("blend", None)
                if not isinstance(c.get("keyframes"), dict):
                    c["keyframes"] = None
                else:
                    kf = {}
                    for k, pts in c["keyframes"].items():
                        if k in ("x", "y", "scale", "rotation"):
                            clean = kf_points(pts)
                            if clean:
                                kf[k] = clean
                    c["keyframes"] = kf or None
                if isinstance(c.get("mask"), dict) and c["mask"].get("shape") not in (None, "None", ""):
                    mk = {"shape": "Circle", "x": 0.5, "y": 0.5, "size": 0.72, "feather": 0.12}
                    mk.update(c["mask"])
                    c["mask"] = mk
                else:
                    c["mask"] = None
                if c["type"] == "text":
                    c.setdefault("text", default_text_style())
                    c.setdefault("effects", new_effects())
                    c.setdefault("transform", new_transform())
                else:
                    c.setdefault("effects", new_effects())
                    c.setdefault("transform", new_transform())
                    c.setdefault("volume", 1.0)
                    img = dict(new_effects())
                    for k, v in c["effects"].items():
                        img[k] = v
                    c["effects"] = img
                    tr = dict(new_transform())
                    tr.update(c.get("transform") or {})
                    c["transform"] = tr
                # keep effects complete
                eff = new_effects()
                eff.update(c.get("effects") or {})
                c["effects"] = eff
            t.setdefault("duck", False)
            t["clips"].sort(key=lambda c: (float(c["start"]), float(c["duration"])))
