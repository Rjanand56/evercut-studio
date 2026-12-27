"""Optional external AI provider client (OpenAI-compatible, Anthropic, Gemini).

Only used when the user enables external AI in *Software Settings → AI & API*
and supplies a key (or runs a local Ollama).  Every caller must treat failures
as non-fatal: EverCut's generators fall back to their offline implementations.
"""
from __future__ import annotations

import json
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from .. import settings

_UA = "EverCutStudio/2.0 (Windows; optional-external-AI)"


class ProviderError(RuntimeError):
    """A friendly, user-presentable error from an external AI provider."""


# ---------------------------------------------------------------------------
# Status helpers
# ---------------------------------------------------------------------------
def _cfg(provider_id: str | None = None, cfg: dict | None = None) -> dict:
    if cfg is not None:
        base = settings.provider(provider_id or cfg.get("id") or "openai")
        merged = dict(base)
        merged.update(cfg)
        merged["base_url"] = str(merged.get("base_url") or "").rstrip("/")
        return merged
    return settings.provider(provider_id)


def _missing_reason(c: dict) -> str | None:
    pid = c.get("id", "openai")
    if pid == "custom":
        if not c.get("base_url"):
            return "Custom provider needs a Base URL (e.g. http://localhost:11434/v1)."
        if not c.get("model"):
            return "Custom provider needs a model name."
        return None
    if pid == "ollama":
        return None if c.get("base_url") and c.get("model") else "Ollama needs a Base URL and model name."
    if c.get("needs_key", True) and not c.get("api_key"):
        return f"Add your {c.get('label', pid)} API key in Software Settings → AI & API."
    if not c.get("base_url"):
        return f"{c.get('label', pid)} has no Base URL configured."
    if not c.get("model"):
        return f"Choose a model for {c.get('label', pid)}."
    return None


def is_configured(cfg: dict | None = None) -> bool:
    c = _cfg(cfg=cfg)
    return _missing_reason(c) is None


def external_enabled() -> bool:
    """Master switch (Settings → AI & API → Enable external AI)."""
    return bool(settings.get("ai", "external_enabled", False))


def external_available(for_creative: bool = False) -> bool:
    """True when an external call is allowed right now."""
    ai = settings.get("ai")
    if not ai.get("external_enabled"):
        return False
    if for_creative and not ai.get("creative_external", True):
        return False
    return is_configured()


def status_summary() -> dict:
    c = settings.provider()
    reason = _missing_reason(c)
    return {
        "enabled": bool(c.get("external_enabled")),
        "configured": reason is None,
        "provider": c.get("id"),
        "label": c.get("label"),
        "model": c.get("model") or "",
        "base_url": c.get("base_url") or "",
        "reason": reason or "",
        "active": bool(c.get("external_enabled")) and reason is None,
    }


def describe_status() -> str:
    s = status_summary()
    if s["active"]:
        return f"External AI ON · {s['label']} · {s['model']}"
    if s["enabled"] and s["reason"]:
        return f"External AI enabled but not ready — {s['reason']}"
    return "External AI off · offline tools active"


# ---------------------------------------------------------------------------
# JSON helper
# ---------------------------------------------------------------------------
def extract_json(text: str) -> dict:
    """Pull the first JSON object out of an LLM reply."""
    s = str(text or "").strip()
    if not s:
        raise ProviderError("The AI returned an empty reply.")
    if s.startswith("```"):
        lines = s.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        s = "\n".join(lines).strip()
    try:
        obj = json.loads(s)
        if isinstance(obj, dict):
            return obj
    except Exception:
        pass
    dec = json.JSONDecoder()
    for i, ch in enumerate(s):
        if ch == "{":
            try:
                obj, _end = dec.raw_decode(s, i)
                if isinstance(obj, dict):
                    return obj
            except Exception:
                continue
    raise ProviderError("The AI reply did not contain a JSON object.")


# ---------------------------------------------------------------------------
# Low-level HTTP
# ---------------------------------------------------------------------------
def _post_json(url: str, body: dict, headers: dict, timeout: float) -> dict:
    data = json.dumps(body).encode("utf-8")
    hdrs = {"Content-Type": "application/json", "Accept": "application/json",
            "User-Agent": _UA, **headers}
    req = urllib.request.Request(url, data=data, headers=hdrs, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
    except urllib.error.HTTPError as e:
        detail = ""
        try:
            raw = e.read(4096)
            txt = raw.decode("utf-8", "replace")
            try:
                j = json.loads(txt)
                err = j.get("error")
                if isinstance(err, dict):
                    detail = str(err.get("message") or err.get("type") or "")
                elif isinstance(err, str):
                    detail = err
                elif isinstance(j.get("message"), str):
                    detail = j["message"]
                else:
                    detail = txt[:220]
            except Exception:
                detail = txt[:220]
        except Exception:
            pass
        hint = {401: "Check the API key.", 403: "Access denied for this key/model.",
                404: "Check the Base URL and model name.", 429: "Rate limit reached — try again shortly."}.get(e.code, "")
        msg = f"HTTP {e.code} {e.reason or ''}".strip()
        if hint:
            msg += f" — {hint}"
        if detail:
            msg += f" ({detail[:240]})"
        raise ProviderError(msg) from None
    except urllib.error.URLError as e:
        reason = getattr(e, "reason", e)
        if isinstance(reason, (socket.timeout, TimeoutError)):
            raise ProviderError(f"Timed out after {timeout:.0f}s — check your internet connection.") from None
        raise ProviderError(f"Network error — {reason}") from None
    except (socket.timeout, TimeoutError):
        raise ProviderError(f"Timed out after {timeout:.0f}s — check your internet connection.") from None
    except Exception as e:  # noqa: BLE001
        raise ProviderError(f"Request failed — {e}") from None
    try:
        return json.loads(raw.decode("utf-8", "replace"))
    except Exception:
        raise ProviderError("The provider returned a non-JSON response.") from None


# ---------------------------------------------------------------------------
# Chat
# ---------------------------------------------------------------------------
def chat(messages: list[dict], *, provider_id: str | None = None, cfg: dict | None = None,
         max_tokens: int = 600, temperature: float | None = None,
         timeout: float | None = None) -> str:
    """Send a chat conversation and return the assistant's text reply."""
    c = _cfg(provider_id, cfg)
    reason = _missing_reason(c)
    if reason:
        raise ProviderError(reason)
    kind = c.get("kind", "openai")
    base = c["base_url"].rstrip("/")
    model = c["model"]
    key = c.get("api_key", "")
    temp = c.get("temperature", 0.7) if temperature is None else float(temperature)
    to = float(c.get("timeout", 45) if timeout is None else timeout)
    max_tokens = max(8, int(max_tokens))

    if kind == "anthropic":
        system_parts = [str(m.get("content", "")) for m in messages if m.get("role") == "system"]
        convo = [{"role": ("assistant" if m.get("role") == "assistant" else "user"),
                  "content": str(m.get("content", ""))} for m in messages if m.get("role") != "system"]
        body: dict[str, Any] = {"model": model, "max_tokens": max_tokens, "temperature": temp,
                                "messages": convo}
        if system_parts:
            body["system"] = "\n\n".join(system_parts)
        out = _post_json(base + "/messages", body,
                         {"x-api-key": key, "anthropic-version": "2023-06-01"}, to)
        blocks = out.get("content") or []
        text = "".join(str(b.get("text", "")) for b in blocks if isinstance(b, dict) and b.get("type") == "text")
        if not text:
            raise ProviderError("Anthropic returned an empty reply.")
        return text.strip()

    if kind == "gemini":
        system_parts = [str(m.get("content", "")) for m in messages if m.get("role") == "system"]
        contents = []
        for m in messages:
            if m.get("role") == "system":
                continue
            contents.append({"role": ("model" if m.get("role") == "assistant" else "user"),
                             "parts": [{"text": str(m.get("content", ""))}]})
        body = {"contents": contents,
                "generationConfig": {"temperature": temp, "maxOutputTokens": max_tokens}}
        if system_parts:
            body["systemInstruction"] = {"parts": [{"text": "\n\n".join(system_parts)}]}
        url = f"{base}/models/{urllib.parse.quote(model, safe='')}:generateContent?key={urllib.parse.quote(key, safe='')}"
        out = _post_json(url, body, {}, to)
        fb = out.get("promptFeedback") or {}
        if fb.get("blockReason"):
            raise ProviderError(f"Gemini blocked the prompt ({fb.get('blockReason')}).")
        cands = out.get("candidates") or []
        if not cands:
            raise ProviderError("Gemini returned no candidates.")
        parts = (((cands[0].get("content") or {}).get("parts")) or [])
        text = "".join(str(p.get("text", "")) for p in parts if isinstance(p, dict))
        if not text:
            raise ProviderError("Gemini returned an empty reply.")
        return text.strip()

    # OpenAI-compatible chat completions (OpenAI, OpenRouter, Ollama, custom)
    headers: dict[str, str] = {}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    if c.get("id") == "openrouter":
        headers["HTTP-Referer"] = "https://evercut.local"
        headers["X-Title"] = "EverCut Studio"
    body = {"model": model,
            "messages": [{"role": str(m.get("role", "user")), "content": str(m.get("content", ""))}
                         for m in messages],
            "max_tokens": max_tokens, "temperature": temp, "stream": False}
    out = _post_json(base + "/chat/completions", body, headers, to)
    if isinstance(out.get("error"), (dict, str)) and not out.get("choices"):
        raise ProviderError(str(out.get("error"))[:300])
    choices = out.get("choices") or []
    if not choices:
        raise ProviderError("The provider returned no choices.")
    msg = choices[0].get("message") or {}
    text = msg.get("content")
    if isinstance(text, list):
        text = "".join(str(p.get("text", "")) for p in text if isinstance(p, dict))
    text = str(text or "").strip()
    if not text:
        raise ProviderError("The provider returned an empty reply.")
    return text


def complete(prompt: str, *, system: str | None = None, max_tokens: int = 600,
             temperature: float | None = None, timeout: float | None = None,
             cfg: dict | None = None) -> str:
    msgs: list[dict] = []
    if system:
        msgs.append({"role": "system", "content": system})
    msgs.append({"role": "user", "content": str(prompt)})
    return chat(msgs, max_tokens=max_tokens, temperature=temperature, timeout=timeout, cfg=cfg)


def complete_json(prompt: str, *, system: str | None = None, max_tokens: int = 500,
                  temperature: float | None = 0.4, timeout: float | None = None,
                  cfg: dict | None = None) -> dict:
    return extract_json(complete(prompt, system=system, max_tokens=max_tokens,
                                 temperature=temperature, timeout=timeout, cfg=cfg))


def test_connection(cfg: dict | None = None, timeout: float | None = None) -> tuple[bool, str]:
    """Try a tiny round-trip. Returns (ok, human-readable message)."""
    c = _cfg(cfg=cfg)
    reason = _missing_reason(c)
    if reason:
        return False, reason
    t0 = time.perf_counter()
    try:
        reply = chat([{"role": "user", "content": "Reply with the single word: OK"}],
                     cfg=cfg, max_tokens=16, temperature=0.0, timeout=timeout or 20)
        dt = time.perf_counter() - t0
        return True, f"Connected to {c.get('label', c.get('id'))} · {c.get('model')} in {dt:.2f}s — reply: {reply[:40]!r}"
    except ProviderError as e:
        return False, str(e)
    except Exception as e:  # noqa: BLE001
        return False, f"Connection failed — {e}"


__all__ = [
    "ProviderError", "chat", "complete", "complete_json", "test_connection", "extract_json",
    "is_configured", "external_enabled", "external_available", "status_summary", "describe_status",
]
