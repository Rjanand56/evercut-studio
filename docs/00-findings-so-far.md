# Filmora / CapCut analysis — findings so far (pre-install)

Date: 2026-12-24
Machine: Windows x64, AMD A6-7310 (4C/4T), 3.5 GB RAM (~0.5–0.9 GB free),
~89 GB free on C:, ~70 GB free on D:.

## 1. Target availability (checked 2026-12-24)

| Target | Status |
|---|---|
| Wondershare Filmora 16 | **Not installed.** Only a 2.3 MB online downloader stub: `C:\Users\Rj Anand\Downloads\Wondershare_Filmora_Installer.exe` (ProductVersion **15.6.4**, FileDescription `Wondershare_Filmora_Installer_1901`). |
| CapCut Pro (desktop) | **Not installed** — no files/shortcuts/registry entries found on C: or D:. |
| Filmora 12 / Filmora X installers | Present on D: (`D:\Wondershare_Filmora_12.0.12.1450\filmora_64bit_full1081.exe`, 482 MB; `D:\Wondershare_Filmora_X_10.7.8.12_Multilingualx64\Setup.exe`, 393 MB). Both folders ship a `Crack` subfolder — **not used**. |
| Filmora user data | Present: `Documents\Wondershare\Wondershare Filmora\` — real project backup (`Backup\Untitled-2025-08-25 11 30 16.wfp`), `FilmoraSettings.xml`, `ShortcutSetting.xml`, `resInfo.db`, `FilmoraEffectPack.xml`. Project metadata says editor `10.7.8.12` (Filmora X), Aug 2025. |
| Wondershare DemoCreator 8 leftovers | Updater `C:\Program Files\Wondershare\Wondershare DemoCreator Update 8\` (Qt5Core/Gui/Widgets/Network, MSVC 2013 runtime); AI models in `C:\ProgramData\Wondershare DemoCreator 8\Download\VblExtension\Models\` (OpenVINO: speech enhancement, human segmentation, semantic segmentation). |

## 2. REA evidence collected

### Filmora 12 full installer
- Path: `D:\Wondershare_Filmora_12.0.12.1450\filmora_64bit_full1081.exe`
- SHA-256: `cf34b9b4aa9422411eaff976bdd0174d0a8f722cfdeea641392c68dd57de25bb` (504,365,544 bytes)
- PE32 (x86, image base 0x400000), 8 sections, `.text` 82 KB launcher.
- REA `inspect_pe_imports`: only Windows system DLLs (`oleaut32`, `advapi32`, `user32`, `kernel32`, `comctl32`).
- Overlay starts at file offset **421,888**, size **503,943,656 B**; magic `7a 6c 62 1a 5d 00 00 00 02 00 21 13 ...` (Wondershare custom compressed payload; contains embedded MZ images after decompression). 7-Zip 25.01 sees only the PE — not an Inno/NSIS archive.
- Filmora X `Setup.exe` has the identical stub + overlay layout (overlay 411,410,336 B).

### Wondershare module naming (from on-disk files, not cracked)
- `FFTimeline.dll`, `FFVBLModel.dll`, `FFWsAP.dll`, `FFWsRegister.dll` (+ user-data folder `VBLData`) → Wondershare internal engine layer called **VBL** (video/basic library model) with its own timeline module, plus separate registration/API layers.
- DemoCreator 8 updater is built with **Qt 5** (Qt5Core/Gui/Widgets/Network + MSVC 2013 x64 runtime), so Qt is Wondershare's desktop UI toolkit family.

### Filmora `.wfp` project format (real file, extracted with Python stdlib)
Container = plain **ZIP**:
```
ProjectFolder/Medias/medias_info.json          (media bin, media_items keyed by GUID)
ProjectFolder/project_info.json                (project settings)
ProjectFolder/Timeline/extra.json              (markers)
ProjectFolder/Timeline/timeline.wesproj        (plain JSON timeline, 26 KB)
ProjectFolder/Medias/{GUID}/media.json         (ffprobe-like stream info)
ProjectFolder/Medias/{GUID}/thumbnail.png
```
- `project_info.json`: `version 4.1.0.0`, `project_timeline_duration` in ns (3504834667 → 3.504 s), fps as rational pair `[60000, 1001]`, resolution `[1520, 720]`, `project_player_quality/zoom/safe_zone`, archive/backup flags.
- `tas.json` (timeline.wesproj): top keys `resources, serialNumber, timelineInfos, videoAnalysisPath, projectVersion "3, 0, 0, 444"`.
  - `timelineInfos[0]`: `format: "s16"`, `sampleRate: 44100`, `frameRate {num, den}`, `resolutionWidth/Height`, `aspectRatioX/Y`, `trackInfos[]`.
  - `trackInfos[i]`: `trackType` (1 = video, 2 = audio), `trackTag`, `locked`, `visible`, `gain`, `balance`, `clipList[]`.
  - Clip fields (audio): `thisUId, sourceUuid, streamId, filename, tlBegin, tlEnd, inPoint, outPoint` (all ns), `speed {offset, offsetEnd, reverse, speedParam(JSON keyframes)}`, `repeatMode, fadeIn, fadeOut, volumeKeyframe, gain, balance, mute, reversePlay, equalizer, denoise, enableNoiseReduct, noiseReductLvl, speechEnhanceLvl, loudnessEnable, loudnessGain, mix2Mono, audioDuckingframe, preTransition, postTransition, effectList[]`.
  - Clip fields (video) add: `animation, proxyFilename, proxyUuid, alphaFilename, alphaVideoUuid, visualImageUuid, premultiply, enableEffectCover, enableStabilize, stabilize*`.
  - `effectList[]` item: `id, type: 3, display, enable, inPoint, outPoint, tlBegin, tlEnd, paramList[{name, fxParam}], internalEffectData, thisUId, userData[]`.
  - Effects observed in one real clip (17 on video, 1 on audio), all present with defaults:
    `crop-pan-zoom` (SettingScript), `transform` (12 params: EnableTransform, Position_x/y, Scale_x/y, Rotation, …),
    `horizontal_filp`, `vertical_filp`, `ChromeKeyEffect` (red/green/blue/offset/tolerance…),
    `LensCorrection`, `AutoEnhance`, `matchcolor` (14 params), `AdjustColor` (**70 params**: white balance temp/tint, LUT enable, …),
    masks: `TextMask, FiveStarMask, HeartMask, EllipseMask, RoundRectMask, DoubleLineMask, SingleLineMask`,
    `ObjectTracking`, audio `ducking`.
  - Keyframes are embedded as JSON inside param values (`_time, _value, _leftDerivative, _rightDerivative, Interpolation`).
- `media.json`: `basicInfo {fourCC, mediaLength, bitRate, stream counts}`, `vidStreamInfos[{width, height, frameRate{num,den}, rotation (0–3), totalFrames, xRatio/yRatio}]`, `audStreamInfos[{sampleRate, channels, bitDepth, bitRate}]`.

### Resource catalog `resInfo.db` (SQLite 3)
- Tables: `cloudResourceInfo` (16 rows), `onlineCloudResourceInfo` (634 rows).
- Columns include `res_id, res_slug, res_related_id, res_sale_mode, res_type, …` → effects/templates catalog with free/paid sale mode (monetization layer).

### Other Filmora settings facts
- `FilmoraSettings.xml`: high-DPI scaling, auto-ripple, timeline snap, autosave backup (5 min, max 10), proxy settings (auto proxy off, default 3840×2160), hardware acceleration switches (`EnableOpenCL`, `EnableOpenGLEncode`, `EnableGPUDeCode`, `AutoSelectGPU`).
- `ShortcutSetting.xml`: default keymap (Ctrl+B split, Shift+Del ripple delete, Alt+Del close gap, Ctrl+D duplicate, Alt+C crop/zoom, Ctrl+R speed, etc.).

## 3. Open items (pending user installing Filmora 16 / CapCut)
- Filmora 16: locate install dir, REA inspect main exe imports (Qt/CEF/Electron?), list engine DLLs, strings/resources, compare with Filmora X/12 evidence above.
- CapCut desktop: locate install dir, confirm framework (native/Qt/CEF/Electron), inspect main process + engine DLLs + JS/resources if any.
- Then finalize own-editor architecture and build.
