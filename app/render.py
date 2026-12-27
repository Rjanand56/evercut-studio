"""Media probing, thumbnails, preview cache and export rendering."""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from .config import (ASSETS_DIR, CACHE_DIR, EXPORTS_DIR, FFMPEG, FFPROBE, PREVIEW_CACHE,
                     THUMB_DIR, TMP_DIR)
from .ffgraph import GraphBuild, build_graph, even, fmt

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".bmp", ".webp", ".gif", ".tif", ".tiff"}
FFPLAY = shutil.which("ffplay") or "ffplay"
_NO_WINDOW = 0x08000000 if hasattr(subprocess, "CREATE_NO_WINDOW") else 0


def _run(cmd, timeout=60, cwd=None):
    kw = {}
    if hasattr(subprocess, "CREATE_NO_WINDOW"):
        kw["creationflags"] = subprocess.CREATE_NO_WINDOW
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, cwd=cwd,
                          encoding="utf-8", errors="replace", **kw)


def _ratio(s, default=30.0):
    if not s:
        return default
    try:
        if "/" in str(s):
            a, b = str(s).split("/", 1)
            b = float(b)
            return float(a) / b if b else default
        return float(s)
    except Exception:
        return default


def probe_media(path: str | Path) -> dict:
    p = Path(path).resolve()
    r = _run([FFPROBE, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(p)])
    if r.returncode != 0:
        raise RuntimeError((r.stderr or "ffprobe failed").strip()[:300])
    info = json.loads(r.stdout or "{}")
    streams = info.get("streams", [])
    fmt_info = info.get("format", {}) or {}
    video = None
    for s in streams:
        if s.get("codec_type") == "video" and not (s.get("disposition") or {}).get("attached_pic"):
            video = s
            break
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    ext = p.suffix.lower()
    if ext in IMAGE_EXTS and (video is None or audio is None):
        is_image = True
    elif video is not None and audio is None and video.get("codec_name") in ("png", "mjpeg", "bmp", "webp", "gif", "tiff"):
        is_image = True
    else:
        is_image = False
    if is_image:
        mtype = "image"
    elif video is not None:
        mtype = "video"
    elif audio is not None:
        mtype = "audio"
    else:
        raise RuntimeError("No audio or video streams found")
    dur = 0.0
    try:
        dur = float(fmt_info.get("duration") or 0.0)
    except Exception:
        dur = 0.0
    if dur <= 0 and video is not None and not is_image:
        try:
            dur = float(video.get("duration") or 0.0)
        except Exception:
            dur = 0.0
    fps = _ratio(video.get("avg_frame_rate") or video.get("r_frame_rate"), 30.0) if video else 0.0
    if fps <= 0.1 or fps > 240:
        fps = _ratio(video.get("r_frame_rate"), 30.0) if video else 0.0
    if fps <= 0.1 or fps > 240:
        fps = 30.0
    return {
        "id": "m_" + uuid.uuid4().hex[:10],
        "path": str(p),
        "name": p.name,
        "type": mtype,
        "duration": round(dur, 4) if not is_image else 0.0,
        "width": int(video.get("width") or 0) if video else 0,
        "height": int(video.get("height") or 0) if video else 0,
        "fps": round(fps, 3) if video else 0.0,
        "has_video": video is not None and not is_image,
        "has_audio": audio is not None,
        "video_codec": (video or {}).get("codec_name", ""),
        "audio_codec": (audio or {}).get("codec_name", ""),
        "sample_rate": int(audio.get("sample_rate") or 0) if audio else 0,
        "channels": int(audio.get("channels") or 0) if audio else 0,
        "size": int(fmt_info.get("size") or p.stat().st_size),
        "bit_rate": int(fmt_info.get("bit_rate") or 0),
    }


def import_media(project, paths) -> list[dict]:
    """Probe files and register them in the project's media bin."""
    added: list[dict] = []
    existing = {str(Path(m.get("path", "")).resolve()) for m in project.media.values() if m.get("path")}
    for raw in paths:
        p = Path(raw)
        if not p.is_file():
            continue
        try:
            info = probe_media(p)
        except Exception:
            continue
        if info["path"] in existing:
            for m in project.media.values():
                if str(Path(m.get("path", "")).resolve()) == info["path"]:
                    added.append(m)
                    break
            continue
        project.media[info["id"]] = info
        existing.add(info["path"])
        added.append(info)
    return added


def thumb_path(media_id: str) -> Path:
    return THUMB_DIR / f"{media_id}.png"


def ensure_thumbnail(media: dict, t: float = 0.0) -> Path | None:
    """Create (once) a 192px PNG thumbnail / waveform card for a media item."""
    out = thumb_path(media["id"])
    if out.is_file() and out.stat().st_size > 100:
        return out
    path = media.get("path")
    if not path or not Path(path).is_file():
        return None
    mtype = media.get("type", "video")
    cmds = []
    if mtype == "audio":
        cmds.append([FFMPEG, "-y", "-v", "error", "-nostdin", "-t", "30", "-i", path, "-filter_complex",
                     "aformat=channel_layouts=mono,showwavespic=s=192x72:colors=0x6fd08c|0x9be7c4:scale=sqrt,format=rgba",
                     "-frames:v", "1", str(out)])
    else:
        base = [FFMPEG, "-y", "-v", "error", "-nostdin"]
        if mtype == "video" and t > 0.01:
            base += ["-ss", fmt(t)]
        base += ["-i", path, "-frames:v", "1", "-vf",
                 "scale=192:96:force_original_aspect_ratio=decrease:force_divisible_by=2:flags=bicubic",
                 "-pix_fmt", "rgba", str(out)]
        cmds.append(base)
    for cmd in cmds:
        try:
            _run(cmd, timeout=45)
        except Exception:
            pass
        if out.is_file() and out.stat().st_size > 100:
            return out
    return None


# ---------------------------------------------------------------------------
# Rendering (preview + export)
# ---------------------------------------------------------------------------
@dataclass
class RenderResult:
    ok: bool
    message: str = ""
    path: str | None = None
    seconds: float = 0.0
    cancelled: bool = False


def preview_dimensions(project, width: int = 480) -> tuple[int, int]:
    w = even(int(width), 64)
    h = even(int(round(w * project.height / max(1, project.width))), 64)
    return w, h


def _cache_key(gb: GraphBuild) -> str:
    h = hashlib.sha1()
    h.update(gb.graph_text.encode("utf-8", "replace"))
    h.update("\n".join(gb.inputs).encode("utf-8", "replace"))
    h.update(f"{gb.width}x{gb.height}@{gb.fps_s}".encode())
    return h.hexdigest()


def _base_cmd(gb: GraphBuild, graph_name: str) -> list[str]:
    cmd = [FFMPEG, "-y", "-hide_banner", "-loglevel", "error", "-nostats", "-nostdin",
           "-filter_threads", "1", "-progress", "pipe:1"]
    cmd += gb.inputs
    cmd += ["-/filter_complex", graph_name, "-map", "[vout]"]
    if gb.has_audio:
        cmd += ["-map", "[aout]"]
    return cmd


def _tail_video_args(gb: GraphBuild, codec: str, preset: str, crf: float, threads: int) -> list[str]:
    return ["-t", fmt(gb.total), "-r", gb.fps_s, "-c:v", codec, "-preset", preset, "-crf", fmt(crf),
            "-pix_fmt", "yuv420p", "-threads", str(threads)]


def _tail_audio_args(gb: GraphBuild, bitrate: str) -> list[str]:
    if not gb.has_audio:
        return ["-an"]
    return ["-c:a", "aac", "-b:a", bitrate, "-ar", "48000", "-ac", "2"]


def _run_with_progress(cmd: list[str], cwd: Path, total: float, progress=None,
                       cancel_event: threading.Event | None = None) -> tuple[int, str, bool]:
    """Run ffmpeg reporting progress (0..1) parsed from -progress pipe:1. Returns (rc, log, cancelled)."""
    err_lines: list[str] = []
    try:
        proc = subprocess.Popen(cmd, cwd=str(cwd), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, encoding="utf-8", errors="replace", bufsize=1)
    except Exception as e:  # pragma: no cover
        return -1, str(e), False
    cancelled = False
    try:
        assert proc.stdout is not None
        for line in proc.stdout:
            line = line.rstrip("\r\n")
            if cancel_event is not None and cancel_event.is_set():
                cancelled = True
                try:
                    proc.terminate()
                except Exception:
                    pass
                break
            if "=" in line:
                k, v = line.split("=", 1)
                if k == "out_time_us" or k == "out_time_ms":
                    try:
                        sec = float(v) / 1_000_000.0
                        if progress and total > 0:
                            progress(max(0.0, min(1.0, sec / total)), sec)
                    except Exception:
                        pass
                    continue
                if k in ("frame", "fps", "bitrate", "total_size", "out_time", "dup_frames", "drop_frames",
                         "speed", "progress", "stream_0_0_q"):
                    continue
                err_lines.append(line)
            elif line.strip():
                err_lines.append(line)
        if cancelled:
            try:
                proc.wait(timeout=5)
            except Exception:
                proc.kill()
        rc = proc.wait(timeout=20)
    except Exception as e:  # pragma: no cover
        try:
            proc.kill()
        except Exception:
            pass
        return -1, f"{e}\n" + "\n".join(err_lines[-6:]), cancelled
    return rc, "\n".join(err_lines[-8:]), cancelled


_preview_lock = threading.Lock()
_preview_key_file = CACHE_DIR / "preview" / "key.txt"
_preview_work = CACHE_DIR / "preview" / "work"


def render_preview(project, key_holder: dict | None = None, width: int = 480,
                   progress=None, cancel_event: threading.Event | None = None) -> RenderResult:
    """Render a small preview MP4 of the whole timeline, reusing the cache when unchanged."""
    t0 = time.perf_counter()
    w, h = preview_dimensions(project, width)
    with _preview_lock:
        workdir = _preview_work
        if workdir.exists():
            shutil.rmtree(workdir, ignore_errors=True)
        workdir.mkdir(parents=True, exist_ok=True)
        try:
            gb = build_graph(project, w, h, workdir)
        except Exception as e:
            return RenderResult(False, f"Graph error: {e}", seconds=time.perf_counter() - t0)
        key = _cache_key(gb)
        if key_holder is not None:
            key_holder["key"] = key
        if PREVIEW_CACHE.is_file() and _preview_key_file.is_file():
            try:
                if _preview_key_file.read_text(encoding="utf-8").strip() == key:
                    return RenderResult(True, "cached", str(PREVIEW_CACHE), time.perf_counter() - t0)
            except Exception:
                pass
        (workdir / "graph.txt").write_text(gb.graph_text, encoding="utf-8")
        tmp_out = TMP_DIR / f"preview_{uuid.uuid4().hex[:6]}.mp4"
        cmd = _base_cmd(gb, "graph.txt") + _tail_video_args(gb, "libx264", "ultrafast", 30, 2)
        cmd += _tail_audio_args(gb, "128k") + ["-movflags", "+faststart", "-f", "mp4", str(tmp_out)]
        rc, log, cancelled = _run_with_progress(cmd, workdir, gb.total, progress, cancel_event)
        if cancelled:
            return RenderResult(False, "Preview cancelled", None, time.perf_counter() - t0, True)
        if rc != 0 or not tmp_out.is_file() or tmp_out.stat().st_size < 50:
            return RenderResult(False, "Preview render failed:\n" + (log or f"ffmpeg exit {rc}"), None,
                                time.perf_counter() - t0)
        PREVIEW_CACHE.parent.mkdir(parents=True, exist_ok=True)
        try:
            shutil.copyfile(tmp_out, PREVIEW_CACHE)
            _preview_key_file.write_text(key, encoding="utf-8")
        except Exception as e:
            return RenderResult(False, f"Could not store preview: {e}", None, time.perf_counter() - t0)
        finally:
            try:
                tmp_out.unlink(missing_ok=True)
            except Exception:
                pass
        return RenderResult(True, "rendered", str(PREVIEW_CACHE), time.perf_counter() - t0)


def preview_is_current(project, width: int = 480) -> bool:
    """Cheap check: does the cached preview match the current project?"""
    if not PREVIEW_CACHE.is_file() or not _preview_key_file.is_file():
        return False
    try:
        w, h = preview_dimensions(project, width)
        tmp = TMP_DIR / f"probe_{uuid.uuid4().hex[:6]}"
        tmp.mkdir(parents=True, exist_ok=True)
        try:
            gb = build_graph(project, w, h, tmp)
            key = _cache_key(gb)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        return _preview_key_file.read_text(encoding="utf-8").strip() == key
    except Exception:
        return False


def export_project(project, out_path: str | Path, *, width: int | None = None, height: int | None = None,
                   codec: str = "libx264", preset: str = "veryfast", crf: float = 20,
                   audio_bitrate: str = "192k", progress=None, cancel_event: threading.Event | None = None,
                   threads: int = 3, work_root: Path | None = None) -> RenderResult:
    """Render the full-quality timeline to MP4/MOV/MKV with progress reporting."""
    t0 = time.perf_counter()
    out = Path(out_path).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    ext = out.suffix.lower() or ".mp4"
    W = even(int(width or project.width))
    H = even(int(height or project.height))
    workdir = (work_root or TMP_DIR) / f"export_{uuid.uuid4().hex[:8]}"
    workdir.mkdir(parents=True, exist_ok=True)
    try:
        gb = build_graph(project, W, H, workdir)
        (workdir / "graph.txt").write_text(gb.graph_text, encoding="utf-8")
        tmp_out = workdir / ("render" + ext)
        cmd = _base_cmd(gb, "graph.txt") + _tail_video_args(gb, codec, preset, crf, threads)
        if codec == "libx265" and ext in (".mp4", ".mov"):
            cmd += ["-tag:v", "hvc1"]
        cmd += _tail_audio_args(gb, audio_bitrate)
        if ext == ".mp4":
            cmd += ["-movflags", "+faststart", "-f", "mp4", str(tmp_out)]
        elif ext == ".mov":
            cmd += ["-movflags", "+faststart", "-f", "mov", str(tmp_out)]
        elif ext == ".mkv":
            cmd += ["-f", "matroska", str(tmp_out)]
        else:
            cmd += ["-f", "mp4", str(tmp_out)]
        rc, log, cancelled = _run_with_progress(cmd, workdir, gb.total, progress, cancel_event)
        if cancelled:
            return RenderResult(False, "Export cancelled", None, time.perf_counter() - t0, True)
        if rc != 0 or not tmp_out.is_file():
            return RenderResult(False, "Export failed:\n" + (log or f"ffmpeg exit {rc}"), None,
                                time.perf_counter() - t0)
        if out.exists():
            try:
                out.unlink()
            except Exception:
                pass
        shutil.move(str(tmp_out), str(out))
        return RenderResult(True, "Export complete", str(out), time.perf_counter() - t0)
    except Exception as e:
        return RenderResult(False, f"Export error: {e}", None, time.perf_counter() - t0)
    finally:
        shutil.rmtree(workdir, ignore_errors=True)


# ---------------------------------------------------------------------------
# Frame streaming for the preview monitor / scrubbing
# ---------------------------------------------------------------------------
def ppm_header(w: int, h: int) -> bytes:
    return f"P6\n{w} {h}\n255\n".encode()


def encode_ppm_frame(raw: bytes, w: int, h: int) -> bytes | None:
    if raw is None or len(raw) < w * h * 3:
        return None
    return ppm_header(w, h) + raw[: w * h * 3]


def grab_frame(preview_path: str | Path, t: float, w: int, h: int) -> bytes | None:
    """Extract one frame at time t as PPM bytes (for PhotoImage)."""
    cmd = [FFMPEG, "-v", "error", "-nostdin", "-ss", fmt(max(0.0, t)), "-i", str(preview_path),
           "-frames:v", "1", "-vf", f"scale={w}:{h}:flags=bilinear", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=30,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception:
        return None
    if r.returncode != 0:
        return None
    return encode_ppm_frame(r.stdout, w, h)


class FrameReader:
    """Reads raw RGB frames (as PPM byte strings) sequentially from the preview MP4."""

    def __init__(self, preview_path: str | Path, start: float, w: int, h: int):
        self.w, self.h = w, h
        self.size = w * h * 3
        self.proc = subprocess.Popen(
            [FFMPEG, "-v", "error", "-nostdin", "-ss", fmt(max(0.0, start)), "-i", str(preview_path),
             "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )

    def read(self) -> bytes | None:
        try:
            buf = self.proc.stdout.read(self.size)  # type: ignore[union-attr]
        except Exception:
            return None
        if not buf or len(buf) < self.size:
            return None
        return ppm_header(self.w, self.h) + buf

    def close(self) -> None:
        try:
            self.proc.kill()
        except Exception:
            pass
        try:
            if self.proc.stdout:
                self.proc.stdout.close()
        except Exception:
            pass


def start_audio_playback(preview_path: str | Path, start: float):
    """Spawn ffplay (no video window) to play the preview's audio from `start` seconds."""
    try:
        return subprocess.Popen(
            [FFPLAY, "-v", "error", "-nodisp", "-autoexit", "-loglevel", "quiet",
             "-ss", fmt(max(0.0, start)), "-i", str(preview_path)],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except Exception:
        return None


def stop_process(proc) -> None:
    if proc is None:
        return
    try:
        if proc.poll() is None:
            proc.terminate()
        try:
            proc.wait(timeout=1.0)
        except Exception:
            proc.kill()
    except Exception:
        pass


def media_duration_guess(media: dict) -> float:
    if media.get("type") == "image":
        return 4.0
    return max(0.2, float(media.get("duration") or 4.0))
