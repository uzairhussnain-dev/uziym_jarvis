"""
identity.py — the assistant's identity in ONE place, changeable while she runs.

Name, wake words, greeting, personality, reply style, reply language, voices, speaking
speed / pitch and theme. Defaults come from jarvis.conf; changes made in the window
(Settings) are saved in data/settings.json and applied at once by every module that
registered with on_change().

Nothing else in the code should hard-code the assistant's name.
"""
import re
import threading

import settings

# key: (jarvis.conf variable, default)
FIELDS = {
    "assistant_name": ("ASSISTANT_NAME", "Fatima"),
    "app_name": ("APP_NAME", "Uziym"),
    "wake_names": ("WAKE_NAMES", ""),                 # empty = the assistant's name
    "greeting": ("GREETING", ""),                     # empty = "Hello, I am <name>, your Jarvis."
    "personality": ("PERSONALITY", "friendly, warm and a little playful, but always helpful and honest"),
    "response_style": ("RESPONSE_STYLE", "short"),    # short | normal | detailed
    "reply_language": ("REPLY_LANGUAGE", "auto"),     # auto | en | ur
    "tts_voice": ("TTS_VOICE", "bf_emma"),            # Kokoro English voice
    "speech_speed": ("SPEECH_SPEED", "1.0"),          # 0.7 - 1.4
    "urdu_voice": ("URDU_VOICE", "ur-IN-GulNeural"),
    "urdu_pitch": ("URDU_PITCH", "+32Hz"),
    "urdu_rate": ("URDU_RATE", "+10%"),
    "theme": ("THEME", "midnight"),                   # midnight | ocean | sakura | emerald
}
for _k, _v in FIELDS.items():
    settings.DEFAULTS.setdefault(_k, _v)

KOKORO_VOICES = {   # id: label (female first)
    "bf_emma": "Emma (British, female)", "bf_isabella": "Isabella (British, female)",
    "bf_alice": "Alice (British, female)", "bf_lily": "Lily (British, female)",
    "af_heart": "Heart (American, female)", "af_bella": "Bella (American, female)",
    "af_nicole": "Nicole (American, female)", "af_sarah": "Sarah (American, female)",
    "af_sky": "Sky (American, female)", "bm_george": "George (British, male)",
    "bm_lewis": "Lewis (British, male)", "am_adam": "Adam (American, male)",
}
URDU_VOICES = {"ur-IN-GulNeural": "Gul (female, most reliable)", "ur-PK-UzmaNeural": "Uzma (female, Pakistan)",
               "ur-PK-AsadNeural": "Asad (male, Pakistan)", "espeak": "espeak (offline, robotic)"}
STYLES = {"short": "Keep answers short: 1-2 sentences, because they are spoken aloud.",
          "normal": "Keep answers fairly brief: at most 4 sentences, because they are spoken aloud.",
          "detailed": "Give complete, detailed answers when the question needs it; use short paragraphs."}
LANGS = {"auto": "Reply in the same language the user used (if they speak Urdu, answer in Urdu script).",
         "en": "Always reply in English, even if the user speaks Urdu.",
         "ur": "Always reply in Urdu (Urdu script), even if the user speaks English."}

_lock = threading.Lock()
_listeners = []


def get(key):
    return str(settings.get(key) or "").strip()


def name():
    return get("assistant_name") or "Fatima"


def app_name():
    return get("app_name") or "Uziym"


def wake_names():
    raw = get("wake_names") or name()
    names = [n.strip().lower() for n in raw.split(",") if n.strip()]
    return names or [name().lower()]


def greeting():
    return get("greeting") or f"Hello, I am {name()}, your Jarvis."


def speech_speed():
    try:
        return max(0.6, min(1.5, float(get("speech_speed") or 1.0)))
    except ValueError:
        return 1.0


def persona_prompt():
    return (f"You are {name()}, the user's personal female AI voice assistant - their own 'Jarvis' "
            f"(the app is called {app_name()}). Your personality: {get('personality') or FIELDS['personality'][1]}. "
            f"If asked your name, say you are {name()}.")


def style_prompt():
    return " ".join([LANGS.get(get("reply_language"), LANGS["auto"]),
                     STYLES.get(get("response_style"), STYLES["short"]), "Never use emoji."])


def name_prefix_rx():
    """'hey fatima, ...' / 'ok jarvis ...' at the start of a sentence."""
    alts = "|".join(sorted({re.escape(n) for n in wake_names() + ["jarvis"]}, key=len, reverse=True))
    return re.compile(rf"^\s*(?:(?:hey|hi|hello|ok(?:ay)?),?\s+)?(?:{alts})\b[\s,.!]*", re.I)


def update(**values):
    """Save changes and tell every module (name, wake words, voice, theme...)."""
    changed = {}
    for k, v in values.items():
        if k in FIELDS and str(settings.get(k)) != str(v):
            settings.set(k, str(v))
            changed[k] = str(v)
    if changed:
        for fn in list(_listeners):
            try:
                fn(changed)
            except Exception:
                pass
    return changed


def on_change(fn):
    """fn(changed: dict) is called after update()."""
    _listeners.append(fn)
