#!/usr/bin/env python3
"""Jarvis self-test: ~/jarvis/start-jarvis.sh --check   (never prints the API key)"""
import os, sys, time, shutil, subprocess
from pathlib import Path
HOME = Path(__file__).resolve().parent
os.chdir(HOME)
from dotenv import dotenv_values

conf = dotenv_values(HOME / "jarvis.conf")
key = (dotenv_values(HOME / ".env").get("GROQ_API_KEY") or os.environ.get("GROQ_API_KEY") or "").strip()
model = conf.get("GROQ_MODEL") or "qwen/qwen3.8-27b"
ok = lambda m: print(f"  [PASS] {m}")
bad = lambda m: print(f"  [FAIL] {m}")
skip = lambda m: print(f"  [SKIP] {m}")
only = sys.argv[1:] or ["env", "groq", "tts", "mic", "wake", "net", "prayer", "desktop"]

if "env" in only:
    print("1. secrets file")
    envf = HOME / ".env"
    if envf.exists():
        mode = oct(envf.stat().st_mode & 0o777)
        (ok if mode == "0o600" else bad)(f"~/jarvis/.env exists, mode {mode}")
    else:
        skip("~/jarvis/.env missing (using exported GROQ_API_KEY)" if key else "no key anywhere")
    (ok if key else bad)("GROQ_API_KEY present" + (f" (len {len(key)}, gsk_ prefix: {key.startswith('gsk_')})" if key else ""))

if "groq" in only:
    print(f"2. Groq text query (model {model}, backup {conf.get('BACKUP_MODEL') or 'openai/gpt-oss-120b'})")
    try:
        for k, v in conf.items():
            if v is not None:
                os.environ.setdefault(k, v)
        import groq_llm
        t = time.time()
        text, used = groq_llm.chat([{"role": "user", "content": "Reply with exactly: Fatima online."}],
                                   temperature=0, max_tokens=20)
        if used in ("offline", "limit", "error"):
            bad(f"{text}")
        else:
            ok(f"{text.strip()!r} from {used} in {time.time() - t:.2f}s")
    except Exception as e:
        msg = str(e).replace(key, "***") if key else str(e)
        bad(f"Groq request failed: {msg[:300]}")

if "tts" in only:
    print("3. TTS (Kokoro) + speaker")
    try:
        import voice.tts as vtts
        k = HOME / "models" / "kokoro"
        e = vtts.TTSEngine(voice=conf.get("TTS_VOICE") or "bm_lewis", language_code="b",
                           model_path=str(k / "kokoro-v1.0.int8.onnx"), voices_path=str(k / "voices-v1.0.bin"))
        a = e.speak("Good evening. All systems are online.")
        ok(f"synthesized {len(a)/24000:.1f}s of audio")
        import sounddevice as sd
        sd.play(a, 24000); sd.wait()
        ok("played on default output device (did you hear it?)")
    except Exception as ex:
        bad(f"Kokoro: {ex}")
        es = shutil.which("espeak-ng")
        if es:
            subprocess.run([es, "-v", "en-gb", "All systems online"]); ok("espeak-ng fallback played")
        else:
            bad("espeak-ng not installed either")

if "mic" in only:
    print("4. microphone (records 3 s - say something)")
    try:
        import numpy as np, sounddevice as sd
        print(f"     default input: {sd.query_devices(kind='input')['name']}")
        rec = sd.rec(int(3 * 16000), samplerate=16000, channels=1, dtype="float32"); sd.wait()
        rms = float(np.sqrt(np.mean(rec ** 2)))
        (ok if rms > 0.003 else bad)(f"captured 3 s, RMS level {rms:.4f}" + ("" if rms > 0.003 else " (silent? check mic/mute)"))
        try:
            from faster_whisper import WhisperModel
            segs, _ = WhisperModel("base", device="cpu", compute_type="int8").transcribe(rec[:, 0], language="en")
            ok(f"whisper heard: {' '.join(s.text for s in segs).strip()!r}")
        except Exception as ex:
            bad(f"whisper STT: {ex}")
    except Exception as ex:
        bad(f"mic: {ex}")

if "wake" in only:
    print("5. wake-word model")
    try:
        from openwakeword.model import Model
        import numpy as np
        m = Model(wakeword_models=[conf.get("WAKE_WORD_MODEL") or "hey_jarvis"], inference_framework="onnx")
        m.predict(np.zeros(1280, dtype=np.int16))
        ok(f"loaded {list(m.models)}")
    except Exception as ex:
        bad(f"openWakeWord: {ex}")

if "net" in only:
    print("6. internet sources (weather, news, cricket, currency)")
    for k, v in conf.items():
        if v is not None:
            os.environ.setdefault(k, v)
    try:
        import daily_info as D
        for name, fn, want in [("weather", lambda: D.weather({}), "degrees"),
                               ("news (Dawn)", lambda: D.news({"count": 1}), "Dawn"),
                               ("news (BBC Urdu)", lambda: D.news({"language": "ur", "count": 1}), "1."),
                               ("cricket", lambda: D.cricket({}), ""),
                               ("currency", lambda: D.currency({}), "rupees")]:
            t = time.time()
            out = fn()
            good = want in out and "couldn't" not in out
            (ok if good else bad)(f"{name}: {out.splitlines()[0][:90]!r} ({time.time() - t:.1f}s)")
    except Exception as ex:
        bad(f"daily_info: {ex}")

if "prayer" in only:
    print("7. prayer times (calculated on this laptop)")
    for k, v in conf.items():
        if v is not None:
            os.environ.setdefault(k, v)
    try:
        import daily_info as D
        from datetime import date
        c = D.home_city()
        t = D.prayer_times_for(date.today(), c)
        ok(f"{c['name']} ({os.environ.get('PRAYER_METHOD', 'karachi')}, {os.environ.get('PRAYER_ASR', 'hanafi')}): "
           + ", ".join(f"{D.PRETTY[k]} {v.strftime('%H:%M')}" for k, v in t.items()))
    except Exception as ex:
        bad(f"prayer times: {ex}")

if "desktop" in only:
    print("8. desktop integration")
    (ok if (HOME / "data" / "portal_token").exists() else bad)(
        "keyboard permission (typing, dictation, browser keys, screenshot)"
        + ("" if (HOME / "data" / "portal_token").exists() else ": missing - say 'type hello' once and click Allow"))
    keys = subprocess.run(["gsettings", "get", "org.gnome.settings-daemon.plugins.media-keys", "custom-keybindings"],
                          capture_output=True, text=True).stdout
    (ok if "uziym-talk" in keys else bad)("shortcuts Super+J / Super+Shift+J"
                                          + ("" if "uziym-talk" in keys else ": run start-jarvis.sh --hotkey-install"))
    host = subprocess.run(["gdbus", "call", "--session", "--dest", "org.freedesktop.DBus", "--object-path",
                           "/org/freedesktop/DBus", "--method", "org.freedesktop.DBus.NameHasOwner",
                           "org.kde.StatusNotifierWatcher"], capture_output=True, text=True).stdout
    (ok if "true" in host else skip)("top-bar icon host (AppIndicators extension)" + (
        "" if "true" in host else ": not active - gnome-extensions enable ubuntu-appindicators@ubuntu.com"))
    try:
        import socket
        so = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        so.settimeout(3)
        so.connect(str(HOME / "data" / "jarvis.sock"))
        so.sendall(b"ping")
        ok(f"Uziym is running (hotkey socket answered {so.recv(20).decode()!r})")
        so.close()
    except OSError:
        skip("Uziym is not running right now")
