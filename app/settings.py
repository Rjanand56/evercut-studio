"""Persistent application settings for EverCut Studio 2.0.

Everything the user can change in *Software Settings* lives in a single JSON
file (``.cache/settings.json``).  API keys are stored there in plain text —
the file never leaves this computer.  All helpers are thread-safe.
"""
from __future__ import annotations

import copy
import json
import os
import threading
from pathlib import Path

from . import config
from .config import (APP_DIR, CACHE_DIR, EXPORTS_DIR, MUSIC_DIR, PROJECTS_DIR, ROOT, SETTINGS_FILE,
                     SFX_DIR, STORE_DIR, VOICE_DIR)

# ---------------------------------------------------------------------------
# External AI providers (all optional — EverCut works fully offline without them)
# ---------------------------------------------------------------------------
PROVIDERS: list[dict] = [
    {
        "id": "openai", "label": "OpenAI", "kind": "openai",
        "base_url": "https://api.openai.com/v1", "default_model": "gpt-4o-mini",
        "models": ["gpt-4o-mini", "gpt-4o", "gpt-4.1-mini", "gpt-4.1"],
        "key_url": "https://platform.openai.com/api-keys", "needs_key": True,
    },
    {
        "id": "anthropic", "label": "Anthropic Claude", "kind": "anthropic",
        "base_url": "https://api.anthropic.com/v1", "default_model": "claude-3-5-haiku-latest",
        "models": ["claude-3-5-haiku-latest", "claude-3-7-sonnet-latest", "claude-sonnet-4-20250514"],
        "key_url": "https://console.anthropic.com/settings/keys", "needs_key": True,
    },
    {
        "id": "gemini", "label": "Google Gemini", "kind": "gemini",
        "base_url": "https://generativelanguage.googleapis.com/v1beta", "default_model": "gemini-2.0-flash",
        "models": ["gemini-2.0-flash", "gemini-2.5-flash", "gemini-1.5-flash"],
        "key_url": "https://aistudio.google.com/app/apikey", "needs_key": True,
    },
    {
        "id": "openrouter", "label": "OpenRouter", "kind": "openai",
        "base_url": "https://openrouter.ai/api/v1", "default_model": "openai/gpt-4o-mini",
        "models": ["openai/gpt-4o-mini", "anthropic/claude-3.5-haiku", "google/gemini-2.0-flash-001"],
        "key_url": "https://openrouter.ai/keys", "needs_key": True,
    },
    {
        "id": "ollama", "label": "Ollama (local, no key)", "kind": "openai",
        "base_url": "http://127.0.0.1:11434/v1", "default_model": "llama3.2",
        "models": ["llama3.2", "qwen2.5", "mistral", "phi3"],
        "key_url": "https://ollama.com/download", "needs_key": False,
    },
    {
        "id": "custom", "label": "Custom OpenAI-compatible", "kind": "openai",
        "base_url": "", "default_model": "",
        "models": [],
        "key_url": "", "needs_key": True,
    },
]
PROVIDER_BY_ID = {p["id"]: p for p in PROVIDERS}

DEFAULTS: dict = {
    "general": {
        "start_page": "edit",          # "edit" or "mg"
        "confirm_exit": True,          # ask to save when closing with unsaved edits
        "snap_default": True,          # snapping on at launch
        "show_tips": True,             # status hints for library tabs
        "view_mode": "auto",           # library: "auto" (per-tab default) | "grid" | "list"
    },
    "ai": {
        "external_enabled": False,     # master switch for third-party AI calls
        "creative_external": True,     # let AI generators ask the provider first
        "provider": "openai",
        "api_key": "",
        "base_url": "",                # blank → provider default
        "model": "",                   # blank → provider default
        "temperature": 0.7,
        "timeout": 45,
        "tts_voice": config.AI_TTS_VOICE,
        "whisper_model": config.AI_WHISPER_MODEL,
        "whisper_threads": max(1, int(config.AI_WHISPER_THREADS or 4)),
    },
    "store": {
        "pixabay_key": "",
        "pexels_key": "",
        "safe_search": True,
        "default_source": "all",
    },
    "mcp": {
        "auto_start": False,
        "host": "127.0.0.1",
        "port": 8765,
        "token": "",
    },
}

_LOCK = threading.RLock()
_CACHE: dict | None = None


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _merge(base: dict, over: dict | None) -> dict:
    out = copy.deepcopy(base)
    if not isinstance(over, dict):
        return out
    for k, v in over.items():
        if k in out and isinstance(out[k], dict) and isinstance(v, dict):
            out[k] = _merge(out[k], v)
        elif k in out:
            out[k] = copy.deepcopy(v)
    return out


def _clean(data: dict) -> dict:
    """Coerce types so a hand-edited or corrupt file can never crash the app."""
    d = _merge(DEFAULTS, data if isinstance(data, dict) else {})
    g = d["general"]
    g["start_page"] = "mg" if str(g.get("start_page", "edit")).lower() in ("mg", "motion", "motion graphics") else "edit"
    if g.get("view_mode") not in ("auto", "grid", "list"):
        g["view_mode"] = "auto"
    for k in ("confirm_exit", "snap_default", "show_tips"):
        g[k] = bool(g.get(k, DEFAULTS["general"][k]))
    a = d["ai"]
    for k in ("external_enabled", "creative_external"):
        a[k] = bool(a.get(k, DEFAULTS["ai"][k]))
    if a.get("provider") not in PROVIDER_BY_ID:
        a["provider"] = "openai"
    for k in ("api_key", "base_url", "model", "tts_voice", "whisper_model"):
        a[k] = str(a.get(k) or "").strip()
    try:
        a["temperature"] = max(0.0, min(2.0, float(a.get("temperature", 0.7))))
    except Exception:
        a["temperature"] = 0.7
    try:
        a["timeout"] = max(5, min(180, int(float(a.get("timeout", 45)))))
    except Exception:
        a["timeout"] = 45
    try:
        a["whisper_threads"] = max(1, min(32, int(float(a.get("whisper_threads", 4)))))
    except Exception:
        a["whisper_threads"] = 4
    s = d["store"]
    for k in ("pixabay_key", "pexels_key"):
        s[k] = str(s.get(k) or "").strip()
    s["safe_search"] = bool(s.get("safe_search", True))
    if s.get("default_source") not in ("all", "openverse", "wikimedia", "nasa", "pixabay", "pexels"):
        s["default_source"] = "all"
    m = d["mcp"]
    m["auto_start"] = bool(m.get("auto_start", False))
    m["host"] = str(m.get("host") or "127.0.0.1").strip() or "127.0.0.1"
    try:
        m["port"] = max(1024, min(65535, int(float(m.get("port", 8765)))))
    except Exception:
        m["port"] = 8765
    m["token"] = str(m.get("token") or "").strip()
    return d


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------
def settings_path() -> Path:
    return Path(SETTINGS_FILE)


def load(force: bool = False) -> dict:
    """Return a deep copy of the current settings (loading from disk once)."""
    global _CACHE
    with _LOCK:
        if _CACHE is not None and not force:
            return copy.deepcopy(_CACHE)
        data: dict | None = None
        try:
            p = settings_path()
            if p.is_file():
                raw = json.loads(p.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    data = raw
        except Exception:
            data = None
        _CACHE = _clean(data or {})
        return copy.deepcopy(_CACHE)


def save(data: dict) -> dict:
    """Validate, persist and cache settings. Returns the cleaned copy."""
    global _CACHE
    clean = _clean(data)
    with _LOCK:
        _CACHE = clean
        try:
            p = settings_path()
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(clean, indent=2, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, p)
        except Exception:
            # still keep the in-memory copy so the session works
            pass
        return copy.deepcopy(clean)


def update(section: str, **values) -> dict:
    """Update individual keys of one section and persist."""
    with _LOCK:
        data = load()
        if section in data and isinstance(data[section], dict):
            data[section].update(values)
        return save(data)


def reset(section: str | None = None) -> dict:
    """Reset everything (section=None) or one section to defaults."""
    with _LOCK:
        data = load()
        if section is None:
            data = copy.deepcopy(DEFAULTS)
        elif section in data:
            data[section] = copy.deepcopy(DEFAULTS[section])
        return save(data)


def get(section: str, key: str | None = None, default=None):
    data = load()
    sec = data.get(section)
    if key is None:
        return sec if sec is not None else default
    if isinstance(sec, dict) and key in sec:
        return sec[key]
    return default


def provider(provider_id: str | None = None) -> dict:
    """Return the provider definition merged with the user's current values."""
    ai = get("ai")
    pid = provider_id or ai.get("provider", "openai")
    base = dict(PROVIDER_BY_ID.get(pid) or PROVIDERS[0])
    if pid == ai.get("provider"):
        base["api_key"] = ai.get("api_key", "")
        base["base_url"] = (ai.get("base_url") or base.get("base_url") or "").rstrip("/")
        base["model"] = ai.get("model") or base.get("default_model") or ""
        base["temperature"] = ai.get("temperature", 0.7)
        base["timeout"] = ai.get("timeout", 45)
        base["external_enabled"] = bool(ai.get("external_enabled"))
        base["creative_external"] = bool(ai.get("creative_external", True))
    else:
        base["api_key"] = ""
        base["base_url"] = (base.get("base_url") or "").rstrip("/")
        base["model"] = base.get("default_model") or ""
        base["external_enabled"] = False
        base["creative_external"] = False
    return base


def provider_label(provider_id: str | None = None) -> str:
    p = provider(provider_id)
    return f"{p.get('label', 'AI')} · {p.get('model') or 'no model'}"


def mask_secret(secret: str) -> str:
    s = str(secret or "")
    if not s:
        return "(not set)"
    if len(s) <= 8:
        return "•" * len(s)
    return s[:4] + "…" + s[-4:]


def export_safe() -> dict:
    """Settings copy with secrets masked (for logs / diagnostics)."""
    d = load()
    for k in ("api_key",):
        d["ai"][k] = mask_secret(d["ai"].get(k, ""))
    for k in ("pixabay_key", "pexels_key"):
        d["store"][k] = mask_secret(d["store"].get(k, ""))
    if d["mcp"].get("token"):
        d["mcp"]["token"] = "••••••"
    return d


def storage_paths() -> list[tuple[str, Path]]:
    return [
        ("Projects", PROJECTS_DIR),
        ("Exports", EXPORTS_DIR),
        ("Store downloads", STORE_DIR),
        ("AI music", MUSIC_DIR),
        ("AI sound effects", SFX_DIR),
        ("Voiceovers", VOICE_DIR),
        ("Cache", CACHE_DIR),
        ("Settings file", SETTINGS_FILE),
        ("Application folder", ROOT),
    ]


__all__ = [
    "PROVIDERS", "PROVIDER_BY_ID", "DEFAULTS", "load", "save", "update", "reset", "get",
    "provider", "provider_label", "mask_secret", "export_safe", "settings_path", "storage_paths",
]
