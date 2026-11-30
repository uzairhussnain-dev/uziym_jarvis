#!/usr/bin/env python3
"""
clip_helper.py — clipboard helper (Tk, runs under XWayland; GNOME bridges it to Wayland apps).

    clip_helper.py            put stdin on the clipboard and keep it available (the clipboard
                              belongs to a running program on X11) until something else is
                              copied, or 30 minutes pass.
    clip_helper.py --get      print the currently SELECTED (highlighted) text; if nothing is
                              selected, the copied (clipboard) text. Used for "read this",
                              "translate this", "fix the grammar".
"""
import sys
import tkinter as tk


def _get(root, which):
    for typ in ("UTF8_STRING", "STRING"):
        try:
            return root.selection_get(selection=which, type=typ)
        except tk.TclError:
            continue
    return ""


if len(sys.argv) > 1 and sys.argv[1] in ("--get", "--get-primary", "--get-clipboard"):
    root = tk.Tk()
    root.withdraw()
    text = ""
    if sys.argv[1] != "--get-clipboard":
        text = _get(root, "PRIMARY")
    if not text.strip() and sys.argv[1] != "--get-primary":
        text = _get(root, "CLIPBOARD")
    root.destroy()
    sys.stdout.write(text)
    sys.exit(0)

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
