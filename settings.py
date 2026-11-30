"""
settings.py — small settings the window or a voice command can change.

Saved in ~/jarvis/data/settings.json (personal, never committed). A value that was
never changed there comes from jarvis.conf / the environment, then the default below.
"""
import json
import os
import threading
from pathlib import Path

FILE = Path(__file__).resolve().parent / "data" / "settings.json"
_lock = threading.Lock()

# key: (jarvis.conf / environment variable, default)
DEFAULTS = {
    "english_voice": ("ENGLISH_VOICE", "kokoro"),          # kokoro (offline Emma) | groq (online)
    "prayer_alerts": ("PRAYER_ALERTS_ENABLED", "1"),
    "briefing_on_start": ("BRIEFING_ON_START", "1"),
    "battery_alerts": ("BATTERY_ALERTS", "1"),
    "wake_word": ("WAKE_WORD_ENABLED", "1"),
    "conversation_mode": ("CONVERSATION_MODE", "1"),
}
LISTENERS = []          # fn(key, value) - e.g. the window refreshes its checkboxes


def _load():
    try:
        return json.loads(FILE.read_text())
    except Exception:
        return {}


def get(key):
    with _lock:
        data = _load()
    if key in data:
        return data[key]
    env, default = DEFAULTS.get(key, (None, None))
    return os.environ.get(env, default) if env else default


def get_bool(key):
    return str(get(key)).strip().lower() in ("1", "true", "yes", "on")


def set(key, value):   # noqa: A001 (module-level setter, used as settings.set)
    with _lock:
        data = _load()
        data[key] = value
        FILE.parent.mkdir(exist_ok=True)
        tmp = FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=1))
        tmp.replace(FILE)
    for fn in list(LISTENERS):
        try:
            fn(key, value)
        except Exception:
            pass
