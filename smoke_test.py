"""
smoke_test.py — checks the real building blocks on THIS computer and writes a JSON report.
Used by the Windows build (GitHub Actions) on the packaged app:  Uziym.exe --selftest report.json
and by hand:  python smoke_test.py report.json

Every check is real (no mocks): engine + router + tools, voice model synthesis, offline speech
recognition of that synthesized speech, Windows clipboard / apps / screenshots / windows / keyring,
audio devices, and (if GROQ_API_KEY is set) a real Groq answer through the agent.
"""
import json
import os
import sys
import time
import traceback


def run(report_path=None):
    results = []

    ci = os.environ.get("CI") == "true"

    def check(name, fn, skip_if=None, needs_hw=False, net=False):
        t = time.time()
        try:
            if skip_if and skip_if():
                results.append({"check": name, "status": "skip"})
                return None
            out = fn()
            results.append({"check": name, "status": "pass", "detail": str(out)[:300],
                            "seconds": round(time.time() - t, 2)})
            return out
        except Exception as e:
            if net:                              # third-party site: one retry
                try:
                    time.sleep(3)
                    out = fn()
                    results.append({"check": name, "status": "pass", "detail": "(after a retry) " + str(out)[:280]})
                    return out
                except Exception as e2:
                    e = e2
            if (needs_hw or net) and ci:         # build machines: no sound card / desktop; unreliable network
                results.append({"check": name, "status": "skip",
                                "detail": f"build machine limitation: {e}"[:300]})
                return None
            results.append({"check": name, "status": "FAIL", "detail": f"{type(e).__name__}: {e}"[:500],
                            "trace": traceback.format_exc()[-1500:]})
            return None

    check("import numpy", lambda: __import__("numpy").__version__)
    check("import soundfile / sounddevice", lambda: (__import__("soundfile").__version__,
                                                     __import__("sounddevice").__version__))
    check("import onnxruntime", lambda: __import__("onnxruntime").__version__)
    check("import faster_whisper", lambda: __import__("faster_whisper").__version__)
    check("import kokoro_onnx", lambda: __import__("kokoro_onnx") and "ok")
    check("https: Open-Meteo raw", lambda: __import__("requests").get(
        "https://api.open-meteo.com/v1/forecast", params={"latitude": 51.5, "longitude": -0.12,
                                                          "current": "temperature_2m"}, timeout=20).raise_for_status() or "200 OK", net=True)
    import paths
    check("paths", lambda: f"config={paths.CONFIG_DIR} data={paths.DATA_DIR} models={paths.MODELS_DIR}")
    eng = check("import engine", lambda: __import__("engine"))
    if eng is None:
        return _finish(results, report_path)
    brain = check("brain (router + agent + tools)", lambda: eng.Brain())
    if brain:
        check("tool count", lambda: f"{len(brain.registry.tools)} tools")
        check("instant: time", lambda: _expect(brain.answer("what time is it"), "It's"))
        check("instant: date", lambda: _expect(brain.answer("what's the date"), "Today is"))
        check("instant: battery", lambda: brain.answer("how much battery"))
        check("instant: lists", lambda: _expect(brain.answer(f"add item{int(time.time())} to my shopping list"),
                                                  "added"))
        check("instant: reminder", lambda: _expect(brain.answer("remind me in 30 minutes to stretch"), "remind"))
        check("network: weather (Open-Meteo)", lambda: _expect(eng.daily_info.weather({"city": "London"}), "degrees"),
              net=True)
        if eng.daily_info.LAST_ERROR[0]:
            results.append({"check": "weather: last network error", "status": "info",
                            "detail": eng.daily_info.LAST_ERROR[0]})
        check("network: currency", lambda: _expect(eng.daily_info.currency({"from": "USD", "to": "EUR"}), "euro"),
              net=True)
        check("prayer times (offline maths)", lambda: eng.daily_info.prayer_times({"city": "London"}))
        check("groq: agent answer", lambda: _expect(brain.answer("What is the capital of Japan? One word."), "Tokyo"),
              skip_if=lambda: not paths.get_key())

    audio = check("voice: Kokoro synthesis", lambda: _kokoro(eng), skip_if=lambda: not (paths.KOKORO_DIR /
                                                                                      "voices-v1.0.bin").exists())
    if audio is not None:
        check("voice: offline speech recognition of it", lambda: _stt(eng, audio))
    check("audio devices", lambda: f"{len(eng.audio_devices())} devices")
    check("Urdu text shaping", lambda: __import__("arabic_reshaper").reshape("سلام"))

    if paths.IS_WINDOWS:
        import win_platform as W
        check("win: clipboard round trip", lambda: _clip(W))
        check("win: Start menu apps", lambda: f"{len(W.list_apps())} apps")
        check("win: screen size", lambda: W.screen_size())
        check("win: screenshot", lambda: _shot(W), needs_hw=True)
        check("win: open windows", lambda: f"{len(W.open_windows())} windows")
        check("win: key names", lambda: _expect(str(all(W._key(k) is not None for k in
                                                         ["ctrl", "alt", "shift", "super", "F5", "Page_Down",
                                                          "Return", "t", "equal", "BackSpace"])), "True"))
        check("win: volume read", lambda: W.volume("get"), needs_hw=True)
        check("win: battery", lambda: eng.pc_control.battery())
        check("win: system stats", lambda: eng.system_control.system_stats())
        check("win: keyring", lambda: _keyring())
        check("win: tray + hotkey libraries", lambda: (__import__("pystray"), __import__("pynput"),
                                                      __import__("winotify")) and "ok")
        check("win: sounds", lambda: [W.play_sound(n) for n in ("ding",)] and "played", needs_hw=True)
    return _finish(results, report_path)


def _expect(text, word):
    if word.lower() not in str(text).lower():
        raise AssertionError(f"expected {word!r} in {text!r}")
    return text


def _kokoro(eng):
    from kokoro_onnx import Kokoro
    import paths
    k = Kokoro(str(paths.KOKORO_DIR / "kokoro-v1.0.int8.onnx"), str(paths.KOKORO_DIR / "voices-v1.0.bin"))
    a, sr = k.create("Hello, this is a test of the voice.", voice="bf_emma", speed=1.0, lang="en-gb")
    if len(a) < sr:
        raise AssertionError("audio too short")
    return a, sr


def _stt(eng, audio):
    import numpy as np
    from faster_whisper import WhisperModel
    import paths
    a, sr = audio
    a16 = np.interp(np.linspace(0, len(a) - 1, int(len(a) * 16000 / sr)), np.arange(len(a)), a).astype(np.float32)
    m = WhisperModel("tiny.en", device="cpu", compute_type="int8", download_root=str(paths.MODELS_DIR / "whisper"))
    text = " ".join(s.text for s in m.transcribe(a16, language="en")[0])
    return _expect(text, "test")


def _clip(W):
    old = W.get_clipboard()
    W.set_clipboard("Uziym test سلام")
    got = W.get_clipboard()
    W.set_clipboard(old or "")
    return _expect(got, "سلام")


def _shot(W):
    f = W.screenshot()
    size = f.stat().st_size
    f.unlink()
    return f"{size} bytes"


def _keyring():
    import keyring
    keyring.set_password("Uziym-selftest", "x", "y")
    ok = keyring.get_password("Uziym-selftest", "x") == "y"
    keyring.delete_password("Uziym-selftest", "x")
    if not ok:
        raise AssertionError("keyring round trip failed")
    return "ok"


def _finish(results, report_path):
    fails = [r for r in results if r["status"] == "FAIL"]
    report = {"ok": not fails, "passed": sum(r["status"] == "pass" for r in results), "failed": len(fails),
              "skipped": sum(r["status"] == "skip" for r in results), "platform": sys.platform, "results": results}
    text = json.dumps(report, indent=1, ensure_ascii=False)
    if report_path:
        with open(report_path, "w", encoding="utf-8") as f:
            f.write(text)
    if sys.stdout:
        try:
            print(text)
        except Exception:
            pass
    return report


if __name__ == "__main__":
    rep = run(sys.argv[1] if len(sys.argv) > 1 else None)
    os._exit(0 if rep["ok"] else 1)
