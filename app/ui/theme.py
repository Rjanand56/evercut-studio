"""UI helpers: dark theme, scrollable frame, timecode and canvas utilities."""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from ..config import COLORS


def setup_style(root: tk.Misc) -> ttk.Style:
    root.configure(bg=COLORS["bg"])
    root.option_add("*Menu.background", COLORS["panel2"])
    root.option_add("*Menu.foreground", COLORS["text"])
    root.option_add("*Menu.activeBackground", COLORS["accent"])
    root.option_add("*Menu.activeForeground", "#ffffff")
    root.option_add("*Menu.disabledForeground", COLORS["muted"])
    root.option_add("*Menu.relief", "flat")
    root.option_add("*Menu.borderWidth", 0)
    root.option_add("*TCombobox*Listbox.background", COLORS["panel2"])
    root.option_add("*TCombobox*Listbox.foreground", COLORS["text"])
    root.option_add("*TCombobox*Listbox.selectBackground", COLORS["accent"])
    root.option_add("*TCombobox*Listbox.selectForeground", "#ffffff")
    root.option_add("*TCombobox*Listbox.font", ("Segoe UI", 9))

    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except Exception:
        pass
    base = ("Segoe UI", 9)
    style.configure(".", background=COLORS["bg"], foreground=COLORS["text"], font=base,
                    bordercolor=COLORS["border"], focuscolor=COLORS["panel"], troughcolor=COLORS["panel3"],
                    fieldbackground=COLORS["panel2"], selectbackground=COLORS["accent"],
                    selectforeground="#ffffff", insertcolor=COLORS["text"])
    style.configure("TFrame", background=COLORS["bg"])
    style.configure("Panel.TFrame", background=COLORS["panel"])
    style.configure("Panel2.TFrame", background=COLORS["panel2"])
    style.configure("Toolbar.TFrame", background=COLORS["panel"])
    style.configure("Monitor.TFrame", background="#0b0c10")
    style.configure("TLabel", background=COLORS["bg"], foreground=COLORS["text"])
    style.configure("Panel.TLabel", background=COLORS["panel"], foreground=COLORS["text"])
    style.configure("Muted.TLabel", background=COLORS["bg"], foreground=COLORS["muted"], font=("Segoe UI", 8))
    style.configure("Muted.Panel.TLabel", background=COLORS["panel"], foreground=COLORS["muted"], font=("Segoe UI", 8))
    style.configure("Header.Panel.TLabel", background=COLORS["panel"], foreground=COLORS["muted"], font=("Segoe UI", 8, "bold"))
    style.configure("Title.Panel.TLabel", background=COLORS["panel"], foreground=COLORS["text"], font=("Segoe UI", 10, "bold"))
    style.configure("Value.Panel.TLabel", background=COLORS["panel"], foreground=COLORS["text"], font=("Segoe UI", 8))
    style.configure("TCheckbutton", background=COLORS["panel"], foreground=COLORS["text"], font=base,
                    focuscolor=COLORS["panel"], padding=2)
    style.map("TCheckbutton", background=[("active", COLORS["panel"])],
              indicatorcolor=[("selected", COLORS["accent"]), ("!selected", COLORS["panel3"])])
    style.configure("TButton", background=COLORS["panel3"], foreground=COLORS["text"],
                    bordercolor=COLORS["panel3"], lightcolor=COLORS["panel3"], darkcolor=COLORS["panel3"],
                    focuscolor=COLORS["panel3"], padding=(8, 3), relief="flat")
    style.map("TButton", background=[("active", COLORS["border"]), ("pressed", COLORS["border"]),
                                     ("disabled", COLORS["panel"])],
              foreground=[("disabled", COLORS["muted"])], bordercolor=[("active", COLORS["border"])])
    style.configure("Accent.TButton", background=COLORS["accent"], foreground=COLORS["accent_ink"],
                    bordercolor=COLORS["accent"], lightcolor=COLORS["accent"], darkcolor=COLORS["accent"],
                    padding=(12, 4), font=("Segoe UI", 9, "bold"))
    style.map("Accent.TButton", background=[("active", COLORS["accent_hover"]), ("pressed", COLORS["accent"]),
                                            ("disabled", COLORS["border"])],
              foreground=[("disabled", COLORS["muted"])], bordercolor=[("active", COLORS["accent_hover"])])
    style.configure("Danger.TButton", background="#5a2a2a", foreground="#ffd7d7",
                    bordercolor="#5a2a2a", lightcolor="#5a2a2a", darkcolor="#5a2a2a", padding=(8, 3))
    style.map("Danger.TButton", background=[("active", "#7a3535")])
    style.configure("Flat.Panel.TButton", background=COLORS["panel"], foreground=COLORS["text"],
                    bordercolor=COLORS["panel"], lightcolor=COLORS["panel"], darkcolor=COLORS["panel"],
                    padding=(6, 2), font=base)
    style.map("Flat.Panel.TButton", background=[("active", COLORS["panel3"]), ("pressed", COLORS["panel3"]),
                                                ("disabled", COLORS["panel"])],
              foreground=[("disabled", COLORS["muted"])])
    style.configure("Pill.TButton", background=COLORS["panel3"], foreground=COLORS["muted"],
                    bordercolor=COLORS["panel3"], lightcolor=COLORS["panel3"], darkcolor=COLORS["panel3"],
                    padding=(7, 2), font=("Segoe UI", 8))
    style.map("Pill.TButton", background=[("active", COLORS["border"])], foreground=[("active", COLORS["text"])])
    style.configure("Active.Pill.TButton", background=COLORS["accent"], foreground=COLORS["accent_ink"],
                    bordercolor=COLORS["accent"], lightcolor=COLORS["accent"], darkcolor=COLORS["accent"],
                    padding=(7, 2), font=("Segoe UI", 8, "bold"))
    style.map("Active.Pill.TButton", background=[("active", COLORS["accent_hover"])])
    style.configure("TNotebook", background=COLORS["panel"], borderwidth=0, tabmargins=(4, 4, 4, 0))
    style.configure("TNotebook.Tab", background=COLORS["panel2"], foreground=COLORS["muted"],
                    padding=(9, 4), font=("Segoe UI", 8), borderwidth=0)
    style.map("TNotebook.Tab", background=[("selected", COLORS["panel3"]), ("active", COLORS["border"])],
              foreground=[("selected", COLORS["text"])])
    style.configure("TEntry", fieldbackground=COLORS["panel2"], foreground=COLORS["text"],
                    insertcolor=COLORS["text"], bordercolor=COLORS["border"], lightcolor=COLORS["border"],
                    darkcolor=COLORS["border"], padding=3)
    style.map("TEntry", bordercolor=[("focus", COLORS["accent"])])
    style.configure("TCombobox", fieldbackground=COLORS["panel2"], background=COLORS["panel3"],
                    foreground=COLORS["text"], arrowcolor=COLORS["text"], bordercolor=COLORS["border"],
                    lightcolor=COLORS["panel2"], darkcolor=COLORS["panel2"], padding=2)
    style.map("TCombobox", fieldbackground=[("readonly", COLORS["panel2"]), ("disabled", COLORS["panel"])],
              foreground=[("readonly", COLORS["text"]), ("disabled", COLORS["muted"])],
              selectbackground=[("readonly", COLORS["panel2"])], selectforeground=[("readonly", COLORS["text"])],
              arrowcolor=[("disabled", COLORS["muted"])])
    style.configure("TScale", background=COLORS["panel"], troughcolor=COLORS["panel3"],
                    bordercolor=COLORS["panel3"], lightcolor=COLORS["accent"], darkcolor=COLORS["accent"])
    style.configure("Horizontal.TProgressbar", background=COLORS["accent"], troughcolor=COLORS["panel3"],
                    bordercolor=COLORS["panel3"], lightcolor=COLORS["accent"], darkcolor=COLORS["accent"],
                    thickness=8)
    for orient in ("Vertical", "Horizontal"):
        style.configure(f"{orient}.TScrollbar", background=COLORS["panel3"], troughcolor=COLORS["panel"],
                        arrowcolor=COLORS["muted"], bordercolor=COLORS["panel"], lightcolor=COLORS["panel3"],
                        darkcolor=COLORS["panel3"], gripcount=0, arrowsize=12)
        style.map(f"{orient}.TScrollbar", background=[("active", COLORS["border"])])
    style.configure("TPanedwindow", background=COLORS["border"])
    return style


def timecode(t: float, fps: float = 30.0) -> str:
    """Format seconds as MM:SS:FF."""
    t = max(0.0, float(t))
    total_frames = int(round(t * fps))
    f = total_frames % max(1, int(round(fps)))
    total_sec = int(t)
    return f"{total_sec // 60:02d}:{total_sec % 60:02d}:{f:02d}"


def clock(t: float) -> str:
    t = max(0.0, float(t))
    m = int(t // 60)
    s = t - m * 60
    return f"{m}:{s:04.1f}"


def round_rect(canvas: tk.Canvas, x1: float, y1: float, x2: float, y2: float, r: float = 6, **kwargs):
    r = max(0, min(r, (x2 - x1) / 2, (y2 - y1) / 2))
    pts = [
        x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r,
        x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2,
        x1, y2, x1, y2 - r, x1, y1 + r, x1, y1,
    ]
    return canvas.create_polygon(pts, smooth=True, splinesteps=12, **kwargs)


class ScrollFrame(tk.Frame):
    """A vertically scrollable container with a dark ttk scrollbar (mouse-wheel aware)."""

    def __init__(self, parent, bg: str | None = None, **kw):
        bg = bg or COLORS["panel"]
        super().__init__(parent, bg=bg, **kw)
        self.canvas = tk.Canvas(self, bg=bg, highlightthickness=0, bd=0)
        self.vbar = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.vbar.set)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        self.vbar.grid(row=0, column=1, sticky="ns")
        self.grid_rowconfigure(0, weight=1)
        self.grid_columnconfigure(0, weight=1)
        self.inner = tk.Frame(self.canvas, bg=bg)
        self._win = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
        self.inner.bind("<Configure>", self._on_inner)
        self.canvas.bind("<Configure>", self._on_canvas)
        self.canvas.bind("<Enter>", self._bind_wheel)
        self.canvas.bind("<Leave>", self._unbind_wheel)
        self.inner.bind("<Enter>", self._bind_wheel)

    def _on_inner(self, _e=None):
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))

    def _on_canvas(self, e):
        self.canvas.itemconfigure(self._win, width=e.width)

    def _bind_wheel(self, _e=None):
        self.canvas.bind_all("<MouseWheel>", self._on_wheel)

    def _unbind_wheel(self, _e=None):
        self.canvas.unbind_all("<MouseWheel>")

    def _on_wheel(self, e):
        try:
            if self.inner.winfo_height() <= self.canvas.winfo_height():
                return
            step = int(-1 * (e.delta / 120) * 3)
            if step:
                self.canvas.yview_scroll(step, "units")
        except Exception:
            pass

    def scroll_top(self):
        self.canvas.yview_moveto(0.0)
