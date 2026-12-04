#!/usr/bin/env python3
"""
jarvis_groq.py — launcher wrapper around the `jarvise` package (PyPI: jarvise 1.1.0).

What it changes vs. plain `jarvise --way`:
  * Groq is selected non-interactively: key from ~/jarvis/.env (or an exported
    GROQ_API_KEY), model from ~/jarvis/jarvis.conf. The key is never printed and
    jarvise's own "save key to ./.env" step is bypassed.
  * Backup brain: if the main model is rate-limited, a second Groq model answers.
  * Push-to-talk without root (Enter), "Hey Fatima" wake word, conversation mode,
    a global hotkey (via a small local control socket), and dictation mode.
  * Voices: Kokoro (offline) or Groq Orpheus for English, Microsoft neural for Urdu.
  * Extra tools: PC control, reminders, weather, prayer times, news, cricket,
    currency, lists, memory, WhatsApp, selected text, files, battery, Bluetooth.

Usage:  start-jarvis.sh [--text-only] [--wake] [--verbose] [--disable-router]
"""
import builtins
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from collections import deque
from pathlib import Path

HOME = Path(__file__).resolve().parent          # ~/jarvis
os.chdir(HOME)                                  # jarvise uses ./data relative paths
sys.path.insert(0, str(HOME))

from dotenv import dotenv_values  # noqa: E402

# ---------------------------------------------------------------- config / secrets
conf = {k: v for k, v in dotenv_values(HOME / "jarvis.conf").items() if v is not None}
secrets = {k: v for k, v in dotenv_values(HOME / ".env").items() if v}
for k, v in conf.items():
    os.environ.setdefault(k, v)
if secrets.get("GROQ_API_KEY"):
    os.environ["GROQ_API_KEY"] = secrets["GROQ_API_KEY"]   # file wins over stale export

GROQ_KEY = os.environ.get("GROQ_API_KEY", "").strip()
GROQ_MODEL = os.environ.get("GROQ_MODEL", "qwen/qwen3.8-27b").strip()
if not GROQ_KEY:
    sys.exit("GROQ_API_KEY not found. Put it in ~/jarvis/.env (see ~/jarvis/README.md).")

argv = sys.argv[1:]
WAKE = "--wake" in argv or os.environ.get("WAKE_WORD_ENABLED", "0") == "1"
argv = [a for a in argv if a != "--wake"]
TEXT_ONLY = "--text-only" in argv
sys.argv = [sys.argv[0], "--way", *argv]        # --way => cloud provider path

import settings  # noqa: E402
import identity  # noqa: E402
import permissions  # noqa: E402
import groq_llm  # noqa: E402

# ---------------------------------------------------------------- import jarvise
import main as jmain  # noqa: E402  (jarvise's top-level module)


def _prompt_way():
    return "groq", GROQ_KEY, GROQ_MODEL


jmain.prompt_way = _prompt_way

# ---------------------------------------------------------------- persona / names
# Everything comes from identity.py (jarvis.conf + Settings) and is updated live by _apply_identity().
import re as _re  # noqa: E402
_re_mod = _re
ASSISTANT_NAME = identity.name()
APP_NAME = identity.app_name()
GREETING = identity.greeting()
WAKE_NAMES = identity.wake_names()
NAME_PREFIX_RX = identity.name_prefix_rx()

import brain.prompt_builder as _pb  # noqa: E402
_pb.SYSTEM_PROMPT = _pb.SYSTEM_PROMPT.replace("You are JARVIS, a helpful AI assistant.", "{PERSONA}").replace(
    "Available: search_web, get_time, get_date, browser, filesystem, execute_code, remember, recall, "
    "google_calendar, google_email, calendar_email, research, multi_agent, planner",
    "The available tools are listed at the end of the user's message. Use a tool only when needed.")

# ---------------------------------------------------------------- Groq provider
# jarvise describes tools in the prompt and expects text like  Action: tool_name: {"param": "value"}
# groq_llm.chat(): UTF-8, 429 handling, native-tool-call translation, BACKUP_MODEL, offline message.
from loguru import logger as _log  # noqa: E402
from brain.providers import cloud as _cloud  # noqa: E402

def _chat(self, messages, model=None, temperature=0.7):
    style = os.environ.get("REPLY_STYLE") or identity.style_prompt()
    if style and messages and messages[0].get("role") == "system":
        messages = [{**messages[0], "content": messages[0]["content"] + "\n\n" + style}, *messages[1:]]
    text, _used = groq_llm.chat(messages, temperature=temperature, model=model or self._model,
                                session=self._session, log=_log)
    return {"message": {"content": text}}


def _stream_chat(self, messages, model=None, temperature=0.7):
    yield self.chat(messages, model=model, temperature=temperature)["message"]["content"]


_cloud.CloudProvider.chat = _chat
_cloud.CloudProvider.stream_chat = _stream_chat

# Voice replies: jarvise's stream_run speaks the raw ReAct text ("Thought: ... Action: ...").
# Use the non-streaming run(), which returns only the cleaned final answer.
from brain.agent import ReActAgent as _Agent  # noqa: E402


def _stream_run(self, user_input, memory_context=None):
    yield self.run(user_input, memory_context=memory_context), False
    yield "", True


_Agent.stream_run = _stream_run

# Native tool-calling agent (agent/ package) replaces jarvise's text ReAct loop.
# AGENT_ENGINE=jarvise switches back; any crash in the new agent falls back automatically.
import agent as _native  # noqa: E402

_orig_agent_run = _Agent.run


def _agent_run(self, user_input, memory_context=None, stream_callback=None):
    if os.environ.get("AGENT_ENGINE", "native").lower() == "jarvise":
        return _orig_agent_run(self, user_input, memory_context=memory_context, stream_callback=stream_callback)
    try:
        if getattr(self, "_native", None) is None:
            self._native = _native.Agent(self.tools, native_system_prompt, _log)
        return self._native.run(user_input, memory_context or "")
    except Exception as e:
        _log.exception(f"Native agent failed ({e}); falling back to jarvise")
        return _orig_agent_run(self, user_input, memory_context=memory_context, stream_callback=stream_callback)


_Agent.run = _agent_run

# ---------------------------------------------------------------- extra context for the model
# The current date/time + city, and everything the user asked her to remember (lists_memory),
# go into every prompt, so "what's the date" or "when is my sister's birthday" need no tool.
from datetime import datetime as _dt  # noqa: E402
from zoneinfo import ZoneInfo as _ZI, available_timezones as _all_tz  # noqa: E402
import lists_memory  # noqa: E402

_orig_build = _pb.PromptBuilder.build


def context_lines():
    """Date/time, city and remembered facts - added to every prompt (both agents)."""
    now = _dt.now().astimezone()
    extra = [f"Current local date and time: {now.strftime('%A %d %B %Y, %I:%M %p')} "
             f"({os.environ.get('CITY_TZ') or 'local time'}). The user lives in {os.environ.get('CITY') or 'Lahore'}."]
    mb = lists_memory.prompt_block()
    if mb:
        extra.append(mb)
    return extra


def native_system_prompt():
    return "\n\n".join([identity.persona_prompt(), os.environ.get("REPLY_STYLE") or identity.style_prompt(),
                        *context_lines()])


def _build(self, user_input=None, memory_context="", vector_context=None):
    self.system_prompt = _pb.SYSTEM_PROMPT.replace("{PERSONA}", identity.persona_prompt())
    extra = context_lines()
    memory_context = "\n\n".join(x for x in [memory_context or "", *extra] if x)
    return _orig_build(self, user_input=user_input, memory_context=memory_context, vector_context=vector_context)


_pb.PromptBuilder.build = _build

# get_time: jarvise's version ignores any timezone and returns unlabeled local time, so
# "time in India" got answered with Pakistan time. Replace with a timezone-aware tool.
import brain.tools as _btools  # noqa: E402
_json = json

_TZ_ALIAS = {
    "india": "Asia/Kolkata", "ist": "Asia/Kolkata", "delhi": "Asia/Kolkata", "mumbai": "Asia/Kolkata",
    "pakistan": "Asia/Karachi", "pkt": "Asia/Karachi", "lahore": "Asia/Karachi", "islamabad": "Asia/Karachi",
    "uk": "Europe/London", "england": "Europe/London", "britain": "Europe/London",
    "usa": "America/New_York", "us": "America/New_York", "new york": "America/New_York",
    "california": "America/Los_Angeles", "uae": "Asia/Dubai", "saudi arabia": "Asia/Riyadh",
    "japan": "Asia/Tokyo", "china": "Asia/Shanghai", "bangladesh": "Asia/Dhaka",
    "afghanistan": "Asia/Kabul", "iran": "Asia/Tehran", "turkey": "Europe/Istanbul",
    "germany": "Europe/Berlin", "france": "Europe/Paris", "australia": "Australia/Sydney",
    "canada": "America/Toronto", "utc": "UTC", "gmt": "UTC",
}


def _resolve_tz(q):
    if not q:
        return None
    q = str(q).strip()
    if q.lower() in _TZ_ALIAS:
        return _TZ_ALIAS[q.lower()]
    try:
        _ZI(q)
        return q
    except Exception:
        pass
    key = q.lower().replace(" ", "_")
    for tz in sorted(_all_tz()):
        if tz.lower().split("/")[-1] == key:
            return tz
    return None


def _get_time(args):
    if isinstance(args, str):
        try:
            args = _json.loads(args or "{}")
        except Exception:
            args = {"timezone": args}
    args = args or {}
    q = args.get("timezone") or args.get("tz") or args.get("location") or args.get("city") \
        or args.get("country")
    tzname = _resolve_tz(q)
    if q and not tzname:
        return f"Unknown timezone/place '{q}'. Use an IANA name like Asia/Kolkata."
    now = _dt.now(_ZI(tzname)) if tzname else _dt.now().astimezone()
    clock = now.strftime("%I:%M %p").lstrip("0")
    day = now.strftime("%A, %d %B").replace(" 0", " ")
    if not tzname:
        return f"It's {clock} on {day}."
    place = tzname.split("/")[-1].replace("_", " ")
    return f"In {place} it's {clock} on {day} (UTC{now.strftime('%z')[:3]}:{now.strftime('%z')[3:]})."


def _get_date(args=None):
    now = _dt.now()
    return f"Today is {now.strftime('%A')}, {now.day} {now.strftime('%B %Y')}."


import pc_control  # noqa: E402
import system_control  # noqa: E402
import reminders  # noqa: E402
import daily_info  # noqa: E402

# ---------------------------------------------------------------- shared state
CYAN, DIM, RESET = "\033[36m", "\033[2m", "\033[0m"
SPEECH = {"until": 0.0, "pending": 0, "end": 0.0, "gen": 0}   # playback state / replies being synthesized
SPEECH_LOG = deque(maxlen=60)                                  # (start time, audio) for the window's orb
# Conversation mode: after Jarvis answers a *spoken* question it listens again for a
# follow-up (no wake word needed). "thanks" / "that's all" ends the conversation.
FOLLOW = {"enabled": settings.get_bool("conversation_mode"), "voice_turn": 0.0, "pending": False}
def _end_rx():
    names = "|".join(_re.escape(n) for n in WAKE_NAMES + ["jarvis"])
    return _re.compile(rf"^(?:ok(?:ay)?,?\s*)?(?:thanks?(?: you)?|thank you|that'?s all|that is all|"
                       rf"bye|goodbye|stop|nothing|no thanks|never ?mind|shukriya|شکریہ|بس|خدا حافظ|اللہ حافظ)"
                       rf"[\s.!,]*(?:{names})?[\s.!]*$", _re.I)


_END_RX = _end_rx()
WAKE_STATE = {"enabled": True, "running": False}   # GUI can toggle the wake word
LEVEL = {"rms": 0.0}      # live mic level (from the wake-word stream), for the GUI meter
UI_LISTENERS = []         # fn(kind, text): "jarvis" (proactive speech), "sys", "dictation", "typed"
_PIPE = [None]            # the VoicePipeline, once voice is ready
_ARM = {"state": None}    # wake-stream state (to arm auto-stop after the hotkey)
DING = "/usr/share/sounds/freedesktop/stereo/bell.oga"


def speaking():
    return SPEECH["pending"] > 0 or time.time() < SPEECH["until"]


def speech_level():
    """Loudness of what she is saying right now (0..1) - drives the orb animation."""
    now = time.time()
    for start, audio in reversed(SPEECH_LOG):
        if start <= now < start + len(audio) / 24000.0:
            i = int((now - start) * 24000)
            seg = audio[i:i + 1200]
            if len(seg):
                return float((seg.astype("float32") ** 2).mean() ** 0.5)
    return 0.0


def notify_ui(kind, text):
    if kind == "agent":
        print(f"{DIM}  {text}{RESET}", flush=True)
    if kind in ("sys", "jarvis"):
        print(f"\n{CYAN}{ASSISTANT_NAME}: {text}{RESET}" if kind == "jarvis" else f"\n{DIM}{text}{RESET}",
              flush=True)
    for fn in list(UI_LISTENERS):
        try:
            fn(kind, text)
        except Exception:
            pass


def say(text, show=True):
    """Speak something on her own (briefing, dictation on/off) and show it in the window."""
    if show:
        notify_ui("jarvis", text)
    pipe = _PIPE[0]
    if pipe is not None:
        pipe.speak_streaming(text)


def _ding():
    threading.Thread(target=reminders.play_sound, args=(DING,), daemon=True).start()


# ---------------------------------------------------------------- live identity / devices
_SPOTTER = [None]
settings.DEFAULTS.setdefault("mic_device", ("MIC_DEVICE", ""))
settings.DEFAULTS.setdefault("groq_tts_voice", ("GROQ_TTS_VOICE", "hannah"))
settings.DEFAULTS.setdefault("speaker_device", ("SPEAKER_DEVICE", ""))


def _apply_tts(pipe):
    """Kokoro voice + speed from identity (language follows the voice: bf_ = British, af_ = American)."""
    tts = getattr(pipe, "_tts", None)
    if tts is None:
        return
    v = identity.get("tts_voice") or "bf_emma"
    tts._voice = v
    tts._language_code = "b" if v.startswith("b") else "a"
    tts._speed = identity.speech_speed()


def _apply_identity(changed):
    """Called when Settings change the name, wake words, voice... (no restart needed)."""
    global ASSISTANT_NAME, APP_NAME, GREETING, WAKE_NAMES, NAME_PREFIX_RX, _END_RX
    ASSISTANT_NAME, APP_NAME, GREETING = identity.name(), identity.app_name(), identity.greeting()
    WAKE_NAMES = identity.wake_names()
    NAME_PREFIX_RX = identity.name_prefix_rx()
    _END_RX = _end_rx()
    pc_control._NAME_RX = NAME_PREFIX_RX
    if _SPOTTER[0] is not None:
        _SPOTTER[0].names = WAKE_NAMES
    if _PIPE[0] is not None:
        _apply_tts(_PIPE[0])
    _log.info(f"Identity updated: {sorted(changed)}")


identity.on_change(_apply_identity)
pc_control._NAME_RX = NAME_PREFIX_RX


def audio_devices():
    """[(index, name, max_in, max_out)] for the Settings window."""
    try:
        import sounddevice as sd
        return [(i, d["name"], d["max_input_channels"], d["max_output_channels"])
                for i, d in enumerate(sd.query_devices())]
    except Exception:
        return []


def apply_audio_devices():
    """Use the microphone / speaker chosen in Settings (by name; empty = system default)."""
    try:
        import sounddevice as sd
    except Exception:
        return
    want_in, want_out = settings.get("mic_device") or "", settings.get("speaker_device") or ""
    cur_in, cur_out = sd.default.device if isinstance(sd.default.device, (list, tuple)) else (None, None)
    for i, n, mi, mo in audio_devices():
        if want_in and n == want_in and mi > 0:
            cur_in = i
        if want_out and n == want_out and mo > 0:
            cur_out = i
    sd.default.device = (cur_in, cur_out)


permissions.ANNOUNCER[0] = lambda text: say(text, show=False)
_native.LISTENERS.append(lambda kind, text: notify_ui("agent", f"{kind}: {text}"))


# ---------------------------------------------------------------- dictation
DICTATION_TIMEOUT = float(os.environ.get("DICTATION_TIMEOUT", "60"))
_DICT_STOP_RX = _re.compile(
    r"^(?:ok(?:ay)?\s*)?(?:(?:stop|end|finish|cancel|exit|close|turn off|quit)(?: the)?(?: typing| dictation| dictating|"
    r" writing| voice typing)?(?: mode)?|that'?s all|done typing|i'?m done|band karo|بند کرو|بس کرو|بس)$", _re.I)


def _voice_punct(t):
    t = t.strip()
    for rx, r in ((r"\s*\b(?:new|next) paragraph\b[\s.,]*", "\n\n"), (r"\s*\b(?:new|next) line\b[\s.,]*", "\n"),
                  (r"\s*\bcomma\b", ","), (r"\s*\bfull stop\b", "."), (r"\s*\bquestion mark\b", "?"),
                  (r"\s*\bexclamation (?:mark|point)\b", "!")):
        t = _re.sub(rx, r, t, flags=_re.I)
    t = _re.sub(r"([,.?!])[ \t]*[,.]+", r"\1", t)          # Whisper's own punctuation + spoken one
    t = _re.sub(r"[ \t]+\n", "\n", t)
    return pc_control.plain(t)


class _TypeServer:
    """One long-lived type_helper.py --serve process (one portal session) for fast typing."""

    def __init__(self):
        self.p = None
        self.lock = threading.Lock()

    def _readline(self, timeout=15):
        import select
        r, _, _ = select.select([self.p.stdout], [], [], timeout)
        return self.p.stdout.readline() if r else ""

    def _ensure(self):
        if self.p is not None and self.p.poll() is None:
            return True
        try:
            self.p = subprocess.Popen(["/usr/bin/python3", pc_control.HELPER, "--serve"], stdin=subprocess.PIPE,
                                      stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, bufsize=1)
            if '"ok": true' in self._readline(30):
                return True
        except Exception:
            pass
        self.p = None
        return False

    def ensure(self):
        with self.lock:
            return self._ensure()

    def send(self, obj):
        with self.lock:
            for _ in range(2):
                if not self._ensure():
                    return False
                try:
                    self.p.stdin.write(json.dumps(obj) + "\n")
                    self.p.stdin.flush()
                    line = self._readline()
                except Exception:
                    line = ""
                if '"ok": true' in line:
                    return True
                if line:                          # helper answered "not ok": don't retry
                    return False
                try:
                    self.p.kill()
                except Exception:
                    pass
                self.p = None                     # helper died / hung: restart once
            return False

    def close(self):
        with self.lock:
            if self.p is not None and self.p.poll() is None:
                try:
                    self.p.stdin.write('{"op": "close"}\n')
                    self.p.stdin.flush()
                    self.p.wait(timeout=2)
                except Exception:
                    self.p.kill()
            self.p = None


class _Dictation:
    """'Start typing': every phrase you say is transcribed (Groq Whisper) and typed into the
    focused window, until 'stop typing' (or a minute of silence)."""

    def __init__(self):
        import queue
        self.on = False
        self.q = queue.Queue()
        self.last = ""
        self.space = False
        self.last_activity = 0.0
        self.typer = None
        threading.Thread(target=self._work, daemon=True, name="dictation").start()

    def start(self):
        if self.on:
            return "Dictation is already on. Say 'stop typing' to finish."
        if TEXT_ONLY or not WAKE_STATE["running"]:
            return "Dictation needs the microphone, so start Uziym with voice."
        if not pc_control._can_type():
            return ("I can't type yet: the keyboard permission isn't set up. Say 'type hello' once and click "
                    "Allow in the pop-up.")
        if not groq_llm.net_ok():
            return "Dictation needs internet for accurate speech recognition."
        self.on, self.last, self.space, self.space_before = True, "", False, False
        self.last_activity = time.time() + 6
        FOLLOW["pending"] = False
        self.typer = _TypeServer()
        threading.Thread(target=self.typer.ensure, daemon=True).start()   # open the portal session early
        notify_ui("dictation", "on")
        return "Dictation on. Click where you want the text, then speak. Say 'stop typing' when you're done."

    def stop(self, reason=""):
        if not self.on:
            return "Dictation is not on."
        self.on = False
        while not self.q.empty():
            try:
                self.q.get_nowait()
            except Exception:
                break
        if self.typer is not None:
            threading.Thread(target=self.typer.close, daemon=True).start()
            self.typer = None
        FOLLOW["pending"] = False
        notify_ui("dictation", "off")
        return f"Dictation stopped, {reason}." if reason else "Dictation off."

    def toggle(self):
        return self.stop() if self.on else self.start()

    def offer(self, pcm):
        self.last_activity = time.time()
        self.q.put(pcm)

    def check_idle(self, now):
        if self.on and not speaking() and self.q.empty() and now - self.last_activity > DICTATION_TIMEOUT:
            say(self.stop("no speech for a minute"))

    def _work(self):
        import numpy as np
        while True:
            pcm = self.q.get()
            if not self.on or _PIPE[0] is None:
                continue
            try:
                text, _conf = _PIPE[0]._stt.transcribe(pcm.astype(np.float32) / 32768.0, sample_rate=16000)
            except Exception as e:
                _log.warning(f"dictation STT failed: {e}")
                continue
            if self.on and text and text.strip():
                try:
                    self._handle(text.strip())
                except Exception as e:
                    _log.warning(f"dictation typing failed: {e}")

    def _keys(self, keys):
        return self.typer is not None and self.typer.send({"op": "keys", "keys": keys})

    def _type(self, text):
        if self.typer is None:
            return False
        if pc_control.is_latin(text):
            return self.typer.send({"op": "type", "text": text})
        pc_control.copy_text({"text": text})            # Urdu: clipboard + Ctrl+V
        time.sleep(0.5)
        return self._keys(["ctrl+v"])

    def _handle(self, text):
        low = _re.sub(r"[^\w\s'؀-ۿ]", "", NAME_PREFIX_RX.sub("", text).lower()).strip()
        if _DICT_STOP_RX.match(low):
            say(self.stop())
            return
        if _re.fullmatch(r"(?:new|next) line", low):
            self._keys(["Return"])
            self.space = False
            notify_ui("typed", "(new line)")
            return
        if _re.fullmatch(r"(?:new|next) paragraph", low):
            self._keys(["Return", "Return"])
            self.space = False
            notify_ui("typed", "(new paragraph)")
            return
        if _re.fullmatch(r"(?:delete|erase|remove|undo|scratch) (?:that|this|it|the last (?:part|sentence|line|bit))|"
                         r"scratch that|undo", low):
            if self.last:
                self._keys([f"BackSpace*{len(self.last)}"])
                notify_ui("typed", "(deleted the last part)")
                self.last, self.space = "", self.space_before
            return
        t = _voice_punct(text)
        if not t:
            return
        out = (" " if self.space and not t.startswith(("\n", ".", ",", "?", "!")) else "") + t
        if self._type(out):
            self.space_before = self.space
            self.last, self.space = out, not out.endswith("\n")
            notify_ui("typed", t)


DICT = _Dictation()


# ---------------------------------------------------------------- engine tools (dictation, voice)
def _dictation_tool(a):
    a = pc_control._args(a)
    act = str(a.get("action") or "start").lower()
    return DICT.stop() if act in ("stop", "off", "end") else DICT.start()


def _voice_tool(a):
    v = str(pc_control._args(a).get("voice") or "").lower()
    if v in ("groq", "new", "online", "natural", "orpheus", "hannah", "autumn", "diana"):
        settings.set("english_voice", "groq")
        return ("Okay, I'm using the new Groq voice for English now. If it isn't enabled in your Groq account "
                "yet, I'll keep using my usual voice and tell you.")
    if v in ("kokoro", "old", "offline", "normal", "default", "emma", "usual"):
        settings.set("english_voice", "kokoro")
        return "Okay, back to my usual voice."
    return "Say 'use the new voice' or 'use the old voice'."


ENGINE_TOOLS = {
    "dictation": (_dictation_tool, 'Dictation: type what the user says. Args: {"action": "start|stop"}'),
    "set_english_voice": (_voice_tool, 'English voice. Args: {"voice": "groq|kokoro"}'),
}


def _engine_direct(raw):
    t = _re.sub(r"[?!.]+$", "", raw.strip().lower()).strip()
    t = _re.sub(r"^(?:please|can you|could you)\s+", "", t)
    if _re.fullmatch(r"(?:start|begin|turn on|enable|switch on|open) (?:the )?(?:typing|dictation|dictating|"
                     r"voice typing)(?: mode)?|dictation(?: mode)?(?: on)?|type what i say|take (?:a )?dictation|"
                     r"voice typing(?: on)?|(?:let'?s|i want to) dictate|dictate", t):
        return "dictation", {"action": "start"}
    if _re.fullmatch(r"(?:stop|end|finish|turn off|cancel|disable|close) (?:the )?(?:typing|dictation|dictating|"
                     r"voice typing)(?: mode)?|dictation off", t):
        return "dictation", {"action": "stop"}
    if _re.fullmatch(r"(?:use|switch to|change to|try|turn on) (?:the |your )?(?:new|groq|online|natural|human|"
                     r"better|realistic) (?:english )?voice", t):
        return "set_english_voice", {"voice": "groq"}
    if _re.fullmatch(r"(?:use|switch to|change to|go back to|turn on) (?:the |your )?(?:old|offline|normal|default|"
                     r"usual|emma|kokoro|previous) (?:english )?voice", t):
        return "set_english_voice", {"voice": "kokoro"}
    if _re.fullmatch(r"(?:what(?:'s| is) the time|what time is it|tell me the time|(?:the )?time|current time)"
                     r"(?: now| right now| please)?", t):
        return "get_time", {}
    if _re.fullmatch(r"(?:what(?:'s| is) (?:the |today'?s )?date(?: today)?|what day is (?:it|today)|"
                     r"today'?s date|what(?:'s| is) today|which day is today)", t):
        return "get_date", {}
    return None


# ---------------------------------------------------------------- tool registry
_orig_registry = _btools.create_tools_registry
# Every tool's description is sent with every question, and Groq's free tier allows ~8,000
# tokens a minute, so tools that can't work here (no Google/Outlook login), can run code, or
# burn many calls (multi-agent, planner, research) are removed.
_DROP_TOOLS = ("multi_agent", "planner", "execute_code", "research", "outlook", "google_calendar",
               "google_email", "calendar_email", "pwd")


def _registry(*a, **kw):
    reg = _orig_registry(*a, **kw)
    for _name in _DROP_TOOLS:                      # need setup we don't have / risky / token-hungry
        reg.unregister(_name)
    reg.register("get_time", _get_time, 'Current time. Args: {"timezone": "Asia/Kolkata"} (omit for local time)')
    reg.register("get_date", _get_date, "Today's date. Args: {}")
    for _name, (_fn, _desc) in {**pc_control.TOOLS, **system_control.TOOLS, **reminders.TOOLS, **daily_info.TOOLS,
                                **lists_memory.TOOLS, **ENGINE_TOOLS}.items():
        reg.register(_name, _fn, _desc)           # lists_memory replaces jarvise's forgetful remember/recall
    return reg


_btools.create_tools_registry = _registry
jmain.create_tools_registry = _registry

# Simple phrases ("open firefox", "weather", "start typing") run their tool directly:
# instant, no Groq call (works offline too). jarvise's own "open *" routes were Windows-only.
from brain import router as _router  # noqa: E402

_orig_route = _router.CommandRouter.route


def match_direct(user_input):
    raw = NAME_PREFIX_RX.sub("", user_input.strip())
    return (_engine_direct(raw) or reminders.match_direct(raw) or lists_memory.match_direct(raw)
            or daily_info.match_direct(raw) or system_control.match_direct(raw) or pc_control.match_direct(user_input))


def _route(self, user_input):
    hit = match_direct(user_input)
    if hit:
        _log.info(f"Direct: {hit[0]} {hit[1]}")
        return _router.RouterResult(route_type=_router.RouteType.DIRECT_TOOL, tool_name=hit[0],
                                    tool_args=hit[1], confidence=1.0, execution_time_ms=0.0)
    res = _orig_route(self, user_input)
    if res.route_type == _router.RouteType.DIRECT_TOOL and res.tool_name == "filesystem" \
            and (res.tool_args or {}).get("action") == "open":
        return _router.RouterResult(route_type=_router.RouteType.LLM_AGENT)   # Windows-only route
    return res


_router.CommandRouter.route = _route

# Instant (no-AI) commands obey the same permission levels as the agent.
from agent.tools import level_for as _level_for, describe_call as _describe_call  # noqa: E402
_orig_exec_direct = _router.CommandRouter.execute_direct


def _execute_direct(self, result):
    args = result.tool_args or {}
    level = _level_for(result.tool_name or "", args)
    if level > permissions.AUTO and not permissions.request(
            f"run {_describe_call(result.tool_name, args)}", json.dumps(args, ensure_ascii=False), level):
        return permissions.DENIED
    return _orig_exec_direct(self, result)


_router.CommandRouter.execute_direct = _execute_direct


# ---------------------------------------------------------------- push-to-talk
class _PTT:
    """Shared controller; the patched KeyboardHandler registers its callbacks here."""
    def __init__(self):
        self.handler = None
        self.recording = False
        self.lock = threading.Lock()
        self.listeners = []          # GUI hooks: fn(event, source) for "listening"/"processing"

    def _emit(self, event, source=""):
        for fn in list(self.listeners):
            try:
                fn(event, source)
            except Exception:
                pass

    def press(self, source="enter"):
        with self.lock:
            if self.handler is None or self.recording:
                return False
            self.recording = True
        print(f"\n{CYAN}🎙  Listening ({source})… "
              f"{'press ENTER to stop' if source == 'enter' else 'stop talking to finish'}{RESET}",
              flush=True)
        self._emit("listening", source)
        cb = self.handler._on_press_callback
        pipe = getattr(cb, "__self__", None)          # the VoicePipeline instance
        if pipe is not None and hasattr(pipe, "stop_speaking"):
            try:
                pipe.stop_speaking()                  # don't record Jarvis's own voice
            except Exception:
                pass
        cb and cb()
        return True

    def release(self):
        with self.lock:
            if not self.recording:
                return
            self.recording = False
        print(f"{DIM}… processing{RESET}", flush=True)
        self._emit("processing")
        self.handler._on_release_callback and self.handler._on_release_callback()

    def cancel(self):
        """Stop recording WITHOUT transcribing (nobody spoke during a follow-up window)."""
        with self.lock:
            if not self.recording:
                return
            self.recording = False
        pipe = getattr(self.handler._on_press_callback, "__self__", None) if self.handler else None
        try:
            if pipe is not None:
                pipe._recorder.stop()
        except Exception:
            pass
        print(f"{DIM}(listening ended){RESET}", flush=True)
        self._emit("cancelled")


PTT = _PTT()


# ---------------------------------------------------------------- morning briefing at startup
def _maybe_briefing():
    try:
        if not settings.get_bool("briefing_on_start"):
            return
        now = _dt.now()
        if not (4 <= now.hour < 12):
            return
        f = HOME / "data" / "briefing.json"
        try:
            last = json.loads(f.read_text()).get("date")
        except Exception:
            last = None
        if last == str(now.date()):
            return
        f.parent.mkdir(exist_ok=True)
        f.write_text(json.dumps({"date": str(now.date())}))
        time.sleep(1.0)
        say(daily_info.briefing())
    except Exception as e:
        _log.warning(f"Morning briefing failed: {e}")


if not TEXT_ONLY:
    sys.modules.setdefault("keyboard", type(sys)("keyboard"))   # never import the root-only lib
    import voice.keyboard_handler as kh  # noqa: E402

    def _kh_start(self):
        PTT.handler = self
        names = " / ".join(f"“hey {n}”" for n in WAKE_NAMES + (
            ["jarvis"] if not WAKE_NAMES or os.environ.get("WAKE_HEY_JARVIS", "0") == "1" else []))
        print(f"{CYAN}Voice ready: press ENTER on an empty line to talk, ENTER again to stop."
              f"{' Or say ' + names + '.' if WAKE else ''}{RESET}")
        pipe = getattr(self._on_press_callback, "__self__", None)
        if pipe is not None:
            _PIPE[0] = pipe
            if GREETING and os.environ.get("GREET_ON_START", "1") == "1":
                pipe.speak_streaming(GREETING)
            threading.Thread(target=_maybe_briefing, daemon=True).start()

    def _kh_stop(self):
        PTT.handler = None

    kh.KeyboardHandler.start = _kh_start
    kh.KeyboardHandler.stop = _kh_stop
    import voice.pipeline as vp  # noqa: E402
    vp.KeyboardHandler = kh.KeyboardHandler

    # faster-whisper 1.2.x calls av.open(..., metadata_errors=...), which PyAV >= 15
    # removed -> "open() got an unexpected keyword argument 'metadata_errors'".
    try:
        import av as _av
        import faster_whisper.audio as _fwa
        _av_open = _av.open

        def _av_open_compat(*a, **kw):
            try:
                return _av_open(*a, **kw)
            except TypeError as e:
                if "metadata_errors" not in str(e):
                    raise
                kw.pop("metadata_errors", None)
                return _av_open(*a, **kw)

        _fwa.av.open = _av_open_compat
    except Exception:
        pass

    # Kokoro model location + espeak-ng fallback
    import voice.tts as vtts  # noqa: E402
    kdir = HOME / "models" / "kokoro"
    vtts.DEFAULT_MODEL_PATH = str(kdir / "kokoro-v1.0.int8.onnx")
    vtts.DEFAULT_VOICES_PATH = str(kdir / "voices-v1.0.bin")
    _orig_init = vp.VoicePipeline.__init__

    def _vp_init(self, *a, **kw):
        kw.setdefault("tts_voice", identity.get("tts_voice") or "bf_emma")
        _orig_init(self, *a, **kw)
        _apply_tts(self)
        if self._tts is None:
            print(f"{DIM}Kokoro TTS unavailable -> using espeak-ng{RESET}")
        reminders.SPEAKER[0] = self.speak_streaming          # reminders are spoken aloud

    vp.VoicePipeline.__init__ = _vp_init
    ESPEAK = shutil.which("espeak-ng") or shutil.which("espeak")

    import io as _io
    import soundfile as _sf
    import requests as _requests

    def _to_24k(a, sr):
        import numpy as np
        if a.ndim > 1:
            a = a.mean(axis=1)
        if sr != 24000:
            import librosa
            a = librosa.resample(a, orig_sr=sr, target_sr=24000)
        return a.astype(np.float32)

    # Urdu voice (Microsoft neural via edge-tts, online). ur-IN-GulNeural is far more
    # reliable than ur-PK-Uzma/Asad. Pitch/rate make it sound "cute".
    def _uv(key):                                   # live: Settings can change them
        return identity.get(key) or identity.FIELDS[key][1]
    MIXED_EN_VOICE = os.environ.get("URDU_ENGLISH_VOICE", "en-IN-NeerjaNeural")  # English words inside Urdu

    def _espeak_ur(text):
        if ESPEAK:
            subprocess.run([ESPEAK, "-v", "ur", "-s", "150", text],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def _espeak_audio(text, voice):
        """espeak-ng -> float32 @24 kHz (fallback for a single failed segment)."""
        out = subprocess.run([ESPEAK, "-v", voice, "-s", "150", "--stdout", text],
                             capture_output=True, timeout=30).stdout
        a, sr = _sf.read(_io.BytesIO(out), dtype="float32")
        return _to_24k(a, sr)

    _UR_DIGITS = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")
    _LATIN_RX = _re.compile(r"[A-Za-z][A-Za-z0-9'&.\- ]*[A-Za-z0-9]|[A-Za-z]")

    def _urdu_segments(text):
        """Split mixed text into (lang, chunk). The Urdu voice rejects Latin words,
        Western digits and symbols like + ( ) -> speak those parts in English."""
        text = _re.sub(r"[()\[\]{}\"“”*_#=<>|\\/~^`]", " ", text).replace("+", " plus ")
        segs, pos = [], 0
        for m in _LATIN_RX.finditer(text):
            if m.start() > pos:
                segs.append(("ur", text[pos:m.start()]))
            segs.append(("en", m.group(0)))
            pos = m.end()
        segs.append(("ur", text[pos:]))
        out = []
        for lang, chunk in segs:
            if lang == "ur":
                chunk = chunk.translate(_UR_DIGITS)
            chunk = _re.sub(r"\s+", " ", chunk).strip(" ،,")
            if _re.search(r"[\w؀-ۿ]", chunk):
                out.append((lang, chunk))
        return out

    def _speak_urdu(pipe, text, gen):
        """Urdu reply -> cute neural voice, English words in a matching English voice,
        3 retries per piece; only a piece that still fails falls back to espeak-ng."""
        URDU_VOICE, URDU_PITCH, URDU_RATE = _uv("urdu_voice"), _uv("urdu_pitch"), _uv("urdu_rate")
        if URDU_VOICE == "espeak" or not groq_llm.net_ok():
            return _espeak_ur(text)
        import asyncio
        import numpy as np
        try:
            import edge_tts
        except Exception:
            return _espeak_ur(text)

        async def _synth(chunk, voice):
            buf = bytearray()
            async for ch in edge_tts.Communicate(chunk, voice, pitch=URDU_PITCH,
                                                 rate=URDU_RATE).stream():
                if ch["type"] == "audio":
                    buf.extend(ch["data"])
            return bytes(buf)

        async def _one(chunk, voice):
            for attempt in range(3):
                try:
                    return await asyncio.wait_for(_synth(chunk, voice), timeout=8)
                except Exception as e:
                    _log.info(f"Urdu TTS attempt {attempt + 1} failed for {chunk!r}: {type(e).__name__}")
                    await asyncio.sleep(0.4 * (attempt + 1))
            return None

        segs = _urdu_segments(text)

        async def _all():   # synthesize all pieces in parallel
            return await asyncio.gather(*[_one(c, URDU_VOICE if lang == "ur" else MIXED_EN_VOICE)
                                          for lang, c in segs])

        mp3s = asyncio.run(_all())
        parts, gap = [], np.zeros(int(24000 * 0.08), dtype=np.float32)
        for (lang, chunk), mp3 in zip(segs, mp3s):
            audio = None
            if mp3:
                try:
                    a, sr = _sf.read(_io.BytesIO(mp3), dtype="float32")
                    audio = _to_24k(a, sr)
                except Exception:
                    audio = None
            if audio is None and ESPEAK:
                _log.warning(f"Urdu neural TTS failed for {chunk!r}; espeak for this part")
                try:
                    audio = _espeak_audio(chunk, "ur" if lang == "ur" else "en")
                except Exception:
                    audio = None
            if audio is not None:
                parts += [audio, gap]
        if parts and SPEECH["gen"] == gen:
            pipe._audio_output.play(np.concatenate(parts), wait=False)   # Enter can interrupt

    # ------------------------------------------------ English: sentence by sentence
    _SENT_SPLIT = _re.compile(r"(?<=[.!?])(?<!\d\.)\s+|\n+")

    def _sentences(text, max_len=250, merge_below=120):
        pieces = []
        for p in _SENT_SPLIT.split(text.strip()):
            p = (p or "").strip()
            while len(p) > max_len:                 # long sentence: cut at a comma or space
                cut = p.rfind(", ", 0, max_len)
                cut = cut + 1 if cut > 40 else p.rfind(" ", 0, max_len)
                cut = cut if cut > 0 else max_len
                pieces.append(p[:cut].strip())
                p = p[cut:].strip()
            if p:
                pieces.append(p)
        out = []
        for p in pieces:                            # merge short pieces (fewer synth calls)
            if out and len(out[-1]) + len(p) + 1 <= merge_below:
                out[-1] += " " + p
            else:
                out.append(p)
        return out

    # Groq's Orpheus English voice (ENGLISH_VOICE=groq). Needs the model's terms accepted once
    # in the Groq console; free tier ~10 requests/min and 100/day -> Kokoro is the fallback.
    GROQ_TTS_MODEL = os.environ.get("GROQ_TTS_MODEL", "canopylabs/orpheus-v1-english")
    GROQ_TTS_VOICE = os.environ.get("GROQ_TTS_VOICE", "hannah")
    _GTTS = {"off_until": 0.0, "told": ""}

    def _groq_tts(chunk):
        r = _requests.post("https://api.groq.com/openai/v1/audio/speech",
                           headers={"Authorization": f"Bearer {GROQ_KEY}"},
                           json={"model": GROQ_TTS_MODEL, "voice": settings.get("groq_tts_voice") or GROQ_TTS_VOICE,
                                 "input": chunk,
                                 "response_format": "wav"}, timeout=25)
        if r.status_code != 200:
            try:
                err = r.json().get("error", {})
            except Exception:
                err = {}
            raise RuntimeError(f"{r.status_code}|{err.get('code', '')}|{str(err.get('message', ''))[:200]}")
        a, sr = _sf.read(_io.BytesIO(r.content), dtype="float32")
        return _to_24k(a, sr)

    def _speak_groq(pipe, text, gen):
        """True if spoken with the Groq voice; False -> caller uses Kokoro."""
        if time.time() < _GTTS["off_until"]:
            return False
        from concurrent.futures import ThreadPoolExecutor
        chunks = _sentences(text, max_len=190, merge_below=190)
        with ThreadPoolExecutor(3) as ex:
            futs = [ex.submit(_groq_tts, c) for c in chunks]
            for i, f in enumerate(futs):
                try:
                    audio = f.result()
                except Exception as e:
                    code = str(e)
                    if "model_terms_required" in code:
                        _GTTS["off_until"] = time.time() + 3600
                        msg = ("The new Groq voice isn't enabled in your Groq account yet. Accept its terms once at "
                               "console.groq.com/playground?model=canopylabs/orpheus-v1-english - until then I use "
                               "my usual voice.")
                    elif code.startswith("429"):
                        _GTTS["off_until"] = time.time() + 120
                        msg = "The Groq voice limit is used up for now, so I'm using my usual voice for a while."
                    else:
                        _GTTS["off_until"] = time.time() + 60
                        msg = ""
                    _log.warning(f"Groq TTS failed: {code}")
                    if msg and _GTTS["told"] != msg:
                        _GTTS["told"] = msg
                        notify_ui("sys", msg)
                    if i == 0:
                        return False
                    for c in chunks[i:]:                   # finish the reply with Kokoro
                        if SPEECH["gen"] != gen or pipe._tts is None:
                            return True
                        a = pipe._tts.speak(c)
                        if len(a) and SPEECH["gen"] == gen:
                            pipe._audio_output.play(a, wait=False)
                    return True
                if SPEECH["gen"] != gen:
                    return True
                pipe._audio_output.play(audio, wait=False)
        return True

    def _speak_english(pipe, text, gen):
        if settings.get("english_voice") == "groq" and len(text) <= 600 and groq_llm.net_ok():
            if _speak_groq(pipe, text, gen):
                return
        if pipe._tts is None:
            if ESPEAK:
                subprocess.run([ESPEAK, "-v", "en-gb", "-s", "165", text],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return
        for chunk in _sentences(text):
            if SPEECH["gen"] != gen:
                return
            try:
                audio = pipe._tts.speak(chunk)
            except Exception as e:
                _log.error(f"TTS chunk error: {e}")
                continue
            if SPEECH["gen"] != gen:
                return
            if audio is not None and len(audio):
                pipe._audio_output.play(audio, wait=False)   # queued: plays while the next is made

    _SPEAK_LOCK = threading.Lock()

    def _speak(self, text):
        """Speak one reply in a tracked job so we know when Jarvis has finished talking."""
        if not text or not text.strip():
            return
        # reply to a spoken question (within the last minute) -> follow-up afterwards
        follow = FOLLOW["enabled"] and time.time() - FOLLOW["voice_turn"] < 60
        FOLLOW["voice_turn"] = 0.0
        SPEECH["pending"] += 1
        gen = SPEECH["gen"]

        def job():
            try:
                with _SPEAK_LOCK:
                    if SPEECH["gen"] != gen:
                        return
                    if _re.search(r"[؀-ۿ]", text):                 # Urdu/Arabic script
                        _speak_urdu(self, text, gen)
                    else:
                        _speak_english(self, text, gen)
            except Exception as e:
                _log.error(f"Speaking failed: {e}")
            finally:
                SPEECH["pending"] -= 1
                if follow and not DICT.on:
                    FOLLOW["pending"] = True

        threading.Thread(target=job, daemon=True).start()

    # mark spoken questions (for conversation mode); "thanks"/"that's all" ends it
    _orig_on_tr = vp.VoicePipeline.on_transcription

    def _on_transcription(self, callback):
        def wrapped(text, confidence):
            ended = bool(_END_RX.match((text or "").strip()))
            FOLLOW["voice_turn"] = 0.0 if ended else time.time()
            return callback(text, confidence)
        return _orig_on_tr(self, wrapped)

    vp.VoicePipeline.on_transcription = _on_transcription
    vp.VoicePipeline.speak_streaming = _speak

    # jarvise AudioOutput.stop() holds self._lock while stream.stop() waits for the
    # PortAudio callback - which itself needs self._lock -> deadlock whenever you
    # interrupt Jarvis mid-sentence. Release the lock before touching the stream.
    import voice.audio_output as _ao  # noqa: E402

    def _ao_stop(self):
        with self._lock:
            self._is_playing = False
            self._is_paused = False
            self._queue.clear()
            self._playback_position = 0
            stream, self._stream = self._stream, None
        if stream is not None:
            try:
                stream.abort()
                stream.close()
            except Exception:
                pass
        SPEECH["gen"] += 1                       # replies still being synthesized are dropped
        SPEECH["end"] = time.time()
        SPEECH["until"] = time.time() + 0.3

    _ao.AudioOutput.stop = _ao_stop

    # remember when Jarvis is talking so the wake word ignores its own voice
    _orig_play = _ao.AudioOutput.play

    def _ao_play(self, audio, wait=True):
        try:
            now = time.time()
            start = max(now, SPEECH["end"])              # queued audio plays after the current one
            SPEECH["end"] = start + len(audio) / 24000.0
            SPEECH["until"] = max(SPEECH["until"], SPEECH["end"] + 0.8)
            SPEECH_LOG.append((start, audio))
        except Exception:
            pass
        return _orig_play(self, audio, wait=wait)

    _ao.AudioOutput.play = _ao_play

    # ------------------------------------------------ STT via Groq Whisper (optional)
    # jarvise auto-picks local whisper "tiny" on CPU-only laptops: poor with accents,
    # and it hallucinates YouTube phrases on noise. Groq's whisper-large-v3-turbo is
    # far more accurate and supports Urdu. STT_ENGINE=local switches back to on-device.
    # Offline: local whisper is used automatically.
    import voice.stt as _stt

    STT_ENGINE = os.environ.get("STT_ENGINE", "groq").lower()
    STT_LANG = os.environ.get("STT_LANGUAGE", "auto").lower()          # auto | en | ur
    _HALLU = ("thank you", "thanks for watching", "see you in the next video", "subscribe",
              "bye", "you", "i'll see you next time", "please subscribe")
    _orig_transcribe = _stt.STTEngine.transcribe

    def _groq_stt(audio, sample_rate, lang):
        buf = _io.BytesIO()
        _sf.write(buf, audio, sample_rate, format="WAV", subtype="PCM_16")
        buf.seek(0)
        data = {"model": os.environ.get("STT_GROQ_MODEL", "whisper-large-v3-turbo"),
                "response_format": "verbose_json", "temperature": "0"}
        if lang:
            data["language"] = lang
        if lang == "ur":
            data["prompt"] = "یہ اردو میں گفتگو ہے۔"   # neutral hint: "this is an Urdu conversation" (Urdu script)
        elif lang in (None, "en"):
            data["prompt"] = f"Hey {ASSISTANT_NAME}."
        r = _requests.post("https://api.groq.com/openai/v1/audio/transcriptions",
                           headers={"Authorization": f"Bearer {GROQ_KEY}"},
                           files={"file": ("speech.wav", buf, "audio/wav")}, data=data, timeout=30)
        r.raise_for_status()
        return r.json()

    def _transcribe(self, audio_data, sample_rate=16000):
        if STT_ENGINE != "groq" or not groq_llm.net_ok():
            return _orig_transcribe(self, audio_data, sample_rate)
        try:
            lang = None if STT_LANG == "auto" else STT_LANG
            d = _groq_stt(audio_data, sample_rate, lang)
            # Urdu is often mis-detected as Arabic/Persian/Hindi -> redo as Urdu
            # ... and Urdu detected with the English hint comes back romanized -> redo too
            def _lp(x):
                return sum(s.get("avg_logprob", -9) for s in x.get("segments", []) or [{}]) \
                    / max(1, len(x.get("segments", [])))
            detected = str(d.get("language", "")).lower()
            if lang is None and detected in ("arabic", "persian", "hindi", "urdu"):
                d = _groq_stt(audio_data, sample_rate, "ur")
            elif lang is None and detected == "english" and _lp(d) < -0.7:
                # low-confidence "English" is often mis-detected Urdu: try both, keep best
                d_ur = _groq_stt(audio_data, sample_rate, "ur")
                if _lp(d_ur) > _lp(d):
                    d = d_ur
            segs = [s for s in d.get("segments", []) if s.get("no_speech_prob", 0) < 0.6]
            text = " ".join(s.get("text", "").strip() for s in segs).strip()
            text = NAME_PREFIX_RX.sub("", text).strip()
            plain = _re.sub(r"[^\w\s']", "", text).strip().lower()
            if not plain or plain in _HALLU:
                _log.info(f"Ignored non-speech / hallucination: {text!r}")
                return "", 0.0
            _log.info(f"Groq STT ({d.get('language')}): {text!r}")
            return text, 0.9
        except Exception as e:
            if isinstance(e, _requests.exceptions.ConnectionError):
                groq_llm.mark_offline()
            _log.warning(f"Groq STT failed ({e}); using local whisper")
            return _orig_transcribe(self, audio_data, sample_rate)

    _stt.STTEngine.transcribe = _transcribe


_real_input = builtins.input


def _input(prompt=""):
    while True:
        try:
            s = _real_input(prompt)
        except EOFError:               # stdin closed: jarvise would loop forever
            raise KeyboardInterrupt
        if prompt.strip() == "You:" and PTT.handler is not None and not s.strip():
            if PTT.recording:
                PTT.release()
            else:
                PTT.press("enter")
            continue
        return s


builtins.input = _input


# ---------------------------------------------------------------- wake word / mic stream
def _wake_loop():
    try:
        import numpy as np
        import sounddevice as sd
        import webrtcvad
        from openwakeword.model import Model
    except Exception as e:  # pragma: no cover
        print(f"Wake word disabled ({e})")
        return
    name = os.environ.get("WAKE_WORD_MODEL", "hey_jarvis")
    thresh = float(os.environ.get("WAKE_WORD_THRESHOLD", "0.5"))
    silence_s = float(os.environ.get("WAKE_SILENCE_SECONDS", "1.2"))
    max_s = float(os.environ.get("WAKE_MAX_SECONDS", "10"))
    try:
        model = Model(wakeword_models=[name], inference_framework="onnx")
    except Exception as e:
        print(f"Wake word disabled: could not load '{name}' ({e})")
        return
    vad = webrtcvad.Vad(2)
    CH = 1280  # 80 ms @ 16 kHz
    state = {"armed_at": 0.0, "last_voice": 0.0, "cooldown": 0.0, "noise": 0.02, "heard": False,
             "wait": 5.0, "ignore_until": 0.0}
    _ARM["state"] = state
    debug = os.environ.get("WAKE_DEBUG", "0") == "1"
    spotter = None
    if WAKE_NAMES:
        try:
            spotter = _NameSpotter(WAKE_NAMES, state, debug)
            _SPOTTER[0] = spotter
        except Exception as e:
            print(f"“Hey {WAKE_NAMES[0]}” disabled ({e}); “hey jarvis” still works", flush=True)
    while PTT.handler is None:
        time.sleep(0.2)
    try:
        _wake_stream(sd, np, vad, model, CH, state, thresh, silence_s, max_s, debug, spotter)
    except Exception as e:
        WAKE_STATE["running"] = False
        print(f"\n⚠️  Wake word stopped: {type(e).__name__}: {e}  (Enter push-to-talk still works)",
              flush=True)


def arm_listening(source):
    """Start listening like after the wake word: ding, then stop when you stop talking."""
    _ding()
    if PTT.press(source):
        st = _ARM.get("state")
        if st is not None:
            now = time.time()
            st.update(armed_at=now + 0.35, last_voice=now + 0.35, heard=False, ignore_until=now + 0.35,
                      wait=float(os.environ.get("WAKE_WAIT_SECONDS", "5")))
        return True
    return False


class _NameSpotter:
    """'Hey Fatima' detection: short spoken phrases are transcribed LOCALLY (faster-whisper
    tiny.en, nothing leaves the laptop); if a phrase STARTS with the name she wakes.
    'Hey Fatima, what time is it?' in one breath is answered directly."""
    FILLERS = {"hey", "hi", "hello", "ok", "okay", "ay", "ae", "a", "oh", "yo", "hay", "he", "hei"}

    def __init__(self, names, state, debug=False):
        import queue
        from faster_whisper import WhisperModel
        self.names, self.state, self.debug = names, state, debug
        self.model = WhisperModel(os.environ.get("NAME_WAKE_MODEL", "tiny.en"), device="cpu",
                                  compute_type="int8", cpu_threads=2)
        self.q = queue.Queue(maxsize=2)
        threading.Thread(target=self._run, daemon=True, name="name-spotter").start()

    def offer(self, pcm_int16):
        try:
            self.q.put_nowait(pcm_int16)
        except Exception:
            pass                                   # busy: skip this phrase

    @staticmethod
    def _skeleton(word):
        """Consonant pattern with similar sounds merged: fatima / fotima / fodama / fatma -> 'FTM'.
        The small offline recognizer often gets the vowels (and t/d) of a name wrong."""
        w = word.lower().replace("ph", "f").replace("th", "t")
        w = _re.sub(r"h$", "", w)
        cls = {"t": "T", "d": "T", "p": "P", "b": "P", "k": "K", "g": "K", "c": "K", "q": "K", "f": "F",
               "v": "F", "s": "S", "z": "S", "m": "M", "n": "N", "l": "L", "r": "R", "j": "J", "x": "KS"}
        out = "".join(cls.get(ch, "") for ch in w)
        return _re.sub(r"(.)\1+", r"\1", out)            # "mm" -> "M"

    def _is_name(self, w):
        import difflib
        for n in self.names:
            if difflib.SequenceMatcher(None, w, n).ratio() >= 0.75:
                return True
            sk = self._skeleton(n)
            if len(sk) >= 2 and self._skeleton(w) == sk and abs(len(w) - len(n)) <= 2:
                return True
        return False

    def _name_at_start(self, text):
        words = _re.findall(r"[A-Za-z']+", text.lower())
        for i, w in enumerate(words[:3]):
            if w in self.FILLERS:
                continue
            if self._is_name(w):
                return i, words
            return None, words                     # first real word isn't the name
        return None, words

    def _run(self):
        import numpy as np
        while True:
            pcm = self.q.get()
            if PTT.recording or speaking() or not WAKE_STATE["enabled"] or DICT.on:
                continue
            audio = pcm.astype(np.float32) / 32768.0
            try:
                segs, _ = self.model.transcribe(audio, language="en", beam_size=1,
                                                condition_on_previous_text=False, vad_filter=False)
                text = " ".join(s.text for s in segs).strip()
            except Exception:
                continue
            idx, words = self._name_at_start(text)
            if self.debug:
                print(f"{DIM}[name] heard {text!r} -> {'WAKE' if idx is not None else 'no'}{RESET}", flush=True)
            if idx is None or PTT.recording or speaking() or DICT.on:
                continue
            rest = words[idx + 1:]
            if len(rest) >= 2:
                self._one_breath(audio)
            else:
                arm_listening(f"hey {self.names[0]}")

    def _one_breath(self, audio):
        """Name + command in one phrase: transcribe it properly (Groq/accurate) and answer."""
        pipe = getattr(PTT.handler._on_press_callback, "__self__", None) if PTT.handler else None
        if pipe is None or not getattr(pipe, "_on_transcription", None):
            return arm_listening(f"hey {self.names[0]}")
        print(f"\n{CYAN}🎙  Heard “hey {self.names[0]}” + command{RESET}", flush=True)
        PTT._emit("processing")
        text, conf = pipe._stt.transcribe(audio, sample_rate=16000)     # Groq STT (patched)
        text = NAME_PREFIX_RX.sub("", text or "").strip()
        if text:
            threading.Thread(target=pipe._on_transcription, args=(text, conf or 0.9), daemon=True).start()
        else:
            PTT._emit("cancelled")


def _wake_stream(sd, np, vad, model, CH, state, thresh, silence_s, max_s, debug, spotter=None):
    from collections import deque as _deque
    dict_pause = max(6, int(float(os.environ.get("DICTATION_PAUSE_SECONDS", "0.9")) / 0.08))
    with sd.InputStream(samplerate=16000, channels=1, dtype="int16", blocksize=CH) as st:
        WAKE_STATE["running"] = True
        words = ([f"“hey {spotter.names[0]}”"] if spotter else []) + \
            (["“hey jarvis”"] if not spotter or os.environ.get("WAKE_HEY_JARVIS", "0") == "1" else [])
        print(f"{DIM}👂 Wake word listening ({' + '.join(words)}){RESET}", flush=True)
        last_dbg = 0.0
        pre, seg, seg_quiet = _deque(maxlen=4), None, 0     # phrase segmenter for the name spotter
        dseg, dquiet, dvoiced = None, 0, 0                  # phrase segmenter for dictation
        while True:
            pcm, _ = st.read(CH)
            pcm = pcm[:, 0]
            now = time.time()
            rms = float(np.sqrt(np.mean((pcm / 32768.0) ** 2)))
            LEVEL["rms"] = rms
            # "talking" = VAD says speech AND clearly louder than the room noise
            b = pcm.tobytes()
            voiced = any(vad.is_speech(b[i:i + 640], 16000) for i in range(0, len(b) - 639, 640))
            loud = rms > max(0.01, 2.5 * state["noise"])
            speechy = loud and voiced
            # room-noise level: only from quiet, non-speech moments - NOT from her own voice
            # (that made the threshold so high right after she spoke that "Hey Fatima" was missed)
            if not voiced and not speaking() and not PTT.recording:
                state["noise"] = min(0.05, 0.96 * state["noise"] + 0.04 * rms)
            # ---- dictation: every phrase is typed (no wake word needed)
            if DICT.on and not PTT.recording:
                seg = None
                if speaking():                       # never type her own voice
                    dseg = None
                    continue
                if dseg is None:
                    if speechy:
                        dseg, dquiet, dvoiced = list(pre) + [pcm.copy()], 0, 1
                    else:
                        pre.append(pcm.copy())
                        DICT.check_idle(now)
                else:
                    dseg.append(pcm.copy())
                    dquiet = 0 if speechy else dquiet + 1
                    dvoiced += 1 if speechy else 0
                    if dquiet >= dict_pause or len(dseg) >= 190:       # ~0.9 s pause or 15 s max
                        if dvoiced >= 4:
                            DICT.offer(np.concatenate(dseg))
                        dseg = None
                        pre.clear()
                continue
            dseg = None
            if PTT.recording and state["armed_at"]:
                seg = None
                if now < state.get("ignore_until", 0):
                    continue                         # skip the wake "ding"
                if speechy:
                    state["last_voice"] = now
                    state["heard"] = True
                done = False
                if not state["heard"] and now - state["armed_at"] > state["wait"]:
                    PTT.cancel()                     # nobody spoke: drop it, no transcription
                    done = True
                elif state["heard"] and now - state["last_voice"] > silence_s:
                    PTT.release()                    # finished speaking -> transcribe
                    done = True
                elif now - state["armed_at"] > max_s:
                    PTT.release()
                    done = True
                if done:
                    state["armed_at"] = 0.0
                    state["cooldown"] = now + 2.0
                    model.reset()
                continue
            # conversation mode: Jarvis just finished answering a spoken question
            if FOLLOW["pending"] and not PTT.recording and not speaking():
                FOLLOW["pending"] = False
                if FOLLOW["enabled"] and PTT.press("follow-up"):
                    state.update(armed_at=now, last_voice=now, heard=False,
                                 wait=float(os.environ.get("FOLLOWUP_SECONDS", "6")))
                continue
            if not WAKE_STATE["enabled"]:
                continue
            # cut idle speech into short phrases for the "Hey <name>" spotter
            if spotter is not None:
                if PTT.recording or speaking() or now < state["cooldown"]:
                    seg = None
                elif seg is None:
                    if speechy:
                        seg, seg_quiet = list(pre) + [pcm.copy()], 0
                    else:
                        pre.append(pcm.copy())
                else:
                    seg.append(pcm.copy())
                    seg_quiet = 0 if speechy else seg_quiet + 1
                    if seg_quiet >= 7 or len(seg) >= 56:          # ~0.56 s pause or 4.5 s max
                        if len(seg) >= 8:
                            spotter.offer(np.concatenate(seg))
                        seg = None
                        pre.clear()
            if spotter is not None and os.environ.get("WAKE_HEY_JARVIS", "0") != "1":
                continue          # "hey jarvis" model off: it also fires on "hey fatima"
            scores = model.predict(pcm)
            top = max(scores.values())
            if debug and top >= 0.1 and now - last_dbg > 0.3:
                print(f"{DIM}[wake] score {top:.2f} (need {thresh}), mic rms {rms:.3f}{RESET}", flush=True)
                last_dbg = now
            if now > state["cooldown"] and not speaking() and top >= thresh:
                if PTT.press("wake word"):
                    # wait up to WAKE_WAIT_SECONDS for you to start speaking after "Hey Jarvis"
                    state.update(armed_at=now, last_voice=now, heard=False,
                                 wait=float(os.environ.get("WAKE_WAIT_SECONDS", "5")))
                model.reset()


# The mic stream always runs in voice mode (it also powers conversation mode, dictation and
# the hotkey's auto-stop); WAKE_STATE["enabled"] decides whether "Hey Fatima" is listened for.
WAKE_STATE["enabled"] = WAKE
if not TEXT_ONLY:
    apply_audio_devices()
    threading.Thread(target=_wake_loop, daemon=True).start()


# ---------------------------------------------------------------- hotkey / control socket
CONTROL_SOCK = HOME / "data" / "jarvis.sock"


def hotkey_talk():
    """Super+J: talk (stops by itself when you stop talking); while she speaks: stop her;
    while dictating: stop dictation."""
    pipe = _PIPE[0]
    if pipe is None:
        return "not ready"
    if DICT.on:
        say(DICT.stop())
        return "dictation off"
    if SPEECH["pending"] > 0 or time.time() < SPEECH["end"]:
        pipe.stop_speaking()
        return "stopped speaking"
    if PTT.recording:
        PTT.release()
        return "processing"
    return "listening" if arm_listening("hotkey") else "busy"


def hotkey_dictate():
    if _PIPE[0] is None:
        return "not ready"
    msg = DICT.toggle()
    say(msg)
    return "dictation " + ("on" if DICT.on else "off")


def stop_all():
    if DICT.on:
        DICT.stop()
    if _PIPE[0] is not None:
        _PIPE[0].stop_speaking()
    PTT.cancel()
    return "stopped"


CONTROL_HANDLERS = {"talk": hotkey_talk, "dictate": hotkey_dictate, "stop": stop_all,
                    "ping": lambda: "pong"}


def start_control_server():
    """Local socket (data/jarvis.sock, only your user can use it) for hotkey.py."""
    import socket as _socket
    try:
        CONTROL_SOCK.unlink()
    except FileNotFoundError:
        pass
    except OSError:
        return
    srv = _socket.socket(_socket.AF_UNIX, _socket.SOCK_STREAM)
    old = os.umask(0o077)                      # socket file readable by you only
    try:
        srv.bind(str(CONTROL_SOCK))
        srv.listen(4)
    except OSError as e:
        os.umask(old)
        _log.warning(f"Control socket unavailable: {e}")
        return
    os.umask(old)

    def serve():
        while True:
            try:
                conn, _ = srv.accept()
            except OSError:
                return
            with conn:
                try:
                    conn.settimeout(2)
                    cmd = conn.recv(64).decode("utf-8", "ignore").strip().lower()
                    fn = CONTROL_HANDLERS.get(cmd)
                    out = fn() if fn else "unknown command"
                    conn.sendall(str(out).encode())
                except Exception as e:
                    try:
                        conn.sendall(f"error: {e}".encode())
                    except Exception:
                        pass

    threading.Thread(target=serve, daemon=True, name="control").start()


def start_background():
    """Things only the ONE running Uziym (the instance-lock holder) should do."""
    reminders.start()
    daily_info.start_prayer_alerts()
    pc_control.start_battery_monitor()
    start_control_server()


# ---------------------------------------------------------------- single instance
_LOCK_FD = [None]


def acquire_instance_lock():
    """Only one Jarvis may listen at a time (autostart + a manual start would double-answer)."""
    if os.environ.get("JARVIS_ALLOW_MULTI") == "1":
        return True
    import fcntl
    (HOME / "data").mkdir(exist_ok=True)
    fd = open(HOME / "data" / "jarvis.lock", "w")
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        fd.close()
        return False
    fd.write(str(os.getpid()))
    fd.flush()
    _LOCK_FD[0] = fd
    return True


if __name__ == "__main__":
    if not acquire_instance_lock():
        sys.exit("Jarvis is already running (maybe started at login). Close it first, "
                 "or find it in the dock / Alt+Tab.")
    start_background()
    print(f"{DIM}Provider: Groq | model: {GROQ_MODEL} (backup: {groq_llm.backup_model() or 'off'}) | "
          f"key: loaded (hidden){RESET}")
    jmain.main()
