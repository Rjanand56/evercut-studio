"""AI Transcription and TTS using faster-whisper and Windows SAPI.

- Auto-caption subtitles as SRT
- Offline TTS for voiceovers using Windows Speech API
- Direct audio transcribe (requires float32 mono 16kHz input)
- Speech recognition file IO

All operations are local; no network calls.
"""

from __future__ import annotations

import subprocess
import textwrap
from pathlib import Path
from typing import Literal
import numpy as np

try:
    import faster_whisper
    import wave
except Exception:
    faster_whisper = None
    wave = None

from ..config import AI_WHISPER_MODEL, AI_WHISPER_THREADS
from ..project import new_id


class WhisperEngine:
    """faster-whisper model wrapper."""

    def __init__(self, workdir: Path | None = None) -> None:
        if faster_whisper is None:
            raise RuntimeError("faster_whisper missing; run: pip install faster-whisper")
        self.workdir = workdir or Path(".").resolve()
        self.model = faster_whisper.WhisperModel(
            model_name=AI_WHISPER_MODEL, device="cpu",
            compute_type="int8", cpu_threads=AI_WHISPER_THREADS
        )

    def transcribe(self, audio_bytes: bytes) -> tuple[list[tuple[float, float, str]], float]:
        """Transcribe audio bytes (float32 mono 16kHz).

        Returns: (segments, duration)
        segments: [(start, end, text), ...]
        """
        options = faster_whisper.transcribe.TranscribeOptions(
            beam_size=1, language="en", vad_filter=False
        )
        segments, info = self.model.transcribe(
            np.frombuffer(audio_bytes, dtype=np.float32),
            verbose=False, FP16=0, _strategy="lazy", **options
        )
        text_fmt = []
        for seg in segments:
            text_fmt.append((seg.start, seg.end, seg.text.strip()))
        return text_fmt, info.duration


class TTS:
    """Windows SAPI TTS for voiceover recording."""

    @staticmethod
    def synthesize(output_path: str, text: str, voice: str = "Microsoft Zira Desktop") -> None:
        """Generate voiceover WAV using Windows SAPI.

        Parameters
        ----------
        output_path: str
            Destination .wav file.
        text: str
            Text to speak.
        voice: str, optional
            Windows voice name.
        """
        script = textwrap.dedent(f'''\
            Add-Type -AssemblyName System.Speech
            $s = New-Object System.Speech.Synthesis.SpeechSynthesizer
            $s.SelectVoice("{voice}")
            $s.SetOutputToWaveFile("{output_path}")
            $s.Speak("{text}")
            $s.Dispose()
        ''')
        result = subprocess.run(["powershell", "-NoProfile", "-Command", script],
                                 capture_output=True, text=True)
        if result.returncode != 0:
            raise RuntimeError(f"SAPI TTS failed: {result.stderr}")


def write_srt(clip_id: str, segments: list[tuple[float, float, str]]) -> Path:
    """Write an SRT file for a clip.

    Returns the path to the created .srt file.
    """
    out_path = Path.cwd() / f"{clip_id}.srt"
    lines = []
    for i, (start, end, txt) in enumerate(segments, 1):
        # format timestamps as HH:MM:SS,mmm
        def fmt(t: float) -> str:
            hrs = int(t // 3600)
            mins = int((t % 3600) // 60)
            secs = int(t % 60)
            ms = int(round((t - int(t)) * 1000))
            return f"{hrs:02d}:{mins:02d}:{secs:02d},{ms:03d}"
        lines.append(str(i))
        lines.append(f"{fmt(start)} --> {fmt(end)}")
        lines.append(txt)
        lines.append("")
    out_path.write_text("\n".join(lines), encoding="utf-8")
    return out_path


def detect_silence(audio_path: Path, threshold: float = -50.0, min_duration: float = 0.3) -> list[tuple[float, float]]:
    """Detect silence intervals using ffmpeg's silencedetect filter.

    Returns a list of (start, end) times for each silence segment.
    """
    cmd = [
        "ffmpeg", "-hide_banner", "-i", str(audio_path),
        "-af", f"silencedetect=n={threshold}dB:d={min_duration}",
        "-f", "null", "-"
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    silences = []
    start = None
    for line in proc.stderr.splitlines():
        if "silence_start" in line:
            try:
                start = float(line.split("silence_start: ")[1])
            except Exception:
                continue
        if "silence_end" in line and start is not None:
            parts = line.split("silence_end: ")[1].split(" | ")
            try:
                end = float(parts[0])
                silences.append((start, end))
            except Exception:
                pass
            start = None
    return silences
