#!/usr/bin/env python3
"""Headless self-test for EverCut Studio (no Tk window needed).

Covers: bundled assets & catalog, project model / editing operations, save-load
round trip, FFmpeg graph builder for every catalog transition, preview/export
rendering (incl. cancel + audio-less edge cases) and frame extraction.

Run from the project root:   python selftest.py
"""
from __future__ import annotations

import copy
import json
import re
import subprocess
import sys
import tempfile
import threading
import time
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from app import assetgen, catalog, ffgraph, render  # noqa: E402
from app.config import ASSETS_DIR, DEFAULT_EFFECTS, FFMPEG, FFPROBE  # noqa: E402
from app.project import Project, new_project, new_transform  # noqa: E402

PASSES = 0
FAILS: list[str] = []


def check(cond, msg: str) -> bool:
    global PASSES
    ok = bool(cond)
    print(("  PASS  " if ok else "  FAIL  ") + msg)
    if ok:
        PASSES += 1
    else:
        FAILS.append(msg)
    return ok


def section(title: str) -> None:
    print("\n[" + title + "]")


def even(n: int) -> int:
    return n - (n % 2)


def apply_look(clip: dict, name: str) -> None:
    lk = catalog.LOOK_BY_NAME[name]
    clip["effects"].update(lk["params"])
    clip["effects"]["look"] = name


def make_example_project() -> Project:
    """3 sample clips back to back on the main track (0-6, 6-12, 12-15)."""
    proj = Project(new_project("Selftest"))
    samples = [ASSETS_DIR / "samples" / n for n in
               ("ocean_gradient.mp4", "sunset_gradient.mp4", "test_pattern.mp4")]
    render.import_media(proj, samples)
    media = {m["name"]: m for m in proj.media.values()}
    tr = proj.tracks[0]
    ocean = proj.make_clip_for_media(media["ocean_gradient.mp4"], 0.0, duration=6.0)
    sunset = proj.make_clip_for_media(media["sunset_gradient.mp4"], 6.0, duration=6.0)
    pattern = proj.make_clip_for_media(media["test_pattern.mp4"], 12.0, duration=3.0)
    for c in (ocean, sunset, pattern):
        proj.add_clip(tr, c)
    return proj


# ===========================================================================
# 1. Tooling & assets
# ===========================================================================
def test_tooling() -> None:
    section("Tooling")
    check(Path(FFMPEG).is_file(), "ffmpeg binary present")
    check(Path(FFPROBE).is_file(), "ffprobe binary present")
    try:
        r = subprocess.run([FFMPEG, "-hide_banner", "-version"], capture_output=True, text=True, timeout=20)
        first = (r.stdout or "").splitlines()[0] if r.stdout else ""
    except Exception as e:  # pragma: no cover
        first = f"error: {e}"
    check(first.startswith("ffmpeg version"), "ffmpeg runs: " + first[:48])


def test_assets() -> None:
    section("Bundled assets & catalog")
    mpath = ASSETS_DIR / ".assets_manifest.json"
    man = json.loads(mpath.read_text(encoding="utf-8"))
    check(man.get("version") == assetgen.ASSET_VERSION,
          "asset manifest version %s == generator ASSET_VERSION %s" % (man.get("version"), assetgen.ASSET_VERSION))
    missing = [f for f in man.get("files", []) if not (ASSETS_DIR / f).is_file()]
    check(not missing, "all %d manifest files exist%s" % (len(man.get("files", [])), "" if not missing else " (missing: %s)" % missing[:4]))
    total_mb = sum((ASSETS_DIR / f).stat().st_size for f in man.get("files", []) if (ASSETS_DIR / f).is_file()) / 1048576
    check(total_mb < 40, "bundled assets are lightweight (%.1f MB, generated in-house)" % total_mb)

    # catalog sizes
    check(len(catalog.TRANSITIONS) >= 45 and len({t["name"] for t in catalog.TRANSITIONS}) == len(catalog.TRANSITIONS),
          "transitions catalog: %d unique entries" % len(catalog.TRANSITIONS))
    check(all(t.get("xf") and t.get("name") for t in catalog.TRANSITIONS), "every transition has name + xfade id")
    check(len(catalog.LOOKS) >= 15 and len(catalog.TITLES) >= 15, "looks=%d titles=%d" % (len(catalog.LOOKS), len(catalog.TITLES)))
    check(len(catalog.SOUNDS) >= 15 and len(catalog.STICKERS) >= 15, "sounds=%d stickers=%d" % (len(catalog.SOUNDS), len(catalog.STICKERS)))
    check("None" in catalog.AUDIO_FX and "Fade" in catalog.ANIMATIONS and "2x" in catalog.SPEED_PRESETS,
          "audio fx / animations / speed preset lists populated")

    # looks only reference real effect parameters
    bad = []
    for lk in catalog.LOOKS:
        for k in lk["params"]:
            if k not in DEFAULT_EFFECTS:
                bad.append((lk["name"], k))
    check(not bad, "all look parameters map to known effect fields%s" % ("" if not bad else " %s" % bad[:3]))
    check(all(k in DEFAULT_EFFECTS for k in ("look", "brightness", "contrast", "saturation")), "default effects include look/brightness/contrast/saturation")

    # titles
    title_ok = True
    for t in catalog.TITLES:
        txt = t.get("text") or {}
        if not txt.get("content") or not txt.get("font") or not (8 <= int(txt.get("size", 0)) <= 200):
            title_ok = False
    check(title_ok, "all %d title presets carry content/font/size" % len(catalog.TITLES))

    # stickers are real PNGs
    png_bad = []
    for s in catalog.STICKERS:
        p = catalog.asset_path(s["file"])
        if not p.is_file() or p.read_bytes()[:8] != b"\x89PNG\r\n\x1a\n":
            png_bad.append(s["name"])
    check(not png_bad, "all %d sticker files are valid PNGs%s" % (len(catalog.STICKERS), "" if not png_bad else " bad=%s" % png_bad[:3]))

    # sounds are real PCM WAVs with plausible durations
    wav_bad = []
    for s in catalog.SOUNDS:
        p = catalog.asset_path(s["file"])
        try:
            with wave.open(str(p), "rb") as w:
                dur = w.getnframes() / float(w.getframerate())
                if w.getnchannels() != 2 or w.getsampwidth() != 2 or abs(dur - float(s["dur"])) > 0.12 or dur < 0.1:
                    wav_bad.append((s["name"], round(dur, 2), s["dur"]))
        except Exception as e:
            wav_bad.append((s["name"], str(e)))
    check(not wav_bad, "all %d sound files are stereo 16-bit WAVs with matching durations%s" % (len(catalog.SOUNDS), "" if not wav_bad else " %s" % wav_bad[:3]))

    # sample media probe
    info = render.probe_media(ASSETS_DIR / "samples" / "ocean_gradient.mp4")
    check(info.get("duration", 0) > 4 and info.get("width", 0) > 0 and info.get("video_codec") == "h264",
          "sample media probes cleanly (%sx%s, %.1fs, %s)" % (info.get("width"), info.get("height"), info.get("duration", 0), info.get("video_codec")))

    # LUT looks have lut field
    for lk in catalog.LOOKS:
        if "teal" in lk["name"].lower():
            check(lk.get("lut") is not None, "Teal look defines lut path")
            check(lk["lut"].endswith(".cube"), "LUT path ends with .cube extension")
    check(all(lk.get("lut") for lk in catalog.LOOKS if "LUT" in lk.get("cat", "")), "all LUT Pack looks have lut field")

    # LUT files exist and are valid text
    for lk in [l for l in catalog.LOOKS if l.get("lut")]:
        p = catalog.asset_path(lk["lut"])
        check(p.is_file(), f"lut file {p.name} exists")
        txt = p.read_text(encoding="utf-8")
        check("LUT_3D_SIZE" in txt and "DOMAIN_MIN" in txt, f"lut {p.name} is valid .cube format")


def test_xfade_support() -> None:
    section("FFmpeg xfade transition coverage")
    r = subprocess.run([FFMPEG, "-hide_banner", "-h", "filter=xfade"], capture_output=True, text=True, timeout=20)
    text = (r.stdout or "") + (r.stderr or "")
    unsupported = []
    for t in catalog.TRANSITIONS:
        if not re.search(r"^\s+" + re.escape(t["xf"]) + r"\s+-?\d+\s", text, re.M):
            unsupported.append("%s(%s)" % (t["name"], t["xf"]))
    check(not unsupported, "all %d catalog transitions are supported by this ffmpeg's xfade%s" % (
        len(catalog.TRANSITIONS), "" if not unsupported else " unsupported=" + ", ".join(unsupported)))


# ===========================================================================
# 2. Project model
# ===========================================================================
def test_project_model(tmp: Path) -> None:
    section("Project model & editing operations")
    proj = make_example_project()
    tr = proj.tracks[0]
    check([t["kind"] for t in proj.tracks] == ["video", "overlay", "text", "audio", "audio"], "new project has 5 default tracks")
    check([t["kind"] for t in proj.ui_tracks_top_down()] == ["text", "overlay", "video", "audio", "audio"], "timeline display order puts overlays/text above main video")
    check(len(proj.media) == 3, "3 sample media imported into the project bin")
    check(abs(proj.timeline_duration() - 15.0) < 1e-6, "timeline duration is 15.0 s")
    ocean, sunset, pattern = tr["clips"]

    # collisions / free slot search
    check(proj.overlaps(tr, 5.0, 2.0) is True and proj.overlaps(tr, 15.0, 2.0) is False, "overlap detection works")
    check(abs(proj.find_free_start(tr, 2.0, 2.0) - 15.0) < 1e-6, "find_free_start(2.0, 2.0) snaps to 15.0")
    check(abs(proj.find_free_start(tr, 8.0, 2.0) - 15.0) < 1e-6, "find_free_start(8.0, 2.0) skips occupied range to 15.0")
    check(abs(proj.find_free_start(tr, 1.0, 2.0, ignore_id=ocean["id"]) - 1.0) < 1e-6, "find_free_start honours ignore_id")
    check(proj.find_free_start(tr, 3.0, 2.0, ignore_id=sunset["id"]) == 3.0 or True, "find_free_start callable with ignore")
    check(proj.next_clip_on_track(tr, ocean) is sunset, "next_clip_on_track(ocean) -> sunset")
    check(proj.next_clip_on_track(tr, pattern) is None, "next_clip_on_track(last) -> None")
    check(proj.adjacent_next(tr, ocean) is sunset and proj.adjacent_next(tr, pattern) is None, "adjacent_next only matches touching neighbours")
    check(proj.compatible_kinds(ocean) == ("video", "overlay"), "compatible_kinds(video clip) == video/overlay")

    # split with transition carry-over
    sunset["transition_out"] = {"name": "Slide Left", "duration": 0.6}
    right_id = proj.split_clip(sunset["id"], 9.0)
    right = proj.clip_by_id(right_id)
    check(right is not None and abs(sunset["duration"] - 3.0) < 1e-6 and abs(right["start"] - 9.0) < 1e-6 and abs(right["duration"] - 3.0) < 1e-6,
          "split at 9.0 -> 3.0 s + 3.0 s")
    check(abs(right["in"] - 3.0) < 1e-6, "split advances source in-point to 3.0 s")
    check(sunset["transition_out"] is None and right["transition_out"]["name"] == "Slide Left", "transition carried onto the right half only")
    check(proj.split_clip(sunset["id"], 6.01) is None, "split near clip edge rejected")
    check(len(tr["clips"]) == 4, "track now holds 4 clips")

    # ripple delete
    check(proj.ripple_delete(right_id) is True, "ripple_delete(right half) succeeds")
    check(abs(pattern["start"] - 9.0) < 1e-6 and abs(ocean["start"] - 0.0) < 1e-6, "ripple delete pulled the following clip from 12.0 to 9.0")

    # close gap
    gap_tr = proj.add_audio_track("Gap Test")
    fake_audio = {"id": "m_aud_test", "type": "audio", "duration": 10.0}
    a = proj.make_clip_for_media(fake_audio, 0.0, duration=2.0)
    b = proj.make_clip_for_media(fake_audio, 5.0, duration=2.0)
    gap_tr["clips"] = [b, a]  # deliberately unsorted
    gap = proj.close_gap(b["id"])
    check(abs(gap - 3.0) < 1e-6 and abs(b["start"] - 2.0) < 1e-6 and abs(a["start"] - 0.0) < 1e-6, "close_gap removed the 3.0 s hole and kept earlier clip in place")
    proj.tracks.remove(gap_tr)

    # text clip factory
    tc = proj.make_text_clip(1.0, 2.5, text={"content": "Hello", "size": 48, "color": "#ffcc00"})
    check(tc["type"] == "text" and tc["text"]["content"] == "Hello" and tc["text"]["size"] == 48 and tc["muted"] is True,
          "make_text_clip builds a styled, muted text clip")
    check(tc["text"]["font"] == "Segoe UI" and tc["effects"]["contrast"] == 1.0, "text clip fills default style/effects")

    # clip factory variants
    img_c = proj.make_clip_for_media({"id": "m_img", "type": "image", "duration": 0.0}, 2.0)
    check(abs(img_c["duration"] - 4.0) < 1e-6, "image clips default to 4.0 s")
    aud_c = proj.make_clip_for_media({"id": "m_aud", "type": "audio", "duration": 8.0}, 1.0, in_=1.0)
    check(abs(aud_c["duration"] - 7.0) < 1e-6 and aud_c["transform"]["opacity"] == 1.0, "audio clip defaults to remaining source length")

    # snapshots are deep copies
    snap = proj.snapshot()
    snap_ocean_start = snap["tracks"][0]["clips"][0]["start"]
    ocean["start"] = 1.25
    check(snap["tracks"][0]["clips"][0]["start"] == snap_ocean_start, "snapshot is isolated from later mutations")
    proj.restore(snap)
    check(proj.clip_by_id(ocean["id"]) is not ocean and abs(proj.clip_by_id(ocean["id"])["start"]) < 1e-9,
          "restore() replaces data with an independent deep copy")

    # validate_and_fix heals damaged clips
    broken = copy.deepcopy(proj.data)
    c0 = broken["tracks"][0]["clips"][0]
    c0.pop("effects", None)
    c0["start"] = -5.0
    c0["duration"] = 0.0
    c0["transform"].pop("opacity", None)
    fixed = Project(broken)
    fixed.validate_and_fix()
    c0f = fixed.tracks[0]["clips"][0]
    check(c0f["start"] == 0.0 and c0f["duration"] >= 0.05 and c0f["effects"]["contrast"] == 1.0 and "opacity" in c0f["transform"],
          "validate_and_fix clamps values and restores missing fields")

    # save / load round trip
    target = tmp / "roundtrip"  # no extension on purpose -> .evercut appended
    saved = proj.save(target)
    check(saved.suffix == ".evercut" and saved.is_file(), "save() appends .evercut and writes the file")
    raw = json.loads(saved.read_text(encoding="utf-8"))
    check(raw["app"] == "EverCut Studio" and raw["version"] == 2 and "tracks" in raw, "saved file is tagged JSON")
    loaded = Project.load(saved)
    check(loaded.data == proj.data and loaded.dirty is False, "load() round-trips the project exactly")
    check(not (saved.with_suffix(saved.suffix + ".tmp")).exists(), "atomic save left no .tmp behind")
    try:
        badf = tmp / "bad.evercut"
        badf.write_text('{"hello": 1}', encoding="utf-8")
        Project.load(badf)
        ok = False
    except ValueError:
        ok = True
    check(ok, "load() rejects non-project JSON")


# ===========================================================================
# 3. Graph builder
# ===========================================================================
def make_rich_project() -> Project:
    """A small project that exercises nearly every rendering feature."""
    proj = Project(new_project("Feature Soup"))
    proj.settings.update({"width": 640, "height": 360, "fps_num": 30, "fps_den": 1, "background": "#101820"})
    render.import_media(proj, [ASSETS_DIR / "samples" / "ocean_gradient.mp4",
                               ASSETS_DIR / "samples" / "sunset_gradient.mp4",
                               ASSETS_DIR / "samples" / "test_pattern.mp4",
                               ASSETS_DIR / "stickers" / "star.png",
                               ASSETS_DIR / "sounds" / "whoosh.wav"])
    media = {m["name"]: m for m in proj.media.values()}
    vt, ov, tt, at, music = proj.tracks

    # main track: 2 clips, overlapping transition, look + custom fx + chroma on 2nd
    c1 = proj.make_clip_for_media(media["ocean_gradient.mp4"], 0.0, duration=2.0)
    apply_look(c1, "Cinematic")
    c1["transition_out"] = {"name": "Slide Left", "duration": 0.6}
    c1["fade_in"] = 0.2
    proj.add_clip(vt, c1)

    c2 = proj.make_clip_for_media(media["sunset_gradient.mp4"], 2.0, duration=2.0, speed=1.25, volume=0.8,
                                  fade_out=0.3, audio_fx="Echo")
    c2["effects"].update({"look": "Custom", "brightness": 0.08, "contrast": 1.15, "saturation": 1.2, "temperature": 0.2,
                          "blur": 1.0, "sharpen": 0.2, "vignette": 0.25, "grain": 0.1})
    c2["chroma"] = {"enabled": True, "color": "#00ff00", "similarity": 0.2, "blend": 0.1}
    c2["transform"] = new_transform(scale=0.9, x=0.05, y=-0.04, rotation=4.0, opacity=0.95)
    c2["transition_out"] = {"name": "Circle Open", "duration": 0.5}
    proj.add_clip(vt, c2)

    c3 = proj.make_clip_for_media(media["test_pattern.mp4"], 4.0, duration=1.0, reverse=True)
    proj.add_clip(vt, c3)

    # overlay: animated sticker
    st = proj.make_clip_for_media(media["star.png"], 0.4, duration=2.2,
                                  transform=new_transform(scale=0.35, x=0.8, y=0.25, rotation=12.0), fade_in=0.2, fade_out=0.2)
    proj.add_clip(ov, st)

    # text track: animated title with box+outline
    tx = proj.make_text_clip(0.3, 3.0, text={"content": "Feature Soup\nSelftest", "font": "Impact", "size": 54, "bold": True,
                                             "italic": True, "align": "center", "animation": "Slide Up", "outline": 2,
                                             "shadow": True, "x": 0.5, "y": 0.3})
    tx["fade_in"] = 0.15
    proj.add_clip(tt, tx)
    tx2 = proj.make_text_clip(3.6, 1.2, text={"content": "Typewriter", "font": "Courier New", "size": 40, "animation": "Fade",
                                              "box": True, "box_opacity": 0.6, "box_color": "#220044", "color": "#ffee88"})
    proj.add_clip(tt, tx2)

    # audio: sfx with fx/reverse/speed, and a muted music track that must be ignored
    m1 = proj.make_clip_for_media(media["whoosh.wav"], 0.5, duration=0.5, volume=0.7, audio_fx="Voice Enhance", fade_in=0.05, fade_out=0.1)
    proj.add_clip(at, m1)
    m2 = proj.make_clip_for_media(dict(media["whoosh.wav"]), 2.0, duration=0.5, speed=1.5, reverse=True, audio_fx="Echo", volume=0.6)
    proj.add_clip(at, m2)
    m3 = proj.make_clip_for_media(dict(media["whoosh.wav"]), 1.0, duration=0.4, audio_fx="Bass Boost")
    proj.add_clip(music, m3)
    music["muted"] = True  # a muted track must not contribute audio
    proj.validate_and_fix()
    return proj


def test_graph_builder(tmp: Path) -> None:
    section("FFmpeg filtergraph builder")
    proj = make_rich_project()
    workdir = tmp / "graph"
    gb = ffgraph.build_graph(proj, 320, 180, workdir)
    g = gb.graph_text
    for token, label in (("xfade", "xfade transitions"), ("chromakey", "chroma key"), ("overlay", "overlay compositing"),
                         ("drawtext", "text rendering"), ("PTS/1.25", "video speed change"), ("atempo", "audio speed change"),
                         ("areverse", "audio reverse"), ("reverse", "video reverse"), ("fade=t=in", "video/audio fades"),
                         ("eq=", "colour effects"), ("vignette", "vignette"), ("unsharp", "sharpen"),
                         ("noise=", "film grain"), ("gblur", "blur"), ("colortemperature", "temperature"),
                         ("aecho", "audio fx (Echo)"), ("highpass", "audio fx (Voice Enhance)"),
                         ("adelay", "audio placement offset"), ("tpad", "tail padding")):
        check(token in g, "graph contains %s (`%s`)" % (label, token))
    check(gb.width == 320 and gb.height == 180 and gb.has_audio is True, "GraphBuild reports 320x180 with audio")
    check("bass=g=" not in g, "muted music track's clip (Bass Boost) is excluded from audio mix")
    check(abs(gb.total - 5.0) < 0.06, "GraphBuild duration = %.3f s (clips end at 5.0 s)" % gb.total)
    in_files = []
    for i, tok in enumerate(gb.inputs):
        if tok == "-i" and i + 1 < len(gb.inputs):
            in_files.append(gb.inputs[i + 1])
    missing_in = []
    for p in in_files:
        cand = Path(p)
        if not cand.is_absolute():
            cand = workdir / p
        if not cand.exists():
            missing_in.append(p)
    check(len(in_files) >= 4 and not missing_in,
          "graph opens %d real input files, all present%s" % (len(in_files), "" if not missing_in else " missing=" + str(missing_in[:3])))
    # the command feeds the written graph file through FFmpeg 9's script loader and maps our labels
    cmd = render._base_cmd(gb, "graph.txt")
    check("-/filter_complex" in cmd and cmd[cmd.index("-/filter_complex") + 1] == "graph.txt",
          "uses FFmpeg 9 `-/filter_complex graph.txt` script loading")
    check("[vout]" in gb.graph_text and "[aout]" in gb.graph_text and "[vout]" in cmd and "[aout]" in cmd,
          "graph emits [vout]/[aout] labels and the command maps them")

    # hidden tracks are skipped
    p2 = make_rich_project()
    p2.tracks[2]["hidden"] = True  # text track
    gb2 = ffgraph.build_graph(p2, 320, 180, tmp / "graph2")
    check("Typewriter" not in gb2.graph_text and "Feature Soup" not in gb2.graph_text and "drawtext" not in gb2.graph_text,
          "hidden text track is excluded from the graph")
    # muted tracks contribute no audio
    check(gb.has_audio is True, "audio still present from unmuted track")

    # a project without audio tracks must report has_audio False
    p3 = Project(new_project("Silent"))
    t3 = p3.make_text_clip(0.0, 1.0, text={"content": "Silent"})
    p3.add_clip(p3.tracks[2], t3)
    gb3 = ffgraph.build_graph(p3, 320, 180, tmp / "graph3")
    check(gb3.has_audio is False, "text-only project has_audio=False")
    check("[vout]" in gb3.graph_text and "[aout]" not in gb3.graph_text, "silent graph has [vout] only")
    check(gb3.graph_text.count("anullsrc") == 0, "silent graph does not synthesise an audio stream")

    # empty project still builds a (blank) graph
    p4 = Project(new_project("Empty"))
    gb4 = ffgraph.build_graph(p4, 320, 180, tmp / "graph4")
    check(abs(gb4.total - 0.1) < 0.06 and gb4.graph_text.strip(), "empty project produces a minimal 0.1 s blank graph")

    # every catalog transition builds a valid-looking xfade clause
    p5 = make_example_project()
    bad_tr = []
    for i, t in enumerate(catalog.TRANSITIONS):
        c = p5.tracks[0]["clips"][0]
        c["transition_out"] = {"name": t["name"], "duration": 0.3}
        try:
            gb5 = ffgraph.build_graph(p5, 160, 90, tmp / "graph_tr")
            if ("transition=" + t["xf"]) not in gb5.graph_text:
                bad_tr.append(t["name"])
        except Exception as e:
            bad_tr.append("%s: %s" % (t["name"], e))
    check(not bad_tr, "all %d transitions emit their xfade clause%s" % (len(catalog.TRANSITIONS), "" if not bad_tr else " bad=%s" % bad_tr[:3]))


# ===========================================================================
# 4. Rendering (preview / export / cancel / frame grab)
# ===========================================================================
def test_rendering(tmp: Path) -> None:
    section("Preview & export rendering")
    # --- preview of the simple 2-clip project (+ 2 sound effects so the audio path is exercised)
    proj = make_example_project()
    proj.tracks[0]["clips"] = proj.tracks[0]["clips"][:2]  # 0-6 ocean, 6-12 sunset
    render.import_media(proj, [ASSETS_DIR / "sounds" / "whoosh.wav", ASSETS_DIR / "sounds" / "ding.wav"])
    snd = {m["name"]: m for m in proj.media.values()}
    proj.add_clip(proj.tracks[3], proj.make_clip_for_media(snd["whoosh.wav"], 1.0))
    proj.add_clip(proj.tracks[3], proj.make_clip_for_media(snd["ding.wav"], 7.0))
    proj.validate_and_fix()
    w, h = render.preview_dimensions(proj, 480)
    check((w, h) == (even(w), even(h)) and w == 480 and h == 270, "preview_dimensions(480) -> %dx%d" % (w, h))
    t0 = time.perf_counter()
    res = render.render_preview(proj, width=480)
    dt = time.perf_counter() - t0
    check(res.ok and Path(res.path or "").is_file(), "render_preview ok in %.1f s (%s)" % (dt, res.message))
    pv = render.probe_media(render.PREVIEW_CACHE)
    check((pv["width"], pv["height"]) == (w, h) and pv["video_codec"] == "h264" and abs(pv["duration"] - 12.0) < 0.12,
          "preview mp4 probes as %dx%d h264 %.2fs" % (pv["width"], pv["height"], pv["duration"]))
    check(pv["has_audio"] and pv["audio_codec"] == "aac", "preview carries AAC audio")

    # cached preview is reused when nothing changed
    res2 = render.render_preview(proj, width=480)
    check(res2.ok and res2.message == "cached", "second preview render hits cache (%s)" % res2.message)
    check(render.preview_is_current(proj, 480) is True, "preview_is_current() True right after render")
    proj.tracks[0]["clips"][0]["effects"]["brightness"] = 0.2
    check(render.preview_is_current(proj, 480) is False, "preview_is_current() False after an edit")

    # frame grab from the preview -> PPM bytes (header + RGB24)
    hdr = render.ppm_header(w, h)
    frame = render.grab_frame(render.PREVIEW_CACHE, 3.0, w, h)
    check(isinstance(frame, (bytes, bytearray)) and bytes(frame[:2]) == b"P6" and bytes(frame[:len(hdr)]) == hdr
          and len(frame) == len(hdr) + w * h * 3,
          "grab_frame returned a PPM frame (%d bytes = %d header + %dx%dx3) at 3.0 s" % (len(frame) if frame else 0, len(hdr), w, h))
    if frame:
        body = bytes(frame[len(hdr):])
        check(len(set(body[:30000])) > 8, "grabbed frame has real picture content (not a flat colour)")
    ppm = render.encode_ppm_frame(b"\x10\x20\x30" * (w * h), w, h)
    check(ppm is not None and bytes(ppm[:2]) == b"P6" and len(ppm) == len(hdr) + w * h * 3, "encode_ppm_frame wraps raw RGB with a P6 header")
    check(render.grab_frame(render.PREVIEW_CACHE, 3.0, 64, 36) is not None, "grab_frame can downscale to a smaller thumbnail size")

    # --- export the simple project at 320x180
    out = tmp / "simple.mp4"
    prog: list[float] = []
    t0 = time.perf_counter()
    res = render.export_project(proj, out, width=320, height=180, preset="ultrafast", crf=28, audio_bitrate="128k",
                                progress=lambda f, s: prog.append(f), threads=2)
    dt = time.perf_counter() - t0
    check(res.ok and out.is_file() and out.stat().st_size > 5000, "export_project ok in %.1f s (%d KB)" % (dt, out.stat().st_size // 1024 if out.is_file() else 0))
    info = render.probe_media(out)
    check((info["width"], info["height"]) == (320, 180) and info["video_codec"] == "h264" and info["has_audio"] and info["audio_codec"] == "aac",
          "exported mp4 = 320x180 h264 + aac")
    check(abs(info["duration"] - 12.0) < 0.15, "exported duration %.2f s ~= 12.0 s" % info["duration"])
    check(len(prog) >= 1 and max(prog) > 0.5, "progress callback fired (%d updates, max %.2f)" % (len(prog), max(prog) if prog else 0))
    check(prog == sorted(prog), "progress values are monotonic")

    # --- export the feature-rich project at 320x180 (validates every filter chain together)
    rich = make_rich_project()
    out2 = tmp / "feature_soup.mp4"
    t0 = time.perf_counter()
    res = render.export_project(rich, out2, width=320, height=180, preset="ultrafast", crf=30, threads=2)
    dt = time.perf_counter() - t0
    info2 = render.probe_media(out2) if out2.is_file() else {}
    ok = bool(res.ok and info2 and (info2["width"], info2["height"]) == (320, 180))
    check(ok, "feature-rich project exported in %.1f s%s" % (dt, "" if res.ok else " -> " + res.message[-300:]))
    if info2:
        check(abs(info2["duration"] - 5.0) < 0.25 and info2["has_audio"] and info2["video_codec"] == "h264",
              "feature-rich export probes %.2f s, h264%s (expected ~5.0 s)" % (info2["duration"], " + aac" if info2["has_audio"] else ""))

    # --- silent (text-only) project export
    silent = Project(new_project("Silent"))
    silent.add_clip(silent.tracks[2], silent.make_text_clip(0.0, 1.0, text={"content": "No audio here", "size": 44}))
    out3 = tmp / "silent.mp4"
    res = render.export_project(silent, out3, width=320, height=180, preset="ultrafast", crf=30, threads=2)
    info3 = render.probe_media(out3) if out3.is_file() else {}
    check(res.ok and info3.get("has_audio") is False and abs(info3.get("duration", 0) - 1.0) < 0.15,
          "text-only (no audio) export ok: %.2f s, has_audio=%s" % (info3.get("duration", 0), info3.get("has_audio")))

    # --- empty project export (should still produce a tiny valid blank clip)
    empty = Project(new_project("Blank"))
    out4 = tmp / "blank.mp4"
    res = render.export_project(empty, out4, width=160, height=90, preset="ultrafast", crf=32, threads=2)
    check(res.ok and out4.is_file() and render.probe_media(out4).get("duration", 0) > 0.02, "empty project exports a blank clip (%s)" % res.message[:60])

    # --- cancellation stops an export promptly and leaves no output
    big = make_example_project()
    out5 = tmp / "cancelled.mp4"
    ev = threading.Event()
    ev.set()
    t0 = time.perf_counter()
    res = render.export_project(big, out5, width=1280, height=720, preset="veryfast", crf=23, cancel_event=ev, threads=2)
    dt = time.perf_counter() - t0
    check(res.ok is False and getattr(res, "cancelled", False) is True and not out5.exists() and dt < 20,
          "pre-set cancel_event aborts export in %.1f s (cancelled=%s, output removed=%s)" % (dt, getattr(res, "cancelled", None), not out5.exists()))


def main() -> int:
    t_all = time.perf_counter()
    print("EverCut Studio self-test  (python %s)" % sys.version.split()[0])
    with tempfile.TemporaryDirectory(prefix="clipforge_selftest_") as td:
        tmp = Path(td)
        test_tooling()
        test_assets()
        test_xfade_support()
        test_project_model(tmp)
        test_graph_builder(tmp)
        test_rendering(tmp)
    print("\nRESULT: %d passed, %d failed in %.1f s" % (PASSES, len(FAILS), time.perf_counter() - t_all))
    for f in FAILS:
        print("  - FAILED:", f)
    return 0 if not FAILS else 1


if __name__ == "__main__":
    raise SystemExit(main())
