"""
pc_control.py — safe desktop-control tools for Jarvis (Ubuntu / GNOME / PipeWire).

Every action is harmless and reversible: no shell commands from the AI, no file
deletion, no shutdown. Apps are launched only from installed .desktop entries.

Tools (registered into jarvise by jarvis_groq.py):
  open_app      {"name": "firefox"}
  open_website  {"url": "youtube.com"}
  volume        {"action": "up|down|set|mute|unmute", "level": 0-100}
  brightness    {"action": "up|down|set", "level": 0-100}
  media         {"action": "play_pause|next|previous|stop"}
  lock_screen   {}
"""
import configparser
import json
import os
import re
import shutil
import subprocess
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


def _args(a):
    if isinstance(a, str):
        try:
            return json.loads(a or "{}")
        except Exception:
            return {"name": a, "url": a, "action": a}
    return a or {}


def _run(cmd, timeout=5):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.returncode == 0, (p.stdout or p.stderr).strip()
    except Exception as e:
        return False, str(e)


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
    best, score = None, 0
    for did, name, generic, kw in _apps():
        n, g, k, i = name.lower(), generic.lower(), kw.lower(), did.lower()
        s = (100 if n == q else 80 if n.startswith(q) else 60 if q in n else
             50 if q in i else 40 if q in g else 30 if q in k else 0)
        if s > score:
            best, score = (did, name), s
    if not best:
        return f"I couldn't find an installed app called '{asked}'."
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
    subprocess.Popen(["xdg-open", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True)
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
    subprocess.Popen(["xdg-open", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True)
    return f"Playing {title} on YouTube." if title else f"Opening YouTube results for {q}."


_CLIP_PID = Path(__file__).resolve().parent / "data" / "clip.pid"


def copy_text(a):
    """Put text on the clipboard (Wayland blocks apps from typing into other windows)."""
    text = str(_args(a).get("text") or _args(a).get("name") or "").strip()
    if not text:
        return "What should I type?"
    try:                                   # replace any previous clipboard helper
        old = int(_CLIP_PID.read_text())
        os.kill(old, 15)
    except Exception:
        pass
    import sys
    helper = Path(__file__).resolve().parent / "clip_helper.py"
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


_HERE = Path(__file__).resolve().parent
TYPE_DELAY = float(os.environ.get("TYPE_DELAY", "2"))


def _can_type():
    return (_HERE / "data" / "portal_token").exists() and Path("/usr/bin/python3").exists()


def type_text(a):
    """Type text into whichever window has focus (GNOME portal permission, granted once)."""
    text = str(_args(a).get("text") or _args(a).get("name") or "")
    if not text.strip():
        return "What should I type?"
    if not _can_type():
        return copy_text({"text": text}) + " (Typing permission isn't set up, so I copied it instead.)"
    latin = all(ord(c) < 0x100 or c in "\n\t" for c in text)
    helper = str(_HERE / "type_helper.py")

    def worker():
        import time
        time.sleep(TYPE_DELAY)                       # time to click into the target window
        if latin:
            subprocess.run(["/usr/bin/python3", helper, text], timeout=120,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:                                        # Urdu etc.: clipboard + Ctrl+V
            copy_text({"text": text})
            time.sleep(0.6)
            subprocess.run(["/usr/bin/python3", helper, "--paste"], timeout=60,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    import threading
    threading.Thread(target=worker, daemon=True).start()
    return f"Typing in {TYPE_DELAY:g} seconds. Click where you want the text."


def lock_screen(a=None):
    ok, _ = _run(["loginctl", "lock-session"])
    return "Locking the screen." if ok else "I couldn't lock the screen."


TOOLS = {
    "open_app": (open_app, 'Open an installed desktop application. Args: {"name": "firefox"}'),
    "open_website": (open_website, 'Open a website or web search in the user\'s visible browser (Firefox). '
                                   'Args: {"url": "youtube.com"}. Prefer this over the browser tool, which is invisible.'),
    "volume": (volume, 'Get or change speaker volume. Args: {"action": "get|up|down|set|mute|unmute", "level": 0-100}'),
    "brightness": (brightness, 'Get or change screen brightness. Args: {"action": "get|up|down|set", "level": 0-100}'),
    "media": (media, 'Control music/video playback. Args: {"action": "play_pause|next|previous|stop"}'),
    "lock_screen": (lock_screen, "Lock the computer screen. Args: {}"),
    "type_text": (type_text, 'ALWAYS use this when the user asks you to type, write or draft any text for '
                             'them (Urdu: ٹائپ کرو، لکھو، لکھ دو). Compose the full text and pass it here; it is '
                             'typed into the window they click. Args: {"text": "<the full text>"}.'),
    "copy_text": (copy_text, 'Copy text to the clipboard (only when the user says copy). Args: {"text": "..."}'),
    "play_youtube": (play_youtube, 'Find and PLAY a song/video on YouTube in the user\'s visible browser. '
                                   'Args: {"query": "..."} written in English/Roman letters (e.g. "Tujhe Dekha To song DDLJ"); '
                                   'add "song" if the user asked for a song. Use this (not the browser tool) '
                                   'whenever the user wants to watch/listen/play something.'),
}

# Simple phrases handled instantly, without an LLM call: (regex, tool, args-builder)
_N = r"(\d{1,3})\s*(?:%|percent)?"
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


def match_direct(text):
    # "type/copy <literal text>": keep the user's original capitalisation
    raw = _strip_name(text.strip()).rstrip(" ")
    m = re.match(r"^(type|copy)\s+(?!(?:an?|me|the)\s)(.+?)[.!]?$", raw, flags=re.I)
    if m:
        return ("copy_text" if m.group(1).lower() == "copy" else "type_text"), {"text": m.group(2)}
    t = _strip_name(text.strip()).lower()
    t = re.sub(r"\s*(?:please|for me|now)\s*$", "", t.rstrip(".!? "))
    for rx, tool, build in DIRECT:
        m = re.match(rx, t)
        if m:
            return tool, build(m)
    return None
