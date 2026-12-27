"""Left media library panel — Filmora-style: icon tab strip, project tree, import zone, grids."""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from .. import catalog, render, settings as settings_mod
from ..ai import creative
from ..config import COLORS
from ..motion import MOTION_PRESETS
from .icons import _hide_tip, _show_tip
from .theme import ScrollFrame

TABS = [
    ("Media", "▤"),
    ("Audio", "♫"),
    ("Titles", "T"),
    ("Transitions", "⇄"),
    ("Effects", "✦"),
    ("Stickers", "★"),
    ("Motion", "◈"),
]
# Backwards-compatible alias (older code imported RAIL)
RAIL = TABS

TAB_HINTS = {
    "Media": "Import footage, then click a thumbnail to select it or double-click to add it at the playhead.",
    "Audio": "Royalty-free built-in music and sound effects — double-click to add at the playhead. Or generate AI music above.",
    "Titles": "Styled text presets — click to select, double-click to add at the playhead. Or describe an AI title above.",
    "Transitions": "Select a clip that has another clip right after it, then click a transition to apply it.",
    "Effects": "Select a video or image clip, then click a look to apply it.",
    "Stickers": "Overlay graphics — double-click a sticker to add it at the playhead.",
    "Motion": "Animated keyframe presets — click Add to place a motion title at the playhead.",
}
TAB_TITLES = {
    "Media": "Project Media",
    "Audio": "Audio",
    "Titles": "Titles",
    "Transitions": "Transitions",
    "Effects": "Effects",
    "Stickers": "Stickers",
    "Motion": "Motion Graphics",
}

TREE_BG = "#16171a"
TREE_ACTIVE_BG = "#22262c"
IMPORT_BG = "#1e2025"


class LibraryPanel(tk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent, bg=COLORS["panel"], width=486)
        self.grid_propagate(False)
        self.pack_propagate(False)
        self.app = app
        self.root = app.root
        self.tab = "Media"
        self.cat = "All"
        self._imgs: list[tk.PhotoImage] = []
        self._selected: dict | None = None
        self._cards: list[tuple[str, str, tk.Widget]] = []
        self._tab_btns: dict[str, tk.Button] = {}
        self._tab_marks: dict[str, tk.Frame] = {}
        self.search_var = tk.StringVar()
        self._search_job = None
        self._sticker_limit = 60
        self._ai_entries: dict[str, tk.Entry] = {}
        self._ai_placeholders: dict[str, str] = {}
        _vm = settings_mod.get("general", "view_mode", "auto")
        self.view_mode: str | None = _vm if _vm in ("grid", "list") else None
        self._view_btns: dict[str, ttk.Button] = {}
        self._build_ui()
        self.rebuild()

    # ------------------------------------------------------------------ UI
    def _build_ui(self):
        # ---- horizontal icon tab strip (Media / Audio / Titles / ...)
        self.tabs_bar = tk.Frame(self, bg=COLORS["header"], height=58)
        self.tabs_bar.pack(fill="x")
        self.tabs_bar.pack_propagate(False)
        for name, glyph in TABS:
            wrap = tk.Frame(self.tabs_bar, bg=COLORS["header"])
            wrap.pack(side="left", fill="y", padx=(3, 0))
            b = tk.Button(wrap, text=f"{glyph}\n{name}", justify="center", bd=0, relief="flat",
                          bg=COLORS["header"], fg=COLORS["muted"], activebackground=COLORS["panel2"],
                          activeforeground=COLORS["text"], font=("Segoe UI", 8), cursor="hand2",
                          padx=7, pady=2, highlightthickness=0, command=lambda n=name: self.set_tab(n))
            b.pack(side="top", fill="both", expand=True)
            mark = tk.Frame(wrap, bg=COLORS["header"], height=2)
            mark.pack(side="bottom", fill="x", padx=3)
            self._tab_btns[name] = b
            self._tab_marks[name] = mark
        tk.Frame(self, bg=COLORS["border"], height=1).pack(fill="x")

        # ---- body: tree sidebar | content
        body = tk.Frame(self, bg=COLORS["panel"])
        body.pack(fill="both", expand=True)

        self.tree = tk.Frame(body, bg=TREE_BG, width=162)
        self.tree.pack(side="left", fill="y")
        self.tree.pack_propagate(False)
        tk.Frame(body, bg=COLORS["border"], width=1).pack(side="left", fill="y")

        self.main = tk.Frame(body, bg=COLORS["panel"])
        self.main.pack(side="left", fill="both", expand=True)

        head = tk.Frame(self.main, bg=COLORS["panel"])
        head.pack(fill="x", padx=9, pady=(7, 2))
        self.title_lbl = tk.Label(head, text="Media", bg=COLORS["panel"], fg=COLORS["text"],
                                  font=("Segoe UI", 10, "bold"))
        self.title_lbl.pack(side="left")
        self.count_lbl = tk.Label(head, text="", bg=COLORS["panel"], fg=COLORS["muted"],
                                  font=("Segoe UI", 8))
        self.count_lbl.pack(side="right")
        # ---- thumbnail-grid / list view toggle
        vframe = tk.Frame(head, bg=COLORS["panel"])
        vframe.pack(side="right", padx=(0, 6))
        for mode, glyph, tip in (("grid", "▦", "Thumbnail grid view for every tab"),
                                 ("list", "☰", "List view for every tab"),
                                 ("auto", "A", "Auto view (per-tab default)")):
            b = ttk.Button(vframe, text=glyph, style="Pill.TButton", width=3,
                           command=lambda m=mode: self.set_view_mode(m))
            b.pack(side="left", padx=1)
            b.bind("<Enter>", lambda _e, t=tip, w=b: _show_tip(w, t))
            b.bind("<Leave>", lambda _e: _hide_tip())
            self._view_btns[mode] = b

        srow = tk.Frame(self.main, bg=COLORS["panel"])
        srow.pack(fill="x", padx=8, pady=(2, 4))
        self.search_box = tk.Entry(srow, textvariable=self.search_var, bg=COLORS["panel2"],
                                   fg=COLORS["text"], insertbackground=COLORS["text"],
                                   relief="flat", highlightthickness=1,
                                   highlightbackground=COLORS["border"],
                                   highlightcolor=COLORS["accent"], font=("Segoe UI", 9))
        self.search_box.pack(fill="x", ipady=4)
        self.search_var.trace_add("write", self._on_search)

        self.chips = tk.Frame(self.main, bg=COLORS["panel"])

        # footer (hint + Add button) is reserved BEFORE the expanding scroll area
        self.foot = tk.Frame(self.main, bg="#191a1d", highlightthickness=1,
                             highlightbackground="#2c3038")
        self.hint_lbl = tk.Label(self.foot, text="", bg="#191a1d", fg=COLORS["muted"], anchor="w",
                                 justify="left", wraplength=320, font=("Segoe UI", 8))
        self.hint_lbl.pack(fill="x", padx=9, pady=(6, 3))
        self.add_btn = ttk.Button(self.foot, text="＋  Add Selected to Timeline", style="Accent.TButton",
                                  command=self._add_selected)
        self.add_btn.pack(fill="x", padx=8, pady=(0, 7))

        self.scroll = ScrollFrame(self.main, bg=COLORS["panel"])
        self.scroll.pack(fill="both", expand=True)

    # --------------------------------------------------------------- events
    def _effective_mode(self, tab: str | None = None) -> str:
        if self.view_mode in ("grid", "list"):
            return self.view_mode
        return {"Media": "grid", "Audio": "list", "Titles": "list", "Transitions": "grid",
                "Effects": "grid", "Stickers": "grid", "Motion": "list"}.get(tab or self.tab, "grid")

    def set_view_mode(self, mode: str):
        self.view_mode = None if mode == "auto" else mode
        try:
            settings_mod.update("general", view_mode=mode)
        except Exception:
            pass
        self.rebuild()
        self.app.set_status(
            {"grid": "Library: thumbnail grid view",
             "list": "Library: list view",
             "auto": "Library: auto view (per-tab default)"}.get(mode, "Library view"))

    def _paint_view_btns(self):
        cur = self.view_mode or "auto"
        for mode, b in getattr(self, "_view_btns", {}).items():
            try:
                b.configure(style=("Active.Pill.TButton" if mode == cur else "Pill.TButton"))
            except Exception:
                pass

    def _on_search(self, *_a):
        if self._search_job is not None:
            try:
                self.root.after_cancel(self._search_job)
            except Exception:
                pass
        self._search_job = self.root.after(160, self._apply_search)

    def _apply_search(self):
        self._search_job = None
        self._sticker_limit = 60
        self.rebuild()

    def set_tab(self, name: str):
        if name == self.tab:
            return
        if name not in TAB_TITLES:
            return
        self.tab = name
        self.cat = "All"
        self._selected = None
        self._sticker_limit = 60
        self.rebuild()

    def on_project_changed(self):
        self.rebuild()

    def category_reset(self):
        self.cat = "All"

    def on_selection_changed(self):
        if self.tab in ("Transitions", "Effects"):
            self.rebuild()

    def _set_chips(self, cats: list[str]):
        for w in self.chips.winfo_children():
            w.destroy()
        if not cats or len(cats) <= 2:
            return
        for c in cats:
            active = (c == self.cat)
            b = ttk.Button(self.chips, text=c, style=("Active.Pill.TButton" if active else "Pill.TButton"),
                           command=lambda cc=c: self._pick_cat(cc))
            b.pack(side="left", padx=2, pady=2)

    def _pick_cat(self, c: str):
        self.cat = c
        self._sticker_limit = 60
        self.rebuild()

    def _set_hint(self, text: str, can_add: bool = False):
        self.hint_lbl.configure(text=text)
        self.add_btn.configure(state=("normal" if can_add else "disabled"))

    def _add_selected(self):
        sel = self._selected
        if not sel:
            return
        kind, item = sel["kind"], sel["item"]
        if kind == "media":
            self.app.add_media_to_timeline(item)
        elif kind == "sound":
            self.app.add_sound(item)
        elif kind == "title":
            self.app.add_title(item)
        elif kind == "sticker":
            self.app.add_sticker(item)

    def _select(self, kind: str, item: dict, widget: tk.Widget, hint: str):
        for _k, _n, w in self._cards:
            try:
                w.configure(highlightbackground=COLORS["border"], highlightcolor=COLORS["border"])
            except Exception:
                pass
        self._selected = {"kind": kind, "item": item}
        try:
            widget.configure(highlightbackground=COLORS["select"], highlightcolor=COLORS["select"])
        except Exception:
            pass
        self._set_hint(hint, can_add=True)

    def _find_dup(self, kind: str, name: str):
        """Return existing card widget for highlight matching (transitions/effects)."""
        for k, n, w in self._cards:
            if k == kind and n == name:
                return w
        return None

    # ------------------------------------------------------------ tree side
    def _tree_header(self, text: str):
        tk.Label(self.tree, text=text.upper(), bg=TREE_BG, fg="#6f7683", font=("Segoe UI", 7, "bold"),
                 anchor="w").pack(fill="x", padx=10, pady=(8, 3))

    def _tree_row(self, glyph: str, text: str, active: bool = False, command=None,
                  indent: int = 0, count: int | None = None, bold: bool = False):
        bg = TREE_ACTIVE_BG if active else TREE_BG
        row = tk.Frame(self.tree, bg=bg, cursor="hand2")
        row.pack(fill="x", pady=0)
        if active:
            tk.Frame(row, bg=COLORS["accent"], width=3).pack(side="left", fill="y")
        fg = COLORS["accent"] if active else ("#d3d7de" if bold else "#aeb4bf")
        lbl = tk.Label(row, text=f"{glyph}  {text}" if glyph else text, bg=bg, fg=fg,
                       font=("Segoe UI", 8, "bold" if (active or bold) else "normal"),
                       anchor="w", padx=8 + indent * 12, pady=3)
        lbl.pack(side="left", fill="x", expand=True)
        if count is not None:
            tk.Label(row, text=str(count), bg=bg, fg="#6f7683", font=("Segoe UI", 7)).pack(
                side="right", padx=(0, 8))

        def click(_e=None):
            if command is not None:
                try:
                    command()
                except Exception as exc:
                    self.app.set_status(f"Library: {exc}")
            return "break"

        for w in (row, lbl):
            w.bind("<Button-1>", click)
        for ch in row.winfo_children():
            ch.bind("<Button-1>", click)
        return row

    def _unavailable(self, what: str):
        self.app.set_status(f"“{what}” is not available in this offline build — use local Project Media instead.")

    # ------------------------------------------------------------- AI bars
    def _ai_bar(self, inner, key: str, label: str, placeholder: str, btn_text: str, command):
        """A prompt row (✦ label + entry + action button) pinned at a tab's top."""
        bar = tk.Frame(inner, bg="#0c2233", highlightthickness=1, highlightbackground="#1e6ea8",
                       highlightcolor="#1e6ea8")
        bar.pack(fill="x", padx=8, pady=(8, 3))
        tk.Label(bar, text=f"✦ {label}", bg="#0c2233", fg=COLORS["accent"],
                 font=("Segoe UI", 8, "bold")).pack(side="left", padx=(8, 6), pady=6)
        ph = placeholder or ""
        self._ai_placeholders[key] = ph
        e = tk.Entry(bar, bg=COLORS["panel2"], fg=COLORS["muted"], insertbackground=COLORS["text"],
                     relief="flat", highlightthickness=0, font=("Segoe UI", 9), width=8)
        e.pack(side="left", fill="x", expand=True, ipady=3)
        if ph:
            e.insert(0, ph)
        self._ai_entries[key] = e

        def _focus_in(_ev=None):
            if e.get() == ph:
                e.delete(0, "end")
                e.configure(fg=COLORS["text"])

        def _focus_out(_ev=None):
            if not e.get().strip():
                if ph:
                    e.insert(0, ph)
                e.configure(fg=COLORS["muted"])

        e.bind("<FocusIn>", _focus_in)
        e.bind("<FocusOut>", _focus_out)
        e.bind("<Return>", lambda _ev: command(self._ai_text(key)))
        tk.Button(bar, text=btn_text, command=lambda: command(self._ai_text(key)),
                  bg=COLORS["accent"], fg=COLORS["accent_ink"], activebackground=COLORS["accent_hover"],
                  activeforeground=COLORS["accent_ink"], bd=0, relief="flat",
                  font=("Segoe UI", 8, "bold"), padx=9, pady=4, cursor="hand2",
                  highlightthickness=0).pack(side="left", padx=(6, 7), pady=4)
        return e

    def _ai_text(self, key: str) -> str:
        e = self._ai_entries.get(key)
        if e is None:
            return ""
        try:
            v = e.get().strip()
        except Exception:
            return ""
        return "" if v == self._ai_placeholders.get(key, "") else v

    def focus_ai(self, key: str | None = None):
        defaults = {"Titles": "title", "Audio": "music", "Transitions": "transition",
                    "Effects": "effect", "Media": "stock", "Motion": "motion", "Stickers": "stockimg"}
        e = self._ai_entries.get(key or defaults.get(self.tab, ""))
        if e is not None:
            try:
                e.focus_set()
                e.selection_range(0, "end")
            except Exception:
                pass

    def _import_and_add(self, path_str: str, label: str):
        app = self.app
        try:
            app.import_paths([str(path_str)])
        except Exception as exc:
            app.set_status(f"{label}: import failed — {exc}")
            return
        media = None
        try:
            from pathlib import Path as _P

            target = str(_P(path_str).resolve())
            for m in app.project.media.values():
                if str(_P(m.get("path", "")).resolve()) == target:
                    media = m
                    break
        except Exception:
            media = None
        if media is None:
            app.set_status(f"{label}: saved to {path_str} — find it in the Media Bin.")
            return
        app.add_media_to_timeline(media, at=app.playhead)

    def _ai_music(self, text: str):
        prompt = " ".join(str(text or "").split()) or "chill background music"
        self.app._run_background(
            "AI Music", lambda: str(creative.generate_music(prompt, seconds=16.0)),
            lambda p: self._import_and_add(p, f"AI Music “{prompt[:28]}”"))

    def _ai_sfx(self, text: str):
        prompt = " ".join(str(text or "").split()) or "whoosh"
        self.app._run_background(
            "AI Sound FX", lambda: str(creative.generate_sfx(prompt)),
            lambda p: self._import_and_add(p, f"AI Sound FX “{prompt[:28]}”"))

    def _ai_title(self, text: str):
        prompt = " ".join(str(text or "").split())
        if not prompt:
            self.app.set_status("✦ AI Title — describe a style first, e.g. “neon gaming LEVEL UP”.")
            self.focus_ai("title")
            return
        self.app._run_background("AI Title", lambda: creative.generate_title(prompt),
                                 lambda t: self.app.add_title(t))

    def _ai_transition(self, text: str):
        prompt = " ".join(str(text or "").split())
        if not prompt:
            self.app.set_status("✦ AI Transition — describe the cut, e.g. “fast zoom party beat”.")
            self.focus_ai("transition")
            return
        name, reason = creative.pick_transition(prompt)
        if self.app.apply_transition(name):
            self.app.set_status(f"✦ AI Transition — {reason} Applied “{name}”.")

    def _ai_effect(self, text: str):
        prompt = " ".join(str(text or "").split())
        if not prompt:
            self.app.set_status("✦ AI Effect — describe the mood, e.g. “warm sunny summer”.")
            self.focus_ai("effect")
            return
        name, reason = creative.pick_effect(prompt)
        if self.app.apply_look(name):
            self.app.set_status(f"✦ AI Effect — {reason} Applied “{name}”.")

    def _ai_stock(self, text: str, kind: str):
        q = " ".join(str(text or "").split())
        if not q:
            self.app.open_online_store(kind, "")
            return
        self.app._run_background(
            "AI Stock Search", lambda: creative.suggest_stock_query(q),
            lambda qq: self.app.open_online_store(kind, qq or q))

    def _build_tree(self):
        for w in self.tree.winfo_children():
            w.destroy()
        tab = self.tab
        if tab == "Media":
            self._tree_header("Project Media")
            self._tree_row("▾", "Folder", active=(self.cat == "All"), bold=True,
                           command=lambda: self._pick_cat("All"))
            self._tree_row("▤", "Local Media", active=True, indent=1,
                           command=lambda: self._pick_cat("All"))
            self._tree_row("✦", "Online Store", indent=1, bold=True,
                           command=lambda: self.app.open_online_store("image"))
            for label in ("Smart Media Bin", "Global Media", "Editing Presets",
                          "Influence Kit", "Media Analysis Results"):
                self._tree_row("▸", label, indent=1, command=lambda l=label: self._unavailable(l))
            tk.Frame(self.tree, bg="#24272d", height=1).pack(fill="x", padx=10, pady=5)
            n_media = sum(1 for m in self.app.project.media.values() if m.get("type") != "audio")
            tk.Label(self.tree, text=f"{n_media} media item{'s' if n_media != 1 else ''}",
                     bg=TREE_BG, fg="#6f7683", font=("Segoe UI", 7), anchor="w").pack(fill="x", padx=10)
            return
        if tab == "Motion":
            self._tree_header("Presets")
            for key in MOTION_PRESETS:
                self._tree_row("◈", str(key).title(), bold=True,
                               command=lambda k=key: self.app.show_motion_preset(k))
            return

        if tab == "Audio":
            all_items, cats, field = catalog.SOUNDS, catalog.SOUND_CATS, "cat"
        elif tab == "Titles":
            all_items, cats, field = catalog.TITLES, catalog.TITLE_CATS, "cat"
        elif tab == "Transitions":
            all_items, cats, field = catalog.TRANSITIONS, catalog.TRANSITION_CATS, "cat"
        elif tab == "Effects":
            all_items, cats, field = catalog.LOOKS, catalog.LOOK_CATS, "cat"
        else:  # Stickers
            all_items, cats, field = catalog.STICKERS, ["All", "Stickers"], "cat"

        self._tree_header(TAB_TITLES.get(tab, tab))
        all_lbl = {"Audio": "All Sounds", "Titles": "All Titles", "Transitions": "All Transitions",
                   "Effects": "All Effects", "Stickers": "All Stickers"}.get(tab, "All")
        self._tree_row("▤" if self.cat == "All" else "▸", all_lbl, active=(self.cat == "All"),
                       bold=True, count=len(all_items), command=lambda: self._pick_cat("All"))
        for c in cats:
            if c == "All":
                continue
            cnt = sum(1 for it in all_items if it.get(field) == c)
            self._tree_row("▸" if self.cat != c else "▤", c, active=(self.cat == c), indent=1,
                           count=cnt, command=lambda cc=c: self._pick_cat(cc))

    # -------------------------------------------------------------- rebuild
    def rebuild(self):
        self._cards = []
        self._imgs = []
        for name, _glyph in TABS:
            active = name == self.tab
            try:
                self._tab_btns[name].configure(
                    bg=("#23262c" if active else COLORS["header"]),
                    fg=(COLORS["accent"] if active else COLORS["muted"]),
                    font=("Segoe UI", 8, "bold" if active else "normal"),
                )
                self._tab_marks[name].configure(bg=(COLORS["accent"] if active else COLORS["header"]))
            except Exception:
                pass
        self.title_lbl.configure(text=TAB_TITLES.get(self.tab, self.tab))
        self.count_lbl.configure(text="")
        self._paint_view_btns()
        self.chips.pack_forget()
        for w in self.scroll.inner.winfo_children():
            w.destroy()
        self.scroll.scroll_top()
        self._selected = None
        self._build_tree()
        self._set_hint(TAB_HINTS.get(self.tab, ""), can_add=False)
        builder = getattr(self, f"_build_{self.tab.lower()}", None)
        if builder is not None:
            builder()
        # footer only for collection tabs that support "Add Selected"
        self.foot.pack_forget()
        if self.tab not in ("Media", "Motion"):
            self.foot.pack(side="bottom", fill="x", before=self.scroll)
        # keep category chips above the scroll area
        if self.chips.winfo_children():
            self.chips.pack(fill="x", padx=6, pady=(0, 2), before=self.scroll)
        try:
            self.scroll.inner.update_idletasks()
            self.scroll._on_inner()
        except Exception:
            pass

    def _q(self) -> str:
        try:
            return self.search_var.get().strip().lower()
        except Exception:
            return ""

    def _filter(self, items: list[dict], key: str = "name") -> list[dict]:
        q = self._q()
        if not q:
            return list(items)
        return [it for it in items if q in str(it.get(key, "")).lower()]

    def _count(self, n: int):
        self.count_lbl.configure(text=f"{n} item{'s' if n != 1 else ''}")

    # ---------------------------------------------------------------- Media
    def _text_to_video(self):
        try:
            self.app.open_text_to_video()
        except Exception as exc:
            self.app.set_status(f"Text to Video: {exc}")

    def _record_screen(self):
        self.app.set_status("Screen recording is not bundled — record with Windows Game Bar (Win+G), then click Import.")

    def _import_zone(self, inner):
        zone = tk.Frame(inner, bg=IMPORT_BG, highlightthickness=1, highlightbackground="#343943",
                        highlightcolor=COLORS["accent"])
        zone.pack(fill="x", padx=8, pady=(8, 4))
        bar = tk.Frame(zone, bg=IMPORT_BG)
        bar.pack(fill="x", padx=10, pady=(10, 5))
        imp = tk.Button(bar, text="＋  Import", command=self.app.import_media_dialog,
                        bg=COLORS["accent"], fg=COLORS["accent_ink"],
                        activebackground=COLORS["accent_hover"], activeforeground=COLORS["accent_ink"],
                        bd=0, relief="flat", font=("Segoe UI", 9, "bold"), padx=15, pady=5,
                        cursor="hand2", highlightthickness=0)
        imp.pack(side="left")
        for text, cmd in (("Text to Video", self._text_to_video),
                          ("Online Store", lambda: self.app.open_online_store("video", ""))):
            tk.Button(bar, text=text, command=cmd, bg=COLORS["button"], fg=COLORS["text"],
                      activebackground=COLORS["button_hover"], activeforeground="#ffffff",
                      bd=0, relief="flat", font=("Segoe UI", 8), padx=8, pady=5,
                      cursor="hand2", highlightthickness=0).pack(side="left", padx=(6, 0))
        sub = tk.Label(zone, text="Drag and drop media here, or click Import.\n"
                                  "MP4, MOV, MKV, AVI, WEBM, PNG, JPG, WAV, MP3",
                       bg=IMPORT_BG, fg=COLORS["muted"], justify="left", wraplength=268,
                       font=("Segoe UI", 8))
        sub.pack(fill="x", padx=10, pady=(0, 10))
        for w in (zone, sub):
            w.bind("<Button-1>", lambda _e: self.app.import_media_dialog())

    def _build_media(self):
        self._set_chips([])
        inner = self.scroll.inner
        self._import_zone(inner)
        self._ai_bar(inner, "stock", "AI Stock Video",
                     "Describe footage — city night aerial, ocean waves…",
                     "Search Store", lambda t: self._ai_stock(t, "video"))
        media = [m for m in self.app.project.media.values() if m.get("type") != "audio"]
        media.sort(key=lambda m: (0 if "samples" in str(m.get("path", "")).lower() else 1,
                                  m.get("name", "")))
        media = self._filter(media)
        self._count(len(media))
        tk.Label(inner, text=f"Local Media  ·  {len(media)} item{'s' if len(media) != 1 else ''}",
                 bg=COLORS["panel"], fg=COLORS["muted"], font=("Segoe UI", 8, "bold"),
                 anchor="w").pack(fill="x", padx=10, pady=(8, 2))
        if self._effective_mode("Media") == "list":
            self._build_media_list(inner, media)
            return
        if not media:
            tk.Label(inner, text="No media yet.\nClick “＋ Import” to add videos, images or audio.",
                     bg=COLORS["panel"], fg=COLORS["muted"], justify="center",
                     font=("Segoe UI", 9)).pack(pady=22)
            return
        grid = tk.Frame(inner, bg=COLORS["panel"])
        grid.pack(fill="x", padx=5, pady=2)
        for i, m in enumerate(media):
            card = self._media_card(grid, m)
            card.grid(row=i // 3, column=i % 3, padx=3, pady=3, sticky="n")

    def _build_media_list(self, inner, media: list[dict]):
        """List view: small thumbnail + name/meta rows."""
        if not media:
            tk.Label(inner, text="No media yet.\nClick “＋ Import” to add videos, images or audio.",
                     bg=COLORS["panel"], fg=COLORS["muted"], justify="center",
                     font=("Segoe UI", 9)).pack(pady=22)
            return
        for m in media:
            row = tk.Frame(inner, bg=COLORS["panel2"], highlightthickness=1,
                           highlightbackground=COLORS["border"], highlightcolor=COLORS["border"])
            row.pack(fill="x", padx=7, pady=3)
            img = None
            tp = render.ensure_thumbnail(m)
            if tp is not None:
                try:
                    raw = tk.PhotoImage(file=str(tp))
                    factor = max(1, int(max(raw.width(), raw.height()) / 40))
                    img = raw.subsample(factor, factor) if factor > 1 else raw
                    self._imgs.append(img)
                except Exception:
                    img = None
            tk.Label(row, bg="#101114", image=(img if img else ""), text=("" if img else "▤"),
                     fg=COLORS["muted"], font=("Segoe UI", 14), width=6, height=2).pack(
                         side="left", padx=(6, 8), pady=4)
            mid = tk.Frame(row, bg=COLORS["panel2"])
            mid.pack(side="left", fill="x", expand=True)
            nm = m.get("name", "clip")
            tk.Label(mid, text=nm if len(nm) <= 30 else nm[:29] + "…", bg=COLORS["panel2"],
                     fg=COLORS["text"], anchor="w", font=("Segoe UI", 9, "bold")).pack(fill="x", anchor="w")
            if m.get("type") == "image":
                sub = "image"
            else:
                sub = f"{m.get('duration', 0):.1f}s · {m.get('width', 0)}×{m.get('height', 0)}"
            tk.Label(mid, text=sub, bg=COLORS["panel2"], fg=COLORS["muted"], anchor="w",
                     font=("Segoe UI", 7)).pack(fill="x", anchor="w")
            plus = tk.Label(row, text="＋", bg=COLORS["button"], fg=COLORS["text"],
                            font=("Segoe UI", 11, "bold"), width=2, cursor="hand2")
            plus.pack(side="right", padx=6)

            def click(_m=m, _row=row):
                self._select("media", _m, _row, f"{_m['name']} — {render.media_duration_guess(_m):.1f}s clip at the playhead")

            def dbl(_m=m):
                self.app.add_media_to_timeline(_m)

            def add_click(_e, _m=m):
                self.app.add_media_to_timeline(_m)
                return "break"

            self._bind_card(row, click, dbl)
            plus.bind("<Button-1>", add_click)
            self._cards.append(("media", m["id"], row))

    def _media_card(self, parent, m: dict) -> tk.Frame:
        existing = next((w for w in parent.winfo_children()
                         if isinstance(w, tk.Frame) and getattr(w, "_media_id", None) == m["id"]), None)
        if existing is not None:
            return existing
        card = tk.Frame(parent, bg=COLORS["panel2"], width=90, height=104, highlightthickness=1,
                        highlightbackground=COLORS["border"], highlightcolor=COLORS["border"])
        card.pack_propagate(False)
        card.grid_propagate(False)
        card._media_id = m["id"]  # type: ignore[attr-defined]
        tp = render.ensure_thumbnail(m)
        img = None
        if tp is not None:
            try:
                raw = tk.PhotoImage(file=str(tp))
                img = raw.subsample(2, 2)
                self._imgs.append(img)
            except Exception:
                img = None
        thumb = tk.Label(card, bg="#101114", image=(img if img else ""),
                         text=("" if img else "▤"), fg=COLORS["muted"], font=("Segoe UI", 18),
                         height=2)
        thumb.pack(fill="x", pady=(3, 1))
        name = m.get("name", "clip")
        stem = name.rsplit(".", 1)[0] if "." in name else name
        if len(stem) > 13:
            stem = stem[:12] + "…"
        tk.Label(card, text=stem, bg=COLORS["panel2"], fg=COLORS["text"],
                 font=("Segoe UI", 8, "bold")).pack()
        if m.get("type") == "image":
            sub = "image"
        else:
            sub = f"{m.get('duration', 0):.1f}s · {m.get('width', 0)}×{m.get('height', 0)}"
        tk.Label(card, text=sub, bg=COLORS["panel2"], fg=COLORS["muted"],
                 font=("Segoe UI", 7)).pack()

        def click(_e=None):
            self._select("media", m, card, f"{m['name']} — {render.media_duration_guess(m):.1f}s clip at the playhead")

        def dbl(_e=None):
            self.app.add_media_to_timeline(m)

        self._bind_card(card, click, dbl)
        self._cards.append(("media", m["id"], card))
        return card

    def _bind_card(self, widget: tk.Widget, click, dbl=None):
        widget.bind("<Button-1>", lambda e: click(), add="+")
        if dbl is not None:
            widget.bind("<Double-Button-1>", lambda e: dbl(), add="+")
        widget.configure(cursor="hand2")
        for ch in widget.winfo_children():
            self._bind_card(ch, click, dbl)

    # ---------------------------------------------------------------- Audio
    def _build_audio_grid(self, inner, items: list[dict]):
        """Thumbnail-card view for sounds (big glyph tile + name + duration)."""
        if not items:
            tk.Label(inner, text="No sounds match your search.", bg=COLORS["panel"],
                     fg=COLORS["muted"], font=("Segoe UI", 9)).pack(pady=20)
            return
        grid = tk.Frame(inner, bg=COLORS["panel"])
        grid.pack(fill="x", padx=5, pady=4)
        for c in range(3):
            grid.grid_columnconfigure(c, weight=1, uniform="audio")
        for i, s in enumerate(items):
            card = tk.Frame(grid, bg=COLORS["panel2"], highlightthickness=1,
                            highlightbackground=COLORS["border"], highlightcolor=COLORS["border"])
            card.grid(row=i // 3, column=i % 3, padx=3, pady=3, sticky="nsew")
            tk.Label(card, text=match_glyph(s), bg="#122f45", fg=COLORS["accent"],
                     font=("Segoe UI Symbol", 22), height=2).pack(fill="x", padx=6, pady=(6, 2))
            nm = s["name"]
            tk.Label(card, text=(nm if len(nm) <= 13 else nm[:12] + "…"), bg=COLORS["panel2"],
                     fg=COLORS["text"], font=("Segoe UI", 8, "bold")).pack(pady=(0, 1))
            tk.Label(card, text=f"{s['cat']} · {s['dur']:.2f}s", bg=COLORS["panel2"],
                     fg=COLORS["muted"], font=("Segoe UI", 7)).pack(pady=(0, 6))

            def click(_s=s, _c=card):
                self._select("sound", _s, _c,
                             f"{_s['name']} · {_s['dur']:.2f}s — adds to an audio track at the playhead")

            def dbl(_s=s):
                self.app.add_sound(_s)

            self._bind_card(card, click, dbl)
            self._cards.append(("sound", s["file"], card))

    def _build_audio(self):
        self._set_chips(catalog.SOUND_CATS)
        items = catalog.SOUNDS if self.cat == "All" else [s for s in catalog.SOUNDS if s["cat"] == self.cat]
        items = self._filter(items)
        self._count(len(items))
        inner = self.scroll.inner
        self._ai_bar(inner, "music", "AI Music",
                     "Mood or genre — upbeat lofi, epic cinematic…",
                     "Generate", self._ai_music)
        self._ai_bar(inner, "sfx", "AI Sound FX",
                     "whoosh, pop, click, ding…",
                     "Generate FX", self._ai_sfx)
        tk.Button(inner, text="♪  Online Store — royalty-free music & audio",
                  command=lambda: self.app.open_online_store("audio", ""),
                  bg=COLORS["button"], fg=COLORS["accent"], activebackground=COLORS["button_hover"],
                  activeforeground=COLORS["accent"], bd=0, relief="flat", font=("Segoe UI", 8),
                  padx=8, pady=4, cursor="hand2", highlightthickness=0).pack(fill="x", padx=8, pady=(1, 3))
        if self._effective_mode("Audio") == "grid":
            self._build_audio_grid(inner, items)
            return
        for s in items:
            row = tk.Frame(inner, bg=COLORS["panel2"], highlightthickness=1,
                           highlightbackground=COLORS["border"], highlightcolor=COLORS["border"])
            row.pack(fill="x", padx=7, pady=3)
            ic = tk.Label(row, text=match_glyph(s), bg="#122f45", fg=COLORS["accent"], width=3,
                          height=1, font=("Segoe UI Symbol", 12))
            ic.pack(side="left", padx=(6, 7), pady=6)
            mid = tk.Frame(row, bg=COLORS["panel2"])
            mid.pack(side="left", fill="x", expand=True)
            tk.Label(mid, text=s["name"], bg=COLORS["panel2"], fg=COLORS["text"], anchor="w",
                     font=("Segoe UI", 9, "bold")).pack(fill="x", anchor="w")
            tk.Label(mid, text=f"{s['cat']} · {s['dur']:.2f}s", bg=COLORS["panel2"],
                     fg=COLORS["muted"], anchor="w", font=("Segoe UI", 7)).pack(fill="x", anchor="w")
            plus = tk.Label(row, text="＋", bg=COLORS["button"], fg=COLORS["text"],
                            font=("Segoe UI", 11, "bold"), width=2, cursor="hand2")
            plus.pack(side="right", padx=6)

            def click(_s=s, _row=row):
                self._select("sound", _s, _row,
                             f"{_s['name']} · {_s['dur']:.2f}s — adds to an audio track at the playhead")

            def dbl(_s=s):
                self.app.add_sound(_s)

            def add_click(e, _s=s):
                self.app.add_sound(_s)
                return "break"

            self._bind_card(row, click, dbl)
            plus.bind("<Button-1>", add_click)
            self._cards.append(("sound", s["file"], row))

    # --------------------------------------------------------------- Titles
    def _build_titles(self):
        self._set_chips(catalog.TITLE_CATS)
        items = catalog.TITLES if self.cat == "All" else [t for t in catalog.TITLES if t["cat"] == self.cat]
        items = self._filter(items)
        self._count(len(items))
        inner = self.scroll.inner
        self._ai_bar(inner, "title", "AI Title / Text",
                     "neon gaming title LEVEL UP · cinematic opening…",
                     "Create Title", self._ai_title)
        use_grid = self._effective_mode("Titles") == "grid"
        tgrid = None
        if use_grid:
            tgrid = tk.Frame(inner, bg=COLORS["panel"])
            tgrid.pack(fill="x", padx=5, pady=4)
            tgrid.grid_columnconfigure(0, weight=1, uniform="titles")
            tgrid.grid_columnconfigure(1, weight=1, uniform="titles")
        for ti, t in enumerate(items):
            txt = t.get("text") or {}
            card = tk.Frame(tgrid if use_grid else inner, bg=COLORS["panel2"], highlightthickness=1,
                            highlightbackground=COLORS["border"], highlightcolor=COLORS["border"])
            if use_grid:
                card.grid(row=ti // 2, column=ti % 2, padx=3, pady=3, sticky="nsew")
            else:
                card.pack(fill="x", padx=7, pady=3)
            size = int(txt.get("size", 48) or 48)
            fsize = 15 if size >= 70 else (13 if size >= 54 else (11 if size >= 42 else 10))
            style = "bold" if (txt.get("bold") or txt.get("font") in ("Impact", "Arial Black")) else "normal"
            font = (txt.get("font") or "Segoe UI", fsize, style)
            sample = str(txt.get("content") or t["name"]).split("\n")[0]
            if len(sample) > 24:
                sample = sample[:23] + "…"
            # catalog fields are validated, but guard against empty strings so Tk never sees ""
            bg = (txt.get("box_color") or "#101418") if txt.get("box") else "#111318"
            fg = txt.get("color") or "#ffffff"
            if not str(bg).startswith("#"):
                bg = "#111318"
            if not str(fg).startswith("#"):
                fg = "#ffffff"
            if fg.upper() in ("#000000", "#000") and bg.upper() in ("#000000", "#000"):
                fg = "#ffffff"
            prev = tk.Label(card, text=sample, bg=bg, fg=fg, font=font, height=2, anchor="center")
            prev.pack(fill="x", padx=6, pady=(6, 2), ipady=2)
            tk.Label(card, text=f"{t['name']}  ·  {t['cat']}", bg=COLORS["panel2"], fg=COLORS["muted"],
                     anchor="w", font=("Segoe UI", 8)).pack(fill="x", padx=8, pady=(0, 5))

            def click(_t=t, _c=card):
                self._select("title", _t, _c, f"{_t['name']} — adds a styled text clip at the playhead")

            def dbl(_t=t):
                self.app.add_title(_t)

            self._bind_card(card, click, dbl)
            self._cards.append(("title", t["name"], card))

    # ---------------------------------------------------------- Transitions
    def _build_transitions_list(self, inner, items: list[dict]):
        for t in items:
            row = tk.Frame(inner, bg=COLORS["panel2"], highlightthickness=1,
                           highlightbackground=COLORS["border"], highlightcolor=COLORS["border"])
            row.pack(fill="x", padx=7, pady=3)
            cv = tk.Canvas(row, width=64, height=36, bg="#101114", highlightthickness=0, bd=0)
            cv.pack(side="left", padx=6, pady=5)
            cv.create_rectangle(0, 0, 32, 36, fill=t["c1"], outline="")
            cv.create_rectangle(32, 0, 64, 36, fill=t["c2"], outline="")
            cv.create_polygon(32, 0, 64, 0, 32, 36, fill=t["c1"], outline="")
            mid = tk.Frame(row, bg=COLORS["panel2"])
            mid.pack(side="left", fill="x", expand=True)
            tk.Label(mid, text=t["name"], bg=COLORS["panel2"], fg=COLORS["text"], anchor="w",
                     font=("Segoe UI", 9, "bold")).pack(fill="x", anchor="w")
            tk.Label(mid, text=f"{t['cat']} · {str(t['xf'])[:14]}", bg=COLORS["panel2"],
                     fg=COLORS["muted"], anchor="w", font=("Segoe UI", 7)).pack(fill="x", anchor="w")

            def click(_t=t):
                self.app.apply_transition(_t["name"])

            self._bind_card(row, click)
            self._cards.append(("transition", t["name"], row))

    def _build_effects_list(self, inner, items: list[dict]):
        for lk in items:
            row = tk.Frame(inner, bg=COLORS["panel2"], highlightthickness=1,
                           highlightbackground=COLORS["border"], highlightcolor=COLORS["border"])
            row.pack(fill="x", padx=7, pady=3)
            cv = tk.Canvas(row, width=64, height=36, bg="#101114", highlightthickness=0, bd=0)
            cv.pack(side="left", padx=6, pady=5)
            cv.create_rectangle(0, 0, 64, 36, fill=lk["sw1"], outline="")
            cv.create_polygon(28, 0, 64, 0, 64, 36, 6, 36, fill=lk["sw2"], outline="")
            mid = tk.Frame(row, bg=COLORS["panel2"])
            mid.pack(side="left", fill="x", expand=True)
            tk.Label(mid, text=lk["name"], bg=COLORS["panel2"], fg=COLORS["text"], anchor="w",
                     font=("Segoe UI", 9, "bold")).pack(fill="x", anchor="w")
            tk.Label(mid, text=lk["cat"], bg=COLORS["panel2"], fg=COLORS["muted"], anchor="w",
                     font=("Segoe UI", 7)).pack(fill="x", anchor="w")

            def click(_lk=lk):
                self.app.apply_look(_lk["name"])

            self._bind_card(row, click)
            self._cards.append(("look", lk["name"], row))

    def _build_transitions(self):
        self._set_chips(catalog.TRANSITION_CATS)
        items = catalog.TRANSITIONS if self.cat == "All" else [t for t in catalog.TRANSITIONS if t["cat"] == self.cat]
        items = self._filter(items)
        self._count(len(items))
        inner = self.scroll.inner
        self._ai_bar(inner, "transition", "AI Transition",
                     "fast zoom party beat · soft wedding dissolve…",
                     "Apply", self._ai_transition)
        if self._effective_mode("Transitions") == "list":
            self._build_transitions_list(inner, items)
            return
        grid = tk.Frame(inner, bg=COLORS["panel"])
        grid.pack(fill="x", padx=4, pady=2)
        sel_clip = self.app.project.clip_by_id(self.app.selection) if self.app.selection else None
        cur = ""
        if sel_clip and isinstance(sel_clip.get("transition_out"), dict):
            cur = sel_clip["transition_out"].get("name") or ""
        elif sel_clip:
            tprev = self._prev_of(sel_clip)
            if tprev and isinstance(tprev.get("transition_out"), dict):
                cur = tprev["transition_out"].get("name") or ""
        for i, t in enumerate(items):
            card = tk.Frame(grid, bg=COLORS["panel2"], highlightthickness=1,
                            highlightbackground=(COLORS["select"] if t["name"] == cur else COLORS["border"]),
                            highlightcolor=COLORS["select"])
            card.grid(row=i // 3, column=i % 3, padx=3, pady=3)
            cv = tk.Canvas(card, width=86, height=48, bg="#101114", highlightthickness=0, bd=0)
            cv.pack(padx=4, pady=(4, 1))
            cv.create_rectangle(0, 0, 43, 48, fill=t["c1"], outline="")
            cv.create_rectangle(43, 0, 86, 48, fill=t["c2"], outline="")
            cv.create_polygon(43, 0, 86, 0, 43, 48, fill=t["c1"], outline="")
            cv.create_text(43, 24, text=str(t["xf"])[:9], fill="#ffffff", font=("Segoe UI", 7, "bold"))
            tk.Label(card, text=t["name"][:13], bg=COLORS["panel2"], fg=COLORS["muted"],
                     font=("Segoe UI", 7)).pack(pady=(0, 3))

            def click(_t=t):
                self.app.apply_transition(_t["name"])

            self._bind_card(card, click)
            self._cards.append(("transition", t["name"], card))

    def _prev_of(self, clip: dict):
        proj = self.app.project
        f = proj.find_clip(clip["id"])
        if not f:
            return None
        tr, idx, _c = f
        earlier = [c for c in tr["clips"] if c["id"] != clip["id"]
                   and float(c["start"]) + float(c["duration"]) <= float(clip["start"]) + 0.06]
        if not earlier:
            return None
        return max(earlier, key=lambda c: float(c["start"]) + float(c["duration"]))

    # --------------------------------------------------------------- Effects
    def _build_effects(self):
        self._set_chips(catalog.LOOK_CATS)
        items = catalog.LOOKS if self.cat == "All" else [l for l in catalog.LOOKS if l["cat"] == self.cat]
        items = self._filter(items)
        self._count(len(items))
        inner = self.scroll.inner
        self._ai_bar(inner, "effect", "AI Effect",
                     "warm sunny summer · dark night mood…",
                     "Apply Look", self._ai_effect)
        if self._effective_mode("Effects") == "list":
            self._build_effects_list(inner, items)
            return
        grid = tk.Frame(inner, bg=COLORS["panel"])
        grid.pack(fill="x", padx=4, pady=2)
        sel_clip = self.app.project.clip_by_id(self.app.selection) if self.app.selection else None
        cur = ""
        if sel_clip and isinstance(sel_clip.get("effects"), dict):
            cur = sel_clip["effects"].get("look", "Original")
        for i, lk in enumerate(items):
            card = tk.Frame(grid, bg=COLORS["panel2"], highlightthickness=1,
                            highlightbackground=(COLORS["select"] if lk["name"] == cur else COLORS["border"]),
                            highlightcolor=COLORS["select"])
            card.grid(row=i // 3, column=i % 3, padx=3, pady=3)
            cv = tk.Canvas(card, width=86, height=46, bg="#101114", highlightthickness=0, bd=0)
            cv.pack(padx=4, pady=(4, 1))
            cv.create_rectangle(0, 0, 86, 46, fill=lk["sw1"], outline="")
            cv.create_polygon(36, 0, 86, 0, 86, 46, 8, 46, fill=lk["sw2"], outline="")
            cv.create_line(6, 38, 30, 20, 46, 30, 78, 9, fill="#ffffff", width=2, smooth=True)
            short = lk["name"] if len(lk["name"]) <= 11 else lk["name"][:10] + "…"
            cv.create_text(43, 23, text=short, fill="#ffffff", font=("Segoe UI", 7, "bold"))
            tk.Label(card, text=lk["cat"], bg=COLORS["panel2"], fg=COLORS["muted"],
                     font=("Segoe UI", 7)).pack(pady=(0, 3))

            def click(_lk=lk):
                self.app.apply_look(_lk["name"])

            self._bind_card(card, click)
            self._cards.append(("look", lk["name"], card))

    # -------------------------------------------------------------- Stickers
    def _build_stickers_list(self, inner, items: list[dict]):
        shown = items[: self._sticker_limit]
        for s in shown:
            row = tk.Frame(inner, bg=COLORS["panel2"], highlightthickness=1,
                           highlightbackground=COLORS["border"], highlightcolor=COLORS["border"])
            row.pack(fill="x", padx=7, pady=3)
            img = None
            try:
                raw = tk.PhotoImage(file=str(catalog.asset_path(s["file"])))
                factor = max(1, int(max(raw.width(), raw.height()) / 40))
                img = raw.subsample(factor, factor) if factor > 1 else raw
                self._imgs.append(img)
            except Exception:
                img = None
            tk.Label(row, bg=COLORS["panel2"], image=(img if img else ""), text=("" if img else "★"),
                     fg=COLORS["muted"], font=("Segoe UI", 14), width=6, height=2).pack(
                         side="left", padx=(6, 8), pady=4)
            nm = s["name"]
            tk.Label(row, text=(nm if len(nm) <= 30 else nm[:29] + "…"), bg=COLORS["panel2"],
                     fg=COLORS["text"], anchor="w", font=("Segoe UI", 9, "bold")).pack(
                         side="left", fill="x", expand=True)

            def click(_s=s, _r=row):
                self._select("sticker", _s, _r, f"{_s['name']} — adds a 3 s overlay graphic at the playhead")

            def dbl(_s=s):
                self.app.add_sticker(_s)

            self._bind_card(row, click, dbl)
            self._cards.append(("sticker", s["file"], row))
        remaining = len(items) - len(shown)
        if remaining > 0:
            ttk.Button(inner, text=f"Show more ({remaining} remaining)",
                       command=self._more_stickers).pack(pady=(4, 12))

    def _build_stickers(self):
        self._set_chips([])
        items = self._filter(catalog.STICKERS)
        self._count(len(items))
        inner = self.scroll.inner
        self._ai_bar(inner, "stockimg", "AI Stickers",
                     "Find sticker-style art — star burst, arrow…",
                     "Search Store", lambda t: self._ai_stock(t, "image"))
        if self._effective_mode("Stickers") == "list":
            self._build_stickers_list(inner, items)
            return
        shown = items[: self._sticker_limit]
        grid = tk.Frame(inner, bg=COLORS["panel"])
        grid.pack(fill="x", padx=5, pady=4)
        for i, s in enumerate(shown):
            card = tk.Frame(grid, bg=COLORS["panel2"], highlightthickness=1,
                            highlightbackground=COLORS["border"], highlightcolor=COLORS["border"],
                            width=98, height=98)
            card.grid(row=i // 3, column=i % 3, padx=3, pady=3)
            card.grid_propagate(False)
            p = catalog.asset_path(s["file"])
            img = None
            try:
                raw = tk.PhotoImage(file=str(p))
                subs = max(2, int(max(raw.width(), raw.height()) / 46))
                img = raw.subsample(subs, subs)
                self._imgs.append(img)
            except Exception:
                img = None
            tk.Label(card, bg=COLORS["panel2"], image=(img if img else ""),
                     text=("" if img else "★"), fg=COLORS["muted"],
                     font=("Segoe UI", 16)).pack(pady=(5, 0))
            nm = s["name"]
            tk.Label(card, text=(nm if len(nm) <= 13 else nm[:12] + "…"), bg=COLORS["panel2"],
                     fg=COLORS["muted"], font=("Segoe UI", 7)).pack(pady=(2, 3))

            def click(_s=s, _c=card):
                self._select("sticker", _s, _c, f"{_s['name']} — adds a 3 s overlay graphic at the playhead")

            def dbl(_s=s):
                self.app.add_sticker(_s)

            self._bind_card(card, click, dbl)
            self._cards.append(("sticker", s["file"], card))
        remaining = len(items) - len(shown)
        if remaining > 0:
            ttk.Button(inner, text=f"Show more ({remaining} remaining)",
                       command=self._more_stickers).pack(pady=(4, 12))

    def _more_stickers(self):
        self._sticker_limit += 60
        self.rebuild()

    # ---------------------------------------------------------------- Motion
    def _build_motion(self):
        self._set_chips([])
        self._count(len(MOTION_PRESETS))
        inner = self.scroll.inner
        self._ai_bar(inner, "motion", "AI Motion",
                     "Animated headline brief — neon title LEVEL UP…",
                     "Generate", lambda t: self.app.open_motion_graphics(prompt=t.strip() or None))
        if self._effective_mode("Motion") == "grid":
            glyphs = {"crawl": "⇥", "spin": "↻", "pop": "✧", "fade": "◐"}
            grid = tk.Frame(inner, bg=COLORS["panel"])
            grid.pack(fill="x", padx=5, pady=4)
            grid.grid_columnconfigure(0, weight=1, uniform="motion")
            grid.grid_columnconfigure(1, weight=1, uniform="motion")
            for i, (key, preset) in enumerate(MOTION_PRESETS.items()):
                card = tk.Frame(grid, bg=COLORS["panel2"], highlightthickness=1,
                                highlightbackground=COLORS["border"])
                card.grid(row=i // 2, column=i % 2, padx=3, pady=3, sticky="nsew")
                tk.Label(card, text=glyphs.get(key, "◈"), bg="#122f45", fg=COLORS["accent"],
                         font=("Segoe UI Symbol", 20), height=2).pack(fill="x", padx=6, pady=(6, 2))
                tk.Label(card, text=str(key).title(), bg=COLORS["panel2"], fg=COLORS["text"],
                         font=("Segoe UI", 9, "bold")).pack()
                tk.Label(card, text=str(preset.get("description", ""))[:40], bg=COLORS["panel2"],
                         fg=COLORS["muted"], font=("Segoe UI", 7), wraplength=110,
                         justify="center").pack(padx=6, pady=(1, 4))
                ttk.Button(card, text="＋ Add", style="Accent.TButton",
                           command=lambda k=key: self.app.show_motion_preset(k)).pack(pady=(0, 7))
            return
        tk.Label(inner, text="Keyframe-driven animated titles. Click Add to place one at the playhead.",
                 bg=COLORS["panel"], fg=COLORS["muted"], justify="left", wraplength=320,
                 font=("Segoe UI", 8), anchor="w").pack(fill="x", padx=10, pady=(8, 4))
        glyphs = {"crawl": "⇥", "spin": "↻", "pop": "✧", "fade": "◐"}
        for key, preset in MOTION_PRESETS.items():
            card = tk.Frame(inner, bg=COLORS["panel2"], highlightthickness=1,
                            highlightbackground=COLORS["border"])
            card.pack(fill="x", padx=8, pady=4)
            ic = tk.Label(card, text=glyphs.get(key, "◈"), bg="#122f45", fg=COLORS["accent"],
                          font=("Segoe UI Symbol", 16), width=3, height=2)
            ic.pack(side="left", padx=(8, 8), pady=8)
            mid = tk.Frame(card, bg=COLORS["panel2"])
            mid.pack(side="left", fill="x", expand=True, pady=8)
            tk.Label(mid, text=str(key).title(), bg=COLORS["panel2"], fg=COLORS["text"],
                     font=("Segoe UI", 10, "bold"), anchor="w").pack(fill="x")
            tk.Label(mid, text=str(preset.get("description", "")), bg=COLORS["panel2"],
                     fg=COLORS["muted"], anchor="w", justify="left", wraplength=168,
                     font=("Segoe UI", 8)).pack(fill="x")
            ttk.Button(card, text="＋ Add", style="Accent.TButton",
                       command=lambda k=key: self.app.show_motion_preset(k)).pack(side="right", padx=8)


def match_glyph(sound: dict) -> str:
    """Pick a small icon glyph for a sound entry."""
    return "♫" if sound.get("cat") == "Music" else "♪"
