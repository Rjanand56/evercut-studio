"""Online Asset Store backend — search & download free stock media.

Works without any API key through Openverse (CC images + music), Wikimedia
Commons (images, audio, video) and NASA's Image & Video Library (public
domain).  Optional free Pixabay / Pexels keys unlock those libraries too.

All functions here are synchronous and thread-safe (no Tk calls); the UI runs
them inside worker threads.
"""
from __future__ import annotations

import hashlib
import html
import json
import os
import re
import socket
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, wait as futures_wait
from pathlib import Path

from .. import config, settings

UA = "EverCutStudio/2.0 (offline video editor; local-user)"
KINDS = ("image", "video", "audio")
KIND_LABELS = {"image": "Images", "video": "Videos", "audio": "Music & Audio"}

SOURCES: dict[str, dict] = {
    "openverse": {
        "label": "Openverse", "kinds": ("image", "audio"), "needs_key": False,
        "site": "https://openverse.org",
        "note": "CC-licensed images & music (Flickr, Jamendo and more) — no key needed.",
    },
    "wikimedia": {
        "label": "Wikimedia Commons", "kinds": ("image", "video", "audio"), "needs_key": False,
        "site": "https://commons.wikimedia.org",
        "note": "Free media from Wikipedia's shared library — no key needed.",
    },
    "nasa": {
        "label": "NASA Image & Video Library", "kinds": ("image", "video"), "needs_key": False,
        "site": "https://images.nasa.gov",
        "note": "Public-domain space & Earth imagery and footage — no key needed.",
    },
    "pixabay": {
        "label": "Pixabay", "kinds": ("image", "video"), "needs_key": True,
        "key_setting": "pixabay_key", "site": "https://pixabay.com/api/docs/",
        "note": "Free photos & videos — add a free Pixabay API key in settings.",
    },
    "pexels": {
        "label": "Pexels", "kinds": ("image", "video"), "needs_key": True,
        "key_setting": "pexels_key", "site": "https://www.pexels.com/api/",
        "note": "Free stock photos & videos — add a free Pexels API key in settings.",
    },
}
SOURCE_ORDER = ["openverse", "wikimedia", "nasa", "pixabay", "pexels"]

_MIME_EXT = {
    "image/jpeg": "jpg", "image/jpg": "jpg", "image/png": "png", "image/webp": "webp",
    "image/gif": "gif", "image/svg+xml": "svg", "image/tiff": "tif",
    "video/mp4": "mp4", "video/webm": "webm", "video/quicktime": "mov",
    "video/x-matroska": "mkv", "video/ogg": "ogv",
    "audio/mpeg": "mp3", "audio/mp3": "mp3", "audio/ogg": "ogg", "audio/wav": "wav",
    "audio/x-wav": "wav", "audio/flac": "flac", "audio/mp4": "m4a", "audio/x-m4a": "m4a",
    "audio/aac": "aac",
}
DL_EXTS = {"image": {"jpg", "jpeg", "png", "webp", "bmp", "gif", "tif", "tiff"},
           "video": {"mp4", "webm", "mov", "mkv", "m4v", "ogv"},
           "audio": {"mp3", "wav", "ogg", "flac", "m4a", "aac"}}
STORE_THUMB_DIR = config.CACHE_DIR / "store" / "thumbs"
STORE_THUMB_DIR.mkdir(parents=True, exist_ok=True)


class StoreError(RuntimeError):
    """A friendly, user-presentable Online Store error."""


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------
def _clean_html(s) -> str:
    txt = re.sub(r"<[^>]+>", "", str(s or ""))
    return " ".join(html.unescape(txt).split())


def _strip_query(url: str) -> str:
    try:
        p = urllib.parse.urlsplit(str(url))
        return urllib.parse.urlunsplit((p.scheme, p.netloc, p.path, "", ""))
    except Exception:
        return str(url)


def _ext_from_url(url: str, default: str = "") -> str:
    try:
        path = urllib.parse.urlsplit(str(url)).path
        suf = Path(path).suffix.lower().lstrip(".")
        if 1 <= len(suf) <= 5 and suf.isalnum():
            return "jpg" if suf == "jpeg" else suf
    except Exception:
        pass
    return default


def _safe_int(v, default=0) -> int:
    try:
        return int(float(v))
    except Exception:
        return default


def _safe_float(v, default=0.0) -> float:
    try:
        return float(v)
    except Exception:
        return default


def _clean_license(raw: str, version: str = "") -> str:
    r = str(raw or "").strip().lower()
    table = {
        "by": "CC BY", "by-sa": "CC BY-SA", "by-nc": "CC BY-NC", "by-nc-sa": "CC BY-NC-SA",
        "by-nd": "CC BY-ND", "by-nc-nd": "CC BY-NC-ND", "cc0": "CC0 (public domain)",
        "pdm": "Public Domain Mark", "sampling+": "CC Sampling+", "nc-sampling+": "CC NC Sampling+",
    }
    if r in table:
        name = table[r]
        if r not in ("cc0", "pdm") and version:
            return f"{name} {version}"
        return name
    return str(raw or "").strip() or "See source page for license"


def _get_json(url: str, headers: dict | None = None, timeout: float = 15) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
    except urllib.error.HTTPError as e:
        body = ""
        try:
            body = e.read(600).decode("utf-8", "replace")
        except Exception:
            pass
        hint = {401: "check the API key", 403: "access denied — check the API key or usage limits",
                429: "rate limit reached — try again in a moment"}.get(e.code, "")
        msg = f"HTTP {e.code} {e.reason or ''}".strip()
        if hint:
            msg += f" ({hint})"
        if body and e.code not in (401, 403, 429):
            msg += f": {body[:180]}"
        raise StoreError(msg) from None
    except urllib.error.URLError as e:
        reason = getattr(e, "reason", e)
        if isinstance(reason, (socket.timeout, TimeoutError)):
            raise StoreError("Request timed out — check your internet connection.") from None
        raise StoreError(f"Network error — {reason}") from None
    except (socket.timeout, TimeoutError):
        raise StoreError("Request timed out — check your internet connection.") from None
    except Exception as e:  # noqa: BLE001
        raise StoreError(f"Request failed — {e}") from None
    try:
        return json.loads(raw.decode("utf-8", "replace"))
    except Exception:
        raise StoreError("The server returned an unexpected non-JSON response.") from None


def _download_bytes(url: str, dest: Path, timeout: float = 120, max_bytes: int = 900 * 1024 * 1024) -> Path:
    """Stream a URL to ``dest`` via a .part file. Returns dest."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r, open(part, "wb") as f:
            total = 0
            while True:
                chunk = r.read(65536)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    raise StoreError("File is too large to download (limit 900 MB).")
                f.write(chunk)
    except StoreError:
        try:
            part.unlink()
        except Exception:
            pass
        raise
    except urllib.error.HTTPError as e:
        try:
            part.unlink()
        except Exception:
            pass
        raise StoreError(f"Download failed — HTTP {e.code} {e.reason or ''}".strip()) from None
    except urllib.error.URLError as e:
        try:
            part.unlink()
        except Exception:
            pass
        reason = getattr(e, "reason", e)
        if isinstance(reason, (socket.timeout, TimeoutError)):
            raise StoreError("Download timed out.") from None
        raise StoreError(f"Download failed — {reason}") from None
    except (socket.timeout, TimeoutError):
        try:
            part.unlink()
        except Exception:
            pass
        raise StoreError("Download timed out.") from None
    except Exception as e:  # noqa: BLE001
        try:
            part.unlink()
        except Exception:
            pass
        raise StoreError(f"Download failed — {e}") from None
    try:
        if part.stat().st_size < 64:
            part.unlink()
            raise StoreError("The server returned an empty file.")
        os.replace(part, dest)
    except StoreError:
        raise
    except Exception as e:  # noqa: BLE001
        raise StoreError(f"Could not save the download — {e}") from None
    return dest


def _key_for(source: str) -> str:
    info = SOURCES.get(source) or {}
    key_name = info.get("key_setting")
    if key_name:
        return str(settings.get("store", key_name, "") or "").strip()
    return ""


def source_available(source: str) -> bool:
    info = SOURCES.get(source)
    if not info:
        return False
    return (not info.get("needs_key")) or bool(_key_for(source))


def source_status() -> list[dict]:
    out = []
    for sid in SOURCE_ORDER:
        info = SOURCES[sid]
        out.append({"id": sid, "label": info["label"], "kinds": list(info["kinds"]),
                    "needs_key": bool(info.get("needs_key")), "key_set": bool(_key_for(sid)) if info.get("needs_key") else True,
                    "available": source_available(sid), "note": info["note"], "site": info.get("site", "")})
    return out


def _item(**kw) -> dict:
    base = {
        "id": "", "source": "", "source_label": "", "kind": "image", "title": "Untitled",
        "creator": "", "license": "", "page_url": "", "thumb_url": "", "download_url": "",
        "ext": "", "width": 0, "height": 0, "duration": 0.0, "size": 0, "asset_id": "", "query": "",
    }
    base.update(kw)
    src = base["source"]
    base["source_label"] = SOURCES.get(src, {}).get("label", src.title())
    if not base["ext"] and base["download_url"]:
        base["ext"] = _ext_from_url(base["download_url"])
    return base


# ---------------------------------------------------------------------------
# Openverse (images + audio, no key)
# ---------------------------------------------------------------------------
def _search_openverse(kind: str, query: str, limit: int, page: int) -> list[dict]:
    if kind not in ("image", "audio"):
        raise StoreError("Openverse provides images and audio only.")
    ep = "images" if kind == "image" else "audio"
    params = urllib.parse.urlencode({"q": query, "page_size": str(max(1, min(20, limit))), "page": str(max(1, page))})
    url = f"https://api.openverse.org/v1/{ep}/?{params}"
    try:
        j = _get_json(url, timeout=14)
    except StoreError as e:
        raise StoreError(f"Openverse: {e}") from None
    out: list[dict] = []
    for r in j.get("results") or []:
        if not isinstance(r, dict):
            continue
        rid = str(r.get("id") or "")
        dl = str(r.get("url") or "")
        if not rid or not dl:
            continue
        lic = _clean_license(r.get("license", ""), r.get("license_version", ""))
        creator = str(r.get("creator") or "Unknown creator").strip()
        title = str(r.get("title") or f"Openverse {kind}").strip()
        if kind == "image":
            ext = _ext_from_url(dl, "jpg")
            out.append(_item(id="ov_" + rid, source="openverse", kind="image", title=title, creator=creator,
                             license=lic, page_url=str(r.get("foreign_landing_url") or ""),
                             thumb_url=str(r.get("thumbnail") or dl), download_url=dl, ext=ext,
                             width=_safe_int(r.get("width")), height=_safe_int(r.get("height")),
                             query=query))
        else:
            ft = str(r.get("filetype") or "").lower()
            ext = {"mp32": "mp3", "mp3": "mp3", "ogg": "ogg", "wav": "wav", "flac": "flac"}.get(ft) or _ext_from_url(dl, "mp3")
            dur = _safe_float(r.get("duration")) / 1000.0
            out.append(_item(id="ov_" + rid, source="openverse", kind="audio", title=title, creator=creator,
                             license=lic, page_url=str(r.get("foreign_landing_url") or r.get("source") or ""),
                             thumb_url=str(r.get("thumbnail") or ""), download_url=dl, ext=ext,
                             duration=dur, query=query))
    return out


# ---------------------------------------------------------------------------
# Wikimedia Commons (images, audio, video — no key)
# ---------------------------------------------------------------------------
def _search_wikimedia(kind: str, query: str, limit: int, page: int) -> list[dict]:
    ft = {"image": "bitmap", "audio": "audio", "video": "video"}.get(kind)
    if not ft:
        raise StoreError("Wikimedia Commons provides images, audio and video.")
    lim = max(1, min(20, limit))
    params = {
        "action": "query", "format": "json", "generator": "search", "gsrnamespace": "6",
        "gsrsearch": f"filetype:{ft} {query}", "gsrlimit": str(lim), "gsroffset": str(max(0, (page - 1) * lim)),
        "prop": "imageinfo", "iiprop": "url|mime|size|extmetadata|dimensions", "iiurlwidth": "480",
        "iiextmetadatafilter": "LicenseShortName|Artist",
    }
    url = "https://commons.wikimedia.org/w/api.php?" + urllib.parse.urlencode(params)
    try:
        j = _get_json(url, timeout=14)
    except StoreError as e:
        raise StoreError(f"Wikimedia Commons: {e}") from None
    if isinstance(j.get("error"), dict):
        raise StoreError("Wikimedia Commons: " + str(j["error"].get("info") or j["error"].get("code") or "search error"))
    pages = (j.get("query") or {}).get("pages") or {}
    ordered = sorted(pages.values(), key=lambda p: _safe_int(p.get("index"), 999))
    out: list[dict] = []
    for p in ordered:
        ii = (p.get("imageinfo") or [{}])[0]
        dl = str(ii.get("url") or "")
        if not dl:
            continue
        mime = str(ii.get("mime") or "").lower()
        ext = _MIME_EXT.get(mime) or _ext_from_url(dl, "bin")
        md = ii.get("extmetadata") or {}
        lic = _clean_html((md.get("LicenseShortName") or {}).get("value", "")) or "See source page for license"
        artist = _clean_html((md.get("Artist") or {}).get("value", "")) or "Wikimedia contributor"
        title = str(p.get("title") or "Wikimedia file")
        if title.lower().startswith("file:"):
            title = title[5:]
        thumb = str(ii.get("thumburl") or "")
        if not thumb and kind == "image":
            thumb = dl
        dl_clean = _strip_query(dl)
        out.append(_item(id=f"wm_{p.get('pageid', len(out))}", source="wikimedia", kind=kind, title=title,
                         creator=artist[:120], license=lic,
                         page_url=str(ii.get("descriptionurl") or ""),
                         thumb_url=thumb, download_url=dl_clean, ext=ext,
                         width=_safe_int(ii.get("width")), height=_safe_int(ii.get("height")),
                         duration=_safe_float(ii.get("duration")), size=_safe_int(ii.get("size")),
                         query=query))
    return out


# ---------------------------------------------------------------------------
# NASA Image & Video Library (public domain — no key)
# ---------------------------------------------------------------------------
def _nasa_asset_files(nasa_id: str) -> list[str]:
    url = "https://images-api.nasa.gov/asset/" + urllib.parse.quote(str(nasa_id), safe="")
    j = _get_json(url, timeout=15)
    items = (j.get("collection") or {}).get("items") or []
    out = []
    for it in items:
        href = str((it or {}).get("href") or "")
        if href:
            out.append(href.replace("http://", "https://", 1))
    return out


def _resolve_nasa_url(nasa_id: str, kind: str) -> str:
    files = _nasa_asset_files(nasa_id)
    low = [(f, f.lower()) for f in files]
    if kind == "video":
        prefs = ["~small.mp4", "~mobile.mp4", "~medium.mp4", "~preview.mp4", "~orig.mp4"]
        for suf in prefs:
            for f, fl in low:
                if fl.endswith(suf):
                    return f
        for f, fl in low:
            if fl.endswith(".mp4"):
                return f
        for f, fl in low:
            if fl.endswith((".mov", ".webm")):
                return f
        raise StoreError("NASA has no downloadable video file for this item.")
    if kind == "image":
        prefs = ["~medium.jpg", "~medium.png", "~small.jpg", "~small.png", "~orig.jpg", "~orig.png"]
        for suf in prefs:
            for f, fl in low:
                if fl.endswith(suf):
                    return f
        for f, fl in low:
            if fl.endswith((".jpg", ".jpeg", ".png", ".tif", ".tiff")):
                return f
        raise StoreError("NASA has no downloadable image file for this item.")
    raise StoreError("NASA provides images and videos only.")


def _search_nasa(kind: str, query: str, limit: int, page: int) -> list[dict]:
    if kind not in ("image", "video"):
        raise StoreError("NASA provides images and videos only.")
    params = urllib.parse.urlencode({"q": query, "media_type": kind, "page_size": str(max(1, min(20, limit))),
                                     "page": str(max(1, page))})
    url = "https://images-api.nasa.gov/search?" + params
    try:
        j = _get_json(url, timeout=14)
    except StoreError as e:
        raise StoreError(f"NASA: {e}") from None
    items = (j.get("collection") or {}).get("items") or []
    out: list[dict] = []
    for it in items:
        if not isinstance(it, dict):
            continue
        data = it.get("data") or []
        if not data:
            continue
        d = data[0]
        nid = str(d.get("nasa_id") or "")
        if not nid:
            continue
        links = it.get("links") or []
        thumb = ""
        for l in links:
            if isinstance(l, dict) and l.get("rel") == "preview" and l.get("href"):
                thumb = str(l["href"])
                break
        if not thumb:
            for l in links:
                if isinstance(l, dict) and l.get("href"):
                    thumb = str(l["href"])
                    break
        creator = str(d.get("secondary_creator") or d.get("center") or "NASA").strip()
        out.append(_item(id="nasa_" + nid, source="nasa", kind=kind,
                         title=str(d.get("title") or nid).strip(), creator=creator,
                         license="Public Domain (NASA)", page_url=f"https://images.nasa.gov/details/{urllib.parse.quote(nid)}",
                         thumb_url=thumb.replace("http://", "https://", 1), download_url="",
                         ext=("mp4" if kind == "video" else "jpg"), asset_id=nid, query=query))
    return out


# ---------------------------------------------------------------------------
# Pixabay (optional key)
# ---------------------------------------------------------------------------
def _search_pixabay(kind: str, query: str, limit: int, page: int) -> list[dict]:
    key = _key_for("pixabay")
    if not key:
        raise StoreError("Pixabay needs a free API key — add it in Software Settings → Online Store Accounts.")
    if kind == "audio":
        raise StoreError("Pixabay's API has no audio — try Openverse or Wikimedia Commons for music.")
    lim = max(3, min(20, limit))
    safe = "true" if settings.get("store", "safe_search", True) else "false"
    ep = "https://pixabay.com/api/" if kind == "image" else "https://pixabay.com/api/videos/"
    params = {"key": key, "q": query, "per_page": str(lim), "page": str(max(1, page)), "safesearch": safe}
    if kind == "image":
        params.update({"image_type": "photo"})
    url = ep + "?" + urllib.parse.urlencode(params)
    try:
        j = _get_json(url, timeout=14)
    except StoreError as e:
        raise StoreError(f"Pixabay: {e}") from None
    hits = j.get("hits") or []
    out: list[dict] = []
    for h in hits:
        if not isinstance(h, dict):
            continue
        hid = h.get("id")
        tags = str(h.get("tags") or "").strip()
        title = ", ".join(t.strip() for t in tags.split(",")[:3] if t.strip()) or f"Pixabay {kind} {hid}"
        if kind == "image":
            dl = str(h.get("largeImageURL") or h.get("webformatURL") or "")
            thumb = str(h.get("previewURL") or h.get("webformatURL") or dl)
            if not dl:
                continue
            out.append(_item(id=f"pix_{hid}", source="pixabay", kind="image", title=title,
                             creator=str(h.get("user") or "Pixabay contributor"), license="Pixabay Content License",
                             page_url=str(h.get("pageURL") or ""), thumb_url=thumb, download_url=dl, ext="jpg",
                             width=_safe_int(h.get("imageWidth")), height=_safe_int(h.get("imageHeight")),
                             query=query))
        else:
            vids = h.get("videos") or {}
            v = vids.get("medium") or vids.get("small") or vids.get("large") or vids.get("tiny") or {}
            dl = str(v.get("url") or "")
            if not dl:
                continue
            thumb = str(v.get("thumbnail") or "")
            out.append(_item(id=f"pix_{hid}", source="pixabay", kind="video", title=title,
                             creator=str(h.get("user") or "Pixabay contributor"), license="Pixabay Content License",
                             page_url=str(h.get("pageURL") or ""), thumb_url=thumb, download_url=dl, ext="mp4",
                             width=_safe_int(v.get("width")), height=_safe_int(v.get("height")),
                             duration=_safe_float(h.get("duration")), query=query))
    return out


# ---------------------------------------------------------------------------
# Pexels (optional key)
# ---------------------------------------------------------------------------
def _search_pexels(kind: str, query: str, limit: int, page: int) -> list[dict]:
    key = _key_for("pexels")
    if not key:
        raise StoreError("Pexels needs a free API key — add it in Software Settings → Online Store Accounts.")
    if kind == "audio":
        raise StoreError("Pexels has no audio — try Openverse or Wikimedia Commons for music.")
    lim = max(1, min(24, limit))
    base = "https://api.pexels.com/v1/search" if kind == "image" else "https://api.pexels.com/videos/search"
    url = base + "?" + urllib.parse.urlencode({"query": query, "per_page": str(lim), "page": str(max(1, page))})
    try:
        j = _get_json(url, headers={"Authorization": key}, timeout=14)
    except StoreError as e:
        raise StoreError(f"Pexels: {e}") from None
    out: list[dict] = []
    if kind == "image":
        for p in j.get("photos") or []:
            if not isinstance(p, dict):
                continue
            src = p.get("src") or {}
            dl = str(src.get("original") or src.get("large2x") or src.get("large") or "")
            if not dl:
                continue
            out.append(_item(id=f"pex_{p.get('id')}", source="pexels", kind="image",
                             title=str(p.get("alt") or f"Pexels photo {p.get('id')}").strip()[:90],
                             creator=str(p.get("photographer") or "Pexels contributor"), license="Pexels License",
                             page_url=str(p.get("url") or ""),
                             thumb_url=str(src.get("large") or src.get("medium") or src.get("small") or dl),
                             download_url=dl, ext="jpg", width=_safe_int(p.get("width")),
                             height=_safe_int(p.get("height")), query=query))
    else:
        for v in j.get("videos") or []:
            if not isinstance(v, dict):
                continue
            files = [f for f in (v.get("video_files") or []) if isinstance(f, dict) and f.get("link")]
            if not files:
                continue

            def score(f):
                w = _safe_int(f.get("width"))
                if w <= 0 or w > 1920:
                    return (1, abs(w - 1280))
                return (0, abs(w - 1280))

            best = sorted(files, key=score)[0]
            user = v.get("user") or {}
            out.append(_item(id=f"pex_{v.get('id')}", source="pexels", kind="video",
                             title=f"Pexels video {v.get('id')}",
                             creator=str(user.get("name") or "Pexels contributor"), license="Pexels License",
                             page_url=str(v.get("url") or ""), thumb_url=str(v.get("image") or ""),
                             download_url=str(best.get("link") or ""), ext="mp4",
                             width=_safe_int(best.get("width")), height=_safe_int(best.get("height")),
                             duration=_safe_float(v.get("duration")), query=query))
    return out


_FETCHERS = {
    "openverse": _search_openverse,
    "wikimedia": _search_wikimedia,
    "nasa": _search_nasa,
    "pixabay": _search_pixabay,
    "pexels": _search_pexels,
}


# ---------------------------------------------------------------------------
# Public search
# ---------------------------------------------------------------------------
def search_assets(kind: str, query: str, source: str = "all", limit: int = 12, page: int = 1) -> tuple[list[dict], list[str]]:
    """Search one source or all compatible free sources.

    Returns ``(results, notes)``.  Notes are friendly status/warning lines
    (e.g. sources that timed out or need a key).  Raises ``StoreError`` for
    bad input or when the single requested source fails.
    """
    kind = str(kind or "image").lower()
    if kind not in KINDS:
        raise StoreError(f"Unknown media kind: {kind}")
    q = " ".join(str(query or "").split())
    if not q:
        raise StoreError("Type what you are looking for (e.g. “sunset”, “city night”, “lofi”).")
    source = str(source or "all").lower()
    limit = max(1, min(30, _safe_int(limit, 12)))
    page = max(1, _safe_int(page, 1))

    if source != "all":
        info = SOURCES.get(source)
        if not info:
            raise StoreError(f"Unknown store source: {source}")
        if kind not in info["kinds"]:
            raise StoreError(f"{info['label']} does not provide {KIND_LABELS.get(kind, kind).lower()}.")
        res = _FETCHERS[source](kind, q, limit, page)
        for r in res:
            r["query"] = q
        return res[:limit], []

    notes: list[str] = []
    todo: list[str] = []
    for sid in SOURCE_ORDER:
        info = SOURCES[sid]
        if kind not in info["kinds"]:
            continue
        if info.get("needs_key") and not _key_for(sid):
            continue
        todo.append(sid)
    if not todo:
        raise StoreError("No store source supports this media type right now.")
    per = max(4, min(10, max(4, limit // 2 + 2)))

    def run(sid):
        return sid, _FETCHERS[sid](kind, q, per, page)

    merged: dict[str, list[dict]] = {}
    with ThreadPoolExecutor(max_workers=min(4, len(todo)), thread_name_prefix="store") as ex:
        futs = {ex.submit(run, sid): sid for sid in todo}
        done, _pending = futures_wait(futs.keys(), timeout=18)
        for fut, sid in futs.items():
            label = SOURCES[sid]["label"]
            if fut not in done:
                notes.append(f"{label} timed out.")
                continue
            try:
                _sid, res = fut.result()
                merged[sid] = res
            except StoreError as e:
                notes.append(str(e))
            except Exception as e:  # noqa: BLE001
                notes.append(f"{label}: {e}")
    out: list[dict] = []
    seen: set[tuple[str, str]] = set()
    idx = 0
    order = [s for s in SOURCE_ORDER if merged.get(s)]
    while len(out) < max(limit, 18):
        added_any = False
        for sid in order:
            lst = merged[sid]
            if idx < len(lst):
                r = lst[idx]
                key = (r["source"], r["id"])
                if key not in seen:
                    seen.add(key)
                    out.append(r)
                added_any = True
        if not added_any:
            break
        idx += 1
    if not out and notes:
        # The first note explains what went wrong
        raise StoreError("; ".join(notes[:2]))
    return out, notes


# ---------------------------------------------------------------------------
# Download + attribution
# ---------------------------------------------------------------------------
def _slug(text: str, maxlen: int = 42) -> str:
    s = re.sub(r"[^A-Za-z0-9]+", "_", str(text or "")).strip("_")
    return (s[:maxlen].rstrip("_") or "asset")


def download_asset(item: dict, target_dir: str | Path | None = None, filename: str | None = None,
                   timeout: float = 120) -> Path:
    """Download a search result into the store folder (or ``target_dir``)."""
    if not isinstance(item, dict):
        raise StoreError("Invalid store item.")
    kind = str(item.get("kind") or "image").lower()
    source = str(item.get("source") or "")
    title = str(item.get("title") or "asset")
    url = str(item.get("download_url") or "")
    ext = str(item.get("ext") or "").lower().lstrip(".")
    if not url and source == "nasa" and item.get("asset_id"):
        url = _resolve_nasa_url(str(item["asset_id"]), kind)
    if not url:
        raise StoreError("This item has no downloadable file.")
    if ext not in DL_EXTS.get(kind, set()):
        ext = _ext_from_url(url, "jpg" if kind == "image" else ("mp4" if kind == "video" else "mp3"))
    if ext not in DL_EXTS.get(kind, set()):
        ext = "jpg" if kind == "image" else ("mp4" if kind == "video" else "mp3")
    target = Path(target_dir) if target_dir else Path(config.STORE_DIR)
    target.mkdir(parents=True, exist_ok=True)
    if filename:
        name = _slug(Path(filename).stem, 60) + "." + ext
    else:
        ident = re.sub(r"[^A-Za-z0-9]+", "", str(item.get("id") or ""))[-8:] or hashlib.sha1(url.encode()).hexdigest()[:8]
        name = f"{source or 'stock'}_{_slug(title)}_{ident}.{ext}"
    out = target / name
    if not (out.is_file() and out.stat().st_size > 64):
        _download_bytes(url, out, timeout=timeout)
    _record_attribution(item, out, target)
    return out


def _record_attribution(item: dict, path: Path, target: Path) -> None:
    try:
        att = target / "ATTRIBUTION.txt"
        line = (f"[{time.strftime('%Y-%m-%d %H:%M')}] {item.get('title', 'Untitled')} — "
                f"{item.get('creator') or 'Unknown'} — {item.get('license') or 'See source'} — "
                f"{item.get('source_label') or item.get('source') or ''} — {item.get('page_url') or ''} — "
                f"saved as {path.name}\n")
        try:
            existing = att.read_text(encoding="utf-8") if att.is_file() else ""
        except Exception:
            existing = ""
        if f"saved as {path.name}\n" in existing:
            return
        att.parent.mkdir(parents=True, exist_ok=True)
        with open(att, "a", encoding="utf-8") as f:
            f.write(line)
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Thumbnails (downloaded + converted to PNG with FFmpeg so Tk can show them)
# ---------------------------------------------------------------------------
def fetch_thumbnail(item: dict, width: int = 96, height: int = 54, timeout: float = 12) -> Path | None:
    """Download and cache a small PNG thumbnail for a result (or None)."""
    thumb = str(item.get("thumb_url") or "")
    if not thumb:
        return None
    key = hashlib.sha1(f"{thumb}|{width}x{height}|v1".encode("utf-8", "replace")).hexdigest()[:20]
    out = STORE_THUMB_DIR / f"{key}.png"
    try:
        if out.is_file() and out.stat().st_size > 60:
            return out
    except Exception:
        pass
    src = STORE_THUMB_DIR / f"{key}.src"
    try:
        _download_bytes(thumb, src, timeout=timeout, max_bytes=16 * 1024 * 1024)
    except Exception:
        try:
            if src.exists():
                src.unlink()
        except Exception:
            pass
        return None
    tmp_out = STORE_THUMB_DIR / f"{key}.tmp.png"
    try:
        cmd = [config.FFMPEG, "-y", "-loglevel", "error", "-i", str(src), "-vf",
               f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
               f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=0x0f1115",
               "-frames:v", "1", str(tmp_out)]
        kwargs = {}
        if hasattr(subprocess, "CREATE_NO_WINDOW"):
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
        r = subprocess.run(cmd, capture_output=True, timeout=25, **kwargs)
        if r.returncode == 0 and tmp_out.is_file() and tmp_out.stat().st_size > 60:
            os.replace(tmp_out, out)
            return out
    except Exception:
        pass
    finally:
        for p in (src, tmp_out):
            try:
                if p.exists():
                    p.unlink()
            except Exception:
                pass
    return None


def list_downloads() -> list[dict]:
    """Previously downloaded store files (newest first)."""
    out: list[dict] = []
    root = Path(config.STORE_DIR)
    try:
        if not root.is_dir():
            return []
        for p in root.iterdir():
            if p.is_file() and p.suffix.lower().lstrip(".") in (DL_EXTS["image"] | DL_EXTS["video"] | DL_EXTS["audio"]):
                st = p.stat()
                out.append({"path": str(p), "name": p.name, "size": st.st_size, "mtime": st.st_mtime})
    except Exception:
        return []
    out.sort(key=lambda d: -d["mtime"])
    return out


__all__ = [
    "StoreError", "SOURCES", "KINDS", "KIND_LABELS", "SOURCE_ORDER", "search_assets", "download_asset",
    "fetch_thumbnail", "source_status", "source_available", "list_downloads", "DL_EXTS",
]
