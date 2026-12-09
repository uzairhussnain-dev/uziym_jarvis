#!/usr/bin/python3
"""
type_helper.py — type text / press keys in the focused window on GNOME Wayland, using
the official XDG RemoteDesktop portal (keyboard only). No root, no uinput access.

The first time, GNOME asks to allow remote interaction. The permission token is
saved (chmod 600) in ~/jarvis/data/portal_token so later calls don't ask again.
Revoke: delete that file.

Runs with the *system* python3 (needs python3-gi). Usage:
    type_helper.py "text to type"
    type_helper.py --paste                 press Ctrl+V (Urdu is typed via the clipboard)
    type_helper.py --keys ctrl+t F5 "BackSpace*3"
                                           press key combos (names: ctrl shift alt super +
                                           GDK key names like Return Escape Page_Down F11 Left)
    type_helper.py --serve                 keep one session open; read JSON lines on stdin:
                                           {"op":"type","text":"..."} {"op":"keys","keys":["ctrl+v"]}
                                           answers {"ok": true|false} per line (used by dictation)
Exit codes: 0 ok, 2 permission denied/cancelled, 3 portal error, 4 some keys untypable.
"""
import json
import os
import sys
import time

import gi

gi.require_version("Gio", "2.0")
from gi.repository import Gio, GLib  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import paths  # noqa: E402

TOKEN_FILE = str(paths.data("portal_token"))
BUS = Gio.bus_get_sync(Gio.BusType.SESSION, None)
NAME, PATH = "org.freedesktop.portal.Desktop", "/org/freedesktop/portal/desktop"
IFACE = "org.freedesktop.portal.RemoteDesktop"
SENDER = BUS.get_unique_name()[1:].replace(".", "_")
_counter = [0]

MODS = {"ctrl": 0xFFE3, "control": 0xFFE3, "shift": 0xFFE1, "alt": 0xFFE9, "super": 0xFFEB,
        "win": 0xFFEB, "windows": 0xFFEB, "meta": 0xFFEB}
NAMED = {"enter": 0xFF0D, "return": 0xFF0D, "tab": 0xFF09, "escape": 0xFF1B, "esc": 0xFF1B,
         "backspace": 0xFF08, "delete": 0xFFFF, "del": 0xFFFF, "home": 0xFF50, "left": 0xFF51, "up": 0xFF52,
         "right": 0xFF53, "down": 0xFF54, "page_up": 0xFF55, "pageup": 0xFF55, "page_down": 0xFF56,
         "pagedown": 0xFF56, "end": 0xFF57, "print": 0xFF61, "space": 0x20, "plus": 0x2B, "minus": 0x2D,
         "equal": 0x3D, "insert": 0xFF63, "menu": 0xFF67}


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


def open_session():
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
    return sess


def close_session(sess):
    try:
        BUS.call_sync(NAME, sess, "org.freedesktop.portal.Session", "Close", None,
                      None, Gio.DBusCallFlags.NONE, -1, None)
    except Exception:
        pass


def _key(sess, ks, state):
    BUS.call_sync(NAME, PATH, IFACE, "NotifyKeyboardKeysym",
                  GLib.Variant("(oa{sv}iu)", (sess, {}, ks, state)),
                  None, Gio.DBusCallFlags.NONE, -1, None)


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


def type_text(sess, text):
    failed = 0
    for ks in keysyms(text):
        try:
            for state in (1, 0):            # press, release
                _key(sess, ks, state)
            time.sleep(0.008)
        except Exception:
            failed += 1
    return failed


def keysym_from_name(name):
    n = name.strip()
    if len(n) == 1:
        return ord(n) if ord(n) < 0x100 else 0x01000000 + ord(n)
    low = n.lower()
    if low in NAMED:
        return NAMED[low]
    if low in MODS:
        return MODS[low]
    if low[0] == "f" and low[1:].isdigit() and 1 <= int(low[1:]) <= 24:
        return 0xFFBE + int(low[1:]) - 1
    try:
        gi.require_version("Gdk", "3.0")
        from gi.repository import Gdk
        v = Gdk.keyval_from_name(n)
        if v and v != 0xFFFFFF:
            return v
    except Exception:
        pass
    return None


def press_combo(sess, combo):
    """'ctrl+shift+t', 'F5', 'BackSpace*4' -> press and release. Returns False if unknown."""
    combo = combo.strip()
    times = 1
    if "*" in combo:
        combo, n = combo.rsplit("*", 1)
        times = max(1, min(500, int(n))) if n.strip().isdigit() else 1
    parts = [p for p in combo.split("+") if p] if combo != "+" else ["plus"]
    syms = [keysym_from_name(p) for p in parts]
    if not syms or any(s is None for s in syms):
        return False
    mods, key = syms[:-1], syms[-1]
    for _ in range(times):
        for m in mods:
            _key(sess, m, 1)
            time.sleep(0.03)            # GNOME treats Super specially if it isn't held a moment
        _key(sess, key, 1)
        time.sleep(0.02)
        _key(sess, key, 0)
        time.sleep(0.02)
        for m in reversed(mods):
            _key(sess, m, 0)
        time.sleep(0.015)
    return True


def serve():
    try:
        sess = open_session()
    except Exception as e:
        print(json.dumps({"ok": False, "error": str(e)}), flush=True)
        return 2
    print(json.dumps({"ok": True, "ready": True}), flush=True)
    for line in sys.stdin:
        try:
            req = json.loads(line)
        except Exception:
            print(json.dumps({"ok": False, "error": "bad json"}), flush=True)
            continue
        op = req.get("op")
        try:
            if op == "type":
                ok = type_text(sess, req.get("text", "")) == 0
            elif op == "keys":
                ok = all(press_combo(sess, k) for k in req.get("keys", []))
            elif op == "close":
                print(json.dumps({"ok": True}), flush=True)
                break
            else:
                ok = op == "ping"
        except Exception as e:                 # session lost: tell the caller, it restarts us
            print(json.dumps({"ok": False, "error": str(e)}), flush=True)
            close_session(sess)
            return 3
        print(json.dumps({"ok": ok}), flush=True)
    close_session(sess)
    return 0


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "--serve":
        return serve()
    paste = len(sys.argv) > 1 and sys.argv[1] == "--paste"     # just press Ctrl+V
    keys = sys.argv[2:] if len(sys.argv) > 1 and sys.argv[1] == "--keys" else None
    text = "" if (paste or keys is not None) else (sys.argv[1] if len(sys.argv) > 1 else sys.stdin.read())
    try:
        sess = open_session()
    except PermissionError as e:
        print(f"denied: {e}", file=sys.stderr)
        return 2
    except Exception as e:
        print(f"portal error: {e}", file=sys.stderr)
        return 3
    failed = 0
    if paste:
        keys = ["ctrl+v"]
    for k in keys or []:
        try:
            if not press_combo(sess, k):
                failed += 1
        except Exception:
            failed += 1
    if text:
        failed += type_text(sess, text)
    close_session(sess)
    if failed:
        print(f"{failed} keys could not be typed", file=sys.stderr)
        return 4
    return 0


if __name__ == "__main__":
    sys.exit(main())
