"""AI Assistant slide-over drawer (offline tools + command box).

Placed over the right-hand side of ``MainWindow.upper``.  Every quick tool
runs in a worker thread and applies its result on the Tk main thread.
"""
from __future__ import annotations

import re
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import ttk

from .. import catalog
from ..ai import creative, tools
from ..config import AI_TTS_VOICE, COLORS, VOICE_DIR
from .icons import IconButton, draw_glyph
from .theme import round_rect

BG = "#15171b"
CARD = "#1f2228"
CARD_HOVER = "#282c34"
CARD_ACCENT = "#0d2333"
CARD_ACCENT_HOVER = "#123248"
EDGE = "#2c3038"
MUTED = "#8b919c"
TEXT = "#e6e8ec"
ACCENT = COLORS["accent"]
ACCENT_HI = "#a5e3ff"

# key, icon, label, tooltip, accent
TOOLS = [
    ("enhance", "magic", "Auto Enhance", "Analyse the selected clip and apply the best colour look", False),
    ("captions", "captions", "Auto Captions", "Transcribe speech locally (faster-whisper) → caption clips", False),
    ("voice", "mic", "Voiceover", "Generate a spoken voiceover WAV from the script box (Windows SAPI)", False),
    ("beat", "wave", "Beat Sync", "Detect beats in the selected audio / video and drop markers on them", False),
    ("cut", "scissors", "Smart Cut", "Detect scene changes and split the clip into shots", False),
    ("bg", "cutout", "BG Remove", "Key out the backdrop colour of the selected clip (chroma key)", False),
    ("style", "effects", "Style Match", "Apply the next cinematic style look to the selected clip", False),
    ("silence", "silence", "Silence Cut", "Find silent gaps in the clip and ripple-delete them", False),
    ("motion", "mg", "AI Motion", "Open Motion Graphics and generate an animated comp from your text", True),
]


class ToolTile(tk.Canvas):
    """Canvas-drawn quick-tool tile (icon + label, rounded, hover/active)."""

    def __init__(self, parent, icon: str, label: str, command, *, tooltip: str = "",
                 accent: bool = False, width: int = 104, height: int = 62, **kw):
        super().__init__(parent, width=width, height=height, bg=BG, highlightthickness=0, bd=0,
                         cursor="hand2", **kw)
        self.icon = icon
        self.label = label
        self.command = command
        self.tooltip = tooltip
        self.accent = accent
        self._own_w, self._own_h = width, height
        self._hover = False
        self._pressed = False
        self._active = False
        self._tip_job = None
        self.bind("<Enter>", self._enter)
        self.bind("<Leave>", self._leave)
        self.bind("<Button-1>", self._press)
        self.bind("<ButtonRelease-1>", self._release)
        self.bind("<Configure>", lambda _e: self._redraw())
        self._redraw()

    def set_active(self, on: bool):
        self._active = bool(on)
        self._redraw()

    def _enter(self, _e=None):
        self._hover = True
        self._redraw()
        if self.tooltip:
            self._tip_job = self.after(500, self._show_tip)

    def _leave(self, _e=None):
        self._hover = False
        self._pressed = False
        if self._tip_job is not None:
            try:
                self.after_cancel(self._tip_job)
            except Exception:
                pass
            self._tip_job = None
        try:
            from .icons import _hide_tip
            _hide_tip()
        except Exception:
            pass
        self._redraw()

    def _show_tip(self):
        self._tip_job = None
        if self._hover and self.tooltip:
            try:
                from .icons import _show_tip
                _show_tip(self, self.tooltip)
            except Exception:
                pass

    def _press(self, _e=None):
        self._pressed = True
        self._redraw()

    def _release(self, e=None):
        was = self._pressed
        self._pressed = False
        self._redraw()
        if was and e is not None:
            if 0 <= e.x <= self.winfo_width() and 0 <= e.y <= self.winfo_height():
                self.command()

    def _redraw(self):
        self.delete("all")
        w, h = self._own_w, self._own_h
        if self.accent:
            fill = CARD_ACCENT_HOVER if (self._hover or self._pressed) else CARD_ACCENT
            outline = ACCENT if self._hover else "#1d5a80"
        else:
            fill = CARD_HOVER if (self._hover or self._pressed) else CARD
            outline = "#3a4049" if self._hover else EDGE
        round_rect(self, 1, 1, w - 1, h - 1, 8, fill=fill, outline=outline, width=1)
        col = ACCENT_HI if self.accent else (TEXT if self._hover else "#d0d6df")
        accent = ACCENT if self.accent else None
        # icon badge
        bx, by = w / 2.0, 21
        round_rect(self, bx - 15, by - 14, bx + 15, by + 14, 7,
                   fill=("#0d2333" if self.accent else "#171a1f"), outline="")
        draw_glyph(self, self.icon, bx, by, 17, (ACCENT_HI if self.accent else (ACCENT if self._hover else "#b9c2cf")),
                   accent=accent)
        self.create_text(w / 2.0, 48, text=self.label, fill=col, font=("Segoe UI", 8, "bold" if self._hover or self.accent else "normal"))
        if self.accent:
            # tiny NEW pill
            self.create_polygon(_pill_pts(w - 34, 5, w - 6, 16, 4), smooth=True, splinesteps=4, fill="#45b7f0", outline="")
            self.create_text(w - 20, 10.5, text="AI", fill="#ffffff", font=("Segoe UI", 5, "bold"))


def _pill_pts(x1, y1, x2, y2, r):
    r = min(r, (x2 - x1) / 2.0, (y2 - y1) / 2.0)
    return [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2,
            x2 - r, y2, x1 + r, y2, x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]


class AIPanel(tk.Frame):
    WIDTH = 356

    def __init__(self, parent, app):
        super().__init__(parent, bg=BG, highlightthickness=1, highlightbackground="#343a44")
        self.app = app
        self.root = app.root
        self._visible = False
        self._busy: str | None = None
        self._spin_job = None
        self._spin_i = 0
        self._pending = None
        self._poll_job = None
        self._style_idx = 0
        self._placeholder = "Type a script, headline or command…"
        self._tiles: dict[str, ToolTile] = {}
        self._build_ui()
        self.log("Hi! I run offline on this PC — no uploads.", "dim")
        self.log("Pick a quick tool above, or type a command like “beat sync”.", "dim")

    # ------------------------------------------------------------ building
    def _build_ui(self):
        # header
        hd = tk.Frame(self, bg=BG, height=48)
        hd.pack(fill="x")
        hd.pack_propagate(False)
        badge = tk.Canvas(hd, width=30, height=30, bg=BG, highlightthickness=0, bd=0)
        round_rect(badge, 1, 1, 29, 29, 8, fill="#0d2333", outline="#1d5a80")
        draw_glyph(badge, "ai", 15, 14.5, 19, "#8fd8ff", accent="#8fd8ff")
        badge.pack(side="left", padx=(12, 8), pady=9)
        tt = tk.Frame(hd, bg=BG)
        tt.pack(side="left")
        tk.Label(tt, text="AI Assistant", bg=BG, fg=TEXT, font=("Segoe UI", 10, "bold")).pack(anchor="w")
        tk.Label(tt, text="Offline · private · runs on this PC", bg=BG, fg=MUTED,
                 font=("Segoe UI", 7)).pack(anchor="w")
        IconButton(hd, "close", self.hide, tooltip="Close AI Assistant", width=28, height=28,
                   bg=BG, hover_bg="#262a31", radius=6).pack(side="right", padx=(0, 8), pady=10)
        tk.Frame(self, bg=EDGE, height=1).pack(fill="x")

        # quick tools
        tk.Label(self, text="QUICK TOOLS", bg=BG, fg=MUTED, font=("Segoe UI", 7, "bold")).pack(
            anchor="w", padx=14, pady=(10, 4))
        grid = tk.Frame(self, bg=BG)
        grid.pack(fill="x", padx=10)
        for c in range(3):
            grid.grid_columnconfigure(c, weight=1, uniform="tiles")
        for i, (key, icon, label, tip, accent) in enumerate(TOOLS):
            tile = ToolTile(grid, icon, label, lambda k=key: self._run_tool(k), tooltip=tip,
                            accent=accent, width=106, height=62)
            tile.grid(row=i // 3, column=i % 3, padx=3, pady=3, sticky="ew")
            self._tiles[key] = tile

        # external AI / store shortcuts
        links = tk.Frame(self, bg=BG)
        links.pack(fill="x", padx=12, pady=(7, 0))
        for text, cmd in (
            ("✦ AI Music", lambda: self._tool_music()),
            ("▤ Stock Store", lambda: (self.hide(), self.app.open_online_store())),
            ("⚙ API Settings", lambda: (self.hide(), self.app.open_settings("ai"))),
        ):
            tk.Button(links, text=text, command=cmd, bg="#1f2228", fg="#d0d6df",
                      activebackground="#282c34", activeforeground="#ffffff", bd=0, relief="flat",
                      font=("Segoe UI", 8, "bold"), padx=8, pady=5, cursor="hand2",
                      highlightthickness=0).pack(side="left", fill="x", expand=True, padx=2)

        # command / script box
        tk.Label(self, text="SCRIPT · PROMPT · COMMAND", bg=BG, fg=MUTED, font=("Segoe UI", 7, "bold")).pack(
            anchor="w", padx=14, pady=(10, 4))
        row = tk.Frame(self, bg=BG)
        row.pack(fill="x", padx=12)
        self.entry = tk.Entry(row, bg="#0f1115", fg=MUTED, insertbackground=TEXT, relief="flat",
                              font=("Segoe UI", 9), highlightthickness=1, highlightbackground="#30353e",
                              highlightcolor=ACCENT, bd=0)
        self.entry.pack(side="left", fill="x", expand=True, ipady=6, padx=(0, 6))
        self.entry.insert(0, self._placeholder)
        self.entry.bind("<FocusIn>", self._entry_focus_in)
        self.entry.bind("<FocusOut>", self._entry_focus_out)
        self.entry.bind("<Return>", self._on_send)
        self.entry.bind("<Escape>", lambda _e: self.hide())
        self.ask_btn = tk.Button(row, text="✦  Run", command=self._on_send, bd=0, relief="flat",
                                 bg=ACCENT, fg="#ffffff", activebackground=COLORS["accent_hover"],
                                 activeforeground="#ffffff", font=("Segoe UI", 8, "bold"), padx=12,
                                 pady=6, cursor="hand2", highlightthickness=0)
        self.ask_btn.pack(side="left")
        tk.Label(self, text="captions · beat sync · smart cut · voiceover: your script · “neon title LEVEL UP”",
                 bg=BG, fg="#6f7682", font=("Segoe UI", 7), anchor="w", justify="left",
                 wraplength=332).pack(fill="x", padx=14, pady=(5, 0))

        # activity header
        ah = tk.Frame(self, bg=BG)
        ah.pack(fill="x", padx=14, pady=(10, 3))
        tk.Label(ah, text="ACTIVITY", bg=BG, fg=MUTED, font=("Segoe UI", 7, "bold")).pack(side="left")
        clr = tk.Label(ah, text="Clear", bg=BG, fg="#6f7682", font=("Segoe UI", 7), cursor="hand2")
        clr.pack(side="right")
        clr.bind("<Button-1>", lambda _e: self._clear_log())
        clr.bind("<Enter>", lambda _e: clr.configure(fg=TEXT))
        clr.bind("<Leave>", lambda _e: clr.configure(fg="#6f7682"))

        # busy strip (packed from the bottom so it always stays visible)
        self.busy_lbl = tk.Label(self, text="● Ready · offline tools", bg="#101216", fg=MUTED, anchor="w",
                                 font=("Segoe UI", 7), padx=10)
        self.busy_lbl.pack(side="bottom", fill="x")
        tk.Frame(self, bg=EDGE, height=1).pack(side="bottom", fill="x")

        # log
        lf = tk.Frame(self, bg="#101216")
        lf.pack(fill="both", expand=True, padx=12, pady=(0, 8))
        self.log_box = tk.Text(lf, bg="#101216", fg="#c9d1dc", relief="flat", bd=0, wrap="word",
                               font=("Segoe UI", 8), padx=8, pady=6, highlightthickness=0,
                               state="disabled", cursor="arrow", height=8)
        sb = ttk.Scrollbar(lf, orient="vertical", command=self.log_box.yview)
        self.log_box.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.log_box.pack(side="left", fill="both", expand=True)
        self.log_box.tag_configure("head", foreground=TEXT, font=("Segoe UI", 8, "bold"))
        self.log_box.tag_configure("ok", foreground="#a5e3ff")
        self.log_box.tag_configure("dim", foreground="#9aa2ad")
        self.log_box.tag_configure("err", foreground="#ff8f85")
        self.log_box.tag_configure("you", foreground="#ffd166", font=("Segoe UI", 8, "bold"))

    # -------------------------------------------------------------- show/hide
    @property
    def visible(self) -> bool:
        return self._visible

    def _notify(self):
        cb = getattr(self.app, "_on_ai_visibility", None)
        if cb is not None:
            try:
                cb(self._visible)
            except Exception:
                pass

    def show(self):
        self.place(relx=1.0, y=0, x=0, rely=0.0, relheight=1.0, width=self.WIDTH, anchor="ne")
        self.lift()
        self._visible = True
        self._notify()

    def hide(self):
        self.place_forget()
        self._visible = False
        self._notify()

    def toggle(self):
        if self._visible:
            self.hide()
        else:
            self.show()
        return self._visible

    # ------------------------------------------------------------ log helpers
    def log(self, text: str, tag: str = "dim"):
        w = self.log_box
        try:
            w.configure(state="normal")
            if w.index("end-1c") != "1.0":
                w.insert("end", "\n")
            w.insert("end", str(text), tag)
            if int(w.index("end-1c").split(".")[0]) > 260:
                w.delete("1.0", "80.0")
            w.configure(state="disabled")
            w.see("end")
        except Exception:
            pass

    def _clear_log(self):
        try:
            self.log_box.configure(state="normal")
            self.log_box.delete("1.0", "end")
            self.log_box.configure(state="disabled")
        except Exception:
            pass

    # ------------------------------------------------------------- entry box
    def _entry_focus_in(self, _e=None):
        if self.entry.get() == self._placeholder:
            self.entry.delete(0, "end")
            self.entry.configure(fg=TEXT)

    def _entry_focus_out(self, _e=None):
        if not self.entry.get().strip():
            self.entry.delete(0, "end")
            self.entry.insert(0, self._placeholder)
            self.entry.configure(fg=MUTED)

    def _entry_text(self) -> str:
        try:
            val = self.entry.get().strip()
        except Exception:
            return ""
        return "" if val == self._placeholder else val

    # -------------------------------------------------------- busy / async
    def _set_busy_ui(self, title: str | None):
        self._busy = title
        if self._spin_job is not None:
            try:
                self.after_cancel(self._spin_job)
            except Exception:
                pass
            self._spin_job = None
        if title is None:
            try:
                self.busy_lbl.configure(text="● Ready · offline tools", fg=MUTED)
            except Exception:
                pass
            return
        self._spin_i = 0
        self._anim_busy()

    def _anim_busy(self):
        if not self._busy:
            return
        try:
            self.busy_lbl.configure(text=("● Working — " + self._busy + "." * (self._spin_i % 4))[:64],
                                    fg=("#a5e3ff" if self._spin_i % 2 == 0 else "#1f8fd0"))
        except Exception:
            return
        self._spin_i += 1
        self._spin_job = self.after(340, self._anim_busy)

    def _run(self, title: str, work, done):
        """Run ``work()`` off the UI thread; call ``done(result)`` on the UI thread."""
        if self._busy is not None:
            self.log(f"Still working on “{self._busy}” — one moment…", "dim")
            return
        self._set_busy_ui(title)
        self.log(f"▶ {title}…", "head")
        try:
            self.app.set_status(f"AI Assistant — {title}…")
        except Exception:
            pass
        self._pending = None

        def worker():
            # Background thread: compute only (no Tk calls). The main thread
            # picks the result up in _poll_worker().
            res = None
            err: BaseException | None = None
            try:
                res = work()
            except BaseException as exc:  # noqa: BLE001
                err = exc
            self._pending = (title, res, err, done)

        threading.Thread(target=worker, daemon=True, name="ai-" + title[:14]).start()
        self._poll_job = self.after(60, self._poll_worker)

    def _poll_worker(self):
        self._poll_job = None
        item = self._pending
        if item is None:
            # still computing — keep polling from the main thread
            try:
                self._poll_job = self.after(70, self._poll_worker)
            except Exception:
                self._poll_job = None
            return
        self._pending = None
        title, res, err, done = item
        self._set_busy_ui(None)
        if err is not None:
            msg = str(err) or err.__class__.__name__
            self.log(f"✕ {title} failed — {msg}", "err")
            try:
                self.app.set_status(f"AI {title} failed: {msg[:110]}")
            except Exception:
                pass
            return
        try:
            done(res)
        except Exception as exc:  # noqa: BLE001
            self.log(f"✕ {title} could not be applied — {exc}", "err")
            try:
                self.app.set_status(f"AI {title} failed: {exc}"[:140])
            except Exception:
                pass

    # ------------------------------------------------------------ dispatching
    def _run_tool(self, key: str):
        if key == "enhance":
            self._tool_enhance()
        elif key == "captions":
            self._tool_captions()
        elif key == "voice":
            self._tool_voiceover()
        elif key == "beat":
            self._tool_beat()
        elif key == "cut":
            self._tool_cut()
        elif key == "bg":
            self._tool_bg()
        elif key == "style":
            self._tool_style()
        elif key == "silence":
            self._tool_silence()
        elif key == "motion":
            self._tool_motion()

    def _on_send(self, _e=None):
        txt = self._entry_text()
        if not txt:
            return "break"
        try:
            self.entry.delete(0, "end")
            self.entry.configure(fg=TEXT)
        except Exception:
            pass
        self.log("› " + txt, "you")
        low = txt.lower().strip()

        # keyword: payload  (voiceover: …, captions: …, script: …)
        m = re.match(r"^(voice\s?over|voice|tts|narrat\w*|captions?|subtitles?|script)\s*:\s*(.+)$", txt, re.I | re.S)
        if m:
            kw, rest = m.group(1).lower(), m.group(2).strip()
            if kw.startswith(("voice", "tts", "narrat")):
                self._tool_voiceover(rest)
            else:
                self._tool_captions(script=rest)
            return "break"

        def has(*words):
            return any(w in low for w in words)

        if low in ("help", "?", "commands") or has("what can you do", "how do i use", "show commands", "list commands"):
            self._log_help()
            return "break"
        if has("caption", "subtitle"):
            self._tool_captions()
            return "break"
        if has("voiceover", "voice over", "voice-over", "narrat", "text to speech"):
            self._tool_voiceover()
            return "break"
        if has("silence", "silent", "dead air", "trim gaps"):
            self._tool_silence()
            return "break"
        if has("smart cut", "scene", "auto cut", "auto-cut", "split scene", "detect cut", "shot detect"):
            self._tool_cut()
            return "break"
        if low in ("cut", "cut it", "auto split", "split it") or has("split into shot"):
            self._tool_cut()
            return "break"
        if has("background", "cutout", "cut out", "green screen", "greenscreen", "chroma", "remove bg", "remove the bg"):
            self._tool_bg()
            return "break"
        if has("enhance", "auto color", "auto colour", "autocolor", "colour correct", "color correct", "auto fix",
               "beautify", "fix color", "fix colour", "fix lighting", "improve"):
            self._tool_enhance()
            return "break"
        if has("style match", "match style", "style", "look", "grade", "lut", "filter", "preset"):
            self._tool_style()
            return "break"
        if has("beat"):
            self._tool_beat()
            return "break"
        if has("online store", "stock", "b-roll", "broll", "download", "free video", "free photo"):
            stop = {"find", "search", "download", "get", "me", "a", "an", "the", "some", "stock",
                    "online", "store", "free", "photo", "picture", "image", "video", "footage",
                    "b-roll", "broll", "clip", "with", "for", "please"}
            q = " ".join(w for w in re.findall(r"[a-z0-9']+", low) if w not in stop) or "nature"
            kind = "video" if has("video", "footage", "b-roll", "broll", "clip") else (
                "audio" if has("music", "audio", "song") else "image")
            self.hide()
            self.app.open_online_store(kind, q)
            return "break"
        if has("music", "song", "lofi", "lo-fi", "soundtrack", "background track", "generate music"):
            self._tool_music(txt)
            return "break"
        if low in ("export", "render", "export video", "render video", "export movie"):
            self.hide()
            self.app.open_export()
            return "break"
        if low in ("undo",):
            self.app.undo()
            return "break"
        if low in ("redo",):
            self.app.redo()
            return "break"
        # free text → Motion Graphics brief (headline / title / animation)
        self._tool_motion(txt)
        return "break"

    def _log_help(self):
        self.log("I can run these locally on your timeline:", "head")
        for line in (
            "  •  captions — transcribe speech into caption clips",
            "  •  captions: your script — build captions from typed words",
            "  •  voiceover: your script — make a WAV voiceover and add it",
            "  •  beat sync — drop markers on detected beats",
            "  •  smart cut — split the clip on scene changes",
            "  •  silence cut — ripple-delete silent gaps",
            "  •  auto enhance / style match — colour looks",
            "  •  remove background — chroma-key the backdrop colour",
            "  •  “upbeat lofi music” — generate a royalty-free music WAV",
            "  •  “find stock video of a city” — opens the Online Store",
            "  •  any headline or brief (e.g. “neon title LEVEL UP”)",
            "     → generates a Motion Graphics composition",
        ):
            self.log(line, "dim")

    # ---------------------------------------------------------- target lookup
    def _find_clip(self, kinds: tuple[str, ...], need_audio: bool = False):
        """Selected media clip if it matches, else the first matching clip on the timeline."""
        proj = self.app.project

        def ok(c):
            if not c or c.get("type") != "media":
                return False
            m = proj.media_info(c.get("media_id"))
            if not m or m.get("type") not in kinds:
                return False
            p = m.get("path") or ""
            if not p or not Path(p).is_file():
                return False
            if need_audio and not (m.get("has_audio") or m.get("type") == "audio"):
                return False
            return True

        sel = proj.clip_by_id(self.app.selection)
        if ok(sel):
            return sel["id"], proj.media_info(sel["media_id"])
        order = {"video": 0, "overlay": 1, "audio": 2, "text": 3}
        for tr in sorted(proj.tracks, key=lambda t: order.get(t.get("kind"), 9)):
            for c in sorted(tr.get("clips", []), key=lambda c: float(c.get("start", 0.0))):
                if ok(c):
                    return c["id"], proj.media_info(c["media_id"])
        return None, None

    def _say_missing(self, what: str):
        self.log(f"{what} needs a matching clip on the timeline first.", "err")
        self.app.set_status(f"AI Assistant: {what} — add a suitable clip first")

    def _apply_look_clip(self, clip_id: str, look_name: str, undo_label: str) -> bool:
        proj = self.app.project
        clip = proj.clip_by_id(clip_id)
        lk = catalog.LOOK_BY_NAME.get(look_name)
        if clip is None or lk is None or clip.get("type") == "text":
            return False
        self.app.push_undo(undo_label)
        e = clip["effects"]
        for k, v in lk["params"].items():
            if k != "look":
                e[k] = v
        e["lut"] = lk.get("lut")
        e["look"] = look_name
        self.app.selection = clip_id
        self.app.after_edit(f"{undo_label} — applied “{look_name}”")
        return True

    # ---------------------------------------------------------------- tools
    def _tool_enhance(self):
        clip_id, media = self._find_clip(("video", "image"))
        if not media:
            self._say_missing("Auto Enhance")
            return
        path = media["path"]
        name = media.get("name", "clip")

        def work():
            st = tools.frame_stats(path)
            look, why = tools.suggest_enhance_look(st)
            return look, why, st

        def done(res):
            look, why, st = res
            if not self._apply_look_clip(clip_id, look, "AI Auto Enhance"):
                self.log("The clip changed while I was working — please try again.", "err")
                return
            self.log(f"✓ Auto Enhance — applied “{look}” ({why}).", "ok")
            if st.get("ok"):
                self.log(f"   {name}: brightness {st['luma']:.2f} · saturation {st['sat']:.2f} · contrast {st['contrast']:.2f}", "dim")

        self._run(f"Auto Enhance · {name}", work, done)

    def _tool_style(self):
        clip_id, media = self._find_clip(("video", "image"))
        if not media:
            self._say_missing("Style Match")
            return
        path, name = media["path"], media.get("name", "clip")
        idx = self._style_idx

        def work():
            st = tools.frame_stats(path)
            look, why = tools.pick_style_match(st, idx)
            return look, why

        def done(res):
            look, why = res
            self._style_idx = idx + 1
            if not self._apply_look_clip(clip_id, look, "AI Style Match"):
                self.log("The clip changed while I was working — please try again.", "err")
                return
            self.log(f"✓ Style Match — applied “{look}” ({why}).", "ok")
            self.log("   Run again for the next look in the set.", "dim")

        self._run(f"Style Match · {name}", work, done)

    def _tool_bg(self):
        clip_id, media = self._find_clip(("video",))
        if not media:
            self._say_missing("BG Remove (needs a video clip)")
            return
        path, name = media["path"], media.get("name", "clip")

        def work():
            return tools.corner_color(path, 0.0) or "#00ff00"

        def done(color):
            proj = self.app.project
            clip = proj.clip_by_id(clip_id)
            if clip is None:
                self.log("The clip changed while I was working — please try again.", "err")
                return
            self.app.push_undo("AI Background Remove")
            clip["chroma"] = {"enabled": True, "color": color, "similarity": 0.28, "blend": 0.08}
            self.app.selection = clip_id
            self.app.after_edit(f"AI Background Remove — keyed out {color}")
            self.log(f"✓ Background Remove — backdrop colour {color} (sampled from the frame corners) is now keyed out.", "ok")
            self.log("   Fine-tune Similarity / Blend in the Inspector → Chroma Key.", "dim")

        self._run(f"Background Remove · {name}", work, done)

    def _tool_beat(self):
        clip_id, media = self._find_clip(("video", "audio"), need_audio=True)
        if not media:
            self._say_missing("Beat Sync (needs a clip with audio)")
            return
        path, name = media["path"], media.get("name", "clip")

        def work():
            return tools.detect_beats(path)

        def done(res):
            beats, bpm = res
            proj = self.app.project
            clip = proj.clip_by_id(clip_id)
            if clip is None:
                self.log("The clip changed while I was working — please try again.", "err")
                return
            start, dur = float(clip.get("start", 0.0)), float(clip.get("duration", 0.0))
            in_, speed = float(clip.get("in", 0.0)), float(clip.get("speed", 1.0) or 1.0)
            pts = []
            for b in beats:
                tb = start + (float(b) - in_) / speed
                if start + 0.04 < tb < start + dur - 0.04:
                    if not pts or tb - pts[-1] > 0.06:
                        pts.append(round(tb, 3))
            if not pts:
                self.log("No beats fell inside this clip — try an audio or music clip.", "err")
                return
            self.app.push_undo("AI Beat Sync")
            markers = proj.data.setdefault("markers", [])
            added = 0
            for t in pts:
                if any(abs(float(m.get("t", 0.0)) - t) < 0.05 for m in markers):
                    continue
                used = {str(m.get("label")) for m in markers}
                n = len(markers) + 1
                while f"M{n}" in used:
                    n += 1
                markers.append({"t": t, "label": f"M{n}"})
                added += 1
            if added == 0:
                self.app.discard_last_undo()
                self.log("Those beat positions already have markers.", "dim")
                return
            self.app.after_edit(f"AI Beat Sync — {added} beat markers (≈{bpm:.0f} BPM)",
                                invalidate=False, refresh=("timeline",))
            self.log(f"✓ Beat Sync — {added} markers on beats, tempo ≈{bpm:.0f} BPM.", "ok")
            self.log(f"   {name}: {len(beats)} beats detected in the whole clip, playhead at {self.app.playhead:.2f}s.", "dim")

        self._run(f"Beat Sync · {name}", work, done)

    def _tool_cut(self):
        clip_id, media = self._find_clip(("video",))
        if not media:
            self._say_missing("Smart Cut (needs a video clip)")
            return
        path, name = media["path"], media.get("name", "clip")

        def work():
            cuts, _dur = tools.detect_scene_cuts(path, threshold=0.30, min_len=0.7)
            return cuts

        def done(cuts):
            proj = self.app.project
            clip = proj.clip_by_id(clip_id)
            if clip is None:
                self.log("The clip changed while I was working — please try again.", "err")
                return
            start, dur = float(clip.get("start", 0.0)), float(clip.get("duration", 0.0))
            in_, speed = float(clip.get("in", 0.0)), float(clip.get("speed", 1.0) or 1.0)
            src_end = in_ + dur * speed
            pts = []
            for c in cuts:
                if in_ + 0.06 * speed < float(c) < src_end - 0.06 * speed:
                    t = start + (float(c) - in_) / speed
                    if start + 0.06 < t < start + dur - 0.06:
                        pts.append(round(t, 3))
            if not pts:
                self.log("Smart Cut found no scene changes inside this clip.", "dim")
                self.log("   Tip: use a longer clip with visible cuts between shots.", "dim")
                return
            self.app.push_undo("AI Smart Cut")
            made = 0
            for t in sorted(set(pts), reverse=True):
                right = proj.split_clip(clip_id, t)
                if right:
                    made += 1
            if made == 0:
                self.app.discard_last_undo()
                self.log("Could not split this clip at the detected points.", "err")
                return
            self.app.selection = clip_id
            self.app.after_edit(f"AI Smart Cut — split “{name}” into {made + 1} shots")
            self.log(f"✓ Smart Cut — {made} scene change(s) found → clip split into {made + 1} shots.", "ok")
            self.log(f"   Cuts at {', '.join(f'{t:.2f}s' for t in sorted(set(pts))[:8])}{'…' if made > 8 else ''}", "dim")

        self._run(f"Smart Cut · {name}", work, done)

    def _tool_silence(self):
        clip_id, media = self._find_clip(("video", "audio"), need_audio=True)
        if not media:
            self._say_missing("Silence Cut (needs a clip with audio)")
            return
        path, name = media["path"], media.get("name", "clip")

        def work():
            return tools.detect_silences(path, noise_db=-35.0, min_dur=0.4)

        def done(sils):
            proj = self.app.project
            clip = proj.clip_by_id(clip_id)
            if clip is None:
                self.log("The clip changed while I was working — please try again.", "err")
                return
            start, dur = float(clip.get("start", 0.0)), float(clip.get("duration", 0.0))
            in_, speed = float(clip.get("in", 0.0)), float(clip.get("speed", 1.0) or 1.0)
            tl_sils = []
            for s0, s1 in sils:
                a = max(start + 0.05, start + (float(s0) - in_) / speed)
                b = min(start + dur - 0.05, start + (float(s1) - in_) / speed)
                if b - a >= 0.35:
                    tl_sils.append((a, b))
            total = sum(b - a for a, b in tl_sils)
            if not tl_sils or total < 0.4:
                self.log("Silence Cut — no silent gaps long enough were found in this clip.", "dim")
                return
            if total > dur * 0.9:
                self.log("Silence Cut — the clip is almost entirely silent; nothing was removed.", "dim")
                return
            self.app.push_undo("AI Silence Cut")
            removed = 0
            done_s = 0.0
            for a, b in reversed(sorted(tl_sils)):
                piece = proj.clip_by_id(clip_id)
                if piece is None:
                    break
                c_start, c_end = float(piece["start"]), float(piece["start"]) + float(piece["duration"])
                if not (c_start + 0.05 < a < b < c_end - 0.05):
                    continue
                right = proj.split_clip(clip_id, b)
                if not right:
                    continue
                silent_id = proj.split_clip(clip_id, a)
                if not silent_id:
                    break
                if proj.ripple_delete(silent_id):
                    removed += 1
                    done_s += (b - a)
            if removed == 0:
                self.app.discard_last_undo()
                self.log("Silence Cut — the gaps touch the clip edges; trim those manually.", "dim")
                return
            self.app.after_edit(f"AI Silence Cut — removed {removed} silent gap(s), {done_s:.1f}s shorter")
            self.log(f"✓ Silence Cut — removed {removed} silent gap(s) ({done_s:.1f}s) from “{name}”.", "ok")
            self.log("   Clips after each gap on that track ripple left; Undo restores everything.", "dim")

        self._run(f"Silence Cut · {name}", work, done)

    # ------------------------------------------------------------ captions
    def _add_caption_clips(self, segments: list[tuple[float, float, str]], *, base_start: float = 0.0) -> list[str]:
        proj = self.app.project
        h = float(proj.height or 720)
        size = max(22, int(round(h * 0.048)))
        track = None
        for tr in proj.tracks:
            if tr.get("kind") == "text" and not tr.get("locked"):
                track = tr
                break
        self.app.push_undo("AI Auto Captions")
        if track is None:
            track = proj.add_text_track()
        added: list[str] = []
        for s, e, txt in segments:
            txt = " ".join(str(txt).split())
            if not txt:
                continue
            start = base_start + float(s)
            dur = max(0.45, float(e) - float(s) - 0.02)
            free = proj.find_free_start(track, start, dur)
            clip = proj.make_text_clip(free, dur, text={
                "content": txt, "font": "Segoe UI", "size": size, "color": "#ffffff", "bold": True,
                "align": "center", "x": 0.5, "y": 0.88, "shadow": True, "box": True,
                "box_color": "#000000", "box_opacity": 0.55, "outline": 0, "animation": "Fade",
            })
            proj.add_clip(track, clip)
            added.append(clip["id"])
        if not added:
            self.app.discard_last_undo()
            return []
        self.app.selection = added[0]
        self.app.active_track_id = track["id"]
        self.app.inspector._focus_text = True
        self.app.after_edit(f"AI Auto Captions — added {len(added)} caption clip(s)")
        return added

    def _tool_captions(self, script: str | None = None):
        proj = self.app.project
        if script:
            text = " ".join(str(script).split())
            if not text:
                return
            clip_id, media = self._find_clip(("video", "audio"), need_audio=True)
            clip = proj.clip_by_id(clip_id) if clip_id else None
            base, total = 0.0, None
            if clip is not None:
                base, total = float(clip.get("start", 0.0)), float(clip.get("duration", 0.0))
            segs = tools.script_to_captions(text, total=total)
            if not segs:
                self.log("Auto Captions — the script was empty.", "err")
                return
            added = self._add_caption_clips(segs, base_start=base)
            self.log(f"✓ Auto Captions — {len(added)} caption clip(s) built from your script"
                     + (f" across {total:.1f}s of the clip." if total else f" from {base:.2f}s."), "ok")
            return

        clip_id, media = self._find_clip(("video", "audio"), need_audio=True)
        if not media:
            self._say_missing("Auto Captions (needs a clip with speech)")
            self.log("   Or type:  captions: your spoken words", "dim")
            return
        path, name = media["path"], media.get("name", "clip")

        def work():
            try:
                segs = tools.transcribe(path)
                return segs, None
            except Exception as exc:  # noqa: BLE001
                return None, str(exc) or exc.__class__.__name__

        def done(res):
            segs, err = res
            if err:
                self.log(f"✕ Speech recognition unavailable — {err[:160]}", "err")
                self.log("   Fallback: type  captions: your spoken words  to build caption clips from a script.", "dim")
                return
            clip = self.app.project.clip_by_id(clip_id)
            if clip is None:
                self.log("The clip changed while I was working — please try again.", "err")
                return
            base, dur = float(clip.get("start", 0.0)), float(clip.get("duration", 0.0))
            clean = []
            for s, e, txt in segs:
                if s >= dur:
                    continue
                clean.append((float(s), min(float(e), dur), txt))
            if not clean:
                self.log("Auto Captions — no speech was recognised in this clip.", "dim")
                self.log("   Fallback: type  captions: your spoken words  (or select another clip).", "dim")
                return
            added = self._add_caption_clips(clean, base_start=base)
            self.log(f"✓ Auto Captions — {len(added)} caption clip(s) transcribed from “{name}”.", "ok")
            self.log(f"   1st: “{clean[0][2][:70]}”", "dim")
            self.log("   Style them in the Inspector → Text tab; each caption is its own clip.", "dim")

        self._run(f"Auto Captions · {name}", work, done)

    # ------------------------------------------------------------ voiceover
    def _extract_script(self, text: str) -> str:
        t = str(text or "").strip()
        m = re.match(r"^(?:make|create|generate|add|record|write|do)?\s*(?:me\s+)?(?:a\s+)?"
                     r"(?:voice\s?over|voice|tts|narration|narrate|say|speak)\b[\s:,-]*(.*)$", t, re.I | re.S)
        if m:
            rest = m.group(1).strip().strip("\"'")
            return rest
        return t.strip().strip("\"'")

    def _tool_voiceover(self, script: str | None = None):
        raw = script if script is not None else self._entry_text()
        text = self._extract_script(raw) if raw else ""
        if not text:
            self.log("Voiceover — type a script in the box first, e.g.  voiceover: Welcome to my channel!", "dim")
            try:
                self.entry.focus_set()
            except Exception:
                pass
            return
        out = VOICE_DIR / f"ai_voice_{time.strftime('%Y%m%d_%H%M%S')}.wav"
        voice = AI_TTS_VOICE

        def work():
            tools.synth_voice(text, out, voice=voice)
            return tools.probe_duration(out)

        def done(dur):
            app = self.app
            shown = text if len(text) <= 64 else text[:61] + "…"
            self.log(f"✓ Voiceover — generated “{shown}” ({dur:.1f}s WAV).", "ok")
            app.import_paths([str(out)])
            media = None
            try:
                target = str(out.resolve())
                for m in app.project.media.values():
                    if str(Path(m.get("path", "")).resolve()) == target:
                        media = m
                        break
            except Exception:
                media = None
            if media is None:
                self.log(f"   Saved to {out} — import it from the Media tab.", "dim")
                return
            app.add_media_to_timeline(media, at=app.playhead)
            self.log(f"   Added to the first free audio track at {app.playhead:.2f}s.", "dim")

        self._run("Voiceover", work, done)

    # ------------------------------------------------------------ AI music
    def _tool_music(self, prompt: str | None = None):
        text = " ".join(str(prompt if prompt is not None else self._entry_text()).split())
        # strip trigger words so the mood parser sees the real brief
        clean = re.sub(r"(?i)\b(generate|make|create|add|me|a|an|the|some|music|song|track|"
                       r"soundtrack|background)\b", " ", text)
        brief = " ".join(clean.split()).strip() or text or "chill background music"
        self.log(f"✦ AI Music brief → “{brief}”", "you")

        def work():
            path = creative.generate_music(brief, seconds=16.0)
            return str(path), tools.probe_duration(path)

        def done(res):
            path_str, dur = res
            app = self.app
            self.log(f"✓ AI Music — generated a {dur:.1f}s loop (“{brief[:40]}”).", "ok")
            app.import_paths([path_str])
            media = None
            try:
                target = str(Path(path_str).resolve())
                for m in app.project.media.values():
                    if str(Path(m.get("path", "")).resolve()) == target:
                        media = m
                        break
            except Exception:
                media = None
            if media is None:
                self.log(f"   Saved to {path_str} — import it from the Media tab.", "dim")
                return
            app.add_media_to_timeline(media, at=app.playhead)
            self.log("   Added to the first free audio track at the playhead.", "dim")

        self._run("AI Music", work, done)

    # ------------------------------------------------------------ AI motion
    def _tool_motion(self, prompt: str | None = None):
        text = (prompt if prompt is not None else self._entry_text() or "").strip()
        low = text.lower()
        if low in ("", "motion", "motion graphics", "ai motion", "open motion graphics", "mg"):
            text = ""
        self.hide()
        if text:
            self.log(f"✦ Motion Graphics brief → “{text}”", "ok")
            self.app.open_motion_graphics(prompt=text)
        else:
            self.app.open_motion_graphics()


__all__ = ["AIPanel", "ToolTile"]
