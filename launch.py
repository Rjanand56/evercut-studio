#!/usr/bin/env python3
import sys
sys.path.insert(0, '.')
import tkinter as tk
from app import mainwindow
root = tk.Tk()
mw = mainwindow.MainWindow(root)
root.mainloop()