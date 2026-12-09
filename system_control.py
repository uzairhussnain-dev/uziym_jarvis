"""
system_control.py — more control over the laptop (phase 3).

  window          minimise / maximise / close / switch windows, workspaces, overview, app grid
  close_app       close a running program by name (graceful; asks first)
  kill_process    force-stop a program (level 3: you type "yes")
  system_stats    CPU, RAM, disk, temperature, uptime
  top_processes   what is using the CPU / memory
  wifi            on / off / status / list / connect (to a saved network)
  screen_record   start / stop a screen recording (GNOME's recorder, ~/Videos/Screencasts)
  power           suspend / restart / shutdown / log out (level 2-3)
  clipboard_*     clipboard history (kept in memory only, never written to disk)
  mouse           move / click / double-click / right-click / scroll (portal permission, once)

Permission levels are enforced by agent/tools.level_for() for both the agent and instant
commands; the functions here assume they were allowed.
"""
import json
import os
import re
import signal
import subprocess
import threading
import time
from collections import deque
from datetime import datetime
from pathlib import Path

import psutil

import pc_control

import paths

WIN = paths.IS_WINDOWS
if WIN:
    import win_platform as W  # noqa: E402

HERE = paths.CODE


def _args(a):
    if isinstance(a, str):
        try:
            return json.loads(a or "{}")
        except Exception:
            return {"action": a, "name": a}
    return a or {}


def _run(cmd, timeout=10):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.returncode == 0, (p.stdout or p.stderr).strip()
    except Exception as e:
        return False, str(e)


# ================================================================ windows / workspaces (GNOME shortcuts)
WINDOW_KEYS = {   # action: (keys, reply)  - GNOME 46 default shortcuts on this laptop
    "minimize": (["super+h"], "Minimised."), "maximize": (["alt+F10"], "Maximise toggled."),
    "restore": (["alt+F10"], "Restored."), "close": (["alt+F4"], "Closed the window."),
    "switch": (["alt+Tab"], "Switched window."), "switch_app": (["super+Tab"], "Switched app."),
    "next_workspace": (["super+Page_Down"], "Next workspace."),
    "previous_workspace": (["super+Page_Up"], "Previous workspace."),
    "move_to_next_workspace": (["super+shift+Page_Down"], "Moved the window to the next workspace."),
    "move_to_previous_workspace": (["super+shift+Page_Up"], "Moved the window to the previous workspace."),
    "overview": (["super"], "Showing all windows."), "show_apps": (["super+a"], "Showing all apps."),
    "show_desktop": (["super+d"], "Showing the desktop."),
}


def window(a):
    act = str(_args(a).get("action") or "").lower().replace(" ", "_").replace("-", "_")
    act = {"minimise": "minimize", "maximise": "maximize", "unmaximize": "restore"}.get(act, act)
    if act not in WINDOW_KEYS:
        return "Window actions: minimize, maximize, restore, close, switch, next or previous workspace."
    keys, reply = WINDOW_KEYS[act]
    if WIN:
        return reply if W.window(act) else "That window action isn't available on Windows."
    return reply if pc_control.keys(keys) else pc_control._NO_KEYS


# ================================================================ programs / processes
PROTECTED = {"systemd", "gnome-shell", "xwayland", "pipewire", "wireplumber", "dbus-daemon", "dbus-broker",
             "gnome-session-binary", "gdm", "gdm-wayland-session", "pulseaudio", "init", "login", "sshd",
             "networkmanager", "polkitd", "code-oss"}
# whole families of desktop / system helpers that must never be stopped by voice
PROTECTED_PREFIXES = ("gnome-", "gsd-", "xdg-", "at-spi", "ibus", "evolution-", "gvfs", "tracker", "dbus",
                      "pipewire", "wireplumber", "systemd", "xwayland", "mutter", "polkit", "snapd", "goa-",
                      "dconf", "gdm", "nautilus-", "colord", "geoclue", "packagekit", "fwupd", "ubuntu-")
SAFE_GNOME_APPS = {"gnome-terminal-server", "gnome-text-editor", "gnome-calculator", "gnome-control-center",
                   "gnome-system-monitor", "gnome-calendar", "gnome-clocks", "gnome-weather", "gnome-maps"}


def _safe(p):
    """False for the desktop itself, system services, and Uziym."""
    try:
        n = (p.name() or "").lower()
    except Exception:
        return False
    if WIN:
        return n.removesuffix(".exe") not in W.PROTECTED and not _is_us(p)
    if n in SAFE_GNOME_APPS:
        return not _is_us(p)
    return n not in PROTECTED and not n.startswith(PROTECTED_PREFIXES) and not _is_us(p)


def _find(name, exact=False):
    """Processes whose name / command matches (a desktop app name like 'Firefox' or 'VS Code' works)."""
    q = re.sub(r"^(?:the|my)\s+", "", str(name or "").lower()).strip()
    q = {"vs code": "code", "visual studio code": "code", "vscode": "code", "chrome": "chrome",
         "google chrome": "chrome", "files": "nautilus", "file manager": "nautilus", "terminal": "gnome-terminal",
         "text editor": "gnome-text-editor", "calculator": "gnome-calculator", "settings": "gnome-control-center"
         }.get(q, q)
    me = os.getpid()
    out = []
    for p in psutil.process_iter(["pid", "name", "cmdline", "username"]):
        try:
            if p.info["pid"] == me or p.info["username"] != psutil.Process(me).username():
                continue
            n = (p.info["name"] or "").lower().removesuffix(".exe")
            exe = os.path.basename((p.info["cmdline"] or [""])[0]).lower().removesuffix(".exe")
            if q and (n == q or exe == q or (not exact and (n.startswith(q) or exe.startswith(q)))):
                out.append(p)
        except (psutil.Error, IndexError):
            continue
    return out


def _is_us(p):
    try:
        cmd = " ".join(p.cmdline())
        return "jarvis_gui.py" in cmd or "jarvis_groq.py" in cmd or "tray_helper.py" in cmd
    except psutil.Error:
        return False


def close_app(a):
    name = str(_args(a).get("name") or "").strip()
    procs = [p for p in _find(name) if _safe(p)]
    if not procs:
        return f"{name} doesn't seem to be running (or it's part of the system, which I don't close)."
    for p in procs:
        try:
            p.send_signal(signal.SIGTERM)                   # programs save state / ask on SIGTERM
        except psutil.Error:
            pass
    gone, alive = psutil.wait_procs(procs, timeout=5)
    if alive:
        return (f"I asked {name} to close, but {len(alive)} of its processes are still running (it may be "
                f"asking to save something). Say 'force close {name}' to stop it.")
    return f"Closed {name}."


def kill_process(a):
    a = _args(a)
    target = str(a.get("name") or a.get("pid") or "").strip()
    procs = [psutil.Process(int(target))] if target.isdigit() and psutil.pid_exists(int(target)) \
        else _find(target, exact=True)
    procs = [p for p in procs if _safe(p)]
    if not procs:
        return f"I couldn't find a program called {target} that is safe to stop."
    for p in procs:
        try:
            p.terminate()
        except psutil.Error:
            pass
    gone, alive = psutil.wait_procs(procs, timeout=3)
    for p in alive:
        try:
            p.kill()
        except psutil.Error:
            pass
    return f"Stopped {target} ({len(procs)} process{'es' if len(procs) != 1 else ''})."


def _gb(n):
    return f"{n / 1024 ** 3:.1f} GB"


def system_stats(a=None):
    cpu = psutil.cpu_percent(interval=0.6)
    vm = psutil.virtual_memory()
    du = psutil.disk_usage(str(Path.home()))
    parts = [f"CPU {cpu:.0f}%", f"RAM {vm.percent:.0f}% used ({_gb(vm.used)} of {_gb(vm.total)})",
             f"disk {du.percent:.0f}% full ({_gb(du.free)} free)"]
    try:
        temps = psutil.sensors_temperatures()
        core = temps.get("coretemp") or temps.get("k10temp") or next(iter(temps.values()), [])
        if core:
            parts.append(f"CPU temperature {max(t.current for t in core):.0f} degrees")
    except Exception:
        pass
    up = time.time() - psutil.boot_time()
    parts.append(f"up for {int(up // 3600)} hours {int(up % 3600 // 60)} minutes")
    return "System: " + ", ".join(parts) + "."


def top_processes(a=None):
    a = _args(a)
    by = "memory" if str(a.get("by", "")).lower().startswith("mem") else "cpu"
    procs = list(psutil.process_iter(["pid", "name", "memory_info"]))
    for p in procs:
        try:
            p.cpu_percent(None)
        except psutil.Error:
            pass
    time.sleep(0.7)
    rows = []
    for p in procs:
        try:
            rows.append((p.info["name"], p.cpu_percent(None) / psutil.cpu_count(), p.info["memory_info"].rss))
        except (psutil.Error, AttributeError):
            continue
    agg = {}
    for n, c, m in rows:                                   # group by program name (chrome has many)
        x = agg.setdefault(n, [0.0, 0])
        x[0] += c
        x[1] += m
    key = (lambda kv: kv[1][1]) if by == "memory" else (lambda kv: kv[1][0])
    top = sorted(agg.items(), key=key, reverse=True)[:5]
    return f"Top by {by}: " + "; ".join(f"{n} {c:.0f}% CPU, {m / 1024 ** 2:.0f} MB" for n, (c, m) in top) + "."


# ================================================================ Wi-Fi
def wifi(a):
    a = _args(a)
    act = str(a.get("action") or "status").lower()
    if WIN:
        return W.wifi(act, str(a.get("name") or ""))
    if act in ("on", "enable"):
        ok, out = _run(["nmcli", "radio", "wifi", "on"])
        return "Wi-Fi is on." if ok else f"I couldn't turn Wi-Fi on: {out[:100]}"
    if act in ("off", "disable"):
        ok, out = _run(["nmcli", "radio", "wifi", "off"])
        return "Wi-Fi is off. I'm offline now, so only basic commands work." if ok else f"Couldn't: {out[:100]}"
    if act in ("list", "scan", "networks"):
        ok, out = _run(["nmcli", "-t", "-f", "SSID,SIGNAL,SECURITY", "dev", "wifi", "list", "--rescan", "auto"], 20)
        nets = {}
        for line in out.splitlines():
            ssid, sig, *_ = line.split(":") + ["", ""]
            if ssid and int(sig or 0) > nets.get(ssid, -1):
                nets[ssid] = int(sig or 0)
        top = sorted(nets.items(), key=lambda kv: -kv[1])[:6]
        return "Wi-Fi networks: " + ", ".join(f"{s} ({v}%)" for s, v in top) + "." if top else "No networks found."
    if act == "connect":
        name = str(a.get("name") or "").strip()
        ok, out = _run(["nmcli", "con", "up", "id", name], 30)
        return f"Connected to {name}." if ok else (f"I couldn't connect to {name}. I can only join networks "
                                                   "already saved on this laptop.")
    ok, radio = _run(["nmcli", "-t", "-f", "WIFI", "g"])
    ok2, act_out = _run(["nmcli", "-t", "-f", "NAME,TYPE", "con", "show", "--active"])
    cur = [l.split(":")[0] for l in act_out.splitlines() if "wireless" in l]
    if "enabled" not in radio:
        return "Wi-Fi is off."
    return f"Wi-Fi is on and connected to {cur[0]}." if cur else "Wi-Fi is on but not connected."


# ================================================================ screen recording
_REC = {"p": None, "file": None}


def screen_record(a):
    act = str(_args(a).get("action") or "start").lower()
    if WIN:
        return ("Screen recording isn't built in on Windows yet. Press Windows+Alt+R to record with the "
                "Xbox Game Bar, or Windows+Shift+S for a snip.")
    if act in ("stop", "end", "finish"):
        p = _REC["p"]
        if not p or p.poll() is not None:
            return "No recording is running."
        p.terminate()
        try:
            p.wait(10)
        except Exception:
            p.kill()
        _REC["p"] = None
        f = _REC["file"]
        return f"Recording saved: {f.name} in Videos, Screencasts." if f and f.exists() else "Recording stopped."
    if _REC["p"] and _REC["p"].poll() is None:
        return "A recording is already running. Say 'stop recording' to finish it."
    folder = Path.home() / "Videos" / "Screencasts"
    folder.mkdir(parents=True, exist_ok=True)
    f = folder / f"Uziym recording {datetime.now():%Y-%m-%d %H-%M-%S}.webm"
    p = subprocess.Popen(["/usr/bin/python3", str(HERE / "recorder_helper.py"), str(f)], stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    line = p.stdout.readline()
    if not line.startswith("recording"):
        p.kill()
        return "GNOME refused to start the recording."
    _REC.update(p=p, file=f)
    return "Recording the screen. Say 'stop recording' when you're done (it stops by itself after an hour)."


# ================================================================ power
def power(a):
    act = str(_args(a).get("action") or "").lower().replace(" ", "_")
    cmds = {"suspend": ["systemctl", "suspend"], "sleep": ["systemctl", "suspend"],
            "restart": ["systemctl", "reboot"], "reboot": ["systemctl", "reboot"],
            "shutdown": ["systemctl", "poweroff"], "shut_down": ["systemctl", "poweroff"],
            "power_off": ["systemctl", "poweroff"],
            "logout": ["gnome-session-quit", "--logout", "--no-prompt"],
            "log_out": ["gnome-session-quit", "--logout", "--no-prompt"]}
    if act not in cmds:
        return "Power actions: sleep, restart, shut down, log out."
    if WIN:
        norm = {"sleep": "suspend", "reboot": "restart", "shut_down": "shutdown", "power_off": "shutdown",
                "log_out": "logout"}.get(act, act)
        threading.Timer(3.0, lambda: W.power(norm)).start()
        return {"suspend": "Going to sleep in a few seconds.", "restart": "Restarting in a few seconds.",
                "logout": "Signing out in a few seconds."}.get(norm, "Shutting down in a few seconds. Goodbye!")
    threading.Timer(4.0, lambda: subprocess.Popen(cmds[act], stdout=subprocess.DEVNULL,
                                                  stderr=subprocess.DEVNULL)).start()
    return {"suspend": "Going to sleep in a few seconds.", "sleep": "Going to sleep in a few seconds.",
            "restart": "Restarting in a few seconds.", "reboot": "Restarting in a few seconds.",
            "logout": "Logging out in a few seconds.", "log_out": "Logging out in a few seconds."}.get(
        act, "Shutting down in a few seconds. Goodbye!")


# ================================================================ clipboard history (memory only)
CLIP = deque(maxlen=25)


def clipboard_record(text):
    """Called by the window every ~1.5 s with the current clipboard."""
    text = (text or "").strip()
    if text and (not CLIP or CLIP[0] != text) and len(text) < 20000:
        if text in CLIP:
            CLIP.remove(text)
        CLIP.appendleft(text)


def clipboard_history(a=None):
    if not CLIP:
        return ("The clipboard history is empty. (It's kept only while the window is running, and only in "
                "memory.)")
    items = [f"{i}. {c[:70]}{'…' if len(c) > 70 else ''}" for i, c in enumerate(list(CLIP)[:8], 1)]
    return "Clipboard history:\n" + "\n".join(items)


def clipboard_paste(a):
    a = _args(a)
    try:
        n = int(a.get("number") or a.get("item") or 1)
    except (TypeError, ValueError):
        n = 1
    if not 1 <= n <= len(CLIP):
        return f"There's no item {n} in the clipboard history."
    text = list(CLIP)[n - 1]
    pc_control.copy_text({"text": text})
    time.sleep(0.5)
    ok = pc_control.keys(["ctrl+v"])
    return f"Pasted item {n}." if ok else f"Copied item {n}; press Ctrl+V to paste it."


def clipboard_clear(a=None):
    CLIP.clear()
    return "Clipboard history cleared."


# ================================================================ mouse
POINTER = str(HERE / "pointer_helper.py")
POINTER_TOKEN = paths.data("portal_token_pointer")
_STEP = {"left": (-1, 0), "right": (1, 0), "up": (0, -1), "down": (0, 1)}


def _pointer(*args, timeout=150):
    try:
        p = subprocess.run(["/usr/bin/python3", POINTER, *map(str, args)], capture_output=True, text=True,
                           timeout=timeout)
    except subprocess.TimeoutExpired:
        return False, "no answer to the permission pop-up"
    if p.returncode == 2:
        return False, "the mouse permission was not given"
    return p.returncode == 0, (p.stdout or p.stderr).strip()


def mouse(a):
    a = _args(a)
    act = str(a.get("action") or "click").lower().replace("-", "_").replace(" ", "_")
    if WIN:
        W.mouse(act if act != "left_click" else "click", a.get("x"), a.get("y"), a.get("direction"), a.get("amount"))
        return {"double_click": "Double-clicked.", "scroll": "Scrolled.", "move": "Moved the mouse.",
                "center": "Mouse is in the middle of the screen."}.get(act, "Clicked.")
    first = "" if POINTER_TOKEN.exists() else (" GNOME will ask once for permission (remote interaction / "
                                                "screen sharing): click Share or Allow.")
    x, y = a.get("x"), a.get("y")
    if act in ("click", "left_click", "double_click", "right_click", "middle_click"):
        button = "right" if act == "right_click" else "middle" if act == "middle_click" else "left"
        count = 2 if act == "double_click" else 1
        extra = [x, y] if x is not None and y is not None else []
        ok, out = _pointer("click", button, count, *extra)
        return ("Clicked." if count == 1 else "Double-clicked.") if ok else f"I couldn't click: {out}.{first}"
    if act == "scroll":
        ok, out = _pointer("scroll", a.get("direction") or "down", int(a.get("amount") or 3))
        return "Scrolled." if ok else f"I couldn't scroll: {out}.{first}"
    if act in ("move", "move_to"):
        if x is not None and y is not None:
            ok, out = _pointer("move", x, y)
        else:
            dx, dy = _STEP.get(str(a.get("direction") or "right").lower(), (1, 0))
            n = float(a.get("amount") or 200)
            ok, out = _pointer("rel", dx * n, dy * n)
        return "Moved the mouse." if ok else f"I couldn't move the mouse: {out}.{first}"
    if act == "center":
        ok, out = _pointer("move", 0.5, 0.5)
        return "Mouse is in the middle of the screen." if ok else f"I couldn't move the mouse: {out}.{first}"
    return "Mouse actions: click, double click, right click, scroll, move."


# ================================================================ tools + instant phrases
TOOLS = {
    "window": (window, 'Window / workspace control. Args: {"action": "minimize|maximize|restore|close|switch|'
                       'next_workspace|previous_workspace|move_to_next_workspace|overview|show_apps|show_desktop"}'),
    "close_app": (close_app, 'Close a running program gracefully. Args: {"name": "firefox"}'),
    "kill_process": (kill_process, 'Force-stop a program (only if close_app failed). Args: {"name": "chrome"}'),
    "system_stats": (system_stats, "CPU, RAM, disk, temperature, uptime. Args: {}"),
    "top_processes": (top_processes, 'Programs using the most CPU or memory. Args: {"by": "cpu|memory"}'),
    "wifi": (wifi, 'Wi-Fi. Args: {"action": "on|off|status|list|connect", "name": "<saved network>"}'),
    "screen_record": (screen_record, 'Screen recording. Args: {"action": "start|stop"}'),
    "power": (power, 'Power. Args: {"action": "suspend|restart|shutdown|logout"}'),
    "clipboard_history": (clipboard_history, "Recent clipboard items. Args: {}"),
    "clipboard_paste": (clipboard_paste, 'Paste a clipboard history item. Args: {"number": 2}'),
    "clipboard_clear": (clipboard_clear, "Clear the clipboard history. Args: {}"),
    "mouse": (mouse, 'Mouse. Args: {"action": "click|double_click|right_click|scroll|move|center", '
                     '"direction": "up|down|left|right", "amount": 200, "x": 0.5, "y": 0.5} (x/y: pixels or 0-1)'),
}

_W = [
    (r"(?:minimi[sz]e|hide) (?:this |the )?window|minimi[sz]e( it)?", "minimize"),
    (r"(?:maximi[sz]e|full size) (?:this |the )?window|maximi[sz]e( it)?", "maximize"),
    (r"(?:restore|unmaximi[sz]e) (?:this |the )?window", "restore"),
    (r"(?:go to |switch to )?(?:the )?next workspace", "next_workspace"),
    (r"(?:go to |switch to )?(?:the )?previous workspace", "previous_workspace"),
    (r"move (?:this |the )?window to (?:the )?next workspace", "move_to_next_workspace"),
    (r"move (?:this |the )?window to (?:the )?previous workspace", "move_to_previous_workspace"),
    (r"show (?:all |me all )?(?:open )?windows|(?:activities|overview)", "overview"),
    (r"show (?:all )?apps|app grid|show applications", "show_apps"),
]


def match_direct(raw):
    t = re.sub(r"[?!.]+$", "", raw.strip().lower()).strip()
    t = re.sub(r"^(?:please|can you|could you)\s+", "", t)
    for rx, act in _W:
        if re.fullmatch(rx, t):
            return "window", {"action": act}
    if re.fullmatch(r"(?:what(?:'s| is) (?:the |my )?)?(?:cpu|ram|memory|disk|system)(?: usage| status| space| info)?"
                    r"|how much (?:ram|memory|disk space|storage)(?: is)?(?: left| free| used)?|system (?:status|info|stats)"
                    r"|(?:cpu|laptop) temperature|how hot is (?:the |my )?(?:cpu|laptop)", t):
        return "system_stats", {}
    m = re.fullmatch(r"what(?:'s| is) (?:using|eating|taking) (?:my |the |so much )?(cpu|ram|memory)"
                     r"(?: so much)?|(?:top|heaviest) (?:processes|programs)(?: by (cpu|memory))?", t)
    if m:
        return "top_processes", {"by": "memory" if "mem" in t or "ram" in t else "cpu"}
    m = re.fullmatch(r"(?:turn |switch )?(on|off) (?:the )?wi-?fi|wi-?fi (on|off)|(?:turn|switch) (?:the )?wi-?fi (on|off)",
                     t)
    if m:
        return "wifi", {"action": m.group(1) or m.group(2) or m.group(3)}
    if re.fullmatch(r"(?:is )?(?:the )?wi-?fi(?: status| on| connected)?|am i connected(?: to (?:the )?(?:wi-?fi|internet))?",
                    t):
        return "wifi", {"action": "status"}
    if re.fullmatch(r"(?:list|show|scan)(?: the)? wi-?fi(?: networks)?|which wi-?fi networks are (?:there|available)",
                    t):
        return "wifi", {"action": "list"}
    if re.fullmatch(r"(?:start )?(?:recording|record) (?:the |my )?screen|start (?:a )?screen recording|screen ?record", t):
        return "screen_record", {"action": "start"}
    if re.fullmatch(r"stop (?:the )?(?:screen )?recording|stop recording(?: the screen)?", t):
        return "screen_record", {"action": "stop"}
    m = re.fullmatch(r"(shut ?down|power off|turn off|restart|reboot|log ?out|sleep|suspend)(?: the)?"
                     r"(?: (?:laptop|computer|pc|system))?(?: now)?", t)
    if m and not (m.group(1) == "turn off" and "laptop" not in t and "computer" not in t and "pc" not in t):
        act = m.group(1).replace(" ", "")
        return "power", {"action": {"shutdown": "shutdown", "poweroff": "shutdown", "turnoff": "shutdown",
                                    "reboot": "restart", "logout": "logout", "sleep": "suspend"}.get(act, act)}
    m = re.fullmatch(r"(?:force (?:close|quit|stop)|kill) (?:the )?(.+?)(?: app| program| process)?", t)
    if m:
        return "kill_process", {"name": m.group(1)}
    m = re.fullmatch(r"(?:close|quit|exit) (?!this |the window|window|tab|this tab)(?:the )?(.+?)(?: app| program)?", t)
    if m and m.group(1) not in ("it", "that", "tab", "window"):
        return "close_app", {"name": m.group(1)}
    if re.fullmatch(r"(?:show |read )?(?:my )?clipboard(?: history)?|what did i copy", t):
        return "clipboard_history", {}
    m = re.fullmatch(r"paste (?:item |number )?(\d+)(?: from (?:the )?clipboard(?: history)?)?", t)
    if m:
        return "clipboard_paste", {"number": int(m.group(1))}
    if re.fullmatch(r"clear (?:the |my )?clipboard(?: history)?", t):
        return "clipboard_clear", {}
    m = re.fullmatch(r"(double[ -]?click|right[ -]?click|left[ -]?click|click)(?: here| it| the mouse)?", t)
    if m:
        return "mouse", {"action": m.group(1).replace(" ", "_").replace("-", "_").replace("left_", "")}
    m = re.fullmatch(r"move (?:the )?(?:mouse|cursor|pointer) (left|right|up|down)(?: (?:by )?(\d+)(?: pixels)?)?", t)
    if m:
        return "mouse", {"action": "move", "direction": m.group(1), "amount": int(m.group(2) or 200)}
    if re.fullmatch(r"(?:move )?(?:the )?(?:mouse|cursor|pointer) (?:to the )?(?:middle|center|centre)(?: of the screen)?", t):
        return "mouse", {"action": "center"}
    m = re.fullmatch(r"scroll (up|down|left|right) with (?:the )?mouse|mouse scroll (up|down)", t)
    if m:
        return "mouse", {"action": "scroll", "direction": m.group(1) or m.group(2)}
    return None
