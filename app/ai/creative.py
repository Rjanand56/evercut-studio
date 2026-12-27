"""Creative AI generators — titles/text, music, sound effects, transitions, effects.

Every generator works **fully offline** with built-in keyword scoring over the
bundled catalogs.  When the user has enabled an external AI provider in
*Software Settings → AI & API*, the generator first asks the provider for a
refined JSON spec, validates it against the catalog/format rules, and only
falls back to the offline result if anything goes wrong.

All functions here are synchronous and thread-safe (no Tk calls) so the UI can
run them in worker threads.
"""
from __future__ import annotations

import hashlib
import re
import time
import urllib.parse
import wave
from pathlib import Path

import numpy as np

from .. import catalog, config
from . import providers

# ---------------------------------------------------------------------------
# Small shared helpers
# ---------------------------------------------------------------------------


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9']+", str(text or "").lower())


def _score(prompt: str, keywords: dict[str, list[str]], default: float = 0.0) -> dict[str, float]:
    """Score keyword groups against a prompt."""
    low = str(prompt or "").lower()
    out: dict[str, float] = {}
    for key, words in keywords.items():
        s = default
        for w in words:
            if " " in w:
                if w in low:
                    s += 3.0
            elif re.search(r"\b" + re.escape(w) + r"\b", low):
                s += 1.0
        out[key] = s
    return out


def _best(prompt: str, table: dict[str, list[str]], default: str,
          extra_weights: dict[str, float] | None = None) -> str:
    scores = _score(prompt, {k: list(v) for k, v in table.items()})
    if extra_weights:
        for k, v in extra_weights.items():
            scores[k] = scores.get(k, 0.0) + v
    best = max(scores.items(), key=lambda kv: kv[1]) if scores else (default, 0.0)
    return best[0] if best[1] > 0 else default


def _slug(text: str, maxlen: int = 36) -> str:
    s = re.sub(r"[^A-Za-z0-9]+", "_", str(text or "")).strip("_")
    return (s[:maxlen].rstrip("_") or "ai")


def _external_json(prompt_l, system, want: dict, max_tokens: int = 500) -> dict | None:
    """Ask the configured external AI for a JSON spec; None when unavailable."""
    if not providers.external_available(for_creative=True):
        return None
    try:
        data = providers.complete_json(
            prompt_l, system=system, max_tokens=max_tokens, temperature=0.5)
        if not isinstance(data, dict):
            return None
        return data
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Titles / text styles
# ---------------------------------------------------------------------------
_TITLE_STYLES = {
    # style -> (font, box, box_color, shadow, animation, color, outline)
    "lower_third": ("Segoe UI", True, "#0e7490", True, "Fade", "#ffffff", 0),
    "centered": ("Segoe UI", False, "#101418", True, "Fade", "#ffffff", 0),
    "cinematic": ("Georgia", False, "#101418", True, "Fade", "#ffffff", 0),
    "neon": ("Segoe UI", False, "#101418", True, "Fade", "#5fe9db", 2),
    "glitch": ("Arial Black", False, "#101418", False, "Fade", "#ff4d8d", 2),
    "bold": ("Impact", True, "#101418", True, "Slide Up", "#ffd166", 0),
    "caption": ("Segoe UI", True, "#000000", True, "Fade", "#ffffff", 0),
    "social": ("Arial Black", True, "#7c3aed", True, "Slide Up", "#ffffff", 0),
    "minimal": ("Segoe UI", False, "#101418", False, "Fade", "#ffffff", 0),
    "retro": ("Georgia", True, "#5b3a16", True, "Fade", "#ffe3b3", 0),
    "tech": ("Consolas", False, "#101418", True, "Fade", "#7dd3fc", 1),
}

_TITLE_KEYWORDS = {
    "neon": ["neon", "glow", "cyber", "cyberpunk", "night club", "club"],
    "glitch": ["glitch", "rgb", "error", "vhs", "distort", "gaming", "game", "esports"],
    "cinematic": ["cinematic", "movie", "film", "epic", "trailer", "drama", "title card"],
    "lower_third": ["lower third", "name", "interview", "introducing"],
    "caption": ["caption", "subtitle", "subtitles", "lyrics", "explain", "quote"],
    "social": ["tiktok", "instagram", "reel", "shorts", "youtube", "viral", "story"],
    "bold": ["bold", "big", "huge", "sale", "offer", "promo", "breaking", "urgent", "important"],
    "retro": ["retro", "vintage", "old", "80s", "70s", "nostalgia", "classic"],
    "tech": ["tech", "coding", "code", "digital", "futuristic", "sci-fi", "science fiction"],
    "minimal": ["minimal", "minimalist", "clean", "simple", "elegant", "calm"],
    "centered": ["center", "centred", "welcome", "hello", "big title", "main title"],
}


def _clean_text_content(raw: str) -> str:
    t = " ".join(str(raw or "").split())
    # Strip surrounding quotes the user may have typed
    if len(t) >= 2 and t[0] == t[-1] and t[0] in "\"'“”":
        t = t[1:-1].strip()
    return t[:140]


def _extract_content(prompt: str, style: str) -> str:
    p = str(prompt or "").strip()
    # Explicit text after a colon / quote wins
    m = re.search(r"[:\-]\s*['\"“]([^'\"”]{2,120})['\"”]", p)
    if m:
        return _clean_text_content(m.group(1))
    m = re.search(r"[:]\s*(.+)$", p)
    if m and len(m.group(1).strip()) >= 2:
        return _clean_text_content(m.group(1))
    # Otherwise strip style words and keep the meaningful remainder
    noise = set()
    for words in _TITLE_KEYWORDS.values():
        for w in words:
            noise.update(w.split())
    noise.update(["a", "an", "the", "text", "title", "style", "make", "create", "add", "for",
                  "me", "please", "with", "saying", "that", "says", "writing", "video", "clip"])
    keep = [w for w in _words(p) if w not in noise]
    content = " ".join(keep).strip()
    if content:
        # Title-case short phrases like a headline, keep long lines as-is
        if len(content.split()) <= 6:
            content = content.title()
        return _clean_text_content(content)
    return "Your Title Here"


def generate_title(prompt: str, text: str | None = None) -> dict:
    """Create a catalog-shaped title entry from a plain-language prompt.

    Returns ``{"name": ..., "cat": "AI Generated", "text": {...style...}}``
    ready for ``MainWindow.add_title``.
    """
    p = str(prompt or "").strip()
    style = _best(p, _TITLE_KEYWORDS, "centered")
    content = _clean_text_content(text) if text else _extract_content(p, style)
    font, box, box_color, shadow, anim, color, outline = _TITLE_STYLES.get(
        style, _TITLE_STYLES["centered"])
    size_map = {"caption": 36, "lower_third": 40, "social": 48, "cinematic": 56,
                "centered": 58, "neon": 60, "bold": 62, "glitch": 64}
    size = size_map.get(style, 52)
    # Longer lines need a smaller font to fit
    if len(content) > 60:
        size = max(28, size - 14)
    elif len(content) > 38:
        size = max(32, size - 8)

    # Optional external refinement (validated; offline result stays as fallback)
    ext = _external_json(
        f"User wants a video text/title. Prompt: {p!r}. Text on screen: {content!r}. "
        f"Offline style guess: {style}. Reply ONLY with compact JSON: "
        '{"font":"Segoe UI|Georgia|Impact|Arial Black|Consolas","size":int 28-84,'
        '"color":"#rrggbb","box":bool,"box_color":"#rrggbb","box_opacity":0-1,'
        '"shadow":bool,"bold":bool,"italic":bool,"align":"left|center|right",'
        '"animation":"None|Fade|Slide Up|Slide Down|Slide Left|Slide Right","outline":int 0-4}',
        system="You design video title styles. Answer with JSON only.",
        want={})
    if ext:
        if str(ext.get("font") or "") in config.FONT_NAMES:
            font = str(ext["font"])
        col = str(ext.get("color") or "")
        if re.fullmatch(r"#[0-9a-fA-F]{6}", col):
            color = col
        bc = str(ext.get("box_color") or "")
        if re.fullmatch(r"#[0-9a-fA-F]{6}", bc):
            box_color = bc
        if isinstance(ext.get("box"), bool):
            box = ext["box"]
        if isinstance(ext.get("shadow"), bool):
            shadow = ext["shadow"]
        if ext.get("animation") in catalog.ANIMATIONS:
            anim = str(ext["animation"])
        if ext.get("align") in ("left", "center", "right"):
            align = str(ext["align"])
        else:
            align = None
        try:
            size = max(26, min(88, int(float(ext.get("size", size)))))
        except Exception:
            pass
        try:
            outline = max(0, min(4, int(float(ext.get("outline", outline)))))
        except Exception:
            pass
        bold_ext, italic_ext = ext.get("bold"), ext.get("italic")
    else:
        align, bold_ext, italic_ext = None, None, None

    if style == "lower_third":
        align = align or "left"; x, y = 0.22, 0.80
    elif style == "caption":
        align = align or "center"; x, y = 0.5, 0.88
    else:
        align = align or "center"; x, y = 0.5, 0.5

    style_dict = {
        "content": content, "font": font, "size": int(size), "color": color,
        "bold": True if bold_ext is None else bool(bold_ext),
        "italic": False if italic_ext is None else bool(italic_ext),
        "align": align, "x": x, "y": y, "shadow": bool(shadow),
        "box": bool(box), "box_color": box_color,
        "box_opacity": 0.75 if style == "caption" else 0.85,
        "outline": int(outline), "outline_color": "#000000", "animation": anim,
    }
    return {"name": f"AI Title — {_slug(content, 24).replace('_', ' ').title()}",
            "cat": "AI Generated", "text": style_dict, "_ai_style": style}


# ---------------------------------------------------------------------------
# Transitions & effects (prompt → best existing catalog entry)
# ---------------------------------------------------------------------------
_TRANSITION_KEYWORDS = {
    "Fade": ["fade", "smooth", "soft", "gentle", "calm"],
    "Fade to Black": ["black", "dark", "night"],
    "Fade to White": ["white", "bright", "flash"],
    "Dissolve": ["dissolve", "dreamy", "memory", "flashback"],
    "Wipe Left": ["wipe", "push"],
    "Slide Left": ["slide", "sideways"],
    "Zoom In": ["zoom", "punch", "impact", "energetic", "fast"],
    "Pixelize": ["pixel", "digital", "tech", "glitch"],
    "Blur Horizontal": ["blur", "fast cut", "whip"],
    "Circle Open": ["circle", "round", "spotlight"],
    "Radial Wipe": ["radial", "spin", "clock", "rotate"],
    "Barn Doors Open": ["doors", "theatre", " reveal"],
    "Squeeze Horizontal": ["squeeze", "squash"],
    "Cover Left": ["cover", "news", "broadcast"],
    "Reveal Left": ["reveal", "uncover"],
}


def pick_transition(prompt: str) -> tuple[str, str]:
    """Return (transition_name, reason) for a plain-language prompt."""
    p = str(prompt or "").lower()
    scores = {name: 0.0 for name in _TRANSITION_KEYWORDS}
    for name, words in _TRANSITION_KEYWORDS.items():
        for w in words:
            if w in p:
                scores[name] += 2.0 if " " in w else 1.0
    # Semantic nods
    if any(w in p for w in ("wedding", "romantic", "love", "soft")):
        scores["Dissolve"] += 2.0; scores["Fade"] += 1.0
    if any(w in p for w in ("travel", "journey", "vlog")):
        scores["Slide Left"] += 1.5; scores["Wipe Left"] += 1.0
    if any(w in p for w in ("music", "beat", "party", "dance")):
        scores["Zoom In"] += 2.0
    if any(w in p for w in ("horror", "scary", "dark")):
        scores["Fade to Black"] += 2.0
    best_name, best_score = max(scores.items(), key=lambda kv: kv[1])
    if best_score <= 0:
        return "Fade", "No strong match in your words — Fade suits almost any cut."
    return best_name, f"Matched “{best_name}” to your prompt."


_EFFECT_KEYWORDS: dict[str, list[str]] = {
    "Warm": ["warm", "sunny", "cozy", "golden", "summer"],
    "Cool": ["cool", "cold", "winter", "blue", "fresh"],
    "Vintage": ["vintage", "retro", "old film", "nostalgic", "70s", "80s"],
    "Cinematic": ["cinematic", "movie", "film", "epic", "blockbuster"],
    "Teal & Orange": ["teal", "orange", "blockbuster", "hollywood"],
    "High Contrast": ["contrast", "punchy", "bold", "dramatic"],
    "Saturated": ["saturated", "vivid", "colorful", "colourful", "bright colors"],
    "Muted": ["muted", "soft", "pastel", "calm", "gentle", "understated"],
    "Faded": ["faded", "washed", "dreamy", "soft light"],
    "Night": ["night", "dark", "moody", "evening"],
    "Portrait": ["portrait", "skin", "beauty", "wedding"],
    "Landscape": ["landscape", "nature", "travel", "outdoor", "scenery"],
    "Monochrome Gray": ["black and white", "b&w", "monochrome", "grayscale", "greyscale"],
    "Sepia Tone": ["sepia", "old photo", "ancient"],
    "Instagram Pastel": ["pastel", "instagram", "aesthetic", "cute"],
    "Instagram Bright": ["bright", "instagram", "cheerful", "happy"],
    "Wedding Dream": ["wedding", "romantic", "love", "bride"],
    "TikTok Glow": ["tiktok", "glow", "viral", "influencer"],
    "Corporate Clean": ["corporate", "business", "professional", "clean", "office"],
    "YouTube Vibrant": ["youtube", "vibrant", "energetic"],
}


def pick_effect(prompt: str) -> tuple[str, str]:
    """Return (look_name, reason) — always an existing catalog LOOK."""
    p = str(prompt or "").lower()
    scores: dict[str, float] = {}
    for name, words in _EFFECT_KEYWORDS.items():
        s = 0.0
        for w in words:
            if w in p:
                s += 2.0 if " " in w else 1.0
        if s:
            scores[name] = s
    # Direct name match (user types an exact look name)
    for lk in catalog.LOOKS:
        if lk["name"].lower() == p or lk["name"].lower() in p:
            scores[lk["name"]] = scores.get(lk["name"], 0.0) + 5.0
    if not scores:
        return "Cinematic", "No strong match — Cinematic is a safe, popular grade."
    best = max(scores.items(), key=lambda kv: kv[1])[0]
    if best not in catalog.LOOK_BY_NAME:
        return "Cinematic", "No strong match — Cinematic is a safe, popular grade."
    return best, f"Matched “{best}” to your prompt."


# ---------------------------------------------------------------------------
# Music generation (numpy → WAV, offline)
# ---------------------------------------------------------------------------
_SCALES = {
    "major": [0, 2, 4, 5, 7, 9, 11],
    "minor": [0, 2, 3, 5, 7, 8, 10],
    "dorian": [0, 2, 3, 5, 7, 9, 10],
    "pentatonic": [0, 2, 4, 7, 9],
}
_CHORDS = {
    "major": [(0, 4, 7), (5, 9, 12), (7, 11, 14), (9, 12, 16)],
    "minor": [(0, 3, 7), ( -4, 0, 3), (5, 8, 12), (7, 10, 14)],
    "dorian": [(0, 3, 7), (2, 5, 9), (5, 9, 12), (7, 10, 14)],
    "pentatonic": [(0, 4, 7), (7, 11, 14), (9, 12, 16), (4, 7, 11)],
}
_MOODS = {
    "happy": ("major", 112, 0.09), "upbeat": ("major", 120, 0.09),
    "energetic": ("major", 128, 0.10), "chill": ("minor", 84, 0.07),
    "lofi": ("dorian", 72, 0.06), "lo-fi": ("dorian", 72, 0.06), "calm": ("pentatonic", 76, 0.06),
    "sad": ("minor", 68, 0.06), "emotional": ("minor", 70, 0.07), "dark": ("minor", 80, 0.08),
    "epic": ("minor", 92, 0.09), "cinematic": ("dorian", 86, 0.07),
    "corporate": ("major", 100, 0.07), "business": ("major", 96, 0.07),
    "funny": ("major", 104, 0.09), "playful": ("pentatonic", 108, 0.08),
    "retro": ("major", 104, 0.08), "vintage": ("dorian", 88, 0.07),
    "night": ("minor", 78, 0.07), "sleep": ("pentatonic", 64, 0.05),
}


def _mood_for(prompt: str) -> tuple[str, str, int, float]:
    p = str(prompt or "").lower()
    for key, (scale, bpm, amp) in _MOODS.items():
        if key in p:
            return key, scale, bpm, amp
    if any(w in p for w in ("workout", "gym", "run", "sport")):
        return "energetic", "major", 130, 0.10
    if any(w in p for w in ("wedding", "love", "romantic")):
        return "emotional", "major", 76, 0.07
    if any(w in p for w in ("travel", "adventure", "journey")):
        return "upbeat", "major", 108, 0.08
    return "chill", "minor", 84, 0.07


def generate_music(prompt: str, seconds: float = 16.0, out_dir: str | Path | None = None) -> Path:
    """Render a short royalty-free loop WAV from a mood prompt (numpy synth)."""
    prompt = str(prompt or "chill background music")
    mood, scale_name, bpm, amp = _mood_for(prompt)
    seconds = max(4.0, min(60.0, float(seconds or 16.0)))
    sr = 44100
    n = int(sr * seconds)
    t = np.arange(n, dtype=np.float64) / sr
    beat = 60.0 / bpm
    root_hz = 130.81  # C3
    chords = _CHORDS.get(scale_name, _CHORDS["minor"])
    # deterministic variation from the prompt
    seed = int(hashlib.sha1(prompt.lower().encode()).hexdigest()[:6], 16) % 997
    rng = np.random.default_rng(seed)
    order = list(range(len(chords)))
    rng.shuffle(order)

    sig = np.zeros(n, dtype=np.float64)
    n_beats = int(seconds / beat) + 1
    # chord pads (one chord per bar of 4 beats)
    for i in range(n_beats):
        bar_root = chords[order[(i // 4) % len(order)]]
        start = int(i * beat * sr)
        end = min(n, int((i + 1) * beat * sr))
        if start >= n:
            break
        seg_t = t[start:end] - t[start]
        env = np.minimum(1.0, seg_t * 8.0) * np.minimum(1.0, (beat - seg_t) * 8.0 + 0.2)
        for semi in bar_root:
            f = root_hz * (2.0 ** (semi / 12.0))
            sig[start:end] += amp * 0.5 * np.sin(2 * np.pi * f * t[start:end]) * env
            sig[start:end] += amp * 0.22 * np.sin(2 * np.pi * 2 * f * t[start:end]) * env
        # soft kick on every beat
        blen = int(0.16 * sr)
        bend = min(n, start + blen)
        bt = np.arange(bend - start) / sr
        sig[start:bend] += amp * 1.15 * np.sin(2 * np.pi * 55.0 * bt) * np.exp(-bt * 22.0)
        # hat-ish tick on off-beats
        if i % 2 == 1 and bend < n:
            hstart = start + int(beat * sr * 0.5)
            hend = min(n, hstart + int(0.04 * sr))
            ht = np.arange(hend - hstart) / sr
            sig[hstart:hend] += amp * 0.35 * np.sin(2 * np.pi * 6200.0 * ht) * np.exp(-ht * 90.0)
    # gentle fade in/out
    fade = min(int(0.6 * sr), n // 4)
    if fade > 0:
        ramp = np.linspace(0.0, 1.0, fade)
        sig[:fade] *= ramp
        sig[-fade:] *= ramp[::-1]
    peak = float(np.max(np.abs(sig))) or 1.0
    sig = sig / peak * 0.72
    stereo = np.column_stack([sig, sig])
    pcm = (np.clip(stereo, -1.0, 1.0) * 32767).astype(np.int16)
    dest_dir = Path(out_dir) if out_dir else Path(config.MUSIC_DIR)
    dest_dir.mkdir(parents=True, exist_ok=True)
    name = f"ai_music_{_slug(prompt)}_{time.strftime('%H%M%S')}.wav"
    out = dest_dir / name
    with wave.open(str(out), "wb") as w:
        w.setnchannels(2); w.setsampwidth(2); w.setframerate(sr)
        w.writeframes(pcm.tobytes())
    return out


def generate_sfx(prompt: str, out_dir: str | Path | None = None) -> Path:
    """Render a tiny whoosh/pop/click/ding WAV from a one-word prompt."""
    p = str(prompt or "whoosh").lower()
    sr = 44100
    if any(w in p for w in ("ding", "bell", "chime", "success", "notify", "alert")):
        n = int(0.7 * sr); t = np.arange(n) / sr
        sig = (np.sin(2 * np.pi * 880.0 * t) + 0.5 * np.sin(2 * np.pi * 1318.0 * t)) * np.exp(-t * 4.5) * 0.5
        name = "ding"
    elif any(w in p for w in ("pop", "bubble", "blop")):
        n = int(0.22 * sr); t = np.arange(n) / sr
        f = 320.0 + 520.0 * np.exp(-t * 30.0)
        sig = np.sin(2 * np.pi * np.cumsum(f) / sr) * np.exp(-t * 18.0) * 0.6
        name = "pop"
    elif any(w in p for w in ("click", "tap", "type", "key")):
        n = int(0.09 * sr); t = np.arange(n) / sr
        sig = (np.sin(2 * np.pi * 2400.0 * t) + 0.4 * np.sin(2 * np.pi * 900.0 * t)) * np.exp(-t * 60.0) * 0.5
        name = "click"
    elif any(w in p for w in ("swoosh", "swish", "wind", "air")):
        n = int(0.5 * sr); t = np.arange(n) / sr
        rng = np.random.default_rng(7)
        noise = rng.standard_normal(n)
        env = np.sin(np.pi * t / 0.5) ** 2
        sig = noise * env * 0.4
        name = "swoosh"
    else:  # whoosh default
        n = int(0.45 * sr); t = np.arange(n) / sr
        f = 180.0 + 900.0 * (t / 0.45)
        sig = np.sin(2 * np.pi * np.cumsum(f) / sr) * np.sin(np.pi * t / 0.45) ** 1.5 * 0.45
        name = "whoosh"
    peak = float(np.max(np.abs(sig))) or 1.0
    sig = sig / peak * 0.7
    stereo = np.column_stack([sig, sig])
    pcm = (np.clip(stereo, -1.0, 1.0) * 32767).astype(np.int16)
    dest_dir = Path(out_dir) if out_dir else Path(config.SFX_DIR)
    dest_dir.mkdir(parents=True, exist_ok=True)
    out = dest_dir / f"ai_sfx_{name}_{time.strftime('%H%M%S')}.wav"
    with wave.open(str(out), "wb") as w:
        w.setnchannels(2); w.setsampwidth(2); w.setframerate(sr)
        w.writeframes(pcm.tobytes())
    return out


# ---------------------------------------------------------------------------
# Stock-media helpers (used by the Online Store / Media tab)
# ---------------------------------------------------------------------------
def suggest_stock_query(prompt: str) -> str:
    """Turn a brief like “b-roll of a city at night” into a clean search query."""
    p = " ".join(str(prompt or "").split())
    if not p:
        return ""
    # External rephrase when available (kept short and safe)
    ext = _external_json(
        f"Rewrite this video stock-media request as a short 2-5 word visual search query. "
        f"Request: {p!r}. Reply ONLY with JSON {{\"query\": \"...\"}}.",
        system="You write short visual search queries. JSON only.",
        want={}, max_tokens=120)
    if ext and isinstance(ext.get("query"), str) and ext["query"].strip():
        q = " ".join(ext["query"].split())[:80]
        if q:
            return q
    drop = {"make", "create", "find", "search", "get", "download", "need", "want", "a", "an",
            "the", "please", "some", "of", "for", "my", "video", "footage", "b-roll", "broll",
            "stock", "clip", "clips", "photo", "picture", "image", "audio", "music", "song",
            "show", "me", "about", "with"}
    words = [w for w in _words(p) if w not in drop]
    return " ".join(words[:6]) or p[:60]


def text_to_video_prompt(prompt: str) -> dict:
    """Plan a text-to-video request: search queries for stock + a motion brief.

    Offline-first: returns stock search queries the Online Store can run and a
    Motion Graphics headline so the editor can build a real clip immediately.
    """
    q = suggest_stock_query(prompt)
    return {
        "prompt": str(prompt or ""),
        "stock_queries": [q] if q else [],
        "headline": _extract_content(str(prompt or ""), "bold"),
        "note": "Search the Online Store with the query, add one result, "
                "then add the headline as an animated title.",
    }


__all__ = [
    "generate_title", "pick_transition", "pick_effect", "generate_music", "generate_sfx",
    "suggest_stock_query", "text_to_video_prompt",
]
