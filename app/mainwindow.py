"""Main application window: layout, menus, shortcuts, editing commands."""
from __future__ import annotations

import copy
import json
import os
import subprocess
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

from . import catalog, config, render, settings as settings_mod
from .config import (APP_NAME, APP_VERSION, ASSETS_DIR, CACHE_DIR, COLORS, EXPORTS_DIR, PREVIEW_CACHE,
                     PROJECTS_DIR, TEMPLATES_DIR)
from .project import (PROJECT_EXT, Project, default_text_style, new_effects, new_id, new_project,
                      new_transform)
from .motion import MOTION_PRESETS
from .ui.dialogs import ExportDialog, ask_save_changes
from .ui.inspector import InspectorPanel
from .ui.library import LibraryPanel
from .ui.preview import PreviewMonitor
from .ui.theme import setup_style, timecode
from .ui.timeline import TimelineView
from .ui.icons import IconButton, _hide_tip, _show_tip, draw_glyph
from .ui.ai_panel import AIPanel
from .ui.extras import MCPDialog, OnlineStoreDialog, SettingsDialog
from .ui.motion_graphics import MotionGraphicsPage

RECENT_FILE = CACHE_DIR / "recent.json"
IMPORT_EXTS = {".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v", ".ts", ".mpg", ".mpeg", ".3gp",
               ".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".wma",
               ".png", ".jpg", ".jpeg", ".bmp", ".webp", ".gif", ".tif", ".tiff"}
MEDIA_FILETYPES = [
    ("All supported media", " ".join("*" + e for e in sorted(IMPORT_EXTS))),
    ("Video files", "*.mp4 *.mov *.mkv *.avi *.webm *.m4v *.ts *.mpg *.mpeg"),
    ("Audio files", "*.mp3 *.wav *.m4a *.aac *.flac *.ogg"),
    ("Images", "*.png *.jpg *.jpeg *.bmp *.webp *.gif *.tif *.tiff"),
    ("All files", "*.*"),
]


def _safe_filename(name: str) -> str:
    out = "".join(ch if ch.isalnum() or ch in " -_()" else "_" for ch in str(name)).strip()
    return out or "Untitled"


class MainWindow(tk.Frame):
    def __init__(self, root: tk.Tk):
        super().__init__(root, bg=COLORS["bg"])
        self.root = root
        self.pack(fill="both", expand=True)
        setup_style(root)
        self._configure_window()

        # ---- core state (must exist before child panels are created)
        self.project = Project(new_project("Untitled"))
        self._seed_media(self.project)
        self.current_path: Path | None = None
        self.undo_stack: list[tuple[dict, str, str | None, str | None]] = []
        self.redo_stack: list[tuple[dict, str, str | None, str | None]] = []
        self.clipboard: dict | None = None
        self.selection: str | None = None
        self.active_track_id: str | None = self.project.tracks[0]["id"] if self.project.tracks else None
        self.playhead = 0.0
        self.zoom = 40.0
        self.snap = True
        self._recent = self._load_recent()
        self._export_dialog: ExportDialog | None = None
        self.page = "edit"          # "edit" (main editor) or "mg" (Motion Graphics Studio)
        # ---- persistent settings / external AI / MCP state
        self._settings = settings_mod.load()
        self._confirm_exit = bool(self._settings.get("general", {}).get("confirm_exit", True))
        self._ext_ai_var = tk.BooleanVar(
            value=bool(self._settings.get("ai", {}).get("external_enabled", False)))
        self._mcp_server = None
        self._mcp_endpoint = ""
        self._settings_dialog: SettingsDialog | None = None
        self._store_dialog: OnlineStoreDialog | None = None
        self._mcp_dialog: MCPDialog | None = None
        self._bg_busy = False
        # ---- Filmora-style menu helpers state
        self.selection_set: set[str] = set()
        self._attr_clipboard: dict | None = None
        self.loop_in: float | None = None
        self.loop_out: float | None = None
        self.guides_v: list[float] = []
        self.guides_h: list[float] = []
        self.show_safe = False
        self.snap_edges_only = False
        self._rec_proc = None
        self._rec_path: Path | None = None
        self._fullscreen = False

        # rows: 0 header · 1 page host · 2 status bar
        self.grid_rowconfigure(0, weight=0)
        self.grid_rowconfigure(1, weight=1)
        self.grid_rowconfigure(2, weight=0)
        self.grid_columnconfigure(0, weight=1)
        self._apply_window_icon()
        self._build_ui()
        self._bind_shortcuts()
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        self._update_title()
        self._update_undo_buttons()
        self.inspector.on_selection_changed()
        self.library.on_project_changed()
        self.root.after(80, self.timeline.zoom_fit)
        try:
            self.apply_settings(initial=True)
        except Exception:
            pass
        self.set_status("Ready — new project. Import media, or add a title, sticker or sound from the library.")

    # ------------------------------------------------------------- window
    def _configure_window(self):
        root = self.root
        try:
            sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        except Exception:
            sw, sh = 1366, 768
        w = min(1420, max(1120, sw - 56))
        h = min(840, max(650, sh - 96))
        x = max(0, (sw - w) // 2)
        y = max(0, (sh - h) // 2 - 12)
        root.geometry(f"{w}x{h}+{x}+{y}")
        root.minsize(1100, 660)

    def _apply_window_icon(self):
        """Use the user's logo as the window / taskbar icon."""
        self._logo_icon = None
        brand = ASSETS_DIR / "branding"
        for name in ("logo_96.png", "logo_256.png", "logo_40.png"):
            p = brand / name
            try:
                if p.is_file():
                    img = tk.PhotoImage(file=str(p))
                    self._logo_icon = img
                    self.root.iconphoto(True, img)
                    break
            except Exception:
                continue

    # --------------------------------------------------------------- menu
    def _header_menu(self, parent, name: str, builder) -> tk.Menubutton:
        """A header Menubutton whose dropdown is a real tk.Menu child of the button."""
        mb = tk.Menubutton(parent, text=name, bg=COLORS["header"], fg="#c3c9d2",
                           activebackground="#2a2e36", activeforeground="#ffffff",
                           bd=0, relief="flat", highlightthickness=0, padx=8, pady=9,
                           font=("Segoe UI", 9), cursor="hand2")
        menu = tk.Menu(mb, tearoff=0)
        builder(menu)
        mb.configure(menu=menu)
        return mb, menu

    def _build_menus_into(self, header):
        self.snap_menu_var = tk.BooleanVar(value=bool(self.snap))
        self._snap_edges_var = tk.BooleanVar(value=False)
        self._safe_var = tk.BooleanVar(value=False)
        self._ruler_var = tk.BooleanVar(value=True)
        self._quality_var = tk.StringVar(value="Full")
        self._menus = {}
        for name, builder in (("File", self._menu_file), ("Edit", self._menu_edit),
                              ("Tools", self._menu_tools), ("View", self._menu_view),
                              ("Extended", self._menu_extended), ("Help", self._menu_help)):
            mb, menu = self._header_menu(header, name, builder)
            mb.pack(side="left")
            self._menus[name] = menu
        self.edit_menu = self._menus["Edit"]
        self._update_recent_menu()

    def _menu_file(self, m: tk.Menu):
        new_menu = tk.Menu(m, tearoff=0)
        new_menu.add_command(label="Blank Project", accelerator="Ctrl+N", command=self.new_project)
        new_menu.add_separator()
        tpl_menu = tk.Menu(m, tearoff=0)
        try:
            from . import templates as templates_mod

            tpl_names = templates_mod.list_templates()
        except Exception:
            tpl_names = []
        for tname in tpl_names:
            tpl_menu.add_command(label=str(tname).replace("_", " ").title(),
                                 command=lambda tn=tname: self.new_from_template(tn))
        if not tpl_names:
            tpl_menu.add_command(label="(no templates)", state="disabled")
        new_menu.add_cascade(label="From Template…", menu=tpl_menu)
        m.add_cascade(label="New Project", menu=new_menu)
        m.add_command(label="Open Project…", accelerator="Ctrl+O", command=lambda: self.open_project())
        self.recent_menu = tk.Menu(m, tearoff=0)
        m.add_cascade(label="Open Recent", menu=self.recent_menu)
        m.add_separator()
        m.add_command(label="Import Media…", accelerator="Ctrl+I", command=self.import_media_dialog)
        m.add_command(label="Import Subprojects… (import folder)", command=self.import_folder_dialog)
        exp_menu = tk.Menu(m, tearoff=0)
        exp_menu.add_command(label="Export Movie…", accelerator="Ctrl+E", command=self.open_export)
        exp_menu.add_command(label="Export Audio (WAV)…", command=self.export_audio_wav)
        exp_menu.add_command(label="Motion Graphics — Render MP4…",
                             command=lambda: (self.set_page("mg"), self.mg_page.render_mp4(1.0)))
        exp_menu.add_command(label="Export Project Archive (.zip)…", command=self.archive_project)
        m.add_cascade(label="Export", menu=exp_menu)
        rec_menu = tk.Menu(m, tearoff=0)
        rec_menu.add_command(label="Start Screen Recording", command=self.start_screen_recording)
        rec_menu.add_command(label="Stop Screen Recording", command=self.stop_screen_recording)
        rec_menu.add_separator()
        rec_menu.add_command(label="Voiceover (AI Assistant)…", command=lambda: self.open_ai("voice"))
        m.add_cascade(label="Record Media", menu=rec_menu)
        m.add_separator()
        m.add_command(label="Save Project", accelerator="Ctrl+S", command=self.save_project)
        m.add_command(label="Save Project As…", accelerator="Ctrl+Shift+S",
                      command=lambda: self.save_project(save_as=True))
        m.add_command(label="Archive Project", accelerator="Ctrl+Shift+A", command=self.archive_project)
        m.add_command(label="Save Project As Template…", command=self.save_as_template)
        m.add_separator()
        m.add_command(label="Render Preview", command=self.render_preview_now)
        m.add_command(label="Delete Preview Render Files", command=self.delete_preview_cache)
        m.add_separator()
        m.add_command(label="Project Settings…", command=self.open_project_settings)
        bk_menu = tk.Menu(m, tearoff=0)
        bk_menu.add_command(label="Create Backup Now", command=self.create_backup)
        bk_menu.add_command(label="Open Backups Folder", command=self.open_backups_folder)
        m.add_cascade(label="Project Backups", menu=bk_menu)
        m.add_separator()
        m.add_command(label="Preferences", accelerator="Ctrl+Shift+,",
                      command=lambda: self.open_settings("general"))
        m.add_command(label="Keyboard Shortcuts", accelerator="Ctrl+Alt+K", command=self.show_shortcuts)
        m.add_separator()
        m.add_command(label="Return to Startup Window", command=self.return_to_startup)
        m.add_command(label="Exit", accelerator="Alt+F4", command=self.on_close)

    def _menu_edit(self, m: tk.Menu):
        m.add_command(label="Undo", accelerator="Ctrl+Z", command=self.undo)
        m.add_command(label="Redo", accelerator="Ctrl+Y", command=self.redo)
        m.add_separator()
        m.add_command(label="Cut", accelerator="Ctrl+X", command=self.cut_selected)
        m.add_command(label="Copy", accelerator="Ctrl+C", command=self.copy_selected)
        m.add_command(label="Paste at Playhead", accelerator="Ctrl+V", command=self.paste_at_playhead)
        m.add_command(label="Duplicate", accelerator="Ctrl+D", command=self.duplicate_selected)
        m.add_separator()
        m.add_command(label="Delete", accelerator="Del", command=lambda: self.delete_selected(ripple=False))
        m.add_command(label="Ripple Delete", accelerator="Shift+Del", command=lambda: self.delete_selected(ripple=True))
        m.add_command(label="Close Gap", accelerator="Alt+Del", command=self.close_gap_selected)
        m.add_separator()
        attr_menu = tk.Menu(m, tearoff=0)
        attr_menu.add_command(label="Copy Attributes", command=self.copy_attributes)
        attr_menu.add_command(label="Paste Attributes", command=self.paste_attributes)
        m.add_cascade(label="Attribute Editing", menu=attr_menu)
        m.add_separator()
        m.add_command(label="Select All", accelerator="Ctrl+A", command=self.select_all_clips)
        m.add_command(label="Deselect All", command=self.deselect_all)
        batch_menu = tk.Menu(m, tearoff=0)
        batch_menu.add_command(label="Delete All Selected", command=lambda: self.delete_selected(ripple=False))
        batch_menu.add_command(label="Ripple Delete All Selected",
                               command=lambda: self.delete_selected(ripple=True))
        batch_menu.add_command(label="Duplicate All Selected", command=self.duplicate_selected)
        m.add_cascade(label="Batch Operations", menu=batch_menu)
        m.add_separator()
        m.add_command(label="Split at Playhead", accelerator="Ctrl+B", command=self.split_selected)
        m.add_command(label="Add Marker at Playhead", accelerator="M", command=self.add_marker)
        m.add_command(label="Clear Markers", command=self.clear_markers)

    def _menu_tools(self, m: tk.Menu):
        video_menu = tk.Menu(m, tearoff=0)
        video_menu.add_command(label="AI Auto Enhance", command=lambda: self.open_ai("enhance"))
        video_menu.add_command(label="AI Smart Cut (scene detection)", command=lambda: self.open_ai("cut"))
        video_menu.add_command(label="AI Background Remove", command=lambda: self.open_ai("bg"))
        video_menu.add_command(label="AI Style Match", command=lambda: self.open_ai("style"))
        m.add_cascade(label="Video", menu=video_menu)
        audio_menu = tk.Menu(m, tearoff=0)
        audio_menu.add_command(label="AI Beat Sync", command=lambda: self.open_ai("beat"))
        audio_menu.add_command(label="AI Silence Cut", command=lambda: self.open_ai("silence"))
        audio_menu.add_command(label="AI Voiceover", command=lambda: self.open_ai("voice"))
        audio_menu.add_command(label="AI Music…", command=lambda: self.focus_library_ai("Audio", "music"))
        audio_menu.add_command(label="AI Sound FX…", command=lambda: self.focus_library_ai("Audio", "sfx"))
        m.add_cascade(label="Audio", menu=audio_menu)
        color_menu = tk.Menu(m, tearoff=0)
        color_menu.add_command(label="AI Auto Enhance", command=lambda: self.open_ai("enhance"))
        color_menu.add_command(label="AI Style Match", command=lambda: self.open_ai("style"))
        color_menu.add_command(label="AI Effect / Look…",
                               command=lambda: self.focus_library_ai("Effects", "effect"))
        m.add_cascade(label="Color", menu=color_menu)
        speed_menu = tk.Menu(m, tearoff=0)
        for sp in ("0.5×", "0.75×", "1×", "1.25×", "1.5×", "2×", "3×"):
            speed_menu.add_command(label=f"Speed {sp}", command=lambda v=sp: self.set_clip_speed(v))
        m.add_cascade(label="Speed", menu=speed_menu)
        m.add_command(label="Advanced Text Editing", command=self.advanced_text_editing)
        m.add_separator()
        m.add_command(label="Split", accelerator="Ctrl+B", command=self.split_selected)
        trim_menu = tk.Menu(m, tearoff=0)
        trim_menu.add_command(label="Trim Start to Playhead", command=lambda: self.trim_to_playhead("start"))
        trim_menu.add_command(label="Trim End to Playhead", command=lambda: self.trim_to_playhead("end"))
        m.add_cascade(label="Trim", menu=trim_menu)
        m.add_separator()
        m.add_command(label="Auto Synchronization", command=self.auto_synchronize)
        m.add_command(label="Create Proxy File", command=self.create_proxy)
        m.add_command(label="Scene Detection", accelerator="Alt+Shift+D", command=lambda: self.open_ai("cut"))
        m.add_command(label="Auto Beat Sync", command=lambda: self.open_ai("beat"))
        m.add_command(label="Auto Reframe (9:16)", command=self.auto_reframe)
        m.add_command(label="AI Vocal Remover", command=self.vocal_remove_selected)
        m.add_command(label="Text-Based Editing (captions)", command=lambda: self.open_ai("captions"))
        m.add_command(label="Silence Detection", accelerator="Ctrl+Alt+M", command=lambda: self.open_ai("silence"))
        m.add_command(label="Beat Detection", command=lambda: self.open_ai("beat"))
        beat_menu = tk.Menu(m, tearoff=0)
        beat_menu.add_command(label="Detect Beats Now", command=lambda: self.open_ai("beat"))
        beat_menu.add_command(label="Beat Sync Settings…", command=lambda: self.open_settings("ai"))
        m.add_cascade(label="Beat Options", menu=beat_menu)
        m.add_command(label="Speech-to-Text", command=lambda: self.open_ai("captions"))
        m.add_command(label="Create Multi-Camera Clip", command=self.create_multicam)
        m.add_separator()
        m.add_command(label="AI Assistant…", command=self.toggle_ai)
        m.add_command(label="Motion Graphics Studio…", command=lambda: self.set_page("mg"))
        m.add_command(label="Add Default Title at Playhead", command=self._add_default_title)
        m.add_command(label="Online Store — Free Stock Media…", command=lambda: self.open_online_store())
        m.add_command(label="Software Settings…", accelerator="Ctrl+,",
                      command=lambda: self.open_settings("general"))

    def _menu_view(self, m: tk.Menu):
        layout_menu = tk.Menu(m, tearoff=0)
        layout_menu.add_command(label="Edit Workspace", command=lambda: self.set_page("edit"))
        layout_menu.add_command(label="Motion Graphics Studio", command=lambda: self.set_page("mg"))
        m.add_cascade(label="Layout Mode", menu=layout_menu)
        m.add_separator()
        m.add_command(label="Play / Pause", accelerator="Space", command=lambda: self.preview.toggle_play())
        m.add_command(label="Stop", accelerator="Ctrl+/", command=self.stop_at_start)
        m.add_command(label="Loop Playback Range", command=self.toggle_loop_range)
        m.add_command(label="Full Screen / Restore", accelerator="Alt+Enter", command=self.toggle_fullscreen)
        m.add_separator()
        q_menu = tk.Menu(m, tearoff=0)
        for q in ("Full", "Half", "Quarter"):
            q_menu.add_radiobutton(label=q, variable=self._quality_var, value=q,
                                   command=lambda qq=q: self.set_playback_quality(qq))
        m.add_cascade(label="Playback Quality", menu=q_menu)
        zoom_menu = tk.Menu(m, tearoff=0)
        zoom_menu.add_command(label="Zoom In", accelerator="Ctrl+=", command=lambda: self.timeline.zoom_by(1.25))
        zoom_menu.add_command(label="Zoom Out", accelerator="Ctrl+-", command=lambda: self.timeline.zoom_by(1 / 1.25))
        zoom_menu.add_command(label="Zoom to Fit", accelerator="Ctrl+0", command=lambda: self.timeline.zoom_fit())
        m.add_cascade(label="Zoom Level", menu=zoom_menu)
        m.add_separator()
        m.add_checkbutton(label="Snap to Visible Edges", variable=self._snap_edges_var,
                          command=lambda: self.set_snap_edges(bool(self._snap_edges_var.get())))
        m.add_checkbutton(label="Show Safe Zones", variable=self._safe_var,
                          command=self.toggle_safe_zones)
        m.add_separator()
        align_menu = tk.Menu(m, tearoff=0)
        align_menu.add_command(label="Align Left", command=lambda: self.align_clip("left"))
        align_menu.add_command(label="Align Center", command=lambda: self.align_clip("center"))
        align_menu.add_command(label="Align Right", command=lambda: self.align_clip("right"))
        m.add_cascade(label="Align", menu=align_menu)
        goto_menu = tk.Menu(m, tearoff=0)
        goto_menu.add_command(label="Start", accelerator="Home", command=lambda: self.preview.to_start())
        goto_menu.add_command(label="End", accelerator="End", command=lambda: self.preview.to_end())
        goto_menu.add_command(label="Time…", command=self.goto_time)
        m.add_cascade(label="Go to", menu=goto_menu)
        m.add_command(label="Clear In and Out", accelerator="Ctrl+Shift+X", command=self.clear_loop_range)
        cmp_menu = tk.Menu(m, tearoff=0)
        cmp_menu.add_command(label="Toggle Compare (Before/After)", command=self.toggle_compare)
        m.add_cascade(label="Compare Color Before/After", menu=cmp_menu)
        m.add_separator()
        m.add_checkbutton(label="Enable Canvas Snapping", variable=self.snap_menu_var,
                          command=lambda: self.set_snap(bool(self.snap_menu_var.get())))
        m.add_separator()
        m.add_command(label="Video Scopes", command=self.show_scopes)
        m.add_checkbutton(label="Ruler", accelerator="Ctrl+P", variable=self._ruler_var,
                          command=self.toggle_ruler)
        guides_menu = tk.Menu(m, tearoff=0)
        guides_menu.add_command(label="Toggle Rule of Thirds", command=lambda: self.set_guides("thirds"))
        guides_menu.add_command(label="Toggle Center Cross", command=lambda: self.set_guides("center"))
        guides_menu.add_command(label="Clear Guides", command=lambda: self.set_guides("clear"))
        m.add_cascade(label="Guides", menu=guides_menu)
        tpl_menu = tk.Menu(m, tearoff=0)
        tpl_menu.add_command(label="Rule of Thirds", command=lambda: self._apply_guide_template("thirds"))
        tpl_menu.add_command(label="Center Cross", command=lambda: self._apply_guide_template("center"))
        tpl_menu.add_command(label="No Guides", command=lambda: self._apply_guide_template("clear"))
        m.add_cascade(label="Guide Templates", menu=tpl_menu)

    def set_snap_edges(self, on: bool):
        self.snap_edges_only = bool(on)
        self.set_status("Snap to visible edges " + ("only" if on else "plus playhead & markers"))

    def _apply_guide_template(self, kind: str):
        if kind == "clear":
            self.guides_v = []; self.guides_h = []
        elif kind == "center":
            self.guides_v = [0.5]; self.guides_h = [0.5]
        else:
            self.guides_v = [1/3, 2/3]; self.guides_h = [1/3, 2/3]
        try:
            self.preview._draw_overlays()
        except Exception:
            pass
        self.set_status("Guide template applied: " + kind)

    def _menu_extended(self, m: tk.Menu):
        m.add_command(label="Software Settings…", accelerator="Ctrl+,",
                      command=lambda: self.open_settings("general"))
        m.add_command(label="External AI & API Keys…", command=lambda: self.open_settings("ai"))
        m.add_checkbutton(label="Enable External AI", variable=self._ext_ai_var,
                          command=self.toggle_external_ai)
        m.add_command(label="Test External AI Connection", command=self.test_external_ai)
        m.add_separator()
        m.add_command(label="AI Title / Text…", command=lambda: self.focus_library_ai("Titles", "title"))
        m.add_command(label="AI Music…", command=lambda: self.focus_library_ai("Audio", "music"))
        m.add_command(label="AI Sound Effect…", command=lambda: self.focus_library_ai("Audio", "sfx"))
        m.add_command(label="AI Transition…", command=lambda: self.focus_library_ai("Transitions", "transition"))
        m.add_command(label="AI Effect / Look…", command=lambda: self.focus_library_ai("Effects", "effect"))
        m.add_command(label="AI Stock Media Search…", command=lambda: self.focus_library_ai("Media", "stock"))
        m.add_command(label="AI Motion Graphics…", command=lambda: self.open_motion_graphics())
        m.add_separator()
        m.add_command(label="Online Store — Free Stock Media…", command=lambda: self.open_online_store())
        m.add_command(label="Online Store Accounts (API keys)…", command=lambda: self.open_settings("store"))
        m.add_separator()
        m.add_command(label="Connect AI Agents (MCP)…", command=self.open_mcp)
        m.add_command(label="Start MCP Server", command=self.start_mcp_server)
        m.add_command(label="Stop MCP Server", command=self.stop_mcp_server)
        m.add_command(label="Software Settings → MCP…", command=lambda: self.open_settings("mcp"))
        cfg_menu = tk.Menu(m, tearoff=0)
        for label, key in (("Claude Desktop — HTTP", "Claude Desktop — HTTP"),
                           ("Claude Desktop — stdio", "Claude Desktop — stdio"),
                           ("OpenCode — HTTP", "OpenCode — HTTP"),
                           ("OpenCode — stdio", "OpenCode — stdio")):
            cfg_menu.add_command(label=label, command=lambda k=key: self.copy_mcp_config(k))
        m.add_cascade(label="Copy MCP Client Config", menu=cfg_menu)

    def _menu_help(self, m: tk.Menu):
        m.add_command(label="Keyboard Shortcuts", accelerator="Ctrl+Alt+K", command=self.show_shortcuts)
        m.add_command(label="About EverCut Studio", command=self.show_about)

    def _add_default_title(self):
        if self.page != "edit":
            self.set_page("edit")
        try:
            title = catalog.TITLES[0]
        except Exception:
            title = {"name": "Title", "text": {"content": "Your Title Here"}}
        try:
            self.add_title(title)
        except Exception as exc:
            self.set_status(f"Could not add a title: {exc}")

    def _update_recent_menu(self):
        m = getattr(self, "recent_menu", None)
        if m is None:
            return
        m.delete(0, "end")
        if not self._recent:
            m.add_command(label="(no recent projects)", state="disabled")
            return
        for i, p in enumerate(self._recent):
            name = Path(p).name
            m.add_command(label=f"{i + 1}. {name}", command=lambda pp=p: self.open_project(pp))
        m.add_separator()
        m.add_command(label="Clear Recent List", command=self.clear_recent)

    def _load_recent(self) -> list[str]:
        try:
            data = json.loads(RECENT_FILE.read_text(encoding="utf-8"))
            return [p for p in data if isinstance(p, str) and Path(p).is_file()][:8]
        except Exception:
            return []

    def _remember_recent(self, path):
        p = str(Path(path).resolve())
        self._recent = ([p] + [r for r in self._recent if r != p])[:8]
        try:
            RECENT_FILE.write_text(json.dumps(self._recent, indent=1), encoding="utf-8")
        except Exception:
            pass
        self._update_recent_menu()

    def clear_recent(self):
        self._recent = []
        try:
            RECENT_FILE.write_text("[]", encoding="utf-8")
        except Exception:
            pass
        self._update_recent_menu()

    # ----------------------------------------------------------------- UI
    def _build_header(self):
        """Filmora-style in-window header: user logo, real menus, workspace pills,
        centred title, AI button, undo/redo and Export."""
        header = tk.Frame(self, bg=COLORS["header"], height=44)
        header.grid(row=0, column=0, sticky="ew")
        header.grid_propagate(False)
        header.pack_propagate(False)
        self.header = header
        tk.Frame(header, bg=COLORS["border"], height=1).pack(side="bottom", fill="x")

        # ---- brand: the user's logo (assets/branding), fallback to a vector mark
        brand = ASSETS_DIR / "branding"
        self._logo_small = None
        try:
            if (brand / "logo_40.png").is_file():
                self._logo_small = tk.PhotoImage(file=str(brand / "logo_40.png"))
        except Exception:
            self._logo_small = None
        if self._logo_small is not None:
            lg = tk.Label(header, image=self._logo_small, bg=COLORS["header"], bd=0)
            lg.pack(side="left", padx=(9, 5))
        else:
            lg = tk.Canvas(header, width=26, height=26, bg=COLORS["header"], highlightthickness=0, bd=0)
            lg.pack(side="left", padx=(12, 7))
            lg.create_oval(1, 1, 25, 25, fill=COLORS["accent"], outline="")
            lg.create_text(13, 13, text="E", fill="#06110f", font=("Segoe UI", 11, "bold"))
        self.logo_widget = lg
        tk.Label(header, text=APP_NAME, bg=COLORS["header"], fg=COLORS["text"],
                 font=("Segoe UI", 10, "bold")).pack(side="left", padx=(0, 8))

        # ---- File / Edit / Tools / View / Help (menus are children of these buttons)
        self._build_menus_into(header)
        tk.Label(header, text=f"v{APP_VERSION}", bg=COLORS["header"], fg="#6f7785",
                 font=("Segoe UI", 8)).pack(side="left", padx=(6, 0))

        # ---- right cluster
        ttk.Button(header, text="Export  ⤴", style="Accent.TButton",
                   command=self.open_export).pack(side="right", padx=(6, 12), pady=9)
        self.ai_btn = IconButton(header, "ai", self.toggle_ai, accent=True, badge="AI", width=36,
                                 height=30, bg=COLORS["header"], hover_bg="#2a2e36",
                                 tooltip="AI Assistant — offline tools, script & command box")
        self.ai_btn.pack(side="right", padx=(0, 4), pady=7)
        self.btn_redo = IconButton(header, "redo", self.redo, width=30, height=30,
                                   bg=COLORS["header"], hover_bg="#2a2e36",
                                   tooltip="Redo (Ctrl+Y)")
        self.btn_redo.pack(side="right", padx=(0, 1), pady=7)
        self.btn_undo = IconButton(header, "undo", self.undo, width=30, height=30,
                                   bg=COLORS["header"], hover_bg="#2a2e36",
                                   tooltip="Undo (Ctrl+Z)")
        self.btn_undo.pack(side="right", padx=(0, 1), pady=7)
        tk.Frame(header, bg=COLORS["border"], width=1, height=18).pack(side="right", padx=8)

        # ---- workspace pills (Edit | Motion Graphics), right of centre
        pills = tk.Frame(header, bg=COLORS["header"])
        pills.pack(side="right", padx=(0, 10))
        self._page_pills = {}
        for key, label, tip in (("edit", "Edit", "Editor workspace — library, preview and timeline"),
                                ("mg", "Motion Graphics", "Motion Graphics Studio — After Effects-style workspace")):
            b = tk.Button(pills, text=label, command=lambda k=key: self.set_page(k), bd=0,
                          relief="flat", font=("Segoe UI", 8, "bold"), padx=10, pady=4,
                          cursor="hand2", highlightthickness=0)
            b.pack(side="left", padx=(0, 3))
            b.bind("<Enter>", lambda _e, t=tip, w=b: _show_tip(w, t))
            b.bind("<Leave>", lambda _e: _hide_tip())
            self._page_pills[key] = b
        self._paint_page_pills()

        # ---- centred project title
        self.title_lbl = tk.Label(header, text="Untitled", bg=COLORS["header"], fg=COLORS["text"],
                                  font=("Segoe UI", 9, "bold"))
        self.title_lbl.place(relx=0.5, rely=0.5, anchor="center")

    def _paint_page_pills(self):
        cur = getattr(self, "page", "edit")
        for key, b in getattr(self, "_page_pills", {}).items():
            active = (key == cur)
            try:
                b.configure(bg=(COLORS["accent"] if active else "#20232a"),
                            fg=(COLORS["accent_ink"] if active else "#aab2bd"),
                            activebackground=(COLORS["accent_hover"] if active else "#2c3039"),
                            activeforeground=(COLORS["accent_ink"] if active else "#ffffff"))
            except Exception:
                pass

    def _build_ui(self):
        self._build_header()

        # ---- page host: holds the editor page and the Motion Graphics page in the same cell
        host = tk.Frame(self, bg=COLORS["bg"])
        host.grid(row=1, column=0, sticky="nsew")
        host.grid_rowconfigure(0, weight=1)
        host.grid_columnconfigure(0, weight=1)
        self.page_host = host

        editor = tk.Frame(host, bg=COLORS["bg"])
        editor.grid(row=0, column=0, sticky="nsew")
        editor.grid_columnconfigure(0, weight=1)
        editor.grid_rowconfigure(0, weight=4)
        editor.grid_rowconfigure(1, weight=3, minsize=256)
        self.editor_page = editor

        upper = tk.Frame(editor, bg=COLORS["border"])
        upper.grid(row=0, column=0, sticky="nsew")
        upper.grid_rowconfigure(0, weight=1)
        upper.grid_columnconfigure(0, weight=0, minsize=486)
        upper.grid_columnconfigure(1, weight=1)
        upper.grid_columnconfigure(2, weight=0, minsize=286)
        self.upper = upper

        self.library = LibraryPanel(upper, self)
        self.library.grid(row=0, column=0, sticky="nsew")
        self.preview = PreviewMonitor(upper, self)
        self.preview.grid(row=0, column=1, sticky="nsew")
        self.inspector = InspectorPanel(upper, self)
        self.inspector.grid(row=0, column=2, sticky="nsew")

        self.timeline = TimelineView(editor, self)
        self.timeline.grid(row=1, column=0, sticky="nsew")

        # ---- After Effects-style Motion Graphics page (hidden until selected)
        self.mg_page = MotionGraphicsPage(host, self)
        self.mg_page.grid(row=0, column=0, sticky="nsew")
        self.mg_page.grid_remove()

        # ---- AI Assistant slide-over drawer (created after the editor panels, shown on demand)
        self.ai_panel = AIPanel(upper, self)

        self._build_statusbar()
        self._paint_page_pills()

    # ------------------------------------------------------ pages & AI panel
    def set_page(self, name: str):
        """Switch the main workspace: "edit" (Filmora editor) or "mg" (Motion Graphics Studio)."""
        low = str(name).strip().lower()
        name = "mg" if low in ("mg", "motion", "motion graphics", "motion_graphics", "motiongraphics") else "edit"
        if getattr(self, "page", None) == name:
            self._paint_page_pills()
            return
        try:
            self.preview.stop_playback()
        except Exception:
            pass
        self.page = name
        if name == "mg":
            try:
                self.ai_panel.hide()
            except Exception:
                pass
            try:
                self.editor_page.grid_remove()
                self.mg_page.grid()
                self.mg_page.tkraise()
                self.mg_page.on_show()
            except Exception as exc:
                self.set_status(f"Motion Graphics page problem: {exc}")
            self.set_status("Motion Graphics Studio — templates, layers, keyframes and AI Motion")
        else:
            try:
                self.mg_page.on_hide()
            except Exception:
                pass
            try:
                self.mg_page.grid_remove()
                self.editor_page.grid()
                self.editor_page.tkraise()
            except Exception as exc:
                self.set_status(f"Editor page problem: {exc}")
            try:
                self.preview.invalidate(immediate=True)
            except Exception:
                pass
            self.set_status("Edit workspace")
        self._paint_page_pills()
        try:
            self.root.update_idletasks()
        except Exception:
            pass

    def _on_ai_visibility(self, visible: bool):
        try:
            self.ai_btn.set_active(bool(visible))
        except Exception:
            pass

    def toggle_ai(self):
        """Show / hide the AI Assistant drawer (from the header robot button, Tools menu or timeline)."""
        if getattr(self, "page", "edit") != "edit":
            self.set_page("edit")
        try:
            if self.ai_panel.visible:
                self.ai_panel.hide()
            else:
                self.ai_panel.show()
                self.ai_panel.lift()
        except Exception as exc:
            self.set_status(f"AI panel problem: {exc}")

    def open_ai(self, tool: str | None = None):
        """Open the AI Assistant drawer and optionally start a quick tool right away."""
        if getattr(self, "page", "edit") != "edit":
            self.set_page("edit")
        try:
            if not self.ai_panel.visible:
                self.ai_panel.show()
            self.ai_panel.lift()
            if tool:
                self.ai_panel._run_tool(tool)
        except Exception as exc:
            self.set_status(f"AI tool problem: {exc}")

    def open_motion_graphics(self, prompt: str | None = None, template: str | None = None):
        """Open the Motion Graphics Studio; optionally apply a template or an AI Motion prompt."""
        try:
            if self.ai_panel.visible:
                self.ai_panel.hide()
        except Exception:
            pass
        if getattr(self, "page", "edit") != "mg":
            self.set_page("mg")
        try:
            if template:
                self.mg_page.apply_template(template)
            if prompt:
                self.mg_page.ai_generate(str(prompt))
        except Exception as exc:
            self.set_status(f"Motion Graphics: {exc}")

    def _tbbtn(self, parent, text, cmd, accent=False):
        b = tk.Button(parent, text=text, command=cmd, bd=0, relief="flat", cursor="hand2",
                      bg=(COLORS["accent"] if accent else COLORS["panel"]),
                      fg=("#ffffff" if accent else COLORS["text"]),
                      activebackground=(COLORS["accent_hover"] if accent else COLORS["panel3"]),
                      activeforeground="#ffffff", disabledforeground="#5d6575",
                      font=("Segoe UI", 9, "bold" if accent else "normal"),
                      padx=(16 if accent else 9), pady=6, highlightthickness=0)
        b.pack(side="left", padx=(0, 1))
        return b

    def _tbsep(self, parent):
        f = tk.Frame(parent, bg="#363b47", width=1, height=22)
        f.pack(side="left", padx=6, pady=8)

    def _build_statusbar(self):
        sb = tk.Frame(self, bg=COLORS["header"], height=24)
        sb.grid(row=2, column=0, sticky="ew")
        sb.grid_propagate(False)
        self.status_lbl = tk.Label(sb, text="", bg=COLORS["header"], fg=COLORS["muted"], anchor="w",
                                   font=("Segoe UI", 8), padx=10)
        self.status_lbl.pack(side="left", fill="y")
        self.stat_right = tk.Label(sb, text="", bg=COLORS["header"], fg=COLORS["muted"], anchor="e",
                                   font=("Segoe UI", 8), padx=10)
        self.stat_right.pack(side="right", fill="y")

    # ---------------------------------------------------------- shortcuts
    def _bind(self, seq, fn, typing_guard=True):
        def handler(_e=None):
            if typing_guard and self._typing_focus():
                return None
            try:
                fn()
            except Exception as exc:
                self.set_status(f"Action failed: {exc}")
            return "break"
        try:
            self.root.bind(seq, handler)
        except Exception:
            pass

    def _bind_shortcuts(self):
        r = self.root
        self._bind("<Control-n>", self.new_project)
        self._bind("<Control-o>", lambda: self.open_project())
        self._bind("<Control-s>", self.save_project)
        self._bind("<Control-Shift-S>", lambda: self.save_project(save_as=True))
        self._bind("<Control-Shift-s>", lambda: self.save_project(save_as=True))
        self._bind("<Control-i>", self.import_media_dialog)
        self._bind("<Control-comma>", lambda: self.open_settings("general"))
        self._bind("<Control-Shift-comma>", lambda: self.open_settings("general"))
        self._bind("<Control-Alt-k>", self.show_shortcuts)
        self._bind("<Control-a>", self.select_all_clips)
        self._bind("<Alt-Return>", self.toggle_fullscreen)
        self._bind("<Control-p>", self.toggle_ruler)
        self._bind("<Control-slash>", self.stop_at_start)
        self._bind("<Control-Shift-x>", self.clear_loop_range)
        self._bind("<Control-Alt-m>", lambda: self.open_ai("silence"))
        self._bind("<Alt-Shift-d>", lambda: self.open_ai("cut"))
        self._bind("<Control-e>", self.open_export)
        self._bind("<Control-z>", self.undo)
        self._bind("<Control-y>", self.redo)
        self._bind("<Control-Shift-Z>", self.redo)
        self._bind("<Control-Shift-z>", self.redo)
        self._bind("<Control-x>", self.cut_selected)
        self._bind("<Control-c>", self.copy_selected)
        self._bind("<Control-v>", self.paste_at_playhead)
        self._bind("<Control-d>", self.duplicate_selected)
        self._bind("<Control-b>", self.split_selected)
        self._bind("<Delete>", lambda: self.delete_selected(ripple=False))
        self._bind("<Shift-Delete>", lambda: self.delete_selected(ripple=True))
        self._bind("<Alt-Delete>", self.close_gap_selected)
        self._bind("<Left>", lambda: self.preview.step(-1))
        self._bind("<Right>", lambda: self.preview.step(1))
        self._bind("<Home>", self.preview.to_start)
        self._bind("<End>", self.preview.to_end)
        self._bind("<Up>", lambda: self.select_neighbor_clip(-1))
        self._bind("<Down>", lambda: self.select_neighbor_clip(1))
        self._bind("<Alt-bracketleft>", lambda: self.jump_edit_point(-1))
        self._bind("<Alt-bracketright>", lambda: self.jump_edit_point(1))
        self._bind("<Control-equal>", lambda: self.timeline.zoom_by(1.25))
        self._bind("<Control-plus>", lambda: self.timeline.zoom_by(1.25))
        self._bind("<Control-KP_Add>", lambda: self.timeline.zoom_by(1.25))
        self._bind("<Control-minus>", lambda: self.timeline.zoom_by(1 / 1.25))
        self._bind("<Control-KP_Subtract>", lambda: self.timeline.zoom_by(1 / 1.25))
        self._bind("<Control-Key-0>", self.timeline.zoom_fit)
        self._bind("<Key-m>", self.add_marker)
        self._bind("<Key-M>", self.add_marker)

        def space(_e=None):
            try:
                w = r.focus_get()
            except Exception:
                w = None
            if w is not None:
                try:
                    cls = w.winfo_class()
                except Exception:
                    cls = ""
                if cls in ("Entry", "TEntry", "Text", "TCombobox", "Spinbox", "TSpinbox",
                           "Button", "TButton", "TCheckbutton", "TRadiobutton", "TMenubutton"):
                    return None
            if getattr(self, "page", "edit") == "mg":
                try:
                    self.mg_page.toggle_play()
                except Exception as exc:
                    self.set_status(f"Playback problem: {exc}")
                return "break"
            self.preview.toggle_play()
            return "break"

        r.bind("<space>", space)

    def _typing_focus(self) -> bool:
        try:
            w = self.root.focus_get()
        except Exception:
            w = None
        if w is None:
            return False
        try:
            cls = w.winfo_class()
        except Exception:
            cls = ""
        return cls in ("Entry", "TEntry", "Text", "TCombobox", "Spinbox", "TSpinbox")

    # ------------------------------------------------------------- status
    def set_status(self, text: str):
        msg = str(text)
        try:
            self.status_lbl.configure(text=msg[:220])
        except Exception:
            pass

    def _update_title(self):
        proj = self.project
        mark = "● " if proj.dirty else ""
        loc = f" — {self.current_path.name}" if self.current_path else ""
        self.root.title(f"{mark}{proj.name}{loc} — {APP_NAME}")
        try:
            self.title_lbl.configure(text=f"{mark}{proj.name}" if len(f"{mark}{proj.name}") <= 20
                                     else f"{mark}{proj.name}"[:19] + "…")
            self.stat_right.configure(
                text=f"{proj.width}×{proj.height} · {proj.fps:g} fps · {timecode(proj.timeline_duration(), proj.fps)} · v{APP_VERSION}")
        except Exception:
            pass

    def _update_undo_buttons(self):
        u = bool(self.undo_stack)
        rd = bool(self.redo_stack)
        for b, ok in ((getattr(self, "btn_undo", None), u), (getattr(self, "btn_redo", None), rd)):
            if b is not None:
                try:
                    b.set_enabled(ok)
                except Exception:
                    pass
        try:
            self.edit_menu.entryconfigure(0, state=("normal" if u else "disabled"))
            self.edit_menu.entryconfigure(1, state=("normal" if rd else "disabled"))
        except Exception:
            pass
        try:
            self.edit_menu.entryconfigure("Undo", state=("normal" if u else "disabled"))
            self.edit_menu.entryconfigure("Redo", state=("normal" if rd else "disabled"))
        except Exception:
            pass

    def mark_dirty(self):
        self.project.dirty = True
        self._update_title()

    def refresh_view(self, name: str):
        if name == "timeline":
            self.timeline.refresh()
            self.timeline.set_playhead(self.playhead)
            self.preview.update_time_label()
        elif name == "inspector":
            self.inspector.on_selection_changed()
        elif name == "library":
            self.library.on_project_changed()
        elif name == "preview":
            self.preview.invalidate()

    def after_edit(self, label: str = "Edit", *, invalidate: bool = True,
                   refresh=("timeline", "library", "inspector")):
        proj = self.project
        proj.dirty = True
        dur = proj.timeline_duration()
        if self.playhead > dur + 0.001 and not self.preview.playing:
            self.playhead = max(0.0, dur)
        self._update_title()
        self._update_undo_buttons()
        for r in refresh:
            try:
                self.refresh_view(r)
            except Exception as exc:
                self.set_status(f"View refresh problem: {exc}")
        if invalidate:
            self.preview.invalidate()
        self.set_status(label)

    # ------------------------------------------------------------- undo
    def push_undo(self, label: str = "Edit"):
        self.undo_stack.append((copy.deepcopy(self.project.data), label, self.selection, self.active_track_id))
        if len(self.undo_stack) > 60:
            self.undo_stack.pop(0)
        self.redo_stack.clear()
        self._update_undo_buttons()

    def discard_last_undo(self):
        if self.undo_stack:
            self.undo_stack.pop()
        self._update_undo_buttons()

    def undo(self):
        if getattr(self, "page", "edit") == "mg":
            try:
                self.mg_page._pf_undo()
            except Exception as exc:
                self.set_status(f"Undo problem: {exc}")
            return
        if not self.undo_stack:
            self.set_status("Nothing to undo")
            return
        cur = (copy.deepcopy(self.project.data), self.undo_stack[-1][1], self.selection, self.active_track_id)
        snap, label, sel, atrack = self.undo_stack.pop()
        self.redo_stack.append(cur)
        self._restore_state(snap, sel, atrack, f"Undo: {label}")

    def redo(self):
        if getattr(self, "page", "edit") == "mg":
            try:
                self.mg_page._pf_redo()
            except Exception as exc:
                self.set_status(f"Redo problem: {exc}")
            return
        if not self.redo_stack:
            self.set_status("Nothing to redo")
            return
        cur = (copy.deepcopy(self.project.data), self.redo_stack[-1][1], self.selection, self.active_track_id)
        snap, label, sel, atrack = self.redo_stack.pop()
        self.undo_stack.append(cur)
        self._restore_state(snap, sel, atrack, f"Redo: {label}")

    def _restore_state(self, snap: dict, sel: str | None, atrack: str | None, msg: str):
        self.preview.stop_playback()
        self.project.data = copy.deepcopy(snap)
        self.project.dirty = True
        self.selection = sel if (sel and self.project.clip_by_id(sel)) else None
        self.active_track_id = atrack if (atrack and self.project.track(atrack)) else (
            self.project.tracks[0]["id"] if self.project.tracks else None)
        dur = self.project.timeline_duration()
        self.playhead = max(0.0, min(self.playhead, dur))
        self._update_title()
        self._update_undo_buttons()
        self.timeline.refresh()
        self.timeline.set_playhead(self.playhead)
        self.library.on_project_changed()
        self.library.on_selection_changed()
        self.inspector.on_selection_changed()
        self.preview.update_time_label()
        self.preview.invalidate()
        self.set_status(msg)

    def snapshot_project(self) -> dict:
        return copy.deepcopy(self.project.data)

    def _seed_media(self, project):
        samples = []
        for name in ("ocean_gradient.mp4", "sunset_gradient.mp4", "test_pattern.mp4"):
            p = ASSETS_DIR / "samples" / name
            if p.is_file():
                samples.append(p)
        if samples:
            try:
                render.import_media(project, samples)
            except Exception:
                pass
        project.dirty = False

    # -------------------------------------------------- project lifecycle
    def _confirm_leave(self) -> bool:
        return ask_save_changes(self.root, self)

    def new_project(self, confirm: bool = True, name: str = "Untitled"):
        if confirm and not self._confirm_leave():
            return
        self.preview.stop_playback()
        self.project = Project(new_project(name))
        self._seed_media(self.project)
        self.current_path = None
        self.selection = None
        self.active_track_id = self.project.tracks[0]["id"]
        self.playhead = 0.0
        self.zoom = 40.0
        self.undo_stack.clear()
        self.redo_stack.clear()
        self._project_replaced()
        self.set_status("New project created")

    def open_project(self, path=None, confirm: bool = True):
        if confirm and not self._confirm_leave():
            return False
        if path is None:
            path = filedialog.askopenfilename(parent=self.root, title="Open Project", initialdir=str(PROJECTS_DIR),
                                              filetypes=[("EverCut project", "*.evercut"), ("All files", "*.*")])
            if not path:
                return False
        try:
            proj = Project.load(path)
            proj.validate_and_fix()
        except Exception as exc:
            messagebox.showerror("Open failed", f"Could not open project:\n{exc}", parent=self.root)
            self.set_status(f"Open failed: {exc}")
            return False
        self.preview.stop_playback()
        self.project = proj
        self.current_path = Path(path)
        self.selection = None
        self.active_track_id = proj.tracks[0]["id"] if proj.tracks else None
        self.playhead = 0.0
        self.zoom = 36.0
        self.undo_stack.clear()
        self.redo_stack.clear()
        self._remember_recent(path)
        self._project_replaced()
        self.set_status(f"Opened {Path(path).name}")
        return True

    def _project_replaced(self):
        self.selection_set = set()
        self.loop_in = None
        self.loop_out = None
        self.inspector._last_sel = object()
        self._update_title()
        self._update_undo_buttons()
        self.timeline.refresh()
        self.timeline.set_playhead(self.playhead)
        self.timeline.zoom_fit()
        self.library.category_reset()
        self.library.on_project_changed()
        self.inspector.on_selection_changed()
        self.preview.refresh_project(initial=True)
        self.root.after(80, self.timeline.zoom_fit)

    def save_project(self, save_as: bool = False) -> bool:
        path = self.current_path
        if save_as or path is None:
            init = PROJECTS_DIR / f"{_safe_filename(self.project.name)}{PROJECT_EXT}"
            res = filedialog.asksaveasfilename(parent=self.root, title="Save Project As", initialdir=str(PROJECTS_DIR),
                                               initialfile=init.name, defaultextension=PROJECT_EXT,
                                               filetypes=[("EverCut project", "*.evercut")])
            if not res:
                return False
            path = Path(res)
        try:
            saved = self.project.save(path)
            self.current_path = Path(saved)
        except Exception as exc:
            messagebox.showerror("Save failed", f"Could not save project:\n{exc}", parent=self.root)
            self.set_status(f"Save failed: {exc}")
            return False
        self._remember_recent(saved)
        self._update_title()
        self.set_status(f"Saved project → {saved}")
        return True

    def on_close(self):
        self.preview.stop_playback()
        try:
            self.mg_page.pause()
        except Exception:
            pass
        if getattr(self, "_confirm_exit", True) and not self._confirm_leave():
            return
        try:
            self.stop_mcp_server()
        except Exception:
            pass
        try:
            self.preview.shutdown()
        except Exception:
            pass
        try:
            self.root.destroy()
        except Exception:
            pass

    def on_export_done(self, path: str):
        pass

    # ------------------------------------------------------------- dialogs
    def open_export(self):
        try:
            if self._export_dialog is not None and self._export_dialog.winfo_exists():
                self._export_dialog.lift()
                return
        except Exception:
            pass
        if self.project.timeline_duration() <= 0.05:
            self.set_status("The timeline is empty — add clips before exporting")
        self.preview.stop_playback()
        self._export_dialog = ExportDialog(self.root, self)

    def show_shortcuts(self):
        win = tk.Toplevel(self.root)
        win.title("Keyboard Shortcuts — EverCut Studio")
        win.configure(bg=COLORS["panel"])
        win.transient(self.root)
        win.resizable(False, False)
        tk.Label(win, text="Keyboard Shortcuts", bg=COLORS["panel"], fg=COLORS["text"],
                 font=("Segoe UI", 12, "bold")).pack(anchor="w", padx=16, pady=(12, 6))
        rows = [
            ("Project", "Ctrl+N  New project  ·  Ctrl+O  Open  ·  Ctrl+S  Save  ·  Ctrl+Shift+S  Save As"),
            ("Media", "Ctrl+I  Import media  ·  Ctrl+E  Export movie"),
            ("Edit", "Ctrl+Z  Undo  ·  Ctrl+Y  Redo  ·  Ctrl+X / C / V  Cut, Copy, Paste  ·  Ctrl+D  Duplicate"),
            ("Clips", "Ctrl+B  Split at playhead  ·  Del  Delete  ·  Shift+Del  Ripple delete  ·  Alt+Del  Close gap  ·  Ctrl+A  Select all clips"),
            ("View", "Ctrl+Alt+K  Shortcuts  ·  Ctrl+, / Ctrl+Shift+,  Preferences  ·  Alt+Enter  Full screen  ·  Ctrl+P  Ruler  ·  Ctrl+/  Stop  ·  Ctrl+Shift+X  Clear loop"),
            ("Tools", "Alt+Shift+D  Scene detection  ·  Ctrl+Alt+M  Silence detection"),
            ("Playback", "Space  Play / Pause  ·  ← / →  Step one frame  ·  Home / End  Start / End"),
            ("Timeline", "M  Add marker  ·  Alt+[ / Alt+]  Previous / next edit point  ·  ↑ / ↓  Previous / next clip"),
            ("Zoom", "Ctrl+= Zoom in  ·  Ctrl+- Zoom out  ·  Ctrl+0  Zoom to fit  ·  Ctrl+Wheel  Zoom at pointer  ·  Shift+Wheel  Scroll"),
            ("Clips (mouse)", "Drag clip body to move  ·  Drag either edge to trim  ·  Click ruler to scrub  ·  Right-click for menu"),
            ("Tracks", "◉ show/hide  ·  M mute  ·  L lock — click the buttons in the track header"),
            ("AI & Studio", "Robot / AI button, or toolbar icons  Open the AI Assistant drawer  ·  Edit / Motion Graphics pills  Switch workspace  ·  Space  Play the MG preview on the Motion Graphics page"),
        ]
        body = tk.Frame(win, bg=COLORS["panel"])
        body.pack(fill="both", padx=16, pady=(0, 8))
        for i, (k, v) in enumerate(rows):
            tk.Label(body, text=k, bg=COLORS["panel"], fg=COLORS["accent2"], font=("Segoe UI", 9, "bold"),
                     anchor="nw", width=13).grid(row=i, column=0, sticky="nw", pady=3)
            tk.Label(body, text=v, bg=COLORS["panel"], fg=COLORS["text"], font=("Segoe UI", 9),
                     anchor="w", justify="left", wraplength=640).grid(row=i, column=1, sticky="w", pady=3)
        ttk.Button(win, text="Close", style="Accent.TButton", command=win.destroy).pack(pady=(0, 12))
        win.bind("<Escape>", lambda _e: win.destroy())
        win.update_idletasks()
        x = self.root.winfo_rootx() + max(0, (self.root.winfo_width() - win.winfo_width()) // 2)
        y = self.root.winfo_rooty() + max(0, (self.root.winfo_height() - win.winfo_height()) // 3)
        win.geometry(f"+{x}+{y}")
        try:
            win.grab_set()
        except Exception:
            pass

    def show_about(self):
        messagebox.showinfo(
            f"About {APP_NAME}",
            f"{APP_NAME} {APP_VERSION}\n\n"
            "A lightweight, original desktop video editor for low-memory laptops.\n"
            "Python + Tkinter UI, FFmpeg rendering pipeline, procedural bundled assets.\n"
            "Includes an offline AI Assistant (enhance, captions, voiceover, beat sync, smart cut,\n"
            "background remove, style match, silence cut) and a Motion Graphics Studio\n"
            "(After Effects-style layers, keyframes, templates, AI Motion and MP4 export).\n\n"
            "Projects are saved as simple JSON (.evercut). No proprietary third-party assets are bundled.",
            parent=self.root)
    # --------------------------------------------------------- selection
    def select_clip(self, clip_id):
        if clip_id and self.project.clip_by_id(clip_id) is None:
            clip_id = None
        if clip_id == self.selection and not getattr(self, "selection_set", None):
            return
        self.selection_set = set()
        self.selection = clip_id
        self.timeline.refresh()
        self.inspector.on_selection_changed()
        self.library.on_selection_changed()

    def set_active_track(self, track_id):
        if track_id == self.active_track_id:
            return
        if self.project.track(track_id) is None:
            return
        self.active_track_id = track_id
        self.timeline.refresh()

    def seek(self, t, source=None):
        dur = self.project.timeline_duration()
        t = max(0.0, min(float(t), max(dur, 0.0)))
        self.playhead = t
        self.timeline.set_playhead(t, auto_scroll=(source == "player"))
        if source != "player":
            self.preview.on_external_seek(t)

    def set_snap(self, v: bool):
        self.snap = bool(v)
        try:
            self.timeline.snap_var.set(self.snap)
            self.snap_menu_var.set(self.snap)
        except Exception:
            pass
        self.set_status("Snapping " + ("on" if self.snap else "off"))

    
    # ------------------------------------------------- settings / API / MCP
    def apply_settings(self, initial: bool = False):
        """Apply persisted Software Settings to the live UI."""
        cfg = settings_mod.load()
        self._settings = cfg
        gen = cfg.get("general", {})
        self._confirm_exit = bool(gen.get("confirm_exit", True))
        try:
            self._ext_ai_var.set(bool(cfg.get("ai", {}).get("external_enabled", False)))
        except Exception:
            pass
        if initial:
            try:
                self.set_snap(bool(gen.get("snap_default", True)))
            except Exception:
                pass
            if gen.get("start_page") == "mg":
                try:
                    self.set_page("mg")
                except Exception:
                    pass
            if cfg.get("mcp", {}).get("auto_start"):
                try:
                    self.start_mcp_server()
                except Exception:
                    pass

    def _run_background(self, title: str, work, done) -> bool:
        """Run ``work()`` off-thread; call ``done(result)`` on the UI thread."""
        if getattr(self, "_bg_busy", False):
            self.set_status(f"Still working on “{self._bg_title}” — one moment…")
            return False
        import queue as _queue
        import threading as _threading

        self._bg_busy = True
        self._bg_title = title
        q: _queue.Queue = _queue.Queue()
        self.set_status(f"{title}…")

        def worker():
            try:
                q.put(("ok", work()))
            except BaseException as exc:  # noqa: BLE001
                q.put(("err", exc))

        def poll():
            try:
                tag, payload = q.get_nowait()
            except _queue.Empty:
                try:
                    self.root.after(70, poll)
                except Exception:
                    self._bg_busy = False
                return
            self._bg_busy = False
            if tag == "err":
                msg = str(payload) or payload.__class__.__name__
                self.set_status(f"{title} failed: {msg[:160]}")
                return
            try:
                done(payload)
            except Exception as exc:  # noqa: BLE001
                self.set_status(f"{title} could not be applied: {exc}")

        _threading.Thread(target=worker, daemon=True, name="evercut-bg").start()
        try:
            self.root.after(60, poll)
        except Exception:
            self._bg_busy = False
            return False
        return True

    def open_settings(self, section: str = "general"):
        try:
            if self._settings_dialog is not None and self._settings_dialog.winfo_exists():
                self._settings_dialog.lift()
                try:
                    tab_id = {"general": 0, "ai": 1, "api": 1, "store": 2, "mcp": 3, "storage": 4}.get(
                        str(section or "general").lower(), 0)
                    self._settings_dialog._nb.select(tab_id)
                except Exception:
                    pass
                return self._settings_dialog
        except Exception:
            pass
        try:
            self._settings_dialog = SettingsDialog(self.root, self, section)
        except Exception as exc:
            self.set_status(f"Settings problem: {exc}")
            return None
        return self._settings_dialog

    def open_online_store(self, kind: str = "image", query: str = "", source: str | None = None):
        try:
            if self._store_dialog is not None and self._store_dialog.winfo_exists():
                dlg = self._store_dialog
                dlg.lift()
                try:
                    if kind in dlg._kind_by_value:
                        dlg.v_kind.set(dlg._kind_by_value[kind])
                    if source and source in dlg._label_by_source:
                        dlg.v_source.set(dlg._label_by_source[source])
                    if query:
                        dlg.v_query.set(query)
                        dlg._search()
                except Exception:
                    pass
                return dlg
        except Exception:
            pass
        try:
            self._store_dialog = OnlineStoreDialog(self.root, self, kind=kind or "image",
                                                   query=query or "", source=source)
        except Exception as exc:
            self.set_status(f"Online Store problem: {exc}")
            return None
        return self._store_dialog

    def open_mcp(self):
        try:
            if self._mcp_dialog is not None and self._mcp_dialog.winfo_exists():
                self._mcp_dialog.lift()
                return self._mcp_dialog
        except Exception:
            pass
        try:
            self._mcp_dialog = MCPDialog(self.root, self)
        except Exception as exc:
            self.set_status(f"MCP dialog problem: {exc}")
            return None
        return self._mcp_dialog

    def toggle_external_ai(self):
        try:
            on = bool(self._ext_ai_var.get())
        except Exception:
            on = False
        settings_mod.update("ai", external_enabled=on)
        self._settings = settings_mod.load()
        try:
            from .ai import providers
            self.set_status(providers.describe_status())
        except Exception:
            self.set_status("External AI " + ("enabled" if on else "disabled"))

    def test_external_ai(self):
        from .ai import providers

        def done(res):
            ok, msg = res
            self.set_status(("✓ " if ok else "✕ ") + msg)
            try:
                if ok:
                    messagebox.showinfo("External AI connection", msg, parent=self.root)
                else:
                    messagebox.showwarning("External AI connection", msg, parent=self.root)
            except Exception:
                pass

        self._run_background("External AI test", lambda: providers.test_connection(), done)

    def focus_library_ai(self, tab: str, field: str | None = None):
        if getattr(self, "page", "edit") != "edit":
            self.set_page("edit")
        try:
            self.library.set_tab(tab)
            self.library.focus_ai(field)
        except Exception as exc:
            self.set_status(f"Library problem: {exc}")

    def open_text_to_video(self, prompt: str | None = None):
        """Ask for a brief, then search free stock video for it (Online Store)."""
        if prompt is None:
            prompt = simpledialog.askstring(
                "Text to Video",
                "Describe the video you want stock footage for:\n"
                "(e.g. “city skyline at sunset”, “friends laughing at a party”)",
                parent=self.root)
        prompt = " ".join(str(prompt or "").split())
        if not prompt:
            return
        from .ai import creative

        def done(plan):
            q = (plan.get("stock_queries") or [""])[0] or prompt
            self.open_online_store("video", q)
            self.set_status(f"Text to Video — stock results for “{q}”. Add one, then add the headline "
                            f"“{plan.get('headline', '')}” from the Titles tab.")

        self._run_background("Text to Video", lambda: creative.text_to_video_prompt(prompt), done)

    # ---- MCP server lifecycle
    def mcp_is_running(self) -> bool:
        return getattr(self, "_mcp_server", None) is not None

    def mcp_status_text(self) -> str:
        if self.mcp_is_running():
            return f"● MCP server running at {self._mcp_endpoint}"
        return "○ MCP server stopped — Start Server here, or enable auto-start in Settings → MCP."

    def start_mcp_server(self):
        if self.mcp_is_running():
            msg = self.mcp_status_text()
            self.set_status(msg)
            return True, msg
        m = settings_mod.get("mcp")
        host = str(m.get("host") or "127.0.0.1")
        try:
            port = int(m.get("port") or 8765)
        except Exception:
            port = 8765
        token = str(m.get("token") or "")
        try:
            from .ai import cli as mcp_cli
            try:
                from .ai import api_client
                api_client.register_online_methods()
            except Exception:
                pass
            server = mcp_cli.start_http_server(host, port, token=token)
        except Exception as exc:  # noqa: BLE001
            msg = f"MCP server failed to start: {exc}"
            self.set_status(msg)
            return False, msg
        if server is None:
            msg = f"● MCP port {port} is unavailable — is another EverCut/server already running?"
            self.set_status("MCP server could not start — port %d unavailable" % port)
            return False, msg
        self._mcp_server = server
        self._mcp_endpoint = mcp_cli.mcp_endpoint_url(host, port)
        msg = f"✓ MCP server running at {self._mcp_endpoint} · {len(mcp_cli.TOOLS)} tools"
        self.set_status(msg)
        return True, msg

    def stop_mcp_server(self):
        if not self.mcp_is_running():
            self.set_status("MCP server is not running")
            return
        try:
            from .ai import cli as mcp_cli
            mcp_cli.stop_http_server(self._mcp_server)
        except Exception:
            pass
        self._mcp_server = None
        self._mcp_endpoint = ""
        self.set_status("MCP server stopped")

    def copy_mcp_config(self, kind: str = "Claude Desktop — HTTP"):
        m = settings_mod.get("mcp")
        try:
            from .ai import cli as mcp_cli
            cfgs = mcp_cli.client_configs(str(m.get("host") or "127.0.0.1"),
                                           int(m.get("port") or 8765), str(m.get("token") or ""))
        except Exception as exc:  # noqa: BLE001
            self.set_status(f"MCP config problem: {exc}")
            return
        text = cfgs.get(kind, "")
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(text)
            self.root.update_idletasks()
            self.set_status(f"✓ {kind} config copied — paste it into your MCP client.")
        except Exception:
            pass

    # ------------------------------------------------- Filmora-style actions
    def select_all_clips(self):
        ids = [c["id"] for t in self.project.tracks for c in t.get("clips", [])]
        self.selection_set = set(ids)
        if ids:
            self.selection = ids[0]
        self.timeline.refresh()
        self.set_status(f"Selected all {len(ids)} clip(s) — Delete removes them, Duplicate copies them")

    def deselect_all(self):
        self.selection_set = set()
        self.selection = None
        try:
            self.timeline.refresh()
            self.inspector.on_selection_changed()
            self.library.on_selection_changed()
        except Exception:
            pass
        self.set_status("Deselected all clips")

    def copy_attributes(self):
        clip = self.project.clip_by_id(self.selection)
        if clip is None:
            self.set_status("Select a clip to copy its attributes")
            return
        self._attr_clipboard = copy.deepcopy({
            "effects": clip.get("effects"), "transform": clip.get("transform"),
            "fade_in": clip.get("fade_in", 0.0), "fade_out": clip.get("fade_out", 0.0),
            "volume": clip.get("volume", 1.0), "speed": clip.get("speed", 1.0),
            "chroma": clip.get("chroma"), "audio_fx": clip.get("audio_fx", "None"),
            "rotation": (clip.get("transform") or {}).get("rotation"),
        })
        self.set_status("Copied clip attributes (look, transform, fades, volume, speed, effects)")

    def paste_attributes(self):
        clip = self.project.clip_by_id(self.selection)
        if clip is None:
            self.set_status("Select a clip to paste attributes onto")
            return
        if not self._attr_clipboard:
            self.set_status("No attributes copied yet — use Edit → Attribute Editing → Copy Attributes")
            return
        self.push_undo("Paste attributes")
        for k, v in self._attr_clipboard.items():
            if k == "rotation":
                continue
            clip[k] = copy.deepcopy(v)
        self.after_edit("Pasted clip attributes")

    def set_clip_speed(self, value):
        clip = self.project.clip_by_id(self.selection)
        if clip is None:
            self.set_status("Select a clip to change its speed")
            return
        try:
            v = float(str(value).replace("×", "").replace("x", "").strip())
        except Exception:
            return
        v = max(0.05, min(8.0, v))
        self.push_undo("Change clip speed")
        clip["speed"] = v
        self.after_edit(f"Set clip speed to {v:g}×")

    def trim_to_playhead(self, mode: str):
        proj = self.project
        clip = proj.clip_by_id(self.selection)
        if clip is None:
            self.set_status("Select a clip to trim")
            return
        t = self.playhead
        s = float(clip["start"]); d = float(clip["duration"]); e = s + d
        sp = float(clip.get("speed", 1.0) or 1.0)
        if mode == "start":
            delta = t - s
            if delta < 0.03 or d - delta < 0.08:
                self.set_status("Move the playhead inside the clip to trim its start")
                return
            self.push_undo("Trim clip start")
            clip["in"] = float(clip.get("in", 0.0)) + delta * sp
            clip["start"] = round(t, 3)
            clip["duration"] = round(d - delta, 3)
            self.after_edit(f"Trimmed clip start to {t:.2f}s")
        else:
            delta = e - t
            if delta < 0.03 or d - delta < 0.08:
                self.set_status("Move the playhead inside the clip to trim its end")
                return
            self.push_undo("Trim clip end")
            clip["duration"] = round(d - delta, 3)
            self.after_edit(f"Trimmed clip end to {t:.2f}s")

    def align_clip(self, where: str):
        clip = self.project.clip_by_id(self.selection)
        if clip is None or clip.get("type") == "text":
            self.set_status("Select a video/image clip to align in the frame")
            return
        tr = clip.setdefault("transform", new_transform())
        sc = float(tr.get("scale", 1.0) or 1.0)
        half = max(0.05, min(0.5, sc / 2.0))
        tr["x"] = {"left": round(half, 3), "center": 0.5, "right": round(1.0 - half, 3)}.get(where, 0.5)
        self.push_undo(f"Align clip {where}")
        self.after_edit(f"Aligned clip {where}")

    def advanced_text_editing(self):
        clip = self.project.clip_by_id(self.selection)
        if clip is not None and clip.get("type") == "text":
            self.inspector._switch_tab("Text")
            self.inspector.focus_text_content()
            self.set_status("Advanced Text Editing — style the selected text in the Inspector")
        else:
            self._add_default_title()
            self.set_status("Added a title — Advanced Text Editing is open in the Inspector")

    def goto_time(self):
        dur = self.project.timeline_duration()
        ans = simpledialog.askstring(
            "Go To Time",
            f"Timeline length {dur:.2f}s. Enter seconds (e.g. 12.5) or m:ss (e.g. 1:30):",
            parent=self.root)
        if ans is None:
            return
        ans = ans.strip()
        try:
            if ":" in ans:
                mm, ss = ans.split(":", 1)
                t = int(mm) * 60 + float(ss)
            else:
                t = float(ans)
        except Exception:
            self.set_status(f"Could not understand time “{ans}”")
            return
        self.seek(t)
        self.set_status(f"Playhead at {self.playhead:.2f}s")

    def toggle_loop_range(self):
        if self.loop_in is None:
            self.loop_in = round(float(self.playhead), 3)
            self.set_status(f"Loop In set at {self.loop_in:.2f}s — press again to set Out")
        elif self.loop_out is None and self.playhead > self.loop_in + 0.05:
            self.loop_out = round(float(self.playhead), 3)
            self.set_status(f"Looping {self.loop_in:.2f}s → {self.loop_out:.2f}s "
                            "(press Loop again to clear)")
            self.seek(self.loop_in, source="player")
        else:
            self.loop_in = None
            self.loop_out = None
            self.set_status("Loop range cleared")
        try:
            self.timeline.refresh()
        except Exception:
            pass

    def clear_loop_range(self):
        self.loop_in = None
        self.loop_out = None
        try:
            self.timeline.refresh()
        except Exception:
            pass
        self.set_status("Loop In/Out cleared")

    def toggle_safe_zones(self):
        self.show_safe = not self.show_safe
        try:
            self.preview._draw_overlays()
        except Exception:
            pass
        self.set_status("Safe zones " + ("shown (5% / 10% margins)" if self.show_safe else "hidden"))

    def set_guides(self, kind: str):
        if kind == "thirds":
            if self.guides_v:
                self.guides_v = []; self.guides_h = []
                self.set_status("Guides cleared")
            else:
                self.guides_v = [1/3, 2/3]; self.guides_h = [1/3, 2/3]
                self.set_status("Rule-of-thirds guides shown")
        elif kind == "center":
            if self.guides_v == [0.5]:
                self.guides_v = []; self.guides_h = []
                self.set_status("Guides cleared")
            else:
                self.guides_v = [0.5]; self.guides_h = [0.5]
                self.set_status("Center-cross guides shown")
        else:
            self.guides_v = []; self.guides_h = []
            self.set_status("Guides cleared")
        try:
            self.preview._draw_overlays()
        except Exception:
            pass

    def toggle_ruler(self):
        tl = self.timeline
        tl.show_ruler = not getattr(tl, "show_ruler", True)
        try:
            if hasattr(self, "_ruler_var"):
                self._ruler_var.set(bool(tl.show_ruler))
        except Exception:
            pass
        tl.refresh()
        self.set_status("Timeline ruler " + ("shown" if tl.show_ruler else "hidden"))

    def toggle_fullscreen(self):
        self._fullscreen = not getattr(self, "_fullscreen", False)
        try:
            self.root.attributes("-fullscreen", bool(self._fullscreen))
        except Exception as exc:
            self.set_status(f"Fullscreen unavailable: {exc}")
            self._fullscreen = False
            return
        self.set_status("Full screen — Alt+Enter to restore" if self._fullscreen else "Window restored")

    def stop_at_start(self):
        try:
            self.preview.stop_playback()
        except Exception:
            pass
        self.seek(0.0)
        self.set_status("Stopped at the start")

    def set_playback_quality(self, quality: str):
        q = str(quality or "Full")
        try:
            self._quality_var.set(q)
        except Exception:
            pass
        try:
            self.preview.set_quality(q)
        except Exception:
            pass
        self.set_status(f"Playback quality: {q}")

    def toggle_compare(self):
        clip = self.project.clip_by_id(self.selection)
        if clip is None or clip.get("type") == "text":
            self.set_status("Select a video/image clip to compare its colour before/after")
            return
        self.push_undo("Compare before/after")
        if "_cmp_effects" in clip:
            clip["effects"] = clip.pop("_cmp_effects")
            self.after_edit("Compare: colour ON")
        else:
            clip["_cmp_effects"] = copy.deepcopy(clip.get("effects") or {})
            clip["effects"] = new_effects()
            self.after_edit("Compare: showing the original (no colour look)")

    def open_project_settings(self):
        proj = self.project
        win = tk.Toplevel(self.root)
        win.title("Project Settings")
        win.configure(bg=COLORS["panel"])
        win.transient(self.root)
        win.resizable(False, False)
        tk.Label(win, text="Project Settings", bg=COLORS["panel"], fg=COLORS["text"],
                 font=("Segoe UI", 12, "bold")).pack(anchor="w", padx=16, pady=(12, 8))
        form = tk.Frame(win, bg=COLORS["panel"])
        form.pack(fill="x", padx=16)
        form.grid_columnconfigure(1, weight=1)
        vars_ = {}
        rows = [("Name", proj.name), ("Width (px)", str(proj.width)), ("Height (px)", str(proj.height)),
                ("Frame rate (fps)", f"{proj.fps:g}"), ("Sample rate (Hz)", str(proj.sample_rate))]
        for i, (label, val) in enumerate(rows):
            tk.Label(form, text=label, bg=COLORS["panel"], fg=COLORS["text"], anchor="w",
                     font=("Segoe UI", 9)).grid(row=i, column=0, sticky="w", pady=4, padx=(0, 10))
            v = tk.StringVar(value=val)
            vars_[label] = v
            ttk.Entry(form, textvariable=v, width=22).grid(row=i, column=1, sticky="ew", pady=4)

        def save():
            try:
                w = int(float(vars_["Width (px)"].get()))
                h = int(float(vars_["Height (px)"].get()))
                fps = float(vars_["Frame rate (fps)"].get())
                sr = int(float(vars_["Sample rate (Hz)"].get()))
                if not (16 <= w <= 3840 and 16 <= h <= 3840 and 1 <= fps <= 240 and 8000 <= sr <= 192000):
                    raise ValueError
            except Exception:
                messagebox.showwarning("Project Settings", "Check the values: width/height 16–3840, "
                                         "fps 1–240, sample rate 8000–192000.", parent=win)
                return
            self.push_undo("Project settings")
            p = self.project
            p.name = vars_["Name"].get().strip() or "Untitled"
            st = p.settings
            st["width"] = w - (w % 2); st["height"] = h - (h % 2)
            if abs(fps - round(fps)) < 1e-9:
                st["fps_num"] = int(round(fps)); st["fps_den"] = 1
            else:
                st["fps_num"] = int(round(fps * 1000)); st["fps_den"] = 1000
            st["sample_rate"] = sr
            win.destroy()
            self.after_edit("Project settings updated")
            self._update_title()

        btns = tk.Frame(win, bg=COLORS["panel"])
        btns.pack(fill="x", padx=16, pady=14)
        ttk.Button(btns, text="Cancel", command=win.destroy).pack(side="right", padx=(6, 0))
        ttk.Button(btns, text="Apply", style="Accent.TButton", command=save).pack(side="right")

    def _ensure_saved_file(self) -> Path | None:
        if self.project.dirty or self.current_path is None:
            if not self.save_project(save_as=self.current_path is None):
                return None
        return self.current_path

    def archive_project(self):
        import zipfile

        path = self._ensure_saved_file()
        if path is None:
            return
        ts = time.strftime("%Y%m%d_%H%M%S")
        out = EXPORTS_DIR / f"{_safe_filename(Path(path).stem)}_archive_{ts}.zip"
        try:
            EXPORTS_DIR.mkdir(parents=True, exist_ok=True)
            used: set[str] = set()
            with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
                z.write(path, arcname=Path(path).name)
                used.add(Path(path).name)
                for m in self.project.media.values():
                    mp = Path(str(m.get("path") or ""))
                    if not mp.is_file():
                        continue
                    arc = f"media/{mp.name}"
                    n = 1
                    base = arc
                    while arc in used:
                        n += 1
                        arc = base.replace(".", f"_{n}.", 1)
                    used.add(arc)
                    z.write(mp, arcname=arc)
        except Exception as exc:
            self.set_status(f"Archive failed: {exc}")
            return
        self.set_status(f"Project archive → {out}")

    def create_backup(self):
        import shutil

        path = self._ensure_saved_file()
        if path is None:
            return
        bdir = PROJECTS_DIR / "backups"
        bdir.mkdir(parents=True, exist_ok=True)
        out = bdir / f"{Path(path).stem}_{time.strftime('%Y%m%d_%H%M%S')}{Path(path).suffix}"
        try:
            shutil.copy2(path, out)
        except Exception as exc:
            self.set_status(f"Backup failed: {exc}")
            return
        self.set_status(f"Backup → {out}")

    def open_backups_folder(self):
        bdir = PROJECTS_DIR / "backups"
        bdir.mkdir(parents=True, exist_ok=True)
        try:
            os.startfile(str(bdir))  # noqa: S606
        except Exception as exc:
            self.set_status(f"Could not open backups folder: {exc}")

    def save_as_template(self, name: str | None = None):
        if name is None:
            name = simpledialog.askstring(
                "Save Project As Template",
                "Template name (it will appear under File → New Project → From Template):",
                parent=self.root)
        name = " ".join(str(name or "").split())
        if not name:
            return
        slug = _safe_filename(name)
        try:
            TEMPLATES_DIR.mkdir(parents=True, exist_ok=True)
            out = TEMPLATES_DIR / f"{slug}.evercut"
            out.write_text(json.dumps(self.snapshot_project(), indent=1, ensure_ascii=False),
                           encoding="utf-8")
        except Exception as exc:
            self.set_status(f"Could not save template: {exc}")
            return
        self.set_status(f"Template saved → {out} (File → New Project → From Template)")

    def new_from_template(self, name: str):
        if not self._confirm_leave():
            return
        try:
            from . import templates as templates_mod

            data = templates_mod.make_template(str(name))
            proj = Project(copy.deepcopy(data))
            proj.validate_and_fix()
        except Exception as exc:
            messagebox.showerror("Template failed", f"Could not build template “{name}”:\n{exc}",
                                 parent=self.root)
            self.set_status(f"Template failed: {exc}")
            return
        self.preview.stop_playback()
        self.project = proj
        self.current_path = None
        self.selection = None
        self.active_track_id = proj.tracks[0]["id"] if proj.tracks else None
        self.playhead = 0.0
        self.zoom = 40.0
        self.undo_stack.clear()
        self.redo_stack.clear()
        self._seed_media(self.project)
        self._project_replaced()
        self.set_status(f"New project from template “{name}”")

    def render_preview_now(self):
        if self.project.timeline_duration() <= 0.05:
            self.set_status("Timeline is empty — add clips before rendering a preview")
            return
        self.preview.invalidate(immediate=True)
        self.set_status("Rendering preview…")

    def delete_preview_cache(self):
        import shutil

        cache_dir = PREVIEW_CACHE.parent
        try:
            if cache_dir.is_dir():
                shutil.rmtree(cache_dir, ignore_errors=True)
                cache_dir.mkdir(parents=True, exist_ok=True)
        except Exception as exc:
            self.set_status(f"Could not clear preview cache: {exc}")
            return
        try:
            self.preview.refresh_project(initial=True)
        except Exception:
            pass
        self.set_status("Preview render files deleted")

    # ---- recording / proxies / export audio
    def is_recording(self) -> bool:
        return self._rec_proc is not None and self._rec_proc.poll() is None

    def start_screen_recording(self):
        if self.is_recording():
            self.set_status("Screen recording is already running — stop it from Record Media")
            return
        out_dir = PROJECTS_DIR / "recordings"
        out_dir.mkdir(parents=True, exist_ok=True)
        out = out_dir / f"screen_{time.strftime('%Y%m%d_%H%M%S')}.mp4"
        cmd = [config.FFMPEG, "-y", "-f", "gdigrab", "-framerate", "15", "-i", "desktop",
               "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
               str(out)]
        try:
            kwargs = {}
            if hasattr(subprocess, "CREATE_NO_WINDOW"):
                kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
            self._rec_proc = subprocess.Popen(cmd, stdin=subprocess.PIPE,
                                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                              **kwargs)
            self._rec_path = out
        except Exception as exc:
            self.set_status(f"Screen recording could not start: {exc}")
            return
        self.set_status(f"● Recording screen → {out.name} (stop it from File → Record Media)")

    def stop_screen_recording(self):
        if not self.is_recording():
            self._rec_proc = None
            self.set_status("No screen recording is running")
            return
        proc, out = self._rec_proc, self._rec_path
        self._rec_proc = None
        try:
            # graceful stop so ffmpeg finalizes the MP4 (moov atom)
            try:
                if proc.stdin is not None:
                    proc.stdin.write(b"q\n")
                    proc.stdin.flush()
            except Exception:
                pass
            proc.wait(timeout=6)
        except Exception:
            try:
                proc.terminate()
                proc.wait(timeout=5)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        try:
            size = out.stat().st_size if out else 0
        except Exception:
            size = 0
        if out is not None and size > 10240:
            self.set_status(f"Screen recording saved → {out} ({size // 1024} KB)")
        else:
            self.set_status("Screen recording finished but the file looks empty — check projects/recordings")

    def export_audio_wav(self, path: str | None = None):
        if self.project.timeline_duration() <= 0.05:
            self.set_status("Timeline is empty — add clips before exporting audio")
            return
        if path is None:
            path = filedialog.asksaveasfilename(
                parent=self.root, title="Export Audio (WAV)",
                initialdir=str(EXPORTS_DIR),
                initialfile=f"{_safe_filename(self.project.name)}.wav",
                defaultextension=".wav", filetypes=[("WAV audio", "*.wav")])
        if not path:
            return
        out = Path(path)

        def work():
            import shutil as _shutil

            render.render_preview(self.project)
            out.parent.mkdir(parents=True, exist_ok=True)
            tmpdir = CACHE_DIR / "tmp"
            tmpdir.mkdir(parents=True, exist_ok=True)
            src_copy = tmpdir / f"export_src_{time.strftime('%H%M%S')}.mp4"
            try:
                _shutil.copy2(PREVIEW_CACHE, src_copy)
                src = src_copy
            except Exception:
                src = PREVIEW_CACHE
            try:
                cmd = [config.FFMPEG, "-y", "-loglevel", "error", "-i", str(src),
                       "-vn", "-c:a", "pcm_s16le", str(out)]
                r = subprocess.run(cmd, capture_output=True, timeout=300)
                if not out.is_file():
                    # Silent timeline (preview has no audio stream): export
                    # matching silence so the WAV always has timeline length.
                    dur = max(0.1, float(self.project.timeline_duration()))
                    cmd2 = [config.FFMPEG, "-y", "-loglevel", "error",
                            "-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=48000",
                            "-t", f"{dur:.3f}", "-c:a", "pcm_s16le", str(out)]
                    r = subprocess.run(cmd2, capture_output=True, timeout=300)
                if r.returncode != 0 or not out.is_file():
                    raise RuntimeError(((r.stderr or b"").decode("utf-8", "replace") or "ffmpeg failed")[:200])
            finally:
                try:
                    if src_copy.is_file():
                        src_copy.unlink()
                except Exception:
                    pass
            return str(out)

        self._run_background("Export audio", work,
                             lambda p: self.set_status(f"Audio exported → {p}"))

    def create_proxy(self):
        vids = [m for m in self.project.media.values()
                if m.get("type") in ("video", "image") and m.get("path")]
        if not vids:
            self.set_status("No media in the bin to make proxies from")
            return
        proxy_dir = CACHE_DIR / "proxies"

        def work():
            proxy_dir.mkdir(parents=True, exist_ok=True)
            made = []
            for m in vids:
                src = Path(m["path"])
                dst = proxy_dir / f"{src.stem}_proxy.mp4"
                if dst.is_file() and dst.stat().st_size > 10240:
                    continue
                tmp = proxy_dir / (dst.name + ".part.mp4")
                cmd = [config.FFMPEG, "-y", "-loglevel", "error", "-i", str(src),
                       "-vf", "scale=854:-2", "-c:v", "libx264", "-preset", "veryfast",
                       "-crf", "28", "-an", str(tmp)]
                r = subprocess.run(cmd, capture_output=True, timeout=900)
                if r.returncode == 0 and tmp.is_file():
                    os.replace(tmp, dst)
                    made.append(dst.name)
                else:
                    try:
                        tmp.unlink()
                    except Exception:
                        pass
            return made

        def done(made):
            self.set_status(f"Proxy files ready in .cache/proxies ({len(made)} created) — "
                            "play the timeline for smooth scrubbing on long clips")

        self._run_background("Create proxy files", work, done)

    def create_multicam(self):
        vids = [m for m in self.project.media.values() if m.get("type") == "video"]
        if len(vids) < 2:
            self.set_status("Multi-camera needs at least two videos in the Media Bin — import another angle first")
            return
        c1 = self.add_media_to_timeline(vids[0], at=self.playhead)
        if c1 is None:
            return
        track = self._first_unlocked("overlay") or self.project.add_overlay_track()
        c2 = self.add_media_to_timeline(vids[1], track_id=track["id"], at=self.playhead)
        if c2 is not None:
            c2["transform"] = new_transform(scale=0.35, x=0.82, y=0.78)
            self.selection = c2["id"]
            self.after_edit("Multi-camera clip (second angle as picture-in-picture)")
        self.set_status("Multi-camera clip created — angle 2 sits in the corner; drag/resize it in the Inspector")

    def auto_reframe(self):
        self.push_undo("Auto Reframe 9:16")
        st = self.project.settings
        st["width"] = 720
        st["height"] = 1280
        self.after_edit("Auto Reframe — project reframed to 9:16 vertical (720×1280)")

    def vocal_remove_selected(self):
        clip = self.project.clip_by_id(self.selection)
        if clip is None:
            self.set_status("Select a clip with music/speech to remove its centre vocal")
            return
        self.push_undo("AI Vocal Remover")
        clip["audio_fx"] = "Vocal Remove"
        self.after_edit("AI Vocal Remover applied (centre-channel cancellation)")

    def auto_synchronize(self):
        proj = self.project
        sel = proj.clip_by_id(self.selection)
        if sel is None:
            self.set_status("Select the clip to synchronize")
            return

        def media_of(c):
            return proj.media_info(c.get("media_id")) or {}

        sel_media = media_of(sel)
        if not (sel_media.get("has_audio") or sel_media.get("type") == "audio"):
            self.set_status("The selected clip has no audio to synchronize — pick a clip with sound")
            return
        ref = None
        for tr in proj.tracks:
            for c in proj.sorted_clips(tr):
                if c["id"] == sel["id"]:
                    continue
                mm = media_of(c)
                if mm.get("has_audio") or mm.get("type") == "audio":
                    ref = c
                    break
            if ref is not None:
                break
        if ref is None:
            self.set_status("No second clip with audio found to sync against")
            return
        ref_media = media_of(ref)

        def work():
            from .ai import tools

            shift = tools.envelope_offset(ref_media.get("path", ""), sel_media.get("path", ""))
            return shift

        def done(shift):
            proj2 = self.project
            tgt = proj2.clip_by_id(sel["id"])
            refc = proj2.clip_by_id(ref["id"])
            if tgt is None or refc is None:
                self.set_status("Clips changed while synchronizing — try again")
                return
            f = proj2.find_clip(tgt["id"])
            if not f:
                return
            track = f[0]
            ref_speed = float(refc.get("speed", 1.0) or 1.0)
            tgt_speed = float(tgt.get("speed", 1.0) or 1.0)
            t_ref0 = float(refc["start"]) - float(refc.get("in", 0.0)) / ref_speed
            desired = t_ref0 + (float(tgt.get("in", 0.0)) - float(shift)) / tgt_speed
            desired = max(0.0, desired)
            new_start = proj2.find_free_start(track, desired, float(tgt["duration"]),
                                              ignore_id=tgt["id"])
            self.push_undo("Auto Synchronization")
            tgt["start"] = round(float(new_start), 3)
            self.after_edit(f"Auto Synchronization — shifted clip by {shift:+.2f}s to match the reference audio")

        self._run_background("Auto Synchronization", work, done)

    def show_scopes(self):
        proj = self.project
        at = None
        for tr in proj.tracks:
            if tr.get("kind") == "audio":
                continue
            for c in proj.sorted_clips(tr):
                s = float(c["start"]); d = float(c["duration"])
                if s <= self.playhead < s + d and c.get("type") == "media":
                    at = c
                    break
            if at is not None:
                break
        if at is None:
            self.set_status("Video Scopes needs a video/image clip under the playhead")
            return
        media = proj.media_info(at.get("media_id")) or {}
        src = media.get("path") or ""
        if not src or not Path(src).is_file():
            self.set_status("That clip's media file is missing")
            return
        t_src = float(at.get("in", 0.0)) + (self.playhead - float(at["start"])) * float(at.get("speed", 1.0) or 1.0)

        win = tk.Toplevel(self.root)
        win.title("Video Scopes")
        win.configure(bg=COLORS["panel"])
        win.transient(self.root)
        tk.Label(win, text="Video Scopes — waveform (top) · RGB parade (bottom)",
                 bg=COLORS["panel"], fg=COLORS["text"], font=("Segoe UI", 11, "bold")).pack(anchor="w", padx=14, pady=(10, 2))
        wave_cv = tk.Canvas(win, width=520, height=140, bg="#0b0c10", highlightthickness=1,
                            highlightbackground=COLORS["border"])
        wave_cv.pack(padx=14, pady=4)
        par_cv = tk.Canvas(win, width=520, height=140, bg="#0b0c10", highlightthickness=1,
                           highlightbackground=COLORS["border"])
        par_cv.pack(padx=14, pady=4)
        foot = tk.Frame(win, bg=COLORS["panel"])
        foot.pack(fill="x", padx=14, pady=(2, 12))
        lbl = tk.Label(foot, text=media.get("name", "frame"), bg=COLORS["panel"],
                       fg=COLORS["muted"], font=("Segoe UI", 8))
        lbl.pack(side="left")

        def draw(arr):
            import numpy as _np

            def clear(cv):
                cv.delete("all")
                cv.create_line(0, 70, 520, 70, fill="#2e3138")
                cv.create_line(260, 0, 260, 140, fill="#23262d")

            luma = (0.299 * arr[:, :, 0] + 0.587 * arr[:, :, 1] + 0.114 * arr[:, :, 2])
            col = luma.mean(axis=0)
            clear(wave_cv)
            for x in range(160):
                v = float(col[x]) / 255.0
                wave_cv.create_rectangle(x * 3.25, 140 - v * 138, x * 3.25 + 2.4, 140,
                                         fill="#45b7f0", outline="")
            clear(par_cv)
            for ch, colr in enumerate(("#ff5f6d", "#7fe07f", "#5fc3ff")):
                cc = arr[:, :, ch].mean(axis=0)
                xoff = ch * 173
                for xi in range(160):
                    v = float(cc[xi]) / 255.0
                    par_cv.create_rectangle(xoff + xi * 1.05, 140 - v * 138,
                                            xoff + xi * 1.05 + 0.9, 140, fill=colr, outline="")
            lbl.configure(text=f"{media.get('name', 'frame')} @ {t_src:.2f}s · "
                               f"luma avg {float(luma.mean()):.0f} · max {float(luma.max()):.0f} · min {float(luma.min()):.0f}")

        def work():
            cmd = [config.FFMPEG, "-loglevel", "error", "-ss", f"{max(0.0, t_src):.3f}",
                   "-i", str(src), "-frames:v", "1", "-vf", "scale=160:90",
                   "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"]
            r = subprocess.run(cmd, capture_output=True, timeout=60)
            if r.returncode != 0 or len(r.stdout) < 160 * 90 * 3:
                raise RuntimeError("Could not grab a frame for scopes")
            import numpy as _np

            return _np.frombuffer(r.stdout[:160 * 90 * 3], dtype=_np.uint8).reshape(90, 160, 3)

        def done(arr):
            try:
                if win.winfo_exists():
                    draw(arr)
            except Exception:
                pass

        ttk.Button(foot, text="Refresh", command=lambda: self._run_background("Video Scopes", work, done)).pack(side="right")
        ttk.Button(foot, text="Close", command=win.destroy).pack(side="right", padx=(0, 6))
        self._run_background("Video Scopes", work, done)

    def return_to_startup(self):
        self.new_project()

    def connect_ai_agents(self):
        """Connect AI agents for automation — opens the MCP connection dialog."""
        self.open_mcp()

    def _clamp_playhead(self):
        dur = self.project.timeline_duration()
        if self.playhead > dur + 0.001:
            self.playhead = max(0.0, dur)

    def select_neighbor_clip(self, direction: int):
        proj = self.project
        track = proj.track(self.active_track_id) or (proj.tracks[0] if proj.tracks else None)
        clips = proj.sorted_clips(track) if track is not None else []
        if not clips:
            clips = sorted((c for t in proj.tracks for c in t["clips"]),
                           key=lambda c: (float(c["start"]), float(c["duration"])))
        if not clips:
            return
        cur_idx = next((i for i, c in enumerate(clips) if c["id"] == self.selection), None)
        if cur_idx is None:
            nxt = next((c for c in clips if float(c["start"]) >= self.playhead - 0.001), clips[-1])
            target = nxt
        else:
            idx = max(0, min(len(clips) - 1, cur_idx + direction))
            target = clips[idx]
        self.select_clip(target["id"])
        if not self.preview.playing:
            self.seek(float(target["start"]))

    def jump_edit_point(self, direction: int):
        proj = self.project
        pts = {0.0, round(proj.timeline_duration(), 3)}
        for t in proj.tracks:
            for c in t["clips"]:
                pts.add(round(float(c["start"]), 3))
                pts.add(round(float(c["start"]) + float(c["duration"]), 3))
        cur = self.playhead
        if direction > 0:
            cands = [p for p in pts if p > cur + 0.02]
            target = min(cands) if cands else max(pts)
        else:
            cands = [p for p in pts if p < cur - 0.02]
            target = max(cands) if cands else 0.0
        if self.preview.playing:
            self.preview.stop_playback()
        self.seek(target)
        self.set_status(f"Edit point {target:.2f}s")

    def focus_inspector_for(self, clip: dict):
        self.select_clip(clip["id"])
        media = self.project.media_info(clip.get("media_id")) or {}
        if clip.get("type") == "text":
            self.inspector._switch_tab("Text")
            self.inspector.focus_text_content()
        elif media.get("type") == "audio":
            self.inspector._switch_tab("Audio")
        else:
            self.inspector._switch_tab("Video")

    def on_clip_double(self, clip: dict):
        self.focus_inspector_for(clip)

    # ------------------------------------------------------ clip operations
    def split_selected(self):
        proj = self.project
        clip = proj.clip_by_id(self.selection)
        if clip is None:
            self.set_status("Select a clip to split at the playhead")
            return
        t = self.playhead
        s, e = float(clip["start"]), float(clip["start"]) + float(clip["duration"])
        if not (s + 0.03 < t < e - 0.03):
            self.set_status("Move the playhead inside the selected clip to split it")
            return
        self.push_undo("Split clip")
        if proj.split_clip(clip["id"], t):
            self.after_edit(f"Split clip at {t:.2f}s")
        else:
            self.discard_last_undo()
            self.set_status("Could not split the clip here")

    def delete_selected(self, ripple: bool = False):
        proj = self.project
        multi = [cid for cid in list(getattr(self, "selection_set", set())) if proj.clip_by_id(cid)]
        if len(multi) >= 2:
            multi.sort(key=lambda cid: float(proj.clip_by_id(cid)["start"]), reverse=True)
            self.push_undo("Batch ripple delete" if ripple else "Batch delete")
            for cid in multi:
                if ripple:
                    proj.ripple_delete(cid)
                else:
                    proj.remove_clip(cid)
            self.selection_set = set()
            self.selection = None
            self._clamp_playhead()
            self.after_edit(f"{'Ripple deleted' if ripple else 'Deleted'} {len(multi)} selected clips")
            return
        clip = proj.clip_by_id(self.selection)
        if clip is None:
            self.set_status("Select a clip to delete")
            return
        self.push_undo("Ripple delete" if ripple else "Delete clip")
        if ripple:
            proj.ripple_delete(clip["id"])
        else:
            proj.remove_clip(clip["id"])
        self.selection = None
        self._clamp_playhead()
        self.after_edit("Ripple deleted clip" if ripple else "Deleted clip")

    def close_gap_selected(self):
        proj = self.project
        clip = proj.clip_by_id(self.selection)
        if clip is None:
            self.set_status("Select a clip to close the gap before it")
            return
        if float(clip["start"]) <= 0.005:
            self.set_status("The selected clip already starts at 0:00")
            return
        self.push_undo("Close gap")
        gap = proj.close_gap(clip["id"])
        if gap <= 0.002:
            self.discard_last_undo()
            self.set_status("No gap before the selected clip")
            return
        self.after_edit(f"Closed a {gap:.2f}s gap")

    def duplicate_selected(self):
        proj = self.project
        multi = [cid for cid in list(getattr(self, "selection_set", set())) if proj.clip_by_id(cid)]
        if len(multi) >= 2:
            multi.sort(key=lambda cid: float(proj.clip_by_id(cid)["start"]))
            self.push_undo("Batch duplicate")
            last_id = self.selection
            for cid in multi:
                f0 = proj.find_clip(cid)
                src = proj.clip_by_id(cid)
                if not f0 or src is None:
                    continue
                tr0 = f0[0]
                dur0 = float(src["duration"])
                start0 = proj.find_free_start(tr0, float(src["start"]) + dur0, dur0)
                nc = copy.deepcopy(src)
                nc["id"] = new_id("c")
                nc["start"] = start0
                nc["transition_out"] = None
                proj.add_clip(tr0, nc)
                last_id = nc["id"]
            self.selection_set = set()
            self.selection = last_id
            self.after_edit(f"Duplicated {len(multi)} selected clips")
            return
        clip = proj.clip_by_id(self.selection)
        if clip is None:
            self.set_status("Select a clip to duplicate")
            return
        f = proj.find_clip(clip["id"])
        track = f[0]
        dur = float(clip["duration"])
        start = proj.find_free_start(track, float(clip["start"]) + dur, dur)
        self.push_undo("Duplicate clip")
        new_clip = copy.deepcopy(clip)
        new_clip["id"] = new_id("c")
        new_clip["start"] = start
        new_clip["transition_out"] = None
        proj.add_clip(track, new_clip)
        self.selection = new_clip["id"]
        self.active_track_id = track["id"]
        self.after_edit("Duplicated clip")

    def copy_selected(self):
        clip = self.project.clip_by_id(self.selection)
        if clip is None:
            self.set_status("Select a clip to copy")
            return
        self.clipboard = copy.deepcopy(clip)
        self.set_status(f"Copied clip ({float(clip['duration']):.2f}s)")

    def cut_selected(self):
        clip = self.project.clip_by_id(self.selection)
        if clip is None:
            self.set_status("Select a clip to cut")
            return
        self.clipboard = copy.deepcopy(clip)
        self.delete_selected(ripple=False)
        self.set_status("Cut clip to clipboard")

    def paste_at_playhead(self):
        if not self.clipboard:
            self.set_status("Clipboard is empty")
            return
        proj = self.project
        clip = copy.deepcopy(self.clipboard)
        clip["id"] = new_id("c")
        clip["transition_out"] = None
        if clip.get("type") != "text" and clip.get("media_id") not in proj.media:
            self.set_status("Pasted clip's source media is not in this project's media bin")
            return
        kinds = proj.compatible_kinds(clip)
        track = proj.track(self.active_track_id) or None
        if track is not None and (track["kind"] not in kinds or track.get("locked")):
            track = None
        self.push_undo("Paste clip")
        if track is None:
            cands = [t for t in proj.tracks if t["kind"] in kinds and not t.get("locked")]
            if cands:
                track = cands[0]
            elif "text" in kinds:
                track = proj.add_text_track()
            elif "audio" in kinds:
                track = proj.add_audio_track()
            else:
                track = proj.add_overlay_track()
        dur = float(clip["duration"])
        clip["start"] = proj.find_free_start(track, self.playhead, dur)
        proj.add_clip(track, clip)
        self.selection = clip["id"]
        self.active_track_id = track["id"]
        self.after_edit(f"Pasted clip at {float(clip['start']):.2f}s")

    # -------------------------------------------------------------- markers
    def add_marker(self):
        self.add_marker_at(self.playhead)

    def add_marker_at(self, t: float):
        proj = self.project
        dur = proj.timeline_duration()
        t = max(0.0, min(float(t), dur if dur > 0 else float(t)))
        t = round(t, 3)
        markers = proj.data.setdefault("markers", [])
        for mk in markers:
            if abs(float(mk.get("t", 0.0)) - t) < 0.04:
                self.set_status("A marker already exists here — double-click it in the ruler to rename")
                return
        self.push_undo("Add marker")
        used = {str(m.get("label")) for m in markers}
        idx = len(markers) + 1
        while f"M{idx}" in used:
            idx += 1
        markers.append({"t": t, "label": f"M{idx}"})
        self.after_edit(f"Added marker M{idx} at {t:.2f}s", invalidate=False, refresh=("timeline",))

    def rename_marker(self, idx: int):
        markers = self.project.data.get("markers", []) or []
        if not (0 <= idx < len(markers)):
            return
        cur = str(markers[idx].get("label", f"M{idx + 1}"))
        val = simpledialog.askstring("Rename Marker", "Marker label:", initialvalue=cur, parent=self.root)
        if val is None:
            return
        val = val.strip()[:24] or cur
        if val == cur:
            return
        self.push_undo("Rename marker")
        markers[idx]["label"] = val
        self.after_edit("Renamed marker", invalidate=False, refresh=("timeline",))

    def clear_markers(self):
        markers = self.project.data.get("markers") or []
        if not markers:
            self.set_status("No markers to clear")
            return
        self.push_undo("Clear markers")
        self.project.data["markers"] = []
        self.after_edit("Cleared all markers", invalidate=False, refresh=("timeline",))

    # --------------------------------------------------------------- tracks
    def add_track(self, kind: str = "overlay") -> dict:
        proj = self.project
        self.push_undo("Add track")
        if kind == "text":
            tr = proj.add_text_track()
        elif kind == "audio":
            tr = proj.add_audio_track()
        else:
            tr = proj.add_overlay_track()
        self.active_track_id = tr["id"]
        self.after_edit(f"Added track “{tr['name']}”", invalidate=False)
        return tr

    def delete_track(self, track_id: str):
        proj = self.project
        tr = proj.track(track_id)
        if tr is None:
            return
        if tr["kind"] == "video":
            self.set_status("The main video track cannot be deleted")
            return
        self.push_undo("Delete track")
        if self.selection and any(c["id"] == self.selection for c in tr["clips"]):
            self.selection = None
        proj.tracks.remove(tr)
        if self.active_track_id == track_id:
            self.active_track_id = proj.tracks[0]["id"] if proj.tracks else None
        self._clamp_playhead()
        self.after_edit(f"Deleted track “{tr['name']}”")

    def toggle_track_flag(self, track_id: str, flag: str):
        tr = self.project.track(track_id)
        if tr is None or flag not in ("hidden", "muted", "locked"):
            return
        if flag == "hidden" and tr["kind"] == "audio":
            flag = "muted"
        self.push_undo("Track change")
        tr[flag] = not bool(tr.get(flag))
        what = {"hidden": "visibility", "muted": "mute", "locked": "lock"}[flag]
        onoff = "on" if tr[flag] else "off"
        self.after_edit(f"{tr['name']}: {what} {onoff}", invalidate=(flag != "locked"))

    # ---------------------------------------------------------- transitions
    def transition_pair(self, clip: dict | None):
        """Return (owner, next_clip) for the transition touching `clip`.

        A clip with an adjacent clip after it owns the transition at its tail.
        Otherwise, if an adjacent clip precedes it, that clip owns the transition.
        """
        proj = self.project
        if clip is None:
            return None, None
        f = proj.find_clip(clip["id"])
        if not f:
            return None, None
        tr = f[0]
        nxt = proj.adjacent_next(tr, clip)
        if nxt is not None:
            return clip, nxt
        prevs = [c for c in tr["clips"] if c["id"] != clip["id"]
                 and abs((float(c["start"]) + float(c["duration"])) - float(clip["start"])) < 0.06]
        if prevs:
            owner = max(prevs, key=lambda c: float(c["start"]) + float(c["duration"]))
            return owner, clip
        return clip, None

    def apply_transition(self, name: str, clip_id: str | None = None) -> bool:
        proj = self.project
        clip = proj.clip_by_id(clip_id or self.selection)
        if clip is None:
            self.set_status("Select a clip in the timeline first, then click a transition")
            return False
        media = proj.media_info(clip.get("media_id")) or {}
        if clip.get("type") != "text" and media.get("type") == "audio":
            self.set_status("Transitions apply to video, image and text clips — not audio clips")
            return False
        owner, nxt = self.transition_pair(clip)
        if owner is None or nxt is None:
            self.set_status("Place another clip directly after this clip on the same track to add a transition")
            return False
        md = max(0.12, min(2.0, float(owner["duration"]) * 0.9, float(nxt["duration"]) * 0.9))
        prev = owner.get("transition_out")
        if isinstance(prev, dict) and prev.get("name"):
            D = float(prev.get("duration", 0.8) or 0.8)
        else:
            D = 0.8
        D = round(max(0.12, min(D, md)), 2)
        self.push_undo("Apply transition")
        owner["transition_out"] = {"name": name, "duration": D}
        self.selection = owner["id"]
        self.after_edit(f"Applied transition “{name}” ({D:.2f}s)")
        return True

    def remove_transition(self):
        proj = self.project
        clip = proj.clip_by_id(self.selection)
        if clip is None:
            return
        owner, nxt = self.transition_pair(clip)
        if owner is None or not isinstance(owner.get("transition_out"), dict):
            self.set_status("No transition attached to the selected clip")
            return
        self.push_undo("Remove transition")
        owner["transition_out"] = None
        self.selection = owner["id"]
        self.after_edit("Removed transition")

    def apply_look(self, name: str) -> bool:
        proj = self.project
        clip = proj.clip_by_id(self.selection)
        if clip is None:
            self.set_status("Select a video or image clip first, then click a look")
            return False
        if clip.get("type") == "text":
            self.set_status("Looks apply to video and image clips — style text in the Text tab")
            return False
        lk = catalog.LOOK_BY_NAME.get(name)
        if not lk:
            return False
        self.push_undo(f"Applied look: {name}")
        e = clip["effects"]
        for k, v in lk["params"].items():
            if k != "look":
                e[k] = v
        e["lut"] = lk.get("lut")
        e["look"] = name
        self.after_edit(f"Applied look “{name}”")
        return True

    # ------------------------------------------------------------ importing
    def import_media_dialog(self):
        init = Path.home() / "Videos"
        if not init.is_dir():
            init = Path.home()
        paths = filedialog.askopenfilenames(parent=self.root, title="Import Media", initialdir=str(init),
                                             filetypes=MEDIA_FILETYPES)
        if paths:
            self.import_paths(list(paths))

    def import_folder_dialog(self):
        d = filedialog.askdirectory(parent=self.root, title="Import Folder (media files, non-recursive)")
        if not d:
            return
        try:
            files = sorted(p for p in Path(d).iterdir() if p.is_file() and p.suffix.lower() in IMPORT_EXTS)
        except Exception as exc:
            self.set_status(f"Could not read folder: {exc}")
            return
        if not files:
            self.set_status("No supported media files found in that folder")
            return
        self.import_paths([str(p) for p in files[:80]])

    def import_paths(self, paths: list[str]):
        proj = self.project
        existing = {str(Path(m.get("path", "")).resolve()) for m in proj.media.values() if m.get("path")}
        new_paths = [p for p in paths if str(Path(p).resolve()) not in existing]
        if not new_paths:
            self.set_status("Those files are already in the media bin")
            self.library.set_tab("Media")
            return
        self.push_undo("Import media")
        added = render.import_media(proj, new_paths)
        if not added:
            self.discard_last_undo()
            self.set_status("No importable media found in selection")
            return
        if self.library.tab != "Media":
            self.after_edit(f"Imported {len(added)} item(s)", invalidate=False, refresh=("inspector",))
            self.library.search_var.set("")
            self.library.set_tab("Media")
        else:
            self.after_edit(f"Imported {len(added)} media item(s)", invalidate=False, refresh=("library", "inspector"))

    # ----------------------------------------------------- adding to timeline
    def _first_unlocked(self, *kinds) -> dict | None:
        for kind in kinds:
            for t in self.project.tracks:
                if t["kind"] == kind and not t.get("locked"):
                    return t
        return None

    def add_media_to_timeline(self, media: dict, track_id: str | None = None, at: float | None = None):
        proj = self.project
        mtype = media.get("type", "video")
        start = self.playhead if at is None else float(at)
        dur = render.media_duration_guess(media)
        kinds = ("audio",) if mtype == "audio" else ("video", "overlay")
        if not media.get("path") or not Path(media["path"]).is_file():
            self.set_status("That media file is missing on disk")
            return None
        if mtype == "audio":
            track = None
            if track_id:
                t = proj.track(track_id)
                if t is not None and t["kind"] == "audio" and not t.get("locked"):
                    track = t
            if track is None:
                track = self._first_unlocked("audio")
        else:
            track = None
            if track_id:
                t = proj.track(track_id)
                if t is not None and t["kind"] in kinds and not t.get("locked"):
                    track = t
            if track is None:
                # keep consecutive adds on the main video track
                track = self._first_unlocked("video", "overlay")
        if track is None:
            self.set_status("No unlocked track is available for this media")
            return None
        if not track_id and mtype != "audio":
            main = next((t for t in proj.tracks if t["kind"] == "video" and not t.get("locked")), None)
            if main is not None:
                track = main
        self.push_undo("Add clip")
        free = proj.find_free_start(track, start, dur)
        clip = proj.make_clip_for_media(media, free, duration=dur)
        if mtype == "image" and track["kind"] == "overlay":
            clip["transform"] = new_transform(scale=0.5)
        proj.add_clip(track, clip)
        self.selection = clip["id"]
        self.active_track_id = track["id"]
        self.after_edit(f"Added “{media.get('name', 'clip')}” at {free:.2f}s")
        return clip

    def add_title(self, title: dict, track_id: str | None = None, at: float | None = None):
        proj = self.project
        start = self.playhead if at is None else float(at)
        track = proj.track(track_id) if track_id else None
        if track is not None and (track["kind"] != "text" or track.get("locked")):
            track = None
        if track is None:
            track = self._first_unlocked("text")
        self.push_undo("Add title")
        if track is None:
            track = proj.add_text_track()
        dur = 3.5
        free = proj.find_free_start(track, start, dur)
        clip = proj.make_text_clip(free, dur, text=dict(title["text"]))
        proj.add_clip(track, clip)
        self.selection = clip["id"]
        self.active_track_id = track["id"]
        self.inspector._focus_text = True
        self.after_edit(f"Added title “{title['name']}”")
        return clip

    def add_sticker(self, sticker: dict, at: float | None = None):
        proj = self.project
        path = catalog.asset_path(sticker["file"])
        if not path.is_file():
            self.set_status("Sticker file is missing — run asset generation")
            return None
        start = self.playhead if at is None else float(at)
        existing = next((m for m in proj.media.values()
                         if str(Path(m.get("path", "")).resolve()) == str(path.resolve())), None)
        self.push_undo("Add sticker")
        media = existing
        if media is None:
            added = render.import_media(proj, [path])
            media = added[0] if added else None
        if media is None:
            self.discard_last_undo()
            self.set_status("Could not import the sticker image")
            return None
        track = self._first_unlocked("overlay")
        if track is None:
            track = proj.add_overlay_track()
        dur = 3.0
        free = proj.find_free_start(track, start, dur)
        clip = proj.make_clip_for_media(media, free, duration=dur,
                                        transform=new_transform(scale=0.35, x=0.5, y=0.5))
        clip["fade_in"] = 0.25
        clip["fade_out"] = 0.25
        proj.add_clip(track, clip)
        self.selection = clip["id"]
        self.active_track_id = track["id"]
        self.after_edit(f"Added sticker “{sticker['name']}” at {free:.2f}s")
        return clip

    

    # ------------------------------------------------------- motion graphics
    def show_motion_preset(self, preset_name: str):
        """Add a keyframe-animated text overlay using a motion preset."""
        proj = self.project
        key = str(preset_name or "").lower().replace("motion_preset_", "")
        if key not in MOTION_PRESETS:
            self.set_status(f"Unknown motion preset: {preset_name}")
            return None
        preset = MOTION_PRESETS[key]
        track = self._first_unlocked("text")
        if track is None:
            track = proj.add_text_track()
        start = self.playhead
        dur = 5.0
        free = proj.find_free_start(track, start, dur)
        kf: dict = {}
        for prop, pts in (preset.get("default_kf") or {}).items():
            try:
                if prop == "position":
                    # catalog uses -1..1 across the screen; project uses 0..1 with 0.5 centre
                    kf["x"] = [[float(t), round(0.5 + 0.55 * float(v), 3)] for t, v in pts]
                elif prop in ("x", "y", "scale", "rotation", "opacity"):
                    kf[prop] = [[float(t), float(v)] for t, v in pts]
            except Exception:
                continue
        self.push_undo("Add motion graphic")
        text = {
            "content": preset.get("description", key.title()),
            "font": "Segoe UI", "size": 44, "color": "#ffffff", "bold": True,
            "align": "center", "x": 0.5, "y": 0.5, "shadow": True,
            "box": False, "box_color": "#101418", "box_opacity": 0.55,
            "outline": 0, "outline_color": "#000000", "animation": "None",
        }
        clip = proj.make_text_clip(free, dur, text=text, keyframes=(kf or None))
        clip["motion_preset"] = key
        if key == "spin":
            clip["transform"] = new_transform(scale=0.8)
        proj.add_clip(track, clip)
        self.selection = clip["id"]
        self.active_track_id = track["id"]
        self.after_edit(f"Added motion graphic: {key.title()}")
        return clip

    def add_sound(self, sound: dict, at: float | None = None):
        proj = self.project
        path = catalog.asset_path(sound["file"])
        if not path.is_file():
            self.set_status("Audio asset is missing — run asset generation")
            return None
        start = self.playhead if at is None else float(at)
        existing = next((m for m in proj.media.values()
                         if str(Path(m.get("path", "")).resolve()) == str(path.resolve())), None)
        self.push_undo("Add audio")
        media = existing
        if media is None:
            added = render.import_media(proj, [path])
            media = added[0] if added else None
        if media is None:
            self.discard_last_undo()
            self.set_status("Could not import the audio file")
            return None
        dur = float(media.get("duration") or sound.get("dur") or 2.0)
        is_music = sound.get("cat") == "Music"
        audio_tracks = [t for t in proj.tracks if t["kind"] == "audio" and not t.get("locked")]
        audio_tracks.sort(key=lambda t: 0 if (("music" in t["name"].lower()) == is_music) else 1)
        track = None
        for t in audio_tracks:
            if not proj.overlaps(t, start, dur):
                track = t
                break
        if track is None:
            if audio_tracks:
                track = audio_tracks[0]
                start = proj.find_free_start(track, start, dur)
            else:
                track = proj.add_audio_track()
        clip = proj.make_clip_for_media(media, start, duration=dur)
        if is_music:
            clip["volume"] = 0.7
            clip["fade_out"] = round(min(1.0, dur / 3.0), 3)
        proj.add_clip(track, clip)
        self.selection = clip["id"]
        self.active_track_id = track["id"]
        self.after_edit(f"Added audio “{sound['name']}” at {start:.2f}s")
        return clip
