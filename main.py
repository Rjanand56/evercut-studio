"""EverCut Studio entry point.

Usage:  python main.py [project.evercut]
"""
from __future__ import annotations

import sys
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import APP_NAME, APP_VERSION


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    try:
        import tkinter as tk
        from tkinter import messagebox
    except Exception as exc:  # pragma: no cover
        print(f"{APP_NAME} requires Tkinter: {exc}")
        return 1
    try:
        root = tk.Tk()
    except Exception as exc:
        print(f"{APP_NAME} needs a graphical desktop session: {exc}")
        return 1
    root.withdraw()
    try:
        from app.mainwindow import MainWindow
        app = MainWindow(root)
    except Exception:
        tb = traceback.format_exc()
        traceback.print_exc()
        try:
            messagebox.showerror(APP_NAME, "Startup failed:\n\n" + tb)
            root.destroy()
        except Exception:
            pass
        return 1
    root.deiconify()
    print(f"{APP_NAME} {APP_VERSION} started")
    # Optional project path argument
    proj_arg = next((a for a in argv if not a.startswith("-") and Path(a).is_file()), None)
    if proj_arg:
        root.after(150, lambda p=proj_arg: app.open_project(p, confirm=False))
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
