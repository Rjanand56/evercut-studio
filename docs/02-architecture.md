# EverCut Studio — Architecture

EverCut Studio is a lightweight, original desktop video editor modelled on the **workflow and feature
taxonomy** of Wondershare Filmora 16 (see `docs/01-filmora16-analysis.md`), built to run smoothly on the
target laptop: **AMD A6-7310 APU (4 cores, no dGPU), 3.5 GB RAM, Windows x64**.

| Goal | How it is met |
|---|---|
| Low memory (< 3 GB required; target < 200 MB) | Python + Tkinter only; one FFmpeg child process at a time; no Qt/CEF/Electron/AI runtimes |
| Smooth on a weak APU | Low-res cached preview (480 px wide, `ultrafast`), shared CPU-only filtergraph, `-threads 2/3` |
| Real editing workflow | Library / Program Monitor / Inspector / Timeline, undo/redo, transitions, looks, titles, stickers, audio, export |
| 100 % own assets | `app/assetgen.py` procedurally generates every PNG/WAV/sample MP4 (≈16 MB total) |
| Testable without the GUI | `Project`, `ffgraph`, `render` are Tk-free; `selftest.py` runs headless |

---

## 1. Stack

- **Python 3.13** (stdlib only: `tkinter`, `numpy` for audio synthesis in `assetgen`, `wave`, `json`, `subprocess`, `threading`)
- **Tkinter / ttk** with a custom dark theme (`app/ui/theme.py`); no Pillow/PySide/Qt
- **FFmpeg 9.1** (`libx264`, `libx265`, `aac`, `xfade`, `drawtext`, `overlay`, `chromakey`, `eq`, `colortemperature`, …)
- Project format: **`.evercut`** = plain JSON (UTF-8)

## 2. Directory layout

```
plan/
├─ main.py                  entry point: python main.py [project.evercut]
├─ run.bat                  Windows launcher (pythonw, no console)
├─ selftest.py              headless self-test (104 checks)
├─ app/
│  ├─ config.py             paths, theme colours, fonts, ratio/fps presets, clip defaults
│  ├─ catalog.py            transitions, looks, titles, sounds, stickers, animations, audio FX, speeds
│  ├─ project.py            project data model + editing operations (pure Python, no Tk)
│  ├─ assetgen.py           procedural asset generator (stickers, sounds, sample media, icon, manifest)
│  ├─ ffgraph.py            single FFmpeg filtergraph builder shared by preview and export
│  ├─ render.py             probe/import, thumbnails, preview cache, export, frame grab, audio playback
│  ├─ mainwindow.py         MainWindow: layout, menus, shortcuts, commands (the app API)
│  └─ ui/
│     ├─ theme.py           ttk styling, ScrollFrame, timecode helpers
│     ├─ library.py         left panel: 6 tabs of clickable cards + search + Add button
│     ├─ preview.py         centre program monitor: PPM frames, playback, transport controls
│     ├─ timeline.py        canvas timeline: ruler, markers, track headers, clips, drag/trim/snap
│     ├─ inspector.py       right panel: empty-state project settings; Video/Effects/Audio/Text/More tabs
│     └─ dialogs.py         ExportDialog (threaded export + progress/cancel), save-changes prompt
├─ assets/                  generated: samples/, stickers/, sounds/, icon.png, .assets_manifest.json
├─ projects/sample_showcase.evercut   demo project (24 s, 5 tracks, 24 clips)
├─ exports/sample_showcase.mp4       720p demo export of the demo project
├─ docs/                    analysis + architecture notes
├─ scratch/                 dev scripts & visual evidence (smoke/interact tests, showcase frames, screenshot)
└─ .cache/                  preview.mp4, thumbnails, fonts, temp work dirs (recreated automatically)
```

## 3. Module responsibilities

### 3.1 `app/config.py`
Paths (`ROOT`, `ASSETS_DIR`, `CACHE_DIR`, `PREVIEW_CACHE`, …), `FFMPEG`/`FFPROBE` resolved from `PATH`,
theme colours, font table (Windows system fonts only), `RATIO_PRESETS`, `DEFAULT_TRANSFORM`
(position/scale/rotation/opacity), `DEFAULT_EFFECTS` (look, brightness, contrast, saturation, temperature,
tint, blur, sharpen, vignette, grain), clip defaults. (Frame-rate choices and project-settings combos live in
`inspector.py`.)

### 3.2 `app/catalog.py`
Pure metadata, no Tk:

| Catalog | Count | Notes |
|---|---|---|
| `TRANSITIONS` | 50 | name, `xfade` id, category, card colours (Fade, Dissolve, Wipe*, Slide*, Circle/Radial, Doors, Blinds, Squeeze, Crop, Pixelate, Zoom, Blur, …) |
| `LOOKS` | 18 | Original, Vivid, Warm, Cool, Soft, Fresh, Vintage, B&W, Noir, Cinematic, Matte, Faded Film, Golden Hour, Autumn, Cyberpunk, Disco, Dreamy, Sepia — each a parameter patch over `DEFAULT_EFFECTS` |
| `TITLES` | 19 | title presets with content/font/size/colours/outline/box/shadow/animation |
| `STICKERS` | 20 | generated PNG overlays (star, heart, sparkle, crown, fire, arrows, badges, …) |
| `SOUNDS` | 17 | 12 SFX + 5 music/ambient loops, mapped to generated WAVs |
| `ANIMATIONS` | 6 | None, Fade, Slide Up/Down/Left/Right |
| `AUDIO_FX` | 5 | None, Voice Enhance, Noise Reduce, Echo, Bass Boost |
| `SPEED_PRESETS` | 9 | 0.25× … 4× |

### 3.3 `app/project.py`
Pure data model + editing helpers (no Tk, no FFmpeg):

- **Project**: `{app, version, name, settings{width,height,fps_num,fps_den,sample_rate,background}, media{id: media},
  tracks[], markers[]}`.
- **Tracks**: `{id, kind: video|overlay|text|audio, name, muted, hidden, locked, clips[]}`. Default tracks:
  Main Video, Overlay 1, Text 1, Audio 1, Music. `ui_tracks_top_down()` gives the timeline display order
  (text/overlays above main video, audio tracks below).
- **Clips**: common fields `id,type,media_id,start,in,duration,speed,reverse,volume,muted,fade_in,fade_out,
  audio_fx,transform,effects,chroma,transition_out,crop`; text clips add `text{content,font,size,color,bold,
  italic,align,x,y,shadow,box,box_color,box_opacity,outline,outline_color,animation}`.
- **Operations**: `make_clip_for_media`, `make_text_clip`, `add_clip`, `remove_clip`, `find_clip`,
  `clip_by_id`, `timeline_duration`, `sorted_clips`, `overlaps`, `find_free_start`, `compatible_kinds`,
  `split_clip` (carries `transition_out` to the right half, advances source `in`), `ripple_delete`,
  `close_gap`, `next_clip_on_track`, `adjacent_next`, `validate_and_fix` (clamps and back-fills fields).
- **Persistence**: `save()` writes JSON atomically (`.tmp` → replace), appends `.evercut` if missing;
  `load()` validates the shape and back-fills defaults; `snapshot()`/`restore()` are deep copies used for undo.

### 3.4 `app/assetgen.py`
Stands in for Filmora's shipped resource packs. Everything is generated from code:

- **Stickers** — layered vector-ish shapes rasterised into RGBA PNGs (anti-aliased coverage, outlines, highlights).
- **Sounds** — sine/FM/noise synthesis into 48 kHz stereo 16-bit WAVs: UI/SFX one-shots (whoosh, pop, click,
  ding, chime, riser, impact, sparkle, shutter, bass drop, success, swipe) and 8–16 s music beds (ambient sky,
  upbeat pulse, lo-fi chill, cinematic rise, acoustic breeze).
- **Samples** — FFmpeg-generated 640×360 H.264 MP4s: `ocean_gradient.mp4`, `sunset_gradient.mp4`,
  `test_pattern.mp4` (6 s each) used as demo footage.
- **Icon + manifest** — `assets/.assets_manifest.json` with `ASSET_VERSION = 5`; `selftest.py` asserts the
  manifest matches the generator version and that every file exists.
- Re-run any time: `python -m app.assetgen` (idempotent, ≈41 files ≈ 16 MB).

### 3.5 `app/ffgraph.py` — one graph for preview and export
`build_graph(project, width, height, workdir) -> GraphBuild(graph_text, inputs, total, width, height, fps, fps_s, has_audio)`.

- One FFmpeg invocation receives everything: inputs (`-i` with `-ss/-t` trims), the filtergraph script
  (`-/filter_complex graph.txt`, since FFmpeg 9 has no `-filter_complex_script`), maps `[vout]`/`[aout]` and
  the output file **last**.
- **Per video/overlay clip** (bottom → top tracks, skipping hidden tracks): `trim → setpts → speed`
  (`setpts=PTS/speed`, `reverse` when requested) → `fps` → colour effects (`colortemperature`, `eq`,
  `gblur`, `unsharp`, `vignette`, `noise`) → `chromakey` if enabled → fit/scale onto a transparent canvas
  (`scale=…:force_original_aspect_ratio=decrease, pad=…:color=black@0.0`) → `setsar=1` → `format=yuva420p`
  → tail `tpad=stop_mode=clone` + trim to the exact clip length → fades (`fade=t=in/out` on alpha).
- **Transitions**: adjacent clips on the main track overlap by the transition duration; the second layer is
  offset with `setpts=PTS+start/TB` and combined with `xfade=transition=<xf:id>:duration=…:offset=…`.
- **Text clips**: `drawtext` with a temporary text file per clip (avoids escaping issues), cached font copies
  resolved by `config.resolve_font` (Windows system fonts), box/outline/shadow options and alpha fades;
  animations (Slide/Fade) are expressed as position/alpha expressions of time.
- **Timeline compositor**: background colour layer → all video layers in order via `overlay` (with `enable`
  between clip bounds) → final `scale`/`format=yuv420p` to `[vout]`.
- **Audio**: one chain per unmuted audio-bearing clip: `atrim` → `asetpts` → speed (`atempo` chain) /
  `areverse` → `volume` → audio FX (`highpass/equalizer/acompressor` Voice Enhance, `afftdn` Noise Reduce,
  `aecho` Echo, `bass` Bass Boost) → `afade` → resample/format → `adelay` → `apad`/`atrim` → `amix` (normalize=0)
  → `apad,atrim=total` → `[aout]`. Text clips, image clips and muted tracks contribute no audio.
- Silent projects (`has_audio=False`) omit `[aout]` and the render command uses `-an`.
- `GraphBuild.total` is `max(0.1, timeline_duration)`; an empty project still renders 0.1 s of background.

### 3.6 `app/render.py`
- `probe_media(path)` — ffprobe JSON → `{type: video|image|audio, duration, width, height, fps, has_audio,
  video_codec, audio_codec, ...}`; `import_media(project, paths)` adds media entries and thumbnails.
- `render_preview(project, key_holder, width=480)` — single-threaded preview render to
  `.cache/preview/preview.mp4` (480×270 for 16:9; `libx264 -preset ultrafast -crf 30`, AAC 128k, threads 2).
  The graph text + inputs + size/fps are hashed (`_cache_key`); an unchanged project returns immediately
  (`"cached"`). `preview_is_current(project)` performs the same check without rendering.
- `export_project(project, out, width, height, codec='libx264'|'libx265', preset, crf, audio_bitrate,
  progress, cancel_event, threads=3)` — renders into `.cache/tmp/export_*` then atomically moves to `out`
  (`.mp4/.mov` with `+faststart`, `.mkv`; `libx265` tagged `hvc1`). Progress comes from FFmpeg
  `-progress pipe:1` (`out_time_us`); `cancel_event` terminates the child, the partial file is removed.
- `grab_frame(preview, t, w, h)` — one frame as PPM bytes (`P6` header + RGB24) via `ffmpeg -ss … -frames:v 1`;
  `encode_ppm_frame` wraps raw RGB.
- `FrameReader`, `start_audio_playback`, `stop_process` — playback helpers used by the monitor.

### 3.7 UI layer
`MainWindow` (`app/mainwindow.py`) owns layout and acts as the mediator; panels only call its methods.

```
┌───────────────────────── Toolbar: New Open Save | Undo Redo | Split Duplicate Delete | Import | Export ─┐
│ ┌───────────┐ ┌──────────────────────────────┐ ┌──────────────────────────┐ │
│ │ Library   │ │ Program Monitor              │ │ Inspector                │ │
│ │ 6 tabs    │ │ PPM frame on Canvas          │ │ (project settings when   │ │
│ │ cards     │ │ transport bar + timecode     │ │  nothing is selected)    │ │
│ │ search    │ │                              │ │ Video/Effects/Audio/Text │ │
│ │ Add btn   │ │                              │ │ /More when a clip is     │ │
│ └───────────┘ └──────────────────────────────┘ └──────────────────────────┘ │
│ ┌──────────────────────── Timeline ────────────────────────────────────────┐ │
│ │ ruler · markers · track headers · clips (drag/trim/snap) · transitions   │ │
│ └───────────────────────────────────────────────────────────────────────────┘ │
│ status bar                                                                    │
└───────────────────────────────────────────────────────────────────────────────┘
```

- **LibraryPanel** — tabs `Media`, `Titles`, `Transitions`, `Effects`, `Stickers`, `Audio`; search filter;
  cards are Frames bound to click (select, enable Add) and double-click (apply/add). Tabs reset/rebuild on
  project change. Transitions/Effects apply to the currently selected clip.
- **PreviewMonitor** — Canvas showing the current preview frame as `tk.PhotoImage(data=ppm)`; proportional
  display (≤ 600×270 window area, keeps aspect for 9:16 portrait); automatic re-render on `after()` when the
  project is stale (one render at a time). Playback opens a `FrameReader` on the preview MP4 and a `_tick`
  timer decodes frames sequentially, paced against wall-clock time (`_play_from`), seeking the playhead and
  updating the timecode until the end; pausing stops the timer and leaves the playhead where it is.
- **TimelineView** — custom `tk.Canvas`: ruler (click/drag scrub, double-click adds marker, drag markers),
  zoom fit / zoom by (`pps` px per second), track headers with mute/hide/lock toggles, clips drawn with clip
  type colours, label, duration, transition badges; mouse gestures: select, move (with collision rejection +
  snapping), left/right edge trim (changes `in`/`start`/`duration`); double-click on a clip opens it in the
  inspector (and selects) — on the ruler it adds a marker or renames an existing one. Each committed gesture
  pushes exactly one undo entry.
- **InspectorPanel** — context-sensitive:
  - *no selection*: project name, ratio, frame rate, background colour, timeline info, quick-start notes;
  - *Video*: position/scale/rotation/opacity sliders + Reset Transform, Chroma Key (colour, similarity, blend);
  - *Effects*: look combobox + manual brightness/contrast/saturation/temperature/tint/blur/sharpen/vignette/grain
    sliders (manual change switches look to Custom);
  - *Audio*: volume, mute, fade in/out, audio FX;
  - *Text*: content editor (typing debounced live, grouped into one undo entry on focus loss), font/size
    presets and slider, bold/italic/align, colours, shadow/box/outline, position, animation, style presets;
  - *More*: start/duration spin entries, duplicate / split / delete / ripple / close gap, speed presets +
    slider + reverse, transition picker + duration, source info.
  - Slider edits push undo on first movement and commit on release/focus-out.
- **ExportDialog** — output file, resolution options (project, Full HD, HD, SD, 640), codec (H.264/H.265),
   5 quality presets (CRF 16–26), 3 encoder speeds, audio bitrate; threaded export with progress bar, cancel,
   "Open File"/"Open Folder" buttons; uses a `Project(app.snapshot_project())` copy so editing can continue.

### 3.8 Undo / redo
`MainWindow` keeps `undo_stack` / `redo_stack` of `(project_snapshot, label, selection, active_track_id)`,
capped at 60 entries (`push_undo` clears redo). `app.after_edit(label, invalidate=True, refresh=(...))`
commits a change: marks the project dirty, refreshes requested views, invalidates the preview.
`discard_last_undo()` is used when an edit turns out to be invalid (e.g. rejected drag). Undo/redo restore
snapshots with `Project.restore`, re-validate, and rebuild the affected UI.

## 4. Keyboard shortcuts (default)

| Action | Keys |
|---|---|
| New / Open / Save / Save As | `Ctrl+N` / `Ctrl+O` / `Ctrl+S` / `Ctrl+Shift+S` |
| Import media / Export | `Ctrl+I` / `Ctrl+E` |
| Undo / Redo | `Ctrl+Z` / `Ctrl+Y` or `Ctrl+Shift+Z` |
| Cut / Copy / Paste / Duplicate | `Ctrl+X` / `Ctrl+C` / `Ctrl+V` / `Ctrl+D` |
| Split at playhead | `Ctrl+B` |
| Delete / Ripple delete / Close gap | `Del` / `Shift+Del` / `Alt+Del` |
| Play / Pause | `Space` |
| Step frame / Start / End | `←` `→` / `Home` / `End` |
| Previous / next clip | `↑` / `↓` |
| Previous / next edit point | `Alt+[` / `Alt+]` |
| Zoom in / out / fit | `Ctrl+=` / `Ctrl+-` / `Ctrl+0` |
| Add marker | `M` |

## 5. Performance & memory (measured on the target laptop)

| Measurement | Result |
|---|---|
| App working set at start (Tk + project) | ≈ 37 MB |
| Working set after preview + 640×360 export | ≈ 42–44 MB |
| Preview render 12 s @ 480×270 | ≈ 1.6–7.8 s depending on clip count/effects (cached afterwards) |
| Preview render 24 s showcase @ 480×270 | ≈ 17.5 s |
| Export 12 s @ 640×360 H.264/AAC (`veryfast`) | ≈ 10.4 s (≈ 1.15× realtime) |
| Export 24 s @ 1280×720 H.264/AAC (`veryfast`, CRF 21) | ≈ 56.6 s (≈ 0.42× realtime), 2.76 MB output |
| Feature-rich test (chroma, text, overlays, xfade, audio FX) 5 s @ 320×180 | ≈ 6.6 s |
| Bundled assets | 41 files, 15.7 MB |
| Selftest (104 checks incl. real renders) | ≈ 18 s |

## 6. Testing

| Script | Type | Covers |
|---|---|---|
| `selftest.py` | headless | tooling, manifest/asset integrity (PNG/WAV/probe), all 50 transitions supported by `xfade`, project model and editing ops, save/load, graph builder tokens, 50 xfade clauses, preview/cache/frame grab, exports (simple, feature-rich, silent, empty), cancellation |
| `scratch/smoke_gui.py` | GUI integration | startup preview, add media/transition/title/sticker/look/audio, inspector tabs, undo/redo, marker, split, duplicate, copy/paste, ripple, track visibility, zoom, preview + playback, save/new/open, export, memory checks |
| `scratch/interact_test.py` | GUI interactions | library card clicks/double-clicks, timeline scrubbing/markers/select/drag/trim/reject, track header toggle, sliders/undo grouping, chroma checkbox, look combobox, speed preset, transition picker, text editor typing + undo, aspect-ratio switch to 9:16 and back, threaded export via dialog (65 checks) |
| `scratch/build_showcase.py` | demo builder | generates `projects/sample_showcase.evercut`, preview render, 720p export, extracts 8 frames to `scratch/showcase_frames/` |
| `scratch/shot_gui.ps1` | visual check | launches the app with the showcase project, captures the window to `scratch/gui_showcase.png`, reports working set |

## 7. Known limitations & roadmap

- **Not implemented (by design or deferred):** masks, 3D LUT (`.cube`) loading, free-form crop/pan-zoom,
  keyframes/curves, motion tracking, AI tools (denoise, cutout, reframe, captions), audio ducking/level
  meters, OFX/VST plug-ins, GPU encode. Clip `crop` is a placeholder field.
- **Transitions** are FFmpeg `xfade` built-ins; Filmora's GLSL transition/effect shaders are not reproduced.
- **Titles** are rendered with `drawtext` (single font per clip), so kerning/gradient/multi-color text and
  template decorations are simplified.
- **CapCut Pro** analysis remains deferred (target not analysed in this iteration).
- Natural next steps if desired: keyframe support in `Project`/`ffgraph`, mask parameters, LUT loader,
  waveform/timeline audio preview, audio ducking, more asset packs via `assetgen`.
