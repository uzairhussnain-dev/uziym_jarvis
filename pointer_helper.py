#!/usr/bin/python3
"""
pointer_helper.py — mouse control on GNOME Wayland through the official portals
(RemoteDesktop pointer + ScreenCast of the monitor, so clicks can go to exact positions).

The first time, GNOME shows ONE pop-up ("Allow remote interaction / share screen"): click
Share / Allow. The permission token is saved (chmod 600) in ~/jarvis/data/portal_token_pointer;
delete that file to revoke. Runs with the system python3 (python3-gi).

    pointer_helper.py info                     -> screen size, e.g. "1920 1080"
    pointer_helper.py move X Y                 absolute position in pixels (or 0.0-1.0 fractions)
    pointer_helper.py rel DX DY                move relative to the current position
    pointer_helper.py click [left|right|middle] [COUNT] [X Y]
    pointer_helper.py scroll up|down|left|right [STEPS]
Exit codes: 0 ok, 2 permission denied, 3 portal error, 4 bad arguments.
"""
import os
import sys
import time

import gi

gi.require_version("Gio", "2.0")
from gi.repository import Gio, GLib  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import paths  # noqa: E402

TOKEN_FILE = str(paths.data("portal_token_pointer"))
BUS = Gio.bus_get_sync(Gio.BusType.SESSION, None)
NAME, PATH = "org.freedesktop.portal.Desktop", "/org/freedesktop/portal/desktop"
RD, SC = "org.freedesktop.portal.RemoteDesktop", "org.freedesktop.portal.ScreenCast"
SENDER = BUS.get_unique_name()[1:].replace(".", "_")
BUTTONS = {"left": 272, "right": 273, "middle": 274}
_n = [0]


def _tok():
    _n[0] += 1
    return f"uzp{os.getpid()}_{_n[0]}"


def _request(iface, method, fmt, args, opts):
    tok = _tok()
    opts["handle_token"] = GLib.Variant("s", tok)
    path = f"/org/freedesktop/portal/desktop/request/{SENDER}/{tok}"
    loop, out = GLib.MainLoop(), {}

    def on_resp(conn, sender, p, i, sig, params):
        out["code"], out["res"] = params.unpack()
        loop.quit()
    sub = BUS.signal_subscribe(NAME, "org.freedesktop.portal.Request", "Response", path, None,
                               Gio.DBusSignalFlags.NO_MATCH_RULE, on_resp)
    BUS.call_sync(NAME, PATH, iface, method, GLib.Variant(fmt, (*args, opts)), None, Gio.DBusCallFlags.NONE, -1, None)
    GLib.timeout_add_seconds(120, loop.quit)
    loop.run()
    BUS.signal_unsubscribe(sub)
    if out.get("code") != 0:
        raise PermissionError(f"{method} not allowed (code {out.get('code')})")
    return out["res"]


def open_session():
    sess = _request(RD, "CreateSession", "(a{sv})", (), {"session_handle_token": GLib.Variant("s", _tok())})[
        "session_handle"]
    sel = {"types": GLib.Variant("u", 2), "persist_mode": GLib.Variant("u", 2)}     # 2 = pointer
    if os.path.exists(TOKEN_FILE):
        sel["restore_token"] = GLib.Variant("s", open(TOKEN_FILE).read().strip())
    _request(RD, "SelectDevices", "(oa{sv})", (sess,), sel)
    _request(SC, "SelectSources", "(oa{sv})", (sess,), {"types": GLib.Variant("u", 1),      # monitor
                                                         "multiple": GLib.Variant("b", False)})
    res = _request(RD, "Start", "(osa{sv})", (sess, ""), {})
    if res.get("restore_token"):
        os.makedirs(os.path.dirname(TOKEN_FILE), exist_ok=True)
        fd = os.open(TOKEN_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(res["restore_token"])
    streams = res.get("streams") or []
    node, props = streams[0] if streams else (0, {})
    w, h = props.get("size", (1920, 1080))
    return sess, node, w, h


def _call(method, fmt, args):
    BUS.call_sync(NAME, PATH, RD, method, GLib.Variant(fmt, args), None, Gio.DBusCallFlags.NONE, -1, None)


def move_abs(sess, node, w, h, x, y):
    x, y = float(x), float(y)
    if 0 <= x <= 1 and 0 <= y <= 1 and (x % 1 or y % 1 or (x <= 1 and y <= 1)):
        x, y = x * w, y * h
    _call("NotifyPointerMotionAbsolute", "(oa{sv}udd)", (sess, {}, node, max(0.0, min(w - 1, x)),
                                                         max(0.0, min(h - 1, y))))


def main(argv):
    if not argv:
        print(__doc__)
        return 4
    try:
        sess, node, w, h = open_session()
    except PermissionError as e:
        print(f"denied: {e}", file=sys.stderr)
        return 2
    except Exception as e:
        print(f"portal error: {e}", file=sys.stderr)
        return 3
    cmd, rest = argv[0], argv[1:]
    try:
        if cmd == "info":
            print(w, h)
        elif cmd == "move":
            move_abs(sess, node, w, h, rest[0], rest[1])
        elif cmd == "rel":
            _call("NotifyPointerMotion", "(oa{sv}dd)", (sess, {}, float(rest[0]), float(rest[1])))
        elif cmd == "click":
            button = BUTTONS.get(rest[0] if rest else "left", 272)
            count = int(rest[1]) if len(rest) > 1 else 1
            if len(rest) > 3:
                move_abs(sess, node, w, h, rest[2], rest[3])
                time.sleep(0.05)
            for _ in range(max(1, min(3, count))):
                _call("NotifyPointerButton", "(oa{sv}iu)", (sess, {}, button, 1))
                time.sleep(0.03)
                _call("NotifyPointerButton", "(oa{sv}iu)", (sess, {}, button, 0))
                time.sleep(0.08)
        elif cmd == "scroll":
            d = rest[0] if rest else "down"
            steps = int(rest[1]) if len(rest) > 1 else 3
            axis = 1 if d in ("left", "right") else 0
            sign = -1 if d in ("up", "left") else 1
            _call("NotifyPointerAxisDiscrete", "(oa{sv}ui)", (sess, {}, axis, sign * max(1, min(30, steps))))
        else:
            print(f"unknown command {cmd}", file=sys.stderr)
            return 4
    except (IndexError, ValueError) as e:
        print(f"bad arguments: {e}", file=sys.stderr)
        return 4
    finally:
        try:
            BUS.call_sync(NAME, sess, "org.freedesktop.portal.Session", "Close", None, None,
                          Gio.DBusCallFlags.NONE, -1, None)
        except Exception:
            pass
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
