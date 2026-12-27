"""Program monitor: cached preview rendering, scrubbing and real-time playback."""
from __future__ import annotations

import copy
import queue
import threading
import time
import tkinter as tk
from tkinter import ttk

from .. import render
from ..config import COLORS, PREVIEW_CACHE
from ..ffgraph import even
from ..project import Project
from .theme import timecode

RENDER_WIDTH = 480


class PreviewMonitor(ttk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent, style="Panel.TFrame")
        self.app = app
        self.root = app.root
        # render state
        self.rev = 0
        self.stale = True
        self.ready = False
        self.rendering = False
        self.pending_play = False
        self._cancel: threading.Event | None = None
        self._progress = [0.0]
        self._q: queue.Queue = queue.Queue()
        self._debounce = None
        self._poll_id = None
        self._seek_id = None
        # playback state
        self.playing = False
        self._reader: render.FrameReader | None = None
        self._audio_proc = None
        self._tick_id = None
        self._play_from = 0.0
        self._play_k = 0
        self._play_t0 = 0.0
        self.loop = tk.BooleanVar(value=False)
        self._quality = "Full"
        # visuals
        self._disp_w, self._disp_h = 480, 270
        self._ren_w, self._ren_h = 480, 270
        self._frame_img: tk.PhotoImage | None = None
        self._has_frame = False
        self._img_id = None
        self._build_ui()
        self.refresh_project(initial=True)

    # ------------------------------------------------------------------ UI
    def _build_ui(self):
        # ---- Filmora-style monitor tab strip: Timeline | Source ... Full
        strip = tk.Frame(self, bg=COLORS["panel"], height=34)
        strip.pack(fill="x")
        strip.pack_propagate(False)
        tabs = tk.Frame(strip, bg=COLORS["panel"])
        tabs.pack(side="left")
        for label, active, cmd in (("Timeline", True, None),
                                   ("Source", False, lambda: self.app.set_status(
                                       "Source monitor is not available — the Timeline preview shows your edit."))):
            box = tk.Frame(tabs, bg=COLORS["panel"], cursor=("hand2" if cmd else "arrow"))
            box.pack(side="left", padx=(8, 0))
            lbl = tk.Label(box, text=label, bg=COLORS["panel"],
                           fg=(COLORS["text"] if active else COLORS["muted"]),
                           font=("Segoe UI", 9, "bold" if active else "normal"))
            lbl.pack(padx=6, pady=(7, 2))
            underline = tk.Frame(box, bg=(COLORS["accent"] if active else COLORS["panel"]),
                                 height=2, width=56)
            underline.pack(fill="x")
            if cmd is not None:
                lbl.bind("<Button-1>", lambda _e, c=cmd: c())
                underline.bind("<Button-1>", lambda _e, c=cmd: c())
                box.bind("<Button-1>", lambda _e, c=cmd: c())
        self.status_lbl = tk.Label(strip, text="", bg=COLORS["panel"], fg=COLORS["muted"],
                                   font=("Segoe UI", 8), anchor="w")
        self.status_lbl.pack(side="left", padx=(10, 0))
        self.info_lbl = tk.Label(strip, text="", bg=COLORS["panel"], fg=COLORS["muted"],
                                 font=("Segoe UI", 8))
        self.info_lbl.pack(side="right", padx=(6, 10))
        tk.Label(strip, text="Full ⌄", bg=COLORS["panel"], fg="#c3c9d2",
                 font=("Segoe UI", 8, "bold")).pack(side="right", padx=(4, 12))

        # ---- stage
        self.holder = tk.Frame(self, bg="#0f1012", highlightthickness=0, height=self._disp_h + 22)
        self.holder.pack(fill="both", expand=True)
        self.canvas = tk.Canvas(self.holder, bg="#000000", highlightthickness=1,
                                highlightbackground="#2a2e35", bd=0, width=self._disp_w,
                                height=self._disp_h)
        self.canvas.place(relx=0.5, rely=0.5, anchor="center")
        self.canvas.bind("<Button-1>", lambda _e: self.toggle_play())
        self._img_id = self.canvas.create_image(0, 0, anchor="nw", tags="img")

        # ---- transport bar
        bar = tk.Frame(self, bg=COLORS["panel"], height=44)
        bar.pack(fill="x")
        bar.pack_propagate(False)
        tk.Frame(self, bg=COLORS["border"], height=1).pack(fill="x", before=bar)

        self.time_lbl = tk.Label(bar, text="00:00:00 / 00:00:00", bg=COLORS["panel"],
                                 fg=COLORS["text"], font=("Consolas", 10))
        self.time_lbl.pack(side="left", padx=(12, 8))

        ctr = tk.Frame(bar, bg=COLORS["panel"])
        ctr.pack(side="left")

        def tb(parent, text, cmd, width=3, accent=False, size=10):
            b = tk.Button(parent, text=text, command=cmd, bd=0, relief="flat", cursor="hand2",
                          bg=(COLORS["accent"] if accent else COLORS["panel"]),
                          fg=(COLORS["accent_ink"] if accent else "#c9ced6"),
                          activebackground=(COLORS["accent_hover"] if accent else COLORS["panel3"]),
                          activeforeground=(COLORS["accent_ink"] if accent else "#ffffff"),
                          font=("Segoe UI", size, "bold" if accent else "normal"),
                          width=width, pady=2, highlightthickness=0)
            b.pack(side="left", padx=2)
            return b

        tb(ctr, "⏮", self.to_start)
        tb(ctr, "⏪", lambda: self.step(-1))
        self.play_btn = tb(ctr, "▶", self.toggle_play, width=4, accent=True, size=11)
        tb(ctr, "⏩", lambda: self.step(1))
        tb(ctr, "⏭", self.to_end)

        tk.Checkbutton(bar, text="Loop", variable=self.loop, bg=COLORS["panel"], fg=COLORS["muted"],
                       selectcolor=COLORS["panel2"], activebackground=COLORS["panel"],
                       activeforeground=COLORS["text"], font=("Segoe UI", 8), bd=0,
                       highlightthickness=0).pack(side="right", padx=(4, 8))

    # ------------------------------------------------------------ geometry
    def _rw(self) -> int:
        return {"Full": RENDER_WIDTH, "Half": 320, "Quarter": 240}.get(
            getattr(self, "_quality", "Full"), RENDER_WIDTH)

    def set_quality(self, quality: str):
        q = str(quality or "Full")
        if q == getattr(self, "_quality", "Full"):
            return
        self._quality = q
        self.refresh_project()

    def _compute_dims(self):
        proj = self.app.project
        ren_w = even(self._rw(), 64)
        ren_h = even(round(self._rw() * proj.height / max(1, proj.width)), 64)
        # Fit the stage into the middle column of the window so it never clips on small screens.
        avail_w, avail_h = 600.0, 270.0
        try:
            geo = str(self.root.winfo_geometry())
            ww = self.root.winfo_width()
            if ww <= 1 and "x" in geo:
                ww = int(geo.split("x")[0])
            wh = self.root.winfo_height()
            if wh <= 1 and "x" in geo:
                wh = int(geo.split("x")[1].split("+")[0])
            if ww > 200:
                avail_w = max(220.0, ww - 486 - 286 - 52)
            if wh > 200:
                # Upper row gets 4/7 of the space below the header/status bars; leave
                # room for the monitor strip, transport bar and stage margins so the
                # timeline below can show all five default tracks at 1366×768.
                avail_h = max(120.0, (wh - 68) * (4.0 / 7.0) - 104)
        except Exception:
            pass
        scale = min(1.0, avail_w / ren_w, avail_h / ren_h)
        dw = max(160, int(round(ren_w * scale)) & ~1)
        dh = max(90, int(round(ren_h * scale)) & ~1)
        return ren_w, ren_h, dw, dh

    def refresh_project(self, initial: bool = False):
        """Call after new/open project or project setting changes."""
        self.stop_playback()
        self.pending_play = False
        if self._cancel is not None:
            self._cancel.set()
        proj = self.app.project
        ren_w, ren_h, dw, dh = self._compute_dims()
        changed = (dw, dh) != (self._disp_w, self._disp_h)
        self._ren_w, self._ren_h, self._disp_w, self._disp_h = ren_w, ren_h, dw, dh
        if changed:
            self.canvas.configure(width=dw + 2, height=dh + 2)
            self.holder.configure(height=dh + 22)
            self.canvas.delete("all")
            self._img_id = self.canvas.create_image(0, 0, anchor="nw", tags="img")
            self._frame_img = None
            self._has_frame = False
        fps = proj.fps
        fps_txt = f"{fps:.3f}".rstrip("0").rstrip(".")
        self.info_lbl.configure(text=f"{proj.width}×{proj.height} · {fps_txt} fps · preview {dw}×{dh}")
        self.ready = False
        self.stale = True
        self.rev += 1
        self._cancel_pending_debounce()
        # reuse a matching cached preview if available
        if PREVIEW_CACHE.is_file() and render.preview_is_current(proj, self._rw()):
            self.ready = True
            self.stale = False
            self._set_status("Preview ready")
            self._display_frame_at(self.app.playhead, force=True)
            self.update_time_label()
        else:
            self._set_overlay("Preparing preview…", center=True)
            self._set_status("Queued preview render")
            self.invalidate(immediate=True)
            self.update_time_label()

    # ------------------------------------------------------------- overlay
    def _clear_overlay(self):
        self.canvas.delete("ovl")

    def _set_overlay(self, text: str, center: bool = False, w: int | None = None):
        self.canvas.delete("ovl")
        if not text:
            return
        w = w or self._disp_w
        h = self._disp_h
        if center and not self._has_frame:
            self.canvas.create_text(w // 2, h // 2, text=text, fill="#e8eaf0", font=("Segoe UI", 10, "bold"),
                                    width=max(120, w - 40), justify="center", tags="ovl")
        else:
            pad = 8
            tid = self.canvas.create_text(8, h - 8, text=text, anchor="sw", fill="#ffffff",
                                          font=("Segoe UI", 8, "bold"), tags="ovl")
            bbox = self.canvas.bbox(tid)
            if bbox:
                rid = self.canvas.create_rectangle(bbox[0] - 6, bbox[1] - 3, bbox[2] + 6, bbox[3] + 3,
                                                   fill="#101318", outline="#3a3f4b", tags="ovl")
                self.canvas.tag_lower(rid, tid)

    def _set_status(self, text: str):
        self.status_lbl.configure(text=text)

    def update_time_label(self, cur: float | None = None):
        proj = self.app.project
        fps = proj.fps
        t = self.app.playhead if cur is None else cur
        dur = proj.timeline_duration()
        self.time_lbl.configure(text=f"{timecode(t, fps)} / {timecode(dur, fps)}")

    # ------------------------------------------------------- frame display
    def _show_ppm(self, ppm: bytes):
        try:
            img = tk.PhotoImage(data=ppm)
        except Exception:
            return
        self._frame_img = img
        self._has_frame = True
        self.canvas.itemconfigure(self._img_id, image=img)
        self.canvas.tag_lower("img")
        self._draw_overlays()

    def _draw_overlays(self):
        """Safe zones + composition guides drawn above the frame."""
        c = self.canvas
        try:
            c.delete("ovl")
        except Exception:
            return
        dw, dh = max(10.0, float(self._disp_w)), max(10.0, float(self._disp_h))
        app = self.app
        if getattr(app, "show_safe", False):
            for m in (0.05, 0.10):
                c.create_rectangle(dw * m, dh * m, dw * (1 - m), dh * (1 - m),
                                   outline="#45b7f0", width=1, tags="ovl")
        for gv in getattr(app, "guides_v", []) or []:
            c.create_line(dw * float(gv), 0, dw * float(gv), dh,
                          fill="#45b7f0", width=1, dash=(6, 4), tags="ovl")
        for gh in getattr(app, "guides_h", []) or []:
            c.create_line(0, dh * float(gh), dw, dh * float(gh),
                          fill="#45b7f0", width=1, dash=(6, 4), tags="ovl")

    def _display_frame_at(self, t: float, force: bool = False):
        if not self.ready or not PREVIEW_CACHE.is_file():
            return
        raw = render.grab_frame(PREVIEW_CACHE, t, self._disp_w, self._disp_h)
        if raw:
            self._show_ppm(raw)
            if not self.rendering and not self.stale:
                self._clear_overlay()

    def on_external_seek(self, t: float):
        """Called by the app when the playhead is moved from timeline/toolbar."""
        self.update_time_label(t)
        if self.playing:
            return
        if self._seek_id is not None:
            try:
                self.root.after_cancel(self._seek_id)
            except Exception:
                pass
        self._seek_id = self.root.after(35, self._do_pending_seek)

    def _do_pending_seek(self):
        self._seek_id = None
        if not self.playing:
            self._display_frame_at(self.app.playhead)

    # ------------------------------------------------------- preview render
    def _cancel_pending_debounce(self):
        if self._debounce is not None:
            try:
                self.root.after_cancel(self._debounce)
            except Exception:
                pass
            self._debounce = None

    def invalidate(self, immediate: bool = False):
        """Project content changed: mark preview stale and schedule a re-render."""
        self.rev += 1
        self.stale = True
        if self.playing:
            self.stop_playback()
        if self._cancel is not None:
            self._cancel.set()
        self._cancel_pending_debounce()
        delay = 60 if immediate else 650
        self._debounce = self.root.after(delay, self._start_render)
        if self.ready and self._has_frame:
            self._set_overlay("Updating preview…", center=False)
        else:
            self._set_overlay("Preparing preview…", center=True)

    def _start_render(self):
        self._debounce = None
        if self.rendering:
            # wait for the in-flight render to unwind, then retry
            self._debounce = self.root.after(80, self._start_render)
            return
        if self.playing:
            self.stop_playback()
        proj = self.app.project
        snapshot = copy.deepcopy(proj.data)
        temp = Project(snapshot)
        rev = self.rev
        cancel = threading.Event()
        self._cancel = cancel
        self._progress[0] = 0.0
        self.rendering = True
        self._set_status("Rendering preview… 0%")

        def run():
            def prog(f, _sec):
                self._progress[0] = f
            res = render.render_preview(temp, width=self._rw(), progress=prog, cancel_event=cancel)
            self._q.put((rev, res))

        threading.Thread(target=run, daemon=True, name="cf-preview-render").start()
        if self._poll_id is None:
            self._poll_id = self.root.after(90, self._poll_render)

    def _poll_render(self):
        self._poll_id = None
        while True:
            try:
                rev, res = self._q.get_nowait()
            except queue.Empty:
                break
            # a result arrived: the single in-flight render is finished
            self.rendering = False
            self._cancel = None
            if rev != self.rev:
                # obsolete result (cancelled or finished before the latest edit)
                if self._debounce is None:
                    self._debounce = self.root.after(40, self._start_render)
                break
            if res.ok:
                self.ready = True
                self.stale = False
                self._set_status("Preview ready")
                self.update_time_label()
                if self.pending_play:
                    self.pending_play = False
                    self.start_playback()
                else:
                    self._clear_overlay()
                    self._display_frame_at(self.app.playhead, force=True)
                    self._set_overlay("", center=False)
            elif not res.cancelled:
                self.stale = True
                last = res.message.strip().splitlines()[-1] if res.message.strip() else "unknown error"
                self._set_status("Preview failed")
                self._has_frame = self._has_frame and PREVIEW_CACHE.is_file()
                self._set_overlay("Preview render failed\n" + last, center=True)
                self.app.set_status("Preview render failed: " + last)
            else:
                if self._debounce is None:
                    self._debounce = self.root.after(40, self._start_render)
        if self.rendering:
            pct = int(max(0.0, min(1.0, self._progress[0])) * 100)
            self._set_status(f"Rendering preview… {pct}%")
            if self.ready and self._has_frame and not self.stale:
                self._set_overlay(f"Rendering preview… {pct}%", center=False)
            elif not self._has_frame:
                self._set_overlay(f"Rendering preview… {pct}%", center=True)
            else:
                self._set_overlay(f"Updating preview… {pct}%", center=False)
            self._poll_id = self.root.after(100, self._poll_render)

    # ------------------------------------------------------------- playback
    def toggle_play(self):
        if self.playing:
            self.stop_playback()
            return
        if self.pending_play:
            self.pending_play = False
            self._set_status("Playback cancelled")
            return
        if not self.ready or self.stale:
            self.pending_play = True
            self._cancel_pending_debounce()
            if not self.rendering:
                self._set_status("Rendering preview before playback…")
            self._start_render()
            return
        dur = self.app.project.timeline_duration()
        if dur <= 0.05:
            return
        if self.app.playhead >= dur - 0.06:
            self.app.seek(0.0, source="player")
            self.update_time_label()
        self.start_playback()

    def start_playback(self):
        if not self.ready or self.stale or self.playing:
            return
        if not PREVIEW_CACHE.is_file():
            return
        dur = self.app.project.timeline_duration()
        if dur <= 0.05:
            return
        self._play_from = max(0.0, min(self.app.playhead, dur - 0.02))
        self._play_k = 0
        self._t0_origin = time.perf_counter()
        self._play_t0 = self._t0_origin
        self._reader = render.FrameReader(PREVIEW_CACHE, self._play_from, self._disp_w, self._disp_h)
        self._audio_proc = render.start_audio_playback(PREVIEW_CACHE, self._play_from)
        self.playing = True
        self.play_btn.configure(text="⏸")
        self._clear_overlay()
        self._set_status("Playing")
        self._tick()

    def _tick(self):
        self._tick_id = None
        if not self.playing:
            return
        now = time.perf_counter()
        proj = self.app.project
        fps = proj.fps
        dur = proj.timeline_duration()
        span = max(0.0, dur - self._play_from)
        total_frames = max(1, int(round(span * fps)))
        target = int((now - self._play_t0) * fps)
        if target >= total_frames:
            # make sure the final frame is seen
            self._finish_playback(reached_end=True)
            return
        if self._reader is None:
            self.stop_playback()
            return
        while self._play_k <= target:
            raw = self._reader.read()
            if raw is None:
                self._finish_playback(reached_end=True)
                return
            if self._play_k == target:
                self._show_ppm(raw)
            self._play_k += 1
        cur_t = min(dur, self._play_from + target / fps)
        self.app.seek(cur_t, source="player")
        self.time_lbl.configure(text=f"{timecode(cur_t, fps)} / {timecode(dur, fps)}")
        rng = getattr(self.app, "loop_out", None)
        if rng is not None and getattr(self.app, "loop_in", None) is not None \
                and cur_t >= float(rng) - 0.001 and float(rng) > float(self.app.loop_in):
            self.app.seek(float(self.app.loop_in), source="player")
            self._close_player()
            self.playing = False
            self.play_btn.configure(text="▶")
            self.start_playback()
            return
        next_due = self._play_t0 + (target + 1) / fps
        delay = int(max(4, min(40, (next_due - time.perf_counter()) * 1000)))
        self._tick_id = self.root.after(delay, self._tick)

    def _finish_playback(self, reached_end: bool = False):
        self._close_player()
        self.playing = False
        self.play_btn.configure(text="▶")
        proj = self.app.project
        dur = proj.timeline_duration()
        if reached_end:
            if getattr(self.app, "loop_out", None) is not None and getattr(self.app, "loop_in", None) is not None:
                self.app.seek(float(self.app.loop_in), source="player")
                self.update_time_label()
                self.start_playback()
                return
            if self.loop.get():
                self.app.seek(0.0, source="player")
                self.update_time_label()
                self.start_playback()
                return
            self.app.seek(dur, source="player")
            self.update_time_label()
            self._display_frame_at(max(0.0, dur - 0.06), force=True)
            self._set_status("Preview ready")
        else:
            self._set_status("Paused")

    def _close_player(self):
        if self._tick_id is not None:
            try:
                self.root.after_cancel(self._tick_id)
            except Exception:
                pass
            self._tick_id = None
        if self._reader is not None:
            self._reader.close()
            self._reader = None
        if self._audio_proc is not None:
            render.stop_process(self._audio_proc)
            self._audio_proc = None

    def stop_playback(self, to_end: bool = False):
        was = self.playing
        self._close_player()
        if was:
            self.playing = False
            self.play_btn.configure(text="▶")
            if to_end:
                self.app.seek(self.app.project.timeline_duration(), source="player")
                self._display_frame_at(max(0.0, self.app.playhead - 0.06), force=True)
            else:
                self._display_frame_at(self.app.playhead)
            self._set_status("Preview ready" if self.ready and not self.stale else "Preview updating…")
        elif to_end:
            self.app.seek(self.app.project.timeline_duration())
            self._display_frame_at(max(0.0, self.app.playhead - 0.06), force=True)

    # ---------------------------------------------------------- transport
    def step(self, frames: int):
        if self.playing:
            self.stop_playback()
        fps = self.app.project.fps
        t = round(self.app.playhead * fps) / fps + frames / fps
        self.app.seek(t)

    def to_start(self):
        if self.playing:
            self.stop_playback()
        self.app.seek(0.0)

    def to_end(self):
        if self.playing:
            self.stop_playback(to_end=True)
        else:
            self.app.seek(self.app.project.timeline_duration())

    def shutdown(self):
        self._cancel_pending_debounce()
        if self._cancel is not None:
            self._cancel.set()
        self._close_player()
        if self._poll_id is not None:
            try:
                self.root.after_cancel(self._poll_id)
            except Exception:
                pass
            self._poll_id = None
