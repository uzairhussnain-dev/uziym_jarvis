#!/usr/bin/python3
"""
hotkey.py — what Uziym's keyboard shortcuts run (GNOME custom shortcuts).

    hotkey.py talk        Super+J        talk (stops by itself when you stop talking);
                                         while she speaks: stop her; while dictating: stop dictation
    hotkey.py dictate     Super+Shift+J  dictation on / off
    hotkey.py stop                       stop everything
    hotkey.py --install                  add both shortcuts to GNOME (Settings > Keyboard > Shortcuts)
    hotkey.py --remove                   remove them again

If Uziym isn't running, pressing a shortcut starts it. Talks to the running Uziym
through ~/jarvis/data/jarvis.sock (a local socket only your user can open).
"""
import re
import socket
import subprocess
import sys
from pathlib import Path

HOME = Path(__file__).resolve().parent
sys.path.insert(0, str(HOME))
import paths  # noqa: E402

SOCK = paths.data("jarvis.sock")
SCHEMA = "org.gnome.settings-daemon.plugins.media-keys"
BASE = "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/"
SHORTCUTS = {  # id: (name shown in Settings, command, key)
    "uziym-talk": ("Uziym: talk / stop", "talk", "<Super>j"),
    "uziym-dictate": ("Uziym: dictation on/off", "dictate", "<Shift><Super>j"),
}


def send(cmd):
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(5)
    s.connect(str(SOCK))
    s.sendall(cmd.encode())
    out = s.recv(200).decode("utf-8", "ignore")
    s.close()
    return out


def _gs(*args):
    return subprocess.run(["gsettings", *args], capture_output=True, text=True).stdout.strip()


def install():
    paths = re.findall(r"'([^']+)'", _gs("get", SCHEMA, "custom-keybindings"))
    for key, (name, cmd, binding) in SHORTCUTS.items():
        path = f"{BASE}{key}/"
        if path not in paths:
            paths.append(path)
        rel = f"{SCHEMA}.custom-keybinding:{path}"
        _gs("set", rel, "name", name)
        _gs("set", rel, "command", f"/usr/bin/python3 {HOME / 'hotkey.py'} {cmd}")
        _gs("set", rel, "binding", binding)
    _gs("set", SCHEMA, "custom-keybindings", str(paths))
    print("Installed: Super+J = talk / stop,  Super+Shift+J = dictation on/off")


def remove():
    paths = re.findall(r"'([^']+)'", _gs("get", SCHEMA, "custom-keybindings"))
    keep = [p for p in paths if not any(p == f"{BASE}{k}/" for k in SHORTCUTS)]
    for k in SHORTCUTS:
        subprocess.run(["gsettings", "reset-recursively", f"{SCHEMA}.custom-keybinding:{BASE}{k}/"],
                       capture_output=True)
    _gs("set", SCHEMA, "custom-keybindings", str(keep) if keep else "@as []")
    print("Removed the Uziym shortcuts.")


def main():
    arg = sys.argv[1] if len(sys.argv) > 1 else "talk"
    if arg == "--install":
        return install()
    if arg == "--remove":
        return remove()
    try:
        print(send(arg))
    except OSError:                                  # not running: start it (the window)
        subprocess.Popen([str(HOME / "start-jarvis.sh"), "--gui"], start_new_session=True,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        print("Uziym was not running - starting it.")


if __name__ == "__main__":
    main()
