# EverCut Studio

A lightweight, original desktop video editor modelled on the workflow and feature taxonomy of
**Wondershare Filmora 16** — built from scratch in Python + Tkinter, powered by FFmpeg, with 100 %
in-house generated assets, so it runs smoothly on modest laptops (target: 3.5 GB RAM, AMD A6-7310 APU,
no dGPU).

![EverCut Studio](docs/screenshot.png)

*Screenshot: the bundled demo `projects/sample_showcase.evercut` opened in EverCut Studio.*

---

## Highlights

- **Four-pane editor workspace**: media **Library** (left) · **Program Monitor** (centre) · context-sensitive
  **Inspector** (right) · multi-track **Timeline** (bottom), plus a toolbar, menus and an export dialog.
- **Timeline**: main video, overlay, text and audio tracks; click/drag scrub, drag to move (with snapping and
  overlap rejection), edge trimming, split, duplicate, copy/paste, ripple delete, close gap, zoom, markers.
- **Transitions**: 59 transitions (Fade, Dissolve, Wipe, Slide, Circle/Radial, Doors, Blinds, Squeeze, Crop,
  Pixelate, Zoom, Blur, Creative …) rendered with crossfades between adjacent clips.
- **Looks & colour**: 103 graded looks including 12 LUT-based film packs, plus chroma key and manual brightness, contrast, saturation, temperature, tint, blur, sharpen, vignette and grain.
- **Titles**: 33 title presets, text editor, font/size presets and slider, bold/italic/alignment, colour,
  shadow, box, outline, position, fade/slide animations.
- **Stickers & overlays**: 3,036 generated transparent PNG stickers on overlay tracks with position, scale,
  rotation, opacity and fades.
- **Audio**: music loops and SFX with volume, mute, fade in/out, speed, reverse and audio effects
  (Voice Enhance, Noise Reduce, Echo, Bass Boost, Vocal Remove).
- **Motion Graphics Studio**: After Effects-style page with layers, keyframes, shapes, templates,
  **AI Motion** text-to-animation generation and MP4 export.
- **AI Assistant & External AI**: offline quick tools (enhance, captions, voiceover, beat sync, smart cut,
  background remove, style match, silence cut, AI music) plus optional bring-your-own-key external providers
  (OpenAI / Anthropic / Gemini / OpenRouter / local Ollama) configured in **Software Settings** (`Ctrl+,`).
  Per-tab AI generators create titles, music, sound FX, transitions and effects from a prompt.
- **Online Store**: search and download free stock images, videos and music (Openverse, Wikimedia Commons,
  NASA — no key needed; Pixabay/Pexels with a free key) straight into the media bin, with licence credits.
- **MCP server**: let Claude Desktop, OpenCode/Cursor or other MCP clients drive EverCut
  (`python -m app.ai.cli --http`, or **Extended → Connect AI Agents** in-app).
- **Library views**: thumbnail-grid or list view for every tab (toggle in the library header).
- **Undo / redo** for every edit (60 levels), live preview, cached low-res preview rendering, **H.264/H.265
  export** in a background thread with progress and cancel, `.evercut` JSON projects, recent files.
- **Tiny footprint**: ≈ 40 MB working set, 16 MB of bundled assets, single FFmpeg process at a time.

## Quick start

Requirements (already present on this laptop):

- **Python 3.10+** with `tkinter` and `numpy` (tested on Python 3.13)
- **FFmpeg / ffprobe** on `PATH` (tested with FFmpeg 9.1; needs `libx264`, and `libx265` for H.265)

Run:

```bat
run.bat
```

or, from this folder:

```bat
python main.py                              :: empty project
python main.py projects\sample_showcase.evercut
```

Try the bundled demo: open `projects\sample_showcase.evercut` (24 s, 5 tracks, 24 clips: 4 graded scenes with
transitions, 5 stickers, 5 titles, 2 music beds and 8 sound effects, markers). Its rendered 720p result is
`exports\sample_showcase.mp4`.

## Using the editor

1. **Media tab** → `+ Import Media...` to add your own video/audio/image files, or double-click a library card
   to place it at the playhead (Add button appends the selected card).
2. **Titles / Transitions / Effects / Stickers / Audio tabs** → click a card, then **+ Add Selected to
   Timeline** (titles, stickers, audio) or double-click it. Transitions and Effects apply to the selected clip.
3. Select a clip in the timeline (or double-click it) to open the **Inspector**:
   *Video* (transform, chroma key) · *Effects* (looks + sliders) · *Audio* · *Text* · *More* (timing, speed,
   reverse, duplicate, split, delete, ripple, transition).
4. With nothing selected, the Inspector shows **Project Settings** (name, aspect ratio, frame rate,
   background colour) and timeline info.
5. **Export Movie** (`Ctrl+E`) → choose resolution, codec (H.264 / H.265), quality (CRF), encoder speed,
   audio bitrate → export with live progress. The preview stays interactive.

### Keyboard shortcuts

| Action | Keys | Action | Keys |
|---|---|---|---|
| New / Open / Save | `Ctrl+N` / `Ctrl+O` / `Ctrl+S` | Undo / Redo | `Ctrl+Z` / `Ctrl+Y` |
| Save As | `Ctrl+Shift+S` | Cut / Copy / Paste / Duplicate | `Ctrl+X` / `Ctrl+C` / `Ctrl+V` / `Ctrl+D` |
| Import media | `Ctrl+I` | Split at playhead | `Ctrl+B` |
| Export | `Ctrl+E` | Delete / Ripple delete / Close gap | `Del` / `Shift+Del` / `Alt+Del` |
| Play / Pause | `Space` | Step frame | `←` / `→` |
| Start / End | `Home` / `End` | Previous / next clip | `↑` / `↓` |
| Previous / next edit | `Alt+[` / `Alt+]` | Zoom in / out / fit | `Ctrl+=` / `Ctrl+-` / `Ctrl+0` |
| Add marker | `M` | | |

Full menu shortcuts are listed in **Help → Keyboard Shortcuts**.

## Project format

`.evercut` files are plain JSON: project settings, a media bin, tracks (kind, name, flags, clips) and markers.
Clips store timing, speed, fades, volume, audio FX, transform, colour effects, chroma key, transition and
(for text clips) the full text style. See `docs/02-architecture.md` §3.3.

## Bundled assets

Everything under `assets/` is generated procedurally by `app/assetgen.py` (numpy + a built-in PNG writer for
stickers, sine/FM synthesis for WAV sounds, FFmpeg for sample clips):

| Asset | Count | Examples |
|---|---|---|
| Stickers (RGBA PNG) | 26 | star, heart, sparkle, crown, fire, arrows, speech bubble, badges, lightning, music note, smiley, exclaim, burst, circle, underline, pin, bell, trophy, rocket, gift, camera … |
| Sounds (48 kHz stereo WAV) | 22 | whoosh, pop, click, ding, chime, riser, impact, sparkle, shutter, bass drop, success, swipe, notification, laser, buzzer, boom, glitch + 5 music beds |
| Titles (RGBA PNG) | 28 | Basic, Cinematic, Social, Creative presets with animations |
| Transitions (xfade IDs) | 50 | Fade, Dissolve, Wipe, Slide, Circle/Radial, Doors, Blinds, Squeeze, Crop, Pixelate, Zoom, Blur, Creative … |
| LUTs (.cube 3D files) | 12 | Teal & Orange, Bleach Bypass, Kodak Gold, Cold Steel, Emerald, Violet Dream, Sunset Film, Matrix, Silver Screen, Copper Glow, Nordic, Candy Pop |
| FX Overlays (RGBA PNG) | 10 | Light leaks, bokeh, dust particles, snowfall, film burn, prism rainbow, confetti, glitch streaks |
| Masks (RGBA PNG) | 7 | Circle, ellipse, rounded rectangle, star, heart, linear left, linear right |
| Sample footage (640×360 MP4) | 3 | ocean gradient, sunset gradient, test pattern (6 s each) |
| App icon + manifest | 2 | `icon.png`, `.assets_manifest.json` (version 6) |

Re-generate at any time: `python -m app.assetgen`.

> **No third-party assets are included.** EverCut Studio is an original implementation. Filmora 16 was
> analysed read-only for workflow/taxonomy study (`docs/01-filmora16-analysis.md`); no Wondershare binaries,
> DLLs, fonts, LUTs, templates, images, sounds, brand names or logos are bundled or redistributed.

## Testing

```bat
python selftest.py            :: headless regression suite (317 checks: assets, catalog, model, graph builder, preview/export)
```

Optional external-AI keys, Pixabay/Pexels keys and MCP settings are stored only in
`.cache/settings.json` (git-ignored) — never commit that file. EverCut works fully
offline; external calls happen only when you enable them in **Software Settings → AI & API**.

## Documentation

- `docs/00-findings-so-far.md` — early Filmora 12/X + CapCut notes (pre-Filmora-16 findings)
- `docs/01-filmora16-analysis.md` — Filmora 16 read-only reverse-engineering analysis and how EverCut maps to it
- `docs/02-architecture.md` — EverCut internals, rendering pipeline, performance measurements, testing, roadmap

## Known limitations

- Masks, keyframes, crop/pan-zoom, FX blend modes and audio ducking are defined in the project model but require UI controls to be fully usable.
- External AI features are optional (bring-your-own-key) and always fall back to the built-in offline tools when unavailable.
- Screen recording uses FFmpeg `gdigrab` (Windows); screen capture on other platforms differs.
- Transitions are FFmpeg `xfade` presets; titles are rendered with `drawtext` (one font per clip).
- Windows-first (uses system fonts from `C:\Windows\Fonts`); other platforms work if Tk + FFmpeg are available
  and matching fonts exist.
