"""The protection list is checked WITHOUT touching real processes (fake process objects)."""
import system_control as S


class FakeProc:
    def __init__(self, name, cmd=""):
        self._n, self._c = name, cmd

    def name(self):
        return self._n

    def cmdline(self):
        return self._c.split()


def test_system_helpers_are_protected():
    for n in ["gnome-shell", "gnome-shell-calendar-server", "gsd-power", "xdg-desktop-portal", "pipewire",
              "Xwayland", "systemd", "ibus-daemon", "tracker-miner-fs-3", "dbus-daemon"]:
        assert not S._safe(FakeProc(n)), n


def test_normal_apps_allowed_and_uziym_protected():
    assert S._safe(FakeProc("firefox")) and S._safe(FakeProc("gnome-calculator"))
    assert not S._safe(FakeProc("python", "python /home/ozi/jarvis/jarvis_gui.py"))
