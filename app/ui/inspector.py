"""Right-hand inspector: context-sensitive clip properties."""
from __future__ import annotations

import tkinter as tk
from tkinter import colorchooser, ttk

from .. import catalog
from ..config import COLORS, FONT_NAMES, RATIO_PRESETS
from ..project import default_text_style, new_effects, new_transform
from .theme import ScrollFrame

TABS = ["Video", "Effects", "Audio", "Text", "More"]
FPS_CHOICES = [("23.976", 24000, 1001), ("24", 24, 1), ("25", 25, 1), ("29.97", 30000, 1001),
               ("30", 30, 1), ("50", 50, 1), ("60", 60, 1)]
EFFECT_SLIDERS = [
    ("Brightness", "brightness", -0.5, 0.5, lambda v: f"{v:+.2f}"),
    ("Contrast", "contrast", 0.4, 2.2, lambda v: f"{v:.2f}"),
    ("Saturation", "saturation", 0.0, 3.0, lambda v: f"{v:.2f}"),
    ("Temperature", "temperature", -100.0, 100.0, lambda v: f"{v:+.0f}"),
    ("Tint", "tint", -100.0, 100.0, lambda v: f"{v:+.0f}"),
    ("Blur", "blur", 0.0, 10.0, lambda v: f"{v:.1f}"),
    ("Sharpen", "sharpen", 0.0, 3.0, lambda v: f"{v:.2f}"),
    ("Vignette", "vignette", 0.0, 1.0, lambda v: f"{int(round(v * 100))}%"),
    ("Grain", "grain", 0.0, 30.0, lambda v: f"{v:.0f}"),
]


def _hex_ok(c) -> bool:
    s = str(c or "")
    if len(s) not in (4, 7) or not s.startswith("#"):
        return False
    try:
        int(s[1:], 16)
        return True
    except Exception:
        return False


def _expand_hex(c: str) -> str:
    c = str(c or "#ffffff").strip()
    if _hex_ok(c) and len(c) == 4:
        return "#" + "".join(ch * 2 for ch in c[1:])
    return c if _hex_ok(c) else "#ffffff"


def _ink_for(c: str) -> str:
    c = _expand_hex(c)
    try:
        r, g, b = int(c[1:3], 16), int(c[3:5], 16), int(c[5:7], 16)
    except Exception:
        return "#ffffff"
    return "#101216" if (0.299 * r + 0.587 * g + 0.114 * b) > 150 else "#ffffff"


class InspectorPanel(tk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent, bg=COLORS["panel"], width=286)
        self.grid_propagate(False)
        self.pack_propagate(False)
        self.app = app
        self.root = app.root
        self.tab = "Video"
        self._updating = False
        self._building = False
        self._last_sel: object = object()

        head = tk.Frame(self, bg=COLORS["panel"])
        head.pack(fill="x", padx=12, pady=(10, 5))
        self.head_lbl = tk.Label(head, text="PROJECT INFO", bg=COLORS["panel"], fg=COLORS["text"],
                                 font=("Segoe UI", 10, "bold"))
        self.head_lbl.pack(side="left")
        self.sub_lbl = tk.Label(head, text="", bg=COLORS["panel"], fg=COLORS["muted"],
                                font=("Segoe UI", 8), anchor="e")
        self.sub_lbl.pack(side="right")
        self._head_line = tk.Frame(self, bg=COLORS["border"], height=1)
        self._head_line.pack(fill="x")
        self.tabbar = tk.Frame(self, bg=COLORS["header"])
        # tabbar is packed only when a clip is selected (see rebuild)
        self.scroll = ScrollFrame(self, bg=COLORS["panel"])
        self.scroll.pack(fill="both", expand=True)
        self.body = self.scroll.inner
        self.rebuild()

    # ------------------------------------------------------------- plumbing
    def _proj(self):
        return self.app.project

    def _clip(self):
        cid = getattr(self.app, "selection", None)
        if not cid:
            return None
        return self._proj().clip_by_id(cid)

    def on_selection_changed(self):
        clip = self._clip()
        cid = clip["id"] if clip else None
        if cid != self._last_sel:
            self._last_sel = cid
            if clip is not None:
                media = self._proj().media_info(clip.get("media_id")) or {}
                if clip.get("type") == "text":
                    self.tab = "Text"
                elif media.get("type") == "audio":
                    self.tab = "Audio"
                elif self.tab in ("Text", "Audio"):
                    self.tab = "Video"
        self.rebuild()

    def on_project_changed(self):
        self._last_sel = object()
        self.on_selection_changed()

    def set_tab(self, name: str):
        if name == self.tab:
            return
        self.tab = name
        self.rebuild()
        self.scroll.scroll_top()

    def _switch_tab(self, name: str):
        if name == self.tab:
            return
        self.tab = name
        self._last_sel = self._clip()["id"] if self._clip() else None
        self.rebuild()
        self.scroll.scroll_top()

    def _clear(self):
        for w in self.body.winfo_children():
            w.destroy()

    def rebuild(self):
        try:
            y = self.scroll.canvas.yview()[0]
        except Exception:
            y = 0.0
        self._building = True
        self._updating = True
        try:
            for w in self.tabbar.winfo_children():
                w.destroy()
            self.tabbar.pack_forget()
            self._clear()
            clip = self._clip()
            if clip is None:
                self.head_lbl.configure(text="PROJECT INFO")
                self.sub_lbl.configure(text="")
                self._build_empty()
            else:
                self.head_lbl.configure(text="INSPECTOR")
                self.tabbar.pack(fill="x", after=self._head_line)
                self._build_tabs()
                self._describe_clip(clip)
                builder = {
                    "Video": self._build_video,
                    "Effects": self._build_effects,
                    "Audio": self._build_audio,
                    "Text": self._build_text,
                    "More": self._build_more,
                }.get(self.tab, self._build_video)
                builder(clip)
        finally:
            self._building = False
            self._updating = False
        try:
            self.body.update_idletasks()
            self.scroll.canvas.configure(scrollregion=self.scroll.canvas.bbox("all"))
            self.scroll.canvas.yview_moveto(y)
        except Exception:
            pass

    def _describe_clip(self, clip: dict):
        if clip.get("type") == "text":
            name = "Text"
        else:
            media = self._proj().media_info(clip.get("media_id")) or {}
            name = media.get("name") or "Missing media"
        if len(name) > 20:
            name = name[:18] + "…"
        self.sub_lbl.configure(text=f"{name} · {float(clip.get('duration', 0)):.2f}s")

    def _build_tabs(self):
        for name in TABS:
            active = name == self.tab
            b = tk.Button(self.tabbar, text=name, bd=0, relief="flat", cursor="hand2",
                          bg=(COLORS["panel2"] if active else COLORS["header"]),
                          fg=(COLORS["accent"] if active else COLORS["muted"]),
                          activebackground=COLORS["panel2"], activeforeground=COLORS["text"],
                          font=("Segoe UI", 8, "bold" if active else "normal"),
                          padx=2, pady=6, highlightthickness=0,
                          command=lambda n=name: self._switch_tab(n))
            b.pack(side="left", fill="x", expand=True)

    # ------------------------------------------------------------ primitives
    def _section(self, title: str) -> tk.Frame:
        wrap = tk.Frame(self.body, bg=COLORS["panel"])
        wrap.pack(fill="x", padx=10, pady=(10, 0))
        tk.Label(wrap, text=title.upper(), bg=COLORS["panel"], fg=COLORS["muted"],
                 font=("Segoe UI", 7, "bold"), anchor="w").pack(fill="x", pady=(0, 3))
        tk.Frame(wrap, bg=COLORS["border"], height=1).pack(fill="x", pady=(0, 4))
        box = tk.Frame(wrap, bg=COLORS["panel"])
        box.pack(fill="x")
        return box

    def _note(self, parent, text: str):
        tk.Label(parent, text=text, bg=COLORS["panel"], fg=COLORS["muted"], justify="left",
                 wraplength=266, anchor="w", font=("Segoe UI", 8)).pack(fill="x", padx=8, pady=6)

    def _info(self, parent, text: str):
        tk.Label(parent, text=text, bg=COLORS["panel"], fg=COLORS["text"], justify="left",
                 wraplength=266, anchor="w", font=("Segoe UI", 8)).pack(fill="x", padx=8, pady=2)

    def _apply(self, label: str, fn, *, refresh=("timeline", "library", "inspector"), invalidate=True):
        if self._updating:
            return
        clip = self._clip()
        if clip is None:
            return
        self.app.push_undo(label)
        try:
            fn(clip)
        except Exception as exc:
            self.app.discard_last_undo()
            self.app.set_status(f"{label} failed: {exc}")
            self.rebuild()
            return
        self.app.after_edit(label, invalidate=invalidate, refresh=refresh)

    def _apply_project(self, label: str, fn, refresh=("inspector",), invalidate=False):
        self.app.push_undo(label)
        try:
            fn()
        except Exception as exc:
            self.app.discard_last_undo()
            self.app.set_status(f"{label} failed: {exc}")
            return
        self.app.after_edit(label, invalidate=invalidate, refresh=refresh)

    def _row(self, parent, text: str, pady=(3, 0)) -> tk.Frame:
        row = tk.Frame(parent, bg=COLORS["panel"])
        row.pack(fill="x", padx=8, pady=pady)
        tk.Label(row, text=text, bg=COLORS["panel"], fg=COLORS["text"], font=("Segoe UI", 8),
                 width=11, anchor="w").pack(side="left")
        return row

    def _slider(self, parent, text: str, mapping: dict, key: str, lo: float, hi: float,
                fmt_fn=None, label: str | None = None, on_change=None, live_timeline: bool = False):
        fmt_fn = fmt_fn or (lambda v: f"{v:g}")
        label = label or f"Adjust {text}"
        try:
            cur = float(mapping.get(key, 0.0) if mapping.get(key, 0.0) is not None else 0.0)
        except Exception:
            cur = 0.0
        cur = max(lo, min(hi, cur))
        wrap = tk.Frame(parent, bg=COLORS["panel"])
        wrap.pack(fill="x", padx=10, pady=(3, 0))
        top = tk.Frame(wrap, bg=COLORS["panel"])
        top.pack(fill="x")
        tk.Label(top, text=text, bg=COLORS["panel"], fg=COLORS["muted"], font=("Segoe UI", 8),
                 anchor="w").pack(side="left")
        val_lbl = tk.Label(top, text=fmt_fn(cur), bg=COLORS["panel"], fg=COLORS["text"],
                           font=("Segoe UI", 8, "bold"), anchor="e")
        val_lbl.pack(side="right")
        var = tk.DoubleVar(value=cur)
        st = {"pushed": False}

        def on_move(v):
            if self._updating:
                return
            try:
                fv = float(v)
            except Exception:
                return
            if not st["pushed"]:
                self.app.push_undo(label)
                st["pushed"] = True
            mapping[key] = round(fv, 4)
            clip = self._clip()
            if on_change is not None and clip is not None:
                try:
                    on_change(mapping, fv, clip)
                except Exception:
                    pass
            val_lbl.configure(text=fmt_fn(fv))
            self.app.mark_dirty()
            self.app.preview.invalidate()
            if live_timeline:
                self.app.refresh_view("timeline")

        sc = ttk.Scale(wrap, from_=lo, to=hi, variable=var, orient="horizontal", command=on_move)
        sc.pack(fill="x", pady=(0, 1))

        def release(_e=None):
            if st["pushed"]:
                st["pushed"] = False
                self.app.after_edit(label, refresh=("inspector", "timeline"))

        sc.bind("<ButtonRelease-1>", release)
        sc.bind("<FocusOut>", release)
        return sc

    def _combo(self, parent, text: str, values: list[str], current: str, on_pick, label: str, width: int = 14):
        row = self._row(parent, text)
        var = tk.StringVar(value=str(current))
        cb = ttk.Combobox(row, textvariable=var, values=list(values), state="readonly", width=width,
                          font=("Segoe UI", 8))
        cb.pack(side="right", fill="x", expand=True)

        def picked(_e=None):
            if self._updating:
                return
            val = var.get()
            if val == str(current):
                return
            self._apply(label, lambda clip: on_pick(clip, val))

        cb.bind("<<ComboboxSelected>>", picked)
        return cb

    def _combo_map(self, parent, text: str, mapping: dict, key: str, values: list[str], label: str):
        def setter(clip, val):
            mapping[key] = val
        return self._combo(parent, text, values, str(mapping.get(key, values[0])), setter, label)

    def _check(self, parent, text: str, mapping: dict, key: str, label: str):
        var = tk.BooleanVar(value=bool(mapping.get(key)))

        def toggled():
            if self._updating:
                return
            val = bool(var.get())
            self._apply(label, lambda clip: mapping.__setitem__(key, val))

        cb = ttk.Checkbutton(parent, text=text, variable=var, command=toggled)
        cb.pack(anchor="w", padx=8, pady=2)
        return cb

    def _check_action(self, parent, text: str, getter, setter, label: str):
        var = tk.BooleanVar(value=bool(getter()))

        def toggled():
            if self._updating:
                return
            val = bool(var.get())
            self._apply(label, lambda clip: setter(clip, val))

        cb = ttk.Checkbutton(parent, text=text, variable=var, command=toggled)
        cb.pack(anchor="w", padx=8, pady=2)
        return cb

    def _color(self, parent, text: str, mapping: dict, key: str, label: str, on_change=None):
        row = self._row(parent, text)
        cur = str(mapping.get(key, "#ffffff") or "#ffffff")
        btn = tk.Button(row, text=cur, bg=_expand_hex(cur), fg=_ink_for(cur), activebackground=_expand_hex(cur),
                        activeforeground=_ink_for(cur), relief="flat", bd=0, cursor="hand2",
                        font=("Consolas", 8, "bold"), width=10, pady=2, highlightthickness=0,
                        command=lambda: choose())
        btn.pack(side="right")

        def choose():
            if self._updating:
                return
            res = colorchooser.askcolor(color=_expand_hex(cur), parent=self.root, title=f"Choose {text}")
            if not res or not res[1]:
                return
            col = str(res[1]).lower()

            def fn(clip):
                mapping[key] = col
                if on_change is not None:
                    on_change(clip, col)

            self._apply(label, fn)

        return btn

    def _entry(self, parent, text: str, getter, parse, apply_fn, label: str):
        row = self._row(parent, text)
        var = tk.StringVar(value=str(getter()))
        ent = tk.Entry(row, textvariable=var, bg=COLORS["panel2"], fg=COLORS["text"],
                       insertbackground=COLORS["text"], relief="flat", highlightthickness=1,
                       highlightbackground=COLORS["border"], highlightcolor=COLORS["accent"],
                       font=("Segoe UI", 8))
        ent.pack(side="right", fill="x", expand=True, ipady=1)

        def commit(_e=None):
            if self._updating:
                return
            raw = var.get().strip()
            if raw == str(getter()):
                return
            try:
                val = parse(raw)
            except Exception:
                self.app.set_status(f"Invalid value: {raw!r}")
                var.set(str(getter()))
                return
            self._apply(label, lambda clip: apply_fn(clip, val))

        ent.bind("<Return>", commit)
        ent.bind("<FocusOut>", commit)
        return ent

    def _buttons(self, parent, specs, pady=(7, 2)):
        row = tk.Frame(parent, bg=COLORS["panel"])
        row.pack(fill="x", padx=8, pady=pady)
        for text, cmd, style in specs:
            ttk.Button(row, text=text, command=cmd, style=style).pack(side="left", padx=(0, 4), expand=True, fill="x")

    def _project_combo(self, parent, text: str, values: list[str], current: str, on_pick, label: str, width: int = 16):
        row = self._row(parent, text)
        var = tk.StringVar(value=str(current))
        cb = ttk.Combobox(row, textvariable=var, values=list(values), state="readonly", width=width,
                          font=("Segoe UI", 8))
        cb.pack(side="right", fill="x", expand=True)

        def picked(_e=None):
            if self._updating:
                return
            val = var.get()
            if val == str(current):
                return
            self.app.push_undo(label)
            try:
                on_pick(val)
            except Exception as exc:
                self.app.discard_last_undo()
                self.app.set_status(f"{label} failed: {exc}")
                self.rebuild()
                return
            self.app.after_edit(label, invalidate=True, refresh=("inspector",))
            self.app.preview.refresh_project()
            self.app.timeline.refresh()

        cb.bind("<<ComboboxSelected>>", picked)
        return cb

    # ------------------------------------------------------------ empty state
    def _build_empty(self):
        proj = self._proj()

        # ---- Project Info rows (the panel header already says PROJECT INFO)
        sec = tk.Frame(self.body, bg=COLORS["panel"])
        sec.pack(fill="x", padx=4, pady=(8, 0))
        row = tk.Frame(sec, bg=COLORS["panel"])
        row.pack(fill="x", padx=8, pady=4)
        tk.Label(row, text="Project Name", bg=COLORS["panel"], fg=COLORS["muted"],
                 font=("Segoe UI", 8), width=12, anchor="w").pack(side="left")
        name_var = tk.StringVar(value=proj.name)
        name_ent = tk.Entry(row, textvariable=name_var, bg=COLORS["panel2"], fg=COLORS["text"],
                            insertbackground=COLORS["text"], relief="flat", highlightthickness=1,
                            highlightbackground=COLORS["border"], highlightcolor=COLORS["accent"],
                            font=("Segoe UI", 8))
        name_ent.pack(side="right", fill="x", expand=True, ipady=2)

        def commit_name(_e=None):
            v = name_var.get().strip() or "Untitled"
            if v == proj.name:
                return
            self._apply_project("Rename project", lambda: setattr(proj, "name", v), refresh=("inspector",))

        name_ent.bind("<Return>", commit_name)
        name_ent.bind("<FocusOut>", commit_name)

        loc = "Not saved yet"
        try:
            if self.app.current_path:
                loc = str(self.app.current_path.parent)
        except Exception:
            pass
        r = self._row(sec, "Location")
        tk.Label(r, text=loc, bg=COLORS["panel"], fg=COLORS["text"], font=("Segoe UI", 8),
                 anchor="e", justify="right", wraplength=150).pack(side="right", fill="x", expand=True)

        # Resolution: ratio presets, current size first
        cur_key = next((k for k, v in RATIO_PRESETS.items() if v == (proj.width, proj.height)), None)
        keys = list(RATIO_PRESETS.keys())
        res_vals = ([cur_key] if cur_key else []) + [k for k in keys if k != cur_key]

        def pick_ratio(val):
            w, h = RATIO_PRESETS[val]
            proj.settings["width"], proj.settings["height"] = int(w), int(h)

        cb = self._project_combo(sec, "Resolution", res_vals, res_vals[0], pick_ratio,
                                 "Change resolution", width=17)
        if cur_key is None:
            cb.configure(values=[f"{proj.width}×{proj.height}"] + keys)

        # Frame rate
        cur_fps = next((lbl for lbl, n, d in FPS_CHOICES if abs(n / d - proj.fps) < 0.02), "30")

        def pick_fps(val):
            for lbl, n, d in FPS_CHOICES:
                if lbl == val:
                    proj.settings["fps_num"], proj.settings["fps_den"] = n, d
                    break

        self._project_combo(sec, "Frame Rate", [c[0] for c in FPS_CHOICES], cur_fps, pick_fps,
                            "Change frame rate", width=10)

        # Color space (read-only)
        r = self._row(sec, "Color Space")
        tk.Label(r, text=str(proj.settings.get("color_space", "Rec. 709 SDR")), bg=COLORS["panel"],
                 fg=COLORS["text"], font=("Segoe UI", 8), anchor="e").pack(side="right")

        # Sample rate
        sr_vals = ["48000", "44100"]
        cur_sr = str(proj.settings.get("sample_rate", 48000))
        if cur_sr not in sr_vals:
            sr_vals.insert(0, cur_sr)

        def pick_sr(val):
            proj.settings["sample_rate"] = int(float(val))

        self._project_combo(sec, "Sample Rate", sr_vals, cur_sr, pick_sr, "Change sample rate", width=10)

        # Duration (read-only)
        dur = proj.timeline_duration()
        r = self._row(sec, "Duration")
        tk.Label(r, text=f"{dur:.2f} s", bg=COLORS["panel"], fg=COLORS["text"],
                 font=("Segoe UI", 8, "bold"), anchor="e").pack(side="right")

        # ---- secondary project settings
        sec2 = self._section("Project Settings")
        bgc = str(proj.settings.get("background", "#000000") or "#000000")

        def choose_bg():
            res = colorchooser.askcolor(color=_expand_hex(bgc), parent=self.root, title="Background colour")
            if res and res[1]:
                col = str(res[1]).lower()

                def fn():
                    proj.settings["background"] = col
                    self.app.preview.invalidate(immediate=True)
                self._apply_project("Change background", fn, refresh=("inspector",))

        rowc = self._row(sec2, "Background")
        tk.Button(rowc, text=bgc, bg=_expand_hex(bgc), fg=_ink_for(bgc), relief="flat", bd=0,
                  cursor="hand2", font=("Consolas", 8, "bold"), width=10, pady=2,
                  highlightthickness=0, command=choose_bg).pack(side="right")

        clips = sum(len(t["clips"]) for t in proj.tracks)
        self._info(sec2, f"{len(proj.tracks)} track(s) · {clips} clip(s) · {len(proj.media)} media item(s)")
        tk.Label(sec2, text="Select a clip in the timeline to edit its properties here.",
                 bg=COLORS["panel"], fg=COLORS["muted"], font=("Segoe UI", 8), justify="left",
                 wraplength=232, anchor="w").pack(fill="x", padx=8, pady=(6, 2))

    # ------------------------------------------------------------ Video tab
    def _build_video(self, clip: dict):
        if clip.get("type") == "text":
            sec = self._section("Text Clip")
            self._note(sec, "Position, font and style for text clips live in the Text tab. "
                            "You can still scale, rotate and fade the whole text block here.")
            tr = clip["transform"]
            sec2 = self._section("Transform")
            self._slider(sec2, "Scale", tr, "scale", 0.2, 3.0, lambda v: f"{v * 100:.0f}%", "Scale clip")
            self._slider(sec2, "Rotation", tr, "rotation", -180.0, 180.0, lambda v: f"{v:.0f}°", "Rotate clip")
            self._slider(sec2, "Opacity", tr, "opacity", 0.0, 1.0, lambda v: f"{int(round(v * 100))}%", "Opacity")
            self._buttons(sec2, [("Reset Transform", lambda: self._apply("Reset transform", lambda c: c.__setitem__("transform", new_transform())), "TButton")])
            return

        tr = clip["transform"]
        sec = self._section("Transform")
        self._slider(sec, "Position X", tr, "x", 0.0, 1.0, lambda v: f"{v:.2f}", "Move clip")
        self._slider(sec, "Position Y", tr, "y", 0.0, 1.0, lambda v: f"{v:.2f}", "Move clip")
        self._slider(sec, "Scale", tr, "scale", 0.2, 3.0, lambda v: f"{v * 100:.0f}%", "Scale clip")
        self._slider(sec, "Rotation", tr, "rotation", -180.0, 180.0, lambda v: f"{v:.0f}°", "Rotate clip")
        self._slider(sec, "Opacity", tr, "opacity", 0.0, 1.0, lambda v: f"{int(round(v * 100))}%", "Opacity")
        self._buttons(sec, [("Reset Transform", lambda: self._apply("Reset transform", lambda c: c.__setitem__("transform", new_transform())), "TButton"),
                            ("Center", lambda: self._apply("Center clip", lambda c: c["transform"].update({"x": 0.5, "y": 0.5})), "TButton")])

        media = self._proj().media_info(clip.get("media_id")) or {}
        sec2 = self._section("Chroma Key")
        if media.get("type") != "video":
            self._note(sec2, "Chroma key (green screen) is available for video clips.")
            return
        chroma = clip.get("chroma")
        if not isinstance(chroma, dict):
            chroma = {"enabled": False, "color": "#00ff00", "similarity": 0.18, "blend": 0.08}

        def ensure(c, key, val):
            c["chroma"] = chroma
            chroma[key] = val

        def pick_chroma_color(c, col):
            c["chroma"] = chroma
            chroma["color"] = col

        def live_chroma(m, v, c):
            c["chroma"] = m

        var = tk.BooleanVar(value=bool(chroma.get("enabled")))

        def toggle():
            if self._updating:
                return
            self._apply("Chroma key", lambda c: ensure(c, "enabled", bool(var.get())))

        ttk.Checkbutton(sec2, text="Enable Chroma Key", variable=var, command=toggle).pack(anchor="w", padx=8, pady=2)
        self._color(sec2, "Key Color", chroma, "color", "Chroma key colour", on_change=pick_chroma_color)
        self._slider(sec2, "Similarity", chroma, "similarity", 0.01, 0.60, lambda v: f"{v:.2f}", "Chroma similarity",
                     on_change=live_chroma)
        self._slider(sec2, "Blend", chroma, "blend", 0.0, 0.30, lambda v: f"{v:.2f}", "Chroma blend",
                     on_change=live_chroma)

    # ---------------------------------------------------------- Effects tab
    def _build_effects(self, clip: dict):
        if clip.get("type") == "text":
            sec = self._section("Effects")
            self._note(sec, "Colour looks and filters apply to video and image clips. "
                            "Use the Text tab to style text clips.")
            return
        eff = clip["effects"]
        sec = self._section("Quick Looks")
        names = ["Custom"] + [l["name"] for l in catalog.LOOKS]
        cur = str(eff.get("look", "Original") or "Original")
        if cur not in names:
            cur = "Custom"

        def pick_look(c, val):
            e = c["effects"]
            if val == "Custom":
                e["look"] = "Custom"
                return
            lk = catalog.LOOK_BY_NAME.get(val)
            if not lk:
                return
            for k, v in lk["params"].items():
                if k != "look":
                    e[k] = v
            e["lut"] = lk.get("lut")
            e["look"] = val

        self._combo(sec, "Look", names, cur, pick_look, "Apply look", width=17)
        self._buttons(sec, [("Reset All Effects", lambda: self._apply("Reset effects", lambda c: c.__setitem__("effects", new_effects())), "TButton")])

        sec2 = self._section("Manual Adjustments")

        def mark_custom(m, v, c):
            m["look"] = "Custom"

        for text, key, lo, hi, fmt in EFFECT_SLIDERS:
            self._slider(sec2, text, eff, key, lo, hi, fmt, f"Adjust {text.lower()}", on_change=mark_custom)
        self._note(sec2, "Tip: pick a Look for a one-click style, then fine-tune with the sliders above. "
                         "Adjusting a slider switches the Look to Custom.")

    # ------------------------------------------------------------ Audio tab
    def _build_audio(self, clip: dict):
        proj = self._proj()
        media = proj.media_info(clip.get("media_id")) or {}
        if clip.get("type") == "text" or not media.get("has_audio"):
            sec = self._section("Audio")
            if clip.get("type") == "text":
                self._note(sec, "Text clips have no sound. Select a video or audio clip to adjust volume, fades and audio effects.")
            else:
                self._note(sec, "This clip has no audio stream. Imported videos with sound and audio clips can be mixed here.")
            return
        dur = float(clip.get("duration", 0.0))
        half = max(0.05, dur / 2.0)
        sec = self._section("Mix")
        self._slider(sec, "Volume", clip, "volume", 0.0, 2.0, lambda v: f"{int(round(v * 100))}%", "Adjust volume")
        self._check(sec, "Mute this clip", clip, "muted", "Mute clip")
        sec2 = self._section("Fades")
        self._slider(sec2, "Fade In", clip, "fade_in", 0.0, min(6.0, half), lambda v: f"{v:.2f}s", "Fade in")
        self._slider(sec2, "Fade Out", clip, "fade_out", 0.0, min(6.0, half), lambda v: f"{v:.2f}s", "Fade out")
        sec3 = self._section("Audio Effects")
        self._combo_map(sec3, "Effect", clip, "audio_fx", catalog.AUDIO_FX, "Audio effect")
        self._note(sec3, "Fades are capped at half the clip length so they always render cleanly. "
                         "Audio from all tracks is mixed into the final movie, and muted or hidden-from-mix clips are skipped.")
    def focus_text_content(self):
        """Rebuild the Text tab and select the content so the user can type over it."""
        self._focus_text = True
        if self.tab != "Text":
            self._switch_tab("Text")
        else:
            self.rebuild()

    @staticmethod
    def _focus_text_widget(txt):
        try:
            if txt.winfo_exists():
                txt.focus_set()
                txt.tag_add("sel", "1.0", "end-1c")
                txt.mark_set("insert", "end-1c")
                txt.see("insert")
        except Exception:
            pass

    # ------------------------------------------------------------- Text tab
    def _build_text(self, clip: dict):
        st = clip.get("text")
        if not isinstance(st, dict):
            st = default_text_style()
            clip["text"] = st
        sec = self._section("Text Content")
        txt = tk.Text(sec, height=3, bg=COLORS["panel2"], fg=COLORS["text"], insertbackground=COLORS["text"],
                      relief="flat", highlightthickness=1, highlightbackground=COLORS["border"],
                      highlightcolor=COLORS["accent"], wrap="word", font=("Segoe UI", 9), padx=5, pady=3)
        txt.insert("1.0", str(st.get("content", "")))
        txt.pack(fill="x", padx=8, pady=(3, 2))
        state = {"pushed": False, "job": None, "last": str(st.get("content", ""))}

        def current_text():
            try:
                return txt.get("1.0", "end-1c")
            except Exception:
                return state["last"]

        def apply_live():
            state["job"] = None
            if self._building or self._updating:
                return
            c = self._clip()
            if c is None or c.get("type") != "text":
                return
            val = current_text()
            if val == state["last"]:
                return
            cur = str((c.get("text") or {}).get("content", ""))
            if cur != state["last"]:
                # the clip changed underneath us (undo/redo) — resync quietly
                state["last"] = cur
                return
            if not state["pushed"]:
                self.app.push_undo("Edit text")
                state["pushed"] = True
            state["last"] = val
            c.setdefault("text", default_text_style())["content"] = val
            self.app.mark_dirty()
            self.app.preview.invalidate()
            self.app.refresh_view("timeline")

        def on_key(_e=None):
            if self._building or self._updating:
                return
            if state["job"] is not None:
                try:
                    self.root.after_cancel(state["job"])
                except Exception:
                    pass
            state["job"] = self.root.after(280, apply_live)

        def on_focus_out(_e=None):
            if self._building or self._updating or not state["pushed"]:
                return
            if state["job"] is not None:
                try:
                    self.root.after_cancel(state["job"])
                except Exception:
                    pass
                state["job"] = None
            apply_live()
            state["pushed"] = False
            self.app.after_edit("Edit text", refresh=("timeline",))

        txt.bind("<KeyRelease>", on_key)
        txt.bind("<FocusOut>", on_focus_out)
        tk.Label(sec, text="Line breaks are preserved; long lines wrap automatically.",
                 bg=COLORS["panel"], fg=COLORS["muted"], font=("Segoe UI", 7), anchor="w").pack(fill="x", padx=8, pady=(0, 2))
        if getattr(self, "_focus_text", False):
            self._focus_text = False
            self.root.after(140, lambda w=txt: self._focus_text_widget(w))

        sec = self._section("Typography")
        cur_font = str(st.get("font", "Segoe UI"))
        if cur_font not in FONT_NAMES:
            cur_font = FONT_NAMES[0]

        def set_font(c, val):
            c["text"]["font"] = val

        self._combo(sec, "Font", FONT_NAMES, cur_font, set_font, "Change font", width=16)
        self._slider(sec, "Size", st, "size", 14.0, 200.0, lambda v: f"{int(round(v))}", "Change text size")
        row = tk.Frame(sec, bg=COLORS["panel"])
        row.pack(fill="x", padx=8, pady=(3, 0))
        tk.Label(row, text="Presets", bg=COLORS["panel"], fg=COLORS["text"], font=("Segoe UI", 8),
                 width=11, anchor="w").pack(side="left")
        for lbl, size in (("XL", 86), ("L", 64), ("M", 48), ("S", 32)):
            ttk.Button(row, text=lbl, width=3, style="Flat.Panel.TButton",
                       command=lambda s=size: self._apply("Change text size",
                                                          lambda c: c["text"].__setitem__("size", s))).pack(side="right", padx=1)
        self._check(sec, "Bold", st, "bold", "Toggle bold")
        self._check(sec, "Italic", st, "italic", "Toggle italic")
        row2 = tk.Frame(sec, bg=COLORS["panel"])
        row2.pack(fill="x", padx=8, pady=(3, 0))
        tk.Label(row2, text="Alignment", bg=COLORS["panel"], fg=COLORS["text"], font=("Segoe UI", 8),
                 width=11, anchor="w").pack(side="left")
        align_var = tk.StringVar(value=str(st.get("align", "center")))

        def pick_align():
            val = align_var.get()
            self._apply("Change alignment", lambda c: c["text"].__setitem__("align", val))

        for val, glyph in (("left", "⯇ Left"), ("center", "Center"), ("right", "Right ⯈")):
            rb = tk.Radiobutton(row2, text=glyph, value=val, variable=align_var, command=pick_align, bg=COLORS["panel"],
                                fg=COLORS["text"], selectcolor=COLORS["panel3"], activebackground=COLORS["panel"],
                                activeforeground=COLORS["text"], font=("Segoe UI", 8), bd=0, highlightthickness=0,
                                padx=1, pady=0)
            rb.pack(side="right", padx=1)
        self._color(sec, "Color", st, "color", "Change text colour")

        sec = self._section("Style & Effects")
        self._check(sec, "Drop shadow", st, "shadow", "Toggle shadow")
        self._check(sec, "Text box (caption background)", st, "box", "Toggle text box")
        self._color(sec, "Box Color", st, "box_color", "Change box colour")
        self._slider(sec, "Box Opacity", st, "box_opacity", 0.0, 1.0, lambda v: f"{int(round(v * 100))}%", "Box opacity")
        self._slider(sec, "Outline", st, "outline", 0.0, 12.0, lambda v: f"{int(round(v))}", "Outline width")
        self._color(sec, "Outline Color", st, "outline_color", "Change outline colour")

        sec = self._section("Position & Animation")
        self._slider(sec, "Horizontal", st, "x", 0.0, 1.0, lambda v: f"{v:.2f}", "Move text")
        self._slider(sec, "Vertical", st, "y", 0.0, 1.0, lambda v: f"{v:.2f}", "Move text")
        self._slider(sec, "Opacity", clip["transform"], "opacity", 0.0, 1.0, lambda v: f"{int(round(v * 100))}%", "Text opacity")
        self._combo_map(sec, "Animation", st, "animation", catalog.ANIMATIONS, "Text animation")
        rowp = tk.Frame(sec, bg=COLORS["panel"])
        rowp.pack(fill="x", padx=8, pady=(4, 0))
        tk.Label(rowp, text="Quick place", bg=COLORS["panel"], fg=COLORS["text"], font=("Segoe UI", 8),
                 width=11, anchor="w").pack(side="left")
        for lbl, dy in (("Bottom", 0.86), ("Middle", 0.5), ("Top", 0.14)):
            ttk.Button(rowp, text=lbl, style="Flat.Panel.TButton",
                       command=lambda v=dy: self._apply("Move text", lambda c: c["text"].update({"y": v, "x": 0.5}))).pack(side="right", padx=1)

        sec = self._section("Title Style Presets")

        def apply_preset(c, val):
            t = catalog.TITLE_BY_NAME.get(val)
            if not t:
                return
            for k, v in t["text"].items():
                if k != "content":
                    c["text"][k] = v

        self._combo(sec, "Preset", ["— choose —"] + [t["name"] for t in catalog.TITLES], "— choose —",
                    apply_preset, "Apply title style", width=16)
        self._note(sec, "Presets restyle the selected text clip (font, size, colour, effects, animation) while keeping your words.")

    # ------------------------------------------------------------- More tab
    def _clip_title(self, clip: dict) -> str:
        if clip.get("type") == "text":
            content = str((clip.get("text") or {}).get("content", "") or "").strip().split("\n")[0]
            return content[:22] if content else "Text"
        media = self._proj().media_info(clip.get("media_id")) or {}
        return media.get("name") or "clip"

    @staticmethod
    def _parse_time(raw: str, minimum: float | None = 0.0, maximum: float | None = None) -> float:
        try:
            v = float(str(raw).replace(",", ".").strip().rstrip("s").strip())
        except Exception:
            raise ValueError("not a number")
        if v != v or v in (float("inf"), float("-inf")):
            raise ValueError("not a number")
        if minimum is not None and v < minimum - 1e-9:
            raise ValueError(f"must be at least {minimum:g}")
        if maximum is not None and v > maximum + 0.02:
            raise ValueError(f"must be at most {maximum:.2f}")
        return v

    def _max_duration(self, clip: dict) -> float | None:
        if clip.get("type") == "text":
            return None
        media = self._proj().media_info(clip.get("media_id")) or {}
        if media.get("type") not in ("video", "audio"):
            return None
        md = float(media.get("duration") or 0.0)
        if md <= 0:
            return None
        speed = max(0.05, float(clip.get("speed", 1.0) or 1.0))
        return max(0.05, (md - float(clip.get("in", 0.0))) / speed)

    def _set_duration(self, c: dict, val: float):
        maxd = self._max_duration(c)
        if maxd is not None:
            val = min(val, maxd)
        val = round(max(0.05, val), 3)
        c["duration"] = val
        c["fade_in"] = min(float(c.get("fade_in", 0.0) or 0.0), val / 2.0)
        c["fade_out"] = min(float(c.get("fade_out", 0.0) or 0.0), val / 2.0)

    def _set_speed(self, c: dict, new_speed: float):
        old = max(0.05, float(c.get("speed", 1.0) or 1.0))
        ns = max(0.05, min(8.0, float(new_speed)))
        dur = float(c.get("duration", 0.05))
        new_dur = dur * old / ns
        maxd = self._max_duration({**c, "speed": ns})
        if maxd is not None:
            new_dur = min(new_dur, maxd)
        new_dur = max(0.05, round(new_dur, 3))
        c["speed"] = ns
        c["duration"] = new_dur
        c["fade_in"] = min(float(c.get("fade_in", 0.0) or 0.0), new_dur / 2.0)
        c["fade_out"] = min(float(c.get("fade_out", 0.0) or 0.0), new_dur / 2.0)

    def _build_more(self, clip: dict):
        proj = self._proj()
        is_text = clip.get("type") == "text"
        media = proj.media_info(clip.get("media_id")) or {}
        mtype = "text" if is_text else media.get("type", "video")
        speed = max(0.05, float(clip.get("speed", 1.0) or 1.0))
        dur = float(clip.get("duration", 0.0))

        sec = self._section("Clip")
        self._info(sec, f"Start {float(clip.get('start', 0.0)):.2f}s  ·  Duration {dur:.2f}s  ·  Speed {speed:g}x")
        self._entry(sec, "Start (s)", lambda: f"{float(self._clip().get('start', 0.0)):.2f}",
                    lambda raw: self._parse_time(raw, minimum=0.0, maximum=None),
                    lambda c, v: c.__setitem__("start", round(v, 3)), "Move clip start")
        maxd = self._max_duration(clip)
        hint = f"max {maxd:.2f}s" if maxd else "any length"
        self._entry(sec, f"Duration (s)", lambda: f"{float(self._clip().get('duration', 0.0)):.2f}",
                    lambda raw: self._parse_time(raw, minimum=0.05, maximum=maxd),
                    self._set_duration, "Change clip duration")
        tk.Label(sec, text=f"Duration limits: {hint} · edits snap freely; use the timeline to trim visually.",
                 bg=COLORS["panel"], fg=COLORS["muted"], font=("Segoe UI", 7), anchor="w",
                 justify="left", wraplength=270).pack(fill="x", padx=8, pady=(1, 0))
        self._buttons(sec, [
            ("Duplicate", self.app.duplicate_selected, "TButton"),
            ("Split", self.app.split_selected, "TButton"),
        ])
        self._buttons(sec, [
            ("Delete", lambda: self.app.delete_selected(ripple=False), "TButton"),
            ("Ripple Delete", lambda: self.app.delete_selected(ripple=True), "Danger.TButton"),
        ], pady=(2, 2))

        if not is_text:
            sec = self._section("Speed")
            cur_txt = f"{speed:g}x"
            preset_cur = cur_txt if cur_txt in catalog.SPEED_PRESETS else catalog.SPEED_PRESETS[0]

            def pick_speed(c, val):
                self._set_speed(c, float(str(val).rstrip("x")))

            self._combo(sec, "Preset", catalog.SPEED_PRESETS, preset_cur, pick_speed, "Change speed", width=8)
            state = {"base_speed": speed, "base_dur": dur, "started": False}

            def live_speed(m, v, c):
                if not state["started"]:
                    state["started"] = True
                v = max(0.05, float(v))
                new_dur = state["base_dur"] * state["base_speed"] / v
                md = float(media.get("duration") or 0.0)
                if mtype in ("video", "audio") and md > 0:
                    max_src = max(0.05, (md - float(c.get("in", 0.0))) / v)
                    new_dur = min(new_dur, max_src)
                new_dur = max(0.05, new_dur)
                c["duration"] = round(new_dur, 3)
                c["fade_in"] = min(float(c.get("fade_in", 0.0) or 0.0), new_dur / 2.0)
                c["fade_out"] = min(float(c.get("fade_out", 0.0) or 0.0), new_dur / 2.0)

            self._slider(sec, "Custom Speed", clip, "speed", 0.25, 4.0, lambda v: f"{v:.2f}x", "Change speed",
                         on_change=live_speed, live_timeline=True)
            if mtype in ("video", "audio"):
                self._check(sec, "Reverse clip", clip, "reverse", "Reverse clip")
            self._note(sec, "Changing speed rescales the clip's timeline duration to keep the same source content. "
                            "Audio is time-stretched to match.")

        if mtype != "audio":
            sec = self._section("Transition")
            owner, nxt = self.app.transition_pair(clip)
            if owner is None or nxt is None:
                self._note(sec, "Place another clip directly after this one on the same track to create a transition "
                                "between them, then pick an effect here or from the Transitions library.")
            else:
                cur_trn = owner.get("transition_out")
                cur_name = cur_trn.get("name") if isinstance(cur_trn, dict) else "None"
                if cur_name not in catalog.TRANSITION_BY_NAME:
                    cur_name = "None"
                maxD = max(0.12, min(2.0, float(owner["duration"]) * 0.9, float(nxt["duration"]) * 0.9))
                names = ["None"] + [t["name"] for t in catalog.TRANSITIONS]

                def pick_transition(_c, val):
                    if val == "None":
                        owner["transition_out"] = None
                        return
                    prevD = 0.8
                    if isinstance(owner.get("transition_out"), dict):
                        prevD = float(owner["transition_out"].get("duration", 0.8) or 0.8)
                    md = max(0.12, min(2.0, float(owner["duration"]) * 0.9, float(nxt["duration"]) * 0.9))
                    owner["transition_out"] = {"name": val, "duration": round(max(0.12, min(prevD, md)), 2)}

                self._combo(sec, "Effect", names, cur_name, pick_transition, "Apply transition", width=17)
                if isinstance(cur_trn, dict) and cur_trn.get("name"):
                    holder = {"duration": float(cur_trn.get("duration", 0.8) or 0.8)}

                    def live_duration(m, v, c):
                        if isinstance(owner.get("transition_out"), dict):
                            owner["transition_out"]["duration"] = round(max(0.1, min(float(v), maxD)), 3)

                    self._slider(sec, "Duration", holder, "duration", 0.12, maxD, lambda v: f"{v:.2f}s",
                                 "Transition duration", on_change=live_duration)
                    self._buttons(sec, [("Remove Transition", lambda: self._apply(
                        "Remove transition", lambda c: owner.__setitem__("transition_out", None)), "TButton")])
                    self._note(sec, f"“{cur_name}” blends “{self._clip_title(owner)}” into “{self._clip_title(nxt)}” "
                                    f"using the last {float(cur_trn.get('duration', 0.8)):.2f}s of the outgoing clip. "
                                    "The next clip keeps its timeline start position.")

        sec = self._section("Source Info")
        if is_text:
            self._info(sec, "Text clip · rendered natively by FFmpeg drawtext with a Windows system font.")
        else:
            mname = media.get("name") or "Missing media"
            self._info(sec, f"{mname}\n{media.get('width', 0)}×{media.get('height', 0)} · {media.get('type', '?')} · "
                            f"{float(media.get('duration') or 0):.2f}s source · in-point {float(clip.get('in', 0.0)):.2f}s")
            self._info(sec, f"Path: {media.get('path', '—')}")
