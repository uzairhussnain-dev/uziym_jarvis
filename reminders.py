"""
reminders.py — reminders and timers for Jarvis (one-off and repeating).

Saved in ~/jarvis/data/reminders.json (survive restarts). When one is due Jarvis
shows a desktop notification, plays an alarm sound and speaks it. Reminders that
came due while Jarvis/the laptop was off are announced at the next start.

Tools:  set_reminder {"message": "call Ali", "in_minutes": 20}  or  {"at": "5:30 pm"}
                     ("at" also accepts "tomorrow 9am", "17:30", "2026-12-01 09:00")
                     repeating: {"message": "take medicine", "at": "10 pm", "repeat": "daily"}
                     ("repeat": daily | weekdays | weekends | "monday,friday" | "2 hours" | "30 minutes")
        set_timer    {"minutes": 5}  (or "seconds"/"hours")
        list_reminders {}
        cancel_reminder {"which": "all" | "<words from the reminder>" | "<number>"}
"""
import json
import os
import re
import shutil
import subprocess
import threading
import time
import uuid
from datetime import datetime, timedelta
from pathlib import Path

import paths

FILE = paths.data("reminders.json")
SOUND = "/usr/share/sounds/freedesktop/stereo/alarm-clock-elapsed.oga"
SPEAKER = [None]          # set by the voice pipeline: fn(text)
LISTENERS = []            # GUI hooks: fn(text)
_lock = threading.Lock()
_started = [False]


# ---------------------------------------------------------------- storage
def _load():
    try:
        return json.loads(FILE.read_text())
    except Exception:
        return []


def _save(items):
    FILE.parent.mkdir(exist_ok=True)
    tmp = FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(items, indent=1, ensure_ascii=False))
    tmp.replace(FILE)


# ---------------------------------------------------------------- time parsing
_UNITS = {"s": 1, "sec": 1, "second": 1, "m": 60, "min": 60, "minute": 60, "h": 3600, "hr": 3600, "hour": 3600}


def _num(v):
    try:
        return float(str(v).strip())
    except Exception:
        return None


def parse_at(s, now=None):
    """'5 pm', '5:30pm', '17:30', 'tomorrow 9am', '2026-12-01 09:00' -> datetime."""
    now = now or datetime.now()
    s = str(s).strip().lower()
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            pass
    s = s.replace("a.m.", "am").replace("p.m.", "pm").replace("a.m", "am").replace("p.m", "pm").replace(".", ":")
    tomorrow = "tomorrow" in s
    s = s.replace("tomorrow", "").replace("at ", "").strip()
    m = re.match(r"^(\d{1,2})(?::(\d{2}))?\s*(am|pm)?$", s)
    if not m:
        named = {"noon": (12, 0), "midnight": (0, 0), "morning": (9, 0), "evening": (18, 0),
                 "night": (21, 0), "afternoon": (15, 0)}
        if s.replace("in the ", "") in named:
            h, mi = named[s.replace("in the ", "")]
        else:
            return None
    else:
        h, mi = int(m.group(1)), int(m.group(2) or 0)
        ap = m.group(3) or ""
        if ap == "pm" and h < 12:
            h += 12
        if ap == "am" and h == 12:
            h = 0
        if h > 23 or mi > 59:
            return None
    when = now.replace(hour=h, minute=mi, second=0, microsecond=0)
    if tomorrow:
        when += timedelta(days=1)
    elif when <= now:
        # "at 5" said at 3 pm means 5 pm; otherwise roll to tomorrow
        if not m or not m.group(3):
            if h < 12 and when + timedelta(hours=12) > now:
                when += timedelta(hours=12)
            else:
                when += timedelta(days=1)
        else:
            when += timedelta(days=1)
    return when


# ---------------------------------------------------------------- repeating
DAYS = {"monday": 0, "mon": 0, "tuesday": 1, "tue": 1, "tues": 1, "wednesday": 2, "wed": 2,
        "thursday": 3, "thu": 3, "thur": 3, "thurs": 3, "friday": 4, "fri": 4, "saturday": 5, "sat": 5,
        "sunday": 6, "sun": 6}
DAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
_PART_OF_DAY = {"morning": "9 am", "afternoon": "3 pm", "evening": "6 pm", "night": "9 pm"}


def parse_repeat(spec):
    """'daily' / 'every day' / 'weekdays' / 'every monday and friday' / 'every 2 hours' /
    'every morning' -> ({"days": [...]} or {"every": seconds}, default_time_or_None) or (None, None)."""
    s = str(spec or "").strip().lower()
    s = re.sub(r"^on\s+", "", s)
    s = re.sub(r"^(?:every|each)\s+", "", s).strip()
    if not s:
        return None, None
    m = re.fullmatch(r"(\d+(?:\.\d+)?)?\s*(seconds?|secs?|minutes?|mins?|hours?|hrs?)", s)
    if m:
        n = float(m.group(1) or 1)
        return {"every": max(60.0, n * _unit(m.group(2)))}, None
    if s == "hourly":
        return {"every": 3600.0}, None
    if s in ("day", "days", "daily", "everyday"):
        return {"days": list(range(7))}, None
    if s in ("weekday", "weekdays", "working day", "working days", "work day", "workday", "workdays"):
        return {"days": [0, 1, 2, 3, 4]}, None
    if s in ("weekend", "weekends"):
        return {"days": [5, 6]}, None
    if s in _PART_OF_DAY:
        return {"days": list(range(7))}, _PART_OF_DAY[s]
    m = re.fullmatch(r"(\w+?)s?\s+(morning|afternoon|evening|night)", s)      # "friday morning"
    if m and m.group(1) in DAYS:
        return {"days": [DAYS[m.group(1)]]}, _PART_OF_DAY[m.group(2)]
    days = []
    for w in re.split(r"\s*(?:,|\band\b|&|/)\s*|\s+", s):
        w = (w or "").strip()
        if not w:
            continue
        w = w[:-1] if w.endswith("s") and w[:-1] in DAYS else w
        if w not in DAYS:
            return None, None
        days.append(DAYS[w])
    return ({"days": sorted(set(days))}, None) if days else (None, None)


def _next_time(rep, hhmm, after):
    if "every" in rep:
        return after + timedelta(seconds=rep["every"])
    h, mi = hhmm
    for i in range(0, 8):
        d = (after + timedelta(days=i)).replace(hour=h, minute=mi, second=0, microsecond=0)
        if d.weekday() in rep["days"] and d > after:
            return d
    return None


def _clock(dt):
    return dt.strftime("%I:%M %p").lstrip("0")


def _repeat_text(r):
    rep = r.get("repeat") or {}
    if "every" in rep:
        sec = rep["every"]
        if sec % 3600 == 0:
            n = int(sec // 3600)
            return "every hour" if n == 1 else f"every {n} hours"
        n = int(round(sec / 60))
        return "every minute" if n == 1 else f"every {n} minutes"
    days = rep.get("days") or []
    if len(days) == 7:
        what = "every day"
    elif days == [0, 1, 2, 3, 4]:
        what = "every weekday"
    elif days == [5, 6]:
        what = "every weekend"
    else:
        names = [DAY_NAMES[d] for d in days]
        what = "every " + (names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1])
    h, mi = map(int, r.get("time", "09:00").split(":"))
    return f"{what} at {_clock(datetime(2000, 1, 1, h, mi))}"


def _when(a):
    now = datetime.now()
    secs = 0.0
    for key, mult in (("in_seconds", 1), ("seconds", 1), ("in_minutes", 60), ("minutes", 60),
                      ("in_hours", 3600), ("hours", 3600)):
        v = _num(a.get(key))
        if v:
            secs += v * mult
    if secs > 0:
        return now + timedelta(seconds=secs)
    if a.get("in"):                                   # "in": "20 minutes"
        m = re.match(r"^\s*(\d+(?:\.\d+)?)\s*([a-z]+)", str(a["in"]).lower())
        if m:
            unit = _UNITS.get(m.group(2).rstrip("s"), None)
            if unit:
                return now + timedelta(seconds=float(m.group(1)) * unit)
    if a.get("at"):
        return parse_at(a["at"], now)
    return None


def _human(when):
    now = datetime.now()
    delta = (when - now).total_seconds()
    if delta < 3600:
        mins = max(1, round(delta / 60))
        if delta < 90:
            return f"in {max(1, int(round(delta)))} seconds"
        return f"in {mins} minute{'s' if mins != 1 else ''}"
    day = "today" if when.date() == now.date() else (
        "tomorrow" if when.date() == (now + timedelta(days=1)).date() else when.strftime("%A %d %B"))
    return f"{day} at {_clock(when)}"


# ---------------------------------------------------------------- tools
def _args(a):
    if isinstance(a, str):
        try:
            return json.loads(a or "{}")
        except Exception:
            return {"message": a}
    return a or {}


def set_reminder(a):
    a = _args(a)
    msg = str(a.get("message") or a.get("text") or a.get("task") or "Reminder").strip().rstrip(".")
    item = {"id": uuid.uuid4().hex[:8], "message": msg, "kind": a.get("kind", "reminder")}
    if a.get("repeat") or a.get("every"):
        spec = a.get("repeat") or "every " + str(a.get("every"))
        rep, default_at = parse_repeat(spec)
        if not rep:
            return ("I didn't understand how often. Say for example: every day at 10 pm, every Friday at 1 pm, "
                    "or every 2 hours.")
        now = datetime.now()
        if "days" in rep:
            at_txt = a.get("at") or default_at
            at = parse_at(at_txt, now) if at_txt else None
            if not at:
                return "At what time? For example: every day at 10 pm."
            item["time"] = at.strftime("%H:%M")
            when = _next_time(rep, (at.hour, at.minute), now)
        else:
            when = _next_time(rep, None, now)
        item["repeat"] = rep
    else:
        when = _when(a)
        if not when:
            return "When should I remind you? For example: in 10 minutes, or at 5 pm."
    item["when"] = when.isoformat(timespec="seconds")
    with _lock:
        items = _load()
        items.append(item)
        items.sort(key=lambda r: r["when"])
        _save(items)
    if item.get("repeat"):
        return f"Okay, I'll remind you {_repeat_text(item)}: {msg}. The first one is {_human(when)}."
    return f"Okay, I'll remind you {_human(when)}: {msg}."


def set_timer(a):
    a = _args(a)
    if not any(_num(a.get(k)) for k in ("minutes", "seconds", "hours", "in_minutes", "in_seconds", "in_hours")) \
            and not a.get("in"):
        return "How long should the timer be?"
    a.setdefault("message", "Your timer is done")
    a["kind"] = "timer"
    a.pop("repeat", None)
    a.pop("every", None)
    out = set_reminder(a)
    return out.replace("Okay, I'll remind you", "Timer set, it ends").replace(": Your timer is done", "")


def _describe(r):
    if r.get("repeat"):
        return f"{_repeat_text(r)}: {r['message']}"
    return f"{_human(datetime.fromisoformat(r['when']))}: {r['message']}"


def list_reminders(a=None):
    items = _load()
    if not items:
        return "You have no reminders."
    lines = [f"{i}. {_describe(r)}" for i, r in enumerate(items, 1)]
    return f"You have {len(items)} reminder{'s' if len(items) > 1 else ''}: " + "; ".join(lines)


def today_summary():
    """For the morning briefing: reminders still due today."""
    now = datetime.now()
    today = [r for r in _load() if datetime.fromisoformat(r["when"]).date() == now.date()
             and datetime.fromisoformat(r["when"]) > now]
    if not today:
        return ""
    parts = [f"{r['message']} at {_clock(datetime.fromisoformat(r['when']))}" for r in today[:4]]
    return f"You have {len(today)} reminder{'s' if len(today) > 1 else ''} today: " + "; ".join(parts) + "."


def cancel_reminder(a):
    a = _args(a)
    which = str(a.get("which") or a.get("message") or a.get("text") or "").strip().lower()
    with _lock:
        items = _load()
        if not items:
            return "You have no reminders."
        if which in ("all", "everything", "all reminders", ""):
            if not which:
                return "Which reminder? Say its number, some of its words, or 'all'."
            _save([])
            return f"Cancelled {'all ' + str(len(items)) + ' reminders' if len(items) > 1 else 'your reminder'}."
        keep, gone = [], []
        for i, r in enumerate(items, 1):
            hit = which == str(i) or (len(which) > 2 and which in r["message"].lower())
            (gone if hit else keep).append(r)
        if not gone:
            return f"I couldn't find a reminder matching '{which}'."
        _save(keep)
    return "Cancelled: " + ", ".join(r["message"] for r in gone) + "."


TOOLS = {
    "set_reminder": (set_reminder, 'Reminder. Args: {"message": "call Ali", "in_minutes": 20} or {"message": "...", '
                                   '"at": "5:30 pm"}; repeating: add "repeat": "daily|weekdays|friday|2 hours"'),
    "set_timer": (set_timer, 'Timer. Args: {"minutes": 5}'),
    "list_reminders": (list_reminders, "List reminders. Args: {}"),
    "cancel_reminder": (cancel_reminder, 'Cancel reminders. Args: {"which": "all|<words>|<number>"}'),
}

# Simple phrases handled without an LLM call (case kept for the message)
_U = r"(\d+(?:\.\d+)?)\s*(seconds?|secs?|minutes?|mins?|hours?|hrs?)"
_DAYW = r"(?:mondays?|tuesdays?|wednesdays?|thursdays?|fridays?|saturdays?|sundays?)"
_REPEAT_RX = re.compile(
    r"\b(?:(?:every|each)\s+(?:(?:\d+(?:\.\d+)?\s*)?(?:hours?|hrs?|minutes?|mins?|seconds?|secs?)|"
    r"days?|morning|afternoon|evening|night|weekdays?|weekends?|working days?|"
    + _DAYW + r"(?:\s*(?:,|and|&)\s*" + _DAYW + r")*(?:\s+(?:morning|afternoon|evening|night))?)|"
    r"daily|hourly|on weekdays|on weekends)\b", re.I)
_AT_RX = re.compile(r"\bat\s+(\d{1,2}(?:[:.]\d{2})?\s*(?:am|pm|a\.m\.?|p\.m\.?)?|noon|midnight)(?=[\s,]|$)", re.I)


def _match_repeat(t):
    """'remind me every day at 10 pm to take medicine' / 'remind me to drink water every 2 hours' /
    'every friday at 1 pm remind me to go to jummah'."""
    m = re.match(r"^remind me\b\s*(.*)$", t, flags=re.I)
    if m:
        rest = m.group(1)
    else:
        m = re.match(r"^(.+?),?\s+remind me\s+(.*)$", t, flags=re.I)
        if not m:
            return None
        rest = m.group(1) + " " + m.group(2)
    rep = _REPEAT_RX.search(rest)
    if not rep:
        return None
    spec = rep.group(0)
    rest2 = (rest[:rep.start()] + " " + rest[rep.end():]).strip()
    at = _AT_RX.search(rest2)
    at_txt = None
    if at:
        at_txt = at.group(1)
        rest2 = (rest2[:at.start()] + " " + rest2[at.end():]).strip()
    msg = re.sub(r"\s+", " ", rest2).strip(" ,")
    msg = re.sub(r"^(?:to|that|about)\s+", "", msg, flags=re.I).strip()
    msg = re.sub(r"\s+(?:to|that|about)$", "", msg, flags=re.I).strip()
    if not msg:
        return None
    args = {"message": msg, "repeat": spec}
    if at_txt:
        args["at"] = at_txt
    return "set_reminder", args


def match_direct(raw):
    t = raw.strip().rstrip(".!?")
    hit = _match_repeat(t)
    if hit:
        return hit
    rx = [
        (rf"^remind me (?:in|after) {_U} (?:to |that |about )?(.+)$", lambda m: (m.group(3), m.group(1), m.group(2))),
        (rf"^remind me (?:to |that |about )?(.+?) (?:in|after) {_U}$", lambda m: (m.group(1), m.group(2), m.group(3))),
    ]
    for pat, get in rx:
        m = re.match(pat, t, flags=re.I)
        if m:
            msg, n, unit = get(m)
            return "set_reminder", {"message": msg, "in_seconds": float(n) * _unit(unit)}
    m = re.match(r"^remind me (?:at|tomorrow at|tomorrow) (.+?) (?:to|that|about) (.+)$", t, flags=re.I)
    if m:
        at = ("tomorrow " if "tomorrow" in t.lower()[:22] else "") + m.group(1)
        return "set_reminder", {"message": m.group(2), "at": at}
    m = re.match(r"^remind me (?:to |that |about )?(.+?) (?:at|tomorrow at) (\d{1,2}(?:[:.]\d{2})?\s*"
                 r"(?:am|pm|a\.m\.?|p\.m\.?)?|noon|midnight)( tomorrow)?$", t, flags=re.I)
    if m:
        at = ("tomorrow " if "tomorrow" in t.lower() else "") + m.group(2)
        return "set_reminder", {"message": m.group(1), "at": at}
    m = re.match(rf"^(?:set |start )?(?:an? )?(?:timer (?:for )?{_U}|{_U} timer)$", t, flags=re.I)
    if m:
        n, unit = (m.group(1), m.group(2)) if m.group(1) else (m.group(3), m.group(4))
        return "set_timer", {"seconds": float(n) * _unit(unit)}
    if re.match(r"^(?:what are |show |list |read )?(?:me )?(?:my )?reminders$", t, flags=re.I):
        return "list_reminders", {}
    m = re.match(r"^cancel (?:my |the )?(?:(all) reminders|reminders?|timers?)(?: (?:to |about |for )?(.+))?$", t, flags=re.I)
    if m:
        return "cancel_reminder", {"which": "all" if m.group(1) else (m.group(2) or "all")}
    return None


def _unit(u):
    u = u.lower()
    return 1 if u.startswith("s") else 3600 if u.startswith("h") else 60


# ---------------------------------------------------------------- announcing (shared)
def play_sound(path):
    """Play a sound file (PipeWire / PulseAudio / libcanberra). Blocks until done (max 10 s)."""
    if paths.IS_WINDOWS:
        import win_platform as W
        name = os.path.basename(str(path)).split(".")[0]
        W.play_sound({"alarm-clock-elapsed": "alarm", "complete": "chime", "bell": "ding",
                      "dialog-warning": "warning"}.get(name, name))
        return
    for player in ("pw-play", "paplay", "canberra-gtk-play"):
        exe = shutil.which(player)
        if exe:
            cmd = [exe, "-f", path] if player == "canberra-gtk-play" else [exe, path]
            try:
                subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10)
            except Exception:
                pass
            return


def announce(title, body="", spoken="", sound=SOUND, urgency="critical", icon="alarm-symbolic"):
    """Desktop notification + sound + spoken text + window message. Used by reminders,
    prayer alerts and battery warnings."""
    if paths.IS_WINDOWS:
        import win_platform as W
        W.notify(title, body or spoken, urgency == "critical")
    elif shutil.which("notify-send"):
        subprocess.Popen(["notify-send", "-u", urgency, "-a", "Uziym", "-i", icon, title, body or spoken],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if sound:
        play_sound(sound)
    text = spoken or body or title
    print(f"\n⏰ {text}", flush=True)
    for fn in list(LISTENERS):
        try:
            fn(text)
        except Exception:
            pass
    if SPEAKER[0] and spoken:
        try:
            SPEAKER[0](spoken)
        except Exception:
            pass


def _announce(r, missed=False):
    msg = r["message"]
    if r.get("kind") == "timer":
        spoken = "Your timer is done." if msg == "Your timer is done" else f"Timer done: {msg}."
    else:
        spoken = f"Reminder: {msg}." if not missed else f"You missed a reminder: {msg}."
    announce(title="Uziym " + ("timer" if r.get("kind") == "timer" else "reminder"), body=msg, spoken=spoken)


def _loop():
    first = True
    while True:
        now = datetime.now()
        with _lock:
            items = _load()
            due = [r for r in items if datetime.fromisoformat(r["when"]) <= now]
            if due:
                keep = [r for r in items if r not in due]
                for r in due:                       # repeating: schedule the next one
                    if r.get("repeat"):
                        hhmm = tuple(map(int, r.get("time", "09:00").split(":")))
                        nxt = _next_time(r["repeat"], hhmm, now)
                        if nxt:
                            keep.append({**r, "when": nxt.isoformat(timespec="seconds")})
                keep.sort(key=lambda r: r["when"])
                _save(keep)
        for r in due:
            missed = first and (now - datetime.fromisoformat(r["when"])).total_seconds() > 120
            _announce(r, missed=missed)
        first = False
        time.sleep(2)


def start():
    """Start the background scheduler once (call from the running Jarvis instance)."""
    if not _started[0]:
        _started[0] = True
        threading.Thread(target=_loop, daemon=True, name="reminders").start()
