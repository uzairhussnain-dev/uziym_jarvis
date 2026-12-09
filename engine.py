"""
engine.py — Uziym's voice assistant engine (Windows + Linux), without the jarvise package.

  config / key      paths.py (defaults.conf + the user's jarvis.conf; key from the private store)
  thinking          router (instant phrases)  ->  agent/ (Groq native tool calling, backup model)
  tools             pc_control, system_control, daily_info, reminders, lists_memory + engine tools
  listening         ONE microphone stream: "Hey <name>" (local faster-whisper tiny.en), push-to-talk /
                    hotkey recording, conversation-mode follow-ups, dictation
  speaking          Kokoro (offline) / Groq Orpheus (online) for English, Microsoft neural for Urdu
  safety            permissions.py levels for every tool call and instant command
  one instance      lock file + local control channel (hotkeys, "show window" from a 2nd launch)

The window (jarvis_gui.py) uses this module; `python engine.py` is a terminal version.
"""
import json
import os
import re
import subprocess
import sys
import threading
import time
from collections import deque
from datetime import datetime

import paths

paths.load_config()
_k = paths.get_key()
if _k:
    os.environ["GROQ_API_KEY"] = _k

import logging  # noqa: E402

import agent as native_agent  # noqa: E402
import daily_info  # noqa: E402
import groq_llm  # noqa: E402
import identity  # noqa: E402
import lists_memory  # noqa: E402
import pc_control  # noqa: E402
import permissions  # noqa: E402
import reminders  # noqa: E402
import settings  # noqa: E402
import system_control  # noqa: E402

WIN = paths.IS_WINDOWS
if WIN:
    import win_platform as W  # noqa: E402

DATA = paths.DATA_DIR
LOG_FILE = paths.data("uziym.log")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s",
                    handlers=[logging.FileHandler(LOG_FILE, encoding="utf-8")])
log = logging.getLogger("uziym")
_r = re

GROQ_KEY = os.environ.get("GROQ_API_KEY", "").strip()
GROQ_MODEL = os.environ.get("GROQ_MODEL", "qwen/qwen3.8-27b").strip()
ASSISTANT_NAME, APP_NAME, GREETING = identity.name(), identity.app_name(), identity.greeting()
WAKE_NAMES = identity.wake_names()
NAME_PREFIX_RX = identity.name_prefix_rx()
SAMPLE_RATE = 24000

# ---------------------------------------------------------------- shared state (the window reads these)
SPEECH = {"until": 0.0, "pending": 0, "end": 0.0, "gen": 0}
SPEECH_LOG = deque(maxlen=60)
FOLLOW = {"enabled": settings.get_bool("conversation_mode"), "voice_turn": 0.0, "pending": False}
WAKE_STATE = {"enabled": settings.get_bool("wake_word"), "running": False}
LEVEL = {"rms": 0.0}
UI_LISTENERS = []
CONTROL_HANDLERS = {}
_ARM = {"state": None}
_SPOTTER = [None]
VOICE = [None]          # the Voice object once ready


def _end_rx():
    names = "|".join(_r.escape(n) for n in WAKE_NAMES + ["jarvis"])
    return _r.compile(rf"^(?:ok(?:ay)?,?\s*)?(?:thanks?(?: you)?|thank you|that'?s all|that is all|"
                      rf"bye|goodbye|stop|nothing|no thanks|never ?mind|shukriya|شکریہ|بس|خدا حافظ|اللہ حافظ)"
                      rf"[\s.!,]*(?:{names})?[\s.!]*$", _r.I)


_END_RX = _end_rx()


def speaking():
    return SPEECH["pending"] > 0 or time.time() < SPEECH["until"]


def speech_level():
    now = time.time()
    for start, audio in reversed(SPEECH_LOG):
        if start <= now < start + len(audio) / SAMPLE_RATE:
            i = int((now - start) * SAMPLE_RATE)
            seg = audio[i:i + 1200]
            if len(seg):
                return float((seg.astype("float32") ** 2).mean() ** 0.5)
    return 0.0


def notify_ui(kind, text):
    if kind in ("sys", "jarvis", "agent"):
        log.info(f"[{kind}] {text}")
    for fn in list(UI_LISTENERS):
        try:
            fn(kind, text)
        except Exception:
            pass


def say(text, show=True):
    if show:
        notify_ui("jarvis", text)
    if VOICE[0] is not None:
        VOICE[0].speak(text)


def _ding():
    threading.Thread(target=reminders.play_sound, args=("/usr/share/sounds/freedesktop/stereo/bell.oga",),
                     daemon=True).start()


def _apply_identity(changed):
    global ASSISTANT_NAME, APP_NAME, GREETING, WAKE_NAMES, NAME_PREFIX_RX, _END_RX
    ASSISTANT_NAME, APP_NAME, GREETING = identity.name(), identity.app_name(), identity.greeting()
    WAKE_NAMES = identity.wake_names()
    NAME_PREFIX_RX = identity.name_prefix_rx()
    _END_RX = _end_rx()
    pc_control._NAME_RX = NAME_PREFIX_RX
    if _SPOTTER[0] is not None:
        _SPOTTER[0].names = WAKE_NAMES


identity.on_change(_apply_identity)
pc_control._NAME_RX = NAME_PREFIX_RX
permissions.ANNOUNCER[0] = lambda text: say(text, show=False)
native_agent.LISTENERS.append(lambda kind, text: notify_ui("agent", f"{kind}: {text}"))


# ---------------------------------------------------------------- audio devices
def audio_devices():
    try:
        import sounddevice as sd
        return [(i, d["name"], d["max_input_channels"], d["max_output_channels"])
                for i, d in enumerate(sd.query_devices())]
    except Exception:
        return []


def apply_audio_devices():
    try:
        import sounddevice as sd
    except Exception:
        return
    want_in, want_out = settings.get("mic_device") or "", settings.get("speaker_device") or ""
    dev = sd.default.device
    cur_in, cur_out = (dev[0], dev[1]) if isinstance(dev, (list, tuple)) or hasattr(dev, "__getitem__") \
        else (None, None)
    for i, n, mi, mo in audio_devices():
        if want_in and n == want_in and mi > 0:
            cur_in = i
        if want_out and n == want_out and mo > 0:
            cur_out = i
    sd.default.device = (cur_in, cur_out)


settings.DEFAULTS.setdefault("mic_device", ("MIC_DEVICE", ""))
settings.DEFAULTS.setdefault("speaker_device", ("SPEAKER_DEVICE", ""))
settings.DEFAULTS.setdefault("groq_tts_voice", ("GROQ_TTS_VOICE", "hannah"))


# ================================================================ tools
def _get_time(args=None):
    from zoneinfo import ZoneInfo, available_timezones
    args = args if isinstance(args, dict) else {}
    q = str(args.get("timezone") or args.get("city") or args.get("country") or "").strip()
    alias = {"india": "Asia/Kolkata", "pakistan": "Asia/Karachi", "uk": "Europe/London", "england": "Europe/London",
             "usa": "America/New_York", "us": "America/New_York", "uae": "Asia/Dubai", "dubai": "Asia/Dubai",
             "saudi arabia": "Asia/Riyadh", "japan": "Asia/Tokyo", "china": "Asia/Shanghai", "utc": "UTC",
             "germany": "Europe/Berlin", "france": "Europe/Paris", "australia": "Australia/Sydney",
             "canada": "America/Toronto", "turkey": "Europe/Istanbul", "bangladesh": "Asia/Dhaka"}
    tz = None
    if q:
        tz = alias.get(q.lower())
        if not tz:
            key = q.lower().replace(" ", "_")
            tz = next((t for t in sorted(available_timezones()) if t.lower() == key or
                       t.lower().split("/")[-1] == key), None)
        if not tz:
            return f"I don't know the timezone of {q}."
    now = datetime.now(ZoneInfo(tz)) if tz else datetime.now()
    clock = now.strftime("%I:%M %p").lstrip("0")
    day = f"{now.strftime('%A')}, {now.day} {now.strftime('%B')}"
    return f"In {tz.split('/')[-1].replace('_', ' ')} it's {clock} on {day}." if tz else f"It's {clock} on {day}."


def _get_date(args=None):
    now = datetime.now()
    return f"Today is {now.strftime('%A')}, {now.day} {now.strftime('%B %Y')}."


def _web_search(args):
    q = str((args or {}).get("query") or "").strip() if isinstance(args, dict) else str(args)
    if not q:
        return "What should I search for?"
    try:
        from ddgs import DDGS
    except Exception:
        try:
            from duckduckgo_search import DDGS
        except Exception:
            return "Web search isn't available (the ddgs package is missing)."
    try:
        rows = list(DDGS().text(q, max_results=5))
    except Exception as e:
        return f"Web search failed: {e}"
    return "\n".join(f"- {r.get('title')}: {r.get('body', '')[:200]} ({r.get('href')})" for r in rows) or "No results."


def _dictation_tool(a):
    a = a if isinstance(a, dict) else {}
    return DICT.stop() if str(a.get("action", "start")).lower() in ("stop", "off", "end") else DICT.start()


def _voice_tool(a):
    v = str((a or {}).get("voice") or "").lower() if isinstance(a, dict) else str(a)
    if v in ("groq", "new", "online", "natural", "orpheus"):
        settings.set("english_voice", "groq")
        return "Okay, I'm using the Groq voice for English now (if your Groq account allows it)."
    if v in ("kokoro", "old", "offline", "normal", "default", "usual"):
        settings.set("english_voice", "kokoro")
        return "Okay, back to my usual voice."
    return "Say 'use the new voice' or 'use the old voice'."


class Registry:
    """{name: {"func", "desc"}} - the shape agent/tools.build() reads."""

    def __init__(self):
        self.tools = {}

    def register(self, name, func, desc):
        self.tools[name] = {"func": func, "desc": desc}

    def execute(self, name, args):
        return str(self.tools[name]["func"](args or {}))


def build_registry():
    reg = Registry()
    reg.register("get_time", _get_time, 'Current time. Args: {"timezone": "Asia/Kolkata"} (omit for local time)')
    reg.register("get_date", _get_date, "Today's date. Args: {}")
    reg.register("web_search", _web_search, 'Search the web for current information. Args: {"query": "..."}')
    reg.register("dictation", _dictation_tool, 'Dictation: type what the user says. Args: {"action": "start|stop"}')
    reg.register("set_english_voice", _voice_tool, 'English voice. Args: {"voice": "groq|kokoro"}')
    for mod in (pc_control, system_control, reminders, daily_info, lists_memory):
        for name, (fn, desc) in mod.TOOLS.items():
            reg.register(name, fn, desc)
    return reg


def _engine_direct(raw):
    t = _r.sub(r"[?!.]+$", "", raw.strip().lower()).strip()
    t = _r.sub(r"^(?:please|can you|could you)\s+", "", t)
    if _r.fullmatch(r"(?:start|begin|turn on|enable|switch on|open) (?:the )?(?:typing|dictation|dictating|"
                    r"voice typing)(?: mode)?|dictation(?: mode)?(?: on)?|type what i say|take (?:a )?dictation|"
                    r"voice typing(?: on)?|(?:let'?s|i want to) dictate|dictate", t):
        return "dictation", {"action": "start"}
    if _r.fullmatch(r"(?:stop|end|finish|turn off|cancel|disable|close) (?:the )?(?:typing|dictation|dictating|"
                    r"voice typing)(?: mode)?|dictation off", t):
        return "dictation", {"action": "stop"}
    if _r.fullmatch(r"(?:use|switch to|change to|try|turn on) (?:the |your )?(?:new|groq|online|natural|human|"
                    r"better|realistic) (?:english )?voice", t):
        return "set_english_voice", {"voice": "groq"}
    if _r.fullmatch(r"(?:use|switch to|change to|go back to|turn on) (?:the |your )?(?:old|offline|normal|default|"
                    r"usual|emma|kokoro|previous) (?:english )?voice", t):
        return "set_english_voice", {"voice": "kokoro"}
    if _r.fullmatch(r"(?:what(?:'s| is) the time|what time is it|tell me the time|(?:the )?time|current time)"
                    r"(?: now| right now| please)?", t):
        return "get_time", {}
    if _r.fullmatch(r"(?:what(?:'s| is) (?:the |today'?s )?date(?: today)?|what day is (?:it|today)|"
                    r"today'?s date|what(?:'s| is) today|which day is today)", t):
        return "get_date", {}
    return None


def match_direct(text):
    raw = NAME_PREFIX_RX.sub("", text.strip())
    return (_engine_direct(raw) or reminders.match_direct(raw) or lists_memory.match_direct(raw)
            or daily_info.match_direct(raw) or system_control.match_direct(raw) or pc_control.match_direct(text))


def context_lines():
    now = datetime.now().astimezone()
    extra = [f"Current local date and time: {now.strftime('%A %d %B %Y, %I:%M %p')}."
             + (f" The user lives in {os.environ['CITY']}." if os.environ.get("CITY") else "")]
    mb = lists_memory.prompt_block()
    if mb:
        extra.append(mb)
    return extra


def system_prompt():
    return "\n\n".join([identity.persona_prompt(), identity.style_prompt(), *context_lines()])


QUICK = {"hello": "Hello! How can I help?", "hi": "Hi there! What can I do for you?", "thanks": "You're welcome!",
         "thank you": "You're welcome!", "bye": "Goodbye!", "goodbye": "Goodbye!", "ok": "Got it.", "okay": "Got it."}


class Brain:
    """Instant phrases -> tool (with permission check); everything else -> the agent."""

    def __init__(self):
        from agent.tools import describe_call, level_for
        self._level_for, self._describe = level_for, describe_call
        self.registry = build_registry()
        self.agent = native_agent.Agent(self.registry, system_prompt, log)

    def answer(self, text):
        t = text.strip()
        low = t.lower().rstrip(".!?,")
        if low in QUICK:
            return QUICK[low]
        hit = match_direct(t)
        if hit:
            name, args = hit
            log.info(f"direct: {name} {args}")
            level = self._level_for(name, args)
            if level > permissions.AUTO and not permissions.request(
                    f"run {self._describe(name, args)}", json.dumps(args, ensure_ascii=False), level):
                return permissions.DENIED
            try:
                return self.registry.execute(name, args)
            except Exception as e:
                log.exception("tool failed")
                return f"Sorry, {name} failed: {e}"
        return self.agent.run(t)


# ================================================================ voice output
class AudioOut:
    """Plays float32 mono 24 kHz chunks one after another; stop() cuts everything at once."""

    def __init__(self):
        import queue
        self.q = queue.Queue()
        self.stop_flag = threading.Event()
        threading.Thread(target=self._run, daemon=True, name="audio-out").start()

    def play(self, audio):
        if audio is None or len(audio) == 0:
            return
        now = time.time()
        start = max(now, SPEECH["end"])
        SPEECH["end"] = start + len(audio) / SAMPLE_RATE
        SPEECH["until"] = max(SPEECH["until"], SPEECH["end"] + 0.8)
        SPEECH_LOG.append((start, audio))
        self.q.put((SPEECH["gen"], audio))

    def stop(self):
        SPEECH["gen"] += 1
        self.stop_flag.set()
        while not self.q.empty():
            try:
                self.q.get_nowait()
            except Exception:
                break
        SPEECH["end"] = time.time()
        SPEECH["until"] = time.time() + 0.3

    def _run(self):
        import numpy as np
        import sounddevice as sd
        while True:
            gen, audio = self.q.get()
            if gen != SPEECH["gen"]:
                continue
            self.stop_flag.clear()
            audio = np.clip(audio.astype(np.float32), -1, 1)
            try:
                with sd.OutputStream(samplerate=SAMPLE_RATE, channels=1, dtype="float32") as out:
                    for i in range(0, len(audio), 2400):
                        if self.stop_flag.is_set() or gen != SPEECH["gen"]:
                            break
                        out.write(audio[i:i + 2400].reshape(-1, 1))
            except Exception as e:
                log.error(f"audio output failed: {e}")


def _to_24k(a, sr):
    import numpy as np
    if a.ndim > 1:
        a = a.mean(axis=1)
    if sr != SAMPLE_RATE:
        n = int(len(a) * SAMPLE_RATE / sr)
        a = np.interp(np.linspace(0, len(a) - 1, n), np.arange(len(a)), a)
    return a.astype(np.float32)


_SENT_SPLIT = _r.compile(r"(?<=[.!?])(?<!\d\.)\s+|\n+")


def sentences(text, max_len=250, merge_below=120):
    pieces = []
    for p in _SENT_SPLIT.split(text.strip()):
        p = (p or "").strip()
        while len(p) > max_len:
            cut = p.rfind(", ", 0, max_len)
            cut = cut + 1 if cut > 40 else p.rfind(" ", 0, max_len)
            cut = cut if cut > 0 else max_len
            pieces.append(p[:cut].strip())
            p = p[cut:].strip()
        if p:
            pieces.append(p)
    out = []
    for p in pieces:
        if out and len(out[-1]) + len(p) + 1 <= merge_below:
            out[-1] += " " + p
        else:
            out.append(p)
    return out


class Voice:
    """Text-to-speech (Kokoro / Groq Orpheus / Urdu neural) and speech-to-text (Groq / local)."""

    def __init__(self):
        self.out = AudioOut()
        self.kokoro = None
        self.local_stt = None
        self.lock = threading.Lock()
        self._gtts_off_until, self._gtts_told = 0.0, ""
        try:
            from kokoro_onnx import Kokoro
            m, v = paths.KOKORO_DIR / "kokoro-v1.0.int8.onnx", paths.KOKORO_DIR / "voices-v1.0.bin"
            if m.exists() and v.exists():
                self.kokoro = Kokoro(str(m), str(v))
        except Exception as e:
            log.warning(f"Kokoro unavailable: {e}")

    # ------------------------------------------------ speaking
    def stop(self):
        self.out.stop()

    def speak(self, text):
        if not text or not text.strip():
            return
        follow = FOLLOW["enabled"] and time.time() - FOLLOW["voice_turn"] < 60
        FOLLOW["voice_turn"] = 0.0
        SPEECH["pending"] += 1
        gen = SPEECH["gen"]

        def job():
            try:
                with self.lock:
                    if SPEECH["gen"] != gen:
                        return
                    if _r.search(r"[؀-ۿ]", text):
                        self._urdu(text, gen)
                    else:
                        self._english(text, gen)
            except Exception as e:
                log.exception(f"speaking failed: {e}")
            finally:
                SPEECH["pending"] -= 1
                if follow and not DICT.on:
                    FOLLOW["pending"] = True
        threading.Thread(target=job, daemon=True).start()

    def _kokoro(self, text):
        v = identity.get("tts_voice") or "bf_emma"
        audio, sr = self.kokoro.create(text, voice=v, speed=identity.speech_speed(),
                                       lang="en-gb" if v.startswith("b") else "en-us")
        return _to_24k(audio, sr)

    def _english(self, text, gen):
        if settings.get("english_voice") == "groq" and len(text) <= 600 and groq_llm.net_ok():
            if self._groq_voice(text, gen):
                return
        if self.kokoro is None:
            notify_ui("sys", "(voice model missing - open Settings > Setup to download it)")
            return
        for chunk in sentences(text):
            if SPEECH["gen"] != gen:
                return
            try:
                audio = self._kokoro(chunk)
            except Exception as e:
                log.error(f"Kokoro failed: {e}")
                continue
            if SPEECH["gen"] == gen:
                self.out.play(audio)

    def _groq_voice(self, text, gen):
        import io

        import requests
        import soundfile as sf
        if time.time() < self._gtts_off_until:
            return False
        for i, chunk in enumerate(sentences(text, 190, 190)):
            r = requests.post("https://api.groq.com/openai/v1/audio/speech",
                              headers={"Authorization": f"Bearer {paths.get_key()}"},
                              json={"model": "canopylabs/orpheus-v1-english", "input": chunk, "response_format": "wav",
                                    "voice": settings.get("groq_tts_voice") or "hannah"}, timeout=25)
            if r.status_code != 200:
                self._gtts_off_until = time.time() + (3600 if "terms" in r.text else 120)
                msg = ("The Groq voice needs a one-time OK in your Groq account (console.groq.com, model "
                       "canopylabs/orpheus-v1-english); until then I use my usual voice." if "terms" in r.text
                       else "The Groq voice is unavailable for now, so I'm using my usual voice.")
                if msg != self._gtts_told:
                    self._gtts_told = msg
                    notify_ui("sys", msg)
                if i == 0:
                    return False
                for rest in sentences(text, 190, 190)[i:]:
                    if self.kokoro is not None and SPEECH["gen"] == gen:
                        self.out.play(self._kokoro(rest))
                return True
            a, sr = sf.read(io.BytesIO(r.content), dtype="float32")
            if SPEECH["gen"] != gen:
                return True
            self.out.play(_to_24k(a, sr))
        return True

    def _urdu(self, text, gen):
        import asyncio
        import io

        import numpy as np
        import soundfile as sf
        voice = identity.get("urdu_voice") or "ur-IN-GulNeural"
        pitch, rate = identity.get("urdu_pitch") or "+32Hz", identity.get("urdu_rate") or "+10%"
        if not groq_llm.net_ok():
            notify_ui("sys", "(the Urdu voice needs internet)")
            return
        import edge_tts
        digits = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")
        t = _r.sub(r"[()\[\]{}\"“”*_#=<>|\\/~^`]", " ", text).replace("+", " plus ")
        segs, pos = [], 0
        for m in _r.finditer(r"[A-Za-z][A-Za-z0-9'&.\- ]*[A-Za-z0-9]|[A-Za-z]", t):
            if m.start() > pos:
                segs.append(("ur", t[pos:m.start()]))
            segs.append(("en", m.group(0)))
            pos = m.end()
        segs.append(("ur", t[pos:]))
        segs = [(lang, _r.sub(r"\s+", " ", c.translate(digits) if lang == "ur" else c).strip(" ،,"))
                for lang, c in segs]
        segs = [(lang, c) for lang, c in segs if _r.search(r"[\w؀-ۿ]", c)]

        async def one(chunk, v):
            for attempt in range(3):
                try:
                    buf = bytearray()

                    async def run():
                        async for ch in edge_tts.Communicate(chunk, v, pitch=pitch, rate=rate).stream():
                            if ch["type"] == "audio":
                                buf.extend(ch["data"])
                    await asyncio.wait_for(run(), timeout=8)
                    return bytes(buf)
                except Exception:
                    await asyncio.sleep(0.4 * (attempt + 1))
            return None

        async def all_():
            return await asyncio.gather(*[one(c, voice if lang == "ur" else "en-IN-NeerjaNeural") for lang, c in segs])
        mp3s = asyncio.run(all_())
        parts = []
        for mp3 in mp3s:
            if mp3:
                try:
                    a, sr = sf.read(io.BytesIO(mp3), dtype="float32")
                    parts += [_to_24k(a, sr), np.zeros(int(SAMPLE_RATE * 0.08), dtype=np.float32)]
                except Exception:
                    pass
        if parts and SPEECH["gen"] == gen:
            self.out.play(np.concatenate(parts))

    # ------------------------------------------------ listening
    def transcribe(self, audio16k):
        """float32 16 kHz -> text ('' for silence / noise). Groq Whisper, local tiny.en offline."""
        import io

        import requests
        import soundfile as sf
        if os.environ.get("STT_ENGINE", "groq") == "groq" and groq_llm.net_ok():
            try:
                lang = os.environ.get("STT_LANGUAGE", "auto")
                lang = None if lang == "auto" else lang

                def call(lg):
                    buf = io.BytesIO()
                    sf.write(buf, audio16k, 16000, format="WAV", subtype="PCM_16")
                    buf.seek(0)
                    data = {"model": "whisper-large-v3-turbo", "response_format": "verbose_json", "temperature": "0"}
                    if lg:
                        data["language"] = lg
                    data["prompt"] = "یہ اردو میں گفتگو ہے۔" if lg == "ur" else f"Hey {ASSISTANT_NAME}."
                    r = requests.post("https://api.groq.com/openai/v1/audio/transcriptions",
                                      headers={"Authorization": f"Bearer {paths.get_key()}"},
                                      files={"file": ("speech.wav", buf, "audio/wav")}, data=data, timeout=30)
                    r.raise_for_status()
                    return r.json()

                def lp(x):
                    segs = x.get("segments") or [{}]
                    return sum(s.get("avg_logprob", -9) for s in segs) / max(1, len(segs))
                d = call(lang)
                det = str(d.get("language", "")).lower()
                if lang is None and det in ("arabic", "persian", "hindi", "urdu"):
                    d = call("ur")
                elif lang is None and det == "english" and lp(d) < -0.7:
                    d2 = call("ur")
                    if lp(d2) > lp(d):
                        d = d2
                segs = [s for s in d.get("segments", []) if s.get("no_speech_prob", 0) < 0.6]
                return self._clean(" ".join(s.get("text", "").strip() for s in segs))
            except requests.exceptions.ConnectionError:
                groq_llm.mark_offline()
            except Exception as e:
                log.warning(f"Groq STT failed: {e}")
        return self._local(audio16k)

    def _local(self, audio16k):
        try:
            if self.local_stt is None:
                from faster_whisper import WhisperModel
                self.local_stt = _SPOTTER[0].model if _SPOTTER[0] else WhisperModel(
                    "tiny.en", device="cpu", compute_type="int8", download_root=str(paths.MODELS_DIR / "whisper"))
            segs, _ = self.local_stt.transcribe(audio16k, language="en", beam_size=1, vad_filter=False)
            return self._clean(" ".join(s.text for s in segs))
        except Exception as e:
            log.warning(f"local STT failed: {e}")
            return ""

    @staticmethod
    def _clean(text):
        text = NAME_PREFIX_RX.sub("", (text or "").strip()).strip()
        plain = _r.sub(r"[^\w\s']", "", text).strip().lower()
        if not plain or plain in ("thank you", "thanks for watching", "subscribe", "bye", "you",
                                  "see you in the next video", "please subscribe"):
            return ""
        return text


# ================================================================ push-to-talk (uses the shared mic stream)
class PushToTalk:
    def __init__(self):
        self.recording = False
        self.buf = []
        self.lock = threading.Lock()
        self.listeners = []
        self.on_text = None          # fn(text, spoken=True) set by the Engine

    def _emit(self, event, source=""):
        for fn in list(self.listeners):
            try:
                fn(event, source)
            except Exception:
                pass

    def press(self, source="button"):
        with self.lock:
            if self.recording or VOICE[0] is None:
                return False
            self.recording, self.buf = True, []
        VOICE[0].stop()
        self._emit("listening", source)
        return True

    def feed(self, pcm):
        if self.recording:
            self.buf.append(pcm)

    def release(self):
        with self.lock:
            if not self.recording:
                return
            self.recording = False
            frames, self.buf = self.buf, []
        self._emit("processing")
        threading.Thread(target=self._finish, args=(frames,), daemon=True).start()

    def cancel(self):
        with self.lock:
            if not self.recording:
                return
            self.recording, self.buf = False, []
        self._emit("cancelled")

    def _finish(self, frames):
        import numpy as np
        if not frames:
            return self._emit("cancelled")
        text = VOICE[0].transcribe(np.concatenate(frames).astype(np.float32) / 32768.0)
        if not text:
            return self._emit("cancelled")
        FOLLOW["voice_turn"] = 0.0 if _END_RX.match(text) else time.time()
        if self.on_text:
            self.on_text(text, True)


PTT = PushToTalk()


def arm_listening(source):
    _ding()
    if PTT.press(source):
        st = _ARM.get("state")
        if st is not None:
            now = time.time()
            st.update(armed_at=now + 0.35, last_voice=now + 0.35, heard=False, ignore_until=now + 0.35,
                      wait=float(os.environ.get("WAKE_WAIT_SECONDS", "5")))
        return True
    return False


# ================================================================ dictation
_DICT_STOP_RX = _r.compile(
    r"^(?:ok(?:ay)?\s*)?(?:(?:stop|end|finish|cancel|exit|close|turn off|quit)(?: the)?(?: typing| dictation| dictating|"
    r" writing| voice typing)?(?: mode)?|that'?s all|done typing|i'?m done|band karo|بند کرو|بس کرو|بس)$", _r.I)


def _voice_punct(t):
    t = t.strip()
    for rx, rep in ((r"\s*\b(?:new|next) paragraph\b[\s.,]*", "\n\n"), (r"\s*\b(?:new|next) line\b[\s.,]*", "\n"),
                    (r"\s*\bcomma\b", ","), (r"\s*\bfull stop\b", "."), (r"\s*\bquestion mark\b", "?"),
                    (r"\s*\bexclamation (?:mark|point)\b", "!")):
        t = _r.sub(rx, rep, t, flags=_r.I)
    t = _r.sub(r"([,.?!])[ \t]*[,.]+", r"\1", t)
    return pc_control.plain(_r.sub(r"[ \t]+\n", "\n", t))


class Typer:
    """Types for dictation: Windows directly; Linux through one long-lived portal session."""

    def __init__(self):
        self.p = None
        self.lock = threading.Lock()

    def _ensure(self):
        if self.p is not None and self.p.poll() is None:
            return True
        import select
        self.p = subprocess.Popen(["/usr/bin/python3", pc_control.HELPER, "--serve"], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, bufsize=1)
        r, _, _ = select.select([self.p.stdout], [], [], 30)
        if r and '"ok": true' in self.p.stdout.readline():
            return True
        self.p = None
        return False

    def ensure(self):
        if not WIN:
            with self.lock:
                self._ensure()

    def send(self, obj):
        if WIN:
            if obj["op"] == "type":
                return W.type_text(obj["text"])
            return W.keys(obj.get("keys", []))
        import select
        with self.lock:
            for _ in range(2):
                if not self._ensure():
                    return False
                try:
                    self.p.stdin.write(json.dumps(obj) + "\n")
                    self.p.stdin.flush()
                    r, _, _ = select.select([self.p.stdout], [], [], 15)
                    line = self.p.stdout.readline() if r else ""
                except Exception:
                    line = ""
                if '"ok": true' in line:
                    return True
                if line:
                    return False
                self.p = None
            return False

    def close(self):
        if not WIN and self.p is not None and self.p.poll() is None:
            try:
                self.p.stdin.write('{"op": "close"}\n')
                self.p.stdin.flush()
                self.p.wait(timeout=2)
            except Exception:
                self.p.kill()
        self.p = None


class Dictation:
    def __init__(self):
        import queue
        self.on, self.q, self.last, self.space, self.space_before = False, queue.Queue(), "", False, False
        self.last_activity, self.typer = 0.0, None
        threading.Thread(target=self._work, daemon=True, name="dictation").start()

    def start(self):
        if self.on:
            return "Dictation is already on. Say 'stop typing' to finish."
        if not WAKE_STATE["running"]:
            return "Dictation needs the microphone, which isn't running."
        if not pc_control._can_type():
            return "I can't type yet: the keyboard permission isn't set up (see Settings > Setup)."
        if not groq_llm.net_ok():
            return "Dictation needs internet for accurate speech recognition."
        self.on, self.last, self.space, self.space_before = True, "", False, False
        self.last_activity = time.time() + 6
        FOLLOW["pending"] = False
        self.typer = Typer()
        threading.Thread(target=self.typer.ensure, daemon=True).start()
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
        if self.on and not speaking() and self.q.empty() and \
                now - self.last_activity > float(os.environ.get("DICTATION_TIMEOUT", "60")):
            say(self.stop("no speech for a minute"))

    def _work(self):
        import numpy as np
        while True:
            pcm = self.q.get()
            if not self.on or VOICE[0] is None:
                continue
            text = VOICE[0].transcribe(pcm.astype(np.float32) / 32768.0)
            if self.on and text:
                try:
                    self._handle(text.strip())
                except Exception as e:
                    log.warning(f"dictation typing failed: {e}")

    def _type(self, text):
        if self.typer is None:
            return False
        if WIN or pc_control.is_latin(text):
            return self.typer.send({"op": "type", "text": text})
        pc_control.copy_text({"text": text})
        time.sleep(0.5)
        return self.typer.send({"op": "keys", "keys": ["ctrl+v"]})

    def _handle(self, text):
        low = _r.sub(r"[^\w\s'؀-ۿ]", "", NAME_PREFIX_RX.sub("", text).lower()).strip()
        if _DICT_STOP_RX.match(low):
            return say(self.stop())
        if _r.fullmatch(r"(?:new|next) line", low):
            self.typer.send({"op": "keys", "keys": ["Return"]})
            self.space = False
            return notify_ui("typed", "(new line)")
        if _r.fullmatch(r"(?:new|next) paragraph", low):
            self.typer.send({"op": "keys", "keys": ["Return", "Return"]})
            self.space = False
            return notify_ui("typed", "(new paragraph)")
        if _r.fullmatch(r"(?:delete|erase|remove|undo|scratch) (?:that|this|it|the last (?:part|sentence|line|bit))|"
                        r"scratch that|undo", low):
            if self.last:
                self.typer.send({"op": "keys", "keys": [f"BackSpace*{len(self.last)}"]})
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


DICT = Dictation()


# ================================================================ "Hey <name>" + the microphone loop
class NameSpotter:
    FILLERS = {"hey", "hi", "hello", "ok", "okay", "ay", "ae", "a", "oh", "yo", "hay", "he", "hei"}

    def __init__(self, names, state):
        import queue

        from faster_whisper import WhisperModel
        self.names, self.state = names, state
        self.model = WhisperModel("tiny.en", device="cpu", compute_type="int8", cpu_threads=2,
                                  download_root=str(paths.MODELS_DIR / "whisper"))
        self.q = queue.Queue(maxsize=2)
        threading.Thread(target=self._run, daemon=True, name="name-spotter").start()

    def offer(self, pcm):
        try:
            self.q.put_nowait(pcm)
        except Exception:
            pass

    @staticmethod
    def skeleton(word):
        w = word.lower().replace("ph", "f").replace("th", "t")
        w = _r.sub(r"h$", "", w)
        cls = {"t": "T", "d": "T", "p": "P", "b": "P", "k": "K", "g": "K", "c": "K", "q": "K", "f": "F", "v": "F",
               "s": "S", "z": "S", "m": "M", "n": "N", "l": "L", "r": "R", "j": "J", "x": "KS"}
        return _r.sub(r"(.)\1+", r"\1", "".join(cls.get(ch, "") for ch in w))

    def is_name(self, w):
        import difflib
        for n in self.names:
            if difflib.SequenceMatcher(None, w, n).ratio() >= 0.75:
                return True
            sk = self.skeleton(n)
            if len(sk) >= 2 and self.skeleton(w) == sk and abs(len(w) - len(n)) <= 2:
                return True
        return False

    def name_at_start(self, text):
        words = _r.findall(r"[A-Za-z']+", text.lower())
        for i, w in enumerate(words[:3]):
            if w in self.FILLERS:
                continue
            return (i if self.is_name(w) else None), words
        return None, words

    def _run(self):
        import numpy as np
        while True:
            pcm = self.q.get()
            if PTT.recording or speaking() or not WAKE_STATE["enabled"] or DICT.on:
                continue
            audio = pcm.astype(np.float32) / 32768.0
            try:
                segs, _ = self.model.transcribe(audio, language="en", beam_size=1, condition_on_previous_text=False,
                                                vad_filter=False)
                text = " ".join(s.text for s in segs).strip()
            except Exception:
                continue
            idx, words = self.name_at_start(text)
            if idx is None or PTT.recording or speaking() or DICT.on:
                continue
            if len(words) - idx - 1 >= 2:                      # "Hey Fatima, what time is it?" in one breath
                PTT._emit("processing")
                t = VOICE[0].transcribe(audio)
                if t and PTT.on_text:
                    FOLLOW["voice_turn"] = time.time()
                    PTT.on_text(t, True)
                else:
                    PTT._emit("cancelled")
            else:
                arm_listening(f"hey {self.names[0]}")


def _mic_loop():
    import numpy as np
    import sounddevice as sd
    import webrtcvad
    vad = webrtcvad.Vad(2)
    CH = 1280
    state = {"armed_at": 0.0, "last_voice": 0.0, "cooldown": 0.0, "noise": 0.02, "heard": False, "wait": 5.0,
             "ignore_until": 0.0}
    _ARM["state"] = state
    try:
        spotter = NameSpotter(WAKE_NAMES, state)
        _SPOTTER[0] = spotter
    except Exception as e:
        spotter = None
        notify_ui("sys", f"“Hey {ASSISTANT_NAME}” is unavailable ({e}); use the hotkey or the Talk button.")
    silence_s = float(os.environ.get("WAKE_SILENCE_SECONDS", "1.2"))
    max_s = float(os.environ.get("WAKE_MAX_SECONDS", "10"))
    dict_pause = max(6, int(float(os.environ.get("DICTATION_PAUSE_SECONDS", "0.9")) / 0.08))
    pre, seg, seg_quiet = deque(maxlen=4), None, 0
    dseg, dquiet, dvoiced = None, 0, 0
    with sd.InputStream(samplerate=16000, channels=1, dtype="int16", blocksize=CH) as st:
        WAKE_STATE["running"] = True
        while True:
            pcm, _ = st.read(CH)
            pcm = pcm[:, 0].copy()
            now = time.time()
            rms = float(np.sqrt(np.mean((pcm / 32768.0) ** 2)))
            LEVEL["rms"] = rms
            b = pcm.tobytes()
            voiced = any(vad.is_speech(b[i:i + 640], 16000) for i in range(0, len(b) - 639, 640))
            speechy = voiced and rms > max(0.01, 2.5 * state["noise"])
            if not voiced and not speaking() and not PTT.recording:
                state["noise"] = min(0.05, 0.96 * state["noise"] + 0.04 * rms)
            PTT.feed(pcm)
            if DICT.on and not PTT.recording:
                seg = None
                if speaking():
                    dseg = None
                    continue
                if dseg is None:
                    if speechy:
                        dseg, dquiet, dvoiced = list(pre) + [pcm], 0, 1
                    else:
                        pre.append(pcm)
                        DICT.check_idle(now)
                else:
                    dseg.append(pcm)
                    dquiet = 0 if speechy else dquiet + 1
                    dvoiced += 1 if speechy else 0
                    if dquiet >= dict_pause or len(dseg) >= 190:
                        if dvoiced >= 4:
                            DICT.offer(np.concatenate(dseg))
                        dseg = None
                        pre.clear()
                continue
            dseg = None
            if PTT.recording and state["armed_at"]:
                seg = None
                if now < state.get("ignore_until", 0):
                    continue
                if speechy:
                    state["last_voice"], state["heard"] = now, True
                done = False
                if not state["heard"] and now - state["armed_at"] > state["wait"]:
                    PTT.cancel()
                    done = True
                elif (state["heard"] and now - state["last_voice"] > silence_s) or now - state["armed_at"] > max_s:
                    PTT.release()
                    done = True
                if done:
                    state["armed_at"], state["cooldown"] = 0.0, now + 2.0
                continue
            if FOLLOW["pending"] and not PTT.recording and not speaking():
                FOLLOW["pending"] = False
                if FOLLOW["enabled"] and PTT.press("follow-up"):
                    state.update(armed_at=now, last_voice=now, heard=False,
                                 wait=float(os.environ.get("FOLLOWUP_SECONDS", "6")))
                continue
            if not WAKE_STATE["enabled"] or spotter is None:
                continue
            if PTT.recording or speaking() or now < state["cooldown"]:
                seg = None
            elif seg is None:
                if speechy:
                    seg, seg_quiet = list(pre) + [pcm], 0
                else:
                    pre.append(pcm)
            else:
                seg.append(pcm)
                seg_quiet = 0 if speechy else seg_quiet + 1
                if seg_quiet >= 7 or len(seg) >= 56:
                    if len(seg) >= 8:
                        spotter.offer(np.concatenate(seg))
                    seg = None
                    pre.clear()


def start_mic():
    def run():
        try:
            apply_audio_devices()
            _mic_loop()
        except Exception as e:
            WAKE_STATE["running"] = False
            log.exception("microphone stopped")
            notify_ui("sys", f"The microphone stopped: {e}. Typing still works.")
    threading.Thread(target=run, daemon=True, name="mic").start()


# ================================================================ hotkey actions / control channel
def hotkey_talk():
    if VOICE[0] is None:
        return "not ready"
    if DICT.on:
        say(DICT.stop())
        return "dictation off"
    if SPEECH["pending"] > 0 or time.time() < SPEECH["end"]:
        VOICE[0].stop()
        return "stopped speaking"
    if PTT.recording:
        PTT.release()
        return "processing"
    return "listening" if arm_listening("hotkey") else "busy"


def hotkey_dictate():
    if VOICE[0] is None:
        return "not ready"
    say(DICT.toggle())
    return "dictation " + ("on" if DICT.on else "off")


def stop_all():
    if DICT.on:
        DICT.stop()
    if VOICE[0] is not None:
        VOICE[0].stop()
    PTT.cancel()
    return "stopped"


CONTROL_HANDLERS.update({"talk": hotkey_talk, "dictate": hotkey_dictate, "stop": stop_all, "ping": lambda: "pong"})
PORT_FILE = paths.data("control.port")
SOCK_FILE = paths.data("jarvis.sock")


def _serve(srv):
    while True:
        try:
            conn, _ = srv.accept()
        except OSError:
            return
        with conn:
            try:
                conn.settimeout(2)
                msg = conn.recv(200).decode("utf-8", "ignore").strip()
                token, _, cmd = msg.partition(" ") if WIN else ("", "", msg)
                if WIN and token != _TOKEN[0]:
                    continue
                fn = CONTROL_HANDLERS.get(cmd.lower())
                conn.sendall(str(fn() if fn else "unknown command").encode())
            except Exception as e:
                try:
                    conn.sendall(f"error: {e}".encode())
                except Exception:
                    pass


_TOKEN = [""]


def start_control_server():
    """Linux: unix socket (hotkey.py). Windows: localhost TCP + random token (2nd launch -> 'show')."""
    import socket
    if WIN:
        import secrets
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.bind(("127.0.0.1", 0))
        _TOKEN[0] = secrets.token_hex(16)
        PORT_FILE.write_text(f"{srv.getsockname()[1]} {_TOKEN[0]}")
    else:
        try:
            SOCK_FILE.unlink()
        except FileNotFoundError:
            pass
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        old = os.umask(0o077)
        try:
            srv.bind(str(SOCK_FILE))
        finally:
            os.umask(old)
    srv.listen(4)
    threading.Thread(target=_serve, args=(srv,), daemon=True, name="control").start()


def send_control(cmd):
    """Send a command to the running Uziym (used by a 2nd launch and hotkey.py)."""
    import socket
    if WIN:
        port, token = PORT_FILE.read_text().split()
        s = socket.create_connection(("127.0.0.1", int(port)), timeout=3)
        s.sendall(f"{token} {cmd}".encode())
    else:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(3)
        s.connect(str(SOCK_FILE))
        s.sendall(cmd.encode())
    out = s.recv(200).decode("utf-8", "ignore")
    s.close()
    return out


# ================================================================ single instance
_LOCK = [None]


def acquire_instance_lock():
    if os.environ.get("JARVIS_ALLOW_MULTI") == "1":
        return True
    f = open(paths.data("jarvis.lock"), "a+")
    try:
        if WIN:
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        return False
    _LOCK[0] = f
    return True


def start_background():
    reminders.start()
    daily_info.start_prayer_alerts()
    pc_control.start_battery_monitor()
    start_control_server()
    if WIN:
        try:
            W.start_hotkeys(lambda: threading.Thread(target=hotkey_talk, daemon=True).start(),
                            lambda: threading.Thread(target=hotkey_dictate, daemon=True).start())
        except Exception as e:
            log.warning(f"hotkeys unavailable: {e}")


# ================================================================ the Engine the window uses
class Engine:
    def __init__(self, ui_queue):
        self.q = ui_queue
        self.ready = False
        self.busy = False
        self.pipeline = None             # the Voice object (named like before for the window)
        self.jobs = None

    def start(self):
        threading.Thread(target=self._init, daemon=True).start()

    def _init(self):
        import queue
        try:
            self.brain = Brain()
            self.jobs = queue.Queue()
            self.q.put(("sys", "Loading voice…"))
            try:
                VOICE[0] = Voice()
                reminders.SPEAKER[0] = VOICE[0].speak
                self.pipeline = VOICE[0]
                PTT.on_text = lambda text, spoken: self.submit(text, speak=spoken)
                start_mic()
            except Exception as e:
                self.pipeline = None
                self.q.put(("sys", f"Voice unavailable ({e}). Typing still works."))
            threading.Thread(target=self._worker, daemon=True).start()
            self.ready = True
            self.q.put(("ready", None))
            if self.pipeline is not None:
                if GREETING and os.environ.get("GREET_ON_START", "1") == "1":
                    VOICE[0].speak(GREETING)
                threading.Thread(target=_maybe_briefing, daemon=True).start()
        except Exception as e:
            log.exception("startup failed")
            self.q.put(("error", f"Startup failed: {e}"))

    def submit(self, text, speak):
        text = (text or "").strip()
        if text and self.jobs is not None:
            self.jobs.put((text, speak))

    def _worker(self):
        while True:
            text, speak = self.jobs.get()
            self.q.put(("user", text))
            self.busy = True
            try:
                resp = self.brain.answer(text)
            except Exception as e:
                log.exception("answer failed")
                resp = f"Sorry, something went wrong: {e}"
            finally:
                self.busy = False
            resp = (resp or "").strip() or "Sorry, I didn't get an answer."
            self.q.put(("jarvis", resp))
            if speak and self.pipeline is not None:
                self.pipeline.speak(resp)

    def toggle_talk(self):
        if not self.pipeline:
            return
        if PTT.recording:
            threading.Thread(target=PTT.release, daemon=True).start()
        else:
            threading.Thread(target=arm_listening, args=("button",), daemon=True).start()

    def stop_speaking(self):
        if self.pipeline:
            self.pipeline.stop()


def _maybe_briefing():
    try:
        if not settings.get_bool("briefing_on_start") or not (4 <= datetime.now().hour < 12):
            return
        f = paths.data("briefing.json")
        try:
            last = json.loads(f.read_text()).get("date")
        except Exception:
            last = None
        today = str(datetime.now().date())
        if last == today:
            return
        f.write_text(json.dumps({"date": today}))
        time.sleep(1.0)
        say(daily_info.briefing())
    except Exception as e:
        log.warning(f"briefing failed: {e}")


# ================================================================ terminal version
def main():
    import queue
    if not paths.get_key():
        sys.exit("No Groq key yet: start the Uziym window once to run the setup wizard.")
    if not acquire_instance_lock():
        sys.exit("Uziym is already running.")
    start_background()
    q = queue.Queue()
    eng = Engine(q)
    eng.start()

    def printer():
        while True:
            kind, data = q.get()
            if kind in ("jarvis", "sys", "error"):
                print(f"{ASSISTANT_NAME + ': ' if kind == 'jarvis' else ''}{data}", flush=True)
    threading.Thread(target=printer, daemon=True).start()
    UI_LISTENERS.append(lambda kind, text: print(f"  {text}") if kind in ("agent", "typed") else None)
    print("Type a question (or 'exit'). Press Enter on an empty line to talk.")
    while True:
        try:
            line = input("> ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if line.lower() in ("exit", "quit"):
            break
        if not line:
            eng.toggle_talk()
            continue
        eng.submit(line, speak=False)


if __name__ == "__main__":
    main()
