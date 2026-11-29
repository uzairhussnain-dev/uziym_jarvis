#!/usr/bin/env python3
"""
clip_helper.py — put text (from stdin) on the clipboard and keep it available.

On X11/XWayland the clipboard belongs to a running program, so this tiny hidden
Tk process stays alive until something else is copied (or 30 minutes pass).
GNOME bridges it to Wayland apps, so Ctrl+V works everywhere.
"""
import sys
import tkinter as tk

text = sys.stdin.read()
root = tk.Tk()
root.withdraw()
root.clipboard_clear()
root.clipboard_append(text)
root.update()


def still_ours():
    try:
        if root.clipboard_get() != text:     # user copied something else
            root.destroy()
            return
    except tk.TclError:
        root.destroy()
        return
    root.after(2000, still_ours)


root.after(2000, still_ours)
root.after(30 * 60 * 1000, root.destroy)
root.mainloop()
