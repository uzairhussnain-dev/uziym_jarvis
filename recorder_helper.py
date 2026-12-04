#!/usr/bin/python3
"""
recorder_helper.py FILE.webm — screen recording with GNOME's built-in recorder
(org.gnome.Shell.Screencast). GNOME stops a recording when the program that started it
exits, so this helper stays alive until it gets SIGTERM / SIGINT or stdin closes, then
stops the recording cleanly. Prints "recording FILE" once started.
"""
import signal
import sys

import gi

gi.require_version("Gio", "2.0")
from gi.repository import Gio, GLib  # noqa: E402

BUS = Gio.bus_get_sync(Gio.BusType.SESSION, None)
DEST, PATH, IFACE = "org.gnome.Shell.Screencast", "/org/gnome/Shell/Screencast", "org.gnome.Shell.Screencast"


def main():
    target = sys.argv[1]
    ok, used = BUS.call_sync(DEST, PATH, IFACE, "Screencast",
                             GLib.Variant("(sa{sv})", (target, {"draw-cursor": GLib.Variant("b", True),
                                                                "framerate": GLib.Variant("i", 30)})),
                             None, Gio.DBusCallFlags.NONE, 10000, None).unpack()
    if not ok:
        print("failed", flush=True)
        return 3
    print(f"recording {used}", flush=True)
    loop = GLib.MainLoop()

    def stop(*_):
        try:
            BUS.call_sync(DEST, PATH, IFACE, "StopScreencast", None, None, Gio.DBusCallFlags.NONE, 10000, None)
        finally:
            loop.quit()
        return False
    GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGTERM, stop)
    GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGINT, stop)
    GLib.io_add_watch(GLib.IOChannel.unix_new(sys.stdin.fileno()), GLib.PRIORITY_DEFAULT,
                      GLib.IOCondition.HUP | GLib.IOCondition.ERR, stop)
    GLib.timeout_add_seconds(3600, stop)                      # safety: at most one hour
    loop.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
