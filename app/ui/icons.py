"""Vector icon set for EverCut Studio (Canvas-drawn, no bitmap assets needed).

Every icon is drawn inside a 20x20 logical box centred on (cx, cy) so the same
routine works for toolbar buttons, the motion-graphics page and menus.
"""
from __future__ import annotations

import math
import tkinter as tk

from ..config import COLORS

# ---------------------------------------------------------------------------
# Shared tooltip helper
# ---------------------------------------------------------------------------
_TIP_WIN: tk.Toplevel | None = None


def _hide_tip():
    global _TIP_WIN
    try:
        if _TIP_WIN is not None and _TIP_WIN.winfo_exists():
            _TIP_WIN.destroy()
    except Exception:
        pass
    _TIP_WIN = None


def _show_tip(widget: tk.Widget, text: str):
    global _TIP_WIN
    _hide_tip()
    if not text:
        return
    try:
        win = tk.Toplevel(widget)
        win.overrideredirect(True)
        try:
            win.attributes("-topmost", True)
        except Exception:
            pass
        frame = tk.Frame(win, bg="#0d0f12", highlightthickness=1, highlightbackground="#3a4049")
        frame.pack()
        tk.Label(frame, text=text, bg="#0d0f12", fg="#e6e8ec", font=("Segoe UI", 8),
                 padx=7, pady=3).pack()
        win.update_idletasks()
        x = widget.winfo_rootx() + widget.winfo_width() // 2 - win.winfo_width() // 2
        y = widget.winfo_rooty() + widget.winfo_height() + 5
        sw = widget.winfo_screenwidth()
        x = max(4, min(x, sw - win.winfo_width() - 4))
        win.geometry(f"+{x}+{y}")
        _TIP_WIN = win
    except Exception:
        _TIP_WIN = None


# ---------------------------------------------------------------------------
# Icon drawing
# ---------------------------------------------------------------------------
def draw_glyph(c: tk.Canvas, name: str, cx: float, cy: float, size: float = 18,
               color: str = "#c3c9d2", accent: str | None = None, tag: str = "ic",
               width: float = 1.7):
    """Draw ``name`` centred on (cx, cy) inside a size x size box."""
    s = float(size) / 20.0
    lw = max(1.2, width * s)
    accent = accent or color

    def P(x, y):
        return (cx + x * s, cy + y * s)

    def line(pts, col=None, w=None, cap="round", smooth=False, closed=False):
        flat = []
        for x, y in pts:
            flat.extend(P(x, y))
        if closed:
            flat.extend(P(pts[0][0], pts[0][1]))
        return c.create_line(*flat, fill=col or color, width=(w or width) * s,
                             capstyle=cap, joinstyle="round", smooth=smooth, tags=tag)

    def rect(x1, y1, x2, y2, fill="", outline="", r=0, w=None):
        a = P(x1, y1)
        b = P(x2, y2)
        if r > 0:
            return c.create_polygon(_rr_pts(a[0], a[1], b[0], b[1], r * s), smooth=True,
                                    splinesteps=8, fill=fill, outline=outline,
                                    width=(w or width) * s, tags=tag)
        return c.create_rectangle(a[0], a[1], b[0], b[1], fill=fill, outline=outline,
                                  width=(w or width) * s, tags=tag)

    def oval(x1, y1, x2, y2, fill="", outline="", w=None):
        a = P(x1, y1)
        b = P(x2, y2)
        return c.create_oval(a[0], a[1], b[0], b[1], fill=fill, outline=outline,
                             width=(w or width) * s, tags=tag)

    def poly(pts, fill="", outline="", w=None, smooth=False):
        flat = []
        for x, y in pts:
            flat.extend(P(x, y))
        return c.create_polygon(*flat, fill=fill, outline=outline,
                                width=(w or width) * s, smooth=smooth, splinesteps=10, tags=tag)

    def arc(x1, y1, x2, y2, start, extent, col=None, w=None):
        a = P(x1, y1)
        b = P(x2, y2)
        return c.create_arc(a[0], a[1], b[0], b[1], start=start, extent=extent,
                            style="arc", outline=col or color, width=(w or width) * s, tags=tag)

    def spark(x, y, r, col=None, filled=True, inner=0.36):
        pts = []
        for i in range(8):
            ang = math.radians(i * 45 - 90)
            rr = r if i % 2 == 0 else r * inner
            pts.append((x + rr * math.cos(ang), y + rr * math.sin(ang)))
        if filled:
            return poly(pts, fill=col or color)
        return line(pts, col=col, closed=True)

    if name == "media":
        for (x1, y1, x2, y2) in ((-8, -8, -1.6, -1.6), (1.6, -8, 8, -1.6), (-8, 1.6, -1.6, 8)):
            rect(x1, y1, x2, y2, r=1.6, outline=color)
        oval(1.6, 1.6, 8, 8, fill=accent)
    elif name == "magic":
        line([(-7, 7), (3.5, -3.5)], w=2.2)
        line([(1.5, 1.5), (-3.5, -3.5)], col=accent, w=2.4)
        spark(6.2, -6.2, 3.6)
        spark(-5.2, -5.8, 2.2)
        oval(5.4, 3.2, 8.2, 6.0, fill=color)
    elif name in ("undo", "redo"):
        m = 1 if name == "undo" else -1
        line([(-2 * m, -8), (-7 * m, -3), (-2 * m, 2)])
        line([(-7 * m, -3), (2 * m, -3)])
        # right half circle from bottom -> right -> top
        if m == 1:
            arc(-3, -3, 7, 7, -90, 180)
            line([(-2, -3), (2, -3)])
        else:
            arc(-7, -3, 3, 7, 90, 180)
        line([(2 * m, 7), (-1.5 * m, 7)])
    elif name == "trash":
        line([(-7, -5), (7, -5)])
        line([(-2.8, -5), (-2.8, -8), (2.8, -8), (2.8, -5)])
        line([(-5.4, -5), (-4.6, 8), (4.6, 8), (5.4, -5)])
        line([(-1.8, -1.5), (-1.6, 4.5)])
        line([(1.8, -1.5), (1.6, 4.5)])
    elif name == "scissors":
        oval(-8.4, 2.2, -3.2, 7.4)
        oval(-8.4, -7.4, -3.2, -2.2)
        line([(-2.8, 3.4), (7.4, -6.2)])
        line([(-2.8, -3.4), (7.4, 6.2)])
        oval(-0.6, -0.9, 1.4, 1.1, fill=color)
    elif name == "text":
        line([(-7, -7), (7, -7)], w=2.4)
        line([(0, -7), (0, 7.6)], w=2.4)
        line([(-3.4, 8), (3.4, 8)], w=2.2)
    elif name == "sticker":
        rect(-8, 0, 0, 8, r=2, outline=color)
        oval(1, -8, 8.6, -0.4, outline=accent)
        spark(4.8, -4.2, 2.0, col=accent)
    elif name == "effects":
        line([(-8.4, 0), (-4, -4.4), (0, -5.6), (4, -4.4), (8.4, 0)], smooth=True)
        line([(-8.4, 0), (-4, 4.4), (0, 5.6), (4, 4.4), (8.4, 0)], smooth=True)
        oval(-2.6, -2.6, 2.6, 2.6, fill=accent)
    elif name == "more":
        line([(-7, -5), (-1.5, 0), (-7, 5)], w=2)
        line([(0.5, -5), (6, 0), (0.5, 5)], w=2)
    elif name == "ai":
        oval(-8, -6.4, 8, 8, outline=accent, w=1.9)
        line([(0, -6.4), (0, -9)], col=accent)
        oval(-0.9, -10.2, 0.9, -8.4, fill=accent)
        oval(-4.2, -1.8, -1.6, 0.8, fill=accent)
        oval(1.6, -1.8, 4.2, 0.8, fill=accent)
        line([(-3, 3.2), (-1.4, 4.4), (0, 4.6), (1.4, 4.4), (3, 3.2)], col=accent, smooth=True)
    elif name == "auto":
        arc(-7.2, -7.2, 7.2, 7.2, 55, 285, col=accent, w=1.8)
        if accent is not None:
            line([(4.2, -8.6), (7.6, -6.6), (6.2, -3.2)], col=accent)
        else:
            line([(4.2, -8.6), (7.6, -6.6), (6.2, -3.2)])
        spark(0, 0, 4.4, col=color)
    elif name == "shield":
        poly([(0, -8.6), (7, -5.6), (7, 0.8), (4.2, 5.2), (0, 8.6), (-4.2, 5.2), (-7, 0.8), (-7, -5.6)],
             fill="", outline=color, w=1.8)
        line([(-3.2, 0.2), (-0.8, 2.6), (3.8, -2.6)], col=accent, w=2.0)
    elif name == "mic":
        rect(-3, -8.6, 3, 2.2, r=3, outline=color, w=1.8)
        arc(-5.6, -2.6, 5.6, 6.8, 180, 180, w=1.8)
        line([(0, 6.8), (0, 9)])
        line([(-4, 9), (4, 9)])
    elif name == "music":
        oval(-7.6, 4.4, -2.8, 8, fill=color)
        oval(2.4, 2.2, 7.2, 5.8, fill=color)
        line([(-3.2, 6.0), (-3.2, -6.6)], w=2.0)
        line([(6.8, 4.0), (6.8, -8.2)], w=2.0)
        line([(-3.2, -6.6), (6.8, -8.2)], w=2.6)
    elif name == "captions":
        rect(-8.6, -6.4, 8.6, 6.4, r=2.2, outline=color)
        line([(-5.6, -1.6), (-2.8, -1.6)])
        line([(0.8, -1.6), (5.4, -1.6)])
        line([(-4.2, 2.4), (4.2, 2.4)], col=color, w=1.5)
    elif name == "wave":
        for i, h in enumerate((5, 10, 16, 8, 13, 6, 9)):
            x = -7.5 + i * 2.5
            line([(x, -h / 2), (x, h / 2)], w=2.2)
    elif name == "silence":
        poly([(-8.0, -6.4), (-6.6, -6.4), (-6.6, 6.4), (-8.0, 6.4)], fill=color)
        poly([(6.6, -6.4), (8.0, -6.4), (8.0, 6.4), (6.6, 6.4)], fill=color)
        line([(-4.2, 1.2), (-2.8, -2.0), (-1.4, 2.4), (0.0, -2.6), (1.4, 2.2), (2.8, -1.4), (4.2, 0.8)],
             col=accent, smooth=True, w=1.9)
    elif name == "mg":
        poly([(-0.6, 0.4), (-8.8, -7.2), (-8.2, -1.6), (-9.6, 2.2), (-3.2, 4.4), (-0.6, 1.2)],
             fill=accent, smooth=True)
        poly([(0.6, 0.4), (8.8, -7.2), (8.2, -1.6), (9.6, 2.2), (3.2, 4.4), (0.6, 1.2)],
             fill=accent, smooth=True)
        line([(0, -3.4), (0, 4.2)], col=color, w=1.8)
        line([(-2.2, -6.4), (0, -8.4), (2.2, -6.4)], col=color)
    elif name == "cutout":
        oval(-8.4, -8.4, 8.4, 8.4, outline=accent, w=1.6)
        oval(-2.8, -4.8, 2.8, 0.8, fill=color)
        arc(-5.2, 0.6, 5.2, 9.8, 0, 180, col=color, w=2.2)
    elif name == "snap":
        line([(-6, -6.4), (-6, 2.2)], w=3.0, col=color)
        line([(6, -6.4), (6, 2.2)], w=3.0, col=color)
        arc(-6, -2.4, 6, 9.6, 180, 180, col=color, w=3.0)
        rect(-8.4, -9.4, -3.6, -6.2, fill=color, r=1)
        rect(3.6, -9.4, 8.4, -6.2, fill=color, r=1)
    elif name == "settings":
        oval(-6.4, -6.4, 6.4, 6.4, outline=color, w=1.8)
        oval(-2.4, -2.4, 2.4, 2.4, outline=color, w=1.8)
        for i in range(8):
            a = i * math.pi / 4
            line([(6.8 * math.cos(a), 6.8 * math.sin(a)), (9.2 * math.cos(a), 9.2 * math.sin(a))], w=2.4)
    elif name == "list":
        for y in (-5.2, 0, 5.2):
            oval(-8.2, y - 1.1, -6.0, y + 1.1, fill=color)
            line([(-3.4, y), (8, y)])
    elif name == "chevron-down":
        line([(-5, -2.2), (0, 2.8), (5, -2.2)], w=1.9)
    elif name == "chevron-right":
        line([(-2.2, -5), (2.8, 0), (-2.2, 5)], w=1.9)
    elif name == "play":
        poly([(-4.6, -7.4), (7.2, 0), (-4.6, 7.4)], fill=color)
    elif name == "pause":
        rect(-5.8, -7, -1.8, 7, fill=color, r=1)
        rect(1.8, -7, 5.8, 7, fill=color, r=1)
    elif name == "stop":
        rect(-6, -6, 6, 6, fill=color, r=1.5)
    elif name == "skip-start":
        rect(-7.6, -6.4, -4.8, 6.4, fill=color, r=1)
        poly([(7, -6.6), (-2.6, 0), (7, 6.6)], fill=color)
    elif name == "skip-end":
        rect(4.8, -6.4, 7.6, 6.4, fill=color, r=1)
        poly([(-7, -6.6), (2.6, 0), (-7, 6.6)], fill=color)
    elif name == "loop":
        arc(-7, -6, 7, 6, 30, 290, col=color, w=1.8)
        line([(4.4, -7.4), (7.4, -5.4), (5.0, -2.6)], col=color)
    elif name == "keyframe":
        poly([(0, -6.8), (6.8, 0), (0, 6.8), (-6.8, 0)], fill=color)
    elif name == "keyframe-off":
        poly([(0, -6.8), (6.8, 0), (0, 6.8), (-6.8, 0)], fill="", outline=color, w=1.8)
    elif name == "plus":
        line([(-6.4, 0), (6.4, 0)], w=2.2)
        line([(0, -6.4), (0, 6.4)], w=2.2)
    elif name == "minus":
        line([(-6.4, 0), (6.4, 0)], w=2.2)
    elif name == "plus-circle":
        oval(-8.4, -8.4, 8.4, 8.4, outline=color, w=1.6)
        line([(-4.4, 0), (4.4, 0)])
        line([(0, -4.4), (0, 4.4)])
    elif name == "minus-circle":
        oval(-8.4, -8.4, 8.4, 8.4, outline=color, w=1.6)
        line([(-4.4, 0), (4.4, 0)])
    elif name == "close":
        line([(-5.6, -5.6), (5.6, 5.6)], w=2)
        line([(5.6, -5.6), (-5.6, 5.6)], w=2)
    elif name == "eye":
        line([(-8.6, 0), (-4, -4.4), (0, -5.4), (4, -4.4), (8.6, 0)], smooth=True)
        line([(-8.6, 0), (-4, 4.4), (0, 5.4), (4, 4.4), (8.6, 0)], smooth=True)
        oval(-2.4, -2.4, 2.4, 2.4, fill=color)
    elif name == "eye-off":
        line([(-8.6, 0), (-4, -4.4), (0, -5.4), (4, -4.4), (8.6, 0)], smooth=True, col="#6d7480")
        line([(-8.6, 0), (-4, 4.4), (0, 5.4), (4, 4.4), (8.6, 0)], smooth=True, col="#6d7480")
        line([(-7, 7), (7, -7)])
    elif name == "lock":
        rect(-5.6, -1, 5.6, 8, r=1.6, outline=color)
        arc(-3.6, -8.4, 3.6, 2.2, 0, 180, col=color, w=1.8)
    elif name == "unlock":
        rect(-5.6, -1, 5.6, 8, r=1.6, outline="#6d7480")
        arc(-3.6, -8.4, 3.6, 2.2, 20, 160, col="#6d7480", w=1.8)
    elif name == "copy":
        rect(-7, -7, 3, 3, r=1.6, outline=color)
        rect(-3, -3, 7, 7, r=1.6, fill=COLORS.get("panel", "#1b1c20"), outline=color)
    elif name == "folder":
        poly([(-8.4, -6.2), (-3.4, -6.2), (-1.8, -4.4), (8.4, -4.4), (8.4, 6.6), (-8.4, 6.6)],
             outline=color, fill="", w=1.7)
    elif name == "save":
        poly([(-7.6, -7.6), (5, -7.6), (7.6, -5), (7.6, 7.6), (-7.6, 7.6)], outline=color, fill="", w=1.7)
        rect(-4.2, -7.6, 3.2, -2.6, outline=color, w=1.5)
        rect(-4.6, 0.6, 4.6, 7.6, outline=color, w=1.5)
    elif name == "export":
        line([(-8, 2), (-8, 8), (8, 8), (8, 2)])
        line([(0, 6), (0, -8.6)], w=2)
        line([(-4.6, -4), (0, -8.6), (4.6, -4)], w=2)
    elif name == "image":
        rect(-8.4, -7.4, 8.4, 7.4, r=2, outline=color)
        oval(-4.6, -4.8, -1.8, -2.0, fill=accent)
        line([(-7.6, 5.4), (-1.4, -0.4), (3.4, 4.2), (5.6, 2.0), (7.8, 4.6)], smooth=True)
    elif name == "video":
        rect(-8.4, -5.8, 2.2, 5.8, r=1.8, outline=color)
        poly([(2.8, -1.4), (8.4, -4.8), (8.4, 4.8), (2.8, 1.4)], outline=color, fill="")
    elif name == "shape-rect":
        rect(-8.2, -6, 8.2, 6, r=1.8, outline=color)
    elif name == "shape-rounded":
        rect(-8.2, -6.4, 8.2, 6.4, r=5, outline=color)
    elif name == "shape-ellipse":
        oval(-8.4, -6.6, 8.4, 6.6, outline=color)
    elif name == "shape-triangle":
        poly([(0, -8), (8.8, 7), (-8.8, 7)], outline=color, fill="")
    elif name == "shape-star":
        pts = []
        for i in range(10):
            ang = math.radians(i * 36 - 90)
            rr = 8.8 if i % 2 == 0 else 4.0
            pts.append((rr * math.cos(ang), rr * math.sin(ang)))
        poly(pts, outline=color, fill="")
    elif name == "shape-diamond":
        poly([(0, -8.8), (7.4, 0), (0, 8.8), (-7.4, 0)], outline=color, fill="")
    elif name == "shape-line":
        line([(-8, 5), (8, -5)], w=2.2)
    elif name == "solid":
        rect(-8, -7, 8, 7, r=1.8, fill=color)
    elif name == "sparkle":
        spark(0, 0, 8.8, col=color)
    elif name == "search":
        oval(-8, -8, 2.8, 2.8)
        line([(1.6, 1.6), (8.2, 8.2)], w=2.0)
    elif name == "check":
        line([(-7, 0.4), (-2.2, 5.2), (7.4, -5.2)], w=2.0)
    elif name == "refresh":
        arc(-7, -7, 7, 7, 40, 280)
        line([(3.6, -8.6), (7.4, -6.6), (5.8, -3.0)])
    elif name == "layers":
        poly([(0, -8), (8.6, -3.8), (0, 0.4), (-8.6, -3.8)], outline=color, fill="")
        line([(-8.6, 1.4), (0, 5.6), (8.6, 1.4)])
        line([(-8.6, 5.2), (0, 9.2), (8.6, 5.2)])
    elif name == "clock":
        oval(-8.2, -8.2, 8.2, 8.2, outline=color)
        line([(0, -5), (0, 0), (3.6, 2.2)])
    elif name == "align":
        line([(0, -8.4), (0, 8.4)])
        rect(0, -6.4, 7.4, -2.6, r=1, fill=color)
        rect(-6.4, 1.6, 0, 5.4, r=1, fill=color)
    else:
        oval(-4, -4, 4, 4, fill=color)


def _rr_pts(x1, y1, x2, y2, r):
    r = max(0.0, min(r, (x2 - x1) / 2.0, (y2 - y1) / 2.0))
    return [
        x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r,
        x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2,
        x1, y2, x1, y2 - r, x1, y1 + r, x1, y1,
    ]


# ---------------------------------------------------------------------------
# IconButton widget
# ---------------------------------------------------------------------------
class IconButton(tk.Canvas):
    """Compact hover-highlighted icon button with tooltip and optional badge."""

    def __init__(self, parent, icon: str, command=None, *, tooltip: str = "", width: int = 32,
                 height: int = 30, bg: str | None = None, icon_size: float = 18,
                 color: str = "#c3c9d2", hover_color: str = "#ffffff",
                 hover_bg: str = "#2a2e36", active_bg: str | None = None,
                 active_color: str = "#45b7f0", accent: bool = False, badge: str | None = None,
                 toggle: bool = False, radius: int = 5, **kw):
        self._bg = bg or COLORS["panel"]
        super().__init__(parent, width=width, height=height, bg=bg or COLORS["panel"],
                         highlightthickness=0, bd=0, cursor="hand2", **kw)
        self.icon = icon
        self.command = command
        self.tooltip = tooltip
        self._own_w = width
        self._own_h = height
        self._icon_size = icon_size
        self._color = color
        self._hover_color = hover_color
        self._hover_bg = hover_bg
        self._active_bg = active_bg or hover_bg
        self._active_color = active_color
        self._accent = accent
        self._badge = badge
        self._toggle = toggle
        self._radius = radius
        self._hover = False
        self._active = False
        self._enabled = True
        self._tip_job = None
        self._pressed = False
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<Button-1>", self._on_press)
        self.bind("<ButtonRelease-1>", self._on_release)
        self.bind("<Configure>", lambda _e: self._redraw())
        self._redraw()

    # ---- state
    def set_active(self, on: bool):
        on = bool(on)
        if on != self._active:
            self._active = on
            self._redraw()

    def set_enabled(self, on: bool):
        on = bool(on)
        if on != self._enabled:
            self._enabled = on
            self.configure(cursor=("hand2" if on else ""))
            self._redraw()

    def set_icon(self, icon: str):
        self.icon = icon
        self._redraw()

    def set_tooltip(self, text: str):
        self.tooltip = text

    def set_badge(self, text: str | None):
        self._badge = text
        self._redraw()

    def set_color(self, color: str):
        self._color = color
        self._redraw()

    # ---- events
    def _on_enter(self, _e=None):
        self._hover = True
        self._redraw()
        if self.tooltip:
            self._cancel_tip()
            self._tip_job = self.after(450, self._show_tip)

    def _on_leave(self, _e=None):
        self._hover = False
        self._pressed = False
        self._cancel_tip()
        _hide_tip()
        self._redraw()

    def _cancel_tip(self):
        if self._tip_job is not None:
            try:
                self.after_cancel(self._tip_job)
            except Exception:
                pass
            self._tip_job = None

    def _show_tip(self):
        self._tip_job = None
        if self._hover and self.tooltip:
            _show_tip(self, self.tooltip)

    def _on_press(self, _e=None):
        if not self._enabled:
            return
        self._pressed = True
        self._cancel_tip()
        _hide_tip()
        self._redraw()

    def _on_release(self, e=None):
        was = self._pressed
        self._pressed = False
        self._redraw()
        if was and self._enabled:
            try:
                inside = 0 <= e.x <= self.winfo_width() and 0 <= e.y <= self.winfo_height()
            except Exception:
                inside = True
            if inside and self.command is not None:
                self.command()

    # ---- painting
    def _redraw(self):
        try:
            self.delete("all")
        except Exception:
            return
        w = max(self._own_w, int(self.winfo_width() or 0)) if self.winfo_width() > 1 else self._own_w
        h = max(self._own_h, int(self.winfo_height() or 0)) if self.winfo_height() > 1 else self._own_h
        w, h = self._own_w, self._own_h
        if self._active or self._hover or self._pressed:
            fill = self._active_bg if (self._active or self._pressed) else self._hover_bg
            if not self._enabled:
                fill = self._bg
            pts = _rr_pts(1, 1, w - 1, h - 1, self._radius)
            self.create_polygon(pts, smooth=True, splinesteps=6, fill=fill, outline="")
        if not self._enabled:
            col = "#4d5460"
        elif self._active:
            col = self._active_color
        elif self._hover:
            col = self._hover_color if not self._accent else "#a5e3ff"
        else:
            col = self._active_color if self._accent else self._color
        accent = self._active_color if self._active else ("#45b7f0" if self._accent else None)
        draw_glyph(self, self.icon, w / 2.0, h / 2.0, self._icon_size, col, accent=accent)
        if self._badge:
            btxt = self._badge
            bw = max(18, 6 * len(btxt) + 6)
            x1 = w - bw - 1
            y1 = 1
            self.create_polygon(_rr_pts(x1, y1, x1 + bw, y1 + 10, 3), smooth=True, splinesteps=4,
                                fill="#45b7f0", outline="")
            self.create_text(x1 + bw / 2.0, y1 + 5.2, text=btxt, fill="#ffffff",
                             font=("Segoe UI", 5, "bold"))


__all__ = ["draw_glyph", "IconButton"]
