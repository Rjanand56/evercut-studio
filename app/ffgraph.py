"""FFmpeg filter-graph builder for EverCut Studio.

One deterministic graph is used for both the low-res preview render and the
final export, so what you see on the monitor matches the exported file.

Graph overview
--------------
1. Every clip becomes a full-frame RGBA layer (project size, project fps):
     * video  : trim -> speed/reverse -> fps -> colour effects -> chroma key
                -> fit+pad -> transform (zoom/rotate) -> opacity/alpha fades
     * image  : still loop -> fit -> effects -> transparent pad -> transform
     * text   : transparent colour source + drawtext (+ slide/fade animation)
2. Layers on each track are concatenated with transparent gaps; an outgoing
   transition becomes an xfade between adjacent layers.
3. All visible tracks are overlaid bottom -> top on a solid background colour.
4. Audio clips are trimmed/speed-adjusted per clip, filtered (volume, fades,
   audio fx), delayed to their timeline position and mixed.
"""
from __future__ import annotations

import itertools
import math
import shutil
import textwrap
from dataclasses import dataclass
from pathlib import Path

from . import catalog
from .config import DEFAULT_EFFECTS, DEFAULT_TRANSFORM, resolve_font, ASSETS_DIR
from .project import default_text_style


def fmt(x: float) -> str:
    s = f"{float(x):.4f}".rstrip("0").rstrip(".")
    return s if s not in ("", "-0") else "0"


def ffcolor(hexcol: str, alpha: float | None = None) -> str:
    h = (hexcol or "#000000").lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    base = "0x" + h[:6]
    if alpha is not None:
        return f"{base}@{max(0.0, min(1.0, alpha)):.3f}"
    return base


def even(x: float, lo: int = 2) -> int:
    v = int(round(x / 2.0) * 2)
    return max(lo, v)


@dataclass
class GraphBuild:
    graph_text: str
    inputs: list[str]
    total: float
    width: int
    height: int
    fps: float
    fps_s: str
    has_audio: bool


def effects_steps(eff: dict | None, lut_file: str | None = None) -> list[str]:
    e = dict(DEFAULT_EFFECTS)
    if eff:
        for k in DEFAULT_EFFECTS:
            if k in eff and eff[k] is not None:
                e[k] = eff[k]
    steps: list[str] = []
    temp = float(e.get("temperature", 0.0) or 0.0)
    tint = float(e.get("tint", 0.0) or 0.0)
    bright = float(e.get("brightness", 0.0) or 0.0)
    contrast = float(e.get("contrast", 1.0) if e.get("contrast") is not None else 1.0)
    sat = float(e.get("saturation", 1.0) if e.get("saturation") is not None else 1.0)
    blur = float(e.get("blur", 0.0) or 0.0)
    sharp = float(e.get("sharpen", 0.0) or 0.0)
    vig = float(e.get("vignette", 0.0) or 0.0)
    grain = float(e.get("grain", 0.0) or 0.0)
    if abs(temp) > 0.01:
        kelvin = max(2000.0, min(12000.0, 6500.0 + temp * 42.0))
        steps.append(f"colortemperature=temperature={fmt(kelvin)}:pl=1")
    if abs(tint) > 0.01:
        steps.append(f"colorbalance=gm={fmt(-max(-1.0, min(1.0, tint / 100.0)) * 0.35)}")
    if abs(bright - 0.0) > 1e-4 or abs(contrast - 1.0) > 1e-4 or abs(sat - 1.0) > 1e-4:
        steps.append(f"eq=brightness={fmt(bright)}:contrast={fmt(contrast)}:saturation={fmt(sat)}")
    if blur > 0.01:
        steps.append(f"gblur=sigma={fmt(min(blur, 50.0))}")
    if sharp > 0.01:
        steps.append(f"unsharp=5:5:{fmt(min(sharp, 3.0))}:5:5:0")
    if vig > 0.005:
        v = max(0.0, min(1.0, vig))
        steps.append(f"vignette=angle=PI*{fmt(0.12 + 0.25 * v)}")
    if grain > 0.01:
        steps.append(f"noise=alls={fmt(min(grain, 100.0))}:allf=t+u")
    if lut_file:
        steps.append(f"lut3d=file={lut_file}")
    return steps


def audio_fx_steps(name: str | None) -> list[str]:
    if not name or name == "None":
        return []
    return {
        "Voice Enhance": [
            "highpass=f=85",
            "equalizer=f=3000:t=q:w=1.2:g=3",
            "acompressor=threshold=-18dB:ratio=3:attack=8:release=120:makeup=2",
        ],
        "Noise Reduce": ["afftdn=nr=14:nf=-38:tn=1"],
        "Echo": ["aecho=0.8:0.88:60|120:0.35|0.25"],
        "Bass Boost": ["bass=g=8:f=110:w=0.7"],
        # Karaoke-style centre-channel cancellation (works on stereo mixes
        # where the vocal sits in the middle): (L-R) and (R-L) amplified.
        "Vocal Remove": [
            "pan=stereo|c0=0.5*c0-0.5*c1|c1=0.5*c0-0.5*c1",
            "loudnorm=I=-16:TP=-1.5:LRA=11",
        ],
    }.get(name, [])


def _atempo_chain(speed: float) -> list[str]:
    sp = max(0.05, float(speed))
    out: list[str] = []
    while sp > 2.0:
        out.append("atempo=2.0")
        sp /= 2.0
    while sp < 0.5:
        out.append("atempo=0.5")
        sp /= 0.5
    if abs(sp - 1.0) > 1e-3:
        out.append(f"atempo={fmt(sp)}")
    return out


def build_graph(project, width: int, height: int, workdir: Path) -> GraphBuild:
    workdir = Path(workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    W = even(int(width))
    H = even(int(height))
    fps_num, fps_den = project.fps_pair
    fps = fps_num / max(1, fps_den)
    fps_s = f"{fps_num}/{max(1, fps_den)}"
    total = max(0.1, float(project.timeline_duration()))
    sr = int(project.sample_rate or 48000)
    inputs: list[str] = []
    chains: list[str] = []
    counter = itertools.count()
    input_count = 0

    def newlabel(prefix: str = "n") -> str:
        return f"{prefix}{next(counter)}"

    def add_input(args: list[str]) -> int:
        nonlocal input_count
        inputs.extend(args)
        idx = input_count
        input_count += 1
        return idx

    font_cache: dict[str, str] = {}
    text_count = 0

    def font_rel(path: Path) -> str:
        key = str(Path(path).resolve())
        if key not in font_cache:
            name = f"font_{len(font_cache)}.ttf"
            try:
                shutil.copyfile(key, workdir / name)
            except Exception:
                pass
            font_cache[key] = name
        return font_cache[key]

    lut_cache: dict[str, str] = {}

    def lut_rel(p) -> str | None:
        """Copy a .cube LUT next to the graph and return its workdir-relative name."""
        src = Path(p)
        if not src.is_file():
            return None
        key = str(src.resolve())
        if key not in lut_cache:
            name = f"lut_{len(lut_cache)}.cube"
            shutil.copyfile(key, workdir / name)
            lut_cache[key] = name
        return lut_cache[key]

    def lut_step(clip: dict) -> list[str]:
        """lut3d step for a clip, or [] when none set."""
        eff = clip.get("effects") or {}
        rel = eff.get("lut") if isinstance(eff, dict) else None
        if not rel:
            return []
        if str(rel).startswith(("luts/", "luts\\")) or not Path(rel).is_absolute():
            src = ASSETS_DIR / rel
        else:
            src = Path(rel)
        name = lut_rel(src)
        if not name:
            return []
        return [f"lut3d=file={name}"]

    # ------------------------------------------------------------- helpers
    def black_layer(d: float, prefix: str = "blk") -> str:
        lab = newlabel(prefix)
        chains.append(
            f"color=c=black@0.0:s={W}x{H}:r={fps_s}:d={fmt(d)},format=yuva420p,setsar=1[{lab}]"
        )
        return lab

    def finish_layer(label: str, clip: dict, d: float, fi: float | None = None,
                     fo: float | None = None, apply_fades: bool = True) -> str:
        tr = dict(DEFAULT_TRANSFORM)
        tr.update(clip.get("transform") or {})
        steps: list[str] = []
        z = max(0.05, min(4.0, float(tr.get("scale", 1.0) or 1.0)))
        rot = float(tr.get("rotation", 0.0) or 0.0) % 360.0
        op = max(0.0, min(1.0, float(tr.get("opacity", 1.0) if tr.get("opacity") is not None else 1.0)))
        if abs(z - 1.0) > 1e-3 or abs(rot) > 1e-3:
            if abs(z - 1.0) > 1e-3:
                steps.append(f"scale={even(W * z)}:{even(H * z)}:flags=bilinear")
            steps.append(f"rotate={rot * math.pi / 180.0:.6f}:ow={W}:oh={H}:c=none")
        if op < 0.999:
            steps.append(f"colorchannelmixer=aa={fmt(op)}")
        if apply_fades:
            fin = float(fi if fi is not None else (clip.get("fade_in", 0.0) or 0.0))
            fout = float(fo if fo is not None else (clip.get("fade_out", 0.0) or 0.0))
            if fin > 0.011:
                steps.append(f"fade=t=in:st=0:d={fmt(min(fin, d / 2.0))}:alpha=1")
            if fout > 0.011:
                steps.append(
                    f"fade=t=out:st={fmt(max(0.0, d - min(fout, d / 2.0)))}:d={fmt(min(fout, d / 2.0))}:alpha=1"
                )
        if not steps:
            return label
        steps.append("setsar=1")
        nl = newlabel("fx")
        chains.append(f"[{label}]" + ",".join(steps) + f"[{nl}]")
        return nl

    # ------------------------------------------------------- video layer
    def build_media_video_layer(clip: dict, media: dict, d: float) -> str:
        path = media.get("path") or ""
        mtype = media.get("type", "video")
        exists = bool(path) and Path(path).is_file()
        speed = max(0.05, float(clip.get("speed", 1.0) or 1.0))
        src_dur = d * speed
        eff = effects_steps(clip.get("effects")) + lut_step(clip)
        if not exists:
            return finish_layer(black_layer(d), clip, d)
        if mtype == "image":
            idx = add_input(["-loop", "1", "-framerate", fps_s, "-t", fmt(d + 0.25), "-i", path])
            chain = [
                f"[{idx}:v]scale={W}:{H}:force_original_aspect_ratio=decrease:force_divisible_by=2:flags=bicubic",
                *eff,
                "format=rgba",
                f"pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:color=black@0.0",
                "setsar=1",
                "format=yuva420p",
                f"tpad=stop_mode=clone:stop_duration={fmt(d + 0.1)}",
                f"trim=duration={fmt(d)}",
                "setpts=PTS-STARTPTS",
            ]
            lab = newlabel("img")
            chains.append(",".join(chain) + f"[{lab}]")
            return finish_layer(lab, clip, d)
        # video
        ss = max(0.0, float(clip.get("in", 0.0) or 0.0))
        idx = add_input(["-ss", fmt(ss), "-t", fmt(src_dur + 0.15), "-i", path])
        parts = [f"trim=duration={fmt(src_dur)}", "setpts=PTS-STARTPTS"]
        if clip.get("reverse"):
            parts.append("reverse")
        if abs(speed - 1.0) > 1e-4:
            parts.append(f"setpts=PTS/{fmt(speed)}")
        parts.append(f"fps={fps_s}")
        parts += eff
        chroma = clip.get("chroma")
        if isinstance(chroma, dict) and chroma.get("enabled"):
            col = ffcolor(chroma.get("color", "#00ff00"))
            sim = max(0.01, min(1.0, float(chroma.get("similarity", 0.18) or 0.18)))
            blend = max(0.0, min(1.0, float(chroma.get("blend", 0.08) or 0.08)))
            parts += ["format=rgba", f"chromakey=color={col}:similarity={fmt(sim)}:blend={fmt(blend)}"]
        parts += [
            f"scale={W}:{H}:force_original_aspect_ratio=decrease:force_divisible_by=2:flags=bicubic",
            f"pad={W}:{H}:(ow-iw)/2:(oh-ih)/2:color=black@0.0",
            "setsar=1",
            "format=yuva420p",
            f"tpad=stop_mode=clone:stop_duration={fmt(d + 0.1)}",
            f"trim=duration={fmt(d)}",
            "setpts=PTS-STARTPTS",
        ]
        lab = newlabel("vid")
        chains.append(f"[{idx}:v]" + ",".join(parts) + f"[{lab}]")
        return finish_layer(lab, clip, d)

    # -------------------------------------------------------- text layer
    def build_text_layer(clip: dict, d: float) -> str:
        nonlocal text_count
        st = default_text_style()
        st.update({k: v for k, v in (clip.get("text") or {}).items() if v is not None})
        content = str(st.get("content", "") or "")
        if not content.strip():
            content = " "
        fs = max(8, int(round(float(st.get("size", 58) or 58) * H / 720.0)))
        font_path = resolve_font(str(st.get("font", "Segoe UI")), bool(st.get("bold")), bool(st.get("italic")))
        frel = font_rel(font_path)
        # soft wrap long single-line text
        if "\n" not in content:
            cols = max(6, int(0.86 * W / (0.58 * fs)))
            if len(content) > cols:
                content = "\n".join(textwrap.wrap(content, cols))
        tf_name = f"text_{text_count}.txt"
        text_count += 1
        (workdir / tf_name).write_text(content, encoding="utf-8")

        tx = max(0.0, min(1.0, float(st.get("x", 0.5))))
        ty = max(0.0, min(1.0, float(st.get("y", 0.5))))
        px, py = int(round(tx * W)), int(round(ty * H))
        align = st.get("align", "center")
        if align == "left":
            bx = f"{px}"
        elif align == "right":
            bx = f"w-text_w-{px}"
        else:
            bx = f"{px}-(text_w/2)"
        by = f"{py}-(text_h/2)"

        anim = str(st.get("animation", "Fade") or "None")
        ex, ey = int(round(W * 0.10)), int(round(H * 0.10))
        x_opt, y_opt = bx, by
        if anim == "Slide Up":
            y_opt = f"'{by}+{ey}*(1-min(t/0.55,1))*(1-min(t/0.55,1))'"
        elif anim == "Slide Down":
            y_opt = f"'{by}-{ey}*(1-min(t/0.55,1))*(1-min(t/0.55,1))'"
        elif anim == "Slide Left":
            x_opt = f"'{bx}+{ex}*(1-min(t/0.55,1))*(1-min(t/0.55,1))'"
        elif anim == "Slide Right":
            x_opt = f"'{bx}-{ex}*(1-min(t/0.55,1))*(1-min(t/0.55,1))'"

        scale = H / 720.0
        opts = [
            f"fontfile={frel}",
            f"textfile={tf_name}",
            f"fontsize={fs}",
            f"fontcolor={ffcolor(str(st.get('color', '#ffffff')))}",
            f"x={x_opt}",
            f"y={y_opt}",
            "line_spacing=" + str(int(round(8 * scale))),
        ]
        outline = int(st.get("outline", 0) or 0)
        if outline > 0:
            opts += [f"borderw={max(1, int(round(outline * scale))) }",
                     f"bordercolor={ffcolor(str(st.get('outline_color', '#000000')))}"]
        if st.get("box"):
            bbw = max(2, int(round(14 * scale)))
            bop = max(0.0, min(1.0, float(st.get("box_opacity", 0.55) or 0.0)))
            opts += ["box=1", f"boxcolor={ffcolor(str(st.get('box_color', '#000000')), bop)}", f"boxborderw={bbw}"]
        if st.get("shadow"):
            sh = max(1, int(round(3 * scale)))
            opts += [f"shadowx={sh}", f"shadowy={sh}", "shadowcolor=0x000000@0.6"]
        lab0 = newlabel("tx0")
        chains.append(
            f"color=c=black@0.0:s={W}x{H}:r={fps_s}:d={fmt(d)},format=rgba,"
            "drawtext=" + ":".join(opts) + ",format=yuva420p,"
            f"trim=duration={fmt(d)},setpts=PTS-STARTPTS[{lab0}]"
        )
        # animation alpha fades
        fi = float(clip.get("fade_in", 0.0) or 0.0)
        fo = float(clip.get("fade_out", 0.0) or 0.0)
        if anim == "Fade":
            fi = max(fi, min(0.45, d / 3.0))
            fo = max(fo, min(0.45, d / 3.0))
        elif anim != "None":
            fi = max(fi, 0.25)
            fo = max(fo, 0.25)
        return finish_layer(lab0, clip, d, fi=fi, fo=fo)

    # ------------------------------------------------------- track builder
    def gap_label(d: float) -> str:
        lab = newlabel("gap")
        chains.append(
            f"color=c=black@0.0:s={W}x{H}:r={fps_s}:d={fmt(d)},format=yuva420p,setsar=1,"
            f"trim=duration={fmt(d)},setpts=PTS-STARTPTS[{lab}]"
        )
        return lab

    def assemble_track(entries: list[dict]) -> str:
        cur: str | None = None
        stream_dur = 0.0
        timeline_end = 0.0
        lag = 0.0
        prev: dict | None = None
        for e in entries:
            s, d, lab = e["start"], e["dur"], e["label"]
            tr = prev["trans"] if prev else None
            if cur is None:
                if s > 0.002:
                    g = gap_label(s)
                    nl = newlabel("cat")
                    chains.append(f"[{g}][{lab}]concat=n=2:v=1:a=0[{nl}]")
                    cur = nl
                    stream_dur = s + d
                else:
                    cur = lab
                    stream_dur = d
                timeline_end = s + d
                lag = timeline_end - stream_dur
                prev = e
                continue
            gap = s - timeline_end
            used_xfade = False
            if tr and isinstance(tr, dict) and tr.get("name") and abs(gap) < 0.06:
                tinfo = catalog.transition_by_name(tr.get("name")) or {}
                xf = tinfo.get("xf")
                D = float(tr.get("duration", 0.5) or 0.5)
                D = min(D, prev["dur"] * 0.98, d * 0.98)
                if xf and D >= 0.08 and s - D >= -0.001:
                    if lag > 0.001:
                        nl = newlabel("pad")
                        chains.append(f"[{cur}]tpad=stop_mode=clone:stop_duration={fmt(lag)}[{nl}]")
                        cur = nl
                        stream_dur += lag
                        lag = 0.0
                    offset = max(0.0, s - D)
                    if offset + 0.02 > stream_dur:
                        extra = offset + 0.02 - stream_dur
                        nl = newlabel("pad")
                        chains.append(f"[{cur}]tpad=stop_mode=clone:stop_duration={fmt(extra)}[{nl}]")
                        cur = nl
                        stream_dur += extra
                    nl = newlabel("xf")
                    chains.append(
                        f"[{cur}][{lab}]xfade=transition={xf}:duration={fmt(D)}:offset={fmt(offset)}[{nl}]"
                    )
                    cur = nl
                    stream_dur = offset + d
                    timeline_end = s + d
                    lag = timeline_end - stream_dur
                    prev = e
                    used_xfade = True
            if used_xfade:
                continue
            if lag > 0.001:
                nl = newlabel("pad")
                chains.append(f"[{cur}]tpad=stop_mode=clone:stop_duration={fmt(lag)}[{nl}]")
                cur = nl
                stream_dur += lag
                lag = 0.0
            if gap > 0.002:
                g = gap_label(gap)
                nl = newlabel("cat")
                chains.append(f"[{cur}][{g}]concat=n=2:v=1:a=0[{nl}]")
                cur = nl
                stream_dur += gap
            nl = newlabel("cat")
            chains.append(f"[{cur}][{lab}]concat=n=2:v=1:a=0[{nl}]")
            cur = nl
            stream_dur += d
            timeline_end = s + d
            lag = timeline_end - stream_dur
            prev = e
        if cur is not None and lag > 0.001:
            nl = newlabel("pad")
            chains.append(f"[{cur}]tpad=stop_mode=clone:stop_duration={fmt(lag)}[{nl}]")
            cur = nl
            stream_dur += lag
            lag = 0.0
        return cur  # type: ignore[return-value]

    # --------------------------------------------------------- video tracks
    canvas_labels: list[str] = []
    for track in project.tracks:
        if track.get("kind") not in ("video", "overlay", "text") or track.get("hidden"):
            continue
        entries: list[dict] = []
        for clip in project.sorted_clips(track):
            d = float(clip.get("duration", 0.0) or 0.0)
            if d <= 0.02:
                continue
            ctype = clip.get("type")
            if ctype == "text" or track.get("kind") == "text":
                if ctype != "text":
                    continue
                lab = build_text_layer(clip, d)
            else:
                media = project.media_info(clip.get("media_id"))
                if media is None:
                    lab = finish_layer(black_layer(d), clip, d)
                elif media.get("type") == "audio":
                    continue
                else:
                    lab = build_media_video_layer(clip, media, d)
            entries.append({
                "label": lab, "start": max(0.0, float(clip.get("start", 0.0) or 0.0)),
                "dur": d, "trans": clip.get("transition_out"),
            })
        if not entries:
            continue
        lab = assemble_track(entries)
        if lab:
            canvas_labels.append(lab)

    bg = str(project.settings.get("background", "#000000") or "#000000")
    cur = newlabel("bg")
    chains.append(f"color=c={ffcolor(bg)}:s={W}x{H}:r={fps_s}:d={fmt(total)},format=yuva420p,setsar=1[{cur}]")
    for lab in canvas_labels:
        nl = newlabel("ov")
        chains.append(f"[{cur}][{lab}]overlay=0:0:format=auto:eof_action=pass:shortest=0[{nl}]")
        cur = nl
    chains.append(f"[{cur}]format=yuv420p[vout]")

    # --------------------------------------------------------- audio tracks
    audio_labels: list[str] = []
    for track in project.tracks:
        if track.get("muted"):
            continue
        for clip in project.sorted_clips(track):
            if clip.get("type") == "text":
                continue
            media = project.media_info(clip.get("media_id"))
            if not media or media.get("type") == "image":
                continue
            if clip.get("muted"):
                continue
            vol = max(0.0, float(clip.get("volume", 1.0) if clip.get("volume") is not None else 1.0))
            if vol <= 0.0005:
                continue
            if not media.get("has_audio"):
                continue
            path = media.get("path") or ""
            if not path or not Path(path).is_file():
                continue
            d = float(clip.get("duration", 0.0) or 0.0)
            if d <= 0.02:
                continue
            start = max(0.0, float(clip.get("start", 0.0) or 0.0))
            speed = max(0.05, float(clip.get("speed", 1.0) or 1.0))
            src_dur = d * speed
            ss = max(0.0, float(clip.get("in", 0.0) or 0.0))
            idx = add_input(["-ss", fmt(ss), "-t", fmt(src_dur + 0.15), "-i", path])
            parts = [f"atrim=duration={fmt(src_dur)}", "asetpts=PTS-STARTPTS"]
            if clip.get("reverse"):
                parts.append("areverse")
            parts += _atempo_chain(speed)
            parts.append(f"volume={fmt(vol)}")
            fin = max(0.0, float(clip.get("fade_in", 0.0) or 0.0))
            fout = max(0.0, float(clip.get("fade_out", 0.0) or 0.0))
            if fin > 0.011:
                parts.append(f"afade=t=in:st=0:d={fmt(min(fin, d / 2.0))}")
            if fout > 0.011:
                parts.append(f"afade=t=out:st={fmt(max(0.0, d - min(fout, d / 2.0)))}:d={fmt(min(fout, d / 2.0))}")
            parts += audio_fx_steps(clip.get("audio_fx"))
            delay_ms = int(round(start * 1000.0))
            parts += [
                f"aresample={sr}",
                "aformat=sample_fmts=fltp:channel_layouts=stereo",
                f"adelay={delay_ms}:all=1",
                "apad",
                f"atrim=duration={fmt(d)}",
                "asetpts=PTS-STARTPTS",
            ]
            lab = newlabel("aud")
            chains.append(f"[{idx}:a]" + ",".join(parts) + f"[{lab}]")
            audio_labels.append(lab)

    has_audio = bool(audio_labels)
    if has_audio:
        if len(audio_labels) == 1:
            chains.append(f"[{audio_labels[0]}]anull[mix]")
        else:
            srcs = "".join(f"[{l}]" for l in audio_labels)
            chains.append(
                f"{srcs}amix=inputs={len(audio_labels)}:duration=longest:dropout_transition=0:normalize=0[mix]"
            )
        chains.append(f"[mix]apad,atrim=duration={fmt(total)},asetpts=PTS-STARTPTS[aout]")

    graph_text = ";\n".join(chains) + "\n"
    return GraphBuild(graph_text=graph_text, inputs=inputs, total=total, width=W, height=H,
                      fps=fps, fps_s=fps_s, has_audio=has_audio)
