# Filmora 16 — Reverse-Engineering Analysis (read-only)

Date: 2026-12-25
Target: **Wondershare Filmora 16.2.1.23542** (x64), installed at
`C:\Users\Rj Anand\AppData\Local\Wondershare\Wondershare Filmora\16.2.1.23542`
Method: static inspection only (files, PE metadata, resources, config names). Nothing was patched, modified,
or executed for bypassing licensing. No file from the installation is redistributed with EverCut Studio.

> Earlier groundwork (Filmora 12 installer overlay, Filmora X `.wfp` project format, `resInfo.db`) is kept in
> `docs/00-findings-so-far.md`. That file also holds the CapCut notes; CapCut Pro analysis is deferred.

---

## 1. Installation footprint

| Metric | Value |
|---|---|
| Install size | **1,536 MB** in **6,138 files** |
| Main executable | `Wondershare Filmora.exe` — 12,397,816 bytes, FileVersion `16.2.1.23542`, Description "Wondershare Filmora" |
| Largest single file | `libcef.dll` — 139.1 MB (Chromium Embedded Framework) |
| Config XMLs | `Customization.xml` (1.0 MB), `EncParams_Config.xml` (261 KB), `Dll_Info_Config.xml` (151 KB) |
| Helper EXEs | `FilmoraPlayer.exe`, `PlayServer.exe`, `thumbnail_worker.exe`, `FilmoraTray.exe`, `ScreenRecorderUX.exe`, `CaptureGameWin*.exe`, `WebBrowser.exe`, `perf_check.exe`, `ocl_check.exe`, `ofx_check.exe`, `vst_check.exe`, `gpu_check.exe`, `DownloadCenter.exe`, `Wondershare Filmora Update(x64).exe`, … |

The product is a **hybrid desktop app**: a native Qt shell with embedded CEF web views, a C++ media engine
(VBL / "kernal" layer) and a swarm of AI micro-modules.

## 2. Technology stack (from shipped binary names)

| Layer | Shipped modules | What it tells us |
|---|---|---|
| Desktop UI | `Qt5Core.dll` (6.0 MB), `Qt5Gui.dll` (7.0 MB), `Qt5Widgets.dll` (5.5 MB), `Qt5Network/Svg/Xml/WebSockets/Concurrent.dll` | Native desktop chrome, panels and dialogs are **Qt 5 Widgets** |
| Web views / store | `libcef.dll` (139 MB), `chrome_elf.dll`, `CefViewWing.exe`, `FFCefView.dll`, `FFCefview.dll`, `v8_context_snapshot.bin`, `icudtl.dat` | Chromium Embedded Framework hosts the resource store, templates and account pages |
| Domain views | `FCommonView`, `FTimelineView` (14.5 MB), `FPropertyPanelView` (18.9 MB), `FMediaLibraryView` (16.7 MB), `FMediaPlayerView`, `FExportView`, `FTemplateView`, `FProductHomePage` | One DLL per workspace pane → the classic Filmora 4-pane layout: library / player / property panel / timeline, plus export view |
| Core model | `DataModel.dll` (11.2 MB), `FFVBLModel.dll` (21.6 MB), `FFilmoraCore.dll`, `FFilmoraService.dll` (26 MB), `FFCore.dll`, `TimelineEditor.dll`, `TimelineUX.dll`, `tlb.dll` (17.5 MB), `timeline.dll`, `pipleline.dll` | Project data model + timeline editing + effect pipeline, shared across views |
| Persistence | `ProjectSerialize.dll`, `ProjectEditor.dll`, `ProjectConversionService.dll`, `BsUndoManager.dll` | Project (de)serialisation, version conversion, snapshot undo |
| Codecs / media | `libWsAvBase.dll` (30.7 MB), `libkernaldec.dll` (33.9 MB), `libMPKernal.dll`, `libWsAvServer.dll`, `libWsAvh264_8bit/10bit.dll`, `dav1d.dll`, `libjxl.dll`, `libavif.dll`, `WS_MediaInfoLib.dll` (8.9 MB), `ws_mp4info.dll`, `libservice-decoderservice/encoderservice/mediainfo/proxy/thumbnail/caption/subtitle/frameinterp/...` | In-house Wondershare media stack (not stock FFmpeg DLLs) split into ~50 `libservice-*.dll` plug-ins around a decode/encode kernel |
| Audio | `libvlc.dll` + `libvlccore.dll` + `vlcPlugins/`, `fftw3f.dll`, `magic_xe_audio_*.dll` (≈50), `libservice-audioanalysis/audioplugin/audioprocess` | Playback via libVLC; DSP & AI audio (denoise, reverb, ducking, beat tracking, stem separation, voice change) |
| Player / capture | `PlayManager.dll`, `WSPlayer.dll`, `libservice-player`, `Capture*.dll` (20+), `CaptureGameWin*.exe`, `ScreenRecorderUX.exe` | Internal player, screen + game capture (DirectX/Vulkan hooks, WinRT camera) |
| Effects & masks | `WS_ImageProc.dll` (6.6 MB), `WS_ImagePlus.dll` (6.5 MB), `WSDirectXEffectMgr.dll`, `WSOpenGLEffectMgr*.dll`, `WSPlatformOpenCL.dll`, `wsCUDA.dll`, `EffekseerWrapper.dll` (particles), `rlottie.dll` (Lottie animation), `libservice-effect.dll`, `wfxEffectPathMgr.dll`, `ofx_effect/{Boris,NewBlue}` | GPU-accelerated effect host, particle engine, Lottie, OpenFX bridges |
| AI / CV | `magic_xe_*.dll`, `AIManager.dll` (11 MB), `opencv_*412.dll` (OpenCV 4.12, ~110 MB total), `onnxruntime.dll` (10.8 MB), `openvino.dll` + Intel CPU/NPU plug-ins (~50 MB), `MNN.dll`, `xnn.dll`, `ggml*.dll`, `st_mobile.dll` (24.9 MB, SenseTime), `onnxruntime`, `tensorrt`/`cuda` stubs | On-device inference with several runtimes (ONNX Runtime, OpenVINO, MNN, NCNN/TNN, ggml, vendor SDKs) |
| Platform common | `Bs*` layer (`BsEncodeManager`, `BsProxy`, `BsCloudResource` 8.9 MB, `BsCloudConfig`, `BsCloudDisk`, `BsNet`, `BsAI`, `BsLocalAI`, `BsMiniLM`, `BsPreset`, `BsPluginManager`, `BsBeatManager`, `BsUndoManager`, `BsThreadHub`, `BsDataStructure`, `BsGpuCheck`, …) | Wondershare shared platform services (cloud, licensing-adjacent services, presets, encoding presets, task threads) |

### Observations

- The DAW-like "one DLL per concern" layout (≈400 top-level modules) is why the install is 1.5 GB: there are
  AI runtimes and models for hardware this laptop does not have (CUDA, TensorRT, OpenCL, Intel NPU).
- The editor engine proper is a **track-based non-linear compositor**: project → tracks → clips → clip
  parameters (transform, chroma key, colour, masks, transitions, effects, keyframes), confirmed earlier by
  the real `.wfp` timeline JSON (`trackInfos[] → clipList[] → effectList[] → paramList[]`, keyframes embedded
  as JSON).
- `FFVBLModel.dll` / `libservice-*` and the Dominant `Bs*` layer confirm the engine name **VBL** seen in
  Filmora 12 modules.

## 3. Asset & resource taxonomy (installed metadata)

All of the following are inside the install directory (or `configs\`):

| Resource area | Evidence | Interpretation |
|---|---|---|
| `resources\wfx_effect\nle_default\` | **192 folders, 1,864 files, 19.2 MB** (e.g. `1977`, `70s`, `Aegean`, `Aibao`, `AI_Caption_Glow`, …) | Default non-linear-editor effect/look presets: colour grades, film looks, AI-caption styles |
| `resources\wfx_effect\plugin\` | 14 folders: `AdjustColor`, `AdjustColorV2`, `AiEffect`, `AlphaTransition`, `Aurora`, `BackgroundFill`, `ChromaKey`, `ChromaKeyV2`, … | Plug-in effects applied per clip |
| `resources\wfx_effect\desc_core\` | 5 folders: `crop_pan_zoom`, `log_restoration`, `panoramicrectify`, `transform`, `videotrackmatte` | Core clip transforms (matches `.wfp` effect IDs `crop-pan-zoom`, `transform`) |
| `resources\wfx_effect\desc_service\` | 43 folders: `ai_background_effect`, `ai_mask`, `ai_portrait_effect`, `ai_pose_binding`, `cinema_mode`, `complex_mask`, … | AI / compositing services |
| `resources\wfx_effect\Transition\` | 21 folders: `CrossZoom`, `DoorWay`, `drop`, `erase`, `Evaporate 1`, `fade`, `fade2`, `fade_black`, `Kaleidoscope`, `linear wipe`, `MaskBlend`, `Pinwheel`, `Pixelate`, `push`, `Roll_clockwise`, `Round_zoom_out`, `Skew_right_split`, `TrDissolve`, `Twrl`, `Whirl 1`, `Whirl 2` | Video transitions (shader/GLSL based, parameterised) |
| `resources\wfx_effect\VideoMerge\` | 5 folders: `channelControl`, `colorBlending`, `imageResizeNearest`, `MaskBlend`, `overlay` | Blend / merge operators |
| `resources\wfx_effect\material\` | `CubeLUTFiles`, `LutImage`, `Masks`, `rgbcurvePresets`, `chapter`, `CameraSettingFiles`, `Faceoff`, `Merge`, `models` | LUT images, masks, curves, model weights |
| `resources\transition\` | 7 folders: `audio_dealiasing`, `audio_fade`, `audio_transition_xe_constant_gain`, `…constant_power`, `…exponential_fade`, `…logarithmic_fade`, `mixer` | Audio fades, cross-fades and a mixer |
| `resources\audio_effect\` | 76 entries incl. `audio_cave`, `audio_church`, `audio_circular`, `audio_concert_reverb`, `audio_corridor`, `audio_deep`, `audio_desert`, `audio_ducking`, `audio_electrical`, `audio_enhancer`, `audio_evil`, `audio_forest`, … | Reverb spaces, ducking (auto-volume under voice), enhancers |
| `resources\captions\` | 301 entries: `AnimationWithGUID`, `Base`, `Motion` | Caption / subtitle animation templates |
| `configs\TextArt\` | 98 sub-folders, 197 files | Title-art templates (text + decoration) |
| `configs\TextStyle\` | 74 files | Text style presets |
| `configs\TextShape\` | 10 files | Text shape presets |
| `configs\MaskPreset\` | 1 folder, 29 files | Mask shape presets (stars, hearts, ellipses — echoes `.wfp` effect IDs `TextMask`, `FiveStarMask`, `HeartMask`, `EllipseMask`, `RoundRectMask`, …) |
| `configs\ColorAnd3dLutPreset\` | 3 folders (`CubeLUTFiles`, `default`, `lutDefault`), 160 files, 30.8 MB; **72 `.cube` LUTs, 49.8 MB** in the install | Colour grading 3D LUTs |
| `Fonts\` | 289 files | Bundled title fonts |
| `resources\ofx_effect\` | `Boris`, `NewBlue` | Third-party OpenFX bridging |
| `TextArtThumbnail\`, `TextStyleThumbnail\`, `TrimPathAnimationThumbnail\`, `PanoramaViewThumbnail\` | thumbnail caches (`en`, `ja`) | Thumbnails for the library UI |

### Project / timeline concepts confirmed earlier (`.wfp`, 26 KB JSON timeline)

- Settings: resolution, frame rate as rational `[num, den]`, timeline duration in ns, sample rate 44.1/48 kHz.
- Tracks: `trackType` (video/audio), `trackTag`, `locked`, `visible`, `gain`, `balance`, `clipList[]`.
- Clips: `tlBegin/tlEnd/inPoint/outPoint` in ns, `speed {speedParam keyframes, reverse}`, `fadeIn/fadeOut`,
  `volumeKeyframe`, `mute`, `reversePlay`, `equalizer`, `audioDuckingframe`, `preTransition`, `postTransition`,
  `effectList[]`, `proxyFilename`.
- Effects: `id`, `type`, `display`, `enable`, `paramList[{name, fxParam}]`, keyframes embedded as JSON
  (`_time, _value, _leftDerivative, _rightDerivative, Interpolation`).
- Markers live in a separate `Timeline/extra.json`; media bin metadata lives in `medias_info.json` plus a
  `media.json` (ffprobe-like) and `thumbnail.png` per media GUID.

## 4. What the user actually sees in Filmora (behaviour model)

Synthesised from the module/asset taxonomy and the earlier `FilmoraSettings.xml` / `ShortcutSetting.xml` evidence:

1. **Left media library** with tabs/categories for Media, Audio (music + SFX), Titles, Transitions, Effects,
   Stickers — each item is a thumbnail card with an "add to timeline" action; search box on top.
2. **Centre player** with play/pause, frame step, timecode, fit/zoom; scrubbing preview while editing.
3. **Right property panel** that is context sensitive: project settings when nothing is selected; Video,
   Effects, Audio, Text tabs when a clip is selected, plus a "More/Edit" area for clip timing, speed,
   reverse, transitions, duplicate/split/delete.
4. **Bottom timeline**: ruler with timecode, track headers (lock / visibility / mute), overlay tracks above
   the main video track, text tracks, audio tracks below; clips drag/move/trim with snapping, transitions
   shown at clip junctions, markers on the ruler, zoom controls, split/duplicate/ripple-delete/close-gap.
5. **Export dialog** with resolution, codec, quality, audio bitrate and a background render with progress.
6. Settings: auto-ripple, timeline snap, autosave backup, proxy off by default, GPU accel switches;
   default shortcuts: `Ctrl+B` split, `Shift+Del` ripple delete, `Alt+Del` close gap, `Ctrl+D` duplicate,
   `Alt+C` crop/pan/zoom, `Ctrl+R` speed, `Ctrl+Z/Y` undo/redo, `Space` play.

## 5. What EverCut Studio takes — and does not take

**Taken as concepts (re-implemented from scratch):**

| Filmora concept | EverCut Studio equivalent |
|---|---|
| 4-pane layout (library / player / property panel / timeline) | `app/ui/library.py`, `preview.py`, `inspector.py`, `timeline.py` |
| Media bin + typed media (video, image, audio) | `Project.media` + `render.import_media` / `probe_media` |
| Track kinds: main video, overlay, text, audio; visible/muted/locked | `Project.tracks` (`video`, `overlay`, `text`, `audio`) |
| Clip timing: start, duration, in-point, speed, reverse, fades, volume | clip dict fields; everything rendered by `app/ffgraph.py` |
| Transform (position, scale, rotation, opacity), crop-pan-zoom idea | `transform` dict → `scale`/`rotate`/`overlay` filter chain |
| Chroma key, colour adjustments, LUT-style looks | `chroma` dict + `effects` dict, 18 named looks |
| 192 look presets / effect plug-ins / 21 transition packs | **18 looks**, 50 transitions (`xfade`), 5 audio FX + fades/mute/ducking-style auto mixing — all generated |
| TextArt / TextStyle / TextShape presets | 19 generated title presets (font/size/colour/outline/box/shadow/animation) |
| Captions/Motion, stickers/overlays | 20 generated transparent PNG stickers (animated in/out via fade + transform) |
| Audio: music, SFX, fades, ducking-style mixing, reverb space | 17 procedurally synthesised WAVs (12 SFX + 5 loops), volume/fade/AFX (Echo, Bass, Voice Enhance, Noise Reduce) |
| Masks, LUTs | deferred (not generated); transitions `Circle Crop`/`Rect Crop`/`Radial` cover the visual intent |
| Undo manager | deep-copy snapshots in `MainWindow` (`undo`/`redo` stacks, 80 levels) |
| Export view (resolution/codec/quality) | `ExportDialog` → FFmpeg `libx264`/`libx265` + AAC |

**Explicitly NOT taken:** no DLL/EXE, no font files, no `.cube` LUTs, no templates, thumbnails, images,
sounds, icons, brand names or logos from the Wondershare installation. Every bundled EverCut asset is
procedurally generated by `app/assetgen.py` (numpy + zlib PNG writer + sine/FM synthesis → WAV, FFmpeg for
sample videos), and every UI widget is plain Tkinter with an original dark theme.

## 6. Why EverCut is shaped for this laptop

The laptop (3.5 GB RAM, AMD A6-7310 APU, no dGPU) cannot host Filmora 16: 1.5 GB of binaries plus CEF,
Qt, ONNX/OpenVINO model servers and GPU effect managers would overwhelm 3.5 GB and run poorly on the A6.
EverCut instead keeps the **same workflow model** while targeting **< 100 MB resident memory** and
**CPU-only FFmpeg** rendering:

- Python 3.13 + Tkinter (no Qt, no CEF, no bundled AI runtimes) → interactive in ~0.5 s.
- One FFmpeg process at a time (`-threads 2` preview, 3 export), low-resolution cached previews
  (480×270 `ultrafast`), 100 % CPU-side filters.
- All bundled assets total ≈ 16 MB (vs. 1.5 GB install).
