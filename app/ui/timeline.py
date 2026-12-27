"""Custom Canvas timeline: ruler, track headers, clips, drag/trim, snapping."""
from __future__ import annotations

import copy
import math
import tkinter as tk
from tkinter import ttk

from .. import catalog
from ..config import COLORS
from .icons import IconButton
from .theme import clock, round_rect

RULER_H = 24
LEFT_PAD = 12
HEAD_W = 158
TRACK_H = {"video": 46, "overlay": 34, "text": 30, "audio": 32}
ZOOM_MIN, ZOOM_MAX = 8.0, 420.0
EDGE_PX = 7
SNAP_PX = 8

CLIP_FILLS = {
    "video": "#2b6cb0",
    "overlay": "#4f83cc",
    "image": "#7c5cc4",
    "text": "#b07a2a",
    "audio": "#2e9e63",
}
CLIP_FILLS_SEL = {
    "video": "#3d82c9",
    "overlay": "#28aba2",
    "image": "#9173d8",
    "text": "#cd9238",
    "audio": "#3ab774",
}


class TimelineView(ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent, style="Panel.TFrame")
        self.app = app
        self.root = app.root
        self.pps = float(app.zoom)
        self._rows: list[tuple[dict, float, float]] = []
        self._content_w = 800
        self._content_h = 260
        self._drag: dict | None = None
        self._head_hits: list[tuple[float, float, float, float, str, str]] = []
        self._ph_line = None
        self._ph_head = None
        self._ph_txt = None
        self.snap_var = tk.BooleanVar(value=True)
        self.show_ruler = True
        self._zoom_var = None
        self._zoom_syncing = False
        self._build_ui()

    # ------------------------------------------------------------------ UI
    def _tl_btn(self, parent, text, cmd, pad=(8, 3)):
        b = tk.Button(parent, text=text, command=cmd, bd=0, relief="flat", cursor="hand2",
                      bg=COLORS["panel"], fg="#c3c9d2", activebackground=COLORS["panel3"],
                      activeforeground="#ffffff", font=("Segoe UI", 8), padx=pad[0], pady=pad[1],
                      highlightthickness=0)
        b.pack(side="left", padx=1)
        return b

    def _build_ui(self):
        bar = tk.Frame(self, bg=COLORS["panel"], height=36)
        bar.pack(fill="x")
        bar.pack_propagate(False)
        self._toolbar = bar
        tk.Frame(self, bg=COLORS["border"], height=1).pack(fill="x")
        app = self.app
        TB = COLORS["panel"]

        def ib(icon, cmd, tip, *, side="left", accent=False, badge=None, toggle=False, padx=1):
            b = IconButton(bar, icon, cmd, tooltip=tip, width=28, height=28, bg=TB, hover_bg="#2a2e36",
                           icon_size=16, accent=accent, badge=badge, toggle=toggle)
            b.pack(side=side, padx=padx, pady=3)
            return b

        def vsep(side="left"):
            tk.Frame(bar, bg="#2c3038", width=1, height=18).pack(side=side, padx=5, pady=8)

        # ================= left: Filmora-style icon shortcut row =================
        tk.Label(bar, text="TIMELINE", bg=TB, fg="#7d8590", font=("Segoe UI", 8, "bold")).pack(
            side="left", padx=(10, 6))
        ib("media", lambda: app.library.set_tab("Media"), "Media library — import and add clips")
        ib("magic", lambda: app.open_ai(), "AI Assistant — offline quick tools and command box")
        vsep()
        ib("undo", app.undo, "Undo (Ctrl+Z)")
        ib("redo", app.redo, "Redo (Ctrl+Y)")
        vsep()
        ib("trash", lambda: app.delete_selected(ripple=False), "Delete selected clip (Del)")
        ib("scissors", app.split_selected, "Split clip at playhead (Ctrl+B)")
        vsep()
        ib("text", lambda: app.library.set_tab("Titles"), "Titles & text library")
        ib("sticker", lambda: app.library.set_tab("Stickers"), "Stickers library")
        ib("effects", lambda: app.library.set_tab("Effects"), "Effects & looks library")
        ib("more", self._popup_more_menu, "More timeline actions")
        vsep()
        # ---- direct AI access: robot + one-click tools
        ib("ai", lambda: app.open_ai(), "AI Assistant — open the drawer", accent=True, badge="NEW")
        ib("auto", lambda: app.open_ai("enhance"), "AI Auto Enhance — best colour look for the selected clip")
        ib("shield", lambda: app.open_ai("style"), "AI Style Match — apply a cinematic style look")
        ib("mic", lambda: app.open_ai("voice"), "AI Voiceover — speak a script (type it in the panel)")
        ib("music", lambda: app.open_ai("beat"), "AI Beat Sync — detect beats and drop markers")
        ib("captions", lambda: app.open_ai("captions"), "AI Auto Captions — transcribe speech locally")
        ib("mg", lambda: app.open_motion_graphics(), "Motion Graphics Studio — After Effects-style workspace")
        ib("cutout", lambda: app.open_ai("bg"), "AI Background Remove — key out the backdrop colour")

        # ================= right: list / settings / zoom / snap =================
        ib("list", self._popup_more_menu, "Timeline actions & shortcuts", side="right", padx=(1, 8))
        ib("settings", self._popup_settings_menu, "Timeline settings", side="right")
        tk.Frame(bar, bg="#2c3038", width=1, height=18).pack(side="right", padx=5, pady=8)
        ib("align", self.zoom_fit, "Zoom to fit (Ctrl+0)", side="right")
        ib("plus", lambda: self.zoom_by(1.25), "Zoom in (Ctrl+=)", side="right")
        self._zoom_var = tk.DoubleVar(value=float(self.pps))
        self._zoom_syncing = False
        self._zoom_scale = ttk.Scale(bar, from_=ZOOM_MIN, to=ZOOM_MAX, orient="horizontal",
                                     variable=self._zoom_var, command=self._on_zoom_scale,
                                     length=76, style="TScale")
        self._zoom_scale.pack(side="right", padx=2, pady=6)
        ib("minus", lambda: self.zoom_by(1 / 1.25), "Zoom out (Ctrl+-)", side="right")
        self.zoom_lbl = tk.Label(bar, text=f"{self.pps:.0f} px/s", bg=TB, fg=COLORS["muted"],
                                 font=("Segoe UI", 8), width=8)
        self.zoom_lbl.pack(side="right", padx=1)
        tk.Frame(bar, bg="#2c3038", width=1, height=18).pack(side="right", padx=5, pady=8)
        self.snap_btn = ib("snap", self._toggle_snap, "Snapping — snap clips to edges, playhead and markers",
                           side="right", toggle=True, padx=(1, 4))
        self.snap_btn.set_active(bool(self.snap_var.get()))
        try:
            self.snap_var.trace_add("write", lambda *_a: self._sync_snap_btn())
        except Exception:
            pass

        body = tk.Frame(self, bg=COLORS["panel"])
        body.pack(fill="both", expand=True)
        body.grid_rowconfigure(0, weight=1)
        body.grid_columnconfigure(1, weight=1)

        self.head = tk.Canvas(body, width=HEAD_W, height=170, bg="#1a1c20", highlightthickness=0, bd=0)
        self.head.grid(row=0, column=0, sticky="ns")
        self.canvas = tk.Canvas(body, bg="#15171a", highlightthickness=0, bd=0, height=170,
                                xscrollincrement=24, yscrollincrement=20)
        self.canvas.grid(row=0, column=1, sticky="nsew")
        self.vbar = ttk.Scrollbar(body, orient="vertical", command=self._yview)
        self.vbar.grid(row=0, column=2, sticky="ns")
        self.hbar = ttk.Scrollbar(body, orient="horizontal", command=self._xview)
        self.hbar.grid(row=1, column=1, sticky="ew")
        self.canvas.configure(xscrollcommand=self.hbar.set, yscrollcommand=self._on_yscroll)

        c = self.canvas
        c.bind("<Configure>", lambda _e: self.refresh())
        c.bind("<Button-1>", self._on_press)
        c.bind("<B1-Motion>", self._on_motion)
        c.bind("<ButtonRelease-1>", self._on_release)
        c.bind("<Double-Button-1>", self._on_double)
        c.bind("<Button-3>", self._on_context)
        c.bind("<MouseWheel>", self._on_wheel)
        c.bind("<Control-MouseWheel>", self._on_wheel)
        c.bind("<Shift-MouseWheel>", self._on_wheel)
        self.head.bind("<Button-1>", self._on_head_click)
        self.head.bind("<Configure>", lambda _e: self._draw_head())

    # ---- toolbar helpers
    def _sync_snap_btn(self):
        btn = getattr(self, "snap_btn", None)
        if btn is not None:
            try:
                btn.set_active(bool(self.snap_var.get()))
            except Exception:
                pass

    def _toggle_snap(self):
        self.app.set_snap(not bool(self.snap_var.get()))

    def _sync_zoom_slider(self):
        var = getattr(self, "_zoom_var", None)
        if var is None:
            return
        self._zoom_syncing = True
        try:
            var.set(max(ZOOM_MIN, min(ZOOM_MAX, float(self.pps))))
        except Exception:
            pass
        finally:
            self._zoom_syncing = False

    def _on_zoom_scale(self, v):
        if getattr(self, "_zoom_syncing", False):
            return
        try:
            val = float(v)
        except Exception:
            return
        if abs(val - self.pps) < 0.75:
            return
        self.set_zoom(val)
        self._sync_zoom_slider()

    def _post_tl_menu(self, menu):
        try:
            menu.tk_popup(self.root.winfo_pointerx(), self.root.winfo_pointery())
        except Exception:
            try:
                menu.tk_popup(self.root.winfo_rootx() + 200, self.root.winfo_rooty() + 150)
            except Exception:
                pass
        finally:
            try:
                menu.grab_release()
            except Exception:
                pass

    def _popup_more_menu(self):
        app = self.app
        m = tk.Menu(self, tearoff=0)
        m.add_command(label="Duplicate clip", accelerator="Ctrl+D", command=app.duplicate_selected)
        m.add_command(label="Copy clip", accelerator="Ctrl+C", command=app.copy_selected)
        m.add_command(label="Cut clip", accelerator="Ctrl+X", command=app.cut_selected)
        m.add_command(label="Paste at playhead", accelerator="Ctrl+V", command=app.paste_at_playhead)
        m.add_separator()
        m.add_command(label="Split at playhead", accelerator="Ctrl+B", command=app.split_selected)
        m.add_command(label="Ripple delete", accelerator="Shift+Del", command=lambda: app.delete_selected(ripple=True))
        m.add_command(label="Close gap", accelerator="Alt+Del", command=app.close_gap_selected)
        m.add_separator()
        m.add_command(label="Add marker at playhead", accelerator="M", command=app.add_marker)
        m.add_command(label="Clear markers", command=app.clear_markers)
        m.add_separator()
        m.add_command(label="Add overlay track", command=lambda: app.add_track("overlay"))
        m.add_command(label="Add text track", command=lambda: app.add_track("text"))
        m.add_command(label="Add audio track", command=lambda: app.add_track("audio"))
        m.add_separator()
        m.add_command(label="Zoom in", accelerator="Ctrl+=", command=lambda: self.zoom_by(1.25))
        m.add_command(label="Zoom out", accelerator="Ctrl+-", command=lambda: self.zoom_by(1 / 1.25))
        m.add_command(label="Zoom to fit", accelerator="Ctrl+0", command=self.zoom_fit)
        m.add_separator()
        m.add_command(label="Motion Graphics Studio…", command=app.open_motion_graphics)
        m.add_command(label="AI Assistant", command=app.toggle_ai)
        m.add_command(label="Online Store — free stock media", command=lambda: app.open_online_store())
        m.add_command(label="Software Settings…", command=lambda: app.open_settings("general"))
        m.add_command(label="Keyboard shortcuts", command=app.show_shortcuts)
        self._post_tl_menu(m)

    def _popup_settings_menu(self):
        app = self.app
        m = tk.Menu(self, tearoff=0)
        m.add_checkbutton(label="Snapping", variable=self.snap_var,
                          command=lambda: app.set_snap(bool(self.snap_var.get())))
        m.add_separator()
        m.add_command(label="Add overlay track", command=lambda: app.add_track("overlay"))
        m.add_command(label="Add text track", command=lambda: app.add_track("text"))
        m.add_command(label="Add audio track", command=lambda: app.add_track("audio"))
        m.add_separator()
        m.add_command(label="Add marker at playhead", command=app.add_marker)
        m.add_command(label="Clear markers", command=app.clear_markers)
        m.add_separator()
        m.add_command(label="Zoom to fit", command=self.zoom_fit)
        m.add_command(label="Software Settings…", command=lambda: app.open_settings("general"))
        m.add_command(label="Keyboard shortcuts", command=app.show_shortcuts)
        self._post_tl_menu(m)

    def _xview(self, *args):
        self.canvas.xview(*args)

    def _yview(self, *args):
        self.canvas.yview(*args)
        self._sync_head_y()

    def _on_yscroll(self, first, last):
        self.vbar.set(first, last)
        self._sync_head_y()

    def _sync_head_y(self):
        try:
            self.head.yview_moveto(self.canvas.yview()[0])
        except Exception:
            pass

    # -------------------------------------------------------------- coords
    def x_of(self, t: float) -> float:
        return LEFT_PAD + float(t) * self.pps

    def t_of(self, x: float) -> float:
        return (float(x) - LEFT_PAD) / max(0.001, self.pps)

    def _layout_rows(self, proj) -> tuple[list[tuple[dict, float, float]], float]:
        rows = []
        y = float(RULER_H)
        for tr in proj.ui_tracks_top_down():
            h = float(TRACK_H.get(tr.get("kind", "video"), 46))
            rows.append((tr, y, h))
            y += h
        return rows, y

    def _clip_fill_key(self, clip: dict, track: dict, proj) -> str:
        if clip.get("type") == "text":
            return "text"
        media = proj.media_info(clip.get("media_id")) or {}
        mtype = media.get("type", "video")
        if mtype == "audio":
            return "audio"
        if mtype == "image":
            return "image"
        return "overlay" if track.get("kind") == "overlay" else "video"

    def _clip_label(self, clip: dict, proj) -> tuple[str, str]:
        speed = float(clip.get("speed", 1.0) or 1.0)
        info = clock(float(clip.get("duration", 0.0)))
        if abs(speed - 1.0) > 1e-3:
            info += f" · {speed:g}x"
        if clip.get("reverse"):
            info += " · rev"
        if clip.get("type") == "text":
            content = str((clip.get("text") or {}).get("content", "") or "").split("\n")[0].strip()
            return "T  " + (content or "Text"), info
        media = proj.media_info(clip.get("media_id")) or {}
        name = media.get("name") or "Missing media"
        stem = name.rsplit(".", 1)[0] if "." in name else name
        mtype = media.get("type", "video")
        glyph = "♫" if mtype == "audio" else ("▣" if mtype == "image" else "▶")
        return f"{glyph}  {stem}", info

    # --------------------------------------------------------------- redraw
    def refresh(self):
        """Full redraw of timeline canvas and track headers."""
        proj = self.app.project
        c = self.canvas
        try:
            xv = c.xview()
            yv = c.yview()
        except Exception:
            xv, yv = (0.0, 1.0), (0.0, 1.0)
        w_widget = max(200, c.winfo_width())
        h_widget = max(120, c.winfo_height())
        self.pps = float(self.app.zoom)
        rows, tracks_bottom = self._layout_rows(proj)
        self._rows = rows
        dur_draw = max(proj.timeline_duration(), float(self.app.playhead), 6.0) + 3.0
        self._content_w = max(w_widget, int(LEFT_PAD * 2 + dur_draw * self.pps))
        self._content_h = max(h_widget, int(tracks_bottom + 8))
        c.configure(scrollregion=(0, 0, self._content_w, self._content_h))
        self.head.configure(scrollregion=(0, 0, HEAD_W, self._content_h))
        c.delete("all")
        self._ph_line = self._ph_head = self._ph_txt = self._ph_bg = None
        self.zoom_lbl.configure(text=f"{self.pps:.0f} px/s")
        self._sync_zoom_slider()
        self._sync_snap_btn()

        self._draw_ruler(proj, dur_draw)
        self._draw_tracks(proj, rows)
        self._draw_markers(proj)
        self._draw_playhead(proj)
        self._draw_head()

        try:
            c.xview_moveto(xv[0])
            c.yview_moveto(yv[0])
            self.head.yview_moveto(yv[0])
        except Exception:
            pass
        self._sync_head_y()

    def _draw_ruler(self, proj, dur_draw: float):
        c = self.canvas
        c.create_rectangle(0, 0, self._content_w, RULER_H, fill="#1e2024", outline="")
        c.create_line(0, RULER_H - 0.5, self._content_w, RULER_H - 0.5, fill="#2e3138")
        # loop-range shading (View → Loop Playback Range)
        li = getattr(self.app, "loop_in", None)
        lo = getattr(self.app, "loop_out", None)
        if li is not None and lo is not None and float(lo) > float(li):
            c.create_rectangle(self.x_of(float(li)), 0, self.x_of(float(lo)), RULER_H,
                               fill="#16405e", outline="")
            c.create_rectangle(self.x_of(float(li)), 0, self.x_of(float(lo)), RULER_H,
                               outline="#45b7f0", width=1)
        elif li is not None:
            c.create_rectangle(self.x_of(float(li)) - 1, 0, self.x_of(float(li)) + 1, RULER_H,
                               fill="#45b7f0", outline="")
        if not getattr(self, "show_ruler", True):
            return
        step = 1.0
        for cand in (0.1, 0.2, 0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 1200):
            step = float(cand)
            if step * self.pps >= 78:
                break
        minor = step / 5.0
        n = int(dur_draw / minor) + 2
        for i in range(n):
            t = i * minor
            x = self.x_of(t)
            if x > self._content_w + 2:
                break
            major = (i % 5 == 0)
            if major:
                c.create_line(x, RULER_H - 11, x, RULER_H - 1, fill="#8b919c")
                if step < 1:
                    label = f"{t:.1f}s"
                elif step < 60:
                    label = f"{int(t // 60)}:{int(t % 60):02d}"
                else:
                    label = f"{int(t // 60)}:{int(t % 60):02d}"
                c.create_text(x + 3, 3, text=label, anchor="nw", fill="#9aa1ad", font=("Segoe UI", 7))
            else:
                c.create_line(x, RULER_H - 5, x, RULER_H - 1, fill="#343840")

    def _draw_tracks(self, proj, rows):
        c = self.canvas
        ghost = None
        if self._drag and self._drag.get("ghost"):
            ghost = self._drag["ghost"]
        seg = self.app.selection
        multi = getattr(self.app, "selection_set", set()) or set()
        for idx, (tr, ry, rh) in enumerate(rows):
            active = tr["id"] == getattr(self.app, "active_track_id", None)
            bg = "#23262d" if active else (COLORS["track_bg"] if idx % 2 == 0 else COLORS["track_bg2"])
            c.create_rectangle(0, ry, self._content_w, ry + rh, fill=bg, outline="")
            c.create_line(0, ry + rh - 0.5, self._content_w, ry + rh - 0.5, fill="#2a2d34")
            for clip in proj.sorted_clips(tr):
                if ghost and ghost.get("clip_id") == clip["id"]:
                    continue
                self._draw_clip(clip, tr, ry, rh, proj,
                                selected=(clip["id"] == seg or clip["id"] in multi))
            # transition diamonds for adjacent clips
            for clip in proj.sorted_clips(tr):
                if ghost and ghost.get("clip_id") == clip["id"]:
                    continue
                trn = clip.get("transition_out")
                if isinstance(trn, dict) and trn.get("name") and proj.adjacent_next(tr, clip):
                    cx = self.x_of(float(clip["start"]) + float(clip["duration"]))
                    cy = ry + rh / 2.0
                    r = 7.5
                    c.create_polygon(cx, cy - r, cx + r, cy, cx, cy + r, cx - r, cy,
                                     fill=COLORS["transition"], outline="#15171b", width=1)
                    c.create_text(cx, cy, text="⇄", fill="#15171b", font=("Segoe UI", 7, "bold"))
        # empty-timeline hint (Filmora-style drop zone message)
        if not any(tr.get("clips") for tr in proj.tracks):
            ww = max(240, c.winfo_width())
            cx = ww * 0.54
            cy = RULER_H + max(80.0, (self._content_h - RULER_H) * 0.46)
            c.create_text(cx, cy - 10, text="Drag and drop media and effects here to create your video.",
                          fill="#6b7380", font=("Segoe UI", 10))
            c.create_text(cx, cy + 12, text="or click ＋ Import in the Project Media panel above",
                          fill="#4f5661", font=("Segoe UI", 8))
        # ghost preview on top of clips
        if ghost:
            trow = next(((rt, gy, gh) for rt, gy, gh in rows if rt["id"] == ghost.get("track_id")), None)
            if trow:
                rtr, gy, gh = trow
                self._draw_ghost(ghost, proj, rtr, gy, gh)

    def _draw_clip(self, clip: dict, track: dict, ry: float, rh: float, proj, selected: bool):
        c = self.canvas
        s = float(clip.get("start", 0.0))
        d = float(clip.get("duration", 0.0))
        x1 = self.x_of(s) + 1
        x2 = self.x_of(s + d) - 1
        if x2 - x1 < 2:
            return
        y1 = ry + 5
        y2 = ry + rh - 5
        key = self._clip_fill_key(clip, track, proj)
        hidden = bool(track.get("hidden")) and track.get("kind") != "audio"
        fill = (CLIP_FILLS_SEL if selected else CLIP_FILLS)[key]
        if hidden:
            fill = "#454b58"
        if x2 - x1 >= 6:
            round_rect(c, x1, y1, x2, y2, 5, fill=fill, outline=(COLORS["select"] if selected else "#0e1014"),
                       width=(2 if selected else 1))
        else:
            c.create_rectangle(x1, y1, x2, y2, fill=fill,
                               outline=(COLORS["select"] if selected else "#0e1014"),
                               width=(2 if selected else 1))
        label, info = self._clip_label(clip, proj)
        wpx = x2 - x1
        maxchars = int(max(1, (wpx - 16) / 6.3))
        if len(label) > maxchars:
            label = label[: max(1, maxchars - 1)] + "…"

        is_audio = key == "audio"
        if is_audio and wpx > 26:
            # decorative pseudo-waveform bars along the bottom of audio clips
            base = y2 - 4
            maxh = min(13.0, max(4.0, (y2 - y1) * 0.32))
            seed = sum(ord(ch) for ch in clip.get("id", "x"))
            bx = x1 + 5
            i = 0
            while bx < x2 - 5:
                hgt = 2.0 + maxh * abs(math.sin((seed % 37) * 0.7 + i * 1.31)) * (0.55 + 0.45 * abs(math.sin(i * 0.43 + seed)))
                c.create_line(bx, base - hgt, bx, base, fill="#8ff0b8" if not hidden else "#6b7280", width=2)
                bx += 4
                i += 1
            ly1 = y1 + 5
        else:
            ly1 = y1 + (5 if y2 - y1 >= 30 else 3)

        c.create_text(x1 + 7, ly1, text=label, anchor="nw", fill="#ffffff", font=("Segoe UI", 8, "bold"))
        if y2 - y1 >= 30 and wpx > 58:
            c.create_text(x1 + 7, ly1 + 15, text=info, anchor="nw", fill="#d5e3f7",
                          font=("Segoe UI", 7))

        # fade ramps
        fi = float(clip.get("fade_in", 0.0) or 0.0)
        fo = float(clip.get("fade_out", 0.0) or 0.0)
        if fi > 0.02 and wpx > 12:
            xe = min(x2, self.x_of(s + min(fi, d)))
            c.create_line(x1 + 1, y2 - 1, xe, y1 + 1, fill="#ffffff", width=1)
        if fo > 0.02 and wpx > 12:
            xs_ = max(x1, self.x_of(s + d - min(fo, d)))
            c.create_line(xs_, y1 + 1, x2 - 1, y2 - 1, fill="#ffffff", width=1)

        # trim handles on selected clip
        if selected and wpx > 16:
            hh = max(10.0, (y2 - y1) - 14)
            yc = (y1 + y2) / 2.0
            c.create_rectangle(x1 + 1, yc - hh / 2, x1 + 4, yc + hh / 2, fill=COLORS["select"], outline="")
            c.create_rectangle(x2 - 4, yc - hh / 2, x2 - 1, yc + hh / 2, fill=COLORS["select"], outline="")

    def _draw_ghost(self, ghost: dict, proj, track: dict, ry: float, rh: float):
        c = self.canvas
        s = ghost.get("start", 0.0)
        d = ghost.get("dur", 0.0)
        x1 = self.x_of(s) + 1
        x2 = self.x_of(s + d) - 1
        y1 = ry + 5
        y2 = ry + rh - 5
        clip = proj.clip_by_id(ghost.get("clip_id", "")) or {}
        key = self._clip_fill_key(clip, track, proj)
        ok = ghost.get("ok", True)
        fill = CLIP_FILLS_SEL.get(key, "#3875b8") if ok else "#6b2b2b"
        outline = COLORS["select"] if ok else COLORS["danger"]
        if x2 - x1 >= 6:
            round_rect(c, x1, y1, x2, y2, 5, fill=fill, outline=outline, width=2)
        else:
            c.create_rectangle(x1, y1, x2, y2, fill=fill, outline=outline, width=2)
        if ghost.get("mode") == "move":
            label, _info = self._clip_label(clip, proj)
            maxchars = int(max(1, (x2 - x1 - 16) / 6.3))
            if len(label) > maxchars:
                label = label[: max(1, maxchars - 1)] + "…"
            if x2 - x1 > 24:
                c.create_text(x1 + 7, y1 + 5, text=label, anchor="nw", fill="#ffffff",
                              font=("Segoe UI", 8, "bold"))
        if ghost.get("mode") in ("trim_l", "trim_r"):
            xe = x1 if ghost.get("mode") == "trim_l" else x2
            c.create_line(xe, ry + 1, xe, ry + rh - 1, fill=COLORS["select"], width=2)

    def _draw_markers(self, proj):
        c = self.canvas
        for i, mk in enumerate(proj.data.get("markers", []) or []):
            try:
                t = float(mk.get("t", 0.0))
            except Exception:
                continue
            x = self.x_of(t)
            if x < -10 or x > self._content_w + 10:
                continue
            c.create_line(x, RULER_H, x, self._content_h, fill="#ffd166", dash=(4, 4))
            r = 4.5
            c.create_polygon(x, RULER_H - r, x + r, RULER_H, x, RULER_H + r, x - r, RULER_H,
                             fill="#ffd166", outline="#15171b")
            label = str(mk.get("label") or f"M{i + 1}")
            c.create_text(x + 7, RULER_H + 4, text=label, anchor="nw", fill="#ffe6a3",
                          font=("Segoe UI", 7, "bold"))

    def _draw_playhead(self, proj):
        c = self.canvas
        x = self.x_of(float(self.app.playhead))
        self._ph_line = c.create_line(x, 0, x, self._content_h, fill=COLORS["playhead"], width=1.5)
        self._ph_head = c.create_polygon(x - 6, 0, x + 6, 0, x, 10, fill=COLORS["playhead"], outline="")
        self._ph_bg = c.create_rectangle(x + 8, 2, x + 48, 15, fill="#2b2f37", outline="")
        self._ph_txt = c.create_text(x + 11, 8.5, text=f"{float(self.app.playhead):.2f}s", anchor="w",
                                     fill="#ffd6d6", font=("Segoe UI", 7, "bold"))

    def _draw_head(self):
        proj = self.app.project
        hc = self.head
        hc.delete("all")
        self._head_hits = []
        rows, _ = self._layout_rows(proj)
        hc.create_rectangle(0, 0, HEAD_W, RULER_H, fill="#1a1c20", outline="")
        if getattr(self, "show_ruler", True):
            hc.create_text(10, RULER_H / 2, text="TRACKS", anchor="w", fill="#7d8492",
                           font=("Segoe UI", 7, "bold"))
        hc.create_line(0, RULER_H - 0.5, HEAD_W, RULER_H - 0.5, fill="#2e3138")
        for idx, (tr, ry, rh) in enumerate(rows):
            active = tr["id"] == getattr(self.app, "active_track_id", None)
            bg = "#2a2e37" if active else ("#1e2024" if idx % 2 == 0 else "#1a1c20")
            hc.create_rectangle(0, ry, HEAD_W, ry + rh, fill=bg, outline="")
            hc.create_line(0, ry + rh - 0.5, HEAD_W, ry + rh - 0.5, fill="#2a2d34")
            if active:
                hc.create_rectangle(0, ry + 1, 3, ry + rh - 1, fill=COLORS["accent"], outline="")
            kind = tr.get("kind", "video")
            dim = bool(tr.get("hidden")) and kind != "audio"
            hc.create_text(10, ry + rh / 2 - 5, text=tr.get("name", kind), anchor="w",
                           fill="#7f8796" if dim else COLORS["text"], font=("Segoe UI", 8, "bold"))
            kind_lbl = {"video": "main video", "overlay": "overlay", "text": "titles", "audio": "audio"}.get(kind, kind)
            if tr.get("locked"):
                kind_lbl += " · locked"
            hc.create_text(10, ry + rh / 2 + 7, text=kind_lbl, anchor="w", fill=COLORS["muted"],
                           font=("Segoe UI", 7))

            # buttons: visibility (not for audio), mute, lock
            bx = HEAD_W - 60
            yc = ry + rh / 2
            if kind != "audio":
                vis = not tr.get("hidden")
                self._head_button(hc, bx, yc, "◉" if vis else "○", "#3a4152" if vis else "#5a2a2a",
                                  "#dfe6f3" if vis else "#ffb3b3")
                self._head_hits.append((bx - 9, yc - 9, bx + 9, yc + 9, tr["id"], "hidden"))
            else:
                self._head_button(hc, bx, yc, "♪", "#26313b", "#7fd8a4")
                self._head_hits.append((bx - 9, yc - 9, bx + 9, yc + 9, tr["id"], "sound"))
            bx += 21
            muted = bool(tr.get("muted"))
            self._head_button(hc, bx, yc, "M", "#b3261e" if muted else "#343a47",
                              "#ffffff" if muted else "#aeb7c6")
            self._head_hits.append((bx - 9, yc - 9, bx + 9, yc + 9, tr["id"], "muted"))
            bx += 21
            locked = bool(tr.get("locked"))
            self._head_button(hc, bx, yc, "L", "#f0b429" if locked else "#343a47",
                              "#1a1c20" if locked else "#aeb7c6")
            self._head_hits.append((bx - 9, yc - 9, bx + 9, yc + 9, tr["id"], "locked"))
        # "+" button below the last track (only when there is vertical room for it)
        y_plus = (rows[-1][1] + rows[-1][2]) if rows else RULER_H
        py = y_plus + 16
        if py + 10 <= self._content_h:
            hc.create_oval(17, py - 9, 35, py + 9, fill="#23262c", outline="#3a3f47")
            hc.create_text(26, py, text="＋", fill="#c3c9d2", font=("Segoe UI Symbol", 9, "bold"))
            self._head_hits.append((12, py - 12, 40, py + 12, "__add_track__", "add_track"))

    def _head_button(self, hc, cx, cy, text, bg, fg):
        round_rect(hc, cx - 8, cy - 8, cx + 8, cy + 8, 4, fill=bg, outline="")
        hc.create_text(cx, cy, text=text, fill=fg, font=("Segoe UI", 7, "bold"))

    # ------------------------------------------------------------ playhead
    def set_playhead(self, t: float, auto_scroll: bool = False):
        if not self._ph_line or not self.canvas.type(self._ph_line):
            self.refresh()
            return
        x = self.x_of(float(t))
        try:
            self.canvas.coords(self._ph_line, x, 0, x, self._content_h)
            self.canvas.coords(self._ph_head, x - 6, 0, x + 6, 0, x, 10)
            if self._ph_bg:
                self.canvas.coords(self._ph_bg, x + 8, 2, x + 48, 15)
            if self._ph_txt:
                self.canvas.coords(self._ph_txt, x + 11, 8.5)
                self.canvas.itemconfigure(self._ph_txt, text=f"{float(t):.2f}s")
        except Exception:
            self.refresh()
            return
        if auto_scroll:
            self._ensure_visible(x)

    def _ensure_visible(self, x: float):
        c = self.canvas
        try:
            left = c.canvasx(0)
            width = c.winfo_width()
            margin = 30
            if x > left + width - margin or x < left + 4:
                target = max(0.0, x - margin - 10) / max(1.0, self._content_w - width) if self._content_w > width else 0.0
                if self._content_w <= width:
                    return
                c.xview_moveto(max(0.0, min(1.0, target)))
        except Exception:
            pass

    # ------------------------------------------------------------- geometry
    def _track_row_at(self, cy: float):
        for tr, ry, rh in self._rows:
            if ry <= cy < ry + rh:
                return tr, ry, rh
        return None

    def _clip_at(self, tr: dict, cx: float, cy: float, ry: float, rh: float):
        if not (ry + 4 <= cy <= ry + rh - 4):
            return None
        t = self.t_of(cx)
        hits = [c for c in self.app.project.sorted_clips(tr)
                if float(c["start"]) <= t <= float(c["start"]) + float(c["duration"])]
        return hits[-1] if hits else None

    def _snap_points(self, proj, exclude_clip_id: str | None) -> list[float]:
        edges_only = bool(getattr(self.app, "snap_edges_only", False))
        pts: list[float] = [0.0]
        if not edges_only:
            pts.append(float(self.app.playhead))
            for mk in proj.data.get("markers", []) or []:
                try:
                    pts.append(float(mk.get("t", 0.0)))
                except Exception:
                    pass
        for tr in proj.tracks:
            for c in tr["clips"]:
                if c["id"] == exclude_clip_id:
                    continue
                pts.append(float(c["start"]))
                pts.append(float(c["start"]) + float(c["duration"]))
        return pts

    def _snap_value(self, value: float, pts: list[float]) -> float:
        th = SNAP_PX / max(1.0, self.pps)
        best = None
        for p in pts:
            d = abs(value - p)
            if d <= th and (best is None or d < best[0]):
                best = (d, p)
        return best[1] if best else value

    def _snap_span(self, start: float, dur: float, pts: list[float]) -> float:
        th = SNAP_PX / max(1.0, self.pps)
        best = None
        for p in pts:
            ds = abs(start - p)
            if ds <= th and (best is None or ds < best[0]):
                best = (ds, p - start)
            de = abs(start + dur - p)
            if de <= th and (best is None or de < best[0]):
                best = (de, p - start - dur)
        if best is not None and start + best[1] >= 0.0:
            start = start + best[1]
        return start

    def _begin_drag_undo(self, d: dict, label: str):
        if not d.get("undo_pushed"):
            self.app.push_undo(label)
            d["undo_pushed"] = True

    # ------------------------------------------------------------- pointer
    def _scrub_to(self, cx: float):
        proj = self.app.project
        fps = proj.fps
        t = max(0.0, self.t_of(cx))
        dur = proj.timeline_duration()
        t = min(t, max(dur, 0.0))
        t = round(t * fps) / fps
        self.app.seek(t, source="timeline")

    def _on_press(self, e):
        c = self.canvas
        cx, cy = c.canvasx(e.x), c.canvasy(e.y)
        proj = self.app.project
        self.canvas.focus_set()
        if cy <= RULER_H:
            for i, mk in enumerate(proj.data.get("markers", []) or []):
                mx = self.x_of(float(mk.get("t", 0.0)))
                if abs(cx - mx) <= 7:
                    self._drag = {"mode": "marker", "index": i, "moved": False,
                                  "undo_pushed": False, "press_x": cx}
                    return "break"
            self._drag = {"mode": "scrub"}
            self._scrub_to(cx)
            return "break"
        hit = self._track_row_at(cy)
        if hit is None:
            self.app.select_clip(None)
            return "break"
        tr, ry, rh = hit
        if getattr(self.app, "active_track_id", None) != tr["id"]:
            self.app.set_active_track(tr["id"])
        if tr.get("locked"):
            self.app.set_status("Track is locked")
            return "break"
        clip = self._clip_at(tr, cx, cy, ry, rh)
        if clip is None:
            self.app.select_clip(None)
            return "break"
        if self.app.selection != clip["id"]:
            self.app.select_clip(clip["id"])
        x1 = self.x_of(float(clip["start"]))
        x2 = self.x_of(float(clip["start"]) + float(clip["duration"]))
        mode = "move"
        if x2 - x1 > 18:
            if cx - x1 <= EDGE_PX:
                mode = "trim_l"
            elif x2 - cx <= EDGE_PX:
                mode = "trim_r"
        self._drag = {
            "mode": mode,
            "clip_id": clip["id"],
            "track_id": tr["id"],
            "press_t": self.t_of(cx),
            "press_x": cx,
            "press_y": cy,
            "orig_start": float(clip["start"]),
            "orig_dur": float(clip["duration"]),
            "orig_in": float(clip.get("in", 0.0)),
            "moved": False,
            "undo_pushed": False,
            "ghost": None,
        }
        return "break"

    def _on_motion(self, e):
        d = self._drag
        if not d:
            return "break"
        c = self.canvas
        cx, cy = c.canvasx(e.x), c.canvasy(e.y)
        proj = self.app.project
        fps = proj.fps
        mode = d["mode"]
        if mode == "scrub":
            self._scrub_to(cx)
            return "break"
        if mode == "marker":
            if abs(cx - d["press_x"]) < 3:
                return "break"
            self._begin_drag_undo(d, "Move marker")
            t = max(0.0, self.t_of(cx))
            if self.snap_var.get():
                t = self._snap_value(t, self._snap_points(proj, None))
            markers = proj.data.get("markers", [])
            if 0 <= d["index"] < len(markers):
                markers[d["index"]]["t"] = round(max(0.0, t), 3)
            d["moved"] = True
            self.refresh()
            return "break"
        if not d["moved"]:
            if abs(cx - d["press_x"]) < 4 and abs(cy - d["press_y"]) < 4:
                return "break"
            d["moved"] = True
            self._begin_drag_undo(d, "Move clip" if mode == "move" else "Trim clip")
        clip = proj.clip_by_id(d["clip_id"])
        if clip is None:
            return "break"
        t = self.t_of(cx)
        dt = t - d["press_t"]
        pts = self._snap_points(proj, clip["id"]) if self.snap_var.get() else []
        start0, dur = d["orig_start"], d["orig_dur"]
        speed = float(clip.get("speed", 1.0) or 1.0)

        if mode == "move":
            ns = max(0.0, start0 + dt)
            if pts:
                ns = self._snap_span(ns, dur, pts)
            ns = max(0.0, round(ns * fps) / fps)
            target = self._track_row_at(cy)
            target = target[0] if target else None
            ok = True
            if target is None:
                target = proj.track(d["track_id"])
                ok = False
            elif target["kind"] not in proj.compatible_kinds(clip) or target.get("locked"):
                ok = False
            if ok and proj.overlaps(target, ns, dur, ignore_id=clip["id"]):
                ok = False
            if target is None:
                return "break"
            d["ghost"] = {"clip_id": clip["id"], "track_id": target["id"], "start": ns,
                          "dur": dur, "mode": "move", "ok": ok}
        elif mode == "trim_r":
            end = start0 + max(0.05, dur + dt)
            if pts:
                end = self._snap_value(end, [p for p in pts if p > start0 + 0.08])
            new_dur = max(0.1, end - start0)
            # cannot run into the next clip on the same track
            track = proj.track(d["track_id"])
            next_starts = [float(c["start"]) for c in track["clips"]
                           if c["id"] != clip["id"] and float(c["start"]) >= start0 + 0.001]
            if next_starts:
                new_dur = min(new_dur, min(next_starts) - start0)
            # cannot exceed available source media
            if clip.get("type") != "text":
                media = proj.media_info(clip.get("media_id"))
                if media and media.get("type") != "image" and float(media.get("duration") or 0) > 0:
                    avail = (float(media["duration"]) - float(clip.get("in", 0.0))) / max(0.01, speed)
                    new_dur = min(new_dur, max(0.1, avail))
            new_dur = max(0.1, round(new_dur * fps) / fps)
            d["ghost"] = {"clip_id": clip["id"], "track_id": d["track_id"], "start": start0,
                          "dur": new_dur, "mode": "trim_r", "ok": True}
        elif mode == "trim_l":
            end_fixed = start0 + dur
            new_start = start0 + dt
            low = 0.0
            track = proj.track(d["track_id"])
            prev_ends = [float(c["start"]) + float(c["duration"]) for c in track["clips"]
                         if c["id"] != clip["id"] and float(c["start"]) + float(c["duration"]) <= start0 + 0.005]
            if prev_ends:
                low = max(low, max(prev_ends))
            if clip.get("type") != "text":
                media = proj.media_info(clip.get("media_id"))
                if media and media.get("type") != "image":
                    low = max(low, start0 - float(clip.get("in", 0.0)) / max(0.01, speed))
            high = end_fixed - 0.1
            new_start = min(max(new_start, low), high)
            if pts:
                new_start = self._snap_value(new_start, pts)
                new_start = min(max(new_start, low), high)
            new_start = max(low, min(high, round(new_start * fps) / fps))
            d["ghost"] = {"clip_id": clip["id"], "track_id": d["track_id"], "start": new_start,
                          "dur": end_fixed - new_start, "mode": "trim_l", "ok": True}
        self.refresh()
        return "break"

    def _on_release(self, e):
        d = self._drag
        if not d:
            return "break"
        self._drag = None
        mode = d["mode"]
        proj = self.app.project
        if mode == "scrub":
            return "break"
        if mode == "marker":
            if d["moved"]:
                self.app.mark_dirty()
                self.app.after_edit("Move marker", invalidate=False, refresh=("timeline",))
            return "break"
        if not d["moved"]:
            return "break"
        g = d.get("ghost")
        if not g or not g.get("ok", False):
            self.app.set_status("Move cancelled — target position is occupied or the track is not compatible")
            if d.get("undo_pushed"):
                self.app.discard_last_undo()
            self.refresh()
            return "break"
        clip = proj.clip_by_id(d["clip_id"])
        if clip is None:
            return "break"
        if mode == "move":
            old_tr = proj.track(d["track_id"])
            new_tr = proj.track(g["track_id"])
            if old_tr is None or new_tr is None:
                return "break"
            if old_tr["id"] != new_tr["id"] and clip in old_tr["clips"]:
                old_tr["clips"].remove(clip)
                new_tr["clips"].append(clip)
            clip["start"] = round(max(0.0, g["start"]), 3)
            new_tr["clips"].sort(key=lambda c: (float(c["start"]), float(c["duration"])))
        elif mode == "trim_r":
            clip["duration"] = round(max(0.05, g["dur"]), 3)
        elif mode == "trim_l":
            ns = round(max(0.0, g["start"]), 3)
            end_fixed = d["orig_start"] + d["orig_dur"]
            delta = ns - d["orig_start"]
            speed = float(clip.get("speed", 1.0) or 1.0)
            if clip.get("type") != "text":
                media = proj.media_info(clip.get("media_id")) or {}
                if media.get("type") != "image":
                    clip["in"] = max(0.0, float(d["orig_in"]) + delta * speed)
            clip["start"] = ns
            clip["duration"] = round(max(0.05, end_fixed - ns), 3)
        label = {"move": "Move clip", "trim_r": "Trim clip", "trim_l": "Trim clip"}[mode]
        self.app.after_edit(label)
        return "break"

    def _on_double(self, e):
        c = self.canvas
        cx, cy = c.canvasx(e.x), c.canvasy(e.y)
        proj = self.app.project
        if cy <= RULER_H:
            for i, mk in enumerate(proj.data.get("markers", []) or []):
                if abs(cx - self.x_of(float(mk.get("t", 0.0)))) <= 8:
                    self.app.rename_marker(i)
                    return "break"
            self.app.add_marker_at(self.t_of(cx))
            return "break"
        hit = self._track_row_at(cy)
        if hit is not None:
            tr, ry, rh = hit
            clip = self._clip_at(tr, cx, cy, ry, rh)
            if clip is not None:
                self.app.on_clip_double(clip)
        return "break"

    def _on_context(self, e):
        c = self.canvas
        cx, cy = c.canvasx(e.x), c.canvasy(e.y)
        proj = self.app.project
        clip = None
        track = None
        if cy > RULER_H:
            hit = self._track_row_at(cy)
            if hit is not None:
                track, ry, rh = hit
                clip = self._clip_at(track, cx, cy, ry, rh)
        if clip is not None and self.app.selection != clip["id"]:
            self.app.select_clip(clip["id"])
        m = tk.Menu(self.canvas, tearoff=0)
        if clip is not None:
            m.add_command(label="Split at Playhead   Ctrl+B", command=self.app.split_selected)
            m.add_command(label="Duplicate   Ctrl+D", command=self.app.duplicate_selected)
            m.add_command(label="Copy   Ctrl+C", command=self.app.copy_selected)
            m.add_command(label="Cut   Ctrl+X", command=self.app.cut_selected)
            m.add_separator()
            m.add_command(label="Delete   Del", command=lambda: self.app.delete_selected(ripple=False))
            m.add_command(label="Ripple Delete   Shift+Del", command=lambda: self.app.delete_selected(ripple=True))
            m.add_command(label="Close Gap   Alt+Del", command=self.app.close_gap_selected)
            m.add_separator()
            trn = clip.get("transition_out")
            if isinstance(trn, dict) and trn.get("name"):
                m.add_command(label=f"Remove Transition “{trn['name']}”", command=self.app.remove_transition)
            m.add_command(label="Open in Inspector", command=lambda: self.app.focus_inspector_for(clip))
        else:
            m.add_command(label="Paste at Playhead   Ctrl+V", command=self.app.paste_at_playhead,
                          state=("normal" if self.app.clipboard else "disabled"))
            m.add_command(label="Add Marker Here", command=lambda: self.app.add_marker_at(self.t_of(cx)))
            if track is not None:
                m.add_separator()
                if track["kind"] != "audio":
                    m.add_command(label=("Show Track" if track.get("hidden") else "Hide Track"),
                                  command=lambda t=track["id"]: self.app.toggle_track_flag(t, "hidden"))
                m.add_command(label=("Unmute Track" if track.get("muted") else "Mute Track"),
                              command=lambda t=track["id"]: self.app.toggle_track_flag(t, "muted"))
                m.add_command(label=("Unlock Track" if track.get("locked") else "Lock Track"),
                              command=lambda t=track["id"]: self.app.toggle_track_flag(t, "locked"))
                if track["kind"] != "video":
                    m.add_command(label="Delete Track", command=lambda t=track["id"]: self.app.delete_track(t))
        try:
            m.tk_popup(e.x_root, e.y_root)
        finally:
            try:
                m.grab_release()
            except Exception:
                pass
        return "break"

    def _on_head_click(self, e):
        hx, hy = e.x, self.head.canvasy(e.y)
        for x1, y1, x2, y2, tid, act in self._head_hits:
            if x1 <= hx <= x2 and y1 <= hy <= y2:
                if act == "add_track":
                    m = tk.Menu(self, tearoff=0)
                    m.add_command(label="Add Overlay Track", command=lambda: self.app.add_track("overlay"))
                    m.add_command(label="Add Text Track", command=lambda: self.app.add_track("text"))
                    m.add_command(label="Add Audio Track", command=lambda: self.app.add_track("audio"))
                    try:
                        m.tk_popup(e.x_root, e.y_root)
                    finally:
                        m.grab_release()
                elif act == "sound":
                    self.app.set_status("Audio tracks mix into the program output")
                else:
                    self.app.toggle_track_flag(tid, act)
                return "break"
        hit = self._track_row_at(hy)
        if hit is not None:
            self.app.set_active_track(hit[0]["id"])
        return "break"

    # ------------------------------------------------------------ zoom/wheel
    def zoom_by(self, factor: float):
        c = self.canvas
        try:
            ww = max(60, c.winfo_width())
            ax = self.x_of(self.app.playhead) - c.canvasx(0)
            if 20 <= ax <= ww - 20:
                at = self.app.playhead
            else:
                ax = ww / 2.0
                at = self.t_of(c.canvasx(0) + ax)
            self.set_zoom(self.pps * factor, anchor_t=at, anchor_x=ax)
        except Exception:
            self.set_zoom(self.pps * factor)

    def set_zoom(self, pps: float, anchor_t: float | None = None, anchor_x: float | None = None):
        new = max(ZOOM_MIN, min(ZOOM_MAX, float(pps)))
        if abs(new - self.pps) < 1e-6 and anchor_t is None:
            return
        self.app.zoom = new
        self.pps = new
        self.refresh()
        if anchor_t is not None and anchor_x is not None:
            try:
                left_px = LEFT_PAD + anchor_t * self.pps - anchor_x
                frac = max(0.0, min(1.0, left_px / max(1.0, float(self._content_w))))
                self.canvas.xview_moveto(frac)
            except Exception:
                pass

    def zoom_fit(self):
        proj = self.app.project
        w = max(260, self.canvas.winfo_width())
        dur = max(proj.timeline_duration() + 0.5, 5.0)
        pps = (w - LEFT_PAD * 2 - 14) / max(0.5, dur)
        self.app.zoom = max(ZOOM_MIN, min(ZOOM_MAX, pps))
        self.refresh()
        try:
            self.canvas.xview_moveto(0.0)
        except Exception:
            pass

    def _on_wheel(self, e):
        state = getattr(e, "state", 0) or 0
        delta = getattr(e, "delta", 0) or 0
        if delta == 0:
            return "break"
        steps = delta / 120.0
        if state & 0x0004:  # Ctrl: zoom around pointer
            c = self.canvas
            ax = c.canvasx(e.x)
            at = max(0.0, self.t_of(ax))
            self.set_zoom(self.pps * (1.16 ** steps), anchor_t=at, anchor_x=e.x)
        elif state & 0x0001:  # Shift: scroll horizontally
            self.canvas.xview_scroll(int(round(-steps * 4)), "units")
        else:
            self.canvas.yview_scroll(int(round(-steps * 2)), "units")
            self._sync_head_y()
        return "break"
