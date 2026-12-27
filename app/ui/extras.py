"""Settings, Online Store and MCP dialogs for EverCut Studio 2.0.

* :class:`SettingsDialog` — General / AI & API / Online Store Accounts / MCP / Storage
* :class:`OnlineStoreDialog` — search free stock media, download, add to timeline
* :class:`MCPDialog` — start/stop the MCP server and copy client configs

All network work runs in worker threads; results are applied through a queue
polled on the Tk main thread (no Tk calls from background threads).
"""
from __future__ import annotations

import os
import queue
import secrets
import threading
import time
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import messagebox, ttk

from .. import config, settings as settings_mod
from ..ai import providers, store as store_mod
from ..config import COLORS
from .dialogs import center_window
from .theme import ScrollFrame

SOURCE_ALL = "all"


def _fmt_size(n) -> str:
    try:
        n = float(n or 0)
    except Exception:
        return "0 B"
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024.0
    return f"{n:.1f} GB"


def _fmt_dur(sec) -> str:
    try:
        s = float(sec or 0)
    except Exception:
        return ""
    if s <= 0:
        return ""
    if s >= 60:
        return f"{int(s // 60)}:{int(round(s % 60)):02d}"
    return f"{s:.1f}s"


def _open_path(p) -> None:
    try:
        pp = Path(p)
        os.startfile(str(pp.parent if pp.suffix else pp))  # noqa: S606 - local file manager
    except Exception:
        try:
            os.startfile(str(p))  # noqa: S606
        except Exception:
            pass


# ===========================================================================
# Software Settings
# ===========================================================================
class SettingsDialog(tk.Toplevel):
    def __init__(self, parent, app, section: str = "general"):
        super().__init__(parent)
        self.app = app
        self.root_w = parent
        self.title("Software Settings — EverCut Studio")
        self.configure(bg=COLORS["panel"])
        try:
            self.transient(parent)
        except Exception:
            pass
        self.minsize(660, 540)
        self._data = settings_mod.load()
        self._last_provider = self._data["ai"].get("provider", "openai")
        self._build()
        center_window(self, 700, 620, parent)
        # jump to the requested tab
        tab_id = {"general": 0, "ai": 1, "api": 1, "store": 2, "mcp": 3, "storage": 4}.get(
            str(section or "general").lower(), 0)
        try:
            self._nb.select(tab_id)
        except Exception:
            pass
        self.protocol("WM_DELETE_WINDOW", self._close)
        self.bind("<Escape>", lambda _e: self._close())
        try:
            self.grab_set()
        except Exception:
            pass

    # -------------------------------------------------------------- helpers
    def _entry_row(self, parent, row, label, var, width=34, show=None, hint=None):
        tk.Label(parent, text=label, bg=COLORS["panel"], fg=COLORS["text"], anchor="w",
                 font=("Segoe UI", 9)).grid(row=row, column=0, sticky="w", pady=3, padx=(0, 8))
        cell = tk.Frame(parent, bg=COLORS["panel"])
        cell.grid(row=row, column=1, sticky="ew", pady=3)
        e = ttk.Entry(cell, textvariable=var, width=width, show=show or "")
        e.pack(side="left", fill="x", expand=True)
        if hint:
            tk.Label(parent, text=hint, bg=COLORS["panel"], fg=COLORS["muted"], anchor="w",
                     font=("Segoe UI", 7)).grid(row=row + 1, column=1, sticky="w")
            return e, row + 2
        return e, row + 1

    def _check(self, parent, row, text, var, hint=None):
        cb = ttk.Checkbutton(parent, text=text, variable=var)
        cb.grid(row=row, column=0, columnspan=2, sticky="w", pady=3)
        if hint:
            tk.Label(parent, text=hint, bg=COLORS["panel"], fg=COLORS["muted"], anchor="w",
                     justify="left", wraplength=540, font=("Segoe UI", 7)).grid(
                row=row + 1, column=0, columnspan=2, sticky="w", padx=(22, 0))
            return row + 2
        return row + 1

    # -------------------------------------------------------------- building
    def _build(self):
        tk.Label(self, text="Software Settings", bg=COLORS["panel"], fg=COLORS["text"],
                 font=("Segoe UI", 13, "bold")).pack(anchor="w", padx=16, pady=(12, 2))
        tk.Label(self, text=f"Saved in {settings_mod.settings_path()} · API keys never leave this PC.",
                 bg=COLORS["panel"], fg=COLORS["muted"], font=("Segoe UI", 8)).pack(anchor="w", padx=16)

        self._nb = ttk.Notebook(self)
        self._nb.pack(fill="both", expand=True, padx=12, pady=(8, 0))

        self._build_general()
        self._build_ai_tab()
        self._build_store_tab()
        self._build_mcp_tab()
        self._build_storage_tab()

        foot = tk.Frame(self, bg=COLORS["panel"])
        foot.pack(fill="x", padx=14, pady=10)
        ttk.Button(foot, text="Reset This Tab", command=self._reset_tab).pack(side="left")
        ttk.Button(foot, text="Cancel", command=self._close).pack(side="right", padx=(6, 0))
        ttk.Button(foot, text="Save Settings", style="Accent.TButton", command=self._save).pack(side="right")

    def _build_general(self):
        tab = tk.Frame(self._nb, bg=COLORS["panel"])
        self._nb.add(tab, text="General")
        tab.grid_columnconfigure(1, weight=1)
        d = self._data["general"]
        wrap = tk.Frame(tab, bg=COLORS["panel"])
        wrap.pack(fill="both", expand=True, padx=16, pady=12, anchor="n")
        wrap.grid_columnconfigure(1, weight=1)
        self.v_startpage = tk.StringVar(
            value="Motion Graphics Studio" if d.get("start_page") == "mg" else "Edit workspace")
        self.v_confirm_exit = tk.BooleanVar(value=bool(d.get("confirm_exit", True)))
        self.v_snap_default = tk.BooleanVar(value=bool(d.get("snap_default", True)))
        self.v_show_tips = tk.BooleanVar(value=bool(d.get("show_tips", True)))

        tk.Label(wrap, text="Start page", bg=COLORS["panel"], fg=COLORS["text"],
                 font=("Segoe UI", 9)).grid(row=0, column=0, sticky="w", pady=4)
        ttk.Combobox(wrap, textvariable=self.v_startpage, state="readonly", width=24,
                     values=["Edit workspace", "Motion Graphics Studio"]).grid(
            row=0, column=1, sticky="w", pady=4)
        r = 1
        r = self._check(wrap, r, "Ask to save when closing with unsaved edits", self.v_confirm_exit)
        r = self._check(wrap, r, "Snapping ON when the app starts", self.v_snap_default)
        r = self._check(wrap, r, "Show library hints", self.v_show_tips,
                        hint="Short tips under the library grids (e.g. “double-click to add”).")
        tk.Label(wrap, text=f"EverCut Studio {config.APP_VERSION} · Tkinter + FFmpeg · fully offline core",
                 bg=COLORS["panel"], fg=COLORS["muted"], font=("Segoe UI", 8)).grid(
            row=r + 1, column=0, columnspan=2, sticky="w", pady=(14, 0))

    def _provider_labels(self):
        return [p["label"] for p in settings_mod.PROVIDERS]

    def _label_to_provider(self, label):
        for p in settings_mod.PROVIDERS:
            if p["label"] == label:
                return p["id"]
        return "openai"

    def _build_ai_tab(self):
        tab = tk.Frame(self._nb, bg=COLORS["panel"])
        self._nb.add(tab, text="AI & API")
        d = self._data["ai"]
        prov = settings_mod.provider()
        wrap = tk.Frame(tab, bg=COLORS["panel"])
        wrap.pack(fill="both", expand=True, padx=16, pady=12, anchor="n")
        wrap.grid_columnconfigure(1, weight=1)

        self.v_ext_enabled = tk.BooleanVar(value=bool(d.get("external_enabled", False)))
        self.v_ext_creative = tk.BooleanVar(value=bool(d.get("creative_external", True)))
        self.v_provider = tk.StringVar(value=prov.get("label", "OpenAI"))
        self.v_api_key = tk.StringVar(value=d.get("api_key", ""))
        self.v_base_url = tk.StringVar(value=d.get("base_url") or prov.get("base_url", ""))
        self.v_model = tk.StringVar(value=d.get("model") or prov.get("model", ""))
        self.v_temp = tk.StringVar(value=str(d.get("temperature", 0.7)))
        self.v_timeout = tk.StringVar(value=str(d.get("timeout", 45)))
        self.v_tts_voice = tk.StringVar(value=d.get("tts_voice", ""))
        self.v_whisper_model = tk.StringVar(value=d.get("whisper_model", "tiny"))
        self.v_whisper_threads = tk.StringVar(value=str(d.get("whisper_threads", 4)))

        r = 0
        r = self._check(wrap, r, "Enable external AI (uses your API key over the internet)",
                        self.v_ext_enabled,
                        hint="OFF keeps EverCut 100% offline. ON only enables the provider below.")
        r = self._check(wrap, r, "Let AI generators refine results with the external AI first",
                        self.v_ext_creative,
                        hint="AI Title / Music / Transition / Effect ask the provider, then fall back offline on any error.")
        tk.Label(wrap, text="Provider", bg=COLORS["panel"], fg=COLORS["text"],
                 font=("Segoe UI", 9)).grid(row=r, column=0, sticky="w", pady=3)
        pcb = ttk.Combobox(wrap, textvariable=self.v_provider, state="readonly", width=30,
                           values=self._provider_labels())
        pcb.grid(row=r, column=1, sticky="w", pady=3)
        pcb.bind("<<ComboboxSelected>>", lambda _e: self._on_provider_changed())
        self.v_provider.trace_add("write", lambda *_a: self._on_provider_changed())
        provider_row = r
        r += 1
        # API key row with show/hide + get-key
        tk.Label(wrap, text="API key", bg=COLORS["panel"], fg=COLORS["text"],
                 font=("Segoe UI", 9)).grid(row=r, column=0, sticky="w", pady=3)
        kcell = tk.Frame(wrap, bg=COLORS["panel"])
        kcell.grid(row=r, column=1, sticky="ew", pady=3)
        self._key_entry = ttk.Entry(kcell, textvariable=self.v_api_key, show="•")
        self._key_entry.pack(side="left", fill="x", expand=True)
        self.v_show_key = tk.BooleanVar(value=False)
        ttk.Checkbutton(kcell, text="Show", variable=self.v_show_key,
                        command=self._toggle_key_vis).pack(side="left", padx=4)
        ttk.Button(kcell, text="Get a key…", command=self._open_key_page).pack(side="left")
        r += 1
        _e_, r = self._entry_row(wrap, r, "Base URL", self.v_base_url,
                                 hint="Leave as the provider default unless you use a proxy / local server (Ollama: http://127.0.0.1:11434/v1).")
        _e_, r = self._entry_row(wrap, r, "Model", self.v_model,
                                 hint="Pick a preset or type any model name your provider offers.")
        self._model_combo = _e_
        # temperature + timeout side by side
        tk.Label(wrap, text="Temperature · Timeout (s)", bg=COLORS["panel"], fg=COLORS["text"],
                 font=("Segoe UI", 9)).grid(row=r, column=0, sticky="w", pady=3)
        tcell = tk.Frame(wrap, bg=COLORS["panel"])
        tcell.grid(row=r, column=1, sticky="w", pady=3)
        ttk.Entry(tcell, textvariable=self.v_temp, width=7).pack(side="left")
        ttk.Entry(tcell, textvariable=self.v_timeout, width=7).pack(side="left", padx=6)
        r += 1
        _e_, r = self._entry_row(wrap, r, "Whisper model (captions)", self.v_whisper_model,
                                 hint="Local speech model: tiny / base / small / medium. Bigger = slower, more phrases in RAM.")
        _e_, r = self._entry_row(wrap, r, "Whisper threads", self.v_whisper_threads)
        _e_, r = self._entry_row(wrap, r, "Voiceover voice (Windows SAPI)", self.v_tts_voice)
        # status + test
        self.ai_status_lbl = tk.Label(wrap, text=providers.describe_status(), bg=COLORS["panel"],
                                      fg=COLORS["accent"], anchor="w", justify="left", wraplength=540,
                                      font=("Segoe UI", 8, "bold"))
        self.ai_status_lbl.grid(row=r, column=0, columnspan=2, sticky="w", pady=(8, 2))
        r += 1
        self.ai_test_lbl = tk.Label(wrap, text="", bg=COLORS["panel"], fg=COLORS["muted"],
                                    anchor="w", justify="left", wraplength=540, font=("Segoe UI", 8))
        self.ai_test_lbl.grid(row=r, column=0, columnspan=2, sticky="w")
        ttk.Button(wrap, text="Test Connection", command=self._test_connection).grid(
            row=r, column=1, sticky="e", pady=2)
        self._provider_row = provider_row

    def _toggle_key_vis(self):
        try:
            self._key_entry.configure(show="" if self.v_show_key.get() else "•")
        except Exception:
            pass

    def _current_provider_def(self):
        return settings_mod.PROVIDER_BY_ID.get(self._label_to_provider(self.v_provider.get()), PROVIDER_FALLBACK)

    def _open_key_page(self):
        url = self._current_provider_def().get("key_url") or ""
        if url:
            try:
                webbrowser.open(url)
            except Exception:
                pass

    def _on_provider_changed(self):
        new_id = self._label_to_provider(self.v_provider.get())
        if new_id == self._last_provider:
            return
        new = settings_mod.PROVIDER_BY_ID.get(new_id, PROVIDER_FALLBACK)
        old = settings_mod.PROVIDER_BY_ID.get(self._last_provider, PROVIDER_FALLBACK)
        cur_base = self.v_base_url.get().strip()
        if not cur_base or cur_base.rstrip("/") == (old.get("base_url") or "").rstrip("/"):
            self.v_base_url.set(new.get("base_url", ""))
        cur_model = self.v_model.get().strip()
        if not cur_model or cur_model in (old.get("models") or []) or cur_model == old.get("default_model"):
            self.v_model.set(new.get("default_model", ""))
        try:
            self._model_combo.configure(values=list(new.get("models") or []))
        except Exception:
            pass
        self._last_provider = new_id
        self.ai_status_lbl.configure(text=providers.describe_status())

    def _collect_ai_cfg(self) -> dict:
        pid = self._label_to_provider(self.v_provider.get())
        base = dict(settings_mod.provider(pid))
        base["api_key"] = self.v_api_key.get().strip()
        base["base_url"] = self.v_base_url.get().strip()
        base["model"] = self.v_model.get().strip()
        try:
            base["temperature"] = max(0.0, min(2.0, float(self.v_temp.get() or 0.7)))
        except Exception:
            base["temperature"] = 0.7
        try:
            base["timeout"] = max(5, min(60, int(float(self.v_timeout.get() or 45))))
        except Exception:
            base["timeout"] = 45
        return base

    def _test_connection(self):
        cfg = self._collect_ai_cfg()
        self.ai_test_lbl.configure(text="Connecting…", fg=COLORS["muted"])
        self.update_idletasks()

        def work():
            return providers.test_connection(cfg=cfg, timeout=min(25.0, float(cfg.get("timeout") or 25)))

        def run():
            ok, msg = work()
            self.ai_test_lbl.configure(text=("✓ " if ok else "✕ ") + msg,
                                       fg=(COLORS["good"] if ok else COLORS["danger"]))
            self.ai_status_lbl.configure(text=providers.describe_status())

        threading.Thread(target=run, daemon=True, name="evercut-api-test").start()

    def _build_store_tab(self):
        tab = tk.Frame(self._nb, bg=COLORS["panel"])
        self._nb.add(tab, text="Online Store")
        d = self._data["store"]
        wrap = tk.Frame(tab, bg=COLORS["panel"])
        wrap.pack(fill="both", expand=True, padx=16, pady=12, anchor="n")
        wrap.grid_columnconfigure(1, weight=1)
        self.v_pixabay_key = tk.StringVar(value=d.get("pixabay_key", ""))
        self.v_pexels_key = tk.StringVar(value=d.get("pexels_key", ""))
        self.v_safe_search = tk.BooleanVar(value=bool(d.get("safe_search", True)))
        labels = {"all": "All sources (free first)"}
        for s in store_mod.source_status():
            labels[s["id"]] = s["label"] + (" — key set ✓" if s["needs_key"] and s["key_set"] else
                                            (" — needs key" if s["needs_key"] else " — no key needed"))
        self._source_labels = labels
        cur = d.get("default_source", "all")
        self.v_default_source = tk.StringVar(value=labels.get(cur, "All sources (free first)"))

        r = 0
        _e_, r = self._entry_row(wrap, r, "Pixabay API key (optional)", self.v_pixabay_key,
                                 hint="Free key from pixabay.com/api/docs — unlocks Pixabay photos & videos in the Online Store.")
        ttk.Button(wrap, text="Get Pixabay key…",
                   command=lambda: webbrowser.open("https://pixabay.com/api/docs/")).grid(
            row=r, column=1, sticky="w", pady=2)
        r += 1
        _e_, r = self._entry_row(wrap, r, "Pexels API key (optional)", self.v_pexels_key,
                                 hint="Free key from pexels.com/api — unlocks Pexels photos & videos in the Online Store.")
        ttk.Button(wrap, text="Get Pexels key…",
                   command=lambda: webbrowser.open("https://www.pexels.com/api/")).grid(
            row=r, column=1, sticky="w", pady=2)
        r += 1
        r = self._check(wrap, r, "Safe search (Pixabay)", self.v_safe_search)
        tk.Label(wrap, text="Default store source", bg=COLORS["panel"], fg=COLORS["text"],
                 font=("Segoe UI", 9)).grid(row=r, column=0, sticky="w", pady=3)
        ttk.Combobox(wrap, textvariable=self.v_default_source, state="readonly", width=34,
                     values=list(labels.values())).grid(row=r, column=1, sticky="w", pady=3)
        r += 1
        n_dl = len(store_mod.list_downloads())
        tk.Label(wrap, text=f"No key needed for Openverse, Wikimedia Commons and NASA.",
                 bg=COLORS["panel"], fg=COLORS["muted"], anchor="w", wraplength=540,
                 font=("Segoe UI", 8)).grid(row=r, column=0, columnspan=2, sticky="w", pady=(8, 2))
        r += 1
        tk.Label(wrap, text=f"Downloaded items: {n_dl} · folder: {config.STORE_DIR}",
                 bg=COLORS["panel"], fg=COLORS["muted"], anchor="w", wraplength=540,
                 font=("Segoe UI", 8)).grid(row=r, column=0, columnspan=2, sticky="w")
        ttk.Button(wrap, text="Open Downloads Folder",
                   command=lambda: _open_path(config.STORE_DIR)).grid(row=r + 1, column=1, sticky="w", pady=4)

    def _build_mcp_tab(self):
        tab = tk.Frame(self._nb, bg=COLORS["panel"])
        self._nb.add(tab, text="MCP Server")
        d = self._data["mcp"]
        wrap = tk.Frame(tab, bg=COLORS["panel"])
        wrap.pack(fill="both", expand=True, padx=16, pady=12, anchor="n")
        wrap.grid_columnconfigure(1, weight=1)
        self.v_mcp_auto = tk.BooleanVar(value=bool(d.get("auto_start", False)))
        self.v_mcp_host = tk.StringVar(value=d.get("host", "127.0.0.1"))
        self.v_mcp_port = tk.StringVar(value=str(d.get("port", 8765)))
        self.v_mcp_token = tk.StringVar(value=d.get("token", ""))

        r = 0
        r = self._check(wrap, r, "Start the MCP server automatically when EverCut opens",
                        self.v_mcp_auto,
                        hint="Lets Claude Desktop / OpenCode / Cursor drive EverCut (tools: catalog, stock search, AI title/music, captions…).")
        _e_, r = self._entry_row(wrap, r, "Host", self.v_mcp_host,
                                 hint="127.0.0.1 = this PC only (recommended).")
        _e_, r = self._entry_row(wrap, r, "Port", self.v_mcp_port)
        tk.Label(wrap, text="Access token (optional)", bg=COLORS["panel"], fg=COLORS["text"],
                 font=("Segoe UI", 9)).grid(row=r, column=0, sticky="w", pady=3)
        tcell = tk.Frame(wrap, bg=COLORS["panel"])
        tcell.grid(row=r, column=1, sticky="ew", pady=3)
        ttk.Entry(tcell, textvariable=self.v_mcp_token, show="•").pack(side="left", fill="x", expand=True)
        ttk.Button(tcell, text="Generate", command=lambda: self.v_mcp_token.set(secrets.token_urlsafe(18))).pack(
            side="left", padx=4)
        r += 1
        self.mcp_status_lbl = tk.Label(wrap, text=self._mcp_status(), bg=COLORS["panel"],
                                       fg=COLORS["accent"], anchor="w", justify="left", wraplength=540,
                                       font=("Segoe UI", 8, "bold"))
        self.mcp_status_lbl.grid(row=r, column=0, columnspan=2, sticky="w", pady=(6, 2))
        r += 1
        bcell = tk.Frame(wrap, bg=COLORS["panel"])
        bcell.grid(row=r, column=0, columnspan=2, sticky="w", pady=2)
        ttk.Button(bcell, text="Start MCP Server", style="Accent.TButton",
                   command=self._mcp_start).pack(side="left")
        ttk.Button(bcell, text="Stop MCP Server", command=self._mcp_stop).pack(side="left", padx=6)
        ttk.Button(bcell, text="Copy Client Config", command=self._mcp_copy_config).pack(side="left")
        r += 1
        tk.Label(wrap, text="Paste a config into Claude Desktop (claude_desktop_config.json), "
                            "OpenCode (opencode.json) or another MCP client. "
                            "“Copy” copies the HTTP config for the values above — Save first for a new port/token.",
                 bg=COLORS["panel"], fg=COLORS["muted"], anchor="w", justify="left", wraplength=540,
                 font=("Segoe UI", 7)).grid(row=r, column=0, columnspan=2, sticky="w", pady=(4, 0))

    def _mcp_status(self):
        fn = getattr(self.app, "mcp_status_text", None)
        try:
            return fn() if callable(fn) else "MCP server status unavailable."
        except Exception:
            return "MCP server status unavailable."

    def _mcp_start(self):
        fn = getattr(self.app, "start_mcp_server", None)
        if callable(fn):
            try:
                ok, msg = fn()
            except Exception as e:
                ok, msg = False, str(e)
            self.mcp_status_lbl.configure(text=msg if msg else self._mcp_status(),
                                          fg=(COLORS["good"] if ok else COLORS["danger"]))
            if not msg:
                self.mcp_status_lbl.configure(text=self._mcp_status())

    def _mcp_stop(self):
        fn = getattr(self.app, "stop_mcp_server", None)
        if callable(fn):
            try:
                fn()
            except Exception as e:
                self.mcp_status_lbl.configure(text=f"Stop failed: {e}", fg=COLORS["danger"])
                return
        self.mcp_status_lbl.configure(text=self._mcp_status())

    def _mcp_copy_config(self):
        try:
            from ..ai import cli as mcp_cli
            host = self.v_mcp_host.get().strip() or "127.0.0.1"
            port = int(float(self.v_mcp_port.get() or 8765))
        except Exception:
            host, port = "127.0.0.1", 8765
        cfgs = mcp_cli.client_configs(host, port, self.v_mcp_token.get().strip())
        text = cfgs.get("Claude Desktop — HTTP", "")
        try:
            self.clipboard_clear()
            self.clipboard_append(text)
            self.update_idletasks()
            self.mcp_status_lbl.configure(text="✓ Claude Desktop HTTP config copied to the clipboard.")
        except Exception:
            pass

    def _build_storage_tab(self):
        tab = tk.Frame(self._nb, bg=COLORS["panel"])
        self._nb.add(tab, text="Storage")
        wrap = tk.Frame(tab, bg=COLORS["panel"])
        wrap.pack(fill="both", expand=True, padx=16, pady=12, anchor="n")
        wrap.grid_columnconfigure(1, weight=1)
        r = 0
        for label, path in settings_mod.storage_paths():
            tk.Label(wrap, text=label, bg=COLORS["panel"], fg=COLORS["text"], anchor="w",
                     font=("Segoe UI", 9)).grid(row=r, column=0, sticky="w", pady=3)
            tk.Label(wrap, text=str(path), bg=COLORS["panel"], fg=COLORS["muted"], anchor="w",
                     font=("Segoe UI", 8)).grid(row=r, column=1, sticky="w", pady=3)
            ttk.Button(wrap, text="Open", command=lambda p=path: _open_path(p)).grid(
                row=r, column=2, sticky="e", padx=(8, 0), pady=3)
            r += 1
        tk.Label(wrap, text="Downloads keep a credits list (ATTRIBUTION.txt) in the downloads folder. "
                            "Cache (previews/thumbnails) can be deleted safely — it rebuilds itself.",
                 bg=COLORS["panel"], fg=COLORS["muted"], anchor="w", justify="left", wraplength=540,
                 font=("Segoe UI", 7)).grid(row=r, column=0, columnspan=3, sticky="w", pady=(10, 0))

    # -------------------------------------------------------------- actions
    def _current_section(self) -> str:
        try:
            idx = self._nb.index(self._nb.select())
        except Exception:
            return "general"
        return ("general", "ai", "store", "mcp", "storage")[min(4, max(0, idx))]

    def _reset_tab(self):
        sec = self._current_section()
        if not messagebox.askyesno("Reset defaults",
                                   f"Reset the “{sec}” settings to their defaults?",
                                   parent=self):
            return
        settings_mod.reset(sec)
        self.app_ref_after_save()
        self._close()

    def app_ref_after_save(self):
        fn = getattr(self.app, "apply_settings", None)
        if callable(fn):
            try:
                fn()
            except Exception:
                pass

    def _collect(self) -> dict:
        # port validation (friendly message instead of a crash)
        try:
            port = int(float(self.v_mcp_port.get() or 8765))
            if not (1024 <= port <= 65535):
                raise ValueError
        except Exception:
            messagebox.showwarning("MCP port", "Port must be a number between 1024 and 65535.",
                                   parent=self)
            raise ValueError("bad port")
        try:
            temp = max(0.0, min(2.0, float(self.v_temp.get() or 0.7)))
        except Exception:
            temp = 0.7
        try:
            timeout = max(5, min(180, int(float(self.v_timeout.get() or 45))))
        except Exception:
            timeout = 45
        try:
            wth = max(1, min(32, int(float(self.v_whisper_threads.get() or 4))))
        except Exception:
            wth = 4
        src_label = self.v_default_source.get()
        src_id = SOURCE_ALL
        for k, v in self._source_labels.items():
            if v == src_label:
                src_id = k
                break
        return {
            "general": {
                "start_page": "mg" if self.v_startpage.get() == "Motion Graphics Studio" else "edit",
                "confirm_exit": bool(self.v_confirm_exit.get()),
                "snap_default": bool(self.v_snap_default.get()),
                "show_tips": bool(self.v_show_tips.get()),
            },
            "ai": {
                "external_enabled": bool(self.v_ext_enabled.get()),
                "creative_external": bool(self.v_ext_creative.get()),
                "provider": self._label_to_provider(self.v_provider.get()),
                "api_key": self.v_api_key.get().strip(),
                "base_url": self.v_base_url.get().strip(),
                "model": self.v_model.get().strip(),
                "temperature": temp,
                "timeout": timeout,
                "tts_voice": self.v_tts_voice.get().strip(),
                "whisper_model": self.v_whisper_model.get().strip() or "tiny",
                "whisper_threads": wth,
            },
            "store": {
                "pixabay_key": self.v_pixabay_key.get().strip(),
                "pexels_key": self.v_pexels_key.get().strip(),
                "safe_search": bool(self.v_safe_search.get()),
                "default_source": src_id,
            },
            "mcp": {
                "auto_start": bool(self.v_mcp_auto.get()),
                "host": self.v_mcp_host.get().strip() or "127.0.0.1",
                "port": port,
                "token": self.v_mcp_token.get().strip(),
            },
        }

    def _save(self):
        try:
            data = self._collect()
        except ValueError:
            return
        settings_mod.save(data)
        self.app_ref_after_save()
        try:
            self.app.set_status("Settings saved — " + providers.describe_status())
        except Exception:
            pass
        self._close()

    def _close(self):
        try:
            self.grab_release()
        except Exception:
            pass
        try:
            self.destroy()
        except Exception:
            pass


PROVIDER_FALLBACK = {"id": "openai", "label": "OpenAI", "base_url": "",
                     "default_model": "", "models": [], "key_url": "", "needs_key": True}


# ===========================================================================
# MCP dialog
# ===========================================================================
class MCPDialog(tk.Toplevel):
    def __init__(self, parent, app):
        super().__init__(parent)
        self.app = app
        self.title("Connect AI Agents — MCP Server")
        self.configure(bg=COLORS["panel"])
        try:
            self.transient(parent)
        except Exception:
            pass
        self.minsize(640, 460)
        self._build()
        center_window(self, 680, 500, parent)
        self.protocol("WM_DELETE_WINDOW", self._close)
        self.bind("<Escape>", lambda _e: self._close())

    def _build(self):
        tk.Label(self, text="Connect AI Agents (MCP)", bg=COLORS["panel"], fg=COLORS["text"],
                 font=("Segoe UI", 13, "bold")).pack(anchor="w", padx=16, pady=(12, 2))
        tk.Label(self, text="Let Claude Desktop, OpenCode, Cursor or another MCP client search stock media, "
                            "generate titles/music and drive editing tools inside EverCut.",
                 bg=COLORS["panel"], fg=COLORS["muted"], anchor="w", justify="left", wraplength=620,
                 font=("Segoe UI", 8)).pack(fill="x", padx=16)
        self.status_lbl = tk.Label(self, text=self._status(), bg=COLORS["panel"], fg=COLORS["accent"],
                                   anchor="w", justify="left", wraplength=620, font=("Segoe UI", 9, "bold"))
        self.status_lbl.pack(fill="x", padx=16, pady=(10, 2))
        row = tk.Frame(self, bg=COLORS["panel"])
        row.pack(fill="x", padx=16, pady=2)
        ttk.Button(row, text="Start MCP Server", style="Accent.TButton", command=self._start).pack(side="left")
        ttk.Button(row, text="Stop MCP Server", command=self._stop).pack(side="left", padx=6)
        ttk.Button(row, text="Open Software Settings → MCP…", command=self._open_settings).pack(side="left")

        tk.Label(self, text="CLIENT CONFIGURATION", bg=COLORS["panel"], fg=COLORS["muted"],
                 font=("Segoe UI", 7, "bold")).pack(anchor="w", padx=16, pady=(12, 3))
        crow = tk.Frame(self, bg=COLORS["panel"])
        crow.pack(fill="x", padx=16)
        self.v_kind = tk.StringVar()
        self._configs: dict[str, str] = {}
        self._refresh_configs()
        ttk.Combobox(crow, textvariable=self.v_kind, state="readonly", width=28,
                     values=list(self._configs.keys())).pack(side="left")
        ttk.Button(crow, text="Copy Config", style="Accent.TButton", command=self._copy).pack(side="left", padx=6)
        self.preview = tk.Text(self, bg=COLORS["panel2"], fg=COLORS["text"], relief="flat", bd=0,
                               font=("Consolas", 8), height=11, wrap="none")
        self.preview.pack(fill="both", expand=True, padx=16, pady=(6, 10))
        self.v_kind.trace_add("write", lambda *_a: self._show_preview())
        self._show_preview()
        foot = tk.Frame(self, bg=COLORS["panel"])
        foot.pack(fill="x", padx=16, pady=(0, 12))
        tk.Label(foot, text="HTTP binds to this PC only. Save a token in Settings → MCP to require one.",
                 bg=COLORS["panel"], fg=COLORS["muted"], anchor="w", font=("Segoe UI", 7)).pack(side="left")
        ttk.Button(foot, text="Close", command=self._close).pack(side="right")

    def _status(self):
        fn = getattr(self.app, "mcp_status_text", None)
        try:
            return fn() if callable(fn) else "MCP status unavailable."
        except Exception:
            return "MCP status unavailable."

    def _refresh_configs(self):
        try:
            from ..ai import cli as mcp_cli
            m = settings_mod.get("mcp")
            self._configs = mcp_cli.client_configs(m.get("host", "127.0.0.1"),
                                                    int(m.get("port", 8765)), m.get("token", ""))
        except Exception:
            self._configs = {"(unavailable)": ""}
        if not self.v_kind.get():
            self.v_kind.set("Claude Desktop — HTTP" if "Claude Desktop — HTTP" in self._configs
                            else next(iter(self._configs), ""))

    def _show_preview(self):
        try:
            txt = self._configs.get(self.v_kind.get(), "")
            self.preview.configure(state="normal")
            self.preview.delete("1.0", "end")
            self.preview.insert("end", txt)
            self.preview.configure(state="disabled")
        except Exception:
            pass

    def _copy(self):
        txt = self._configs.get(self.v_kind.get(), "")
        try:
            self.clipboard_clear()
            self.clipboard_append(txt)
            self.update_idletasks()
            self.status_lbl.configure(text="✓ Config copied — paste it into your MCP client, then restart the client.")
        except Exception:
            pass

    def _start(self):
        fn = getattr(self.app, "start_mcp_server", None)
        if callable(fn):
            try:
                ok, msg = fn()
            except Exception as e:
                ok, msg = False, str(e)
            self.status_lbl.configure(text=msg or self._status(),
                                      fg=(COLORS["good"] if ok else COLORS["danger"]))
            self._refresh_configs()
            self._show_preview()
            return
        self.status_lbl.configure(text="Starting the MCP server is not available right now.")

    def _stop(self):
        fn = getattr(self.app, "stop_mcp_server", None)
        if callable(fn):
            try:
                fn()
            except Exception:
                pass
        self.status_lbl.configure(text=self._status())

    def _open_settings(self):
        fn = getattr(self.app, "open_settings", None)
        if callable(fn):
            self._close()
            fn("mcp")

    def _close(self):
        try:
            self.destroy()
        except Exception:
            pass


# ===========================================================================
# Online Store
# ===========================================================================
class OnlineStoreDialog(tk.Toplevel):
    def __init__(self, parent, app, kind: str = "image", query: str = "", source: str | None = None):
        super().__init__(parent)
        self.app = app
        self.root = parent
        self.title("Online Store — Free Stock Media")
        self.configure(bg=COLORS["panel"])
        try:
            self.transient(parent)
        except Exception:
            pass
        self.minsize(860, 540)
        self._q: queue.Queue = queue.Queue()
        self._poll_id = None
        self._results: list[dict] = []
        self._thumb_labels: dict[int, tk.Label] = {}
        self._thumb_imgs: list[tk.PhotoImage] = []
        self._busy_ids: set[str] = set()
        self._kind_map = {"Images": "image", "Videos": "video", "Music & Audio": "audio"}
        self._kind_by_value = {v: k for k, v in self._kind_map.items()}
        self._source_map: dict[str, str] = {"All sources": SOURCE_ALL}
        for s in store_mod.source_status():
            label = s["label"] + ("" if s["available"] else " (add key in Settings)")
            self._source_map[label] = s["id"]
        self._label_by_source = {v: k for k, v in self._source_map.items()}
        self._build(kind or "image", query or "")
        center_window(self, 920, 600, parent)
        self.protocol("WM_DELETE_WINDOW", self._close)
        self.bind("<Escape>", lambda _e: self._close())
        if source and source in self._label_by_source:
            try:
                self.v_source.set(self._label_by_source[source])
            except Exception:
                pass
        elif source is None:
            try:
                default_src = settings_mod.get("store", "default_source", "all")
                if default_src in self._label_by_source:
                    self.v_source.set(self._label_by_source[default_src])
            except Exception:
                pass
        if query:
            self.root.after(50, self._search)

    # -------------------------------------------------------------- building
    def _build(self, kind: str, query: str):
        tk.Label(self, text="Online Store", bg=COLORS["panel"], fg=COLORS["text"],
                 font=("Segoe UI", 13, "bold")).pack(anchor="w", padx=16, pady=(12, 1))
        tk.Label(self, text="Free, downloadable stock media — Openverse · Wikimedia Commons · NASA "
                            "(+ Pixabay/Pexels with a free key). Licenses are shown on every card.",
                 bg=COLORS["panel"], fg=COLORS["muted"], anchor="w", justify="left", wraplength=860,
                 font=("Segoe UI", 8)).pack(fill="x", padx=16)

        bar = tk.Frame(self, bg=COLORS["panel"])
        bar.pack(fill="x", padx=16, pady=(8, 2))
        self.v_kind = tk.StringVar(value=self._kind_by_value.get(kind, "Images"))
        tk.Label(bar, text="Media", bg=COLORS["panel"], fg=COLORS["text"], font=("Segoe UI", 9)).pack(side="left")
        ttk.Combobox(bar, textvariable=self.v_kind, state="readonly", width=15,
                     values=list(self._kind_map.keys())).pack(side="left", padx=(4, 10))
        self.v_source = tk.StringVar(value=self._label_by_source.get(SOURCE_ALL, "All sources"))
        tk.Label(bar, text="Source", bg=COLORS["panel"], fg=COLORS["text"], font=("Segoe UI", 9)).pack(side="left")
        ttk.Combobox(bar, textvariable=self.v_source, state="readonly", width=26,
                     values=list(self._source_map.keys())).pack(side="left", padx=(4, 10))
        self.v_query = tk.StringVar(value=query)
        qe = ttk.Entry(bar, textvariable=self.v_query)
        qe.pack(side="left", fill="x", expand=True, ipady=2)
        qe.bind("<Return>", lambda _e: self._search())
        self.search_btn = ttk.Button(bar, text="Search", style="Accent.TButton", command=self._search)
        self.search_btn.pack(side="left", padx=(8, 0))
        try:
            qe.focus_set()
        except Exception:
            pass

        srow = tk.Frame(self, bg=COLORS["panel"])
        srow.pack(fill="x", padx=16, pady=(2, 4))
        self.status_lbl = tk.Label(srow, text="Type a search (e.g. “sunset city”, “lofi beats”, “earth from space”) and press Search.",
                                   bg=COLORS["panel"], fg=COLORS["muted"], anchor="w", wraplength=700,
                                   font=("Segoe UI", 8))
        self.status_lbl.pack(side="left", fill="x", expand=True)
        self.src_note = tk.Label(srow, text="", bg=COLORS["panel"], fg=COLORS["muted"], anchor="e",
                                 font=("Segoe UI", 7))
        self.src_note.pack(side="right")

        self.results_frame = ScrollFrame(self, bg=COLORS["panel"])
        self.results_frame.pack(fill="both", expand=True, padx=10, pady=(2, 4))

        foot = tk.Frame(self, bg=COLORS["panel"])
        foot.pack(fill="x", padx=16, pady=(2, 12))
        self.dl_lbl = tk.Label(foot, text="", bg=COLORS["panel"], fg=COLORS["muted"], anchor="w",
                               font=("Segoe UI", 8))
        self.dl_lbl.pack(side="left")
        ttk.Button(foot, text="Open Downloads Folder", command=self._refresh_dl_and_open).pack(side="left", padx=8)
        ttk.Button(foot, text="Show in Media Bin", command=self._show_media_bin).pack(side="left")
        tk.Label(foot, text="Downloads land in projects\\downloads with credits (ATTRIBUTION.txt).",
                 bg=COLORS["panel"], fg=COLORS["muted"], font=("Segoe UI", 7)).pack(side="left", padx=8)
        ttk.Button(foot, text="Close", style="Accent.TButton", command=self._close).pack(side="right")
        self._refresh_dl_label()
        self._poll_id = self.after(70, self._poll)

    def _refresh_dl_label(self):
        try:
            n = len(store_mod.list_downloads())
            self.dl_lbl.configure(text=f"Downloads: {n}")
        except Exception:
            pass

    def _refresh_dl_and_open(self):
        _open_path(config.STORE_DIR)
        self._refresh_dl_label()

    def _show_media_bin(self):
        try:
            self.app.library.set_tab("Media")
        except Exception:
            pass
        self._close()

    # -------------------------------------------------------------- searching
    def _search(self):
        query = " ".join((self.v_query.get() or "").split())
        kind = self._kind_map.get(self.v_kind.get(), "image")
        source = self._source_map.get(self.v_source.get(), SOURCE_ALL)
        if not query:
            self.status_lbl.configure(text="Type what you are looking for first (e.g. “sunset”).", fg=COLORS["danger"])
            return
        self.search_btn.configure(state="disabled")
        self.status_lbl.configure(text=f"Searching {self.v_kind.get().lower()} for “{query}”…", fg=COLORS["muted"])
        self._clear_results()
        q = queue.Queue()

        def work():
            try:
                res, notes = store_mod.search_assets(kind, query, source=source, limit=18, page=1)
                self._q.put(("search_ok", (res, notes, kind)))
            except Exception as e:  # noqa: BLE001
                self._q.put(("search_err", f"{e}"))

        threading.Thread(target=work, daemon=True, name="evercut-store-search").start()
        self._q = self._q  # keep poll loop bound to the same queue

    def _clear_results(self):
        self._results = []
        self._thumb_labels = {}
        self._thumb_imgs = []
        try:
            for w in self.results_frame.inner.winfo_children():
                w.destroy()
            self.results_frame.scroll_top()
        except Exception:
            pass

    def _render_results(self, results: list[dict], notes: list[str]):
        self.search_btn.configure(state="normal")
        inner = self.results_frame.inner
        self._clear_results()
        self._results = list(results or [])
        if not results:
            tk.Label(inner, text="No results found.\nTry different words, or pick “All sources”.",
                     bg=COLORS["panel"], fg=COLORS["muted"], justify="center", font=("Segoe UI", 10)).pack(pady=40)
            self.status_lbl.configure(text="No results — try another search.", fg=COLORS["muted"])
            return
        head = " · ".join(notes[:2]) if notes else ""
        self.status_lbl.configure(fg=COLORS["text"],
                                  text=f"{len(results)} result(s)" + (f" — {head}" if head else ""))
        grid = tk.Frame(inner, bg=COLORS["panel"])
        grid.pack(fill="x", padx=6, pady=6)
        for c in range(4):
            grid.grid_columnconfigure(c, weight=1, uniform="store")
        for i, item in enumerate(results):
            card = self._card(grid, i, item)
            card.grid(row=i // 4, column=i % 4, padx=4, pady=4, sticky="nsew")
        try:
            inner.update_idletasks()
            self.results_frame._on_inner()
        except Exception:
            pass
        # thumbnails in the background
        for i, item in enumerate(results):
            if item.get("thumb_url"):
                def tw(it=item):
                    p = store_mod.fetch_thumbnail(it, width=176, height=99)
                    self._q.put(("thumb", (i, str(p) if p else "")))
                threading.Thread(target=tw, daemon=True, name="evercut-store-thumb").start()

    def _card(self, parent, idx: int, item: dict) -> tk.Frame:
        card = tk.Frame(parent, bg=COLORS["panel2"], highlightthickness=1,
                        highlightbackground=COLORS["border"], highlightcolor=COLORS["border"])
        kind = item.get("kind", "image")
        if kind == "audio":
            glyph = "♫"
        elif kind == "video":
            glyph = "▶"
        else:
            glyph = "▤"
        thumb = tk.Label(card, bg="#0f1115", text=glyph, fg=COLORS["muted"],
                         font=("Segoe UI Symbol", 22), height=3, width=20)
        thumb.pack(fill="x", padx=6, pady=(6, 3))
        self._thumb_labels[idx] = thumb

        title = str(item.get("title") or "Untitled")
        if len(title) > 52:
            title = title[:50] + "…"
        tk.Label(card, text=title, bg=COLORS["panel2"], fg=COLORS["text"], anchor="w",
                 justify="left", wraplength=186, font=("Segoe UI", 8, "bold")).pack(fill="x", padx=8)
        creator = str(item.get("creator") or "Unknown")[:28]
        lic = str(item.get("license") or "See source")[:28]
        tk.Label(card, text=f"{creator} · {lic}", bg=COLORS["panel2"], fg=COLORS["muted"],
                 anchor="w", wraplength=186, font=("Segoe UI", 7)).pack(fill="x", padx=8)
        bits = [str(item.get("source_label") or item.get("source") or "").strip()]
        if item.get("width") and item.get("height"):
            bits.append(f"{item['width']}×{item['height']}")
        d = _fmt_dur(item.get("duration"))
        if d:
            bits.append(d)
        if item.get("size"):
            bits.append(_fmt_size(item["size"]))
        if item.get("ext"):
            bits.append(str(item["ext"]).upper())
        tk.Label(card, text=" · ".join(b for b in bits if b), bg=COLORS["panel2"],
                 fg=COLORS["accent"], anchor="w", wraplength=186, font=("Segoe UI", 7)).pack(fill="x", padx=8, pady=(1, 4))

        brow = tk.Frame(card, bg=COLORS["panel2"])
        brow.pack(fill="x", padx=6, pady=(0, 7))
        ttk.Button(brow, text="Download", command=lambda it=item: self._download(it, add=False)).pack(
            side="left", fill="x", expand=True)
        ttk.Button(brow, text="Add ▶", style="Accent.TButton",
                   command=lambda it=item: self._download(it, add=True)).pack(
            side="left", fill="x", expand=True, padx=(5, 0))
        return card

    # -------------------------------------------------------------- downloading
    def _download(self, item: dict, add: bool):
        iid = str(item.get("id") or item.get("download_url") or "")
        if iid in self._busy_ids:
            return
        self._busy_ids.add(iid)
        self.status_lbl.configure(text=("Downloading and adding to timeline…" if add else "Downloading…"),
                                  fg=COLORS["muted"])
        self.update_idletasks()

        def work():
            try:
                p = store_mod.download_asset(item)
                self._q.put(("dl_ok", (item, str(p), add)))
            except Exception as e:  # noqa: BLE001
                self._q.put(("dl_err", (item, f"{e}")))

        threading.Thread(target=work, daemon=True, name="evercut-store-dl").start()

    def _on_downloaded(self, item: dict, path_str: str, add: bool):
        self._busy_ids.discard(str(item.get("id") or item.get("download_url") or ""))
        path = Path(path_str)
        self._refresh_dl_label()
        if not add:
            self.status_lbl.configure(
                text=f"✓ Downloaded {path.name} → projects/downloads (credits in ATTRIBUTION.txt).",
                fg=COLORS["good"])
            try:
                self.app.set_status(f"Online Store: downloaded {path.name}")
            except Exception:
                pass
            return
        media = None
        try:
            target = str(path.resolve())
            for m in self.app.project.media.values():
                if str(Path(m.get("path", "")).resolve()) == target:
                    media = m
                    break
        except Exception:
            media = None
        if media is None:
            try:
                self.app.import_paths([str(path)])
            except Exception as e:
                self.status_lbl.configure(text=f"Downloaded, but import failed: {e}", fg=COLORS["danger"])
                return
            try:
                target = str(path.resolve())
                for m in self.app.project.media.values():
                    if str(Path(m.get("path", "")).resolve()) == target:
                        media = m
                        break
            except Exception:
                media = None
        if media is None:
            self.status_lbl.configure(text=f"✓ Downloaded {path.name} — find it in the Media Bin.",
                                      fg=COLORS["good"])
            return
        try:
            self.app.add_media_to_timeline(media, at=self.app.playhead)
            self.status_lbl.configure(text=f"✓ Added “{path.name}” to the timeline at {self.app.playhead:.2f}s.",
                                      fg=COLORS["good"])
        except Exception as e:
            self.status_lbl.configure(text=f"Downloaded {path.name}, but adding failed: {e}", fg=COLORS["danger"])

    # -------------------------------------------------------------- polling
    def _poll(self):
        self._poll_id = None
        try:
            while True:
                try:
                    tag, payload = self._q.get_nowait()
                except queue.Empty:
                    break
                if tag == "search_ok":
                    res, notes, _kind = payload
                    self._render_results(res or [], notes or [])
                elif tag == "search_err":
                    self.search_btn.configure(state="normal")
                    self.status_lbl.configure(text=f"✕ {payload}", fg=COLORS["danger"])
                elif tag == "thumb":
                    idx, pstr = payload
                    lbl = self._thumb_labels.get(idx)
                    if lbl is not None and pstr and Path(pstr).is_file():
                        try:
                            raw = tk.PhotoImage(file=pstr)
                            factor = max(1, raw.width() // 186)
                            img = raw.subsample(factor, factor) if factor > 1 else raw
                            self._thumb_imgs.append(img)
                            lbl.configure(image=img, text="")
                        except Exception:
                            pass
                elif tag == "dl_ok":
                    item, pstr, add = payload
                    self._on_downloaded(item, pstr, bool(add))
                elif tag == "dl_err":
                    item, msg = payload
                    self._busy_ids.discard(str(item.get("id") or item.get("download_url") or ""))
                    self.status_lbl.configure(text=f"✕ {msg}", fg=COLORS["danger"])
        except Exception:
            pass
        try:
            if self.winfo_exists():
                self._poll_id = self.after(70, self._poll)
        except Exception:
            pass

    def _close(self):
        if self._poll_id is not None:
            try:
                self.after_cancel(self._poll_id)
            except Exception:
                pass
            self._poll_id = None
        try:
            self.destroy()
        except Exception:
            pass


__all__ = ["SettingsDialog", "OnlineStoreDialog", "MCPDialog"]
