"""
pc_control.py — safe desktop-control tools for Jarvis (Ubuntu / GNOME / PipeWire).

Every action is harmless and reversible: no shell commands from the AI, no file
deletion, no shutdown. Apps are launched only from installed .desktop entries,
files are only opened (never changed), keys are only the shortcuts listed here.

Tools (registered into jarvise by jarvis_groq.py):
  open_app {"name": "firefox"}            open_website {"url": "youtube.com"}
  volume / brightness / media / lock_screen / type_text / copy_text / play_youtube
  browser_keys {"action": "new_tab"}      press_keys {"keys": "ctrl+t"}
  battery {}                              bluetooth {"action": "connect", "device": "earbuds"}
  open_folder {"name": "downloads"}       find_file {"query": "cv", "type": "pdf", "when": "today"}
  screenshot {"what": "screen|window"}    do_not_disturb {"action": "on|off"}
  whatsapp {"to": "Ali", "message": "..."}  save_contact / remove_contact / list_contacts
  selected_text {"action": "read|translate|fix|summarize|explain", "language": "Urdu"}
"""
import configparser
import difflib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

APP_DIRS = [
    Path.home() / ".local/share/applications",
    Path("/usr/share/applications"),
    Path("/usr/local/share/applications"),
    Path("/var/lib/snapd/desktop/applications"),
    Path("/var/lib/flatpak/exports/share/applications"),
    Path.home() / ".local/share/flatpak/exports/share/applications",
]
ALIASES = {
    "browser": "firefox", "web browser": "firefox", "chrome": "chromium", "google chrome": "chromium",
    "files": "files", "file manager": "files", "explorer": "files", "file explorer": "files",
    "terminal": "terminal", "cmd": "terminal", "command prompt": "terminal", "powershell": "terminal",
    "vscode": "visual studio code", "vs code": "visual studio code", "code": "visual studio code",
    "calculator": "calculator", "calc": "calculator", "notepad": "text editor", "editor": "text editor",
    "settings": "settings", "control panel": "settings",
}
import paths

WIN = paths.IS_WINDOWS
if WIN:
    import win_platform as W  # noqa: E402

_HERE = paths.CODE
DATA = paths.DATA_DIR


def _args(a):
    if isinstance(a, str):
        try:
            return json.loads(a or "{}")
        except Exception:
            return {"name": a, "url": a, "action": a, "query": a, "text": a}
    return a or {}


def _run(cmd, timeout=5):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.returncode == 0, (p.stdout or p.stderr).strip()
    except Exception as e:
        return False, str(e)


def open_url(url):
    """Open a URL / file / folder with the user's default app."""
    if WIN:
        return W.open_uri(str(url))
    subprocess.Popen(["xdg-open", str(url)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True)


def _open_path(path):
    if WIN:
        return W.open_uri(str(path))
    exe = shutil.which("gio")
    cmd = [exe, "open", str(path)] if exe else ["xdg-open", str(path)]
    subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)


def _apps():
    """Yield (desktop_id, name, generic_name) for visible installed apps."""
    seen = set()
    for d in APP_DIRS:
        if not d.is_dir():
            continue
        for f in sorted(d.glob("*.desktop")):
            if f.name in seen:
                continue
            seen.add(f.name)
            cp = configparser.ConfigParser(interpolation=None, strict=False)
            try:
                cp.read(f, encoding="utf-8")
                e = cp["Desktop Entry"]
            except Exception:
                continue
            if e.get("NoDisplay", "false").lower() == "true" or e.get("Type") != "Application":
                continue
            yield f.stem, e.get("Name", ""), e.get("GenericName", ""), e.get("Keywords", "")


def open_app(a):
    q = str(_args(a).get("name") or _args(a).get("app") or "").strip().lower()
    q = re.sub(r"^(the|my)\s+", "", q).rstrip(".!? ")
    if not q:
        return "Which app should I open?"
    asked, q = q, ALIASES.get(q, q)
    if WIN:
        found = W.launch_app(asked)
        if found:
            return f"Opening {found}."
        best = None
    else:
        best = None
    score = 0
    for did, name, generic, kw in ([] if WIN else _apps()):
        n, g, k, i = name.lower(), generic.lower(), kw.lower(), did.lower()
        s = (100 if n == q else 80 if n.startswith(q) else 60 if q in n else
             50 if q in i else 40 if q in g else 30 if q in k else 0)
        if s > score:
            best, score = (did, name), s
    if not best:
        # not an app: maybe a folder ("open downloads") or a file ("open my cv")
        folder = _folder_path(asked)
        if folder:
            return open_folder({"name": asked})
        hit = _search_files(asked, strict=True, limit=1)
        if hit:
            _open_path(hit[0][1])
            return f"Opening {hit[0][1].name} from {_where(hit[0][1])}."
        return f"I couldn't find an installed app or a file called '{asked}'."
    if shutil.which("gtk-launch"):
        subprocess.Popen(["gtk-launch", best[0]], stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)
        return f"Opening {best[1]}."
    return "gtk-launch is not available."


def open_website(a):
    url = str(_args(a).get("url") or _args(a).get("site") or "").strip()
    if not url:
        return "Which website?"
    if not re.match(r"^https?://", url):
        if " " in url or "." not in url:
            from urllib.parse import quote_plus
            url = "https://www.google.com/search?q=" + quote_plus(url)
        else:
            url = "https://" + url
    open_url(url)
    return f"Opening {url}."


def _level(a):
    try:
        return max(0, min(100, int(float(str(a.get("level", "")).rstrip("%")))))
    except Exception:
        return None


def volume(a):
    a = _args(a)
    act = str(a.get("action", "")).lower()
    lvl = _level(a)
    if WIN:
        return W.volume(act, lvl)
    sink = "@DEFAULT_AUDIO_SINK@"
    if act in ("mute", "off"):
        _run(["wpctl", "set-mute", sink, "1"]); return "Muted."
    if act in ("unmute", "on"):
        _run(["wpctl", "set-mute", sink, "0"]); return "Unmuted."
    if act == "up":
        _run(["wpctl", "set-mute", sink, "0"]); _run(["wpctl", "set-volume", "-l", "1.0", sink, f"{lvl or 10}%+"])
    elif act == "down":
        _run(["wpctl", "set-volume", sink, f"{lvl or 10}%-"])
    elif lvl is not None:
        _run(["wpctl", "set-mute", sink, "0"]); _run(["wpctl", "set-volume", "-l", "1.0", sink, f"{lvl}%"])
    ok, out = _run(["wpctl", "get-volume", sink])
    m = re.search(r"([\d.]+)", out or "")
    return f"Volume is {round(float(m.group(1)) * 100)}%." if m else "Volume changed."


_BR = ["gdbus", "call", "--session", "--dest", "org.gnome.SettingsDaemon.Power",
       "--object-path", "/org/gnome/SettingsDaemon/Power"]


def _get_brightness():
    ok, out = _run(_BR + ["--method", "org.freedesktop.DBus.Properties.Get",
                          "org.gnome.SettingsDaemon.Power.Screen", "Brightness"])
    m = re.search(r"(-?\d+)", out or "")
    return int(m.group(1)) if ok and m else None


def brightness(a):
    a = _args(a)
    act = str(a.get("action", "")).lower()
    lvl = _level(a)
    if WIN:
        return W.brightness(act, lvl)
    cur = _get_brightness()
    if cur is None or cur < 0:
        return "I can't control the screen brightness on this display."
    new = (cur + (lvl or 10) if act == "up" else cur - (lvl or 10) if act == "down"
           else lvl if lvl is not None else cur)
    new = max(5, min(100, new))           # never fully black
    _run(_BR + ["--method", "org.freedesktop.DBus.Properties.Set",
                "org.gnome.SettingsDaemon.Power.Screen", "Brightness", f"<int32 {new}>"])
    return f"Brightness is {new}%."


def media(a):
    act = str(_args(a).get("action", "play_pause")).lower().replace(" ", "_").replace("-", "_")
    if WIN:
        return W.media({"skip": "next", "back": "previous", "toggle": "play_pause"}.get(act, act))
    method = {"play_pause": "PlayPause", "play": "Play", "pause": "Pause", "toggle": "PlayPause",
              "next": "Next", "skip": "Next", "previous": "Previous", "back": "Previous",
              "stop": "Stop"}.get(act, "PlayPause")
    ok, out = _run(["gdbus", "call", "--session", "--dest", "org.freedesktop.DBus",
                    "--object-path", "/org/freedesktop/DBus", "--method", "org.freedesktop.DBus.ListNames"])
    players = re.findall(r"org\.mpris\.MediaPlayer2\.[\w.\-]+", out or "")
    if not players:
        return "No media player is running."
    for p in players:
        _run(["gdbus", "call", "--session", "--dest", p, "--object-path", "/org/mpris/MediaPlayer2",
              "--method", f"org.mpris.MediaPlayer2.Player.{method}"])
    return {"PlayPause": "Toggled play/pause.", "Next": "Next track.",
            "Previous": "Previous track."}.get(method, f"{method}.")


def play_youtube(a):
    """Find the first YouTube result and play it in the user's normal browser."""
    a = _args(a)
    q = str(a.get("query") or a.get("name") or a.get("url") or "").strip()
    if not q:
        return "What should I play on YouTube?"
    from urllib.parse import quote_plus
    results = "https://www.youtube.com/results?search_query=" + quote_plus(q)
    url, title = results, None
    try:
        import requests
        r = requests.get(results, timeout=10, headers={
            "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) Firefox/130.0", "Accept-Language": "en"})
        vid = re.search(r'"videoId":"([\w-]{11})"', r.text)
        t = re.search(r'"title":\{"runs":\[\{"text":"([^"]{2,120})"', r.text)
        if vid:
            url = f"https://www.youtube.com/watch?v={vid.group(1)}"
            title = t.group(1).encode().decode("unicode_escape", "ignore") if t else None
    except Exception:
        pass
    open_url(url)
    return f"Playing {title} on YouTube." if title else f"Opening YouTube results for {q}."


# ================================================================ clipboard / typing / keys
_CLIP_PID = DATA / "clip.pid"
_PLAIN = str.maketrans({"’": "'", "‘": "'", "“": '"', "”": '"', "–": "-",
                        "—": "-", "…": "...", " ": " "})


def plain(text):
    """Curly quotes / dashes -> plain ASCII so they can be typed on any keyboard layout."""
    return str(text).translate(_PLAIN)


def copy_text(a):
    """Put text on the clipboard (Wayland blocks apps from typing into other windows)."""
    text = str(_args(a).get("text") or _args(a).get("name") or "").strip()
    if not text:
        return "What should I type?"
    if WIN:
        W.set_clipboard(text)
        return "Copied. Press Ctrl+V where you want it."
    try:                                   # replace any previous clipboard helper
        old = int(_CLIP_PID.read_text())
        os.kill(old, 15)
    except Exception:
        pass
    helper = _HERE / "clip_helper.py"
    p = subprocess.Popen([sys.executable, str(helper)], stdin=subprocess.PIPE,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    p.stdin.write(text.encode("utf-8"))
    p.stdin.close()
    try:
        _CLIP_PID.parent.mkdir(exist_ok=True)
        _CLIP_PID.write_text(str(p.pid))
    except Exception:
        pass
    return "Copied. Press Ctrl+V where you want it."


TYPE_DELAY = float(os.environ.get("TYPE_DELAY", "2"))
HELPER = str(_HERE / "type_helper.py")


def _can_type():
    if WIN:
        return True
    return (DATA / "portal_token").exists() and Path("/usr/bin/python3").exists()


def is_latin(text):
    return all(ord(c) < 0x100 or c in "\n\t" for c in text)


def _type_now(text):
    """Type immediately (no delay) into the focused window. Urdu goes via clipboard + Ctrl+V."""
    text = plain(text)
    if WIN:
        W.type_text(text)
        return
    if is_latin(text):
        subprocess.run(["/usr/bin/python3", HELPER, text], timeout=120,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        copy_text({"text": text})
        time.sleep(0.6)
        subprocess.run(["/usr/bin/python3", HELPER, "--paste"], timeout=60,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def type_text(a):
    """Type text into whichever window has focus (GNOME portal permission, granted once)."""
    text = str(_args(a).get("text") or _args(a).get("name") or "")
    if not text.strip():
        return "What should I type?"
    if not _can_type():
        return copy_text({"text": text}) + " (Typing permission isn't set up, so I copied it instead.)"

    def worker():
        time.sleep(TYPE_DELAY)                       # time to click into the target window
        _type_now(text)

    threading.Thread(target=worker, daemon=True).start()
    return f"Typing in {TYPE_DELAY:g} seconds. Click where you want the text."


def keys(combos, delay=0.15):
    """Press key combos in the focused window. Returns True if the helper succeeded."""
    if WIN:
        time.sleep(delay)
        return W.keys(combos)
    if not _can_type():
        return False
    time.sleep(delay)
    try:
        p = subprocess.run(["/usr/bin/python3", HELPER, "--keys", *combos], timeout=25,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return p.returncode == 0
    except Exception:
        return False


_NO_KEYS = ("I can't press keys yet: the keyboard permission isn't set up. Say 'type hello' once "
            "and click Allow in the pop-up.")

BROWSER = {   # action: (keys, reply)
    "new_tab": (["ctrl+t"], "New tab."), "close_tab": (["ctrl+w"], "Tab closed."),
    "reopen_tab": (["ctrl+shift+t"], "Reopened the last tab."),
    "next_tab": (["ctrl+Tab"], "Next tab."), "previous_tab": (["ctrl+shift+Tab"], "Previous tab."),
    "back": (["alt+Left"], "Going back."), "forward": (["alt+Right"], "Going forward."),
    "refresh": (["F5"], "Refreshing."), "scroll_down": (["Page_Down"], "Scrolling down."),
    "scroll_up": (["Page_Up"], "Scrolling up."), "top": (["ctrl+Home"], "Top of the page."),
    "bottom": (["ctrl+End"], "Bottom of the page."), "fullscreen": (["F11"], "Full screen toggled."),
    "zoom_in": (["ctrl+equal"], "Zoomed in."), "zoom_out": (["ctrl+minus"], "Zoomed out."),
    "zoom_reset": (["ctrl+0"], "Zoom reset."), "close_window": (["alt+F4"], "Closing the window."),
    "new_window": (["ctrl+n"], "New window."), "private_window": (["ctrl+shift+p"], "Private window."),
    "find": (["ctrl+f"], "Find is open. Type what to search for."), "bookmark": (["ctrl+d"], "Bookmark dialog open."),
    "history": (["ctrl+h"], "History opened."), "address_bar": (["ctrl+l"], "Address bar selected."),
    "switch_window": (["alt+Tab"], "Switched window."), "show_desktop": (["super+d"], "Showing the desktop."),
    "escape": (["Escape"], "Done."), "enter": (["Return"], "Pressed Enter."),
    "undo": (["ctrl+z"], "Undone."), "redo": (["ctrl+shift+z"], "Redone."),
    "select_all": (["ctrl+a"], "Selected all."), "copy": (["ctrl+c"], "Copied."),
    "paste": (["ctrl+v"], "Pasted."), "save": (["ctrl+s"], "Saved."),
}


def browser_keys(a):
    act = str(_args(a).get("action") or "").lower().strip().replace(" ", "_").replace("-", "_")
    if act not in BROWSER:
        return "I don't know that shortcut. Try: new tab, close tab, go back, scroll down, full screen."
    combos, reply = BROWSER[act]
    return reply if keys(combos) else _NO_KEYS


_SPOKEN_KEYS = {"control": "ctrl", "ctrl": "ctrl", "shift": "shift", "alt": "alt", "super": "super",
                "windows": "super", "window": "super", "win": "super", "enter": "Return", "return": "Return",
                "escape": "Escape", "esc": "Escape", "space": "space", "spacebar": "space", "tab": "Tab",
                "backspace": "BackSpace", "back space": "BackSpace", "delete": "Delete", "up": "Up",
                "down": "Down", "left": "Left", "right": "Right", "home": "Home", "end": "End",
                "page up": "Page_Up", "page down": "Page_Down", "print screen": "Print", "plus": "equal",
                "minus": "minus", "arrow up": "Up", "arrow down": "Down", "arrow left": "Left",
                "arrow right": "Right", "up arrow": "Up", "down arrow": "Down", "left arrow": "Left",
                "right arrow": "Right"}


def _parse_keys(spoken):
    """'control shift t' / 'ctrl+t' / 'alt f4' / 'enter' -> 'ctrl+shift+t' (or None)."""
    s = spoken.lower().replace("+", " ").replace("-", " ").strip(" .")
    for multi in ("page up", "page down", "back space", "print screen", "arrow up", "arrow down", "arrow left",
                  "arrow right", "up arrow", "down arrow", "left arrow", "right arrow"):
        s = s.replace(multi, multi.replace(" ", "_"))
    parts = []
    for w in s.split():
        w = w.replace("_", " ")
        k = _SPOKEN_KEYS.get(w)
        if k is None:
            if re.fullmatch(r"f([1-9]|1[0-2])", w):
                k = w.upper()
            elif re.fullmatch(r"[a-z0-9]", w):
                k = w
            else:
                return None
        parts.append(k)
    if not parts:
        return None
    mods = [p for p in parts if p in ("ctrl", "shift", "alt", "super")]
    rest = [p for p in parts if p not in ("ctrl", "shift", "alt", "super")]
    if len(rest) > 1:
        return None
    if not rest:                                 # "press shift" -> the modifier itself
        rest = [mods.pop()]
    return "+".join(mods + rest)


def press_keys(a):
    k = _args(a).get("keys") or _args(a).get("key") or ""
    combo = _parse_keys(str(k))
    if not combo:
        return f"I don't know the key '{k}'."
    return f"Pressed {combo.replace('+', ' + ')}." if keys([combo]) else _NO_KEYS


# ================================================================ battery
def _battery_info():
    if WIN or not Path("/sys/class/power_supply").exists():
        import psutil
        b = psutil.sensors_battery()
        if b is None:
            return None
        status = "Full" if b.power_plugged and b.percent >= 99 else "Charging" if b.power_plugged else "Discharging"
        return int(round(b.percent)), status, "psutil"
    for d in sorted(Path("/sys/class/power_supply").glob("BAT*")):
        try:
            cap = int((d / "capacity").read_text().strip())
            status = (d / "status").read_text().strip()
            return cap, status, d.name
        except Exception:
            continue
    return None


def _dur(hours):
    mins = int(round(hours * 60))
    h, m = divmod(mins, 60)
    out = []
    if h:
        out.append(f"{h} hour{'s' if h != 1 else ''}")
    if m and h < 3:
        out.append(f"{m} minute{'s' if m != 1 else ''}")
    return " ".join(out) or "a minute"


def battery(a=None):
    info = _battery_info()
    if not info:
        return "I can't find a battery on this computer."
    cap, status, name = info
    est = ""
    if name == "psutil":
        import psutil
        b = psutil.sensors_battery()
        out = ""
        if b and b.secsleft and b.secsleft > 0 and not b.power_plugged:
            est = f", about {_dur(b.secsleft / 3600)} left"
    else:
        ok, out = _run(["upower", "-i", f"/org/freedesktop/UPower/devices/battery_{name}"])
    m = re.search(r"time to (empty|full):\s+([\d.]+)\s+(\w+)", out or "")
    if m:
        val = float(m.group(2))
        hours = val if m.group(3).startswith("hour") else val / 60 if m.group(3).startswith("min") else val / 3600
        est = f", about {_dur(hours)} left" if m.group(1) == "empty" else f", full in about {_dur(hours)}"
    if status == "Charging":
        return f"Battery is at {cap}% and charging{est}."
    if status == "Full" or (status == "Not charging" and cap >= 95):
        return f"Battery is full ({cap}%) and plugged in."
    if status == "Not charging":
        return f"Battery is at {cap}%, plugged in but not charging."
    return f"Battery is at {cap}%{est}."


_bat_state = {"started": False}


def _battery_loop():
    import reminders
    import settings
    warned = set()
    while True:
        try:
            info = _battery_info()
            if info and settings.get_bool("battery_alerts"):
                cap, status, _ = info
                levels = sorted({int(x) for x in (os.environ.get("BATTERY_WARN_LEVELS") or "20,10").split(",")
                                 if x.strip().isdigit()}, reverse=True)
                if status == "Discharging":
                    for lv in sorted(levels):              # lowest crossed level wins
                        if cap <= lv and lv not in warned:
                            warned.update(x for x in levels if x >= lv)
                            very = "very " if lv == min(levels) and len(levels) > 1 else ""
                            reminders.announce(
                                title=f"Battery {very}low: {cap}%", body="Please plug in the charger.",
                                spoken=f"Battery is {very}low, {cap} percent. Please plug in the charger.",
                                sound="/usr/share/sounds/freedesktop/stereo/dialog-warning.oga",
                                urgency="critical", icon="battery-caution-symbolic")
                            break
                else:
                    warned.clear()
        except Exception:
            pass
        time.sleep(60)


def start_battery_monitor():
    if not _bat_state["started"]:
        _bat_state["started"] = True
        threading.Thread(target=_battery_loop, daemon=True, name="battery").start()


# ================================================================ bluetooth
def _bt(*args, timeout=10):
    return _run(["bluetoothctl", *args], timeout=timeout)


def _bt_powered():
    return "Powered: yes" in (_bt("show")[1] or "")


def _bt_devices():
    ok, out = _bt("devices", "Paired")
    devs = re.findall(r"Device ([0-9A-F:]{17}) (.+)", out or "")
    if not devs:
        ok, out = _bt("paired-devices")
        devs = re.findall(r"Device ([0-9A-F:]{17}) (.+)", out or "")
    return devs


_AUDIO_WORDS = ("earbud", "earbuds", "buds", "headphone", "headphones", "headset", "earphone", "earphones",
                "airpods", "speaker", "speakers", "handsfree", "hands free", "audio")


def _pick_device(devs, q):
    q = re.sub(r"^(?:my|the)\s+", "", (q or "").lower()).strip()
    if len(devs) == 1:
        return devs[0]
    if q and not any(w in q for w in _AUDIO_WORDS):
        names = [n.lower() for _, n in devs]
        best = difflib.get_close_matches(q, names, n=1, cutoff=0.4)
        for mac, n in devs:
            if (best and n.lower() == best[0]) or q in n.lower():
                return mac, n
    for mac, n in devs:                                   # prefer audio devices
        if "Icon: audio" in (_bt("info", mac)[1] or ""):
            return mac, n
    return devs[0]


def _bt_on():
    _run(["rfkill", "unblock", "bluetooth"])
    _bt("power", "on")
    for _ in range(10):
        if _bt_powered():
            return True
        time.sleep(0.3)
    return False


def bluetooth(a):
    a = _args(a)
    act = str(a.get("action") or "status").lower().replace(" ", "_")
    q = str(a.get("device") or a.get("name") or "")
    if WIN:
        return W.bluetooth(act, q)
    if act in ("on", "enable", "turn_on", "start"):
        return "Bluetooth is on." if _bt_on() else "I couldn't turn Bluetooth on."
    if act in ("off", "disable", "turn_off"):
        _bt("power", "off")
        return "Bluetooth is off."
    if act in ("connect", "pair"):
        if not _bt_powered() and not _bt_on():
            return "I couldn't turn Bluetooth on."
        devs = _bt_devices()
        if not devs:
            return "No Bluetooth devices are paired yet. Pair it once in Settings, Bluetooth; then I can connect it."
        mac, name = _pick_device(devs, q)
        ok, out = _bt("connect", mac, timeout=25)
        if "Connection successful" in (out or "") or "Connected: yes" in (_bt("info", mac)[1] or ""):
            return f"Connected to {name}."
        return f"I couldn't connect to {name}. Is it switched on, out of its case, and close by?"
    if act == "disconnect":
        devs = _bt_devices()
        conn = [(m, n) for m, n in devs if "Connected: yes" in (_bt("info", m)[1] or "")]
        if not conn:
            return "Nothing is connected over Bluetooth."
        mac, name = _pick_device(conn, q) if q else conn[0]
        _bt("disconnect", mac, timeout=15)
        return f"Disconnected {name}."
    if not _bt_powered():
        return "Bluetooth is off."
    conn = [n for m, n in _bt_devices() if "Connected: yes" in (_bt("info", m)[1] or "")]
    return "Bluetooth is on" + (f" and connected to {', '.join(conn)}." if conn else ", nothing is connected.")


# ================================================================ folders / files
_FOLDERS = {"downloads": "DOWNLOAD", "download": "DOWNLOAD", "documents": "DOCUMENTS", "document": "DOCUMENTS",
            "docs": "DOCUMENTS", "desktop": "DESKTOP", "pictures": "PICTURES", "photos": "PICTURES",
            "images": "PICTURES", "music": "MUSIC", "songs": "MUSIC", "videos": "VIDEOS", "movies": "VIDEOS",
            "home": "HOME", "home folder": "HOME", "screenshots": "SCREENSHOTS", "screenshot": "SCREENSHOTS"}


def _xdg(key):
    if WIN:
        return W.known_folder(key)
    if key == "HOME":
        return Path.home()
    if key == "SCREENSHOTS":
        p = _xdg("PICTURES")
        return p / "Screenshots" if p else None
    ok, out = _run(["xdg-user-dir", key])
    p = Path(out.strip()) if ok and out.strip() else None
    return p if p and p.exists() else None


def _folder_path(name):
    n = re.sub(r"^(?:my|the)\s+", "", str(name or "").lower()).strip()
    n = re.sub(r"\s*(?:folder|directory)$", "", n).strip()
    key = _FOLDERS.get(n)
    return _xdg(key) if key else None


def _where(p):
    home = Path.home()
    try:
        rel = p.parent.relative_to(home)
        return "your home folder" if str(rel) == "." else str(rel).replace("/", ", ")
    except ValueError:
        return str(p.parent)


def open_folder(a):
    name = str(_args(a).get("name") or _args(a).get("folder") or "").strip()
    p = _folder_path(name)
    if not p:
        return f"I don't know a folder called '{name}'. Try Downloads, Documents, Desktop, Pictures, Music or Videos."
    _open_path(p)
    return f"Opening {p.name if p != Path.home() else 'your home folder'}."


_TYPES = {
    "pdf": (".pdf",), "word": (".doc", ".docx", ".odt"), "document": (".pdf", ".doc", ".docx", ".odt", ".txt", ".rtf"),
    "excel": (".xls", ".xlsx", ".ods", ".csv"), "spreadsheet": (".xls", ".xlsx", ".ods", ".csv"),
    "powerpoint": (".ppt", ".pptx", ".odp"), "presentation": (".ppt", ".pptx", ".odp", ".pdf"),
    "slides": (".ppt", ".pptx", ".odp"), "image": (".jpg", ".jpeg", ".png", ".webp", ".gif", ".heic"),
    "photo": (".jpg", ".jpeg", ".png", ".webp", ".heic"), "picture": (".jpg", ".jpeg", ".png", ".webp", ".gif"),
    "screenshot": (".png",), "video": (".mp4", ".mkv", ".webm", ".avi", ".mov"), "movie": (".mp4", ".mkv", ".avi"),
    "song": (".mp3", ".m4a", ".wav", ".ogg", ".flac"), "music": (".mp3", ".m4a", ".wav", ".ogg", ".flac"),
    "audio": (".mp3", ".m4a", ".wav", ".ogg", ".flac", ".opus"), "zip": (".zip", ".rar", ".7z", ".tar", ".gz"),
    "text": (".txt", ".md"), "note": (".txt", ".md"), "notes": (".txt", ".md", ".pdf", ".docx"),
}
_SYN = {"cv": ["cv", "resume"], "resume": ["resume", "cv"], "résumé": ["resume", "cv"], "pic": ["pic", "photo"],
        "assignment": ["assignment", "assign"], "invoice": ["invoice", "bill"]}
_STOP = {"my", "the", "a", "an", "file", "files", "that", "which", "i", "downloaded", "saved", "latest", "last",
         "newest", "recent", "most", "today", "yesterday", "this", "week", "from", "in", "folder", "of", "named",
         "called", "open", "show", "me", "find"}
_SKIP_DIRS = {"venv", ".venv", "node_modules", "__pycache__", "site-packages", "snap", "go", "anaconda3",
              "miniconda3", "dist", "build", "target", ".git"}


def _walk(roots, deadline, max_depth=6):
    for root in roots:
        if not root or not root.exists():
            continue
        stack = [(str(root), 0)]
        while stack:
            d, depth = stack.pop()
            try:
                entries = list(os.scandir(d))
            except OSError:
                continue
            for e in entries:
                if time.time() > deadline:
                    return
                if e.name.startswith("."):
                    continue
                try:
                    if e.is_dir(follow_symlinks=False):
                        if e.name not in _SKIP_DIRS and depth < max_depth:
                            stack.append((e.path, depth + 1))
                    elif e.is_file(follow_symlinks=False):
                        yield e
                except OSError:
                    continue


def _search_files(query, kind="", when="", folder="", strict=False, limit=5):
    """-> [(score, Path, mtime)] best first. strict = every query word must be in the name."""
    q = str(query or "").lower()
    words = [w for w in re.findall(r"[\w']+", q) if w not in _STOP]
    exts = None
    for w in list(words):
        if w in _TYPES or w.rstrip("s") in _TYPES:
            exts = _TYPES.get(w) or _TYPES.get(w.rstrip("s"))
            if not kind:
                words.remove(w)
    if kind:
        exts = _TYPES.get(kind.lower().rstrip("s")) or _TYPES.get(kind.lower()) or exts
    since = None
    now = datetime.now()
    w_ = (when or "") + " " + q
    if "today" in w_:
        since = now.replace(hour=0, minute=0, second=0, microsecond=0)
    elif "yesterday" in w_:
        since = (now - timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    elif "this week" in w_ or "week" in (when or ""):
        since = now - timedelta(days=7)
    if folder:
        roots = [_folder_path(folder)]
    elif "screenshot" in q:
        roots = [_xdg("SCREENSHOTS")]
    elif "download" in q:
        roots = [_xdg("DOWNLOAD")]
    else:
        roots = [_xdg(k) for k in ("DESKTOP", "DOCUMENTS", "DOWNLOAD", "PICTURES", "MUSIC", "VIDEOS")] + [Path.home()]
    seen, roots = set(), [r for r in roots if r]
    roots = [r for r in roots if not (str(r) in seen or seen.add(str(r)))]
    if not words and not exts and not since:
        return []
    groups = [_SYN.get(w, [w]) for w in words]
    out = []
    deadline = time.time() + 4.0
    for e in _walk(roots, deadline, max_depth=1 if roots == [Path.home()] else 6):
        name = e.name.lower()
        if exts and not name.endswith(exts):
            continue
        norm = re.sub(r"[_\-.()\[\]]+", " ", name)
        hits = sum(1 for g in groups if any(x in norm for x in g))
        if groups and (hits == 0 or (strict and hits < len(groups))):
            continue
        try:
            mt = e.stat().st_mtime
        except OSError:
            continue
        if since and datetime.fromtimestamp(mt) < since:
            continue
        exact = sum(1 for g in groups if any(re.search(rf"\b{re.escape(x)}\b", norm) for x in g))
        out.append((hits + exact, Path(e.path), mt))
    out.sort(key=lambda x: (-x[0], -x[2]))
    return out[:limit]


def find_file(a):
    a = _args(a)
    q = str(a.get("query") or a.get("name") or "")
    action = str(a.get("action") or "open").lower()
    hits = _search_files(q, kind=str(a.get("type") or ""), when=str(a.get("when") or ""),
                         folder=str(a.get("folder") or ""), limit=5)
    if not hits:
        return f"I couldn't find a file matching '{q.strip() or a.get('type', '')}'."
    if action in ("list", "find", "where"):
        names = [f"{p.name} in {_where(p)}" for _, p, _ in hits[:3]]
        return "I found: " + "; ".join(names) + ". Say 'open' and the name to open one."
    best = hits[0][1]
    _open_path(best)
    more = f" I also found {len(hits) - 1} other match{'es' if len(hits) > 2 else ''}." if len(hits) > 1 else ""
    return f"Opening {best.name} from {_where(best)}.{more}"


# ================================================================ screenshot / do not disturb
def screenshot(a=None):
    a = _args(a)
    win = "window" in str(a.get("what") or a.get("type") or "").lower()
    if WIN:
        f = W.screenshot(window_only=win)
        return f"Screenshot saved in Pictures, Screenshots: {f.name}."
    shots = _xdg("SCREENSHOTS") or Path.home() / "Pictures" / "Screenshots"
    before = set(os.listdir(shots)) if shots.exists() else set()
    if not keys(["alt+Print" if win else "shift+Print"], delay=0.3):
        return _NO_KEYS
    for _ in range(25):
        time.sleep(0.2)
        if shots.exists() and set(os.listdir(shots)) - before:
            return "Screenshot saved in Pictures, Screenshots. It's also copied, so you can paste it."
    return "I pressed the screenshot key. Check Pictures, Screenshots."


def do_not_disturb(a=None):
    act = str(_args(a).get("action") or "on").lower()
    if WIN:
        return W.do_not_disturb(act)
    key = ["org.gnome.desktop.notifications", "show-banners"]
    if act in ("on", "enable", "start", "true"):
        _run(["gsettings", "set", *key, "false"])
        return "Do not disturb is on. Notifications won't pop up, but I'll still speak reminders."
    if act in ("off", "disable", "stop", "false"):
        _run(["gsettings", "set", *key, "true"])
        return "Do not disturb is off."
    ok, out = _run(["gsettings", "get", *key])
    return "Do not disturb is " + ("off." if "true" in out else "on.")


# ================================================================ WhatsApp
CONTACTS = DATA / "contacts.json"
_NUMWORDS = {"zero": "0", "oh": "0", "one": "1", "two": "2", "three": "3", "four": "4", "five": "5", "six": "6",
             "seven": "7", "eight": "8", "nine": "9"}


def _contacts():
    try:
        return json.loads(CONTACTS.read_text())
    except Exception:
        return {}


def norm_number(s):
    """'0300 1234567' / '+92 300 1234567' / 'zero three zero zero ...' -> '923001234567'."""
    s = " ".join(_NUMWORDS.get(w.lower(), w) for w in str(s).replace("-", " ").split())
    plus = s.strip().startswith("+")
    d = re.sub(r"\D", "", s)
    if d.startswith("00"):
        d = d[2:]
    elif not plus and len(d) == 11 and d.startswith("03"):
        d = "92" + d[1:]                          # Pakistani mobile 03xx xxxxxxx
    elif not plus and len(d) == 10 and d.startswith("3"):
        d = "92" + d
    return d if 8 <= len(d) <= 15 else None


def _show_number(d):
    return f"+{d[:2]} {d[2:5]} {d[5:]}" if d.startswith("92") and len(d) == 12 else f"+{d}"


def save_contact(a):
    a = _args(a)
    name = re.sub(r"\s+", " ", str(a.get("name") or "")).strip(" .,'").title()
    num = norm_number(a.get("number") or a.get("phone") or "")
    if not name or not num:
        return "Tell me the name and the number, for example: save contact Ali 0300 1234567."
    c = _contacts()
    c[name] = num
    DATA.mkdir(exist_ok=True)
    CONTACTS.write_text(json.dumps(c, indent=1, ensure_ascii=False))
    return f"Saved {name}: {_show_number(num)}."


def remove_contact(a):
    name = str(_args(a).get("name") or "").strip().lower()
    c = _contacts()
    for k in list(c):
        if k.lower() == name:
            del c[k]
            CONTACTS.write_text(json.dumps(c, indent=1, ensure_ascii=False))
            return f"Removed {k} from your contacts."
    return f"I don't have a contact called {name}."


def list_contacts(a=None):
    c = _contacts()
    if not c:
        return "You haven't saved any contacts yet. Say: save contact Ali 0300 1234567."
    return f"You have {len(c)} contact{'s' if len(c) != 1 else ''}: " + ", ".join(sorted(c)) + "."


def _lookup(name):
    c = _contacts()
    n = re.sub(r"^(?:my|to)\s+", "", str(name or "").strip().lower())
    for k, v in c.items():
        if k.lower() == n:
            return k, v
    best = difflib.get_close_matches(n, [k.lower() for k in c], n=1, cutoff=0.75)
    if best:
        k = next(k for k in c if k.lower() == best[0])
        return k, c[k]
    return None, None


def whatsapp(a):
    a = _args(a)
    to = str(a.get("to") or a.get("name") or a.get("contact") or "").strip()
    msg = str(a.get("message") or a.get("text") or "").strip()
    if not to:
        return "Who should I send the WhatsApp message to?"
    name, num = _lookup(to)
    if not num and re.search(r"\d{5,}", to.replace(" ", "")):
        name, num = to, norm_number(to)
    if not num:
        return f"I don't have {to}'s number yet. Say: save contact {to.title()}, then the number."
    from urllib.parse import quote
    url = f"https://web.whatsapp.com/send?phone={num}" + (f"&text={quote(msg)}" if msg else "")
    open_url(url)
    if msg:
        return f"Opening WhatsApp with your message to {name}. Check it, then press Enter to send."
    return f"Opening your WhatsApp chat with {name}."


# ================================================================ selected text
def get_selection():
    """Highlighted text anywhere (falls back to the copied text)."""
    if WIN:
        return W.get_selection()
    try:
        p = subprocess.run([sys.executable, str(_HERE / "clip_helper.py"), "--get"], capture_output=True,
                           timeout=6)
        return p.stdout.decode("utf-8", "replace")
    except Exception:
        return ""


def selected_text(a):
    a = _args(a)
    act = str(a.get("action") or "read").lower()
    text = get_selection().strip()
    if not text:
        return ("I don't see any selected or copied text. Highlight some text (or copy it), "
                "then ask again.")
    if act in ("read", "speak", "read_aloud"):
        if len(text) > 3000:
            cut = text[:3000].rsplit(" ", 1)[0]
            return cut + " ... That's the first part; select less text to hear the rest."
        return text
    import groq_llm
    urdu = bool(re.search(r"[؀-ۿ]", text))
    lang = str(a.get("language") or a.get("to") or "").strip() or ("English" if urdu else "Urdu")
    budget = max(150, min(900, len(text) // 2 + 100))
    if act in ("translate", "translation"):
        out, used = groq_llm.ask(
            f"Translate the user's text into {lang}. If the target is Urdu, use Urdu script. "
            "Reply with ONLY the translation, no notes.", text[:4000], max_tokens=budget)
        if used in ("offline", "limit", "error"):
            return out
        if str(a.get("type") or a.get("replace") or "").lower() in ("1", "true", "yes"):
            threading.Thread(target=_type_now, args=(out,), daemon=True).start()
        else:
            copy_text({"text": out})
        return out
    if act in ("fix", "grammar", "correct", "fix_grammar", "proofread"):
        out, used = groq_llm.ask(
            "Correct the grammar, spelling and punctuation of the user's text. Keep the same language, "
            "meaning, tone and line breaks. Reply with ONLY the corrected text.", text[:4000], max_tokens=budget)
        if used in ("offline", "limit", "error"):
            return out
        if not _can_type():
            copy_text({"text": out})
            return "Here's the corrected text; I copied it, press Ctrl+V to paste: " + out
        threading.Thread(target=_type_now, args=(out,), daemon=True).start()
        return "Done, I typed the corrected text over your selection." + \
            (f" It says: {out}" if len(out) <= 160 else "")
    if act in ("summarize", "summarise", "summary", "explain", "simplify"):
        task = "Explain this simply" if act in ("explain", "simplify") else "Summarize this"
        out, used = groq_llm.ask(f"{task} in 2-4 short sentences, for speaking aloud. Reply in "
                                 f"{'Urdu' if urdu else 'English'}.", text[:6000], max_tokens=300)
        return out
    return "I can read, translate, fix the grammar of, summarize or explain the selected text."


# ================================================================ tool list
TOOLS = {
    "open_app": (open_app, 'Open an app, folder or file by name. Args: {"name": "firefox"}'),
    "open_website": (open_website, 'Open a website or web search in Firefox (visible). Args: {"url": "youtube.com"}'),
    "volume": (volume, 'Volume. Args: {"action": "get|up|down|set|mute|unmute", "level": 0-100}'),
    "brightness": (brightness, 'Screen brightness. Args: {"action": "get|up|down|set", "level": 0-100}'),
    "media": (media, 'Music/video playback. Args: {"action": "play_pause|next|previous|stop"}'),
    "lock_screen": (lambda a=None: lock_screen(a), "Lock the screen. Args: {}"),
    "type_text": (type_text, 'ALWAYS use to type/write/draft text for the user (Urdu: لکھو، ٹائپ کرو). '
                             'Args: {"text": "<the full text>"}'),
    "copy_text": (copy_text, 'Copy text to the clipboard. Args: {"text": "..."}'),
    "play_youtube": (play_youtube, 'PLAY a song/video on YouTube in Firefox. Args: {"query": "..."} in English/'
                                   'Roman letters; add "song" for songs.'),
    "browser_keys": (browser_keys, 'Shortcut in the focused window. Args: {"action": "new_tab|close_tab|back|forward|'
                                   'refresh|scroll_down|scroll_up|fullscreen|zoom_in|zoom_out|close_window|enter"}'),
    "press_keys": (press_keys, 'Press keys. Args: {"keys": "ctrl+shift+t"}'),
    "battery": (battery, "Battery level and time left. Args: {}"),
    "bluetooth": (bluetooth, 'Bluetooth. Args: {"action": "on|off|status|connect|disconnect", "device": "earbuds"}'),
    "open_folder": (open_folder, 'Open a folder. Args: {"name": "downloads|documents|desktop|pictures|music|videos"}'),
    "find_file": (find_file, 'Find/open a file. Args: {"query": "cv", "type": "pdf|image|video|song", '
                             '"when": "today", "action": "open|list"}'),
    "screenshot": (screenshot, 'Take a screenshot. Args: {"what": "screen|window"}'),
    "do_not_disturb": (do_not_disturb, 'Do Not Disturb. Args: {"action": "on|off"}'),
    "whatsapp": (whatsapp, 'Open WhatsApp Web with a message for a saved contact (user presses Enter). '
                           'Args: {"to": "Ali", "message": "..."}'),
    "save_contact": (save_contact, 'Save a contact. Args: {"name": "Ali", "number": "03001234567"}'),
    "remove_contact": (remove_contact, 'Delete a contact. Args: {"name": "Ali"}'),
    "list_contacts": (list_contacts, "List contacts. Args: {}"),
    "selected_text": (selected_text, 'Use the highlighted (or copied) text. Args: {"action": '
                                     '"read|translate|fix|summarize|explain", "language": "Urdu"}'),
}


def lock_screen(a=None):
    if WIN:
        return "Locking the screen." if W.lock_screen() else "I couldn't lock the screen."
    ok, _ = _run(["loginctl", "lock-session"])
    return "Locking the screen." if ok else "I couldn't lock the screen."


# Simple phrases handled instantly, without an LLM call: (regex, tool, args-builder)
_N = r"(\d{1,3})\s*(?:%|percent)?"
_BROWSER_PHRASES = [
    (r"(?:open )?(?:a )?new tab", "new_tab"), (r"close (?:this |the |current )?tab", "close_tab"),
    (r"(?:reopen|restore|undo close) (?:the )?(?:last |closed )*tab", "reopen_tab"),
    (r"(?:go to )?(?:the )?next tab|switch tab", "next_tab"), (r"(?:go to )?(?:the )?previous tab|last tab", "previous_tab"),
    (r"go back|back page|previous page", "back"), (r"go forward|forward page|next page", "forward"),
    (r"refresh(?: (?:the|this) page)?|reload(?: (?:the|this) page)?", "refresh"),
    (r"scroll down|page down|go down", "scroll_down"), (r"scroll up|page up|go up", "scroll_up"),
    (r"(?:go |scroll )?to the top|scroll to top|go to top", "top"),
    (r"(?:go |scroll )?to the bottom|scroll to bottom|go to bottom", "bottom"),
    (r"(?:make it |go |exit |leave )?full ?screen(?: mode)?|exit full ?screen", "fullscreen"),
    (r"zoom in", "zoom_in"), (r"zoom out", "zoom_out"), (r"(?:reset zoom|normal zoom|normal size|actual size)", "zoom_reset"),
    (r"close (?:this |the |current )?window", "close_window"), (r"(?:open )?(?:a )?new window", "new_window"),
    (r"(?:open )?(?:a )?(?:private|incognito) window", "private_window"),
    (r"switch (?:the )?windows?|previous window|other window", "switch_window"),
    (r"show (?:the )?desktop|minimi[sz]e (?:all|everything)|hide all windows", "show_desktop"),
    (r"press enter|hit enter|send it now", "enter"), (r"press escape|escape", "escape"),
    (r"undo(?: that)?", "undo"), (r"redo(?: that)?", "redo"), (r"save (?:it|this|the file)", "save"),
    (r"select all", "select_all"), (r"(?:open )?(?:the )?(?:browser )?history", "history"),
    (r"bookmark (?:this|it|this page)", "bookmark"),
]
DIRECT = [
    (rf"^(?:set )?volume (?:to )?{_N}$", "volume", lambda m: {"action": "set", "level": m.group(1)}),
    (r"^(?:turn (?:the )?)?volume up$|^(?:louder|increase (?:the )?volume)$", "volume", lambda m: {"action": "up"}),
    (r"^(?:turn (?:the )?)?volume down$|^(?:quieter|decrease (?:the )?volume|lower (?:the )?volume)$", "volume", lambda m: {"action": "down"}),
    (r"^(?:mute|mute (?:the )?(?:sound|volume|audio))$", "volume", lambda m: {"action": "mute"}),
    (r"^unmute(?: (?:the )?(?:sound|volume|audio))?$", "volume", lambda m: {"action": "unmute"}),
    (rf"^(?:set )?brightness (?:to )?{_N}$", "brightness", lambda m: {"action": "set", "level": m.group(1)}),
    (r"^(?:brightness up|brighter|increase (?:the )?brightness)$", "brightness", lambda m: {"action": "up"}),
    (r"^(?:brightness down|dimmer|decrease (?:the )?brightness|lower (?:the )?brightness)$", "brightness", lambda m: {"action": "down"}),
    (r"^(?:play|pause|resume)(?: (?:the )?(?:music|song|video))?$", "media", lambda m: {"action": "play_pause"}),
    (r"^(?:next|skip)(?: (?:song|track))?$", "media", lambda m: {"action": "next"}),
    (r"^previous(?: (?:song|track))?$", "media", lambda m: {"action": "previous"}),
    (r"^lock(?: (?:the |my )?(?:screen|computer|pc|laptop))?$", "lock_screen", lambda m: {}),
    # battery / bluetooth
    (r"^(?:how much |what(?:'s| is) (?:the |my )?)?(?:battery|charge|battery level|battery percentage)(?: left| level| status)?"
     r"(?: is (?:left|there))?$|^(?:is (?:the |my )?(?:laptop|battery) charging|how long will (?:the |my )?battery last)$",
     "battery", lambda m: {}),
    (r"^(?:turn |switch )?(?:on|enable) (?:the )?bluetooth$|^bluetooth on$|^(?:turn|switch) (?:the )?bluetooth on$",
     "bluetooth", lambda m: {"action": "on"}),
    (r"^(?:turn |switch )?(?:off|disable) (?:the )?bluetooth$|^bluetooth off$|^(?:turn|switch) (?:the )?bluetooth off$",
     "bluetooth", lambda m: {"action": "off"}),
    (r"^connect (?:to )?(?:my |the )?(.+?)(?: (?:via|over|on|with) bluetooth)?$", "bluetooth",
     lambda m: {"action": "connect", "device": m.group(1)}),
    (r"^disconnect (?:my |the )?(.+?)(?: bluetooth)?$", "bluetooth", lambda m: {"action": "disconnect", "device": m.group(1)}),
    (r"^(?:is )?bluetooth(?: status| on)?$|^(?:what(?:'s| is) )?connected (?:to )?bluetooth$", "bluetooth",
     lambda m: {"action": "status"}),
    # screenshot / do not disturb
    (r"^(?:take|grab|capture) (?:a )?screen ?shot(?: of (?:the |my )?(screen|window|this window))?$|^screen ?shot$",
     "screenshot", lambda m: {"what": "window" if m.group(1) and "window" in m.group(1) else "screen"}),
    (r"^(?:turn |switch )?(?:on |enable )?(?:do not disturb|dnd|focus mode)(?: on| mode)?$|^(?:don'?t disturb me|silence notifications)$",
     "do_not_disturb", lambda m: {"action": "on"}),
    (r"^(?:turn |switch )?(?:off |disable )(?:do not disturb|dnd|focus mode)$|^(?:do not disturb|dnd|focus mode) off$",
     "do_not_disturb", lambda m: {"action": "off"}),
    # browser / keyboard
    *[(rf"^(?:{p})$", "browser_keys", (lambda act: (lambda m: {"action": act}))(act)) for p, act in _BROWSER_PHRASES],
    (r"^(?:press|hit|push) (?:the )?(.+?)(?: key| button| keys)?$", "press_keys", lambda m: {"keys": m.group(1)}),
    # folders / files
    (r"^(?:open|show)(?: me)? (?:my |the )?(downloads?|documents|docs|desktop|pictures|photos|music|videos|screenshots|home)"
     r"(?: folder)?$", "open_folder", lambda m: {"name": m.group(1)}),
    (r"^(?:open|show)(?: me)? (?:the |my )?(?:latest |last |newest |recent )?(.+?) (?:that |which )?i (?:just )?"
     r"(?:downloaded|saved)(?: (today|yesterday|this week))?$", "find_file",
     lambda m: {"query": m.group(1) + " downloaded", "when": m.group(2) or ""}),
    (r"^(?:find|where(?:'s| is)|where did i (?:save|put)) my (.+?)(?: file)?$|^(?:find|search for|look for) "
     r"(?:the |a )?(.+?) files?$", "find_file", lambda m: {"query": m.group(1) or m.group(2), "action": "list"}),
    # contacts
    (r"^(?:list|show|read)(?: me)? (?:my )?contacts$", "list_contacts", lambda m: {}),
    (r"^(?:delete|remove) (?:the )?contact (.+)$", "remove_contact", lambda m: {"name": m.group(1)}),
    # selected text
    (r"^(?:read|speak|say)(?: out)?(?: this| that| it)(?: out)?(?: aloud| out loud| for me)?$|^read (?:the )?(?:selected|"
     r"highlighted|copied|selection)(?: text)?(?: aloud| out loud)?$|^read (?:this|that|it) (?:aloud|out loud)$",
     "selected_text", lambda m: {"action": "read"}),
    (r"^translate (?:this|that|it|the selected text|the selection|what i (?:selected|copied))(?: (?:to|into) "
     r"(\w+))?( and (?:type|replace) it)?$", "selected_text",
     lambda m: {"action": "translate", "language": (m.group(1) or "").capitalize(), "type": bool(m.group(2))}),
    (r"^(?:fix|correct|check) (?:the )?(?:grammar|spelling|mistakes)(?: (?:of|in) (?:this|that|it|the selected text))?$|"
     r"^(?:fix|correct|proofread) (?:this|that|it)$", "selected_text", lambda m: {"action": "fix"}),
    (r"^(?:summari[sz]e|explain) (?:this|that|it|the selected text|what i (?:selected|copied))(?: simply)?$",
     "selected_text", lambda m: {"action": "summarize" if "summar" in m.group(0) else "explain"}),
    # typing, youtube, websites, apps (keep last: "open X" is very broad)
    (r"^(?:type|copy) (?!an? |me |the )(.+)$", "copy_text", lambda m: {"text": m.group(1)}),
    (r"^(?:play|put on|watch) (.+?) (?:on|from) youtube$", "play_youtube", lambda m: {"query": m.group(1)}),
    (r"^(?:youtube|search youtube for|play on youtube) (.+)$", "play_youtube", lambda m: {"query": m.group(1)}),
    (r"^(?:open|go to|visit) (?:website )?([\w-]+\.[\w.\-/]+)$", "open_website", lambda m: {"url": m.group(1)}),
    (r"^(?:open|launch|start|run) (?:the |my )?(.+?)(?: app| application)?$", "open_app", lambda m: {"name": m.group(1)}),
]


_WAKE_NAMES = ["jarvis"] + [n.strip().lower() for n in os.environ.get(
    "WAKE_NAMES", os.environ.get("ASSISTANT_NAME", "Fatima")).split(",") if n.strip()]
_NAME_RX = re.compile(r"^\s*(?:(?:hey|hi|hello|ok(?:ay)?),?\s+)?(?:" + "|".join(map(re.escape, _WAKE_NAMES))
                      + r")\b[\s,.!]*", re.I)


def _strip_name(text):
    return _NAME_RX.sub("", text)


def _match_whatsapp(raw):
    t = raw.strip().rstrip(".!")
    w = r"(?:whats ?app|what'?s ?app|watsapp|whatsup|what's up)"
    m = re.fullmatch(rf"(?:send (?:a )?)?{w}(?: message)?,?\s+(?:to\s+)?([\w .'-]+?)\s*(?:[:,]|\s+saying|\s+that|"
                     rf"\s+and say|\s+message)\s+(.+)", t, flags=re.I)
    if not m:
        m = re.fullmatch(rf"(?:send (?:a )?)?(?:message|msg|text) (?:to )?([\w .'-]+?) on {w}(?:[:,]|\s+saying|"
                         rf"\s+that)?\s+(.+)", t, flags=re.I)
    if m:
        return "whatsapp", {"to": m.group(1).strip(), "message": m.group(2).strip()}
    m = re.fullmatch(rf"(?:send (?:a )?)?{w}(?: message)?,?\s+(?:to\s+)?(\w+(?: \w+)?)\s+(.+)", t, flags=re.I)
    if m:                                       # "WhatsApp Ali I'm coming" (no comma): only for saved names
        for name, rest in ((m.group(1), m.group(2)), (m.group(1).split()[0],
                                                       " ".join(m.group(1).split()[1:] + [m.group(2)]))):
            if _lookup(name)[1]:
                return "whatsapp", {"to": name, "message": rest}
    m = re.fullmatch(rf"(?:open )?{w} (?:chat )?(?:with|to|for) ([\w .'-]+)", t, flags=re.I)
    if m:
        return "whatsapp", {"to": m.group(1)}
    m = re.fullmatch(r"save (?:a |the )?(?:new )?(?:contact|number)(?: for| of)? ([a-z][\w .'-]*?)(?:'s number)?"
                     r"(?: as| is|,|:)?\s*(\+?[\d][\d\s()-]{6,})", t, flags=re.I)
    if not m:
        m = re.fullmatch(r"save ([a-z][\w .'-]*?)'?s? (?:number|contact)(?: as| is|,|:)?\s*(\+?[\d][\d\s()-]{6,})",
                         t, flags=re.I)
    if m:
        return "save_contact", {"name": m.group(1), "number": m.group(2)}
    return None


def match_direct(text):
    # "type/copy <literal text>": keep the user's original capitalisation
    raw = _strip_name(text.strip()).rstrip(" ")
    m = re.match(r"^(type|copy)\s+(?!(?:an?|me|the)\s)(.+?)[.!]?$", raw, flags=re.I)
    if m and not re.match(r"^(?:type|copy)\s+(?:what i say|this|that|it)\b", raw, flags=re.I):
        return ("copy_text" if m.group(1).lower() == "copy" else "type_text"), {"text": m.group(2)}
    hit = _match_whatsapp(raw)
    if hit:
        return hit
    t = _strip_name(text.strip()).lower()
    t = re.sub(r"\s*(?:please|for me|now)\s*$", "", t.rstrip(".!? "))
    t = re.sub(r"^(?:please|can you|could you)\s+", "", t)
    for rx, tool, build in DIRECT:
        m = re.match(rx, t)
        if m:
            if tool == "bluetooth" and build(m).get("action") in ("connect", "disconnect"):
                dev = build(m).get("device", "")
                if not (any(w in dev for w in _AUDIO_WORDS) or "bluetooth" in t or
                        any(dev in n.lower() for _, n in _bt_devices_cached())):
                    continue                    # "connect to wifi" etc. is not bluetooth
            return tool, build(m)
    return None


_BT_CACHE = {"t": 0.0, "devs": []}


def _bt_devices_cached():
    if time.time() - _BT_CACHE["t"] > 300:
        _BT_CACHE.update(t=time.time(), devs=_bt_devices() if shutil.which("bluetoothctl") else [])
    return _BT_CACHE["devs"]
