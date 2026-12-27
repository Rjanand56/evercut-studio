"""Online-asset RPC handlers for the EverCut MCP server.

These were originally procedural stubs. They now delegate to the real Online
Store backend (``app.ai.store`` — Openverse, Wikimedia Commons, NASA and
optional Pixabay/Pexels keys) so MCP clients can search *and* download real
free stock media.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .. import config

# Kept for backwards compatibility with older imports.
PC_API_BASE = "https://api.productioncrate.com/v1"
PIXABAY_API_BASE = "https://pixabay.com/api/"


def _ok(result: Any) -> dict:
    return {"result": result}


def _err(code: int, message: str) -> dict:
    return {"error": {"code": code, "message": message}}


# ---------------------------------------------------------------------------
# Handlers (params -> {"result": ...} / {"error": ...})
# ---------------------------------------------------------------------------
def _handle_list_online_assets(params: dict) -> dict:
    from . import store as store_mod
    try:
        sources = store_mod.source_status()
        downloads = store_mod.list_downloads()
        return _ok({"sources": sources,
                    "downloads": downloads[:50],
                    "download_dir": str(config.STORE_DIR),
                    "count": len(downloads)})
    except Exception as e:  # noqa: BLE001
        return _err(-32603, f"Could not list online assets: {e}")


def _handle_search_online_assets(params: dict) -> dict:
    from . import store as store_mod
    query = str(params.get("query") or "").strip()
    if not query:
        return _err(-32602, "query required")
    media_type = str(params.get("media_type") or params.get("kind") or "image").lower()
    aliases = {"images": "image", "photo": "image", "photos": "image",
               "video": "video", "footage": "video", "videos": "video",
               "audio": "audio", "music": "audio", "sound": "audio", "sounds": "audio"}
    kind = aliases.get(media_type, media_type)
    if kind not in ("image", "video", "audio"):
        kind = "image"
    source = str(params.get("source") or "all").lower()
    # Legacy names from the stub era
    if source == "productioncrate":
        source = "all"
    try:
        limit = int(params.get("limit") or 20)
    except Exception:
        limit = 20
    try:
        results, notes = store_mod.search_assets(kind, query, source=source, limit=max(1, min(30, limit)))
        return _ok({"results": results, "notes": notes, "kind": kind, "query": query})
    except Exception as e:  # noqa: BLE001
        return _err(-32603, f"Online search failed: {e}")


def _handle_download_online_asset(params: dict) -> dict:
    from . import store as store_mod
    item = params.get("item")
    if not isinstance(item, dict):
        # Also accept a bare URL/title description
        url = str(params.get("url") or params.get("download_url") or "")
        if not url:
            return _err(-32602, "asset item (or url) required — search first with search_online_assets")
        item = {"id": str(params.get("asset_id") or "online"),
                "source": str(params.get("source") or "openverse"),
                "kind": str(params.get("kind") or params.get("media_type") or "image"),
                "title": str(params.get("title") or "Online asset"),
                "download_url": url}
    target = params.get("target_dir") or str(config.STORE_DIR)
    try:
        path = Path(store_mod.download_asset(item, target_dir=target))
        try:
            size = path.stat().st_size
        except Exception:
            size = 0
        return _ok({"asset_id": item.get("id"), "output_path": str(path),
                    "path": str(path), "size": size,
                    "note": "Downloaded to the Online Store folder and ready to import."})
    except Exception as e:  # noqa: BLE001
        return _err(-32603, f"Download failed: {e}")


ONLINE_METHODS: dict[str, Any] = {
    "list_online_assets": _handle_list_online_assets,
    "search_online_assets": _handle_search_online_assets,
    "download_online_asset": _handle_download_online_asset,
    # MCP-friendly aliases
    "search_stock_media": _handle_search_online_assets,
    "download_stock_media": _handle_download_online_asset,
}


def register_online_methods() -> None:
    """Merge these handlers into the MCP server's method table."""
    try:
        from . import cli as mcp_cli
    except Exception:
        return
    for name, handler in ONLINE_METHODS.items():
        mcp_cli._METHODS.setdefault(name, handler)


def main() -> None:
    """CLI demo: ``python -m app.ai.api_client search_online_assets query=sunset``."""
    import sys

    args = sys.argv[1:]
    if not args:
        print("Usage: python -m app.ai.api_client <method> [key=value ...]")
        print("Methods:", ", ".join(ONLINE_METHODS))
        return
    method = args[0]
    handler = ONLINE_METHODS.get(method)
    if handler is None:
        print(f"Unknown method: {method}")
        return
    params: dict[str, Any] = {}
    for arg in args[1:]:
        if "=" in arg:
            k, v = arg.split("=", 1)
            try:
                v = int(v)
            except ValueError:
                try:
                    v = float(v)
                except ValueError:
                    pass
            params[k] = v
    print(json.dumps(handler(params), indent=2, ensure_ascii=False, default=str))


if __name__ == "__main__":
    main()
