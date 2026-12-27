"""Motion Graphics Studio — After Effects-style composition workspace.

Layout
------
* top bar      : comp name, add-layer tools, undo/redo, Render MP4, Send to Timeline
* left panel   : templates · layers list · AI Motion prompt
* centre       : live compositing preview (NumPy/FFmpeg renderer) + transport
* right panel  : layer properties with keyframe stopwatches
* bottom       : AE-style layer timeline (bars, keyframe diamonds, playhead)
"""
from __future__ import annotations

import copy
import hashlib
import json
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import colorchooser, filedialog, messagebox, ttk

from ..config import COLORS, EXPORTS_DIR
from ..mg import model as M
from ..mg import render as R
from .icons import IconButton, _hide_tip, _show_tip, draw_glyph
from .theme import ScrollFrame, clock, round_rect

PANEL = COLORS["panel"]
BG = COLORS["bg"]
EDGE = COLORS["border"]
TEXT = COLORS["text"]
MUTED = COLORS["muted"]
ACCENT = COLORS["accent"]
ACCENT_HI = COLORS["accent_hover"]
INK = COLORS["accent_ink"]
HOVER = "#2a2e36"
ROW_ACTIVE = "#123330"
ENTRY_BG = "#101216"
BAR_BG = "#16171a"
TL_BG = "#141518"
TL_HEAD = "#191b1f"
CANVAS_BG = "#0b0c0f"
AMBER = "#ffd166"
CARD_BG = "#14161a"

TYPE_COLORS = {"text": "#c98a2e", "rect": "#4f83cc", "solid": "#3d434d", "ellipse": "#2780c9",
               "triangle": "#8a5cd6", "star": "#d9a326", "line": "#1f8fd0", "image": "#7c5cc4"}
KF_COLORS = {"x": "#45b7f0", "y": "#8fd8ff", "scale_x": "#ffd166", "scale_y": "#ffd166",
             "rotation": "#45b7f0", "opacity": "#b388ff"}

ADD_BUTTONS = [
    ("text", "text", "Add Text layer"),
    ("rect", "shape-rect", "Add Rectangle"),
    ("ellipse", "shape-ellipse", "Add Ellipse"),
    ("triangle", "shape-triangle", "Add Triangle"),
    ("star", "shape-star", "Add Star"),
    ("line", "shape-line", "Add Line"),
    ("solid", "solid", "Add Solid (full-frame background)"),
    ("image", "image", "Add Image…"),
]

LAYER_GLYPHS = {"text": "text", "rect": "shape-rect", "solid": "solid", "ellipse": "shape-ellipse",
                "triangle": "shape-triangle", "star": "shape-star", "line": "shape-line", "image": "image"}
TPL_ICONS = {"kinetic_title": "text", "lower_third": "align", "logo_reveal": "image", "neon_glow": "sparkle",
             "stat_card": "plus-circle", "bar_chart": "list", "bouncing_shapes": "star",
             "minimal_opener": "shape-line"}

SWATCHES = ["#ffffff", "#0b0d10", "#45b7f0", "#a5e3ff", "#7c4dff", "#45b7f0", "#ffd166", "#ff7a59",
            "#4da3ff", "#35c27a"]


def _even(n: float) -> int:
    v = max(2, int(round(float(n))))
    return v - (v % 2)


def _safe_name(text: str) -> str:
    out = "".join(ch if ch.isalnum() or ch in " -_()" else "_" for ch in str(text)).strip()
    return out or "Motion"


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, float(v)))


class MiniTile(tk.Canvas):
    """Compact rounded tile (icon + short label) used for templates."""

    def __init__(self, parent, icon: str, text: str, command, *, tooltip: str = "",
                 width: int = 94, height: int = 38, bg: str = PANEL):
        super().__init__(parent, width=width, height=height, bg=bg, highlightthickness=0, bd=0,
                         cursor="hand2")
        self.icon, self.text, self.command, self.tooltip = icon, text, command, tooltip
        self._own_w, self._own_h = width, height
        self._hover = False
        self._tip_job = None
        self.bind("<Enter>", self._enter)
        self.bind("<Leave>", self._leave)
        self.bind("<Button-1>", lambda _e: self.command())
        self._redraw()

    def _enter(self, _e=None):
        self._hover = True
        self._redraw()
        if self.tooltip:
            self._tip_job = self.after(480, self._tip)

    def _tip(self):
        self._tip_job = None
        if self._hover and self.tooltip:
            try:
                _show_tip(self, self.tooltip)
            except Exception:
                pass

    def _leave(self, _e=None):
        self._hover = False
        if self._tip_job is not None:
            try:
                self.after_cancel(self._tip_job)
            except Exception:
                pass
            self._tip_job = None
        try:
            _hide_tip()
        except Exception:
            pass
        self._redraw()

    def _redraw(self):
        self.delete("all")
        w, h = self._own_w, self._own_h
        fill = "#262b33" if self._hover else "#1f2228"
        outline = "#3c434e" if self._hover else "#2b2f37"
        round_rect(self, 1, 1, w - 1, h - 1, 7, fill=fill, outline=outline)
        draw_glyph(self, self.icon, 17, h / 2.0, 15, "#a5e3ff" if self._hover else "#9fb2c2",
                   accent=ACCENT if self._hover else None)
        self.create_text(30, h / 2.0, text=self.text, anchor="w", fill="#ffffff" if self._hover else "#d3d8e0",
                         font=("Segoe UI", 8, "bold" if self._hover else "normal"))


class MotionGraphicsPage(tk.Frame):
    """Dedicated motion-graphics workspace (hosted by MainWindow's page stack)."""

    def __init__(self, parent, app):
        super().__init__(parent, bg=BG)
        self.app = app
        self.root = app.root

        # ------------------------------------------------------------ state
        try:
            self.comp = M.load_comp() or M.default_comp()
        except Exception:
            self.comp = M.default_comp()
        self.time = 0.0
        self.playing = False
        self.loop = True
        self.selected_id: str | None = None
        self._visible = False
        self._undo: list[dict] = []
        self._redo: list[dict] = []
        self._play_job = None
        self._play_t0 = 0.0
        self._play_pos0 = 0.0
        self._prompt_ph = "e.g. Neon title saying LEVEL UP"
        self._example_i = 0
        self._kw: dict[str, IconButton] = {}
        self._kw_prev: dict[str, tuple] = {}
        self._prop_syncs: dict[str, object] = {}
        self._other_syncs: list = []
        self._kf_info = None
        self._ease_default = "ease"
        self._ease_var = None
        self._ease_combo = None
        self._updating_props = False
        self._frame_ring = None
        self._save_job = None
        self._kw_prev = {}
        self._drag = None
        self._tl_w, self._tl_h = 900, 198
        self._tl_geom_cache = None
        self._tl_rows: list[dict] = []
        self._kf_hits: list = []
        self._ph_line = None
        self._ph_handle = None
        self._pw, self._ph = 640, 360
        self._photo = None
        self._render_gen = 0
        self._shown_gen = -1
        self._last_job_gen = 0
        self._last_panel_sync = 0.0
        self._tick_job = None
        self._fit_job = None
        self._job = None
        self._result = None
        self._poll_job = None
        self._worker_started = False
        self._rcv = threading.Condition()
        self._exporting = False
        self._export_cancel: threading.Event | None = None
        self._render_sig = None
        self._render_file = None

        self._build_ui()
        layers = self.comp.get("layers", [])
        if layers:
            self.selected_id = layers[-1].get("id")
        self._rebuild_layers()
        self._rebuild_props()
        self._draw_timeline()
        self._update_time_labels()

    # ================================================================ layout
    def _build_ui(self):
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)
        self._build_topbar()

        body = tk.Frame(self, bg=EDGE)
        body.grid(row=1, column=0, sticky="nsew")
        body.grid_rowconfigure(0, weight=1)
        body.grid_columnconfigure(0, weight=0, minsize=214)
        body.grid_columnconfigure(1, weight=1)
        body.grid_columnconfigure(2, weight=0, minsize=294)
        self.body = body

        left = tk.Frame(body, bg=PANEL, width=214)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 1))
        left.grid_propagate(False)
        left.pack_propagate(False)
        self._build_left(left)

        center = tk.Frame(body, bg=CANVAS_BG)
        center.grid(row=0, column=1, sticky="nsew")
        center.grid_rowconfigure(0, weight=1)
        center.grid_columnconfigure(0, weight=1)
        self.center = center
        self.canvas = tk.Canvas(center, bg=CANVAS_BG, highlightthickness=0, bd=0)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        self._img_item = self.canvas.create_image(-9999, -9999, anchor="center")
        self._ring = self.canvas.create_rectangle(-10, -10, -5, -5, outline="#2a2e36", width=1)
        self.canvas.bind("<Configure>", self._on_canvas_configure)
        self._hint_item = self.canvas.create_text(0, 0, text="Rendering preview…", fill="#5b6472",
                                                  font=("Segoe UI", 9))
        transport = tk.Frame(center, bg=TL_BG, height=40)
        transport.grid(row=1, column=0, sticky="ew")
        transport.grid_propagate(False)
        transport.pack_propagate(False)
        tk.Frame(transport, bg=EDGE, height=1).pack(side="top", fill="x")
        self._build_transport(transport)

        right = tk.Frame(body, bg=PANEL, width=294)
        right.grid(row=0, column=2, sticky="nsew", padx=(1, 0))
        right.grid_propagate(False)
        right.pack_propagate(False)
        self._build_right(right)

        tl_wrap = tk.Frame(self, bg=PANEL, height=200)
        tl_wrap.grid(row=2, column=0, sticky="ew")
        tl_wrap.grid_propagate(False)
        tl_wrap.pack_propagate(False)
        self.tl = tk.Canvas(tl_wrap, bg=TL_BG, highlightthickness=0, bd=0, cursor="arrow")
        self.tl.pack(fill="both", expand=True)
        self.tl.bind("<Configure>", self._on_tl_configure)
        self.tl.bind("<ButtonPress-1>", self._tl_press)
        self.tl.bind("<B1-Motion>", self._tl_drag)
        self.tl.bind("<ButtonRelease-1>", self._tl_release)
        self.tl.bind("<Double-Button-1>", self._tl_double)
        self.tl.bind("<Button-3>", self._tl_right)

    def _build_topbar(self):
        bar = tk.Frame(self, bg=BAR_BG, height=46)
        bar.grid(row=0, column=0, sticky="ew")
        bar.grid_propagate(False)
        bar.pack_propagate(False)
        self.topbar = bar
        tk.Frame(bar, bg=EDGE, height=1).pack(side="bottom", fill="x")

        # ---- right cluster
        rf = tk.Frame(bar, bg=BAR_BG)
        rf.pack(side="right", padx=(0, 12), pady=9)
        self._render_btn = tk.Button(rf, text="Render MP4", command=self.render_mp4, bd=0, relief="flat",
                                     bg=ACCENT, fg=INK, activebackground=ACCENT_HI, activeforeground=INK,
                                     font=("Segoe UI", 8, "bold"), padx=12, pady=4, cursor="hand2",
                                     highlightthickness=0)
        self._render_btn.pack(side="left")
        IconButton(rf, "chevron-down", self._popup_render_menu, tooltip="Render options", width=20,
                   height=26, bg=BAR_BG, hover_bg=HOVER, icon_size=13).pack(side="left", padx=(1, 7))
        self._send_btn = tk.Button(rf, text="Send to Timeline  →", command=self.send_to_timeline, bd=0,
                                   relief="flat", bg="#2a2d33", fg=TEXT, activebackground="#353941",
                                   activeforeground="#ffffff", font=("Segoe UI", 8, "bold"), padx=10,
                                   pady=4, cursor="hand2", highlightthickness=0)
        self._send_btn.pack(side="left")
        tk.Frame(bar, bg="#2b2f37", width=1, height=22).pack(side="right", padx=6, pady=12)
        IconButton(bar, "save", self.save_comp_dialog, tooltip="Save composition to file…", width=30,
                   height=30, bg=BAR_BG, hover_bg=HOVER, icon_size=16).pack(side="right", padx=1, pady=8)
        IconButton(bar, "folder", self.open_comp_dialog, tooltip="Open a saved composition…", width=30,
                   height=30, bg=BAR_BG, hover_bg=HOVER, icon_size=16).pack(side="right", padx=1, pady=8)
        IconButton(bar, "plus-circle", self._popup_new_menu, tooltip="New composition", width=30,
                   height=30, bg=BAR_BG, hover_bg=HOVER, icon_size=16).pack(side="right", padx=1, pady=8)

        # ---- left cluster
        badge = tk.Canvas(bar, width=28, height=28, bg=BAR_BG, highlightthickness=0, bd=0)
        round_rect(badge, 1, 1, 27, 27, 7, fill="#0d2333", outline="#1d5a80")
        draw_glyph(badge, "mg", 14, 14, 17, "#8fd8ff", accent="#8fd8ff")
        badge.pack(side="left", padx=(12, 8), pady=9)
        tk.Label(bar, text="MOTION GRAPHICS", bg=BAR_BG, fg=TEXT,
                 font=("Segoe UI", 9, "bold")).pack(side="left")
        tk.Label(bar, text="STUDIO", bg=BAR_BG, fg="#a5e3ff",
                 font=("Segoe UI", 8, "bold")).pack(side="left", padx=(5, 10))

        self.name_var = tk.StringVar(value=str(self.comp.get("name", "Untitled")))
        ne = tk.Entry(bar, textvariable=self.name_var, bg=ENTRY_BG, fg=TEXT, insertbackground=TEXT,
                      relief="flat", font=("Segoe UI", 9), width=20, highlightthickness=1,
                      highlightbackground="#2c3038", highlightcolor=ACCENT, bd=0)
        ne.pack(side="left", ipady=3, padx=(0, 6))
        ne.bind("<Return>", self._on_name)
        ne.bind("<FocusOut>", self._on_name)
        self.name_entry = ne

        self._undo_btns = []
        self.undo_btn = IconButton(bar, "undo", self._pf_undo, tooltip="Undo (composition)", width=28,
                                   height=30, bg=BAR_BG, hover_bg=HOVER, icon_size=15)
        self.undo_btn.pack(side="left", padx=1, pady=8)
        self.redo_btn = IconButton(bar, "redo", self._pf_redo, tooltip="Redo (composition)", width=28,
                                   height=30, bg=BAR_BG, hover_bg=HOVER, icon_size=15)
        self.redo_btn.pack(side="left", padx=1, pady=8)

        tk.Frame(bar, bg="#2b2f37", width=1, height=22).pack(side="left", padx=(8, 8), pady=12)
        tk.Label(bar, text="ADD", bg=BAR_BG, fg="#6f7785",
                 font=("Segoe UI", 7, "bold")).pack(side="left", padx=(0, 4))
        for kind, glyph, tip in ADD_BUTTONS:
            IconButton(bar, glyph, lambda k=kind: self.add_layer_kind(k), tooltip=tip, width=30,
                       height=30, bg=BAR_BG, hover_bg=HOVER, icon_size=17,
                       color=("#c98a2e" if kind == "text" else "#c3c9d2")).pack(side="left", padx=1, pady=8)
        tk.Frame(bar, bg="#2b2f37", width=1, height=22).pack(side="left", padx=(8, 8), pady=12)

        self.note_lbl = tk.Label(bar, text="", bg=BAR_BG, fg="#a5e3ff", font=("Segoe UI", 8),
                                 anchor="w")
        self.note_lbl.pack(side="left", fill="x", expand=True, padx=(0, 6))
        self._update_undo_buttons()

    def _build_left(self, left):
        tk.Label(left, text="TEMPLATES", bg=PANEL, fg=MUTED,
                 font=("Segoe UI", 7, "bold")).pack(anchor="w", padx=12, pady=(10, 4))
        grid = tk.Frame(left, bg=PANEL)
        grid.pack(fill="x", padx=8)
        for c in range(2):
            grid.grid_columnconfigure(c, weight=1, uniform="tpl")
        for i, (key, label, desc, _glyph) in enumerate(M.TEMPLATES):
            tile = MiniTile(grid, TPL_ICONS.get(key, "sparkle"), label,
                            lambda k=key: self.apply_template(k), tooltip=desc, width=95, height=38)
            tile.grid(row=i // 2, column=i % 2, padx=2, pady=2, sticky="ew")

        hd = tk.Frame(left, bg=PANEL)
        hd.pack(fill="x", padx=12, pady=(12, 2))
        tk.Label(hd, text="LAYERS", bg=PANEL, fg=MUTED, font=("Segoe UI", 7, "bold")).pack(side="left")
        self.layers_count = tk.Label(hd, text="", bg=PANEL, fg="#6f7785", font=("Segoe UI", 7))
        self.layers_count.pack(side="left", padx=(5, 0))
        acts = tk.Frame(left, bg=PANEL)
        acts.pack(fill="x", padx=8, pady=(0, 3))
        IconButton(acts, "plus-circle", self._popup_add_layer, tooltip="Add layer…", width=28,
                   height=24, bg=PANEL, hover_bg=HOVER, icon_size=15, active_color=ACCENT).pack(side="left")
        self._tiny(acts, "▲", self._layer_up, "Bring layer forward").pack(side="left", padx=(2, 0))
        self._tiny(acts, "▼", self._layer_down, "Send layer backward").pack(side="left", padx=1)
        self._tiny(acts, "⧉", self._layer_dup, "Duplicate layer").pack(side="left", padx=1)
        self._tiny(acts, "✕", self._layer_del, "Delete layer").pack(side="left", padx=1)

        # ---- AI prompt card (anchored to the bottom)
        card = tk.Frame(left, bg=CARD_BG, highlightthickness=1, highlightbackground="#262a31")
        card.pack(side="bottom", fill="x", padx=8, pady=8)
        ch = tk.Frame(card, bg=CARD_BG)
        ch.pack(fill="x", padx=8, pady=(6, 2))
        ic = tk.Canvas(ch, width=16, height=16, bg=CARD_BG, highlightthickness=0, bd=0)
        ic.pack(side="left")
        draw_glyph(ic, "sparkle", 8, 8, 13, "#a5e3ff")
        tk.Label(ch, text="AI MOTION", bg=CARD_BG, fg=TEXT, font=("Segoe UI", 7, "bold")).pack(
            side="left", padx=(4, 0))
        ex = tk.Label(ch, text="example ↻", bg=CARD_BG, fg=MUTED, font=("Segoe UI", 7), cursor="hand2")
        ex.pack(side="right")
        ex.bind("<Button-1>", lambda _e: self.ai_example())
        ex.bind("<Enter>", lambda _e: ex.configure(fg=TEXT))
        ex.bind("<Leave>", lambda _e: ex.configure(fg=MUTED))
        row = tk.Frame(card, bg=CARD_BG)
        row.pack(fill="x", padx=8, pady=(2, 0))
        self.prompt_entry = tk.Entry(row, bg="#0e1014", fg=MUTED, insertbackground=TEXT, relief="flat",
                                     font=("Segoe UI", 8), highlightthickness=1,
                                     highlightbackground="#2c3038", highlightcolor=ACCENT, bd=0)
        self.prompt_entry.pack(fill="x", ipady=4)
        self.prompt_entry.insert(0, self._prompt_ph)
        self.prompt_entry.bind("<FocusIn>", self._prompt_focus_in)
        self.prompt_entry.bind("<FocusOut>", self._prompt_focus_out)
        self.prompt_entry.bind("<Return>", self._on_prompt_go)
        self.prompt_btn = tk.Button(card, text="✦  Generate Motion", command=self._on_prompt_go, bd=0,
                                    relief="flat", bg="#16405e", fg="#a5e3ff",
                                    activebackground="#1b5a54", activeforeground="#ffffff",
                                    font=("Segoe UI", 8, "bold"), pady=5, cursor="hand2",
                                    highlightthickness=0)
        self.prompt_btn.pack(fill="x", padx=8, pady=(6, 8))

        self.layers_sf = ScrollFrame(left, bg=PANEL)
        self.layers_sf.pack(fill="both", expand=True, pady=(0, 2))
        self.layers_box = self.layers_sf.inner

    def _build_right(self, right):
        hd = tk.Frame(right, bg=PANEL, height=30)
        hd.pack(fill="x")
        hd.pack_propagate(False)
        tk.Label(hd, text="PROPERTIES", bg=PANEL, fg=MUTED, font=("Segoe UI", 7, "bold")).pack(
            side="left", padx=12)
        tk.Label(hd, text="◆ keyframes", bg=PANEL, fg="#6f7785", font=("Segoe UI", 7)).pack(
            side="right", padx=10)
        tk.Frame(right, bg="#262a31", height=1).pack(fill="x")
        self.props_sf = ScrollFrame(right, bg=PANEL)
        self.props_sf.pack(fill="both", expand=True)
        self.props_body = self.props_sf.inner

    def _build_transport(self, bar):
        IconButton(bar, "skip-start", lambda: self._set_time(0.0, seek=True), tooltip="Go to start",
                   width=30, height=30, bg=TL_BG, hover_bg=HOVER, icon_size=15).pack(
            side="left", padx=(10, 2), pady=5)
        self.btn_play = IconButton(bar, "play", self.toggle_play, tooltip="Play / Pause (Space)",
                                   width=36, height=30, bg=TL_BG, hover_bg=HOVER, icon_size=19,
                                   accent=True, active_bg="#0d2333", active_color=ACCENT_HI)
        self.btn_play.pack(side="left", padx=2, pady=5)
        IconButton(bar, "skip-end", lambda: self._set_time(self._dur(), seek=True),
                   tooltip="Go to end", width=30, height=30, bg=TL_BG, hover_bg=HOVER,
                   icon_size=15).pack(side="left", padx=(2, 8), pady=5)
        self.btn_loop = IconButton(bar, "loop", self._toggle_loop, tooltip="Loop playback", width=30,
                                   height=30, bg=TL_BG, hover_bg=HOVER, active_bg="#0d2333",
                                   active_color=ACCENT_HI, icon_size=15)
        self.btn_loop.set_active(self.loop)
        self.btn_loop.pack(side="left", pady=5)
        tk.Frame(bar, bg="#2b2f37", width=1, height=18).pack(side="left", padx=10, pady=11)
        self.time_lbl = tk.Label(bar, text="0:00.0 / 0:06.0", bg=TL_BG, fg=TEXT,
                                 font=("Segoe UI", 9, "bold"))
        self.time_lbl.pack(side="left")
        self.info_lbl = tk.Label(bar, text="", bg=TL_BG, fg=MUTED, font=("Segoe UI", 8))
        self.info_lbl.pack(side="right", padx=12)
        self.fps_lbl = tk.Label(bar, text="", bg=TL_BG, fg="#a5e3ff", font=("Segoe UI", 8, "bold"))
        self.fps_lbl.pack(side="right", padx=(0, 10))

    def _tiny(self, parent, text, command, tooltip="", width=2):
        b = tk.Button(parent, text=text, command=command, bd=0, relief="flat", bg=PANEL, fg="#9aa2ad",
                      activebackground=HOVER, activeforeground="#ffffff", font=("Segoe UI", 8),
                      width=width, pady=1, cursor="hand2", highlightthickness=0)
        if tooltip:
            b.bind("<Enter>", lambda _e: self._tip_on(b, tooltip))
            b.bind("<Leave>", lambda _e: self._tip_off())
        return b

    def _tip_on(self, widget, text):
        try:
            _show_tip(widget, text)
        except Exception:
            pass

    def _tip_off(self):
        try:
            _hide_tip()
        except Exception:
            pass

    # ============================================================ comp state
    def _dur(self) -> float:
        return float(M.comp_duration(self.comp))

    def _layer(self, lid: str | None = None) -> dict | None:
        lid = self.selected_id if lid is None else lid
        if not lid:
            return None
        for ly in self.comp.get("layers", []):
            if ly.get("id") == lid:
                return ly
        return None

    def _note(self, text: str, kind: str = "ok"):
        col = {"ok": "#a5e3ff", "dim": MUTED, "err": "#ff8f85"}.get(kind, "#a5e3ff")
        txt = str(text)
        if len(txt) > 62:
            txt = txt[:59] + "…"
        try:
            self.note_lbl.configure(text=txt, fg=col)
        except Exception:
            pass

    def _autosave(self):
        try:
            M.MG_DIR.mkdir(parents=True, exist_ok=True)
            M.save_comp(self.comp)
        except Exception:
            pass

    # ---- composition-level undo
    def _snapshot(self):
        self._undo.append(copy.deepcopy(self.comp))
        if len(self._undo) > 40:
            self._undo.pop(0)
        self._redo.clear()
        self._update_undo_buttons()

    def _update_undo_buttons(self):
        try:
            self.undo_btn.set_enabled(bool(self._undo))
            self.redo_btn.set_enabled(bool(self._redo))
        except Exception:
            pass

    def _pf_undo(self):
        if not self._undo:
            return
        self.pause()
        self._redo.append(copy.deepcopy(self.comp))
        self.comp = self._undo.pop()
        self._after_history("Undo")

    def _pf_redo(self):
        if not self._redo:
            return
        self.pause()
        self._undo.append(copy.deepcopy(self.comp))
        self.comp = self._redo.pop()
        self._after_history("Redo")

    def _after_history(self, label: str):
        c = self.comp
        c.setdefault("layers", [])
        self._invalidate_preview()
        if self._layer() is None:
            self.selected_id = c["layers"][-1]["id"] if c["layers"] else None
        self.time = _clamp(self.time, 0.0, self._dur())
        try:
            self.name_var.set(str(c.get("name", "Untitled")))
        except Exception:
            pass
        self._autosave()
        self._rebuild_layers()
        self._rebuild_props()
        self._draw_timeline()
        self._update_static_labels()
        self._set_time(self.time)
        self._request_render(5)
        self._note(f"{label} — {self._layer().get('name', 'composition') if self._layer() else 'composition'}", "dim")

    def _adopt(self, new_comp: dict, label: str = ""):
        self.comp = new_comp
        self.time = 0.0
        self._invalidate_preview()
        layers = self.comp.get("layers", [])
        self.selected_id = layers[-1].get("id") if layers else None
        try:
            self.name_var.set(str(self.comp.get("name", "Untitled")))
        except Exception:
            pass
        self._autosave()
        self._rebuild_layers()
        self._rebuild_props()
        self._draw_timeline()
        self._update_static_labels()
        self._set_time(0.0)
        self._request_render(5)
        self._update_undo_buttons()
        if label:
            self._note(label)

    def _update_static_labels(self):
        try:
            c = self.comp
            n = len(c.get("layers", []))
            self.info_lbl.configure(text=f"{int(c.get('width', 1280))} × {int(c.get('height', 720))} · "
                                         f"{int(c.get('fps', 30))} fps · {n} layer{'s' if n != 1 else ''}")
            self.layers_count.configure(text=str(n))
        except Exception:
            pass
        self._update_time_labels()

    def _restart_worker_hint(self):
        pass

    # ---------------------------------------------------------- page events
    def on_show(self):
        self._visible = True
        self.comp.setdefault("layers", [])
        if self._layer() is None and self.comp["layers"]:
            self.selected_id = self.comp["layers"][-1].get("id")
        self.time = _clamp(self.time, 0.0, self._dur())
        try:
            self.name_var.set(str(self.comp.get("name", "Untitled")))
        except Exception:
            pass
        self._rebuild_layers()
        self._rebuild_props()
        self._draw_timeline()
        self._update_static_labels()
        self._update_time_labels()
        self._update_undo_buttons()
        self._on_canvas_configure()
        self._request_render(20)
        if not self.note_lbl.cget("text"):
            self._note("Motion Graphics Studio — pick a template, add layers or describe a motion.", "dim")

    def on_hide(self):
        self._visible = False
        self.pause()
        if self._fit_job is not None:
            try:
                self.after_cancel(self._fit_job)
            except Exception:
                pass
            self._fit_job = None

    # --------------------------------------------------------------- naming
    def _on_name(self, _e=None):
        try:
            new = self.name_var.get().strip() or "Untitled"
            if new != self.comp.get("name"):
                self.comp["name"] = new[:60]
                self._autosave()
                self._note("Composition renamed", "dim")
            self.name_var.set(self.comp.get("name", "Untitled"))
        except Exception:
            pass

    # ----------------------------------------------------------- structures
    def _commit_structure(self, label: str = "", *, props: bool = True, render: bool = True):
        self._autosave()
        self._update_undo_buttons()
        self._rebuild_layers()
        if props:
            self._rebuild_props()
        else:
            self._sync_kf_buttons()
        self._draw_timeline()
        self._update_static_labels()
        if render:
            self._request_render(8)
        if label:
            self._note(label)

    def _select(self, lid: str | None):
        if lid == self.selected_id:
            return
        self.selected_id = lid
        self._rebuild_layers()
        self._rebuild_props()
        self._draw_timeline()

    # -------------------------------------------------------------- layers
    def _add_layer_kind(self, kind: str):
        comp = self.comp
        W, H = float(comp["width"]), float(comp["height"])
        s = min(W, H) / 720.0
        layers = comp.setdefault("layers", [])
        n = sum(1 for l in layers if l.get("type") == kind) + 1
        off = ((len(layers) % 5) - 2) * 22.0 * s

        path = ""
        if kind == "image":
            path = filedialog.askopenfilename(
                parent=self.root, title="Choose an image for the layer",
                filetypes=[("Images", "*.png *.jpg *.jpeg *.bmp *.webp *.gif *.tif *.tiff"),
                           ("All files", "*.*")])
            if not path:
                return
            if not Path(path).is_file():
                self._note("That image file could not be found", "err")
                return

        self.pause()
        self._snapshot()
        if kind == "text":
            ly = M.add_layer(comp, "text", f"Text {n}", x=W / 2, y=H / 2 + off * 0.6, text="YOUR TEXT HERE")
            M.apply_animation_preset(ly, "slide_up", comp)
            label = "Added text layer"
        elif kind == "rect":
            ly = M.add_layer(comp, "rect", f"Rectangle {n}", x=W / 2 + off, y=H / 2 + off * 0.5,
                             width=round(360 * s), height=round(200 * s), radius=round(24 * s),
                             fill=M.PALETTE[(n + 1) % len(M.PALETTE)])
            M.apply_animation_preset(ly, "pop_in", comp)
            label = "Added rectangle"
        elif kind == "ellipse":
            ly = M.add_layer(comp, "ellipse", f"Ellipse {n}", x=W / 2 + off, y=H / 2 + off * 0.5,
                             width=round(220 * s), height=round(220 * s),
                             fill=M.PALETTE[(n + 2) % len(M.PALETTE)])
            M.apply_animation_preset(ly, "pop_in", comp)
            label = "Added ellipse"
        elif kind == "triangle":
            ly = M.add_layer(comp, "triangle", f"Triangle {n}", x=W / 2 + off, y=H / 2 + off * 0.5,
                             width=round(220 * s), height=round(190 * s),
                             fill=M.PALETTE[(n + 3) % len(M.PALETTE)])
            M.apply_animation_preset(ly, "spin_in", comp)
            label = "Added triangle"
        elif kind == "star":
            ly = M.add_layer(comp, "star", f"Star {n}", x=W / 2 + off, y=H / 2 + off * 0.5,
                             width=round(220 * s), height=round(220 * s), points=5, inner=0.42,
                             fill="#ffd166")
            M.apply_animation_preset(ly, "spin_in", comp)
            label = "Added star"
        elif kind == "line":
            ly = M.add_layer(comp, "line", f"Line {n}", x=W / 2, y=H / 2 + off * 1.4,
                             width=round(380 * s), height=round(14 * s), fill=M.PALETTE[(n + 4) % len(M.PALETTE)])
            M.apply_animation_preset(ly, "slide_left", comp)
            label = "Added line"
        elif kind == "solid":
            fill = M.PALETTE[(n * 3) % len(M.PALETTE)]
            ly = M.add_solid(comp, fill="#10141c", fill2="#0a0c10", name=f"Solid {n}")
            label = "Added full-frame solid background"
        elif kind == "image":
            dw, dh = R.image_dimensions(path)
            maxw = W * 0.55
            w0 = min(float(dw) if dw > 0 else 420.0, maxw)
            ly = M.add_layer(comp, "image", Path(path).stem[:24] or f"Image {n}", path=path,
                             x=W / 2, y=H / 2, width=round(w0, 1), height=0.0)
            M.apply_animation_preset(ly, "fade_in", comp)
            label = f"Added image “{Path(path).name}”"
        else:
            return
        self.selected_id = ly["id"]
        self._commit_structure(label, props=True)

    def add_layer_kind(self, kind: str):
        try:
            self._add_layer_kind(kind)
        except Exception as exc:
            self._note(f"Could not add layer: {exc}", "err")

    def _popup_add_layer(self):
        menu = tk.Menu(self, tearoff=0)
        for kind, _glyph, tip in ADD_BUTTONS:
            menu.add_command(label=tip.replace("Add ", ""), command=lambda k=kind: self.add_layer_kind(k))
        self._post_menu(menu)

    def _post_menu(self, menu: tk.Menu):
        try:
            menu.tk_popup(self.root.winfo_pointerx(), self.root.winfo_pointery())
        finally:
            try:
                menu.grab_release()
            except Exception:
                pass

    def _layer_up(self):
        ly = self._layer()
        if ly is None:
            return
        layers = self.comp["layers"]
        i = layers.index(ly)
        if i >= len(layers) - 1:
            self._note("Layer is already on top", "dim")
            return
        self._snapshot()
        layers[i], layers[i + 1] = layers[i + 1], layers[i]
        self._commit_structure("Layer moved forward", props=False)

    def _layer_down(self):
        ly = self._layer()
        if ly is None:
            return
        layers = self.comp["layers"]
        i = layers.index(ly)
        if i <= 0:
            self._note("Layer is already at the bottom", "dim")
            return
        self._snapshot()
        layers[i], layers[i - 1] = layers[i - 1], layers[i]
        self._commit_structure("Layer moved backward", props=False)

    def _layer_dup(self):
        ly = self._layer()
        if ly is None:
            return
        self._snapshot()
        new = M.duplicate_layer(self.comp, ly)
        self.selected_id = new["id"]
        self._commit_structure(f"Duplicated “{ly.get('name', 'Layer')}”", props=True)

    def _layer_del(self):
        ly = self._layer()
        if ly is None:
            return
        self._snapshot()
        M.remove_layer(self.comp, ly)
        layers = self.comp["layers"]
        self.selected_id = layers[-1]["id"] if layers else None
        self._commit_structure(f"Deleted “{ly.get('name', 'Layer')}”", props=True)

    def _toggle_vis(self, layer: dict):
        self._snapshot()
        layer["visible"] = not layer.get("visible", True)
        self._commit_structure(f"Layer {'shown' if layer['visible'] else 'hidden'}", props=layer.get("id") == self.selected_id)

    def _toggle_lock(self, layer: dict):
        self._snapshot()
        layer["locked"] = not layer.get("locked", False)
        self._commit_structure(f"Layer {'locked' if layer['locked'] else 'unlocked'}", props=layer.get("id") == self.selected_id)

    # ------------------------------------------------------ templates / AI
    def apply_template(self, key: str, text: str | None = None):
        info = M.TEMPLATE_DESCS.get(key)
        if not info:
            return
        label, _desc, _glyph = info
        self.pause()
        self._snapshot()
        W, H = int(self.comp.get("width", 1280)), int(self.comp.get("height", 720))
        fps, dur = int(self.comp.get("fps", 30)), 6.0
        new = M.new_comp(label, W, H, fps, dur)
        try:
            M.apply_template(new, key, text=text)
        except Exception as exc:
            self._undo.pop()
            self._update_undo_buttons()
            self._note(f"Template failed: {exc}", "err")
            return
        new["name"] = f"{label} — Template"
        self._adopt(new, label=f"Template — “{label}” applied")

    def ai_generate(self, prompt: str):
        p = " ".join(str(prompt or "").split())
        if not p:
            self._note("Describe the motion first — e.g. “Neon title saying LEVEL UP”", "err")
            return
        self.pause()
        self._snapshot()
        W, H = int(self.comp.get("width", 1280)), int(self.comp.get("height", 720))
        fps, dur = int(self.comp.get("fps", 30)), 6.0
        try:
            new = M.ai_make_comp(p, W, H, fps, dur)
        except Exception as exc:
            self._undo.pop()
            self._update_undo_buttons()
            self._note(f"AI Motion failed: {exc}", "err")
            return
        self._adopt(new, label=f"✦ AI Motion — {new.get('name', 'Composition')}")

    # ---------------------------------------------------- prompt entry glue
    def _prompt_text(self) -> str:
        try:
            val = self.prompt_entry.get().strip()
        except Exception:
            return ""
        return "" if val == self._prompt_ph else val

    def _prompt_focus_in(self, _e=None):
        if self.prompt_entry.get() == self._prompt_ph:
            self.prompt_entry.delete(0, "end")
            self.prompt_entry.configure(fg=TEXT)
        self._hide_page_tips()

    def _prompt_focus_out(self, _e=None):
        if not self.prompt_entry.get().strip():
            self.prompt_entry.delete(0, "end")
            self.prompt_entry.insert(0, self._prompt_ph)
            self.prompt_entry.configure(fg=MUTED)

    def _hide_page_tips(self):
        try:
            _hide_tip()
        except Exception:
            pass

    def _on_prompt_go(self, _e=None):
        text = self._prompt_text()
        if not text:
            self._note("Type a description first, or press “example ↻” for ideas", "err")
            try:
                self.prompt_entry.focus_set()
            except Exception:
                pass
            return "break"
        self.ai_generate(text)
        return "break"

    def ai_example(self):
        ex = M.AI_EXAMPLES[self._example_i % len(M.AI_EXAMPLES)]
        self._example_i += 1
        self.prompt_entry.delete(0, "end")
        self.prompt_entry.insert(0, ex)
        self.prompt_entry.configure(fg=TEXT)
        try:
            self.prompt_entry.focus_set()
            self.prompt_entry.icursor("end")
        except Exception:
            pass
        return ex

    # ------------------------------------------------------ file operations
    def _popup_new_menu(self):
        menu = tk.Menu(self, tearoff=0)
        menu.add_command(label="New composition heading (16:9 · 1280 × 720)",
                         command=lambda: self.new_comp(1280, 720))
        menu.add_separator()
        for label, w, h in (("HD 1280 × 720", 1280, 720), ("Full HD 1920 × 1080", 1920, 1080),
                            ("Vertical 1080 × 1920", 1080, 1920), ("Square 1080 × 1080", 1080, 1080),
                            ("Preview 640 × 360", 640, 360)):
            menu.add_command(label=f"Blank {label}", command=lambda ww=w, hh=h: self.new_comp(ww, hh))
        menu.add_separator()
        menu.add_command(label="Open saved composition…", command=self.open_comp_dialog)
        self._post_menu(menu)

    def new_comp(self, width: int = 1280, height: int = 720, fps: int = 30, duration: float = 6.0):
        self.pause()
        self._snapshot()
        comp = M.new_comp("Untitled Composition", width, height, fps, duration)
        try:
            title = M.add_layer(comp, "text", "Headline", text="MOTION TITLE")
            M.apply_animation_preset(title, "pop_in", comp)
        except Exception:
            pass
        self._adopt(comp, label=f"New composition — {width} × {height}")

    def open_comp_dialog(self):
        self.pause()
        try:
            M.MG_DIR.mkdir(parents=True, exist_ok=True)
        except Exception:
            pass
        p = filedialog.askopenfilename(parent=self.root, title="Open Motion Graphics composition",
                                       initialdir=str(M.MG_DIR),
                                       filetypes=[("Motion composition", "*.json"), ("All files", "*.*")])
        if not p:
            return
        c = M.load_comp(p)
        if not c:
            messagebox.showerror("Open composition", "That file is not a valid Motion Graphics composition.",
                                 parent=self.root)
            return
        self._snapshot()
        self._adopt(c, label=f"Opened “{Path(p).name}”")

    def save_comp_dialog(self):
        self._on_name()
        try:
            M.MG_DIR.mkdir(parents=True, exist_ok=True)
        except Exception:
            pass
        p = filedialog.asksaveasfilename(parent=self.root, title="Save Motion Graphics composition",
                                         initialdir=str(M.MG_DIR),
                                         initialfile=_safe_name(self.comp.get("name", "composition")) + ".json",
                                         defaultextension=".json",
                                         filetypes=[("Motion composition", "*.json")])
        if not p:
            return
        try:
            M.save_comp(self.comp, p)
            self._note(f"Saved ✓ {Path(p).name}")
        except Exception as exc:
            messagebox.showerror("Save composition", str(exc), parent=self.root)

    # ======================================================= preview renderer
    def _invalidate_preview(self):
        try:
            self.canvas.itemconfigure(self._img_item, state="hidden")
            self.canvas.itemconfigure(self._hint_item, state="normal")
            self._photo = None
            self._render_gen += 1
            self._shown_gen = self._render_gen
        except Exception:
            pass

    def _on_canvas_configure(self, _e=None):
        if self._fit_job is not None:
            try:
                self.after_cancel(self._fit_job)
            except Exception:
                pass
        self._fit_job = self.after(90, self._fit_and_render)

    def _fit_and_render(self):
        self._fit_job = None
        if not self._visible:
            return
        cw, ch = self.canvas.winfo_width(), self.canvas.winfo_height()
        if cw < 40 or ch < 40:
            return
        cw, ch = max(220, cw), max(140, ch)
        comp_ar = float(self.comp.get("width", 1280)) / max(1.0, float(self.comp.get("height", 720)))
        avail_w, avail_h = cw - 36, ch - 34
        w = avail_w
        h = w / comp_ar
        if h > avail_h:
            h = avail_h
            w = h * comp_ar
        pw = max(64, int(w))
        if pw > 960:
            pw = 960
        ph = max(36, int(round(pw / comp_ar)))
        self._pw, self._ph = _even(pw), _even(ph)
        cx, cy = cw // 2, ch // 2
        self.canvas.coords(self._ring, cx - self._pw / 2 - 1, cy - self._ph / 2 - 1,
                           cx + self._pw / 2 + 1, cy + self._ph / 2 + 1)
        self.canvas.coords(self._hint_item, cx, cy)
        self.canvas.coords(self._img_item, cx, cy)
        self.canvas.tag_raise(self._ring)
        self.canvas.tag_raise(self._hint_item)
        self._request_render(0)

    def _request_render(self, delay: int = 25):
        if not self._visible:
            return
        if self._tick_job is None:
            try:
                self._tick_job = self.after(delay, self._kick_render)
            except Exception:
                self._tick_job = None

    def _kick_render(self):
        self._tick_job = None
        if not self._visible:
            return
        self._render_gen += 1
        self._last_job_gen = self._render_gen
        job = (self._last_job_gen, copy.deepcopy(self.comp), float(self.time), int(self._pw), int(self._ph))
        with self._rcv:
            self._job = job
            if not self._worker_started:
                self._worker_started = True
                threading.Thread(target=self._render_worker, daemon=True, name="mg-preview").start()
            self._rcv.notify_all()
        if self._poll_job is None:
            try:
                self._poll_job = self.after(12, self._poll_preview)
            except Exception:
                self._poll_job = None

    def _render_worker(self):
        # Runs on a background thread: never touches Tk here. Results go to _result
        # and the main thread collects them from _poll_preview().
        while True:
            with self._rcv:
                while self._job is None:
                    self._rcv.wait()
                job = self._job
                self._job = None
            gen, comp, t, w, h = job
            ppm = None
            try:
                ppm = R.render_ppm(comp, t, w, h)
            except Exception:
                ppm = None
            with self._rcv:
                if self._result is None or gen >= self._result[0]:
                    self._result = (gen, ppm, t)

    def _poll_preview(self):
        self._poll_job = None
        if not self._visible:
            return
        res = None
        with self._rcv:
            if self._result is not None:
                res = self._result
                self._result = None
            busy = self._job is not None
            pending = self._last_job_gen != self._shown_gen
        if res is not None:
            gen, ppm, t = res
            self._frame_ready(gen, ppm, t)
        with self._rcv:
            pending = self._last_job_gen != self._shown_gen or self._job is not None
        if busy or pending or self.playing:
            try:
                self._poll_job = self.after(16, self._poll_preview)
            except Exception:
                self._poll_job = None

    def _frame_ready(self, gen: int, ppm, t: float):
        if not self._visible or not ppm or gen <= self._shown_gen:
            return
        try:
            img = tk.PhotoImage(data=ppm)
        except Exception:
            return
        self._shown_gen = gen
        self._photo = img
        cx, cy = self.canvas.winfo_width() // 2, self.canvas.winfo_height() // 2
        self.canvas.coords(self._img_item, cx, cy)
        self.canvas.itemconfigure(self._img_item, image=img, state="normal")
        self.canvas.itemconfigure(self._hint_item, state="hidden")

    # ============================================================== transport
    def _update_time_labels(self):
        try:
            self.time_lbl.configure(text=f"{clock(self.time)} / {clock(self._dur())}")
        except Exception:
            pass

    def _set_time(self, t: float, seek: bool = False, light: bool = False):
        self.time = _clamp(t, 0.0, self._dur())
        self._update_time_labels()
        if light:
            now = time.perf_counter()
            if now - self._last_panel_sync >= 0.18:
                self._last_panel_sync = now
                self._sync_prop_rows()
            self._move_playhead()
        else:
            self._sync_prop_rows()
            self._sync_kf_buttons()
            self._draw_timeline()
        if seek:
            if self.playing:
                self._rebase_play()
                self._request_render(0)
            else:
                self._request_render(5)

    def toggle_play(self):
        if self.playing:
            self.pause()
        else:
            self.play()

    def play(self):
        if not self._visible:
            return
        dur = self._dur()
        if self.time >= dur - 0.03:
            self.time = 0.0
            self._update_time_labels()
            self._request_render(0)
        self.playing = True
        self._play_pos0 = self.time
        self._play_t0 = time.perf_counter()
        try:
            self.btn_play.set_icon("pause")
            self.fps_lbl.configure(text="● PLAYING", fg="#ff8f85")
        except Exception:
            pass
        self._play_job = self.after(20, self._play_tick)

    def _rebase_play(self):
        self._play_pos0 = self.time
        self._play_t0 = time.perf_counter()

    def pause(self):
        if self._play_job is not None:
            try:
                self.after_cancel(self._play_job)
            except Exception:
                pass
            self._play_job = None
        if self.playing:
            self.playing = False
            try:
                self.btn_play.set_icon("play")
                self.fps_lbl.configure(text="LIVE", fg="#a5e3ff")
            except Exception:
                pass
            self._update_time_labels()
            self._sync_kf_buttons()

    def _play_tick(self):
        self._play_job = None
        if not self.playing:
            return
        dur = self._dur()
        t = self._play_pos0 + (time.perf_counter() - self._play_t0)
        if t >= dur:
            if self.loop:
                t = t % max(0.1, dur)
                self._play_pos0 = 0.0
                self._play_t0 = time.perf_counter()
            else:
                self.pause()
                self._set_time(dur)
                return
        self._set_time(t, light=True)
        self._request_render(0)
        self._play_job = self.after(30, self._play_tick)

    def _toggle_loop(self):
        self.loop = not self.loop
        try:
            self.btn_loop.set_active(self.loop)
        except Exception:
            pass
        self._note(f"Loop playback {'on' if self.loop else 'off'}", "dim")

    # ================================================================ layers list
    def _rebuild_layers(self):
        box = self.layers_box
        for w in box.winfo_children():
            w.destroy()
        layers = self.comp.get("layers", [])
        try:
            self.layers_count.configure(text=str(len(layers)))
        except Exception:
            pass
        if not layers:
            tk.Label(box, text="No layers yet.\nUse the ADD tools above\nor pick a template.", bg=PANEL,
                     fg="#6f7785", font=("Segoe UI", 8), justify="left").pack(anchor="w", padx=12, pady=10)
            return
        for ly in reversed(layers):
            sel = ly.get("id") == self.selected_id
            bg = ROW_ACTIVE if sel else PANEL
            vis = bool(ly.get("visible", True))
            lk = bool(ly.get("locked", False))
            row = tk.Frame(box, bg=bg, height=28, cursor="hand2")
            row.pack(fill="x", padx=(4, 4), pady=1)
            row.pack_propagate(False)
            if sel:
                tk.Frame(row, bg=ACCENT, width=3).pack(side="left", fill="y")
            IconButton(row, "eye" if vis else "eye-off", lambda l=ly: self._toggle_vis(l), width=24,
                       height=24, icon_size=14, bg=bg, hover_bg=HOVER,
                       color=("#c3c9d2" if vis else "#5d6575"), tooltip="Show / hide layer").pack(
                side="left", padx=(3 if sel else 2, 0), pady=2)
            ic = tk.Canvas(row, width=20, height=22, bg=bg, highlightthickness=0, bd=0)
            ic.pack(side="left", padx=(1, 0))
            draw_glyph(ic, LAYER_GLYPHS.get(ly.get("type"), "shape-rect"), 10, 11, 14,
                       TYPE_COLORS.get(ly.get("type"), "#c3c9d2"))
            IconButton(row, "lock" if lk else "unlock", lambda l=ly: self._toggle_lock(l), width=22,
                       height=24, icon_size=13, bg=bg, hover_bg=HOVER,
                       color=("#ffd166" if lk else "#5d6575"),
                       tooltip=("Unlock layer" if lk else "Lock layer")).pack(side="right", padx=(0, 1), pady=2)
            lbl = tk.Label(row, text=ly.get("name", "Layer"), bg=bg,
                           fg=(TEXT if vis else "#6b7280"),
                           font=("Segoe UI", 8, "bold" if sel else "normal"), anchor="w")
            lbl.pack(side="left", fill="x", expand=True, padx=(2, 0))
            for w in (row, lbl, ic):
                w.bind("<Button-1>", lambda e, l=ly: self._select(l.get("id")))
                w.bind("<Button-3>", lambda e, l=ly: self._layer_menu(e, l))

    def _layer_menu(self, event, layer: dict):
        self._select(layer.get("id"))
        menu = tk.Menu(self, tearoff=0)
        menu.add_command(label="Duplicate layer", command=self._layer_dup)
        menu.add_command(label="Bring forward", command=self._layer_up)
        menu.add_command(label="Send backward", command=self._layer_down)
        menu.add_separator()
        menu.add_command(label=("Hide layer" if layer.get("visible", True) else "Show layer"),
                         command=lambda: self._toggle_vis(layer))
        menu.add_command(label=("Unlock layer" if layer.get("locked") else "Lock layer"),
                         command=lambda: self._toggle_lock(layer))
        menu.add_separator()
        menu.add_command(label="Delete layer", command=self._layer_del)
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            try:
                menu.grab_release()
            except Exception:
                pass

    # ========================================================= property helpers
    def _sec(self, parent, title: str, top: int = 10):
        f = tk.Frame(parent, bg=PANEL)
        f.pack(fill="x", padx=(0, 6), pady=(top, 0))
        row = tk.Frame(f, bg=PANEL)
        row.pack(fill="x")
        tk.Label(row, text=title.upper(), bg=PANEL, fg="#8b93a0",
                 font=("Segoe UI", 7, "bold")).pack(side="left", padx=(12, 8))
        tk.Frame(row, bg="#2a2e36", height=1).pack(side="left", fill="x", expand=True)
        body = tk.Frame(f, bg=PANEL)
        body.pack(fill="x", pady=(3, 0))
        return body

    def _trow(self, parent):
        wrap = tk.Frame(parent, bg=PANEL)
        wrap.pack(fill="x", padx=(12, 8), pady=(4, 0))
        return wrap

    def _add_slider(self, parent, label, get, setv, lo, hi, fmt, *, kf_prop=None, extra=None, tip=""):
        wrap = tk.Frame(parent, bg=PANEL)
        wrap.pack(fill="x", padx=(12, 8), pady=(3, 0))
        top = tk.Frame(wrap, bg=PANEL)
        top.pack(fill="x")
        tk.Label(top, text=label, bg=PANEL, fg="#9aa2ad", font=("Segoe UI", 8), anchor="w").pack(side="left")
        val_lbl = tk.Label(top, text="", bg=PANEL, fg=TEXT, font=("Segoe UI", 8, "bold"), anchor="e")
        val_lbl.pack(side="right")
        if kf_prop:
            btn = IconButton(top, "keyframe", lambda p=kf_prop: self._toggle_kf(p), width=22, height=20,
                             icon_size=13, bg=PANEL, hover_bg=HOVER, active_bg="#3a3020",
                             active_color="#ffd166", color="#77808c",
                             tooltip=(tip or f"Keyframe {label} at the playhead"))
            btn.pack(side="right", padx=(0, 4))
            self._kw[kf_prop] = btn
        try:
            cur = _clamp(float(get()), lo, hi)
        except Exception:
            cur = lo
        var = tk.DoubleVar(value=cur)
        val_lbl.configure(text=fmt(cur))
        state = {"pushed": False}

        def sync():
            try:
                v = _clamp(float(get()), lo, hi)
                var.set(v)
                val_lbl.configure(text=fmt(v))
            except Exception:
                pass

        def on_move(v):
            if self._updating_props:
                return
            try:
                fv = float(v)
            except Exception:
                return
            if not state["pushed"]:
                self._snapshot()
                state["pushed"] = True
            if kf_prop:
                ly = self._layer()
                if ly is not None:
                    M.set_prop(ly, kf_prop, fv, self.time)
            else:
                try:
                    setv(fv)
                except Exception:
                    pass
            val_lbl.configure(text=fmt(fv))
            if extra is not None:
                try:
                    extra(fv)
                except Exception:
                    pass
            self._live_edit()

        def release(_e=None):
            if state["pushed"]:
                state["pushed"] = False
                self._release_edit()

        sc = ttk.Scale(wrap, from_=lo, to=hi, variable=var, orient="horizontal", command=on_move)
        sc.pack(fill="x", pady=(0, 0))
        sc.bind("<ButtonRelease-1>", release)
        sc.bind("<FocusOut>", release)
        sc.bind("<ButtonPress-1>", lambda _e: self._hide_page_tips())
        if kf_prop:
            self._prop_syncs[kf_prop] = sync
        else:
            self._other_syncs.append(sync)
        return sc

    def _layer_slider(self, sec, ly, label, prop, lo, hi, fmt, *, get=None, setv=None):
        g = get or (lambda p=prop: float(ly.get(p, 0.0) or 0.0))
        s = setv or (lambda v, p=prop: ly.__setitem__(p, round(float(v), 3)))
        return self._add_slider(sec, label, g, s, lo, hi, fmt)

    def _color_row(self, parent, label, get, setv):
        wrap = tk.Frame(parent, bg=PANEL)
        wrap.pack(fill="x", padx=(12, 8), pady=(4, 0))
        top = tk.Frame(wrap, bg=PANEL)
        top.pack(fill="x")
        tk.Label(top, text=label, bg=PANEL, fg="#9aa2ad", font=("Segoe UI", 8), anchor="w").pack(side="left")
        val_lbl = tk.Label(top, text="", bg=PANEL, fg="#8b93a0", font=("Consolas", 7), anchor="e")
        val_lbl.pack(side="right")
        sw = tk.Frame(wrap, bg=PANEL)
        sw.pack(fill="x", pady=(3, 0))
        items = []

        def paint():
            cur = str(get() or "#ffffff").lower()
            try:
                val_lbl.configure(text=cur)
            except Exception:
                pass
            for cv, col in items:
                try:
                    cv.delete("all")
                    round_rect(cv, 2, 2, 15, 15, 3, fill=col,
                               outline=("#ffffff" if col.lower() == cur else "#3a4049"))
                except Exception:
                    pass

        def choose(col):
            if str(get() or "").lower() == str(col).lower():
                return
            self._snapshot()
            setv(col)
            paint()
            self._click_edit()

        for col in SWATCHES:
            cv = tk.Canvas(sw, width=17, height=17, bg=PANEL, highlightthickness=0, bd=0, cursor="hand2")
            cv.pack(side="left", padx=(0, 2))
            cv.bind("<Button-1>", lambda _e, c=col: choose(c))
            items.append((cv, col))

        def custom():
            try:
                res = colorchooser.askcolor(color=str(get() or "#ffffff"), title=label, parent=self.root)
            except Exception:
                res = None
            if res and res[1]:
                choose(res[1])

        cb = tk.Button(sw, text="…", command=custom, bd=0, relief="flat", bg="#20232a", fg=TEXT,
                       activebackground=HOVER, activeforeground="#ffffff", font=("Segoe UI", 7, "bold"),
                       padx=5, pady=0, cursor="hand2", highlightthickness=0)
        cb.pack(side="left", padx=(2, 0))
        paint()
        self._other_syncs.append(paint)
        return paint

    def _toggle_btn(self, parent, text, get, setv, *, width=None, tip=""):
        b = tk.Button(parent, text=text, bd=0, relief="flat", font=("Segoe UI", 8, "bold"), padx=10,
                      pady=3, cursor="hand2", highlightthickness=1)

        def paint():
            a = bool(get())
            b.configure(bg=("#16405e" if a else "#20232a"), fg=("#a5e3ff" if a else "#aab2bd"),
                        activebackground=("#1b5a54" if a else HOVER), activeforeground="#ffffff",
                        highlightbackground=(ACCENT if a else "#2b2f37"), highlightcolor=ACCENT)

        def click():
            self._snapshot()
            setv(not bool(get()))
            paint()
            self._click_edit()

        b.configure(command=click)
        if width:
            b.configure(width=width)
        if tip:
            b.bind("<Enter>", lambda _e: self._tip_on(b, tip))
            b.bind("<Leave>", lambda _e: self._tip_off())
        paint()
        return b

    # --------------------------------------------------------- edit plumbing
    def _live_edit(self):
        self._draw_timeline()
        self._request_render(14)

    def _click_edit(self):
        self._autosave()
        self._update_undo_buttons()
        self._sync_kf_buttons()
        self._draw_timeline()
        self._request_render(10)

    def _release_edit(self):
        self._autosave()
        self._update_undo_buttons()
        self._sync_prop_rows()
        self._sync_kf_buttons()
        self._draw_timeline()
        self._request_render(0)

    def _sync_prop_rows(self):
        if not self._prop_syncs and not self._other_syncs:
            return
        prev = self._updating_props
        self._updating_props = True
        try:
            for fn in list(self._prop_syncs.values()) + list(self._other_syncs):
                try:
                    fn()
                except Exception:
                    pass
        finally:
            self._updating_props = prev

    def _sync_kf_buttons(self):
        ly = self._layer()
        t = self.time
        for prop, btn in list(self._kw.items()):
            try:
                if ly is None:
                    btn.set_color("#77808c")
                    continue
                kfs = M.kf_list(ly, prop)
                at = M.has_kf_at(ly, prop, t, tol=0.03)
                state = (at, bool(kfs))
                if self._kw_prev.get(prop) != state:
                    self._kw_prev[prop] = state
                    btn.set_active(at)
                    btn.set_color((ACCENT_HI if (kfs and not at) else "#77808c"))
            except Exception:
                pass
        # keyframe summary
        try:
            if self._kf_info is not None:
                if ly is None:
                    txt = ""
                else:
                    items = []
                    for p in M.ANIMATABLE:
                        for k in M.kf_list(ly, p):
                            items.append((float(k[0]), p))
                    if not items:
                        txt = "No keyframes yet — click ◆ beside a transform slider, or pick a preset below."
                    else:
                        items.sort()
                        shown = ", ".join(f"{tp} @ {tt:.2f}s" for tt, tp in items[:4])
                        txt = (f"{len(items)} keyframe{'s' if len(items) != 1 else ''}: {shown}"
                               + (" …" if len(items) > 4 else ""))
                self._kf_info.configure(text=txt)
        except Exception:
            pass
        self._sync_ease_combo()

    def _sync_ease_combo(self):
        if self._ease_var is None:
            return
        ly = self._layer()
        if ly is None:
            return
        for p in M.animated_props(ly):
            idx = M.kf_near_index(ly, p, self.time, tol=0.035)
            if idx is not None:
                kf = M.kf_list(ly, p)[idx]
                ease = kf[2] if len(kf) > 2 else "ease"
                try:
                    self._ease_var.set(M.EASE_LABELS.get(ease, "Smooth"))
                except Exception:
                    pass
                return

    # --------------------------------------------------------- kf / animation
    def _toggle_kf(self, prop: str):
        ly = self._layer()
        if ly is None:
            return
        if ly.get("locked"):
            self._note("Layer is locked — unlock it from the Layers list to animate", "dim")
            return
        if self.playing:
            self.pause()
        self._snapshot()
        t = round(_clamp(self.time, 0.0, self._dur()), 3)
        res = M.kf_toggle(ly, prop, t, ease=self._ease_default)
        self._autosave()
        self._update_undo_buttons()
        self._sync_prop_rows()
        self._sync_kf_buttons()
        self._draw_timeline()
        self._request_render(8)
        cnt = len(M.kf_list(ly, prop))
        extra = f" ({cnt} total)" if cnt else ""
        self._note(f"{M.ANIM_LABELS.get(prop, prop)} — keyframe {res} at {t:.2f}s{extra}", "dim")

    def _apply_ease(self, _e=None):
        ly = self._layer()
        if ly is None or self._ease_var is None:
            return
        label = self._ease_var.get()
        ease = "ease"
        for k, v in M.EASE_LABELS.items():
            if v == label:
                ease = k
                break
        self._ease_default = ease
        hit = 0
        snap = False
        for p in M.animated_props(ly):
            idx = M.kf_near_index(ly, p, self.time, tol=0.05)
            if idx is not None:
                if not snap:
                    self._snapshot()
                    snap = True
                kfs = M.kf_list(ly, p)
                kfs[idx][2] = ease
                hit += 1
        if hit:
            self._autosave()
            self._update_undo_buttons()
            self._draw_timeline()
            self._note(f"Easing — {label} applied to {hit} keyframe(s) at {self.time:.2f}s", "dim")
        else:
            self._note(f"Easing — new keyframes will use “{label}”", "dim")

    def _apply_preset(self, key: str):
        ly = self._layer()
        if ly is None:
            return
        if ly.get("locked"):
            self._note("Layer is locked — unlock it from the Layers list to animate", "dim")
            return
        self.pause()
        self._snapshot()
        try:
            M.apply_animation_preset(ly, key, self.comp)
        except Exception as exc:
            self._undo.pop()
            self._update_undo_buttons()
            self._note(f"Preset failed: {exc}", "err")
            return
        self._autosave()
        self._update_undo_buttons()
        self._sync_prop_rows()
        self._kw_prev.clear()
        self._sync_kf_buttons()
        self._draw_timeline()
        self._request_render(8)
        if key == "clear":
            self._note("Animation cleared", "dim")
        else:
            name = dict(M.ANIM_PRESETS).get(key, key)
            self._note(f"Animation preset — {name}", "dim")

    # ============================================================ properties UI
    def _safe_yview(self, v: float = 0.0):
        def go():
            try:
                self.props_sf.canvas.yview_moveto(v)
            except Exception:
                pass
        try:
            self.after_idle(go)
        except Exception:
            pass

    def _layer_sub(self, ly: dict) -> str:
        t = ly.get("type", "rect")
        s = (f"{M.TYPE_LABELS.get(t, t)} layer · in {float(ly.get('start', 0.0)):.2f}s → "
             f"out {float(ly.get('end', self._dur())):.2f}s")
        if ly.get("locked"):
            s += " · LOCKED"
        if not ly.get("visible", True):
            s += " · HIDDEN"
        return s

    def _schedule_autosave(self):
        if self._save_job is not None:
            try:
                self.after_cancel(self._save_job)
            except Exception:
                pass
        self._save_job = self.after(550, self._flush_autosave)

    def _flush_autosave(self):
        self._save_job = None
        self._autosave()

    def _rebuild_props(self):
        body = self.props_body
        for w in body.winfo_children():
            w.destroy()
        self._kw.clear()
        self._kw_prev.clear()
        self._prop_syncs.clear()
        self._other_syncs.clear()
        self._ease_var = None
        self._ease_combo = None
        self._kf_info = None
        self._sub_lbl = None
        ly = self._layer()
        if ly is None:
            tk.Label(body, text="No layer selected.\n\nSelect a layer in the Layers list or on the timeline, "
                                "or add a new layer from the bar above.", bg=PANEL, fg=MUTED,
                     font=("Segoe UI", 8), justify="left", wraplength=250).pack(anchor="w", padx=14, pady=16)
            self._safe_yview(0.0)
            return
        try:
            self._props_header(body, ly)
            t = ly.get("type", "rect")
            if t == "text":
                self._props_text(body, ly)
            elif t == "image":
                self._props_image(body, ly)
            else:
                self._props_shape(body, ly)
            self._props_look(body, ly)
            self._props_motion(body, ly)
            self._props_animate(body, ly)
            tk.Frame(body, bg=PANEL, height=18).pack(fill="x")
        except Exception as exc:
            tk.Label(body, text=f"Properties panel error:\n{exc}", bg=PANEL, fg="#ff8f85",
                     font=("Segoe UI", 8), justify="left", wraplength=250).pack(anchor="w", padx=12, pady=8)
        self._safe_yview(0.0)
        self._sync_kf_buttons()

    def _props_header(self, body, ly: dict):
        hd = tk.Frame(body, bg=PANEL)
        hd.pack(fill="x", padx=10, pady=(10, 0))
        ic = tk.Canvas(hd, width=30, height=30, bg=PANEL, highlightthickness=0, bd=0)
        ic.pack(side="left")
        round_rect(ic, 1, 1, 29, 29, 7, fill="#17191e", outline="#2b3038")
        draw_glyph(ic, LAYER_GLYPHS.get(ly.get("type"), "shape-rect"), 15, 15, 17,
                   TYPE_COLORS.get(ly.get("type"), "#c3c9d2"))
        col = tk.Frame(hd, bg=PANEL)
        col.pack(side="left", fill="x", expand=True, padx=(8, 0))
        name_var = tk.StringVar(value=str(ly.get("name", "Layer")))
        ne = tk.Entry(col, textvariable=name_var, bg=ENTRY_BG, fg=TEXT, insertbackground=TEXT,
                      relief="flat", font=("Segoe UI", 9, "bold"), highlightthickness=1,
                      highlightbackground="#2c3038", highlightcolor=ACCENT, bd=0)
        ne.pack(fill="x", ipady=3)
        sub = tk.Label(col, text=self._layer_sub(ly), bg=PANEL, fg="#6f7785", font=("Segoe UI", 7),
                       anchor="w")
        sub.pack(anchor="w", pady=(2, 0))
        self._sub_lbl = sub

        def commit(_e=None):
            nm = name_var.get().strip() or "Layer"
            if nm != ly.get("name"):
                self._snapshot()
                ly["name"] = nm[:40]
                self._autosave()
                self._update_undo_buttons()
                self._rebuild_layers()
                self._draw_timeline()
                self._note(f"Renamed layer to “{ly['name']}”", "dim")

        ne.bind("<Return>", commit)
        ne.bind("<FocusOut>", commit)
        ne.bind("<ButtonPress-1>", lambda _e: self._hide_page_tips())

    # ------------------------------------------------------------- text props
    def _props_text(self, body, ly: dict):
        sec = self._sec(body, "Text")
        wrap = tk.Frame(sec, bg=PANEL)
        wrap.pack(fill="x", padx=(12, 8), pady=(2, 0))
        txt = tk.Text(wrap, height=3, width=22, wrap="word", bg=ENTRY_BG, fg=TEXT, insertbackground=TEXT,
                      relief="flat", font=("Segoe UI", 9), padx=4, pady=3, highlightthickness=1,
                      highlightbackground="#2c3038", highlightcolor=ACCENT, bd=0)
        txt.pack(fill="x")
        txt.insert("1.0", str(ly.get("text", "")))

        def on_key(_e=None):
            ly["text"] = txt.get("1.0", "end-1c") or " "
            self._request_render(260)
            self._draw_timeline()
            self._schedule_autosave()

        txt.bind("<KeyRelease>", on_key)
        txt.bind("<FocusOut>", lambda _e: self._autosave())
        txt.bind("<ButtonPress-1>", lambda _e: self._hide_page_tips())

        row = tk.Frame(sec, bg=PANEL)
        row.pack(fill="x", padx=(12, 8), pady=(6, 0))
        tk.Label(row, text="Font", bg=PANEL, fg="#9aa2ad", font=("Segoe UI", 8)).pack(side="left")
        font_var = tk.StringVar(value=str(ly.get("font", M.DEFAULT_FONT)))
        vals = list(M.FONT_CHOICES)
        if font_var.get() not in vals:
            vals.insert(0, font_var.get())
        cb = ttk.Combobox(row, values=vals, textvariable=font_var, state="readonly", width=17,
                          font=("Segoe UI", 8))
        cb.pack(side="right")

        def on_font(_e=None):
            if font_var.get() == ly.get("font"):
                return
            self._snapshot()
            ly["font"] = font_var.get()
            self._click_edit()

        cb.bind("<<ComboboxSelected>>", on_font)

        self._add_slider(sec, "Size", lambda: float(ly.get("font_size", 96) or 96),
                         lambda v: ly.__setitem__("font_size", round(max(6.0, float(v)), 1)),
                         12, 340, self._fmt_px)
        row = tk.Frame(sec, bg=PANEL)
        row.pack(fill="x", padx=(12, 8), pady=(6, 0))
        self._toggle_btn(row, "B  Bold", lambda: bool(ly.get("bold", False)),
                         lambda v: ly.__setitem__("bold", v), tip="Bold text").pack(side="left", padx=(0, 4))
        self._toggle_btn(row, "I  Italic", lambda: bool(ly.get("italic", False)),
                         lambda v: ly.__setitem__("italic", v), tip="Italic text").pack(side="left")
        self._add_slider(sec, "Line spacing", lambda: float(ly.get("line_spacing", 1.08) or 1.08),
                         lambda v: ly.__setitem__("line_spacing", round(float(v), 2)),
                         0.8, 2.4, lambda v: f"{v:.2f}")

    # ------------------------------------------------------------ image props
    def _props_image(self, body, ly: dict):
        sec = self._sec(body, "Image source")
        row = self._trow(sec)
        nm = Path(ly.get("path", "")).name if ly.get("path") else "(no image selected)"
        path_var = tk.StringVar(value=nm)
        pe = tk.Entry(row, textvariable=path_var, state="readonly", readonlybackground=ENTRY_BG, fg=TEXT,
                      relief="flat", font=("Segoe UI", 8), highlightthickness=1,
                      highlightbackground="#2c3038", bd=0)
        pe.pack(side="left", fill="x", expand=True, ipady=3)

        def pick():
            p = filedialog.askopenfilename(
                parent=self.root, title="Choose image",
                filetypes=[("Images", "*.png *.jpg *.jpeg *.bmp *.webp *.gif *.tif *.tiff"),
                           ("All files", "*.*")])
            if not p or not Path(p).is_file():
                return
            self._snapshot()
            ly["path"] = str(Path(p))
            ly["height"] = 0.0
            dw, _dh = R.image_dimensions(p)
            if dw > 0:
                ly["width"] = round(min(float(dw), float(self.comp.get("width", 1280)) * 0.55), 1)
            if (ly.get("name") or "").startswith(("Image", "Layer")) or not ly.get("_named"):
                ly["name"] = Path(p).stem[:24] or ly.get("name", "Image")
            self._autosave()
            self._update_undo_buttons()
            self._rebuild_layers()
            self._rebuild_props()
            self._draw_timeline()
            self._request_render(5)
            self._note(f"Image layer — “{Path(p).name}”")

        b = tk.Button(row, text="Choose…", command=pick, bd=0, relief="flat", bg="#20232a", fg=TEXT,
                      activebackground=HOVER, activeforeground="#ffffff", font=("Segoe UI", 7, "bold"),
                      padx=6, pady=2, cursor="hand2", highlightthickness=0)
        b.pack(side="left", padx=(5, 0))
        W, H = float(self.comp.get("width", 1280)), float(self.comp.get("height", 720))
        cur_w = float(ly.get("width", 0) or 0)
        cur_h = float(ly.get("height", 0) or 0)
        self._add_slider(sec, "Width", lambda: float(ly.get("width", 0) or 0),
                         lambda v: ly.__setitem__("width", round(max(4.0, float(v)), 1)),
                         8, max(W * 1.4, cur_w * 1.3, 100), self._fmt_px)
        self._add_slider(sec, "Height", lambda: float(ly.get("height", 0) or 0),
                         lambda v: ly.__setitem__("height", 0.0 if v < 2 else round(float(v), 1)),
                         0, max(H * 1.4, cur_h * 1.3, 100),
                         lambda v: ("auto" if v < 2 else f"{v:.0f} px"))
        tk.Label(sec, text="Height “auto” keeps the image's original proportions.", bg=PANEL, fg="#6f7785",
                 font=("Segoe UI", 7), anchor="w").pack(fill="x", padx=12, pady=(3, 0))

    # ------------------------------------------------------------ shape props
    def _props_shape(self, body, ly: dict):
        t = ly.get("type", "rect")
        sec = self._sec(body, "Shape")
        W, H = float(self.comp.get("width", 1280)), float(self.comp.get("height", 720))
        cur_w, cur_h = float(ly.get("width", 100) or 100), float(ly.get("height", 100) or 100)
        if t == "line":
            self._layer_slider(sec, ly, "Length", "width", 10, max(W, cur_w * 1.3, 100), self._fmt_px)
            self._layer_slider(sec, ly, "Thickness", "height", 1, max(60.0, cur_h * 3), self._fmt_px)
        else:
            self._layer_slider(sec, ly, "Width", "width", 4, max(W * 1.2, cur_w * 1.4, 100), self._fmt_px)
            self._layer_slider(sec, ly, "Height", "height", 4, max(H * 1.2, cur_h * 1.4, 100), self._fmt_px)
        if t == "rect":
            rmax = max(30.0, min(float(ly.get("width", 100)), float(ly.get("height", 100))) / 2.0)
            self._layer_slider(sec, ly, "Corner radius", "radius", 0, rmax, self._fmt_px)
        elif t == "star":
            self._add_slider(sec, "Points", lambda: float(ly.get("points", 5) or 5),
                             lambda v: ly.__setitem__("points", int(round(v))), 3, 12,
                             lambda v: f"{int(round(v))}")
            self._add_slider(sec, "Inner radius", lambda: float(ly.get("inner", 0.42) or 0.42),
                             lambda v: ly.__setitem__("inner", round(float(v), 3)), 0.1, 0.9,
                             lambda v: f"{v * 100:.0f}%")

    # ------------------------------------------------------ appearance props
    def _props_look(self, body, ly: dict):
        sec = self._sec(body, "Appearance")
        fill_lbl = "Text colour" if ly.get("type") == "text" else "Fill"
        self._color_row(sec, fill_lbl, lambda: ly.get("fill", "#ffffff"),
                        lambda c: ly.__setitem__("fill", c))
        row = self._trow(sec)
        self._toggle_btn(row, "Gradient fill", lambda: bool(ly.get("gradient", False)),
                         lambda v: ly.__setitem__("gradient", v),
                         tip="Blend the fill from this colour to the second colour").pack(side="left")
        self._color_row(sec, "Gradient — second colour", lambda: ly.get("fill2", "#7c4dff"),
                        lambda c: ly.__setitem__("fill2", c))
        self._layer_slider(sec, ly, "Gradient angle", "gradient_angle", 0, 360,
                           lambda v: f"{v:.0f}°")
        self._color_row(sec, "Stroke colour", lambda: ly.get("stroke", "#000000"),
                        lambda c: ly.__setitem__("stroke", c))
        self._layer_slider(sec, ly, "Stroke width", "stroke_width", 0, 48, self._fmt_px)

        sec = self._sec(body, "Shadow")
        row = self._trow(sec)
        self._toggle_btn(row, "Enable drop shadow", lambda: bool(ly.get("shadow", False)),
                         lambda v: ly.__setitem__("shadow", v)).pack(side="left")
        self._color_row(sec, "Colour", lambda: ly.get("shadow_color", "#000000"),
                        lambda c: ly.__setitem__("shadow_color", c))
        self._layer_slider(sec, ly, "Blur", "shadow_blur", 0, 90, self._fmt_px)
        self._layer_slider(sec, ly, "Offset X", "shadow_dx", -120, 120, self._fmt_px)
        self._layer_slider(sec, ly, "Offset Y", "shadow_dy", -120, 120, self._fmt_px)
        self._layer_slider(sec, ly, "Opacity", "shadow_opacity", 0, 100, self._fmt_pct)

        sec = self._sec(body, "Glow")
        row = self._trow(sec)
        self._toggle_btn(row, "Enable neon glow", lambda: bool(ly.get("glow", False)),
                         lambda v: ly.__setitem__("glow", v)).pack(side="left")
        self._color_row(sec, "Colour", lambda: ly.get("glow_color", "#45b7f0"),
                        lambda c: ly.__setitem__("glow_color", c))
        self._layer_slider(sec, ly, "Blur", "glow_blur", 0, 90, self._fmt_px)
        self._layer_slider(sec, ly, "Opacity", "glow_opacity", 0, 100, self._fmt_pct)

    # ---------------------------------------------------- timing & transform
    def _props_motion(self, body, ly: dict):
        dur = self._dur()
        sec = self._sec(body, "Timing")

        def sub_update(_v=None):
            try:
                if self._sub_lbl is not None:
                    self._sub_lbl.configure(text=self._layer_sub(ly))
            except Exception:
                pass

        def set_start(v):
            end = float(ly.get("end", dur))
            ly["start"] = round(max(0.0, min(float(v), end - 0.15)), 3)
            sub_update()

        def set_end(v):
            st = float(ly.get("start", 0.0))
            ly["end"] = round(min(dur, max(float(v), st + 0.15)), 3)
            sub_update()

        self._add_slider(sec, "Start", lambda: float(ly.get("start", 0.0)), set_start, 0.0, dur,
                         lambda v: f"{v:.2f}s", extra=sub_update)
        self._add_slider(sec, "End", lambda: float(ly.get("end", dur)), set_end, 0.0, dur,
                         lambda v: f"{v:.2f}s", extra=sub_update)

        sec = self._sec(body, "Transform")
        for prop in M.ANIMATABLE:
            rng = M.ANIM_RANGES.get(prop, (-1000.0, 1000.0, 1.0, "%.1f"))
            lo, hi, _step, fmt = float(rng[0]), float(rng[1]), rng[2], rng[3]
            self._add_slider(
                sec, M.ANIM_LABELS.get(prop, prop),
                (lambda p=prop: M.prop_value(ly, p, self.time)),
                (lambda v, p=prop: M.set_prop(ly, p, v, self.time)),
                lo, hi, (lambda v, f=fmt: f % v), kf_prop=prop)
        tk.Label(sec, text="Drag a slider, then click the ◆ stopwatch to record a keyframe at the playhead. "
                           "Once a property has keyframes, dragging edits the keyframe at the playhead.",
                 bg=PANEL, fg="#6f7785", font=("Segoe UI", 7), justify="left", wraplength=250).pack(
            fill="x", padx=12, pady=(6, 0))

    # --------------------------------------------------- keyframes & presets
    def _props_animate(self, body, ly: dict):
        sec = self._sec(body, "Keyframes & Easing")
        self._kf_info = tk.Label(sec, text="", bg=PANEL, fg="#9aa2ad", font=("Segoe UI", 7),
                                 justify="left", wraplength=256, anchor="w")
        self._kf_info.pack(fill="x", padx=12, pady=(0, 4))
        row = tk.Frame(sec, bg=PANEL)
        row.pack(fill="x", padx=(12, 8), pady=(2, 0))
        tk.Label(row, text="Easing", bg=PANEL, fg="#9aa2ad", font=("Segoe UI", 8)).pack(side="left")
        self._ease_var = tk.StringVar(value=M.EASE_LABELS.get(self._ease_default, "Smooth"))
        labs = [M.EASE_LABELS[k] for k in M.EASES]
        cb = ttk.Combobox(row, values=labs, textvariable=self._ease_var, state="readonly", width=14,
                          font=("Segoe UI", 8))
        cb.pack(side="right")
        cb.bind("<<ComboboxSelected>>", self._apply_ease)
        self._ease_combo = cb
        tk.Label(sec, text="ANIMATION PRESETS", bg=PANEL, fg="#6f7785",
                 font=("Segoe UI", 7, "bold")).pack(anchor="w", padx=12, pady=(9, 3))
        grid = tk.Frame(sec, bg=PANEL)
        grid.pack(fill="x", padx=(12, 8))
        for c in range(3):
            grid.grid_columnconfigure(c, weight=1, uniform="preset")
        items = list(M.ANIM_PRESETS) + [("clear", "Clear ◆")]
        for i, (key, label) in enumerate(items):
            b = tk.Button(grid, text=label, command=lambda k=key: self._apply_preset(k), bd=0, relief="flat",
                          bg="#20232a", fg="#c9d0da", activebackground="#16405e",
                          activeforeground="#ffffff", font=("Segoe UI", 7), padx=3, pady=4,
                          cursor="hand2", highlightthickness=0)
            b.grid(row=i // 3, column=i % 3, sticky="ew", padx=2, pady=2)

    @staticmethod
    def _fmt_px(v) -> str:
        return f"{float(v):.0f} px"

    @staticmethod
    def _fmt_pct(v) -> str:
        return f"{float(v):.0f}%"

    # ================================================================ timeline
    TL_NAME_W = 168
    TL_PAD_L = 10
    TL_PAD_R = 14
    TL_RULER_H = 22

    def _tl_geom(self):
        w = max(360, int(self._tl_w))
        h = max(120, int(self._tl_h))
        dur = max(0.1, self._dur())
        x0 = self.TL_NAME_W + self.TL_PAD_L
        x1 = max(x0 + 80, w - self.TL_PAD_R)
        return {"w": w, "h": h, "dur": dur, "x0": x0, "x1": x1, "pps": (x1 - x0) / dur}

    @staticmethod
    def _xt(x: float, g: dict) -> float:
        return (float(x) - g["x0"]) / max(1e-6, g["pps"])

    def _on_tl_configure(self, e):
        self._tl_w, self._tl_h = max(1, int(e.width)), max(1, int(e.height))
        try:
            self._draw_timeline()
        except Exception:
            pass

    def _draw_timeline(self):
        c = self.tl
        try:
            c.delete("all")
        except Exception:
            return
        g = self._tl_geom()
        self._tl_geom_cache = g
        w, h, dur, x0, pps = g["w"], g["h"], g["dur"], g["x0"], g["pps"]
        NW, RH = self.TL_NAME_W, self.TL_RULER_H
        self._ph_line = None
        self._ph_handle = None
        self._tl_rows = []
        self._kf_hits = []
        c.configure(scrollregion=(0, 0, w, h))
        c.create_rectangle(0, 0, w, h, fill=TL_BG, outline="")
        c.create_rectangle(0, 0, NW, h, fill=TL_HEAD, outline="")
        c.create_rectangle(0, 0, w, RH, fill="#1b1d22", outline="")
        # ruler ticks
        step = _nice_step(pps, 62.0)
        n = int(dur / step + 1e-6) + 1
        for i in range(n + 1):
            t = i * step
            if t > dur + 1e-6:
                break
            x = x0 + t * pps
            c.create_line(x, RH - 7, x, RH, fill="#4a515c")
            lab = (f"{t:.1f}s" if step < 1 else f"{t:.0f}s")
            c.create_text(x + 3, RH / 2 - 1, text=lab, anchor="w", fill="#8f97a3",
                          font=("Segoe UI", 7))
            for k in (1, 2, 3):
                tm = t + step * k / 4.0
                if tm < dur - 1e-6:
                    xm = x0 + tm * pps
                    c.create_line(xm, RH - 3, xm, RH, fill="#343a44")
        c.create_line(0, RH, w, RH, fill="#2c3038")
        c.create_line(NW, 0, NW, h, fill="#2c3038")
        c.create_text(10, RH / 2, text="LAYERS", anchor="w", fill="#7d8590",
                      font=("Segoe UI", 7, "bold"))
        layers = self.comp.get("layers", [])
        c.create_text(NW - 8, RH / 2, text=str(len(layers)), anchor="e", fill="#5d6575",
                      font=("Segoe UI", 7))

        order = list(reversed(layers))
        n_l = len(order)
        avail = h - RH - 10
        rh = min(26, max(15, int(avail / max(1, n_l)))) if n_l else 26
        gap = 2 if rh >= 20 else 1
        y = RH + 4
        eye_x, lock_x = NW - 44, NW - 22
        for idx, ly in enumerate(order):
            rows_left = n_l - idx
            if y + rh > h - 2:
                # try a tighter row height so every layer stays visible
                rh2 = max(11, int((h - 2 - y - (rows_left - 1) * 1) / rows_left))
                if rh2 < 11:
                    break
                rh = min(rh, rh2)
            sel = ly.get("id") == self.selected_id
            vis = bool(ly.get("visible", True))
            locked = bool(ly.get("locked", False))
            row_y = y
            cy = row_y + rh / 2.0
            # row background in the bar area
            c.create_rectangle(NW + 1, row_y - gap / 2.0, w, row_y + rh - gap / 2.0,
                               fill=("#16292b" if sel else ("#1a1c21" if idx % 2 else "#17191d")),
                               outline="")
            if sel:
                c.create_rectangle(0, row_y - gap / 2.0, 3, row_y + rh - gap / 2.0, fill=ACCENT,
                                   outline="")
            # name column: glyph + name + eye + lock
            draw_glyph(c, LAYER_GLYPHS.get(ly.get("type"), "shape-rect"), 14, cy, 13,
                       TYPE_COLORS.get(ly.get("type"), "#c3c9d2"), tag="tl_row")
            nm = str(ly.get("name", "Layer"))
            if len(nm) > 15:
                nm = nm[:14] + "…"
            c.create_text(27, cy, text=nm, anchor="w", fill=(TEXT if vis else "#6b7280"),
                          font=("Segoe UI", 8, "bold" if sel else "normal"))
            draw_glyph(c, "eye" if vis else "eye-off", eye_x, cy, 14,
                       ("#d5dbe4" if vis else "#565e6b"))
            draw_glyph(c, "lock" if locked else "unlock", lock_x, cy, 12,
                       ("#ffd166" if locked else "#454c58"))
            c.create_line(0, row_y + rh - gap / 2.0, w, row_y + rh - gap / 2.0, fill="#202329")

            # layer bar
            ls = float(ly.get("start", 0.0))
            le = float(ly.get("end", dur))
            bx0 = g["x0"] + _clamp(ls, 0.0, dur) * pps
            bx1 = g["x0"] + _clamp(le, 0.0, dur) * pps
            if bx1 - bx0 < 4:
                bx1 = bx0 + 4
            bar_y0 = row_y + 2
            bar_y1 = row_y + rh - 2 - gap / 2.0
            if bar_y1 - bar_y0 < 6:
                bar_y1 = bar_y0 + 6
            bh = bar_y1 - bar_y0
            col = TYPE_COLORS.get(ly.get("type"), "#4f83cc")
            if not vis:
                fill = _mix(col, TL_BG, 0.62)
            elif sel:
                fill = col
            else:
                fill = _mix(col, TL_BG, 0.22)
            round_rect(c, bx0, bar_y0, bx1, bar_y1, min(5.0, bh / 2.0), fill=fill,
                       outline=("#ffffff" if sel else "#0d0f12"), width=(1.4 if sel else 1))
            # bar label
            label = nm
            try:
                tw = len(label) * 5.6 + 12
                if bx1 - bx0 > tw + 20:
                    c.create_text(bx0 + 6, cy, text=label, anchor="w",
                                  fill=("#ffffff" if sel else "#e9edf2" if vis else "#8a919c"),
                                  font=("Segoe UI", 7, "bold" if sel else "normal"))
                elif idx == 0:
                    c.create_text(bx1 + 6, cy, text=label, anchor="w",
                                  fill=("#c3c9d2" if vis else "#6b7280"), font=("Segoe UI", 7))
            except Exception:
                pass
            # keyframe diamonds
            aprops = M.animated_props(ly)
            if aprops and bh >= 8:
                inner_h = max(2.0, bh - 6.0)
                ds = max(2.6, min(4.0, bh * 0.12))
                for pi, p in enumerate(aprops):
                    kcol = KF_COLORS.get(p, "#ffffff")
                    ky = bar_y0 + 3 + (pi + 0.5) * inner_h / len(aprops)
                    for ki, kf in enumerate(M.kf_list(ly, p)):
                        try:
                            kt = float(kf[0])
                        except Exception:
                            continue
                        kx = x0 + _clamp(kt, 0.0, dur) * pps
                        if kx < x0 - 3 or kx > g["x1"] + 3:
                            continue
                        c.create_polygon(kx, ky - ds, kx + ds, ky, kx, ky + ds, kx - ds, ky,
                                         fill=kcol, outline=("#0b0c0f" if not sel else "#ffffff"),
                                         width=(1.2 if sel else 1))
                        self._kf_hits.append((kx, ky, ly, p, ki, kt))
            self._tl_rows.append({"layer": ly, "y0": row_y, "y1": row_y + rh, "cy": cy,
                                  "bar": (bx0, bar_y0, bx1, bar_y1), "eye": (eye_x, cy),
                                  "lock": (lock_x, cy)})
            y += rh

        # playhead
        px = x0 + _clamp(self.time, 0.0, dur) * pps
        self._ph_line = c.create_line(px, RH - 2, px, h, fill="#ff5a5f", width=2, tags=("ph",))
        self._ph_handle = c.create_polygon(px - 5, RH - 10, px + 5, RH - 10, px + 5, RH - 5, px, RH + 1,
                                           px - 5, RH - 5, fill="#ff5a5f", outline="", tags=("ph",))

    def _move_playhead(self):
        g = getattr(self, "_tl_geom_cache", None)
        if g is None or self._ph_line is None or self._ph_handle is None:
            self._draw_timeline()
            return
        px = g["x0"] + _clamp(self.time, 0.0, g["dur"]) * g["pps"]
        try:
            self.tl.coords(self._ph_line, px, self.TL_RULER_H - 2, px, g["h"])
            self.tl.coords(self._ph_handle, px - 5, self.TL_RULER_H - 10, px + 5, self.TL_RULER_H - 10,
                           px + 5, self.TL_RULER_H - 5, px, self.TL_RULER_H + 1, px - 5, self.TL_RULER_H - 5)
            self.tl.tag_raise("ph")
        except Exception:
            self._draw_timeline()

    # ---- hit testing
    def _tl_hit(self, x: float, y: float):
        g = self._tl_geom()
        RH, NW = self.TL_RULER_H, self.TL_NAME_W
        if y < RH:
            return {"kind": "ruler"}
        row = None
        for r in getattr(self, "_tl_rows", []):
            if r["y0"] - 1 <= y <= r["y1"]:
                row = r
                break
        if row is None:
            return {"kind": "empty"}
        ly = row["layer"]
        if x < NW:
            ex, ey = row["eye"]
            if abs(x - ex) <= 11 and abs(y - ey) <= 11:
                return {"kind": "vis", "layer": ly}
            lx, lyy = row["lock"]
            if abs(x - lx) <= 10 and abs(y - lyy) <= 11:
                return {"kind": "lock", "layer": ly}
            return {"kind": "name", "layer": ly}
        # keyframe diamonds first
        best = None
        for (kx, ky, kl, kp, ki, kt) in getattr(self, "_kf_hits", []):
            if kl is ly and abs(x - kx) <= 6 and abs(y - ky) <= 6:
                best = (kx, ky, kl, kp, ki, kt)
                break
        if best is not None:
            return {"kind": "kf", "layer": ly, "prop": best[3], "idx": best[4], "t": best[5]}
        bx0, by0, bx1, by1 = row["bar"]
        if bx0 - 5 <= x <= bx1 + 5 and by0 - 3 <= y <= by1 + 3:
            if bx1 - bx0 < 24:
                mode = "resize_r" if x > (bx0 + bx1) / 2.0 else "resize_l"
            elif x <= bx0 + 6:
                mode = "resize_l"
            elif x >= bx1 - 6:
                mode = "resize_r"
            else:
                mode = "move"
            return {"kind": mode, "layer": ly}
        return {"kind": "empty"}

    # ---- mouse handlers
    def _tl_press(self, e):
        self._hide_page_tips()
        g = self._tl_geom()
        hit = self._tl_hit(e.x, e.y)
        kind = hit["kind"]
        if kind in ("ruler", "empty"):
            if self.playing:
                self.pause()
            self._drag = {"mode": "scrub"}
            self._set_time(self._xt(e.x, g), seek=True)
            return
        ly = hit.get("layer")
        if kind == "vis":
            self._drag = None
            self._toggle_vis(ly)
        elif kind == "lock":
            self._drag = None
            self._toggle_lock(ly)
        elif kind == "name":
            self._drag = None
            self._select(ly.get("id"))
        elif kind == "kf":
            self.pause()
            self._select(ly.get("id"))
            self._set_time(float(hit["t"]), seek=False)
            self._drag = {"mode": "kf", "layer": ly, "prop": hit["prop"], "idx": hit["idx"],
                          "press_x": e.x, "moved": False, "pushed": False}
            self._request_render(5)
        elif kind in ("move", "resize_l", "resize_r"):
            self.pause()
            self._select(ly.get("id"))
            if ly.get("locked"):
                self._drag = None
                self._note("Layer is locked — unlock it in the Layers list to retime it", "dim")
                return
            self._drag = {"mode": kind, "layer": ly, "press_x": e.x,
                          "press_t": self._xt(e.x, g), "start0": float(ly.get("start", 0.0)),
                          "end0": float(ly.get("end", g["dur"])), "moved": False, "pushed": False,
                          "grab_dt": self._xt(e.x, g) - float(ly.get("start", 0.0))}

    def _tl_drag(self, e):
        d = self._drag
        if not d:
            return
        g = self._tl_geom()
        mode = d["mode"]
        if mode == "scrub":
            self._set_time(self._xt(e.x, g), seek=True)
            return
        if not d["moved"] and abs(e.x - d["press_x"]) < 3:
            return
        if not d["pushed"]:
            self._snapshot()
            d["pushed"] = True
        d["moved"] = True
        ly = d["layer"]
        dur = g["dur"]
        xt = self._xt(e.x, g)
        if mode == "kf":
            if ly.get("locked"):
                return
            t_new = round(_clamp(xt, 0.0, dur), 3)
            d["idx"] = M.kf_move(ly, d["prop"], d["idx"], t_new, 0.0, dur)
            self._set_time(t_new, seek=False)
            self._sync_prop_rows()
            self._request_render(45)
            return
        if mode == "move":
            L = d["end0"] - d["start0"]
            ns = _clamp(xt - d["grab_dt"], 0.0, max(0.0, dur - L))
            ly["start"] = round(ns, 3)
            ly["end"] = round(min(dur, ns + L), 3)
        elif mode == "resize_l":
            ns = _clamp(xt, 0.0, d["end0"] - 0.15)
            ly["start"] = round(ns, 3)
            ly["end"] = round(d["end0"], 3)
        else:
            ne = _clamp(xt, d["start0"] + 0.15, dur)
            ly["start"] = round(d["start0"], 3)
            ly["end"] = round(ne, 3)
        self._draw_timeline()
        self._sync_prop_rows()
        self._request_render(50)

    def _tl_release(self, _e=None):
        d = self._drag
        self._drag = None
        if not d:
            return
        mode = d["mode"]
        if mode == "scrub":
            self._sync_kf_buttons()
            self._request_render(0)
            return
        if d.get("pushed"):
            self._release_edit()
            ly = d["layer"]
            if mode == "kf":
                self._note(f"Keyframe moved to {self.time:.2f}s", "dim")
            elif mode == "move":
                self._note(f"Layer moved — {ly.get('start', 0.0):.2f}s to {ly.get('end', 0.0):.2f}s", "dim")
            else:
                self._note(f"Layer timing — {ly.get('start', 0.0):.2f}s to {ly.get('end', 0.0):.2f}s",
                           "dim")

    def _tl_double(self, e):
        hit = self._tl_hit(e.x, e.y)
        if hit["kind"] == "kf":
            ly = hit["layer"]
            self._snapshot()
            M.kf_delete(ly, hit["prop"], hit["idx"])
            self._drag = None
            self._autosave()
            self._update_undo_buttons()
            self._sync_prop_rows()
            self._sync_kf_buttons()
            self._draw_timeline()
            self._request_render(6)
            self._note(f"Keyframe deleted — {M.ANIM_LABELS.get(hit['prop'], hit['prop'])}", "dim")
            return "break"
        return None

    def _tl_right(self, e):
        hit = self._tl_hit(e.x, e.y)
        kind = hit["kind"]
        menu = tk.Menu(self, tearoff=0)
        if kind == "kf":
            ly = hit["layer"]
            prop, idx = hit["prop"], hit["idx"]
            menu.add_command(label=f"Delete {M.ANIM_LABELS.get(prop, prop)} keyframe",
                             command=lambda: self._delete_kf(ly, prop, idx))
            for k in ("ease", "linear", "ease_out", "ease_in", "hold"):
                menu.add_command(label=f"Easing: {M.EASE_LABELS.get(k, k)}",
                                 command=lambda kk=k: self._ease_kf(ly, prop, idx, kk))
            menu.add_separator()
            menu.add_command(label="Clear layer animation", command=lambda: self._clear_anim(ly))
        elif kind in ("name", "move", "resize_l", "resize_r", "empty") and hit.get("layer"):
            ly = hit["layer"]
            self._select(ly.get("id"))
            menu.add_command(label="Duplicate layer", command=self._layer_dup)
            menu.add_command(label="Bring forward", command=self._layer_up)
            menu.add_command(label="Send backward", command=self._layer_down)
            menu.add_separator()
            menu.add_command(label=("Hide layer" if ly.get("visible", True) else "Show layer"),
                             command=lambda: self._toggle_vis(ly))
            menu.add_command(label=("Unlock layer" if ly.get("locked") else "Lock layer"),
                             command=lambda: self._toggle_lock(ly))
            menu.add_separator()
            menu.add_command(label="Delete layer", command=self._layer_del)
        else:
            return
        try:
            menu.tk_popup(e.x_root, e.y_root)
        finally:
            try:
                menu.grab_release()
            except Exception:
                pass

    def _delete_kf(self, ly: dict, prop: str, idx: int):
        if not (0 <= idx < len(M.kf_list(ly, prop))):
            return
        self._snapshot()
        M.kf_delete(ly, prop, idx)
        self._autosave()
        self._update_undo_buttons()
        self._sync_prop_rows()
        self._sync_kf_buttons()
        self._draw_timeline()
        self._request_render(6)
        self._note(f"Keyframe deleted — {M.ANIM_LABELS.get(prop, prop)}", "dim")

    def _ease_kf(self, ly: dict, prop: str, idx: int, ease: str):
        kfs = M.kf_list(ly, prop)
        if not (0 <= idx < len(kfs)):
            return
        kfs[idx][2] = ease
        self._autosave()
        self._sync_kf_buttons()
        self._draw_timeline()
        self._note(f"Easing — {M.EASE_LABELS.get(ease, ease)} on {M.ANIM_LABELS.get(prop, prop)} keyframe",
                   "dim")

    def _clear_anim(self, ly: dict):
        if not M.animated_props(ly):
            return
        self._snapshot()
        M.clear_animation(ly)
        self._autosave()
        self._update_undo_buttons()
        self._sync_prop_rows()
        self._sync_kf_buttons()
        self._draw_timeline()
        self._request_render(6)
        self._note("Layer animation cleared", "dim")

    # ============================================================== render / send
    def _comp_sig(self, scale: float = 1.0) -> str:
        data = {k: v for k, v in self.comp.items() if not str(k).startswith("_")}
        try:
            blob = json.dumps(data, sort_keys=True, default=str) + f"|{scale}"
        except Exception:
            blob = repr(data) + f"|{scale}"
        return hashlib.md5(blob.encode("utf-8")).hexdigest()

    def _export_dims(self, scale: float) -> tuple[int, int]:
        w = _even(float(self.comp.get("width", 1280)) * float(scale))
        h = _even(float(self.comp.get("height", 720)) * float(scale))
        return max(64, w), max(36, h)

    def _popup_render_menu(self):
        menu = tk.Menu(self, tearoff=0)
        w0, h0 = self._export_dims(1.0)
        w7, h7 = self._export_dims(0.75)
        w5, h5 = self._export_dims(0.5)
        menu.add_command(label=f"Render MP4 — full size  {w0} × {h0}",
                         command=lambda: self.render_mp4(1.0))
        menu.add_command(label=f"Render MP4 — 75%  {w7} × {h7}",
                         command=lambda: self.render_mp4(0.75))
        menu.add_command(label=f"Render MP4 — 50% fast  {w5} × {h5}",
                         command=lambda: self.render_mp4(0.5))
        menu.add_separator()
        menu.add_command(label="Send to Timeline (renders full size if needed)",
                         command=self.send_to_timeline)
        self._post_menu(menu)

    def render_mp4(self, scale: float = 1.0, then=None):
        if self._exporting:
            self._note("A render is already running — see the progress window", "dim")
            return
        try:
            scale = float(scale)
        except Exception:
            scale = 1.0
        if scale <= 0:
            scale = 1.0
        self.pause()
        comp = copy.deepcopy({k: v for k, v in self.comp.items() if not str(k).startswith("_")})
        w, h = self._export_dims(scale)
        fps = int(self.comp.get("fps", 30) or 30)
        dur = self._dur()
        out = EXPORTS_DIR / (f"{_safe_name(self.comp.get('name', 'motion'))[:36]}_"
                             f"{time.strftime('%Y%m%d_%H%M%S')}.mp4")
        try:
            EXPORTS_DIR.mkdir(parents=True, exist_ok=True)
        except Exception:
            pass
        sig = self._comp_sig(scale)

        # ---- progress dialog (non-blocking; rendering happens in a worker thread)
        try:
            dlg = tk.Toplevel(self.root)
        except Exception:
            return
        self._export_dlg = dlg
        dlg.title("Rendering Motion Graphics")
        dlg.configure(bg="#15171b")
        dlg.transient(self.root)
        dlg.resizable(False, False)
        try:
            self.root.update_idletasks()
            rx, ry = self.root.winfo_rootx(), self.root.winfo_rooty()
            rw, rh = self.root.winfo_width(), self.root.winfo_height()
            dw, dh = 400, 142
            dlg.geometry(f"{dw}x{dh}+{rx + max(0, (rw - dw) // 2)}+{ry + max(0, (rh - dh) // 2)}")
        except Exception:
            pass
        tk.Label(dlg, text="Rendering motion graphics", bg="#15171b", fg=TEXT,
                 font=("Segoe UI", 10, "bold")).pack(anchor="w", padx=16, pady=(14, 1))
        tk.Label(dlg, text=f"{out.name}  ·  {w} × {h} @ {fps} fps  ·  {dur:.1f}s", bg="#15171b",
                 fg=MUTED, font=("Segoe UI", 8)).pack(anchor="w", padx=16)
        pbar = tk.Canvas(dlg, width=368, height=8, bg="#262a31", highlightthickness=0, bd=0)
        pbar.pack(padx=16, pady=(12, 6))
        fill_id = pbar.create_rectangle(0, 0, 0, 8, fill=ACCENT, outline="")
        stat = tk.Label(dlg, text="Preparing layers…", bg="#15171b", fg="#9aa2ad", font=("Segoe UI", 8))
        stat.pack(anchor="w", padx=16)
        ev = threading.Event()
        self._export_cancel = ev
        self._exporting = True
        ui = {"dlg": dlg, "bar": pbar, "fill": fill_id, "stat": stat, "done": False, "last": 0.0,
              "frac": 0.0, "i": 0, "n": 0, "finished": False, "ok": False, "res": None}
        self._export_ui = ui

        def cancel():
            ev.set()
            try:
                stat.configure(text="Cancelling — finishing the current frame…", fg="#ff8f85")
                btn.configure(state="disabled")
            except Exception:
                pass

        btn = tk.Button(dlg, text="Cancel", command=cancel, bd=0, relief="flat", bg="#2a2d33",
                        fg=TEXT, activebackground="#353941", activeforeground="#ffffff",
                        font=("Segoe UI", 8, "bold"), padx=12, pady=4, cursor="hand2",
                        highlightthickness=0)
        btn.pack(side="right", padx=16, pady=(4, 12))
        dlg.protocol("WM_DELETE_WINDOW", cancel)

        def progress(frac, i, n):
            # Called on the render thread: only write plain values; the main
            # thread reads them in _export_poll().
            ui["frac"], ui["i"], ui["n"] = frac, i, n

        def work():
            ok, res = False, None
            try:
                res = R.export_video(comp, out, width=w, height=h, fps=fps, progress=progress,
                                     cancel_event=ev)
                ok = True
            except BaseException as exc:  # noqa: BLE001
                res = exc
            ui["ok"], ui["res"], ui["finished"] = ok, res, True

        self._export_thread = threading.Thread(target=work, daemon=True, name="mg-export")
        self._export_thread.start()
        self._export_job = None
        self._export_args = (out, sig, w, h, fps, dur, then, ui, ev)
        self._export_poll_job = self.after(40, self._export_poll, ui)
        self._note(f"Rendering {w} × {h} @ {fps} fps — {out.name}", "dim")

    def _export_poll(self, ui):
        self._export_poll_job = None
        if getattr(self, "_export_ui", None) is not ui or ui.get("done"):
            return
        if ui.get("finished"):
            args = self._export_args or ()
            self._export_args = None
            if len(args) == 9:
                out, sig, w, h, fps, dur, then, _ui, ev = args
                self._export_finished(ui.get("ok", False), ui.get("res"), out, sig, w, h, fps, dur,
                                      then, ui, ev)
            return
        try:
            self._export_tick(ui["frac"], ui["i"], ui["n"])
        except Exception:
            pass
        try:
            self._export_poll_job = self.after(60, self._export_poll, ui)
        except Exception:
            self._export_poll_job = None

    def _export_tick(self, frac, i, n):
        ui = getattr(self, "_export_ui", None)
        if not ui or ui.get("done"):
            return
        try:
            ui["bar"].coords(ui["fill"], 0, 0, max(2, int(368 * _clamp(frac, 0.0, 1.0))), 8)
            if i:
                ui["stat"].configure(text=f"Rendering frame {i} of {n}  ·  {int(frac * 100)}%", fg="#9aa2ad")
        except Exception:
            pass

    def _export_finished(self, ok, res, out, sig, w, h, fps, dur, then, ui, ev):
        if getattr(self, "_export_ui", None) is ui:
            ui["done"] = True
        self._exporting = False
        self._export_cancel = None
        try:
            ui["dlg"].grab_release()
        except Exception:
            pass
        try:
            ui["dlg"].destroy()
        except Exception:
            pass
        if getattr(self, "_export_ui", None) is ui:
            self._export_ui = None
        if ok:
            self._render_sig = sig
            self._render_file = str(out)
            self._note(f"✓ Rendered {Path(out).name}")
            try:
                self.app.set_status(f"Motion Graphics — rendered “{Path(out).name}” ({w}×{h}, {dur:.1f}s)")
            except Exception:
                pass
            if then is not None:
                try:
                    then(out)
                except Exception as exc:  # noqa: BLE001
                    self._note(f"Could not send to timeline: {exc}", "err")
            else:
                try:
                    send = messagebox.askyesno(
                        "Render complete",
                        f"Saved:\n{out}\n\n{w} × {h} @ {fps} fps · {dur:.1f}s\n\n"
                        "Send it to the main timeline now?", parent=self.root)
                except Exception:
                    send = False
                if send:
                    self._import_rendered(out)
        else:
            cancelled = False
            try:
                cancelled = bool(ev.is_set()) or "cancel" in str(res).lower()
            except Exception:
                pass
            if cancelled:
                self._note("Render cancelled", "dim")
                try:
                    self.app.set_status("Motion Graphics — render cancelled")
                except Exception:
                    pass
            else:
                msg = str(res)[:400] or "Unknown error"
                self._note(f"Render failed: {msg[:56]}", "err")
                try:
                    self.app.set_status(f"Motion Graphics — render failed: {msg[:120]}")
                    messagebox.showerror("Render failed", msg, parent=self.root)
                except Exception:
                    pass

    def send_to_timeline(self):
        if self._exporting:
            self._note("A render is already running — the Send will continue when it finishes", "dim")
            return
        sig = self._comp_sig(1.0)
        if self._render_sig == sig and self._render_file and Path(self._render_file).is_file():
            self._import_rendered(self._render_file)
        else:
            self._note("Rendering for the timeline — the clip will be added automatically…", "dim")
            self.render_mp4(1.0, then=self._import_rendered)

    def _import_rendered(self, path):
        path = Path(path)
        if not path.is_file():
            self._note("The rendered file is missing on disk", "err")
            return
        try:
            self.app.import_paths([str(path)])
        except Exception as exc:  # noqa: BLE001
            self._note(f"Import failed: {exc}", "err")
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
            self._note("The render could not be found in the media bin", "err")
            return
        try:
            self.pause()
            self.app.set_page("edit")
            clip = self.app.add_media_to_timeline(media, at=self.app.playhead)
        except Exception as exc:  # noqa: BLE001
            self._note(f"Could not add it to the timeline: {exc}", "err")
            return
        if clip is not None:
            self._note(f"✓ Sent “{path.name}” to the timeline at {self.app.playhead:.2f}s")
            try:
                self.app.set_status(f"Motion Graphics — “{path.name}” added to the timeline at "
                                    f"{self.app.playhead:.2f}s")
            except Exception:
                pass


# =============================================================== module helpers
def _rgb(hexstr):
    h = str(hexstr or "#000000").lstrip("#")
    if len(h) == 3:
        h = "".join(ch * 2 for ch in h)
    try:
        return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    except Exception:
        return 0, 0, 0


def _mix(a, b, t):
    ra, rb = _rgb(a), _rgb(b)
    t = max(0.0, min(1.0, float(t)))
    return "#%02x%02x%02x" % tuple(int(round(ra[i] * (1 - t) + rb[i] * t)) for i in range(3))


def _nice_step(pps: float, min_px: float = 58.0) -> float:
    for st in (0.1, 0.2, 0.25, 0.5, 1.0, 2.0, 5.0, 10.0, 15.0, 30.0, 60.0, 120.0, 300.0):
        if st * pps >= min_px:
            return st
    return 600.0


__all__ = ["MotionGraphicsPage"]
