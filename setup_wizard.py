"""
setup_wizard.py — first-run setup. Asks each new user everything Uziym needs before it works:

  1. Groq API key (checked live with Groq; stored privately, never in the settings file)
  2. The assistant: name, wake word, English voice, answer language
  3. Your city (looked up, for weather / prayer times) and prayer-time options
  4. Microphone and speaker (with a live level meter and a test sound)
  5. Downloads the voice models (~200 MB) with progress
  6. Permissions / integration: start at login, keyboard shortcuts, (Linux) typing permission
Run again any time: Uziym --setup  (or Settings > About > Run setup again).
"""
import os
import queue
import threading
import time
import tkinter as tk
import webbrowser
from tkinter import ttk

import paths

BG, PANEL, BORDER, TEXT, MUTED, CYAN, GREEN, RED, AMBER = ("#0b1220", "#111a2e", "#1e2a44", "#e5e7eb", "#8b97ad",
                                                           "#22d3ee", "#34d399", "#f87171", "#fbbf24")
F = "Segoe UI" if paths.IS_WINDOWS else "Noto Sans"
KOKORO_URL = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"
KOKORO_FILES = {"kokoro-v1.0.int8.onnx": 92361271, "voices-v1.0.bin": 28214398}
METHODS = {"karachi": "Karachi (Pakistan, India, Bangladesh)", "mwl": "Muslim World League (Europe, Far East)",
           "isna": "ISNA (North America)", "egypt": "Egyptian (Africa, Middle East)", "makkah": "Umm al-Qura (Saudi)",
           "jafari": "Jafari (Shia Ithna Ashari)", "tehran": "Tehran (Iran)"}
COUNTRY_METHOD = {"PK": ("karachi", "hanafi"), "IN": ("karachi", "hanafi"), "BD": ("karachi", "hanafi"),
                  "AF": ("karachi", "hanafi"), "SA": ("makkah", "standard"), "AE": ("makkah", "standard"),
                  "EG": ("egypt", "standard"), "US": ("isna", "standard"), "CA": ("isna", "standard"),
                  "IR": ("tehran", "standard"), "TR": ("mwl", "hanafi")}
VOICES = {"bf_emma": "Emma - British, female", "bf_isabella": "Isabella - British, female",
          "af_heart": "Heart - American, female", "af_bella": "Bella - American, female",
          "af_nicole": "Nicole - American, female", "bm_george": "George - British, male",
          "am_adam": "Adam - American, male"}


def check_key(key):
    """-> (ok, message)."""
    import requests
    try:
        r = requests.get("https://api.groq.com/openai/v1/models", headers={"Authorization": f"Bearer {key}"},
                         timeout=15)
    except Exception as e:
        return False, f"Couldn't reach Groq ({type(e).__name__}). Check the internet connection."
    if r.status_code == 401:
        return False, "Groq says this key is not valid. Copy it again from console.groq.com/keys."
    if r.status_code != 200:
        return False, f"Groq answered HTTP {r.status_code}. Try again in a minute."
    ids = {m["id"] for m in r.json().get("data", [])}
    want = os.environ.get("GROQ_MODEL", "qwen/qwen3.8-27b")
    if want not in ids:
        alt = next((m for m in ("openai/gpt-oss-120b", "openai/gpt-oss-20b") if m in ids), None)
        if not alt:
            return False, "The key works, but none of the models Uziym needs is available to it."
        paths.save_config({"GROQ_MODEL": alt})
        return True, f"Key works. Using {alt} (qwen is not available for this key)."
    return True, f"Key works. {len(ids)} models available."


def geocode(name):
    import requests
    try:
        r = requests.get("https://geocoding-api.open-meteo.com/v1/search",
                         params={"name": name, "count": 5, "language": "en", "format": "json"}, timeout=12)
        return r.json().get("results") or []
    except Exception:
        return []


class Wizard:
    def __init__(self, root):
        self.root = root
        self.w = tk.Toplevel(root, bg=BG)
        self.w.title("Uziym setup")
        self.w.geometry("700x600")
        self.w.minsize(640, 560)
        self.w.protocol("WM_DELETE_WINDOW", self.cancel)
        try:
            self.w.iconphoto(True, tk.PhotoImage(file=str(paths.CODE / "assets" / "uziym.png")))
        except Exception:
            pass
        self.done = False
        self.vals = {}
        self.q = queue.Queue()
        st = ttk.Style(self.w)
        try:
            st.theme_use("clam")
        except tk.TclError:
            pass
        st.configure("TCombobox", fieldbackground=PANEL, background=BORDER, foreground=TEXT, arrowcolor=TEXT)
        st.map("TCombobox", fieldbackground=[("readonly", PANEL)], foreground=[("readonly", TEXT)])
        st.configure("Horizontal.TProgressbar", troughcolor=PANEL, background=CYAN)
        self.title = tk.Label(self.w, text="", fg=TEXT, bg=BG, font=(F, 17, "bold"))
        self.title.pack(anchor="w", padx=24, pady=(20, 2))
        self.stepl = tk.Label(self.w, text="", fg=MUTED, bg=BG, font=(F, 10))
        self.stepl.pack(anchor="w", padx=24)
        self.body = tk.Frame(self.w, bg=BG)
        self.body.pack(fill="both", expand=True, padx=24, pady=10)
        nav = tk.Frame(self.w, bg=BG)
        nav.pack(fill="x", padx=24, pady=(0, 18))
        self.back_b = self._btn(nav, "Back", self.back, side="left")
        self.next_b = self._btn(nav, "Next", self.next, side="right", accent=True)
        self.status = tk.Label(nav, text="", fg=MUTED, bg=BG, font=(F, 10), wraplength=420, justify="left")
        self.status.pack(side="left", padx=12)
        self.steps = [self.page_welcome, self.page_key, self.page_identity, self.page_city, self.page_audio,
                      self.page_models, self.page_system, self.page_done]
        self.i = 0
        self.show()
        self.w.after(100, self._poll)

    # ------------------------------------------------ widgets
    def _btn(self, parent, text, cmd, side=None, accent=False):
        b = tk.Button(parent, text=text, command=cmd, font=(F, 11, "bold" if accent else "normal"),
                      bg=CYAN if accent else PANEL, fg=BG if accent else TEXT, activebackground=BORDER,
                      relief="flat", bd=0, padx=18, pady=7, cursor="hand2")
        if side:
            b.pack(side=side)
        return b

    def label(self, text, muted=False, size=11, wrap=620):
        lb = tk.Label(self.body, text=text, fg=MUTED if muted else TEXT, bg=BG, font=(F, size), justify="left",
                      wraplength=wrap, anchor="w")
        lb.pack(anchor="w", fill="x", pady=(6, 2))
        return lb

    def entry(self, value="", show=None, width=50):
        e = tk.Entry(self.body, bg=PANEL, fg=TEXT, insertbackground=TEXT, relief="flat", font=(F, 12),
                     width=width, show=show)
        e.insert(0, value)
        e.pack(anchor="w", ipady=6, pady=2)
        return e

    def combo(self, values, current, width=48):
        v = tk.StringVar(value=current)
        ttk.Combobox(self.body, textvariable=v, values=values, state="readonly", width=width, font=(F, 11)).pack(
            anchor="w", pady=2)
        return v

    def check(self, text, value=True):
        v = tk.BooleanVar(value=value)
        tk.Checkbutton(self.body, text=text, variable=v, bg=BG, fg=TEXT, selectcolor=PANEL, activebackground=BG,
                       activeforeground=TEXT, font=(F, 11), highlightthickness=0, bd=0).pack(anchor="w", pady=3)
        return v

    def say(self, text, color=MUTED):
        self.status.configure(text=text, fg=color)

    # ------------------------------------------------ navigation
    def show(self):
        for c in self.body.winfo_children():
            c.destroy()
        self.say("")
        self.back_b.configure(state="normal" if 0 < self.i < len(self.steps) - 1 else "disabled")
        self.next_b.configure(text="Finish" if self.i == len(self.steps) - 1 else "Next", state="normal")
        self.stepl.configure(text=f"Step {self.i + 1} of {len(self.steps)}")
        self.leave = None
        self.steps[self.i]()

    def next(self):
        if self.leave and not self.leave():
            return
        if self.i == len(self.steps) - 1:
            return self.finish()
        self.i += 1
        self.show()

    def back(self):
        if self.i > 0:
            self.i -= 1
            self.show()

    def cancel(self):
        if self.i == len(self.steps) - 1 or tk.messagebox.askyesno(
                "Quit setup?", "Uziym can't work until setup is finished. Quit anyway?", parent=self.w):
            self.w.destroy()

    def _poll(self):
        try:
            while True:
                fn = self.q.get_nowait()
                fn()
        except queue.Empty:
            pass
        if self.w.winfo_exists():
            self.w.after(100, self._poll)

    def later(self, fn):
        self.q.put(fn)

    # ------------------------------------------------ pages
    def page_welcome(self):
        self.title.configure(text="Welcome to Uziym")
        self.label("Uziym is a voice assistant for your computer: talk to it (\"Hey <name>\"), ask anything, set "
                   "reminders, get weather and prayer times, control apps, volume, typing and more, in English "
                   "or Urdu.")
        self.label("This setup takes about 3 minutes. It asks for:", muted=True)
        for t in ("your own free Groq API key (the AI brain; it stays private on this computer)",
                  "a name and voice for your assistant", "your city (weather, prayer times)",
                  "your microphone and speaker", "a ~200 MB voice download", "start at login and keyboard shortcuts"):
            self.label("   •  " + t, muted=True, size=10)
        self.label("Privacy: your voice and questions are sent to Groq to be understood and answered; Urdu replies are "
                   "spoken by Microsoft's online voice. Nothing else leaves your computer.", muted=True, size=10)

    def page_key(self):
        self.title.configure(text="Your Groq API key")
        self.label("Uziym uses Groq (groq.com) to understand and answer you. Every user needs their own key; "
                   "it's free.")
        link = tk.Label(self.body, text="1. Open console.groq.com/keys, sign in, click \"Create API Key\", copy it.",
                        fg=CYAN, bg=BG, font=(F, 11, "underline"), cursor="hand2")
        link.pack(anchor="w", pady=(8, 2))
        link.bind("<Button-1>", lambda e: webbrowser.open("https://console.groq.com/keys"))
        self.label("2. Paste it here (it starts with gsk_):", muted=True)
        cur = paths.get_key()
        e = self.entry(cur, show="•")
        show = tk.BooleanVar(value=False)
        tk.Checkbutton(self.body, text="Show key", variable=show, command=lambda: e.configure(show="" if show.get()
                                                                                             else "•"),
                       bg=BG, fg=MUTED, selectcolor=PANEL, activebackground=BG, font=(F, 10), bd=0,
                       highlightthickness=0).pack(anchor="w")
        res = tk.Label(self.body, text="", fg=MUTED, bg=BG, font=(F, 11), wraplength=620, justify="left")
        res.pack(anchor="w", pady=10)
        state = {"ok": bool(cur) and paths.LEGACY}

        def test():
            key = e.get().strip()
            if not key.startswith("gsk_") or len(key) < 30:
                res.configure(text="That doesn't look like a Groq key (they start with gsk_).", fg=RED)
                return
            res.configure(text="Checking with Groq…", fg=AMBER)

            def work():
                ok, msg = check_key(key)

                def ui():
                    res.configure(text=msg, fg=GREEN if ok else RED)
                    state["ok"] = ok
                    if ok:
                        paths.set_key(key)
                        self.say("")
                self.later(ui)
            threading.Thread(target=work, daemon=True).start()
        self._btn(self.body, "Check key", test).pack(anchor="w")
        self.label("The key is stored privately (Windows Credential Manager / a file only you can read) and is "
                   "never shown or uploaded anywhere else.", muted=True, size=10)

        def leave():
            if not state["ok"]:
                self.say("Click \"Check key\" first; Uziym can't work without a valid key.", RED)
            return state["ok"]
        self.leave = leave

    def page_identity(self):
        self.title.configure(text="Your assistant")
        self.label("Name (she introduces herself with it):", muted=True)
        name = self.entry(os.environ.get("ASSISTANT_NAME") or "Fatima", width=30)
        self.label("Wake word: say \"Hey <wake word>\" to talk to her (usually the same as the name):", muted=True)
        wake = self.entry(os.environ.get("WAKE_NAMES") or "", width=30)
        self.label("English voice:", muted=True)
        cur = os.environ.get("TTS_VOICE", "bf_emma")
        voice = self.combo([f"{k}  -  {v}" for k, v in VOICES.items()], f"{cur}  -  {VOICES.get(cur, cur)}")
        self.label("Answer in:", muted=True)
        lang = self.combo(["auto  -  the language I speak (English / Urdu)", "en  -  always English",
                           "ur  -  always Urdu"], "auto  -  the language I speak (English / Urdu)")

        def leave():
            n = name.get().strip()
            if not n or not n.replace(" ", "").isalpha():
                self.say("Please give her a name (letters only).", RED)
                return False
            wk = (wake.get().strip() or n).lower()
            self.vals.update(ASSISTANT_NAME=n, WAKE_NAMES=wk, GREETING=f"Hello, I am {n}, your Jarvis.",
                             TTS_VOICE=voice.get().split()[0], REPLY_LANGUAGE=lang.get().split()[0])
            return True
        self.leave = leave

    def page_city(self):
        self.title.configure(text="Your city")
        self.label("Used for the weather, air quality and prayer times. Type it and click Find:", muted=True)
        row = tk.Frame(self.body, bg=BG)
        row.pack(anchor="w")
        e = tk.Entry(row, bg=PANEL, fg=TEXT, insertbackground=TEXT, relief="flat", font=(F, 12), width=30)
        e.insert(0, os.environ.get("CITY", ""))
        e.pack(side="left", ipady=6)
        pick = tk.StringVar()
        box = ttk.Combobox(self.body, textvariable=pick, state="readonly", width=60, font=(F, 11))
        found = {}

        def find():
            self.say("Looking up…", AMBER)

            def work():
                res = geocode(e.get().strip())

                def ui():
                    found.clear()
                    labels = []
                    for r in res:
                        lab = f"{r.get('name')}, {r.get('admin1', '')}, {r.get('country', '')}".replace(", ,", ",")
                        found[lab] = r
                        labels.append(lab)
                    box.configure(values=labels)
                    if labels:
                        pick.set(labels[0])
                        self.say("Pick the right one below.", GREEN)
                        apply_country(found[labels[0]])
                    else:
                        self.say("No place found with that name.", RED)
                self.later(ui)
            threading.Thread(target=work, daemon=True).start()
        self._btn(row, "Find", find).pack(side="left", padx=8)
        box.pack(anchor="w", pady=8)
        self.label("Prayer times (optional):", muted=False)
        pray = self.check("Show Islamic prayer times and alert me before each prayer",
                          os.environ.get("PRAYER_ALERTS_ENABLED") == "1")
        method = self.combo([f"{k}  -  {v}" for k, v in METHODS.items()],
                            f"mwl  -  {METHODS['mwl']}")
        asr = self.combo(["standard  -  Shafi'i, Maliki, Hanbali (earlier Asr)", "hanafi  -  Hanafi (later Asr)"],
                         "standard  -  Shafi'i, Maliki, Hanbali (earlier Asr)")

        def apply_country(r):
            m, a = COUNTRY_METHOD.get(r.get("country_code", ""), ("mwl", "standard"))
            method.set(f"{m}  -  {METHODS[m]}")
            asr.set("hanafi  -  Hanafi (later Asr)" if a == "hanafi" else
                    "standard  -  Shafi'i, Maliki, Hanbali (earlier Asr)")
        box.bind("<<ComboboxSelected>>", lambda ev: apply_country(found.get(pick.get(), {})))
        self.label("You can skip the city; weather and prayer times then ask for a city each time.", muted=True,
                   size=10)

        def leave():
            r = found.get(pick.get())
            if r:
                self.vals.update(CITY=r["name"], CITY_LAT=f"{r['latitude']:.4f}", CITY_LON=f"{r['longitude']:.4f}",
                                 CITY_TZ=r.get("timezone", ""), HOME_COUNTRY=r.get("country_code", ""))
            elif e.get().strip():
                self.say("Click Find and pick your city (or clear the box to skip).", RED)
                return False
            self.vals.update(PRAYER_ALERTS_ENABLED="1" if pray.get() and r else "0",
                             PRAYER_METHOD=method.get().split()[0], PRAYER_ASR=asr.get().split()[0])
            return True
        self.leave = leave

    def page_audio(self):
        self.title.configure(text="Microphone and speaker")
        try:
            import sounddevice as sd
            devs = sd.query_devices()
        except Exception as ex:
            self.label(f"No audio system found ({ex}). You can still type to her.", muted=True)
            return
        mics = ["System default"] + sorted({d["name"] for d in devs if d["max_input_channels"] > 0})
        spks = ["System default"] + sorted({d["name"] for d in devs if d["max_output_channels"] > 0})
        self.label("Microphone:", muted=True)
        mic = self.combo(mics, "System default", 60)
        self.label("Speaker:", muted=True)
        spk = self.combo(spks, "System default", 60)
        meter = tk.Canvas(self.body, width=400, height=14, bg=PANEL, highlightthickness=0)
        res = tk.Label(self.body, text="", fg=MUTED, bg=BG, font=(F, 11))

        def dev_index(name, kind):
            if name == "System default":
                return None
            for i, d in enumerate(devs):
                if d["name"] == name and d[f"max_{kind}_channels"] > 0:
                    return i
            return None

        def test_mic():
            res.configure(text="Speak for 3 seconds…", fg=AMBER)

            def work():
                import numpy as np
                peak = [0.0]
                try:
                    with sd.InputStream(samplerate=16000, channels=1, dtype="float32",
                                        device=dev_index(mic.get(), "input")) as st:
                        t0 = time.time()
                        while time.time() - t0 < 3:
                            a, _ = st.read(1600)
                            lvl = float(np.sqrt(np.mean(a ** 2)))
                            peak[0] = max(peak[0], lvl)
                            self.later(lambda v=lvl: (meter.delete("all"), meter.create_rectangle(
                                0, 0, int(400 * min(1, v * 8)), 14, fill=GREEN, outline="")))
                    ok = peak[0] > 0.01
                    msg = "I can hear you." if ok else "Very quiet: check the microphone or its volume."
                    self.later(lambda: res.configure(text=msg, fg=GREEN if ok else RED))
                except Exception as ex:
                    self.later(lambda: res.configure(text=f"Microphone error: {ex}", fg=RED))
            threading.Thread(target=work, daemon=True).start()

        def test_spk():
            def work():
                try:
                    import numpy as np
                    t = np.arange(int(24000 * 0.6)) / 24000
                    tone = (0.3 * np.sin(2 * np.pi * 660 * t) * np.exp(-3 * t)).astype("float32")
                    sd.play(tone, 24000, device=dev_index(spk.get(), "output"))
                    sd.wait()
                    self.later(lambda: res.configure(text="Did you hear a tone?", fg=MUTED))
                except Exception as ex:
                    self.later(lambda: res.configure(text=f"Speaker error: {ex}", fg=RED))
            threading.Thread(target=work, daemon=True).start()
        row = tk.Frame(self.body, bg=BG)
        row.pack(anchor="w", pady=10)
        self._btn(row, "Test microphone", test_mic, side="left")
        tk.Label(row, text=" ", bg=BG).pack(side="left")
        self._btn(row, "Test speaker", test_spk, side="left")
        meter.pack(anchor="w", pady=4)
        res.pack(anchor="w")

        def leave():
            import settings
            settings.set("mic_device", "" if mic.get() == "System default" else mic.get())
            settings.set("speaker_device", "" if spk.get() == "System default" else spk.get())
            return True
        self.leave = leave

    def page_models(self):
        self.title.configure(text="Voice download")
        self.label("Uziym needs two voice models (about 200 MB, once): her offline English voice (Kokoro) and the "
                   "small speech model that listens for her name.", muted=True)
        bar = ttk.Progressbar(self.body, length=560, mode="determinate", maximum=100)
        bar.pack(anchor="w", pady=14)
        res = tk.Label(self.body, text="", fg=MUTED, bg=BG, font=(F, 11), wraplength=600, justify="left")
        res.pack(anchor="w")
        state = {"ok": False, "running": False}

        def have_all():
            k = all((paths.KOKORO_DIR / f).exists() and (paths.KOKORO_DIR / f).stat().st_size == n
                    for f, n in KOKORO_FILES.items())
            w = any((paths.MODELS_DIR / "whisper").glob("**/model.bin"))
            return k and w

        def work():
            import requests
            try:
                paths.KOKORO_DIR.mkdir(parents=True, exist_ok=True)
                total = sum(KOKORO_FILES.values())
                done = 0
                for f, size in KOKORO_FILES.items():
                    dst = paths.KOKORO_DIR / f
                    if dst.exists() and dst.stat().st_size == size:
                        done += size
                        continue
                    tmp = dst.with_suffix(".part")
                    with requests.get(KOKORO_URL + f, stream=True, timeout=30) as r:
                        r.raise_for_status()
                        with open(tmp, "wb") as out:
                            for chunk in r.iter_content(1 << 16):
                                out.write(chunk)
                                done += len(chunk)
                                pct = 90 * done / total
                                self.later(lambda p=pct: (bar.configure(value=p),
                                                          res.configure(text=f"Voice: {p / 0.9:.0f}%")))
                    if tmp.stat().st_size != size:
                        raise IOError(f"{f} download incomplete")
                    tmp.replace(dst)
                self.later(lambda: res.configure(text="Speech model…"))
                from faster_whisper import download_model
                download_model("tiny.en", cache_dir=str(paths.MODELS_DIR / "whisper"))
                state["ok"] = True
                self.later(lambda: (bar.configure(value=100), res.configure(text="Done.", fg=GREEN)))
            except Exception as ex:
                self.later(lambda: res.configure(text=f"Download failed: {ex}. Check the internet and press Next "
                                                      "to try again.", fg=RED))
            finally:
                state["running"] = False

        if have_all():
            state["ok"] = True
            bar.configure(value=100)
            res.configure(text="Already downloaded.", fg=GREEN)
        else:
            state["running"] = True
            threading.Thread(target=work, daemon=True).start()

        def leave():
            if state["running"]:
                self.say("Please wait for the download to finish.", AMBER)
                return False
            if not state["ok"]:
                state["running"] = True
                threading.Thread(target=work, daemon=True).start()
                self.say("Retrying the download…", AMBER)
                return False
            return True
        self.leave = leave

    def page_system(self):
        self.title.configure(text="Start-up and shortcuts")
        auto = self.check("Start Uziym when I log in (it waits quietly in the tray / top bar)", True)
        talk = "Ctrl+Alt+J" if paths.IS_WINDOWS else "Super+J"
        dictate = "Ctrl+Alt+Shift+J" if paths.IS_WINDOWS else "Super+Shift+J"
        hk = self.check(f"Keyboard shortcuts: {talk} = talk / stop,  {dictate} = dictation", True)
        perm = None
        if paths.IS_LINUX:
            perm = self.check("Allow typing for me (GNOME will show one permission pop-up: click Allow)", True)
        self.label("You can change all of this later in Settings.", muted=True, size=10)

        def leave():
            try:
                if paths.IS_WINDOWS:
                    import win_platform
                    win_platform.set_autostart(auto.get())
                elif paths.IS_LINUX:
                    _linux_integration(auto.get(), hk.get(), perm.get() if perm else False)
            except Exception as ex:
                self.say(f"Couldn't set this up: {ex}", RED)
                return False
            self.vals["HOTKEYS"] = "1" if hk.get() else "0"
            return True
        self.leave = leave

    def page_done(self):
        self.title.configure(text="All set!")
        name = self.vals.get("ASSISTANT_NAME", "Fatima")
        talk = "Ctrl+Alt+J" if paths.IS_WINDOWS else "Super+J"
        self.label(f"Say \"Hey {name}\", press {talk}, or type in the window. Try:")
        for t in ("\"What's the weather?\"", "\"Remind me in 10 minutes to call Ali\"", "\"Open YouTube\"",
                  "\"Set volume to 40\"", "\"Start typing\" (dictation)"):
            self.label("   •  " + t, muted=True)
        self.label(f"Settings file: {paths.CONF_FILE}\nYour data: {paths.DATA_DIR}", muted=True, size=9)

    def finish(self):
        self.vals["SETUP_DONE"] = "1"
        paths.save_config(self.vals)
        self.done = True
        self.w.destroy()


def _linux_integration(autostart, hotkeys, typing_perm):
    import subprocess
    exe = f"{paths.CODE / 'start-jarvis.sh'} --gui" if not paths.FROZEN else os.path.abspath(os.sys.argv[0])
    auto_file = os.path.expanduser("~/.config/autostart/uziym.desktop")
    if autostart:
        os.makedirs(os.path.dirname(auto_file), exist_ok=True)
        with open(auto_file, "w") as f:
            f.write(f"[Desktop Entry]\nType=Application\nName=Uziym\nExec={exe} --minimized\n"
                    f"Icon={paths.CODE / 'assets' / 'uziym.png'}\nX-GNOME-Autostart-Delay=10\n")
    elif os.path.exists(auto_file):
        os.remove(auto_file)
    if hotkeys:
        subprocess.run(["/usr/bin/python3", str(paths.CODE / "hotkey.py"), "--install"], capture_output=True)
    if typing_perm and not paths.data("portal_token").exists():
        subprocess.Popen(["/usr/bin/python3", str(paths.CODE / "type_helper.py"), ""])


def run(root):
    """Show the wizard (modal). True when finished."""
    from tkinter import messagebox  # noqa: F401  (used via tk.messagebox)
    tk.messagebox = __import__("tkinter.messagebox").messagebox
    wz = Wizard(root)
    root.wait_window(wz.w)
    return wz.done


if __name__ == "__main__":
    r = tk.Tk()
    r.withdraw()
    print("finished" if run(r) else "cancelled")
