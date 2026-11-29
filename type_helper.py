#!/usr/bin/python3
"""
type_helper.py — type text into the focused window on GNOME Wayland, using the
official XDG RemoteDesktop portal (keyboard only). No root, no uinput access.

The first time, GNOME asks to allow remote interaction. The permission token is
saved (chmod 600) in ~/jarvis/data/portal_token so later calls don't ask again.
Revoke: delete that file.

Runs with the *system* python3 (needs python3-gi). Usage:
    type_helper.py "text to type"
    type_helper.py --paste            (press Ctrl+V; used for Urdu via the clipboard)
Exit codes: 0 ok, 2 permission denied/cancelled, 3 portal error, 4 some chars untypable.
"""
import os
import sys
import time

import gi

gi.require_version("Gio", "2.0")
from gi.repository import Gio, GLib  # noqa: E402

TOKEN_FILE = os.path.expanduser("~/jarvis/data/portal_token")
BUS = Gio.bus_get_sync(Gio.BusType.SESSION, None)
NAME, PATH = "org.freedesktop.portal.Desktop", "/org/freedesktop/portal/desktop"
IFACE = "org.freedesktop.portal.RemoteDesktop"
SENDER = BUS.get_unique_name()[1:].replace(".", "_")
_counter = [0]


def _token():
    _counter[0] += 1
    return f"jarvis{os.getpid()}_{_counter[0]}"


def _request(method, args_fmt, args, opts):
    """Call a portal method and wait for its Request::Response signal."""
    tok = _token()
    opts["handle_token"] = GLib.Variant("s", tok)
    req_path = f"/org/freedesktop/portal/desktop/request/{SENDER}/{tok}"
    loop = GLib.MainLoop()
    out = {}

    def on_resp(conn, sender, path, iface, signal, params):
        out["code"], out["results"] = params.unpack()
        loop.quit()

    sub = BUS.signal_subscribe(NAME, "org.freedesktop.portal.Request", "Response", req_path,
                               None, Gio.DBusSignalFlags.NO_MATCH_RULE, on_resp)
    BUS.call_sync(NAME, PATH, IFACE, method, GLib.Variant(args_fmt, (*args, opts)),
                  None, Gio.DBusCallFlags.NONE, -1, None)
    GLib.timeout_add_seconds(120, loop.quit)        # user may take a while to click Allow
    loop.run()
    BUS.signal_unsubscribe(sub)
    if out.get("code") != 0:
        raise PermissionError(f"{method} not allowed (code {out.get('code')})")
    return out["results"]


def keysyms(text):
    for ch in text:
        if ch == "\n":
            yield 0xFF0D                     # Return
        elif ch == "\t":
            yield 0xFF09                     # Tab
        elif 0x20 <= ord(ch) <= 0x7E or 0xA0 <= ord(ch) <= 0xFF:
            yield ord(ch)                    # Latin-1 keysyms equal the code point
        else:
            yield 0x01000000 + ord(ch)       # Unicode keysym (works only if in the layout)


def main():
    paste = len(sys.argv) > 1 and sys.argv[1] == "--paste"     # just press Ctrl+V
    text = "" if paste else (sys.argv[1] if len(sys.argv) > 1 else sys.stdin.read())
    try:
        sess = _request("CreateSession", "(a{sv})", (), {
            "session_handle_token": GLib.Variant("s", _token())})["session_handle"]
        sel = {"types": GLib.Variant("u", 1),            # 1 = keyboard only
               "persist_mode": GLib.Variant("u", 2)}     # 2 = remember until revoked
        if os.path.exists(TOKEN_FILE):
            sel["restore_token"] = GLib.Variant("s", open(TOKEN_FILE).read().strip())
        _request("SelectDevices", "(oa{sv})", (sess,), sel)
        res = _request("Start", "(osa{sv})", (sess, ""), {})
        if res.get("restore_token"):
            os.makedirs(os.path.dirname(TOKEN_FILE), exist_ok=True)
            fd = os.open(TOKEN_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w") as f:
                f.write(res["restore_token"])
    except PermissionError as e:
        print(f"denied: {e}", file=sys.stderr)
        return 2
    except Exception as e:
        print(f"portal error: {e}", file=sys.stderr)
        return 3

    failed = 0
    if paste:
        for ks, state in ((0xFFE3, 1), (0x76, 1), (0x76, 0), (0xFFE3, 0)):   # Ctrl down, v, v, Ctrl up
            BUS.call_sync(NAME, PATH, IFACE, "NotifyKeyboardKeysym",
                          GLib.Variant("(oa{sv}iu)", (sess, {}, ks, state)),
                          None, Gio.DBusCallFlags.NONE, -1, None)
            time.sleep(0.02)
    for ks in keysyms(text):
        try:
            for state in (1, 0):            # press, release
                BUS.call_sync(NAME, PATH, IFACE, "NotifyKeyboardKeysym",
                              GLib.Variant("(oa{sv}iu)", (sess, {}, ks, state)),
                              None, Gio.DBusCallFlags.NONE, -1, None)
            time.sleep(0.008)
        except Exception:
            failed += 1
    try:
        BUS.call_sync(NAME, sess, "org.freedesktop.portal.Session", "Close", None,
                      None, Gio.DBusCallFlags.NONE, -1, None)
    except Exception:
        pass
    if failed:
        print(f"{failed} characters could not be typed", file=sys.stderr)
        return 4
    return 0


if __name__ == "__main__":
    sys.exit(main())
