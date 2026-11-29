#!/usr/bin/env python3
"""
jarvis_groq.py — launcher wrapper around the `jarvise` package (PyPI: jarvise 1.1.0).

What it changes vs. plain `jarvise --way`:
  * Groq is selected non-interactively: key from ~/jarvis/.env (or an exported
    GROQ_API_KEY), model from ~/jarvis/jarvis.conf. The key is never printed and
    jarvise's own "save key to ./.env" step is bypassed.
  * Push-to-talk without root: jarvise uses the `keyboard` lib (global /dev/input
    hook -> needs root on Linux, and fires on every Space/Enter in every app).
    Replaced with: press ENTER on an empty line to start talking, ENTER again to stop.
  * Optional wake word ("hey jarvis", openWakeWord, runs locally) with
    silence-based end-of-speech detection.  Enable with --wake or WAKE_WORD_ENABLED=1.
  * TTS model files are read from ~/jarvis/models/kokoro; if Kokoro can't load,
    replies are spoken with espeak-ng instead of staying silent.

Usage:  start-jarvis.sh [--text-only] [--wake] [--verbose] [--disable-router]
"""
import builtins
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

HOME = Path(__file__).resolve().parent          # ~/jarvis
os.chdir(HOME)                                  # jarvise uses ./data relative paths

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

# ---------------------------------------------------------------- import jarvise
import main as jmain  # noqa: E402  (jarvise's top-level module)


def _prompt_way():
    return "groq", GROQ_KEY, GROQ_MODEL


jmain.prompt_way = _prompt_way

# ---------------------------------------------------------------- persona / names
ASSISTANT_NAME = os.environ.get("ASSISTANT_NAME", "Fatima").strip()
APP_NAME = os.environ.get("APP_NAME", "Uziym").strip()
GREETING = os.environ.get("GREETING", f"Hello, I am {ASSISTANT_NAME}, your Jarvis.").strip()
# names that wake her (besides "hey jarvis"), e.g. WAKE_NAMES=fatima
WAKE_NAMES = [n.strip().lower() for n in os.environ.get("WAKE_NAMES", ASSISTANT_NAME).split(",") if n.strip()]
import re as _re_mod  # noqa: E402
_NAMES_RX = "|".join(["jarvis"] + [_re_mod.escape(n) for n in WAKE_NAMES])
NAME_PREFIX_RX = _re_mod.compile(rf"^\s*(?:(?:hey|hi|hello|ok(?:ay)?),?\s+)?(?:{_NAMES_RX})\b[\s,.!]*", _re_mod.I)

import brain.prompt_builder as _pb  # noqa: E402
_pb.SYSTEM_PROMPT = _pb.SYSTEM_PROMPT.replace(
    "You are JARVIS, a helpful AI assistant.",
    f"You are {ASSISTANT_NAME}, the user's friendly female AI voice assistant - their personal "
    f"'Jarvis' (the app is called {APP_NAME}). If asked your name, say you are {ASSISTANT_NAME}.")

# ---------------------------------------------------------------- Groq provider fixes
# jarvise describes tools in the prompt and expects text like
#   Action: tool_name: {"param": "value"}
# gpt-oss models instead emit *native* tool calls, which Groq rejects with
# code "tool_use_failed" (in-stream for voice, HTTP 400 for text) -> jarvise saw an
# empty reply and stayed silent. We translate the attempted call into jarvise's
# text format. Also: decode the SSE stream as UTF-8 (requests assumed Latin-1),
# and surface any other Groq error as a spoken/printed message instead of silence.
import json as _json  # noqa: E402
import requests as _requests  # noqa: E402
from loguru import logger as _log  # noqa: E402
from brain.providers import cloud as _cloud  # noqa: E402


def _err_to_text(err: dict) -> str:
    if err.get("code") == "tool_use_failed" and err.get("failed_generation"):
        try:
            call = _json.loads(err["failed_generation"])
            if isinstance(call, list):
                call = call[0]
            name = str(call.get("name", "")).split(".")[-1]   # "functions.web_search" -> web_search
            args = call.get("arguments", call.get("parameters", {}))
            if isinstance(args, str):
                args = _json.loads(args or "{}")
            if name:
                _log.info(f"Translated native tool call -> Action: {name}")
                return f"Action: {name}: {_json.dumps(args)}"
        except Exception:
            pass
    msg = err.get("message", "unknown error")
    _log.error(f"Groq error: {msg}")
    return f"Sorry, Groq returned an error: {msg[:160]}"


import re as _re  # noqa: E402
import time as _time  # noqa: E402


def _chat(self, messages, model=None, temperature=0.7):
    """Non-streaming Groq call with 429 retry, UTF-8, native-tool-call translation."""
    # Groq free tier: qwen has a 1000 *output*-tokens/minute limit and counts max_tokens
    # against it -> without a cap one request is "too large" (429). Also disable qwen's
    # thinking: it wastes tokens and makes qwen emit <tool_call> instead of ReAct text.
    payload = {"model": model or self._model, "messages": messages, "temperature": temperature,
               "max_tokens": int(os.environ.get("GROQ_MAX_TOKENS", "350"))}
    if payload["model"].startswith("qwen/"):
        payload["reasoning_effort"] = "none"
    style = os.environ.get("REPLY_STYLE",
                           "Reply in the same language the user used (if they speak Urdu, "
                           "answer in Urdu script). Keep answers short: 1-2 sentences, "
                           "because they are spoken aloud. Never use emoji.")
    if style and messages and messages[0].get("role") == "system":
        payload["messages"] = [{**messages[0], "content": messages[0]["content"] + "\n\n" + style},
                               *messages[1:]]
    r = None
    for attempt in range(4):
        try:
            r = self._session.post(f"{self._base_url}/chat/completions", json=payload, timeout=120)
        except _requests.exceptions.RequestException as e:
            _log.error(f"Groq request failed: {e}")
            return {"message": {"content": "Sorry, I couldn't reach Groq. Check the internet connection."}}
        if r.status_code == 429 and attempt < 3:
            try:
                wait = float(r.headers.get("retry-after") or 0)
            except ValueError:
                wait = 0
            wait = min(max(wait, 2.0 * (attempt + 1)), 15)
            _log.warning(f"Groq rate limit (429) - retrying in {wait:.0f}s")
            _time.sleep(wait)
            continue
        break
    if r.status_code != 200:
        try:
            err = r.json().get("error", {})
        except Exception:
            err = {"message": f"HTTP {r.status_code}"}
        if r.status_code == 429:
            err["message"] = "rate limit reached (HTTP 429). Wait a minute, or change GROQ_MODEL."
        return {"message": {"content": _err_to_text(err)}}
    r.encoding = "utf-8"
    msg = (r.json().get("choices") or [{}])[0].get("message") or {}
    content = msg.get("content") or ""
    if not content.strip() and msg.get("tool_calls"):
        fn = msg["tool_calls"][0].get("function", {})
        content = _err_to_text({"code": "tool_use_failed", "failed_generation":
                                _json.dumps({"name": fn.get("name"),
                                             "arguments": fn.get("arguments") or "{}"})})
    content = _re.sub(r"<think>.*?</think>", "", content, flags=_re.S).strip()
    return {"message": {"content": content}}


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

# get_time: jarvise's version ignores any timezone and returns unlabeled local time, so
# "time in India" got answered with Pakistan time. Replace with a timezone-aware tool.
from datetime import datetime as _dt  # noqa: E402
from zoneinfo import ZoneInfo as _ZI, available_timezones as _all_tz  # noqa: E402
import brain.tools as _btools  # noqa: E402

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


_orig_registry = _btools.create_tools_registry


def _registry(*a, **kw):
    reg = _orig_registry(*a, **kw)
    reg.register("get_time", _get_time,
                 'Get the current time. Args: {"timezone": "<IANA name or country/city>"} '
                 '- e.g. {"timezone": "Asia/Kolkata"}. Omit args for the user\'s local time.')
    for _name, (_fn, _desc) in {**pc_control.TOOLS, **reminders.TOOLS}.items():
        reg.register(_name, _fn, _desc)
    return reg


_btools.create_tools_registry = _registry
jmain.create_tools_registry = _registry

# PC control: simple phrases ("open firefox", "volume up", "lock screen") run the tool
# directly (instant, no Groq call). jarvise's own "open *" routes were Windows-only.
import pc_control  # noqa: E402
import reminders  # noqa: E402
from brain import router as _router  # noqa: E402

_orig_route = _router.CommandRouter.route


def _route(self, user_input):
    raw = NAME_PREFIX_RX.sub("", user_input.strip())
    hit = reminders.match_direct(raw) or pc_control.match_direct(user_input)
    if hit:
        _log.info(f"PC control (direct): {hit[0]} {hit[1]}")
        return _router.RouterResult(route_type=_router.RouteType.DIRECT_TOOL, tool_name=hit[0],
                                    tool_args=hit[1], confidence=1.0, execution_time_ms=0.0)
    res = _orig_route(self, user_input)
    if res.route_type == _router.RouteType.DIRECT_TOOL and res.tool_name == "filesystem" \
            and (res.tool_args or {}).get("action") == "open":
        return _router.RouterResult(route_type=_router.RouteType.LLM_AGENT)   # Windows-only route
    return res


_router.CommandRouter.route = _route

# ---------------------------------------------------------------- push-to-talk
CYAN, DIM, RESET = "\033[36m", "\033[2m", "\033[0m"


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
SPEECH = {"until": 0.0, "pending": 0}   # playback end time / replies still being synthesized
# Conversation mode: after Jarvis answers a *spoken* question it listens again for a
# follow-up (no wake word needed). "thanks" / "that's all" ends the conversation.
FOLLOW = {"enabled": os.environ.get("CONVERSATION_MODE", "1") == "1",
          "voice_turn": 0.0, "pending": False}
_END_RX = _re.compile(r"^(?:ok(?:ay)?,?\s*)?(?:thanks?(?: you)?|thank you(?: jarvis| fatima)?|that'?s all|that is all|"
                      r"bye|goodbye|stop|nothing|no thanks|never ?mind|shukriya|شکریہ|بس|خدا حافظ|اللہ حافظ)"
                      r"[\s.!,]*(?:jarvis|fatima)?[\s.!]*$", _re.I)


def speaking():
    return SPEECH["pending"] > 0 or time.time() < SPEECH["until"]
WAKE_STATE = {"enabled": True, "running": False}   # GUI can toggle the wake word
LEVEL = {"rms": 0.0}      # live mic level (from the wake-word stream), for the GUI meter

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
        if GREETING and pipe is not None and os.environ.get("GREET_ON_START", "1") == "1":
            pipe.speak_streaming(GREETING)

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
    _voice = os.environ.get("TTS_VOICE", "bf_emma")
    _orig_init = vp.VoicePipeline.__init__

    def _vp_init(self, *a, **kw):
        kw.setdefault("tts_voice", _voice)
        _orig_init(self, *a, **kw)
        if self._tts is None:
            print(f"{DIM}Kokoro TTS unavailable -> using espeak-ng{RESET}")
        reminders.SPEAKER[0] = self.speak_streaming          # reminders are spoken aloud

    vp.VoicePipeline.__init__ = _vp_init
    _orig_speak = vp.VoicePipeline.speak_streaming
    ESPEAK = shutil.which("espeak-ng") or shutil.which("espeak")

    # Urdu voice (Microsoft neural via edge-tts, online). ur-IN-GulNeural is far more
    # reliable than ur-PK-Uzma/Asad. Pitch/rate make it sound "cute".
    URDU_VOICE = os.environ.get("URDU_VOICE", "ur-IN-GulNeural")
    URDU_PITCH = os.environ.get("URDU_PITCH", "+32Hz")
    URDU_RATE = os.environ.get("URDU_RATE", "+10%")
    MIXED_EN_VOICE = os.environ.get("URDU_ENGLISH_VOICE", "en-IN-NeerjaNeural")  # English words inside Urdu

    def _espeak_ur(text):
        if ESPEAK:
            subprocess.run([ESPEAK, "-v", "ur", "-s", "150", text],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def _espeak_audio(text, voice):
        """espeak-ng -> float32 @24 kHz (fallback for a single failed segment)."""
        import numpy as np
        out = subprocess.run([ESPEAK, "-v", voice, "-s", "150", "--stdout", text],
                             capture_output=True, timeout=30).stdout
        a, sr = _sf.read(_io.BytesIO(out), dtype="float32")
        if sr != 24000:
            import librosa
            a = librosa.resample(a, orig_sr=sr, target_sr=24000).astype(np.float32)
        return a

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

    def _speak_urdu(pipe, text):
        """Urdu reply -> cute neural voice, English words in a matching English voice,
        3 retries per piece; only a piece that still fails falls back to espeak-ng."""
        if URDU_VOICE == "espeak":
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
                    if a.ndim > 1:
                        a = a.mean(axis=1)
                    if sr != 24000:
                        import librosa
                        a = librosa.resample(a, orig_sr=sr, target_sr=24000).astype(np.float32)
                    audio = a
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
        if parts:
            pipe._audio_output.play(np.concatenate(parts), wait=False)   # Enter can interrupt

    def _speak(self, text):
        """Speak one reply in a tracked job so we know when Jarvis has finished talking."""
        if not text or not text.strip():
            return
        # reply to a spoken question (within the last minute) -> follow-up afterwards
        follow = FOLLOW["enabled"] and time.time() - FOLLOW["voice_turn"] < 60
        FOLLOW["voice_turn"] = 0.0
        SPEECH["pending"] += 1

        def job():
            try:
                if _re.search(r"[؀-ۿ]", text):                 # Urdu/Arabic script
                    _speak_urdu(self, text)
                elif self._tts is None:
                    if ESPEAK:
                        subprocess.run([ESPEAK, "-v", "en-gb", "-s", "165", text],
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                else:
                    self._speak_chunk(text)                    # Kokoro synth + play
            finally:
                SPEECH["pending"] -= 1
                if follow:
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
        SPEECH["until"] = time.time() + 0.3

    _ao.AudioOutput.stop = _ao_stop

    # remember when Jarvis is talking so the wake word ignores its own voice
    _orig_play = _ao.AudioOutput.play

    def _ao_play(self, audio, wait=True):
        try:
            SPEECH["until"] = max(SPEECH["until"], time.time() + len(audio) / 24000 + 0.8)
        except Exception:
            pass
        return _orig_play(self, audio, wait=wait)

    _ao.AudioOutput.play = _ao_play

    # ------------------------------------------------ STT via Groq Whisper (optional)
    # jarvise auto-picks local whisper "tiny" on CPU-only laptops: poor with accents,
    # and it hallucinates YouTube phrases on noise. Groq's whisper-large-v3-turbo is
    # far more accurate and supports Urdu. STT_ENGINE=local switches back to on-device.
    import io as _io
    import soundfile as _sf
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
            data["prompt"] = "Hey Jarvis."
        r = _requests.post("https://api.groq.com/openai/v1/audio/transcriptions",
                           headers={"Authorization": f"Bearer {GROQ_KEY}"},
                           files={"file": ("speech.wav", buf, "audio/wav")}, data=data, timeout=30)
        r.raise_for_status()
        return r.json()

    def _transcribe(self, audio_data, sample_rate=16000):
        if STT_ENGINE != "groq":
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

# ---------------------------------------------------------------- wake word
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
    debug = os.environ.get("WAKE_DEBUG", "0") == "1"
    spotter = None
    if WAKE_NAMES:
        try:
            spotter = _NameSpotter(WAKE_NAMES, state, debug)
        except Exception as e:
            print(f"“Hey {WAKE_NAMES[0]}” disabled ({e}); “hey jarvis” still works", flush=True)
    while PTT.handler is None:
        time.sleep(0.2)
    try:
        _wake_stream(sd, np, vad, model, CH, state, thresh, silence_s, max_s, debug, spotter)
    except Exception as e:
        print(f"\n⚠️  Wake word stopped: {type(e).__name__}: {e}  (Enter push-to-talk still works)",
              flush=True)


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

    def _name_at_start(self, text):
        import difflib
        words = _re.findall(r"[A-Za-z']+", text.lower())
        for i, w in enumerate(words[:3]):
            if w in self.FILLERS:
                continue
            if any(difflib.SequenceMatcher(None, w, n).ratio() >= 0.75 for n in self.names):
                return i, words
            return None, words                     # first real word isn't the name
        return None, words

    def _run(self):
        import numpy as np
        while True:
            pcm = self.q.get()
            if PTT.recording or speaking() or not WAKE_STATE["enabled"]:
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
            if idx is None or PTT.recording or speaking():
                continue
            rest = words[idx + 1:]
            if len(rest) >= 2:
                self._one_breath(audio)
            else:
                self._wake()

    def _wake(self):
        snd = "/usr/share/sounds/freedesktop/stereo/message-new-instant.oga"
        player = shutil.which("paplay")
        if player and os.path.exists(snd):
            subprocess.Popen([player, snd], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        now = time.time()
        if PTT.press(f"hey {self.names[0]}"):
            # ignore the ding itself; then wait for the user to start talking
            self.state.update(armed_at=now + 0.4, last_voice=now + 0.4, heard=False,
                              ignore_until=now + 0.4,
                              wait=float(os.environ.get("WAKE_WAIT_SECONDS", "5")))

    def _one_breath(self, audio):
        """Name + command in one phrase: transcribe it properly (Groq/accurate) and answer."""
        pipe = getattr(PTT.handler._on_press_callback, "__self__", None) if PTT.handler else None
        if pipe is None or not getattr(pipe, "_on_transcription", None):
            return self._wake()
        print(f"\n{CYAN}🎙  Heard “hey {self.names[0]}” + command{RESET}", flush=True)
        PTT._emit("processing")
        text, conf = pipe._stt.transcribe(audio, sample_rate=16000)     # Groq STT (patched)
        text = NAME_PREFIX_RX.sub("", text or "").strip()
        if text:
            threading.Thread(target=pipe._on_transcription, args=(text, conf or 0.9), daemon=True).start()
        else:
            PTT._emit("cancelled")


def _wake_stream(sd, np, vad, model, CH, state, thresh, silence_s, max_s, debug, spotter=None):
    from collections import deque
    with sd.InputStream(samplerate=16000, channels=1, dtype="int16", blocksize=CH) as st:
        WAKE_STATE["running"] = True
        words = ([f"“hey {spotter.names[0]}”"] if spotter else []) + \
            (["“hey jarvis”"] if not spotter or os.environ.get("WAKE_HEY_JARVIS", "0") == "1" else [])
        print(f"{DIM}👂 Wake word listening ({' + '.join(words)}){RESET}", flush=True)
        last_dbg = 0.0
        pre, seg, seg_quiet = deque(maxlen=4), None, 0     # phrase segmenter for the name spotter
        while True:
            pcm, _ = st.read(CH)
            pcm = pcm[:, 0]
            now = time.time()
            rms = float(np.sqrt(np.mean((pcm / 32768.0) ** 2)))
            LEVEL["rms"] = rms
            # "talking" = VAD says speech AND clearly louder than the room noise
            b = pcm.tobytes()
            loud = rms > max(0.01, 2.5 * state["noise"])
            speechy = loud and any(vad.is_speech(b[i:i + 640], 16000) for i in range(0, len(b) - 639, 640))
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
            if not PTT.recording:   # track background noise level while idle
                state["noise"] = 0.98 * state["noise"] + 0.02 * rms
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
                rms = float(np.sqrt(np.mean((pcm / 32768.0) ** 2)))
                print(f"{DIM}[wake] score {top:.2f} (need {thresh}), mic rms {rms:.3f}{RESET}", flush=True)
                last_dbg = now
            if now > state["cooldown"] and not speaking() and top >= thresh:
                if PTT.press("wake word"):
                    # wait up to WAKE_WAIT_SECONDS for you to start speaking after "Hey Jarvis"
                    state.update(armed_at=now, last_voice=now, heard=False,
                                 wait=float(os.environ.get("WAKE_WAIT_SECONDS", "5")))
                model.reset()


if WAKE and not TEXT_ONLY:
    threading.Thread(target=_wake_loop, daemon=True).start()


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
    reminders.start()
    print(f"{DIM}Provider: Groq | model: {GROQ_MODEL} | key: loaded (hidden){RESET}")
    jmain.main()
