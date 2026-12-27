"""Offline creative-AI tools used by the AI Assistant drawer.

Pure FFmpeg + NumPy (+ faster-whisper / Windows SAPI where available).
No network calls; every function is UI-free and returns plain data.
"""
from __future__ import annotations

import re
import subprocess
import threading
from pathlib import Path

import numpy as np

from ..config import AI_TTS_VOICE, AI_WHISPER_MODEL, AI_WHISPER_THREADS, FFMPEG, FFPROBE

AUDIO_EXTS = {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".wma"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".bmp", ".webp", ".gif", ".tif", ".tiff"}


# ---------------------------------------------------------------------------
# FFprobe helpers
# ---------------------------------------------------------------------------
def probe_duration(path: str | Path) -> float:
    try:
        r = subprocess.run([FFPROBE, "-v", "error", "-show_entries", "format=duration",
                            "-of", "default=nw=1:nk=1", str(path)], capture_output=True, text=True, timeout=20)
        return max(0.0, float((r.stdout or "0").strip() or 0))
    except Exception:
        return 0.0


def has_audio(path: str | Path) -> bool:
    try:
        r = subprocess.run([FFPROBE, "-v", "error", "-select_streams", "a:0", "-show_entries",
                            "stream=codec_type", "-of", "csv=p=0", str(path)],
                           capture_output=True, text=True, timeout=20)
        return "audio" in (r.stdout or "")
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Audio decoding + beat detection
# ---------------------------------------------------------------------------
def decode_audio(path: str | Path, sr: int = 22050) -> tuple[np.ndarray, int]:
    """Decode the first audio stream to mono float32 at ``sr``."""
    cmd = [FFMPEG, "-hide_banner", "-loglevel", "error", "-i", str(path), "-vn", "-ac", "1", "-ar", str(sr),
           "-f", "s16le", "-acodec", "pcm_s16le", "pipe:1"]
    r = subprocess.run(cmd, capture_output=True, timeout=300)
    if r.returncode != 0 or len(r.stdout) < sr:
        raise RuntimeError("No audio track could be decoded from this clip")
    return np.frombuffer(r.stdout, dtype=np.int16).astype(np.float32) / 32768.0, sr


def envelope_offset(ref_path: str | Path, tgt_path: str | Path) -> float:
    """Seconds shift between two recordings of the same event.

    Returns ``shift`` such that an event at time ``t`` in ``ref_path`` occurs
    at time ``t + shift`` in ``tgt_path`` (RMS-envelope cross-correlation).
    Used by Tools → Auto Synchronization.
    """
    sr = 22050
    ref, _ = decode_audio(ref_path, sr)
    tgt, _ = decode_audio(tgt_path, sr)
    if len(ref) < sr // 2 or len(tgt) < sr // 2:
        raise RuntimeError("Audio too short to synchronize")

    def envelope(x: np.ndarray) -> np.ndarray:
        hop, win = 256, 512
        n = max(1, (len(x) - win) // hop)
        idx = np.arange(win)[None, :] + hop * np.arange(n)[:, None]
        frames = x[idx]
        env = np.sqrt(np.mean(frames * frames, axis=1) + 1e-12)
        env = np.convolve(env, np.ones(5) / 5.0, mode="same")
        env = env[::4]  # ~46 ms per step
        env = env - float(np.mean(env))
        norm = float(np.std(env))
        return env / norm if norm > 1e-9 else env

    a = envelope(ref.astype(np.float64))
    b = envelope(tgt.astype(np.float64))
    if len(a) < 4 or len(b) < 4:
        raise RuntimeError("Audio too short to synchronize")
    corr = np.correlate(b, a, mode="full")
    lags = np.arange(-len(a) + 1, len(b))
    best = int(lags[int(np.argmax(corr))])
    return float(best * 4 * 256 / sr)


def detect_beats(audio_path: str | Path, sensitivity: float = 0.5, min_bpm: int = 70,
                 max_bpm: int = 180) -> tuple[list[float], float]:
    """Offline beat tracker (spectral-flux onsets + autocorrelation tempo grid).

    Returns ``(beat_times_seconds, bpm)``.  Purely local NumPy DSP.
    """
    x, sr = decode_audio(audio_path, 22050)
    hop, n_fft = 512, 1024
    n_frames = 1 + (len(x) - n_fft) // hop if len(x) >= n_fft else 0
    if n_frames < 16:
        return [], 0.0
    win = np.hanning(n_fft).astype(np.float32)
    idx = np.arange(n_fft)[None, :] + hop * np.arange(n_frames)[:, None]
    mag = np.abs(np.fft.rfft(x[idx] * win, axis=1)).astype(np.float32)
    # low-frequency weighted, log-compressed positive spectral flux
    # (kick drums & bass hits dominate; hi-hats are de-emphasised)
    logm = np.log1p(3.0 * mag)
    nb = mag.shape[1]
    wbin = (1.0 / (1.0 + np.arange(nb, dtype=np.float32) / 12.0)).astype(np.float32)
    flux = np.zeros(n_frames, dtype=np.float32)
    flux[1:] = (np.maximum(0.0, np.diff(logm, axis=0)) * wbin).sum(axis=1)
    fps = sr / float(hop)
    # local mean removal (≈0.75 s window) → onset peaks stand out above the bed
    w = max(5, int(round(fps * 0.75)))
    local = np.convolve(flux, np.ones(w, dtype=np.float32) / w, mode="same")
    env = np.maximum(0.0, flux - local)
    env /= float(env.max() or 1.0)
    env = np.convolve(env, np.array([0.25, 0.5, 0.25], dtype=np.float32), mode="same")
    if float(env.max()) < 1e-4:
        return [], 0.0

    # --- tempo via autocorrelation of the onset envelope
    e = env - env.mean()
    ac = np.correlate(e, e, mode="full")[len(e) - 1:]
    lo = max(2, int(fps * 60.0 / max_bpm))
    hi = min(len(ac) - 2, int(fps * 60.0 / min_bpm))
    period = 0.0
    strength = 0.0
    if hi > lo + 1 and ac[0] > 0:
        cand = []
        for lag in range(lo, hi + 1):
            s = ac[lag]
            if 2 * lag < len(ac):
                s += 0.5 * ac[2 * lag]
            if 3 * lag < len(ac):
                s += 0.25 * ac[3 * lag]
            cand.append((s, lag))
        cand.sort(reverse=True)
        _s, best = cand[0]
        # parabolic refinement around the best lag
        if lo < best < len(ac) - 1:
            a, b, c = ac[best - 1], ac[best], ac[best + 1]
            denom = (a - 2 * b + c)
            off = 0.5 * (a - c) / denom if abs(denom) > 1e-9 else 0.0
            period = best + max(-0.5, min(0.5, off))
        else:
            period = float(best)
        strength = float(ac[best] / ac[0])

    thr = max(0.06, 0.30 - 0.24 * float(sensitivity))
    min_gap = max(2, int(round(fps * 60.0 / max_bpm * 0.9)))

    def pick_peaks() -> list[int]:
        cands = [i for i in range(1, n_frames - 1)
                 if env[i] >= thr and env[i] >= env[i - 1] and env[i] > env[i + 1]]
        cands.sort(key=lambda i: -float(env[i]))
        chosen: list[int] = []
        for i in cands:
            if all(abs(i - j) >= min_gap for j in chosen):
                chosen.append(i)
        return sorted(chosen)

    if period >= lo * 0.8 and strength > 0.06:
        # --- phase search: which offset of the grid collects most onset energy?
        ip = max(2, int(round(period)))
        best_phi, best_score = 0, -1.0
        for phi in range(ip):
            grid = np.arange(phi, n_frames, period)
            score = sum(float(env[int(round(g)) - 1:int(round(g)) + 2].sum()) for g in grid
                        if 1 <= int(round(g)) < n_frames - 2)
            if score > best_score:
                best_score, best_phi = score, phi
        beats: list[int] = []
        g = float(best_phi)
        while g < n_frames - 1:
            gi = int(round(g))
            win_lo, win_hi = max(0, gi - int(round(fps * 0.07))), min(n_frames, gi + int(round(fps * 0.07)) + 1)
            seg = env[win_lo:win_hi]
            if float(seg.max()) >= thr * 0.7:
                # snap to the strongest nearby onset (shift forward past window pre-echo)
                beats.append(win_lo + int(np.argmax(seg)) + 1)
            g += period
        # add strong off-grid accents (e.g. fills / breaks)
        pk = pick_peaks()
        half = period * 0.35
        for p in pk:
            if env[p] >= thr * 1.8 and all(abs(p - b) > half for b in beats):
                beats.append(p)
        beats = sorted(set(beats))
        bpm = 60.0 * fps / period if period > 0 else 0.0
        if bpm > 0:
            while bpm < min_bpm * 0.92:
                bpm *= 2.0
            while bpm > max_bpm * 1.08:
                bpm /= 2.0
    else:
        beats = pick_peaks()
        bpm = 60.0 * fps / period if period > 0 else 0.0

    # de-duplicate hits closer than min_gap (keep stronger)
    beats.sort()
    clean: list[int] = []
    for b in beats:
        if clean and b - clean[-1] < min_gap:
            if env[b] > env[clean[-1]]:
                clean[-1] = b
        else:
            clean.append(b)
    # window-based onsets fire slightly early (the transient enters the tail of
    # the analysis window first) — compensate by half the FFT window.
    latency = (n_fft * 0.5) / float(sr)
    times = [round(b * hop / float(sr) + latency, 3) for b in clean]
    return times, float(round(bpm, 1))


# ---------------------------------------------------------------------------
# Scene-change detection (FFmpeg "scene" score on the select filter)
# ---------------------------------------------------------------------------
def detect_scene_cuts(video_path: str | Path, threshold: float = 0.30, min_len: float = 0.7,
                      max_cuts: int = 24) -> tuple[list[float], float]:
    """Return ``(cut_times_seconds, duration)`` — internal shot boundaries only."""
    dur = probe_duration(video_path)
    if Path(str(video_path)).suffix.lower() in IMAGE_EXTS:
        return [], dur
    cmd = [FFMPEG, "-hide_banner", "-nostats", "-i", str(video_path), "-an",
           "-vf", f"select='gt(scene,{float(threshold):.3f})',showinfo", "-f", "null", "-"]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=600, errors="replace")
    starts = [0.0]
    for m in re.finditer(r"pts_time:\s*([0-9]+(?:\.[0-9]+)?)", r.stderr or ""):
        t = float(m.group(1))
        if t <= 0.05:
            continue
        if t - starts[-1] >= min_len:
            starts.append(t)
    end = dur if dur > 0.1 else (starts[-1] + 1.0)
    if end - starts[-1] < min_len and len(starts) > 1:
        starts.pop()  # merge a tiny tail segment into the previous shot
    cuts = [t for t in starts[1:] if 0.12 < t < end - 0.12]
    if len(cuts) > max_cuts:
        step = len(cuts) / float(max_cuts)
        cuts = [cuts[int(i * step)] for i in range(max_cuts)]
    return [round(c, 3) for c in cuts], end


# ---------------------------------------------------------------------------
# Speech-to-text captions (faster-whisper, local cached model)
# ---------------------------------------------------------------------------
_WHISPER = None
_WHISPER_LOCK = threading.Lock()


def transcribe(path: str | Path, language: str = "en") -> list[tuple[float, float, str]]:
    """Transcribe a media file with the local faster-whisper model."""
    global _WHISPER
    try:
        from faster_whisper import WhisperModel
    except Exception as exc:  # pragma: no cover
        raise RuntimeError("faster-whisper is not installed") from exc
    x, _sr = decode_audio(path, 16000)
    with _WHISPER_LOCK:
        if _WHISPER is None:
            _WHISPER = WhisperModel(AI_WHISPER_MODEL, device="cpu", compute_type="int8",
                                    cpu_threads=AI_WHISPER_THREADS, local_files_only=True)
        segments, _info = _WHISPER.transcribe(
            x, language=language or None, beam_size=1, vad_filter=False,
            condition_on_previous_text=False, temperature=0.0)
        out: list[tuple[float, float, str]] = []
        for seg in segments:
            txt = " ".join(str(seg.text or "").split())
            if txt:
                out.append((max(0.0, float(seg.start)), max(0.0, float(seg.end)), txt))
    return out


# ---------------------------------------------------------------------------
# Text-to-speech voiceover (Windows SAPI, offline)
# ---------------------------------------------------------------------------
def list_voices() -> list[str]:
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                            "Add-Type -AssemblyName System.Speech; "
                            "$s=New-Object System.Speech.Synthesis.SpeechSynthesizer; "
                            "$s.GetInstalledVoices() | ForEach-Object { $_.VoiceInfo.Name }"],
                           capture_output=True, text=True, timeout=30)
        return [ln.strip() for ln in (r.stdout or "").splitlines() if ln.strip()]
    except Exception:
        return []


def synth_voice(text: str, out_path: str | Path, voice: str | None = None, rate: int = 0) -> Path:
    """Synthesize speech to a WAV file using Windows SAPI.  Returns ``out_path``."""
    text = " ".join(str(text or "").split())
    if not text:
        raise RuntimeError("Type a script for the voiceover first")
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    try:
        if out.exists():
            out.unlink()
    except Exception:
        pass
    voice = str(voice or AI_TTS_VOICE or "")
    rate = max(-10, min(10, int(rate)))
    q_out = str(out).replace("'", "''")
    q_txt = text.replace("'", "''")
    q_voice = voice.replace("'", "''")
    sel = f"try {{ $s.SelectVoice('{q_voice}') }} catch {{}}; " if voice else ""
    script = ("Add-Type -AssemblyName System.Speech; "
              "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
              f"{sel}$s.Rate = {rate}; $s.Volume = 100; "
              f"$s.SetOutputToWaveFile('{q_out}'); $s.Speak('{q_txt}'); $s.Dispose()")
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                       capture_output=True, text=True, timeout=180)
    if r.returncode != 0 or not out.is_file() or out.stat().st_size < 200:
        raise RuntimeError("Voiceover synthesis failed: " + ((r.stderr or r.stdout or "").strip()[:180]))
    return out


# ---------------------------------------------------------------------------
# Frame sampling helpers (looks / style)
# ---------------------------------------------------------------------------
def _grab(video_path: str | Path, t: float, sw: int = 64, sh: int = 36) -> np.ndarray | None:
    cmd = [FFMPEG, "-hide_banner", "-loglevel", "error"]
    if t > 0.02:
        cmd += ["-ss", f"{t:.3f}"]
    cmd += ["-i", str(video_path), "-frames:v", "1", "-vf", f"scale={sw}:{sh}:flags=area",
            "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"]
    r = subprocess.run(cmd, capture_output=True, timeout=40)
    if r.returncode != 0 or len(r.stdout) < sw * sh * 3:
        return None
    return np.frombuffer(r.stdout[: sw * sh * 3], dtype=np.uint8).reshape(sh, sw, 3).astype(np.float32) / 255.0


def frame_stats(video_path: str | Path, duration: float | None = None) -> dict:
    """Luma / saturation / contrast / warmth averages over up to 3 sample frames."""
    p = Path(str(video_path))
    dur = probe_duration(p) if duration is None else float(duration)
    if p.suffix.lower() in IMAGE_EXTS:
        times = [0.0]
    else:
        d = max(0.2, dur or 1.0)
        times = [d * 0.2, d * 0.5, d * 0.8]
    lumas, sats, conts, warms = [], [], [], []
    for t in times:
        a = _grab(p, t)
        if a is None:
            continue
        r, g, b = a[..., 0], a[..., 1], a[..., 2]
        y = 0.2126 * r + 0.7152 * g + 0.0722 * b
        mx, mn = a.max(axis=-1), a.min(axis=-1)
        sat = np.where(mx > 1e-4, (mx - mn) / np.maximum(mx, 1e-4), 0.0)
        lumas.append(float(y.mean()))
        sats.append(float(sat.mean()))
        conts.append(float(y.std()))
        warms.append(float((r - b).mean()))
    if not lumas:
        return {"ok": False}
    return {"ok": True, "luma": float(np.mean(lumas)), "sat": float(np.mean(sats)),
            "contrast": float(np.mean(conts)), "warmth": float(np.mean(warms))}


def suggest_enhance_look(stats: dict) -> tuple[str, str]:
    """Pick a catalog look for an under-exposed / flat / dull clip.  Returns (look, reason)."""
    if not stats.get("ok"):
        return "Cinematic", "balanced cinematic grade"
    luma, sat, con, warm = stats["luma"], stats["sat"], stats["contrast"], stats["warmth"]
    if luma < 0.30:
        return ("Instagram Bright", "clip is dark — brightened and lifted")
    if con < 0.14:
        return ("High Contrast", "flat image — contrast boosted")
    if sat < 0.22:
        return ("Saturated", "muted colours — vibrance boosted")
    if luma > 0.74:
        return ("Muted", "over-bright image — toned down")
    if warm > 0.10:
        return ("Cool", "heavy warm cast — cooled to neutral")
    if warm < -0.10:
        return ("Warm", "heavy cool cast — warmed to neutral")
    return ("Cinematic", "balanced cinematic grade")

STYLE_MATCH_LOOKS = [
    ("Teal & Orange", "blockbuster teal-and-orange contrast"),
    ("Warm Amber", "golden-hour warmth"),
    ("Teal & Magenta", "neon pop palette"),
    ("Cinematic Noir", "moody high-contrast noir"),
    ("Vintage", "soft nostalgic film"),
    ("Golden Hour", "sun-drenched glow"),
]


def pick_style_match(stats: dict, index: int = 0) -> tuple[str, str]:
    """Pick the next style-match look (rotates through the presets)."""
    name, why = STYLE_MATCH_LOOKS[int(index) % len(STYLE_MATCH_LOOKS)]
    return name, why


def corner_color(video_path: str | Path, t: float = 0.0) -> str | None:
    """Median colour of the four frame corners as ``#rrggbb`` (backdrop key colour)."""
    a = _grab(video_path, t, 48, 27)
    if a is None:
        return None
    patches = np.concatenate([a[:3, :3].reshape(-1, 3), a[:3, -3:].reshape(-1, 3),
                              a[-3:, :3].reshape(-1, 3), a[-3:, -3:].reshape(-1, 3)], axis=0)
    med = np.median(patches, axis=0)
    r, g, b = (int(max(0, min(255, round(float(v) * 255)))) for v in med)
    return f"#{r:02x}{g:02x}{b:02x}"


# ---------------------------------------------------------------------------
# Silence detection (FFmpeg silencedetect)
# ---------------------------------------------------------------------------
def detect_silences(audio_path: str | Path, noise_db: float = -35.0, min_dur: float = 0.4) -> list[tuple[float, float]]:
    """Return ``(start, end)`` seconds of silent gaps found by FFmpeg."""
    cmd = [FFMPEG, "-hide_banner", "-nostats", "-i", str(audio_path), "-vn",
           "-af", f"silencedetect=noise={noise_db}dB:d={min_dur}", "-f", "null", "-"]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=600, errors="replace")
    out: list[tuple[float, float]] = []
    start = None
    for line in (r.stderr or "").splitlines():
        if "silence_start:" in line:
            try:
                start = float(line.split("silence_start:")[1].split()[0])
            except Exception:
                start = None
        elif "silence_end:" in line and start is not None:
            try:
                end = float(line.split("silence_end:")[1].split("|")[0].split()[0])
                if end - start >= 0.05:
                    out.append((start, end))
            except Exception:
                pass
            start = None
    return out


# ---------------------------------------------------------------------------
# Typed-script captions (no speech recognition required)
# ---------------------------------------------------------------------------
def script_to_captions(script: str, total: float | None = None, cps: float = 2.7,
                       max_words: int = 7) -> list[tuple[float, float, str]]:
    """Split a typed script into timed caption lines (start, end, text)."""
    text = " ".join(str(script or "").split())
    if not text:
        return []
    parts = re.split(r"(?<=[.!?])\s+|(?<=[,;:])\s+", text)
    chunks: list[str] = []
    for part in parts:
        words = part.split()
        if not words:
            continue
        while len(words) > max_words:
            cut = max_words
            # try to break at a natural word boundary for lines a bit shorter
            chunks.append(" ".join(words[:cut]))
            words = words[cut:]
        if words:
            chunks.append(" ".join(words))
    lines = [c.strip() for c in chunks if c.strip()]
    if not lines:
        return []
    weights = [max(2, len(l.split()) + 1) for l in lines]
    raw = [w / cps for w in weights]
    total_raw = sum(raw)
    if total is not None and total > 0:
        scale = float(total) / total_raw
        raw = [d * scale for d in raw]
    out: list[tuple[float, float, str]] = []
    t = 0.0
    for line, d in zip(lines, raw):
        d = max(0.45, d)
        out.append((round(t, 3), round(t + d, 3), line))
        t += d
    return out


def hex_close(a: str, b: str, tol: float = 48.0) -> bool:
    try:
        av = np.array([int(str(a).lstrip("#")[i:i + 2], 16) for i in (0, 2, 4)], dtype=np.float32)
        bv = np.array([int(str(b).lstrip("#")[i:i + 2], 16) for i in (0, 2, 4)], dtype=np.float32)
        return float(np.abs(av - bv).max()) <= tol
    except Exception:
        return False
