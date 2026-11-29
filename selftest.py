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
only = sys.argv[1:] or ["env", "groq", "tts", "mic", "wake"]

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
    print(f"2. Groq text query via jarvise CloudProvider (model {model})")
    try:
        from brain.providers.cloud import CloudProvider
        t = time.time()
        r = CloudProvider("groq", key, model).chat(
            [{"role": "user", "content": "Reply with exactly: JARVIS online."}], temperature=0)
        ok(f"{r['message']['content'].strip()!r} in {time.time()-t:.2f}s")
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
