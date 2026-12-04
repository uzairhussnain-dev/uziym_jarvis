#!/usr/bin/python3
"""
tray_helper.py — Uziym's icon in the top bar.

A StatusNotifierItem + menu over D-Bus (what Ubuntu's built-in "AppIndicator" extension
shows), written with the system python3-gi (no extra packages). The window starts it
and talks to it over stdin / stdout:

  stdin  (from the window):  state <ready|listening|thinking|speaking|dictation|off|offline>
                             wake <0|1>     dict <0|1>
  stdout (to the window)  :  show   talk   dictate   wake   quit
"""
import math
import os
import sys

import gi

gi.require_version("Gio", "2.0")
from gi.repository import Gio, GLib  # noqa: E402

SNI_XML = """<node><interface name="org.kde.StatusNotifierItem">
<property name="Category" type="s" access="read"/><property name="Id" type="s" access="read"/>
<property name="Title" type="s" access="read"/><property name="Status" type="s" access="read"/>
<property name="WindowId" type="i" access="read"/><property name="IconName" type="s" access="read"/>
<property name="IconPixmap" type="a(iiay)" access="read"/>
<property name="OverlayIconName" type="s" access="read"/><property name="OverlayIconPixmap" type="a(iiay)" access="read"/>
<property name="AttentionIconName" type="s" access="read"/><property name="AttentionIconPixmap" type="a(iiay)" access="read"/>
<property name="AttentionMovieName" type="s" access="read"/><property name="ToolTip" type="(sa(iiay)ss)" access="read"/>
<property name="ItemIsMenu" type="b" access="read"/><property name="Menu" type="o" access="read"/>
<property name="IconThemePath" type="s" access="read"/>
<method name="ContextMenu"><arg name="x" type="i" direction="in"/><arg name="y" type="i" direction="in"/></method>
<method name="Activate"><arg name="x" type="i" direction="in"/><arg name="y" type="i" direction="in"/></method>
<method name="SecondaryActivate"><arg name="x" type="i" direction="in"/><arg name="y" type="i" direction="in"/></method>
<method name="Scroll"><arg name="delta" type="i" direction="in"/><arg name="orientation" type="s" direction="in"/></method>
<signal name="NewTitle"/><signal name="NewIcon"/><signal name="NewAttentionIcon"/><signal name="NewOverlayIcon"/>
<signal name="NewToolTip"/><signal name="NewStatus"><arg name="status" type="s"/></signal>
</interface></node>"""

MENU_XML = """<node><interface name="com.canonical.dbusmenu">
<property name="Version" type="u" access="read"/><property name="TextDirection" type="s" access="read"/>
<property name="Status" type="s" access="read"/><property name="IconThemePath" type="as" access="read"/>
<method name="GetLayout"><arg type="i" name="parentId" direction="in"/><arg type="i" name="recursionDepth" direction="in"/>
<arg type="as" name="propertyNames" direction="in"/><arg type="u" name="revision" direction="out"/>
<arg type="(ia{sv}av)" name="layout" direction="out"/></method>
<method name="GetGroupProperties"><arg type="ai" name="ids" direction="in"/><arg type="as" name="propertyNames" direction="in"/>
<arg type="a(ia{sv})" name="properties" direction="out"/></method>
<method name="GetProperty"><arg type="i" name="id" direction="in"/><arg type="s" name="name" direction="in"/>
<arg type="v" name="value" direction="out"/></method>
<method name="Event"><arg type="i" name="id" direction="in"/><arg type="s" name="eventId" direction="in"/>
<arg type="v" name="data" direction="in"/><arg type="u" name="timestamp" direction="in"/></method>
<method name="EventGroup"><arg type="a(isvu)" name="events" direction="in"/><arg type="ai" name="idErrors" direction="out"/></method>
<method name="AboutToShow"><arg type="i" name="id" direction="in"/><arg type="b" name="needUpdate" direction="out"/></method>
<method name="AboutToShowGroup"><arg type="ai" name="ids" direction="in"/><arg type="ai" name="updatesNeeded" direction="out"/>
<arg type="ai" name="idErrors" direction="out"/></method>
<signal name="ItemsPropertiesUpdated"><arg type="a(ia{sv})" name="updatedProps"/><arg type="a(ias)" name="removedProps"/></signal>
<signal name="LayoutUpdated"><arg type="u" name="revision"/><arg type="i" name="parent"/></signal>
<signal name="ItemActivationRequested"><arg type="i" name="id"/><arg type="u" name="timestamp"/></signal>
</interface></node>"""

COLORS = {"ready": (34, 211, 238), "listening": (52, 211, 153), "thinking": (251, 191, 36),
          "transcribing": (251, 191, 36), "speaking": (56, 189, 248), "dictation": (167, 139, 250),
          "off": (139, 151, 173), "offline": (248, 113, 113), "starting": (139, 151, 173)}
TIPS = {"ready": "Ready - say “Hey {name}” or press Super+J", "listening": "Listening…", "thinking": "Thinking…",
        "transcribing": "Understanding…", "speaking": "Speaking…", "dictation": "Dictation on - say “stop typing”",
        "off": "Wake word off - press Super+J to talk", "offline": "Offline - basic commands only",
        "starting": "Starting…"}
NAME = os.environ.get("ASSISTANT_NAME", "Fatima")
DEBUG = os.environ.get("TRAY_DEBUG") == "1"


def dbg(*a):
    if DEBUG:
        print("# tray:", *a, file=sys.stderr, flush=True)


def orb_pixmap(size, rgb):
    """ARGB32 (network byte order) image of a glowing ring with a dot, like the window's orb."""
    r0, g0, b0 = rgb
    out = bytearray()
    c = (size - 1) / 2.0
    ring_r, ring_w, dot_r = size * 0.40, max(1.6, size * 0.085), size * 0.17
    for y in range(size):
        for x in range(size):
            d = math.hypot(x - c, y - c)
            ring = max(0.0, 1.0 - abs(d - ring_r) / ring_w)
            dot = max(0.0, min(1.0, dot_r + 0.5 - d))
            glow = max(0.0, 1.0 - d / (ring_r + ring_w)) * 0.22
            a = max(ring, dot, glow)
            out += bytes((int(255 * a), r0, g0, b0))
    return bytes(out)


class Tray:
    def __init__(self, loop):
        self.loop = loop
        self.state, self.wake, self.dict, self.rev = "starting", True, False, 1
        self.buf = b""
        self._pix = {}
        self.bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        self.name = f"org.kde.StatusNotifierItem-{os.getpid()}-1"
        sni = Gio.DBusNodeInfo.new_for_xml(SNI_XML).interfaces[0]
        menu = Gio.DBusNodeInfo.new_for_xml(MENU_XML).interfaces[0]
        self.bus.register_object("/StatusNotifierItem", sni, self.sni_call, self.sni_get, None)
        self.bus.register_object("/MenuBar", menu, self.menu_call, self.menu_get, None)
        self.owned = False
        Gio.bus_own_name_on_connection(self.bus, self.name, Gio.BusNameOwnerFlags.NONE,
                                       self.on_name, None)
        Gio.bus_watch_name_on_connection(self.bus, "org.kde.StatusNotifierWatcher",
                                         Gio.BusNameWatcherFlags.NONE, self.on_watcher, None)
        GLib.io_add_watch(GLib.IOChannel.unix_new(sys.stdin.fileno()), GLib.PRIORITY_DEFAULT,
                          GLib.IOCondition.IN | GLib.IOCondition.HUP | GLib.IOCondition.ERR, self.on_stdin)

    # ---------------------------------------------------- registration
    def on_name(self, conn, name):
        self.owned = True
        self.register()

    def on_watcher(self, conn, name, owner):
        self.register()

    def register(self):
        if not self.owned:
            return
        dbg("registering", self.name)
        try:
            self.bus.call_sync("org.kde.StatusNotifierWatcher", "/StatusNotifierWatcher",
                               "org.kde.StatusNotifierWatcher", "RegisterStatusNotifierItem",
                               GLib.Variant("(s)", (self.name,)), None, Gio.DBusCallFlags.NONE, 3000, None)
        except Exception as e:
            print(f"# tray: no top-bar host ({e})", file=sys.stderr, flush=True)

    # ---------------------------------------------------- item
    def pixmaps(self):
        if self.state not in self._pix:
            rgb = COLORS.get(self.state, COLORS["ready"])
            self._pix[self.state] = [(s, s, orb_pixmap(s, rgb)) for s in (22, 32, 48)]
        return self._pix[self.state]

    def tooltip(self):
        return f"Uziym ({NAME}): " + TIPS.get(self.state, "").format(name=NAME)

    def sni_get(self, conn, sender, path, iface, prop):
        dbg("get", prop)
        v = {"Category": ("s", "ApplicationStatus"), "Id": ("s", "uziym"), "Title": ("s", "Uziym"),
             "Status": ("s", "Active"), "WindowId": ("i", 0), "IconName": ("s", ""),
             "IconPixmap": ("a(iiay)", self.pixmaps()), "OverlayIconName": ("s", ""),
             "OverlayIconPixmap": ("a(iiay)", []), "AttentionIconName": ("s", ""),
             "AttentionIconPixmap": ("a(iiay)", []), "AttentionMovieName": ("s", ""),
             "ToolTip": ("(sa(iiay)ss)", ("", [], "Uziym", self.tooltip())), "ItemIsMenu": ("b", False),
             "Menu": ("o", "/MenuBar"), "IconThemePath": ("s", "")}.get(prop)
        return GLib.Variant(*v) if v else None

    def sni_call(self, conn, sender, path, iface, method, params, inv):
        if method == "Activate":
            self.send("show")
        elif method == "SecondaryActivate":
            self.send("talk")
        inv.return_value(None)

    def emit(self, path, iface, signal, params=None):
        try:
            self.bus.emit_signal(None, path, iface, signal, params)
        except Exception:
            pass

    # ---------------------------------------------------- menu
    def items(self):
        return [
            (1, {"label": GLib.Variant("s", "Show / hide window")}),
            (2, {"label": GLib.Variant("s", "Talk now  (Super+J)")}),
            (3, {"label": GLib.Variant("s", ("Stop dictation" if self.dict else "Start dictation")
                                       + "  (Super+Shift+J)")}),
            (4, {"label": GLib.Variant("s", f"Wake word “Hey {NAME}”"),
                 "toggle-type": GLib.Variant("s", "checkmark"), "toggle-state": GLib.Variant("i", int(self.wake))}),
            (5, {"type": GLib.Variant("s", "separator")}),
            (6, {"label": GLib.Variant("s", "Quit Uziym")}),
        ]

    def menu_get(self, conn, sender, path, iface, prop):
        v = {"Version": ("u", 3), "TextDirection": ("s", "ltr"), "Status": ("s", "normal"),
             "IconThemePath": ("as", [])}.get(prop)
        return GLib.Variant(*v) if v else None

    def menu_call(self, conn, sender, path, iface, method, params, inv):
        dbg("menu", method)
        if method == "GetLayout":
            kids = [GLib.Variant("(ia{sv}av)", (i, p, [])) for i, p in self.items()]
            root = (0, {"children-display": GLib.Variant("s", "submenu")}, kids)
            inv.return_value(GLib.Variant("(u(ia{sv}av))", (self.rev, root)))
        elif method == "GetGroupProperties":
            ids = params.unpack()[0]
            res = [(i, p) for i, p in self.items() if not ids or i in ids]
            inv.return_value(GLib.Variant("(a(ia{sv}))", (res,)))
        elif method == "GetProperty":
            i, name = params.unpack()
            p = dict(self.items()).get(i, {})
            inv.return_value(GLib.Variant("(v)", (p.get(name, GLib.Variant("s", "")),)))
        elif method == "Event":
            i, ev = params.unpack()[:2]
            if ev == "clicked":
                self.clicked(i)
            inv.return_value(None)
        elif method == "EventGroup":
            for i, ev, _d, _t in params.unpack()[0]:
                if ev == "clicked":
                    self.clicked(i)
            inv.return_value(GLib.Variant("(ai)", ([],)))
        elif method == "AboutToShow":
            inv.return_value(GLib.Variant("(b)", (False,)))
        elif method == "AboutToShowGroup":
            inv.return_value(GLib.Variant("(aiai)", ([], [])))
        else:
            inv.return_value(None)

    def clicked(self, i):
        self.send({1: "show", 2: "talk", 3: "dictate", 4: "wake", 6: "quit"}.get(i, ""))

    def menu_changed(self):
        self.rev += 1
        self.emit("/MenuBar", "com.canonical.dbusmenu", "LayoutUpdated", GLib.Variant("(ui)", (self.rev, 0)))

    # ---------------------------------------------------- window <-> tray
    def send(self, cmd):
        if cmd:
            print(cmd, flush=True)

    def on_stdin(self, ch, cond):
        try:
            data = os.read(sys.stdin.fileno(), 4096)
        except OSError:
            data = b""
        if not data:                              # the window closed: go away too
            self.loop.quit()
            return False
        self.buf += data
        while b"\n" in self.buf:
            line, self.buf = self.buf.split(b"\n", 1)
            parts = line.decode("utf-8", "ignore").split(maxsplit=1)
            if len(parts) != 2:
                continue
            what, val = parts
            if what == "name":
                global NAME
                NAME = val.strip()
                self.menu_changed()
                self.emit("/StatusNotifierItem", "org.kde.StatusNotifierItem", "NewToolTip")
            elif what == "state" and val != self.state:
                self.state = val
                self.emit("/StatusNotifierItem", "org.kde.StatusNotifierItem", "NewIcon")
                self.emit("/StatusNotifierItem", "org.kde.StatusNotifierItem", "NewToolTip")
            elif what == "wake" and bool(int(val)) != self.wake:
                self.wake = bool(int(val))
                self.menu_changed()
            elif what == "dict" and bool(int(val)) != self.dict:
                self.dict = bool(int(val))
                self.menu_changed()
        return True


def main():
    loop = GLib.MainLoop()
    Tray(loop)
    loop.run()


if __name__ == "__main__":
    main()
