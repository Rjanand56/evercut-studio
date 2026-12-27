"""MCP (Model Context Protocol) server for EverCut Studio.

External AI agents (Claude Desktop, OpenCode/Cursor, ChatGPT connectors, …)
connect over stdio or Streamable HTTP and can list/call EverCut tools:

    python -m app.ai.cli                 # stdio JSON-RPC 2.0
    python -m app.ai.cli --http          # + HTTP on 127.0.0.1:8765/mcp

Protocol methods: ``initialize``, ``notifications/initialized``, ``ping``,
``tools/list``, ``tools/call`` (plus the original plain method names such as
``health`` / ``get_catalog`` for simple JSON-RPC clients).

Heavy/broken legacy modules are imported lazily inside handlers and the
working implementations in ``app.ai.tools`` / ``app.ai.creative`` /
``app.ai.store`` are preferred, so this server always starts.
"""
from __future__ import annotations

import argparse
import json
import sys
import threading
import urllib.parse
from pathlib import Path
from typing import Any, Callable

PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "evercut-studio", "version": "2.0.0"}


# ---------------------------------------------------------------------------
# JSON-RPC helpers
# ---------------------------------------------------------------------------
def _rpc_error(code: int, message: str, data: Any = None) -> dict:
    err = {"code": code, "message": message}
    if data is not None:
        err["data"] = data
    return err


def _rpc_success(result: Any) -> dict:
    return {"result": result}


def _ok(data: Any) -> dict:
    """Wrap a tool result as an MCP tools/call payload."""
    return {
        "content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False, default=str)}],
        "structuredContent": data if isinstance(data, dict) else {"result": data},
        "isError": False,
    }


def _tool_error(msg: str) -> dict:
    return {"content": [{"type": "text", "text": str(msg)}], "isError": True}


# ---------------------------------------------------------------------------
# Tool implementations (lazy imports — never fail at server start)
# ---------------------------------------------------------------------------
def _handle_health(params: dict) -> dict:
    return _rpc_success({"status": "ok", "name": "EverCut Studio", "version": "2.0.0",
                         "platform": "windows-x64", "protocol": PROTOCOL_VERSION})


def _handle_list_templates(params: dict) -> dict:
    from .. import templates
    return _rpc_success({"templates": templates.list_templates()})


def _handle_make_template(params: dict) -> dict:
    from .. import templates
    name = params.get("name", "")
    over = params.get("over") or {}
    try:
        p = templates.make_template(name, **over)
    except ValueError as e:
        return _rpc_error(-32602, str(e))
    return _rpc_success({"project": p, "name": name})


def _handle_analyze_video(params: dict) -> dict:
    src = params.get("source_video") or params.get("source") or params.get("path")
    if not src:
        return _rpc_error(-32602, "source_video path required")
    try:
        from ..ai import director
        result = director.make_highlight_reel(
            Path(src),
            target_duration=float(params.get("target_duration") or 60.0),
            style=str(params.get("style") or "teal_orange"),
            with_captions=bool(params.get("with_captions", True)),
        )
        return _rpc_success({"project": result})
    except Exception as e:  # noqa: BLE001
        return _rpc_error(-32603, f"Analysis failed: {e}")


def _handle_get_catalog(params: dict) -> dict:
    from .. import catalog
    return _rpc_success({
        "total_transitions": len(catalog.TRANSITIONS),
        "total_looks": len(catalog.LOOKS),
        "total_titles": len(catalog.TITLES),
        "total_sounds": len(catalog.SOUNDS),
        "total_stickers": len(catalog.STICKERS),
        "total_fx_overlays": len(catalog.FX_OVERLAYS),
        "looks_by_category": {
            cat: sum(1 for l in catalog.LOOKS if l.get("cat") == cat)
            for cat in {l.get("cat", "Uncategorized") for l in catalog.LOOKS}},
        "sounds_by_category": {
            cat: sum(1 for s in catalog.SOUNDS if s.get("cat") == cat)
            for cat in {s.get("cat", "Uncategorized") for s in catalog.SOUNDS}},
        "transition_cats": list(catalog.TRANSITION_CATS),
        "title_cats": list(catalog.TITLE_CATS),
        "look_cats": list(catalog.LOOK_CATS),
    })


def _handle_transcribe(params: dict) -> dict:
    path = params.get("audio_path") or params.get("path") or params.get("source_video")
    data_url = params.get("data_url")
    try:
        from ..ai import tools
        if path:
            segs = tools.transcribe(Path(path))
            return _rpc_success({"segments": [{"start": s, "end": e, "text": t} for s, e, t in segs]})
        if data_url:
            import base64

            import numpy as np

            raw = base64.b64decode(str(data_url).split(",", 1)[-1])
            arr = np.frombuffer(raw, dtype=np.float32)
            from ..ai.speech import WhisperEngine  # legacy, only if present
            whisper = WhisperEngine()
            segs, dur = whisper.transcribe(arr)
            return _rpc_success({"segments": [{"start": s, "end": e, "text": t} for s, e, t in segs],
                                 "duration": dur})
        return _rpc_error(-32602, "audio_path (or base64 data_url) required")
    except Exception as e:  # noqa: BLE001
        return _rpc_error(-32603, f"Transcription failed: {e}")


def _handle_synthesize(params: dict) -> dict:
    text = params.get("text", "")
    if not text:
        return _rpc_error(-32602, "text required")
    try:
        from ..ai import tools
        from ..config import VOICE_DIR
        out = Path(params.get("output") or (VOICE_DIR / "mcp_voice.wav"))
        tools.synth_voice(str(text), out, voice=params.get("voice"))
        return _rpc_success({"output_path": str(out)})
    except Exception as e:  # noqa: BLE001
        return _rpc_error(-32603, f"TTS failed: {e}")


def _handle_detect_silence(params: dict) -> dict:
    audio = params.get("audio_path") or params.get("path")
    if not audio:
        return _rpc_error(-32602, "audio_path required")
    try:
        from ..ai import tools
        intervals = tools.detect_silences(
            Path(audio),
            noise_db=float(params.get("threshold", -35.0)),
            min_dur=float(params.get("min_duration", 0.4)))
        return _rpc_success({"silence_intervals": [[a, b] for a, b in intervals]})
    except Exception as e:  # noqa: BLE001
        return _rpc_error(-32603, f"Silence detection failed: {e}")


def _handle_list_scenes(params: dict) -> dict:
    path = params.get("video_path") or params.get("path")
    if not path:
        return _rpc_error(-32602, "video_path required")
    try:
        from ..ai import tools
        cuts, dur = tools.detect_scene_cuts(Path(path))
        return _rpc_success({"cuts": cuts, "duration": dur})
    except Exception as e:  # noqa: BLE001
        return _rpc_error(-32603, f"Scene detection failed: {e}")


def _handle_beats(params: dict) -> dict:
    path = params.get("audio_path") or params.get("path")
    if not path:
        return _rpc_error(-32602, "audio_path required")
    try:
        from ..ai import tools
        beats, bpm = tools.detect_beats(Path(path))
        return _rpc_success({"beats": beats, "bpm": bpm})
    except Exception as e:  # noqa: BLE001
        return _rpc_error(-32603, f"Beat detection failed: {e}")


def _handle_ai_title(params: dict) -> dict:
    try:
        from ..ai import creative
        title = creative.generate_title(str(params.get("prompt") or params.get("text") or ""),
                                          text=params.get("text_content"))
        title.pop("_ai_style", None)
        return _rpc_success({"title": title})
    except Exception as e:  # noqa: BLE001
        return _rpc_error(-32603, f"AI title failed: {e}")


def _handle_ai_music(params: dict) -> dict:
    try:
        from ..ai import creative
        out = creative.generate_music(str(params.get("prompt") or "chill background music"),
                                      seconds=float(params.get("seconds") or 16.0))
        from ..ai import tools
        return _rpc_success({"path": str(out), "duration": tools.probe_duration(out)})
    except Exception as e:  # noqa: BLE001
        return _rpc_error(-32603, f"AI music failed: {e}")


def _handle_ai_sfx(params: dict) -> dict:
    try:
        from ..ai import creative
        out = creative.generate_sfx(str(params.get("prompt") or "whoosh"))
        return _rpc_success({"path": str(out)})
    except Exception as e:  # noqa: BLE001
        return _rpc_error(-32603, f"AI sound effect failed: {e}")


def _handle_ai_transition(params: dict) -> dict:
    from .. import catalog
    from ..ai import creative
    name, reason = creative.pick_transition(str(params.get("prompt") or ""))
    info = catalog.TRANSITION_BY_NAME.get(name) or {}
    duration = 0.8
    try:
        duration = float(params.get("duration") or info.get("duration") or 0.8)
    except Exception:
        pass
    return _rpc_success({"name": name, "duration": duration, "reason": reason})


def _handle_ai_effect(params: dict) -> dict:
    from .. import catalog
    from ..ai import creative
    name, reason = creative.pick_effect(str(params.get("prompt") or ""))
    lk = catalog.LOOK_BY_NAME.get(name) or {}
    return _rpc_success({"name": name, "reason": reason, "params": lk.get("params", {}),
                         "lut": lk.get("lut")})


def _handle_search_stock(params: dict) -> dict:
    try:
        from ..ai import store as store_mod
        results, notes = store_mod.search_assets(
            str(params.get("kind") or "image"), str(params.get("query") or ""),
            source=str(params.get("source") or "all"),
            limit=int(params.get("limit") or 12), page=int(params.get("page") or 1))
        return _rpc_success({"results": results, "notes": notes})
    except Exception as e:  # noqa: BLE001
        return _rpc_error(-32603, f"Stock search failed: {e}")


def _handle_store_sources(params: dict) -> dict:
    from ..ai import store as store_mod
    return _rpc_success({"sources": store_mod.source_status(),
                         "downloads": store_mod.list_downloads()[:50]})


def _handle_external_status(params: dict) -> dict:
    from ..ai import providers
    return _rpc_success(providers.status_summary())


def _handle_external_test(params: dict) -> dict:
    from ..ai import providers
    ok, msg = providers.test_connection()
    return _rpc_success({"ok": ok, "message": msg})


# Plain JSON-RPC method table (kept for simple clients + api_client registry)
_METHODS: dict[str, Callable[[dict], dict]] = {
    "health": _handle_health,
    "list_templates": _handle_list_templates,
    "make_template": _handle_make_template,
    "analyze_video": _handle_analyze_video,
    "get_catalog": _handle_get_catalog,
    "transcribe": _handle_transcribe,
    "synthesize": _handle_synthesize,
    "detect_silence": _handle_detect_silence,
    "list_scenes": _handle_list_scenes,
    "detect_beats": _handle_beats,
    "ai_generates_title": _handle_ai_title,
    "ai_title": _handle_ai_title,
    "ai_music": _handle_ai_music,
    "ai_sfx": _handle_ai_sfx,
    "ai_transition": _handle_ai_transition,
    "ai_effect": _handle_ai_effect,
    "search_stock": _handle_search_stock,
    "store_sources": _handle_store_sources,
    "external_status": _handle_external_status,
    "external_test": _handle_external_test,
}


def _ensure_online_methods() -> None:
    try:
        from . import api_client
        api_client.register_online_methods()
    except Exception:
        pass


def _dispatch_method(method: str, params: dict) -> dict | None:
    handler = _METHODS.get(method)
    if handler is None:
        _ensure_online_methods()
        handler = _METHODS.get(method)
    if handler is None:
        return _rpc_error(-32601, f"Method not found: {method}")
    try:
        return handler(params or {})
    except Exception as e:  # noqa: BLE001
        return _rpc_error(-32603, f"{e}")


# ---------------------------------------------------------------------------
# MCP tool catalogue
# ---------------------------------------------------------------------------
def _tool(name: str, description: str, properties: dict, required: list[str] | None = None) -> dict:
    return {"name": name, "description": description,
            "inputSchema": {"type": "object", "properties": properties,
                            "required": required or []}}


TOOLS: list[dict] = [
    _tool("health", "Check that the EverCut MCP server is running.", {}),
    _tool("get_catalog", "Catalog counts: transitions, looks, titles, sounds, stickers, FX overlays.", {}),
    _tool("list_templates", "List project template names.", {}),
    _tool("make_template", "Build a template project by name.", {
        "name": {"type": "string", "description": "Template name (see list_templates)"},
        "over": {"type": "object", "description": "Optional template overrides"},
    }, ["name"]),
    _tool("search_stock_media", "Search free online stock media (Openverse, Wikimedia Commons, NASA; Pixabay/Pexels when keyed).", {
        "kind": {"type": "string", "enum": ["image", "video", "audio"]},
        "query": {"type": "string"},
        "source": {"type": "string", "description": "all|openverse|wikimedia|nasa|pixabay|pexels"},
        "limit": {"type": "integer"},
    }, ["kind", "query"]),
    _tool("list_store_sources", "Online Store sources, availability and already-downloaded files.", {}),
    _tool("download_stock_media", "Download a search result (pass the item object from search_stock_media) into the store folder.", {
        "item": {"type": "object"},
    }, ["item"]),
    _tool("ai_generate_title", "Generate a styled video title/text clip spec from a prompt.", {
        "prompt": {"type": "string"}, "text_content": {"type": "string"},
    }, ["prompt"]),
    _tool("ai_generate_music", "Generate a short royalty-free music WAV from a mood prompt (offline synth).", {
        "prompt": {"type": "string"}, "seconds": {"type": "number"},
    }, ["prompt"]),
    _tool("ai_generate_sfx", "Generate a short sound-effect WAV (whoosh/pop/click/ding) from a prompt.", {
        "prompt": {"type": "string"},
    }, ["prompt"]),
    _tool("ai_pick_transition", "Pick the best bundled transition for a prompt, with duration.", {
        "prompt": {"type": "string"}, "duration": {"type": "number"},
    }, ["prompt"]),
    _tool("ai_pick_effect", "Pick the best bundled colour look/effect for a prompt.", {
        "prompt": {"type": "string"},
    }, ["prompt"]),
    _tool("transcribe", "Transcribe speech in a media file to timed segments (local faster-whisper).", {
        "audio_path": {"type": "string"},
    }, ["audio_path"]),
    _tool("synthesize_voice", "Speak text to a WAV file (Windows SAPI, offline).", {
        "text": {"type": "string"}, "output": {"type": "string"}, "voice": {"type": "string"},
    }, ["text"]),
    _tool("detect_silence", "Find silent intervals in an audio/video file.", {
        "audio_path": {"type": "string"}, "threshold": {"type": "number"}, "min_duration": {"type": "number"},
    }, ["audio_path"]),
    _tool("detect_scenes", "Detect scene-change cut points in a video.", {
        "video_path": {"type": "string"},
    }, ["video_path"]),
    _tool("detect_beats", "Detect musical beats and tempo (BPM).", {
        "audio_path": {"type": "string"},
    }, ["audio_path"]),
    _tool("analyze_video", "Build a highlight-reel project from a source video.", {
        "source_video": {"type": "string"}, "target_duration": {"type": "number"},
        "style": {"type": "string"}, "with_captions": {"type": "boolean"},
    }, ["source_video"]),
    _tool("external_ai_status", "Report whether an external AI provider is configured/enabled.", {}),
    _tool("external_ai_test", "Send a tiny test prompt to the configured external AI provider.", {}),
]

_TOOL_ROUTES: dict[str, str] = {
    "health": "health",
    "get_catalog": "get_catalog",
    "list_templates": "list_templates",
    "make_template": "make_template",
    "search_stock_media": "search_stock",
    "list_store_sources": "store_sources",
    "ai_generate_title": "ai_title",
    "ai_generate_music": "ai_music",
    "ai_generate_sfx": "ai_sfx",
    "ai_pick_transition": "ai_transition",
    "ai_pick_effect": "ai_effect",
    "transcribe": "transcribe",
    "synthesize_voice": "synthesize",
    "detect_silence": "detect_silence",
    "detect_scenes": "list_scenes",
    "detect_beats": "detect_beats",
    "analyze_video": "analyze_video",
    "external_ai_status": "external_status",
    "external_ai_test": "external_test",
}


def _handle_tools_call(params: dict) -> dict:
    name = str(params.get("name") or "")
    args = params.get("arguments") or {}
    if not isinstance(args, dict):
        args = {}
    if name == "download_stock_media":
        item = args.get("item") or {}
        try:
            from ..ai import store as store_mod
            path = store_mod.download_asset(item)
            return _rpc_success(_ok({"path": str(path), "name": path.name}))
        except Exception as e:  # noqa: BLE001
            return _rpc_success(_tool_error(f"Download failed: {e}"))
    method = _TOOL_ROUTES.get(name)
    if not method:
        return _rpc_error(-32602, f"Unknown tool: {name}")
    resp = _dispatch_method(method, args)
    if resp is None:
        return _rpc_success(_tool_error("No response"))
    if "error" in resp:
        return _rpc_success(_tool_error(str((resp.get("error") or {}).get("message") or resp["error"])))
    return _rpc_success(_ok(resp.get("result")))


def _handle_initialize(params: dict) -> dict:
    client = params.get("clientInfo") or {}
    return _rpc_success({
        "protocolVersion": str(params.get("protocolVersion") or PROTOCOL_VERSION),
        "capabilities": {"tools": {"listChanged": False}},
        "serverInfo": SERVER_INFO,
        "clientInfo": client if isinstance(client, dict) else {},
    })


def handle_request(msg: dict) -> dict | None:
    """Handle one JSON-RPC/MCP message. Returns a response dict or None (notification)."""
    if not isinstance(msg, dict):
        return {"jsonrpc": "2.0", "id": None,
                "error": _rpc_error(-32600, "Invalid Request")}
    method = msg.get("method")
    mid = msg.get("id")
    params = msg.get("params") or {}
    if not isinstance(params, dict):
        params = {}
    if method is None:
        return {"jsonrpc": "2.0", "id": mid, "error": _rpc_error(-32600, "Invalid request: missing method")}
    if method.startswith("notifications/"):
        return None
    if method == "initialize":
        resp = _handle_initialize(params)
    elif method == "ping":
        resp = _rpc_success({})
    elif method == "tools/list":
        resp = _rpc_success({"tools": TOOLS})
    elif method == "tools/call":
        resp = _handle_tools_call(params)
    elif method in ("prompts/list", "resources/list", "resources/templates/list"):
        resp = _rpc_success({method.split("/")[0]: []})
    elif method == "logging/setLevel":
        resp = _rpc_success({})
    else:
        resp = _dispatch_method(str(method), params)
        if resp is None:
            resp = _rpc_error(-32601, f"Method not found: {method}")
    out: dict[str, Any] = {"jsonrpc": "2.0", "id": mid}
    if "error" in resp and "result" not in resp:
        out["error"] = resp["error"]
    else:
        out["result"] = resp.get("result")
    return out


# ---------------------------------------------------------------------------
# stdio transport
# ---------------------------------------------------------------------------
def _read_stdin():
    """Return the next JSON message, None for a blank line, or '' on EOF."""
    while True:
        line = sys.stdin.readline()
        if not line:
            return ""
        line = line.strip()
        if not line:
            continue
        try:
            return json.loads(line)
        except Exception:
            sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": None,
                                         "error": _rpc_error(-32700, "Parse error")}) + "\n")
            sys.stdout.flush()
            continue


def _write_stdout(obj: dict) -> None:
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()


def run_stdio_server() -> None:
    """JSON-RPC 2.0 / MCP loop over stdin/stdout (newline-delimited JSON)."""
    _ensure_online_methods()
    while True:
        msg = _read_stdin()
        if msg == "" or msg is None:  # EOF
            break
        resp = handle_request(msg)
        if resp is not None:
            _write_stdout(resp)


# ---------------------------------------------------------------------------
# Streamable HTTP transport (in-process capable)
# ---------------------------------------------------------------------------
def start_http_server(host: str = "127.0.0.1", port: int = 8765, path: str = "/mcp",
                      token: str = ""):
    """Start the HTTP MCP server on a daemon thread. Returns the server or None.

    When ``token`` is set, requests must carry it as
    ``Authorization: Bearer <token>`` (or ``X-EverCut-Token``).
    """
    try:
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    except Exception:
        print("[warn] HTTP server unavailable", file=sys.stderr)
        return None
    _ensure_online_methods()
    endpoint = path if path.startswith("/") else "/" + path
    expected = str(token or "").strip()

    def authorized(handler) -> bool:
        if not expected:
            return True
        supplied = handler.headers.get("Authorization", "").strip()
        if supplied.lower().startswith("bearer "):
            supplied = supplied[7:].strip()
        if not supplied:
            supplied = handler.headers.get("X-EverCut-Token", "").strip()
        return supplied == expected

    class _Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, fmt, *args):  # keep stdout clean
            pass

        def _send_json(self, code: int, obj: dict) -> None:
            body = json.dumps(obj).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _on_endpoint(self) -> bool:
            p = urllib.parse.urlparse(self.path).path.rstrip("/") or "/"
            e = endpoint.rstrip("/") or "/"
            return p == e or p == "/" or p.startswith(e + "/")

        def do_GET(self):
            if not self._on_endpoint():
                self._send_json(404, {"error": "not found"}); return
            self._send_json(200, {"status": "ok", "name": "EverCut MCP",
                                  "endpoint": endpoint, "tools": len(TOOLS)})

        def do_POST(self):
            if not self._on_endpoint():
                self._send_json(404, {"error": "not found"}); return
            if not authorized(self):
                self._send_json(401, {"error": "unauthorized — supply the MCP token from Software Settings"}); return
            try:
                length = int(self.headers.get("Content-Length") or 0)
            except Exception:
                length = 0
            raw = self.rfile.read(length) if length > 0 else b""
            if not raw:
                self._send_json(400, {"error": "empty body"}); return
            try:
                payload = json.loads(raw.decode("utf-8", "replace"))
            except Exception:
                self._send_json(400, {"jsonrpc": "2.0", "id": None,
                                      "error": _rpc_error(-32700, "Parse error")}); return
            # Support single messages and small batches
            if isinstance(payload, list):
                outs = []
                for m in payload:
                    r = handle_request(m if isinstance(m, dict) else {})
                    if r is not None:
                        outs.append(r)
                if not outs:
                    self.send_response(202); self.send_header("Content-Length", "0"); self.end_headers(); return
                self._send_json(200, outs[0] if len(outs) == 1 else outs)
                return
            resp = handle_request(payload if isinstance(payload, dict) else {})
            if resp is None:
                self.send_response(202); self.send_header("Content-Length", "0"); self.end_headers(); return
            self._send_json(200, resp)

        def do_DELETE(self):
            self.send_response(200); self.send_header("Content-Length", "0"); self.end_headers()

        def do_HEAD(self):
            self.do_GET()

    try:
        server = ThreadingHTTPServer((host, int(port)), _Handler)
    except OSError as e:
        print(f"[warn] HTTP server could not bind {host}:{port}: {e}", file=sys.stderr)
        return None
    thread = threading.Thread(target=server.serve_forever, daemon=True, name="evercut-mcp-http")
    thread.start()
    server.daemon_threads = True
    return server


def stop_http_server(server) -> None:
    if server is None:
        return
    try:
        server.shutdown()
    except Exception:
        pass
    try:
        server.server_close()
    except Exception:
        pass


# Backwards-compatible alias (older code imported this name)
_run_http_server = start_http_server


def mcp_endpoint_url(host: str, port: int, path: str = "/mcp") -> str:
    return f"http://{host}:{int(port)}{path if path.startswith('/') else '/' + path}"


def client_configs(host: str = "127.0.0.1", port: int = 8765, token: str = "") -> dict[str, str]:
    """Ready-to-paste MCP client configuration snippets."""
    import sys as _sys
    from pathlib import Path as _P

    root = str(_P(__file__).resolve().parent.parent.parent)
    stdio_cmd = f'"{_sys.executable}" -m app.ai.cli'
    url = mcp_endpoint_url(host, port)
    headers = {"Authorization": f"Bearer {token}"} if token else {}

    claude_http = {"mcpServers": {"evercut-studio": {
        "type": "streamable-http", "url": url, **({"headers": headers} if headers else {})}}}
    claude_stdio = {"mcpServers": {"evercut-studio": {
        "command": _sys.executable, "args": ["-m", "app.ai.cli"], "cwd": root}}}
    opencode_http = {"mcp": {"evercut-studio": {
        "type": "remote", "url": url, "enabled": True, **({"headers": headers} if headers else {})}}}
    opencode_stdio = {"mcp": {"evercut-studio": {
        "type": "local", "command": [_sys.executable, "-m", "app.ai.cli"], "cwd": root, "enabled": True}}}
    return {
        "Claude Desktop — HTTP": json.dumps(claude_http, indent=2),
        "Claude Desktop — stdio": json.dumps(claude_stdio, indent=2),
        "OpenCode — HTTP": json.dumps(opencode_http, indent=2),
        "OpenCode — stdio": json.dumps(opencode_stdio, indent=2),
        "Generic stdio command": stdio_cmd,
        "HTTP endpoint": url,
    }


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------
def main() -> None:
    parser = argparse.ArgumentParser(description="EverCut MCP server (Model Context Protocol)")
    parser.add_argument("--http", action="store_true", help="Also serve Streamable HTTP")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--token", default="")
    args = parser.parse_args()

    server = None
    if args.http:
        server = start_http_server(args.host, args.port, token=args.token)
        if server:
            print(f"[MCP] HTTP at {mcp_endpoint_url(args.host, args.port)}", file=sys.stderr, flush=True)
    print("[MCP] stdio JSON-RPC/MCP server listening", file=sys.stderr, flush=True)
    try:
        run_stdio_server()
    except KeyboardInterrupt:
        pass
    finally:
        stop_http_server(server)


if __name__ == "__main__":
    main()
