"""Export dialog and modal helpers."""
from __future__ import annotations

import os
import queue
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from .. import render
from ..config import APP_NAME, COLORS, EXPORTS_DIR
from ..ffgraph import even
from ..project import Project

QUALITY_PRESETS = [
    ("Best quality  (CRF 16)", 16),
    ("High quality  (CRF 18)", 18),
    ("Balanced  (CRF 20)", 20),
    ("Smaller file  (CRF 23)", 23),
    ("Compact  (CRF 26)", 26),
]
ENCODER_SPEEDS = [
    ("Fast  (veryfast)", "veryfast"),
    ("Balanced  (medium)", "medium"),
    ("Smallest file  (slow)", "slow"),
]
CODECS = [
    ("H.264 / AVC  (most compatible)", "libx264"),
    ("H.265 / HEVC  (smaller files)", "libx265"),
]
AUDIO_BITRATES = ["128k", "192k", "256k", "320k"]


def ask_save_changes(parent, app) -> bool:
    """Return True when it is OK to continue (file saved or changes discarded)."""
    if not app.project.dirty:
        return True
    res = messagebox.askyesnocancel("Unsaved changes", f"Save changes to “{app.project.name}” before continuing?",
                                    parent=parent)
    if res is None:
        return False
    if res:
        return bool(app.save_project())
    return True


def center_window(win: tk.Toplevel, w: int, h: int, parent=None):
    win.update_idletasks()
    try:
        if parent is not None and parent.winfo_viewable():
            px, py = parent.winfo_rootx(), parent.winfo_rooty()
            pw, ph = parent.winfo_width(), parent.winfo_height()
            x = px + max(0, (pw - w) // 2)
            y = py + max(0, (ph - h) // 2)
        else:
            x = (win.winfo_screenwidth() - w) // 2
            y = (win.winfo_screenheight() - h) // 2
    except Exception:
        x = y = 80
    win.geometry(f"{w}x{h}+{max(0, x)}+{max(0, y)}")


def _res_options(proj) -> list[tuple[str, int, int]]:
    w0, h0 = int(proj.width), int(proj.height)
    landscape = w0 >= h0
    long0 = max(w0, h0)
    opts: list[tuple[str, int, int]] = []
    seen = set()
    for long_side in (long0, 1920, 1280, 854, 640):
        if long_side > max(long0, 1920):
            continue
        if landscape:
            w, h = long_side, even(int(round(long_side * h0 / max(1, w0))), 2)
        else:
            h, w = long_side, even(int(round(long_side * w0 / max(1, h0))), 2)
        if w < 64 or h < 64 or (w, h) in seen:
            continue
        seen.add((w, h))
        tag = ""
        if (w, h) == (w0, h0):
            tag = "  ·  Project"
        elif long_side == 1920:
            tag = "  ·  Full HD"
        elif long_side == 1280:
            tag = "  ·  HD"
        elif long_side == 854:
            tag = "  ·  SD"
        opts.append((f"{w}×{h}{tag}", w, h))
    return opts


class ExportDialog(tk.Toplevel):
    def __init__(self, parent, app):
        super().__init__(parent)
        self.app = app
        self.root = parent
        self.title("Export Movie")
        self.configure(bg=COLORS["panel"])
        try:
            self.transient(parent)
        except Exception:
            pass
        self.resizable(False, False)
        self._proj_snapshot = Project(app.snapshot_project())
        self._cancel: threading.Event | None = None
        self._q: queue.Queue = queue.Queue()
        self._running = False
        self._done = False
        self._out_path: str | None = None
        self._t0 = 0.0
        self._poll_id = None
        self._build_ui()
        center_window(self, 560, 470, parent)
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        try:
            self.grab_set()
        except Exception:
            pass
        self.bind("<Escape>", lambda _e: self._on_close())

    # ------------------------------------------------------------------ UI
    def _build_ui(self):
        proj = self._proj_snapshot
        pad = {"padx": 14}
        tk.Label(self, text="Export Movie", bg=COLORS["panel"], fg=COLORS["text"],
                 font=("Segoe UI", 13, "bold")).pack(anchor="w", pady=(12, 0), **pad)
        dur = proj.timeline_duration()
        fps = proj.fps
        tk.Label(self, text=f"“{proj.name}” · {dur:.2f} s · {proj.width}×{proj.height} @ {fps:g} fps",
                 bg=COLORS["panel"], fg=COLORS["muted"], font=("Segoe UI", 9)).pack(anchor="w", **pad)

        form = tk.Frame(self, bg=COLORS["panel"])
        form.pack(fill="x", pady=(10, 0), **pad)
        form.grid_columnconfigure(1, weight=1)

        def add_row(r: int, label: str) -> tk.Frame:
            tk.Label(form, text=label, bg=COLORS["panel"], fg=COLORS["text"], font=("Segoe UI", 9),
                     width=12, anchor="w").grid(row=r, column=0, sticky="w", pady=4)
            cell = tk.Frame(form, bg=COLORS["panel"])
            cell.grid(row=r, column=1, sticky="ew", pady=4)
            return cell

        # file
        cell = add_row(0, "File")
        self.file_var = tk.StringVar(value=str((EXPORTS_DIR / f"{_safe_name(proj.name)}.mp4").resolve()))
        ttk.Entry(cell, textvariable=self.file_var).pack(side="left", fill="x", expand=True, ipady=2)
        ttk.Button(cell, text="Browse…", command=self._browse).pack(side="left", padx=(6, 0))

        # resolution
        cell = add_row(1, "Resolution")
        self.res_options = _res_options(proj)
        self.res_var = tk.StringVar(value=self.res_options[0][0])
        self.res_cb = ttk.Combobox(cell, textvariable=self.res_var, state="readonly",
                                   values=[o[0] for o in self.res_options], font=("Segoe UI", 9))
        self.res_cb.pack(fill="x")

        # codec
        cell = add_row(2, "Video codec")
        self.codec_var = tk.StringVar(value=CODECS[0][0])
        ttk.Combobox(cell, textvariable=self.codec_var, state="readonly", values=[c[0] for c in CODECS],
                     font=("Segoe UI", 9)).pack(fill="x")

        # quality + speed
        cell = add_row(3, "Quality")
        self.quality_var = tk.StringVar(value=QUALITY_PRESETS[1][0])
        ttk.Combobox(cell, textvariable=self.quality_var, state="readonly", values=[q[0] for q in QUALITY_PRESETS],
                     font=("Segoe UI", 9)).pack(fill="x")
        cell = add_row(4, "Encoder speed")
        self.speed_var = tk.StringVar(value=ENCODER_SPEEDS[0][0])
        ttk.Combobox(cell, textvariable=self.speed_var, state="readonly", values=[s[0] for s in ENCODER_SPEEDS],
                     font=("Segoe UI", 9)).pack(fill="x")

        # audio bitrate
        cell = add_row(5, "Audio")
        self.audio_var = tk.StringVar(value="192k")
        ttk.Combobox(cell, textvariable=self.audio_var, state="readonly", values=AUDIO_BITRATES, width=8,
                     font=("Segoe UI", 9)).pack(side="left")
        tk.Label(cell, text=f"   AAC stereo, {proj.settings.get('sample_rate', 48000)} Hz · {fps:g} fps",
                 bg=COLORS["panel"], fg=COLORS["muted"], font=("Segoe UI", 8)).pack(side="left")

        # progress area
        box = tk.Frame(self, bg=COLORS["panel2"], highlightthickness=1, highlightbackground=COLORS["border"])
        box.pack(fill="x", pady=(12, 0), **pad)
        self.status_lbl = tk.Label(box, text="Ready to export.", bg=COLORS["panel2"], fg=COLORS["text"],
                                   font=("Segoe UI", 9), anchor="w")
        self.status_lbl.pack(fill="x", padx=10, pady=(8, 4))
        self.bar = ttk.Progressbar(box, mode="determinate", maximum=100, style="Horizontal.TProgressbar")
        self.bar.pack(fill="x", padx=10, pady=(0, 4))
        self.detail_lbl = tk.Label(box, text="", bg=COLORS["panel2"], fg=COLORS["muted"],
                                   font=("Segoe UI", 8), anchor="w")
        self.detail_lbl.pack(fill="x", padx=10, pady=(0, 8))
        if dur <= 0.05:
            self.status_lbl.configure(text="Timeline is empty — add at least one clip before exporting.")

        # buttons
        btns = tk.Frame(self, bg=COLORS["panel"])
        btns.pack(fill="x", pady=12, **pad)
        self.export_btn = ttk.Button(btns, text="Export", style="Accent.TButton", command=self._start)
        self.export_btn.pack(side="right")
        self.cancel_btn = ttk.Button(btns, text="Close", command=self._on_close)
        self.cancel_btn.pack(side="right", padx=(0, 6))
        self.open_btn = ttk.Button(btns, text="Open File", command=self._open_file, state="disabled")
        self.open_btn.pack(side="left")
        self.folder_btn = ttk.Button(btns, text="Open Folder", command=self._open_folder, state="disabled")
        self.folder_btn.pack(side="left", padx=(6, 0))

    # -------------------------------------------------------------- helpers
    def _browse(self):
        cur = self.file_var.get()
        ext = Path(cur).suffix or ".mp4"
        path = filedialog.asksaveasfilename(parent=self, title="Export Movie As", initialdir=str(EXPORTS_DIR),
                                            initialfile=Path(cur).name,
                                            defaultextension=ext,
                                            filetypes=[("MP4 video", "*.mp4"), ("QuickTime MOV", "*.mov"),
                                                       ("Matroska MKV", "*.mkv"), ("All files", "*.*")])
        if path:
            self.file_var.set(str(Path(path)))

    def _selected(self, var: tk.StringVar, table):
        v = var.get()
        for row in table:
            if row[0] == v:
                return row
        return table[0]

    # -------------------------------------------------------------- actions
    def _start(self):
        if self._running:
            return
        proj = self._proj_snapshot
        if proj.timeline_duration() <= 0.05:
            self.status_lbl.configure(text="Nothing to export — the timeline is empty.")
            return
        out = self.file_var.get().strip().strip('"')
        if not out:
            self.status_lbl.configure(text="Choose an output file first.")
            return
        if not Path(out).suffix:
            out += ".mp4"
        ext = Path(out).suffix.lower()
        if ext not in (".mp4", ".mov", ".mkv"):
            self.status_lbl.configure(text="Use .mp4, .mov or .mkv as the output extension.")
            return
        try:
            Path(out).parent.mkdir(parents=True, exist_ok=True)
        except Exception as exc:
            self.status_lbl.configure(text=f"Cannot write there: {exc}")
            return
        label, W, H = self._selected(self.res_var, self.res_options)
        if H > W:  # portrait: options already sized correctly, but guard file size
            W, H = min(W, 1080), min(H, 1920)
        codec = self._selected(self.codec_var, CODECS)[1]
        crf = self._selected(self.quality_var, QUALITY_PRESETS)[1]
        preset = self._selected(self.speed_var, ENCODER_SPEEDS)[1]
        abitrate = self.audio_var.get()
        self._running = True
        self._done = False
        self._out_path = str(Path(out).resolve())
        self._t0 = time.perf_counter()
        self.bar.configure(value=0)
        self.status_lbl.configure(text="Starting export…")
        self.detail_lbl.configure(text=f"{W}×{H} · {codec} · CRF {crf} · {preset} · audio {abitrate}")
        self.export_btn.configure(state="disabled")
        self.cancel_btn.configure(text="Cancel", command=self._cancel_export)
        self.open_btn.configure(state="disabled")
        self.folder_btn.configure(state="disabled")
        cancel = threading.Event()
        self._cancel = cancel
        q = self._q

        def worker():
            def prog(f, sec):
                q.put(("progress", f, sec))
            res = render.export_project(
                proj, self._out_path, width=W, height=H, codec=codec, preset=preset, crf=crf,
                audio_bitrate=abitrate, progress=prog, cancel_event=cancel, threads=3)
            q.put(("done", res))

        threading.Thread(target=worker, daemon=True, name="cf-export").start()
        self._poll()

    def _cancel_export(self):
        if self._cancel is not None:
            self._cancel.set()
            self.status_lbl.configure(text="Cancelling export…")

    def _poll(self):
        self._poll_id = None
        if not self.winfo_exists():
            return
        try:
            while True:
                msg = self._q.get_nowait()
                kind = msg[0]
                if kind == "progress":
                    _, f, sec = msg
                    pct = int(max(0.0, min(1.0, f)) * 100)
                    self.bar.configure(value=pct)
                    el = time.perf_counter() - self._t0
                    eta = ""
                    if f > 0.02 and el > 0.3:
                        remain = el * (1.0 - f) / f
                        eta = f" · {remain:.0f}s left"
                    self.status_lbl.configure(text=f"Exporting… {pct}%  ·  {sec:.1f}s rendered{eta}")
                elif kind == "done":
                    res = msg[1]
                    self._running = False
                    self._done = True
                    self._cancel = None
                    self.cancel_btn.configure(text="Close", command=self._on_close)
                    self.folder_btn.configure(state="normal")
                    if res.ok:
                        self.bar.configure(value=100)
                        size_mb = 0.0
                        try:
                            size_mb = Path(res.path or "").stat().st_size / (1024 * 1024)
                        except Exception:
                            pass
                        self.status_lbl.configure(text=f"Export complete in {res.seconds:.1f}s  ·  {size_mb:.1f} MB")
                        self.detail_lbl.configure(text=str(res.path))
                        self.open_btn.configure(state="normal")
                        self.export_btn.configure(state="normal")
                        self.app.set_status(f"Exported “{self._proj_snapshot.name}” → {res.path}")
                        self.app.on_export_done(str(res.path))
                    elif res.cancelled:
                        self.status_lbl.configure(text="Export cancelled.")
                        self.detail_lbl.configure(text="")
                        self.export_btn.configure(state="normal")
                        self.app.set_status("Export cancelled")
                    else:
                        last = res.message.strip().splitlines()[-1] if res.message.strip() else "unknown error"
                        self.status_lbl.configure(text=f"Export failed: {last}")
                        self.detail_lbl.configure(text=res.message.strip()[-300:])
                        self.export_btn.configure(state="normal")
                        self.app.set_status(f"Export failed: {last}")
                    return
        except queue.Empty:
            pass
        if self._running:
            self._poll_id = self.after(100, self._poll)

    def _open_file(self):
        if self._out_path and Path(self._out_path).is_file():
            try:
                os.startfile(self._out_path)  # type: ignore[attr-defined]
            except Exception as exc:
                self.app.set_status(f"Could not open file: {exc}")

    def _open_folder(self):
        if self._out_path:
            try:
                os.startfile(str(Path(self._out_path).parent))  # type: ignore[attr-defined]
            except Exception as exc:
                self.app.set_status(f"Could not open folder: {exc}")

    def _on_close(self):
        if self._running:
            if not messagebox.askokcancel("Cancel export?", "An export is currently running. Cancel it and close?",
                                          parent=self):
                return
            if self._cancel is not None:
                self._cancel.set()
        if self._poll_id is not None:
            try:
                self.after_cancel(self._poll_id)
            except Exception:
                pass
            self._poll_id = None
        try:
            self.grab_release()
        except Exception:
            pass
        self.destroy()


def _safe_name(name: str) -> str:
    out = "".join(ch if ch.isalnum() or ch in " -_()" else "_" for ch in str(name)).strip()
    return out or "EverCut Movie"
