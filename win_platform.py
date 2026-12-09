"""
win_platform.py — Windows versions of everything that is OS-specific (Windows 10 / 11).

pc_control.py, system_control.py, reminders.py and the engine call these when
paths.IS_WINDOWS is true; on Linux they keep using GNOME / portals.

Libraries: pynput (keys, typing incl. Urdu, mouse, global hotkeys), pycaw (volume),
screen-brightness-control, winotify (notifications), pystray (tray icon, in the window),
ctypes for clipboard / windows / lock / screen size, netsh (Wi-Fi), winreg (autostart).

Things Windows doesn't allow an app to do without admin rights or private APIs open the
matching Settings page instead (Bluetooth on/off, Wi-Fi on/off, Focus assist), and say so.
"""
import ctypes
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import paths

IS = sys.platform.startswith("win")
SOUNDS = paths.CODE / "assets" / "sounds"
NO_WINDOW = 0x08000000                     # CREATE_NO_WINDOW for console tools


def _run(cmd, timeout=15):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, creationflags=NO_WINDOW,
                           encoding="utf-8", errors="replace")
        return p.returncode == 0, (p.stdout or p.stderr).strip()
    except Exception as e:
        return False, str(e)


def open_uri(uri):
    os.startfile(uri)                      # noqa: S606 (Windows shell open: files, folders, URLs, ms-settings:)


# ---------------------------------------------------------------- sounds / notifications
def play_sound(name):
    """name: ding | chime | alarm | warning (bundled WAV files)."""
    import winsound
    f = SOUNDS / f"{name}.wav"
    if f.exists():
        winsound.PlaySound(str(f), winsound.SND_FILENAME)


def notify(title, body, urgent=False):
    try:
        from winotify import Notification, audio
        n = Notification(app_id="Uziym", title=title, msg=body or title,
                         icon=str(paths.CODE / "assets" / "uziym.png"))
        n.set_audio(audio.Silent, loop=False)
        n.show()
    except Exception:
        pass


# ---------------------------------------------------------------- clipboard (CF_UNICODETEXT)
def _clip_api():
    u, k = ctypes.windll.user32, ctypes.windll.kernel32
    u.GetClipboardData.restype = ctypes.c_void_p
    k.GlobalLock.restype = ctypes.c_void_p
    k.GlobalLock.argtypes = [ctypes.c_void_p]
    k.GlobalUnlock.argtypes = [ctypes.c_void_p]
    k.GlobalAlloc.restype = ctypes.c_void_p
    u.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
    return u, k


def get_clipboard():
    u, k = _clip_api()
    for _ in range(10):
        if u.OpenClipboard(None):
            break
        time.sleep(0.05)
    else:
        return ""
    try:
        h = u.GetClipboardData(13)          # CF_UNICODETEXT
        if not h:
            return ""
        p = k.GlobalLock(h)
        try:
            return ctypes.wstring_at(p)
        finally:
            k.GlobalUnlock(h)
    finally:
        u.CloseClipboard()


def set_clipboard(text):
    u, k = _clip_api()
    data = ctypes.create_unicode_buffer(text)
    size = ctypes.sizeof(data)
    for _ in range(10):
        if u.OpenClipboard(None):
            break
        time.sleep(0.05)
    else:
        return False
    try:
        u.EmptyClipboard()
        h = k.GlobalAlloc(0x0042, size)     # GMEM_MOVEABLE | GMEM_ZEROINIT
        p = k.GlobalLock(h)
        ctypes.memmove(p, data, size)
        k.GlobalUnlock(h)
        u.SetClipboardData(13, h)
        return True
    finally:
        u.CloseClipboard()


# ---------------------------------------------------------------- keyboard / typing
def _key(name):
    from pynput.keyboard import Key, KeyCode
    n = name.strip()
    low = n.lower()
    named = {"ctrl": Key.ctrl, "control": Key.ctrl, "shift": Key.shift, "alt": Key.alt, "super": Key.cmd,
             "win": Key.cmd, "windows": Key.cmd, "return": Key.enter, "enter": Key.enter, "escape": Key.esc,
             "esc": Key.esc, "tab": Key.tab, "backspace": Key.backspace, "delete": Key.delete, "home": Key.home,
             "end": Key.end, "left": Key.left, "right": Key.right, "up": Key.up, "down": Key.down,
             "page_up": Key.page_up, "page_down": Key.page_down, "print": Key.print_screen, "space": Key.space,
             "equal": KeyCode.from_char("="), "minus": KeyCode.from_char("-"), "plus": KeyCode.from_char("+"),
             "insert": Key.insert, "menu": Key.menu}
    if low in named:
        return named[low]
    if re.fullmatch(r"f([1-9]|1[0-9]|2[0-4])", low):
        return getattr(Key, low)
    if len(n) == 1:
        return KeyCode.from_char(n.lower())
    return None


def keys(combos):
    """'ctrl+t', 'alt+F4', 'BackSpace*5' ... -> True if all keys were known."""
    from pynput.keyboard import Controller
    kb = Controller()
    ok = True
    for combo in combos:
        times = 1
        if "*" in combo:
            combo, n = combo.rsplit("*", 1)
            times = int(n) if n.isdigit() else 1
        parts = [_key(p) for p in combo.split("+") if p]
        if not parts or any(p is None for p in parts):
            ok = False
            continue
        for _ in range(max(1, min(500, times))):
            for p in parts[:-1]:
                kb.press(p)
                time.sleep(0.02)
            kb.press(parts[-1])
            kb.release(parts[-1])
            for p in reversed(parts[:-1]):
                kb.release(p)
            time.sleep(0.015)
    return ok


def type_text(text):
    """Windows can type any Unicode text (Urdu too) directly."""
    from pynput.keyboard import Controller
    Controller().type(text)
    return True


def get_selection():
    """Windows has no 'selected text' buffer: copy (Ctrl+C) and read the clipboard, then restore it."""
    old = get_clipboard()
    set_clipboard("")
    keys(["ctrl+c"])
    time.sleep(0.25)
    sel = get_clipboard()
    if not sel:
        set_clipboard(old)
        return old
    return sel


# ---------------------------------------------------------------- apps / files
def _start_menu_dirs():
    return [Path(os.environ.get("APPDATA", "")) / "Microsoft/Windows/Start Menu/Programs",
            Path(os.environ.get("PROGRAMDATA", "C:/ProgramData")) / "Microsoft/Windows/Start Menu/Programs"]


BUILTIN_APPS = {"calculator": "calc.exe", "calc": "calc.exe", "notepad": "notepad.exe", "text editor": "notepad.exe",
                "paint": "mspaint.exe", "file explorer": "explorer.exe", "files": "explorer.exe",
                "explorer": "explorer.exe", "terminal": "wt.exe", "command prompt": "cmd.exe", "cmd": "cmd.exe",
                "powershell": "powershell.exe", "settings": "ms-settings:", "control panel": "control.exe",
                "task manager": "taskmgr.exe", "camera": "microsoft.windows.camera:", "store": "ms-windows-store:",
                "edge": "microsoft-edge:", "browser": "https://www.google.com"}


def list_apps():
    """[(display name, path)] from the Start menu."""
    out, seen = [], set()
    for d in _start_menu_dirs():
        if d.is_dir():
            for f in d.rglob("*.lnk"):
                n = f.stem
                if n.lower() not in seen and "uninstall" not in n.lower():
                    seen.add(n.lower())
                    out.append((n, f))
    return out


def launch_app(query):
    """-> display name or None."""
    q = query.lower().strip()
    if q in BUILTIN_APPS:
        target = BUILTIN_APPS[q]
        if target.endswith(".exe"):
            subprocess.Popen([target], creationflags=0x00000008)          # DETACHED_PROCESS
        else:
            open_uri(target)
        return query.title()
    best, score = None, 0
    for name, f in list_apps():
        n = name.lower()
        s = 100 if n == q else 80 if n.startswith(q) else 60 if q in n else 0
        if s > score:
            best, score = (name, f), s
    if best:
        open_uri(str(best[1]))
        return best[0]
    return None


def known_folder(key):
    home = Path.home()
    m = {"DOWNLOAD": "Downloads", "DOCUMENTS": "Documents", "DESKTOP": "Desktop", "PICTURES": "Pictures",
         "MUSIC": "Music", "VIDEOS": "Videos"}
    if key == "HOME":
        return home
    if key == "SCREENSHOTS":
        return home / "Pictures" / "Screenshots"
    p = home / m.get(key, key)
    if not p.exists():                                   # OneDrive-redirected folders
        alt = home / "OneDrive" / m.get(key, key)
        p = alt if alt.exists() else p
    return p if p.exists() else None


# ---------------------------------------------------------------- volume / brightness / media / lock
def _endpoint():
    from pycaw.pycaw import AudioUtilities
    dev = AudioUtilities.GetSpeakers()
    if hasattr(dev, "EndpointVolume"):                   # pycaw >= 20240316
        return dev.EndpointVolume
    from ctypes import POINTER, cast
    from comtypes import CLSCTX_ALL
    from pycaw.pycaw import IAudioEndpointVolume
    iface = dev.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
    return cast(iface, POINTER(IAudioEndpointVolume))


def volume(action, level=None):
    ep = _endpoint()
    cur = round(ep.GetMasterVolumeLevelScalar() * 100)
    if action in ("mute", "off"):
        ep.SetMute(1, None)
        return "Muted."
    if action in ("unmute", "on"):
        ep.SetMute(0, None)
        return "Unmuted."
    new = cur
    if action == "up":
        new = min(100, cur + (level or 10))
    elif action == "down":
        new = max(0, cur - (level or 10))
    elif level is not None:
        new = level
    if new != cur:
        ep.SetMute(0, None)
        ep.SetMasterVolumeLevelScalar(new / 100.0, None)
    return f"Volume is {new}%."


def brightness(action, level=None):
    import screen_brightness_control as sbc
    try:
        cur = int(sbc.get_brightness(display=0)[0])
    except Exception:
        return "I can't control the screen brightness on this display."
    new = cur + (level or 10) if action == "up" else cur - (level or 10) if action == "down" else \
        level if level is not None else cur
    new = max(5, min(100, new))
    sbc.set_brightness(new, display=0)
    return f"Brightness is {new}%."


def media(action):
    from pynput.keyboard import Controller, Key
    k = {"play_pause": Key.media_play_pause, "play": Key.media_play_pause, "pause": Key.media_play_pause,
         "next": Key.media_next, "previous": Key.media_previous, "stop": Key.media_play_pause}.get(action,
                                                                                                    Key.media_play_pause)
    kb = Controller()
    kb.press(k)
    kb.release(k)
    return {"next": "Next track.", "previous": "Previous track."}.get(action, "Toggled play/pause.")


def lock_screen():
    return bool(ctypes.windll.user32.LockWorkStation())


# ---------------------------------------------------------------- screen / screenshots
def screen_size():
    u = ctypes.windll.user32
    return u.GetSystemMetrics(0), u.GetSystemMetrics(1)


def screenshot(window_only=False):
    from datetime import datetime

    from PIL import ImageGrab
    folder = known_folder("SCREENSHOTS") or (Path.home() / "Pictures" / "Screenshots")
    folder.mkdir(parents=True, exist_ok=True)
    bbox = None
    if window_only:
        import ctypes.wintypes as wt
        r = wt.RECT()
        ctypes.windll.user32.GetWindowRect(ctypes.windll.user32.GetForegroundWindow(), ctypes.byref(r))
        bbox = (r.left, r.top, r.right, r.bottom)
    img = ImageGrab.grab(bbox=bbox, all_screens=not window_only)
    f = folder / f"Screenshot {datetime.now():%Y-%m-%d %H-%M-%S}.png"
    img.save(f)
    return f


# ---------------------------------------------------------------- windows
SW_MINIMIZE, SW_MAXIMIZE, SW_RESTORE = 6, 3, 9


def window(action):
    u = ctypes.windll.user32
    hwnd = u.GetForegroundWindow()
    if action == "minimize":
        u.ShowWindow(hwnd, SW_MINIMIZE)
    elif action == "maximize":
        u.ShowWindow(hwnd, SW_RESTORE if u.IsZoomed(hwnd) else SW_MAXIMIZE)
    elif action == "restore":
        u.ShowWindow(hwnd, SW_RESTORE)
    elif action == "close":
        u.PostMessageW(hwnd, 0x0010, 0, 0)               # WM_CLOSE
    else:
        combos = {"switch": ["alt+Tab"], "switch_app": ["alt+Tab"], "next_workspace": ["ctrl+super+Right"],
                  "previous_workspace": ["ctrl+super+Left"], "overview": ["super+Tab"], "show_apps": ["super"],
                  "show_desktop": ["super+d"], "move_to_next_workspace": [], "move_to_previous_workspace": []}
        if not combos.get(action):
            return False
        return keys(combos[action])
    return True


def open_windows():
    """Titles of the visible top-level windows (Windows allows this; Wayland doesn't)."""
    u = ctypes.windll.user32
    titles = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def cb(hwnd, _):
        if u.IsWindowVisible(hwnd):
            n = u.GetWindowTextLengthW(hwnd)
            if n:
                buf = ctypes.create_unicode_buffer(n + 1)
                u.GetWindowTextW(hwnd, buf, n + 1)
                if buf.value not in ("Program Manager",):
                    titles.append(buf.value)
        return True
    u.EnumWindows(cb, 0)
    return titles


# ---------------------------------------------------------------- mouse
def mouse(action, x=None, y=None, direction=None, amount=None):
    from pynput.mouse import Button, Controller
    m = Controller()
    w, h = screen_size()

    def pos(v, size):
        v = float(v)
        return int(v * size) if 0 <= v <= 1 else int(v)
    if x is not None and y is not None:
        m.position = (pos(x, w), pos(y, h))
        time.sleep(0.05)
    if action in ("click", "double_click", "right_click", "middle_click"):
        b = Button.right if action == "right_click" else Button.middle if action == "middle_click" else Button.left
        m.click(b, 2 if action == "double_click" else 1)
    elif action == "scroll":
        n = int(amount or 3)
        d = direction or "down"
        m.scroll(-n if d == "left" else n if d == "right" else 0, n if d == "up" else -n if d == "down" else 0)
    elif action == "move" and (x is None or y is None):
        dx, dy = {"left": (-1, 0), "right": (1, 0), "up": (0, -1), "down": (0, 1)}.get(direction or "right", (1, 0))
        n = float(amount or 200)
        m.move(int(dx * n), int(dy * n))
    elif action == "center":
        m.position = (w // 2, h // 2)
    return True


# ---------------------------------------------------------------- Wi-Fi / Bluetooth / DND / power
def wifi(action, name=""):
    if action in ("on", "enable", "off", "disable"):
        open_uri("ms-settings:network-wifi")
        return "Windows only lets you switch Wi-Fi on or off yourself; I opened the Wi-Fi settings."
    if action in ("list", "scan", "networks"):
        ok, out = _run(["netsh", "wlan", "show", "networks"])
        nets = re.findall(r"SSID \d+ : (.+)", out)
        return ("Wi-Fi networks: " + ", ".join(n.strip() for n in nets[:6] if n.strip()) + ".") if nets \
            else "No networks found."
    if action == "connect":
        ok, out = _run(["netsh", "wlan", "connect", f"name={name}"], 30)
        return f"Connected to {name}." if ok else f"I couldn't connect to {name}; only saved networks work."
    ok, out = _run(["netsh", "wlan", "show", "interfaces"])
    if "disconnected" in out.lower() or "State" not in out:
        return "Wi-Fi is not connected." if ok else "I couldn't read the Wi-Fi status."
    m = re.search(r"^\s*SSID\s*:\s*(.+)$", out, re.M)
    return f"Wi-Fi is on and connected to {m.group(1).strip()}." if m else "Wi-Fi is on."


def bluetooth(action, device=""):
    open_uri("ms-settings:bluetooth")
    return "On Windows I opened the Bluetooth settings for you; connect or switch it there."


def do_not_disturb(action):
    open_uri("ms-settings:quiethours")
    return "I opened the Focus / Do Not Disturb settings; switch it there."


def power(action):
    cmd = {"shutdown": ["shutdown", "/s", "/t", "5"], "restart": ["shutdown", "/r", "/t", "5"],
           "logout": ["shutdown", "/l"], "suspend": ["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"]}
    c = cmd.get(action)
    if c:
        subprocess.Popen(c, creationflags=NO_WINDOW)
    return bool(c)


PROTECTED = {"system", "idle", "system idle process", "smss", "csrss", "wininit", "winlogon", "services", "lsass",
             "svchost", "dwm", "explorer", "fontdrvhost", "sihost", "ctfmon", "runtimebroker", "searchhost",
             "startmenuexperiencehost", "textinputhost", "shellexperiencehost", "securityhealthservice",
             "msmpeng", "spoolsv", "audiodg", "uziym", "registry", "memory compression", "conhost"}


# ---------------------------------------------------------------- autostart (HKCU Run key)
def set_autostart(enabled):
    import winreg
    key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run", 0,
                         winreg.KEY_SET_VALUE)
    try:
        if enabled:
            exe = sys.executable if paths.FROZEN else f'"{sys.executable}" "{paths.CODE / "jarvis_gui.py"}"'
            winreg.SetValueEx(key, "Uziym", 0, winreg.REG_SZ, f'"{exe}" --minimized' if paths.FROZEN else
                              f"{exe} --minimized")
        else:
            try:
                winreg.DeleteValue(key, "Uziym")
            except FileNotFoundError:
                pass
    finally:
        winreg.CloseKey(key)


# ---------------------------------------------------------------- global hotkeys (no admin needed)
def start_hotkeys(on_talk, on_dictate):
    """Ctrl+Alt+J = talk / stop,  Ctrl+Alt+Shift+J = dictation on/off."""
    from pynput import keyboard
    hk = keyboard.GlobalHotKeys({"<ctrl>+<alt>+j": on_talk, "<ctrl>+<alt>+<shift>+j": on_dictate})
    hk.daemon = True
    hk.start()
    return hk
