#!/usr/bin/env python3
"""
jarvis_gui.py — desktop window for Uziym / Fatima (Tkinter).

Uses the same engine and fixes as the terminal version (jarvis_groq.py):
Groq LLM + Groq Whisper, Kokoro / Urdu neural voices, wake word, PC control, ...

  Talk button / F2 / Ctrl+Space / Super+J : talk (stops by itself when you stop talking)
  "Hey Fatima"                            : wake word (toggle in the window or Settings)
  Dictation button / Super+Shift+J        : type what you say into any app
  Type + Enter                            : text question
Run:  ~/jarvis/start-jarvis.sh --gui      (or the Uziym app-menu entry)
"""
import math
import os
import queue
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

HOME = Path(__file__).resolve().parent
sys.path.insert(0, str(HOME))
os.chdir(HOME)

from dotenv import dotenv_values  # noqa: E402

_conf = dotenv_values(HOME / "jarvis.conf")
GUI_ARGS = sys.argv[1:]                         # e.g. --minimized (saved before we reset argv)
import settings  # noqa: E402

_saved = settings._load()
WAKE_DEFAULT = str(_saved.get("wake_word", _conf.get("WAKE_WORD_ENABLED") or "1")).lower() in ("1", "true")
os.environ["WAKE_WORD_ENABLED"] = "1"          # always start the mic listener; the window toggles it
sys.argv = [str(HOME / "jarvis_groq.py")]       # voice mode
import jarvis_groq as J  # noqa: E402  (applies all patches; does not start the CLI)

import tkinter as tk  # noqa: E402
from tkinter import messagebox  # noqa: E402

try:
    import arabic_reshaper
    from bidi.algorithm import get_display

    def shape(t):
        return get_display(arabic_reshaper.reshape(t))
except Exception:  # pragma: no cover
    def shape(t):
        return t

URDU_RX = re.compile(r"[؀-ۿ]")
# Colour emoji crash Tk on Linux (X error BadLength) -> strip them before display
EMOJI_RX = re.compile("[\U0001F000-\U0001FFFF⌀-⏿☀-➿⬀-⯿️‍]")

# ---------------------------------------------------------------- theme
BG, PANEL, BORDER = "#0b1220", "#111a2e", "#1e2a44"
TEXT, MUTED = "#e5e7eb", "#8b97ad"
CYAN, GREEN, AMBER, RED, VIOLET, SKY = "#22d3ee", "#34d399", "#fbbf24", "#f87171", "#a78bfa", "#38bdf8"
THEMES = {   # BG, panels, borders, accent (Ready / Talk); the state colours stay the same
    "midnight": {"BG": "#0b1220", "PANEL": "#111a2e", "BORDER": "#1e2a44", "CYAN": "#22d3ee"},
    "ocean": {"BG": "#06171f", "PANEL": "#0b2530", "BORDER": "#15394a", "CYAN": "#38bdf8"},
    "sakura": {"BG": "#170c14", "PANEL": "#24121e", "BORDER": "#3b1f30", "CYAN": "#f472b6"},
    "emerald": {"BG": "#06140e", "PANEL": "#0c2118", "BORDER": "#173627", "CYAN": "#2dd4bf"},
}
STATE_COLOR = {"Starting": MUTED, "Ready": CYAN, "Listening": GREEN, "Transcribing": AMBER,
               "Thinking": AMBER, "Speaking": SKY, "Dictation": VIOLET, "Offline": RED, "Error": RED,
               "Wake off": MUTED}
TRAY_STATE = {"Starting": "starting", "Ready": "ready", "Listening": "listening", "Transcribing": "transcribing",
              "Thinking": "thinking", "Speaking": "speaking", "Dictation": "dictation", "Offline": "offline",
              "Error": "offline", "Wake off": "off"}
FONT = ("Noto Sans", 11)
FONT_B = ("Noto Sans", 11, "bold")
FONT_UR = ("Noto Naskh Arabic", 15)
SMALL = ("Noto Sans", 10)


def blend(c1, c2, f):
    a = [int(c1[i:i + 2], 16) for i in (1, 3, 5)]
    b = [int(c2[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{int(a[i] + (b[i] - a[i]) * f):02x}" for i in range(3))


# ---------------------------------------------------------------- engine
class Engine:
    """Builds the jarvise components (same as main.run_jarvis) and answers questions."""

    def __init__(self, ui_queue):
        self.q = ui_queue
        self.ready = False
        self.busy = False
        self.pipeline = None
        self.jobs = queue.Queue()

    def start(self):
        threading.Thread(target=self._init, daemon=True).start()

    def _init(self):
        try:
            from core.logger import setup_logging
            from core.hardware import detect_hardware
            from core.config import load_config
            from brain.agent import ReActAgent
            from brain.router import CommandRouter, RouteType
            from brain.providers import create_cloud_provider
            from brain.hitl import set_confirmation_callback
            from memory import MemoryManager

            setup_logging(verbose=False)
            hw = detect_hardware()
            self.config = load_config(hw.vram_total_mb)
            self.RouteType = RouteType
            llm = create_cloud_provider("groq", J.GROQ_KEY, J.GROQ_MODEL)
            self.memory = MemoryManager(self.config)
            tools = J.jmain.create_tools_registry()
            self.agent = ReActAgent(llm_client=llm, tool_registry=tools)
            self.router = CommandRouter(tool_registry=tools)
            set_confirmation_callback(self._confirm)
            self.q.put(("sys", "Loading voice…"))
            try:
                from voice.pipeline import VoicePipeline
                self.pipeline = VoicePipeline(stt_model=self.config.stt_model, stt_device="cpu")
                self.pipeline.on_transcription(lambda text, conf: self.submit(text, speak=True))
                self.pipeline.start()
            except Exception as e:
                self.pipeline = None
                self.q.put(("sys", f"Voice unavailable ({e}). Text chat still works."))
            threading.Thread(target=self._worker, daemon=True).start()
            self.ready = True
            self.q.put(("ready", None))
        except Exception as e:
            self.q.put(("error", f"Startup failed: {e}"))

    # HITL confirmation from a worker thread -> ask on the Tk thread and wait
    def _confirm(self, message, risk_level="yellow"):
        level = 3 if str(getattr(risk_level, "value", risk_level)).lower() == "red" else 2
        return J.permissions.request(str(message), "", level)

    def submit(self, text, speak):
        text = (text or "").strip()
        if text:
            self.jobs.put((text, speak))

    def _worker(self):
        while True:
            text, speak = self.jobs.get()
            self.q.put(("user", text))
            self.busy = True
            try:
                ctx = self.memory.format_context_for_prompt(text) if len(text.split()) > 4 else None
                r = self.router.route(text)
                if r.route_type == self.RouteType.DIRECT_TOOL:
                    resp = self.router.execute_direct(r)
                elif r.route_type == self.RouteType.CHAIN:
                    resp = self.router.execute_chain(r, text)
                else:
                    resp = self.agent.run(text, memory_context=ctx)
            except Exception as e:
                resp = f"Sorry, something went wrong: {e}"
            finally:
                self.busy = False
            resp = (resp or "").strip() or "Sorry, I didn't get an answer."
            self.q.put(("jarvis", resp))
            if speak and self.pipeline is not None:
                self.pipeline.speak_streaming(resp)
            try:
                self.memory.save_conversation(text, resp)
            except Exception:
                pass

    def toggle_talk(self):
        if not self.pipeline:
            return
        if J.PTT.recording:
            threading.Thread(target=J.PTT.release, daemon=True).start()
        else:
            threading.Thread(target=J.arm_listening, args=("button",), daemon=True).start()

    def stop_speaking(self):
        if self.pipeline:
            threading.Thread(target=self.pipeline.stop_speaking, daemon=True).start()


# ---------------------------------------------------------------- window
class App:
    def __init__(self, root):
        self.root = root
        self.q = queue.Queue()
        self.engine = Engine(self.q)
        self.state = "Starting"
        self.transcribing_until = 0.0
        self.phase = 0.0
        self.listen_source = ""
        self.tray = None
        self.tray_state = ""
        self.hidden = False
        self.lists_open = False
        self.settings_win = None
        self._blend_cache = {}
        J.PTT.listeners.append(self._on_ptt)
        J.reminders.LISTENERS.append(lambda text: self.q.put(("sys", text)))
        J.UI_LISTENERS.append(lambda kind, text: self.q.put(("ui", (kind, text))))
        J.lists_memory.LISTENERS.append(lambda: self.q.put(("lists", None)))
        J.CONTROL_HANDLERS["show"] = lambda: (self.q.put(("show", None)), "shown")[1]
        J.permissions.CONFIRMER[0] = self.confirm
        J.identity.on_change(lambda changed: self.q.put(("identity", changed)))

        root.title(J.APP_NAME)
        root.geometry("860x700")
        root.minsize(620, 520)
        root.configure(bg=BG)

        # header: orb + titles + mic meter
        head = tk.Frame(root, bg=BG)
        head.pack(fill="x", padx=18, pady=(12, 4))
        self.orb = tk.Canvas(head, width=132, height=132, bg=BG, highlightthickness=0)
        self.orb.pack(side="left")
        titles = tk.Frame(head, bg=BG)
        titles.pack(side="left", padx=14, fill="x", expand=True)
        self.title_lbl = tk.Label(titles, text=".".join(J.APP_NAME.upper()), fg=TEXT, bg=BG,
                                  font=("Noto Sans", 22, "bold"))
        self.title_lbl.pack(anchor="w")
        self.name_lbl = tk.Label(titles, text=f"{J.ASSISTANT_NAME} · your Jarvis", fg=MUTED, bg=BG, font=SMALL)
        self.name_lbl.pack(anchor="w")
        self.status = tk.Label(titles, text="Starting…", fg=MUTED, bg=BG, font=FONT, anchor="w", justify="left",
                               wraplength=480)
        self.status.pack(anchor="w", fill="x", pady=(4, 0))
        self.sub = tk.Label(titles, text="", fg=MUTED, bg=BG, font=("Noto Sans", 9), anchor="w")
        self.sub.pack(anchor="w")
        mf = tk.Frame(head, bg=BG)
        mf.pack(side="right", anchor="n", pady=(18, 0))
        tk.Label(mf, text="mic", fg=MUTED, bg=BG, font=("Noto Sans", 9)).pack(side="left", padx=6)
        self.meter = tk.Canvas(mf, width=110, height=10, bg=PANEL, highlightthickness=0)
        self.meter.pack(side="left")

        # toolbar
        bar = tk.Frame(root, bg=BG)
        bar.pack(fill="x", padx=18, pady=(2, 4))
        self.dict_btn = self._button(bar, "Dictation", self.toggle_dictation)
        self.lists_btn = self._button(bar, "Lists", self.toggle_lists)
        self._button(bar, "Settings", self.open_settings)
        self._button(bar, "Stop speaking", self.engine.stop_speaking)
        self._button(bar, "Clear", self.clear)
        tk.Label(bar, text="Super+J talk  ·  Super+Shift+J dictation", fg=MUTED, bg=BG,
                 font=("Noto Sans", 9)).pack(side="right")

        # bottom rows are packed first (side=bottom) so they never get pushed off-screen
        opt = tk.Frame(root, bg=BG)
        opt.pack(side="bottom", fill="x", padx=18, pady=(0, 12))
        row = tk.Frame(root, bg=BG)
        row.pack(side="bottom", fill="x", padx=18, pady=(4, 6))

        # middle: chat + (optional) lists panel
        mid = tk.Frame(root, bg=BG)
        mid.pack(fill="both", expand=True, padx=18, pady=6)
        self.lists_panel = tk.Frame(mid, bg=PANEL, width=250, highlightthickness=1, highlightbackground=BORDER)
        box = tk.Frame(mid, bg=BORDER, padx=1, pady=1)
        box.pack(side="left", fill="both", expand=True)
        self.chat_box = box
        self.chat = tk.Text(box, bg=PANEL, fg=TEXT, wrap="word", font=FONT, relief="flat",
                            padx=14, pady=12, insertbackground=TEXT, state="disabled",
                            spacing1=2, spacing3=6, cursor="arrow", height=8, width=30,
                            highlightthickness=0, bd=0)
        sb = tk.Scrollbar(box, command=self.chat.yview, bg=PANEL, troughcolor=PANEL,
                          relief="flat", bd=0, width=10)
        self.chat.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.chat.pack(side="left", fill="both", expand=True)
        self.chat.tag_configure("you_l", foreground=MUTED, font=FONT_B, spacing1=10)
        self.chat.tag_configure("jar_l", foreground=CYAN, font=FONT_B, spacing1=10)
        self.chat.tag_configure("you", foreground=TEXT)
        self.chat.tag_configure("jar", foreground="#f8fafc")
        self.chat.tag_configure("sys", foreground=MUTED, font=("Noto Sans", 10, "italic"))
        self.chat.tag_configure("typed", foreground=VIOLET, font=("Noto Sans", 10))
        self.chat.tag_configure("urdu", font=FONT_UR, justify="right")

        # input row
        self.talk = tk.Button(row, text="●  Talk", command=self.engine.toggle_talk, font=FONT_B,
                              bg=CYAN, fg=BG, activebackground=GREEN, relief="flat", bd=0,
                              padx=16, pady=7, cursor="hand2")
        self.talk.pack(side="left")
        ef = tk.Frame(row, bg=BORDER, padx=1, pady=1)
        ef.pack(side="left", fill="x", expand=True, padx=10)
        self.entry = tk.Entry(ef, bg=PANEL, fg=TEXT, insertbackground=TEXT, relief="flat",
                              font=("Noto Sans", 12))
        self.entry.pack(fill="x", ipady=7, padx=8)
        self.entry.bind("<Return>", self.send)
        tk.Button(row, text="Send", command=self.send, font=FONT_B, bg=BORDER, fg=TEXT,
                  activebackground=CYAN, relief="flat", bd=0, padx=14, pady=7,
                  cursor="hand2").pack(side="left")

        # options row
        self.wake_var = tk.BooleanVar(value=WAKE_DEFAULT)
        self.speak_var = tk.BooleanVar(value=True)
        J.WAKE_STATE["enabled"] = WAKE_DEFAULT
        self.conv_var = tk.BooleanVar(value=J.FOLLOW["enabled"])
        self.opt_checks = []
        for text, var, cmd in [(f"Wake word “Hey {J.ASSISTANT_NAME}”", self.wake_var, self._wake_toggle),
                               ("Conversation mode", self.conv_var, self._conv_toggle),
                               ("Speak typed answers", self.speak_var, None)]:
            cb = self._check(opt, text, var, cmd)
            cb.pack(side="left", padx=(0, 14))
            self.opt_checks.append(cb)
        self.model_lbl = tk.Label(opt, text="", fg=MUTED, bg=BG, font=("Noto Sans", 9))
        self.model_lbl.pack(side="right")

        for seq in ("<F2>", "<Control-space>"):
            root.bind(seq, lambda e: self.engine.toggle_talk())
        root.bind("<Escape>", lambda e: self.engine.stop_speaking())
        root.protocol("WM_DELETE_WINDOW", self.on_close)

        self.add("sys", f"Starting {J.APP_NAME}… the first launch can take up to a minute.")
        self.engine.start()
        self.entry.focus_set()
        self.start_tray()
        if (J.identity.get("theme") or "midnight") != "midnight":
            self.apply_theme(J.identity.get("theme"))
        threading.Thread(target=self._net_watch, daemon=True).start()
        self.root.after(3000, self._clip_watch)
        self.tick()

    # ------------------------------------------------ small widgets
    def _button(self, parent, text, cmd):
        b = tk.Button(parent, text=text, command=cmd, font=SMALL, bg=PANEL, fg=TEXT, activebackground=BORDER,
                      activeforeground=TEXT, relief="flat", bd=0, padx=12, pady=4, cursor="hand2",
                      highlightthickness=0)
        b.pack(side="left", padx=(0, 8))
        return b

    def _check(self, parent, text, var, cmd):
        return tk.Checkbutton(parent, text=text, variable=var, command=cmd, bg=parent["bg"], fg=MUTED,
                              selectcolor=PANEL, activebackground=parent["bg"], activeforeground=TEXT,
                              font=SMALL, highlightthickness=0, bd=0, anchor="w")

    # ------------------------------------------------ chat helpers
    def _urdu_lines(self, text):
        """Right-to-left text is reversed for display, so Tk's own wrapping would put the FIRST
        words on the LAST line. Wrap the logical text to the chat width first, then shape each line."""
        import tkinter.font as tkfont
        if not hasattr(self, "_ur_font"):
            self._ur_font = tkfont.Font(font=FONT_UR)
        width = max(200, self.chat.winfo_width() - 50)
        out = []
        for para in text.split("\n"):
            cur = ""
            for w in para.split():
                cand = f"{cur} {w}".strip()
                if cur and self._ur_font.measure(shape(cand)) > width:
                    out.append(shape(cur))
                    cur = w
                else:
                    cur = cand
            out.append(shape(cur))
        return out

    def add(self, who, text):
        text = EMOJI_RX.sub("", text).strip()
        self.chat.configure(state="normal")
        if who in ("sys", "typed"):
            if URDU_RX.search(text):
                for line in self._urdu_lines(text):
                    self.chat.insert("end", line + "\n", (who, "urdu"))
            else:
                self.chat.insert("end", text + "\n", who)
        else:
            self.chat.insert("end", ("You" if who == "user" else J.ASSISTANT_NAME) + "\n",
                             "you_l" if who == "user" else "jar_l")
            tag = "you" if who == "user" else "jar"
            if URDU_RX.search(text):
                for line in self._urdu_lines(text):
                    self.chat.insert("end", line + "\n", (tag, "urdu"))
            else:
                self.chat.insert("end", text + "\n", tag)
        self.chat.configure(state="disabled")
        self.chat.see("end")

    def clear(self):
        self.chat.configure(state="normal")
        self.chat.delete("1.0", "end")
        self.chat.configure(state="disabled")

    def send(self, event=None):
        text = self.entry.get().strip()
        if not text:
            return
        if not self.engine.ready:
            self.add("sys", "Still starting up — one moment.")
            return
        self.entry.delete(0, "end")
        self.engine.submit(text, speak=self.speak_var.get())

    def _wake_toggle(self):
        J.WAKE_STATE["enabled"] = self.wake_var.get()
        settings.set("wake_word", "1" if self.wake_var.get() else "0")
        self.tray_send(f"wake {int(self.wake_var.get())}")

    def _conv_toggle(self):
        J.FOLLOW["enabled"] = self.conv_var.get()
        settings.set("conversation_mode", "1" if self.conv_var.get() else "0")

    def _on_ptt(self, event, source):          # called from audio threads
        if event == "processing":
            self.transcribing_until = time.time() + 6
        elif event == "cancelled":
            self.transcribing_until = 0
        elif event == "listening":
            self.listen_source = source

    def toggle_dictation(self):
        if not self.engine.ready or not self.engine.pipeline:
            self.add("sys", "Dictation needs the voice engine; wait until it's ready.")
            return
        threading.Thread(target=J.hotkey_dictate, daemon=True).start()

    # ------------------------------------------------ lists panel
    def toggle_lists(self):
        self.lists_open = not self.lists_open
        if self.lists_open:
            self.lists_panel.pack(side="right", fill="y", padx=(10, 0), before=self.chat_box)
            self.lists_panel.pack_propagate(False)
            self.render_lists()
        else:
            self.lists_panel.pack_forget()
        self.lists_btn.configure(bg=BORDER if self.lists_open else PANEL)

    def render_lists(self):
        p = self.lists_panel
        for w in p.winfo_children():
            w.destroy()
        tk.Label(p, text="Lists", fg=TEXT, bg=PANEL, font=FONT_B).pack(anchor="w", padx=12, pady=(10, 4))
        data = J.lists_memory.get_lists()
        names = ["to-do", "shopping"] + sorted(k for k in data if k not in ("to-do", "shopping"))
        body = tk.Frame(p, bg=PANEL)
        body.pack(fill="both", expand=True, padx=8)
        for name in names:
            items = data.get(name) or []
            if name not in ("to-do", "shopping") and not items:
                continue
            tk.Label(body, text=f"{name.capitalize()}  ({len(items)})", fg=CYAN, bg=PANEL,
                     font=("Noto Sans", 10, "bold")).pack(anchor="w", pady=(8, 2), padx=4)
            if not items:
                tk.Label(body, text="empty", fg=MUTED, bg=PANEL, font=("Noto Sans", 9, "italic")).pack(anchor="w",
                                                                                                    padx=8)
            for it in items:
                var = tk.BooleanVar(value=False)
                cb = self._check(body, it if not URDU_RX.search(it) else shape(it), var, None)
                cb.configure(bg=PANEL, activebackground=PANEL, fg=TEXT, wraplength=200, justify="left")
                cb.configure(command=lambda n=name, i=it: self.root.after(
                    350, lambda: J.lists_memory.list_remove({"list": n, "item": i})))
                cb.pack(anchor="w", padx=4)
        add = tk.Frame(p, bg=PANEL)
        add.pack(fill="x", side="bottom", padx=8, pady=10)
        self.list_choice = tk.StringVar(value=getattr(self, "list_choice_val", "to-do"))
        om = tk.OptionMenu(add, self.list_choice, *names)
        om.configure(bg=BORDER, fg=TEXT, activebackground=BORDER, highlightthickness=0, relief="flat", font=SMALL)
        om["menu"].configure(bg=PANEL, fg=TEXT)
        om.pack(fill="x")
        e = tk.Entry(add, bg=BG, fg=TEXT, insertbackground=TEXT, relief="flat", font=SMALL)
        e.pack(fill="x", pady=(6, 0), ipady=4)

        def do_add(event=None):
            if e.get().strip():
                self.list_choice_val = self.list_choice.get()
                J.lists_memory.list_add({"list": self.list_choice.get(), "item": e.get().strip()})
        e.bind("<Return>", do_add)
        tk.Label(add, text="Type an item, press Enter. Tick an item when it's done.", fg=MUTED, bg=PANEL,
                 font=("Noto Sans", 8), wraplength=220, justify="left").pack(anchor="w", pady=(4, 0))
        n_facts = len(J.lists_memory.facts())
        mem = tk.Frame(p, bg=PANEL)
        mem.pack(fill="x", side="bottom", padx=12)
        tk.Label(mem, text=f"Remembered facts: {n_facts}", fg=MUTED, bg=PANEL, font=("Noto Sans", 9)).pack(
            side="left")
        if n_facts:
            tk.Button(mem, text="show", font=("Noto Sans", 9), bg=PANEL, fg=CYAN, relief="flat", bd=0,
                      activebackground=PANEL, cursor="hand2",
                      command=lambda: self.add("jarvis", J.lists_memory.list_memories())).pack(side="left", padx=6)

    # ------------------------------------------------ settings dashboard
    def _style_ttk(self):
        from tkinter import ttk
        st = ttk.Style(self.root)
        try:
            st.theme_use("clam")
        except tk.TclError:
            pass
        st.configure("TNotebook", background=BG, borderwidth=0)
        st.configure("TNotebook.Tab", background=PANEL, foreground=MUTED, padding=(12, 6), borderwidth=0)
        st.map("TNotebook.Tab", background=[("selected", BORDER)], foreground=[("selected", TEXT)])
        st.configure("TFrame", background=BG)
        st.configure("TCombobox", fieldbackground=PANEL, background=BORDER, foreground=TEXT, arrowcolor=TEXT)
        st.map("TCombobox", fieldbackground=[("readonly", PANEL)], foreground=[("readonly", TEXT)])
        st.configure("Horizontal.TScale", background=BG, troughcolor=PANEL)
        return st

    def open_settings(self):
        from tkinter import ttk
        if self.settings_win is not None and self.settings_win.winfo_exists():
            self.settings_win.lift()
            return
        self._style_ttk()
        w = tk.Toplevel(self.root, bg=BG)
        w.title(f"{J.APP_NAME} settings")
        w.geometry("660x700")
        w.minsize(560, 520)
        self.settings_win = w
        nb = ttk.Notebook(w)
        nb.pack(fill="both", expand=True, padx=12, pady=(12, 0))
        pad = {"padx": 16, "anchor": "w"}

        def tab(title):
            f = tk.Frame(nb, bg=BG)
            nb.add(f, text=title)
            return f

        def head(parent, text):
            tk.Label(parent, text=text, fg=TEXT, bg=BG, font=FONT_B).pack(pady=(12, 2), **pad)

        def note(parent, text):
            tk.Label(parent, text=text, fg=MUTED, bg=BG, font=("Noto Sans", 9), justify="left",
                     wraplength=560).pack(**pad)

        def entry(parent, label, value, width=40):
            row = tk.Frame(parent, bg=BG)
            row.pack(fill="x", pady=3, **pad)
            tk.Label(row, text=label, fg=MUTED, bg=BG, font=SMALL, width=16, anchor="w").pack(side="left")
            e = tk.Entry(row, bg=PANEL, fg=TEXT, insertbackground=TEXT, relief="flat", font=SMALL, width=width)
            e.insert(0, value)
            e.pack(side="left", ipady=4, fill="x", expand=True)
            return e

        def combo(parent, label, values, current, width=34):
            row = tk.Frame(parent, bg=BG)
            row.pack(fill="x", pady=3, **pad)
            tk.Label(row, text=label, fg=MUTED, bg=BG, font=SMALL, width=16, anchor="w").pack(side="left")
            var = tk.StringVar(value=current)
            cb = ttk.Combobox(row, textvariable=var, values=values, state="readonly", width=width, font=SMALL)
            cb.pack(side="left")
            return var, cb

        def radios(parent, options, current, command):
            var = tk.StringVar(value=current)
            for val, text in options:
                tk.Radiobutton(parent, text=text, value=val, variable=var, command=lambda: command(var.get()),
                               bg=BG, fg=MUTED, selectcolor=PANEL, activebackground=BG, activeforeground=TEXT,
                               font=SMALL, highlightthickness=0, bd=0, wraplength=540,
                               justify="left").pack(pady=1, **pad)
            return var

        def check(parent, text, key, after=None, value=None):
            var = tk.BooleanVar(value=settings.get_bool(key) if value is None else value)

            def flip():
                settings.set(key, "1" if var.get() else "0")
                if after:
                    after(var.get())
            self._check(parent, text, var, flip).pack(pady=2, **pad)
            return var

        def button(parent, text, cmd, side=None):
            b = tk.Button(parent, text=text, command=cmd, font=SMALL, bg=PANEL, fg=TEXT, relief="flat", bd=0,
                          padx=12, pady=4, activebackground=BORDER, cursor="hand2")
            if side:
                b.pack(side=side, padx=(0, 8))
            else:
                b.pack(pady=(8, 0), **pad)
            return b

        # ---- Identity
        t = tab("Identity")
        head(t, "Who is your assistant?")
        e_name = entry(t, "Name", J.identity.name())
        e_app = entry(t, "App name", J.identity.app_name())
        e_wake = entry(t, "Wake words", J.identity.get("wake_names") or J.identity.name().lower())
        note(t, "She wakes when a sentence starts with one of these (comma-separated), e.g. “fatima, luna”.")
        e_greet = entry(t, "Greeting", J.identity.greeting())
        head(t, "Personality")
        pers = tk.Text(t, height=3, bg=PANEL, fg=TEXT, insertbackground=TEXT, relief="flat", font=SMALL, wrap="word")
        pers.insert("1.0", J.identity.get("personality") or J.identity.FIELDS["personality"][1])
        pers.pack(fill="x", padx=16)
        head(t, "Answers")
        style_var = radios(t, [("short", "Short (1-2 sentences, best for voice)"), ("normal", "Normal (up to 4)"),
                               ("detailed", "Detailed (when the question needs it)")],
                           J.identity.get("response_style") or "short", lambda v: None)
        lang_var = radios(t, [("auto", "Reply in the language I speak (English / Urdu)"),
                              ("en", "Always English"), ("ur", "Always Urdu")],
                          J.identity.get("reply_language") or "auto", lambda v: None)

        def save_identity():
            changed = J.identity.update(
                assistant_name=e_name.get().strip() or "Fatima", app_name=e_app.get().strip() or "Uziym",
                wake_names=e_wake.get().strip(), greeting=e_greet.get().strip(),
                personality=pers.get("1.0", "end").strip(), response_style=style_var.get(),
                reply_language=lang_var.get())
            self.add("sys", "Saved: " + (", ".join(sorted(changed)) if changed else "no changes") + ".")
        button(t, "Save identity", save_identity)

        # ---- Voice
        t = tab("Voice")
        head(t, "English voice")
        eng = radios(t, [("kokoro", "Kokoro - offline, on this laptop (default)"),
                         ("groq", "Groq Orpheus - online, more natural (needs a one-time OK in your Groq account)")],
                     settings.get("english_voice"), lambda v: settings.set("english_voice", v))
        kv = J.identity.KOKORO_VOICES
        kvar, _ = combo(t, "Kokoro voice", [f"{k}  -  {v}" for k, v in kv.items()],
                        next((f"{k}  -  {v}" for k, v in kv.items() if k == J.identity.get("tts_voice")), ""))
        gvar, _ = combo(t, "Groq voice", ["hannah", "autumn", "diana", "austin", "daniel", "troy"],
                        settings.get("groq_tts_voice") or "hannah")
        head(t, "Speaking speed")
        speed = tk.DoubleVar(value=J.identity.speech_speed())
        tk.Scale(t, from_=0.7, to=1.4, resolution=0.05, orient="horizontal", variable=speed, length=320,
                 bg=BG, fg=TEXT, troughcolor=PANEL, highlightthickness=0, bd=0).pack(**pad)
        head(t, "Urdu voice")
        uv = J.identity.URDU_VOICES
        uvar, _ = combo(t, "Urdu voice", [f"{k}  -  {v}" for k, v in uv.items()],
                        next((f"{k}  -  {v}" for k, v in uv.items() if k == J.identity.get("urdu_voice")), ""))
        pitch = tk.IntVar(value=int(re.sub(r"[^\d-]", "", J.identity.get("urdu_pitch") or "+32") or 0))
        rate = tk.IntVar(value=int(re.sub(r"[^\d-]", "", J.identity.get("urdu_rate") or "+10") or 0))
        for label, var, lo, hi in (("Urdu pitch (Hz)", pitch, -20, 60), ("Urdu speed (%)", rate, -30, 40)):
            row = tk.Frame(t, bg=BG)
            row.pack(fill="x", **pad)
            tk.Label(row, text=label, fg=MUTED, bg=BG, font=SMALL, width=16, anchor="w").pack(side="left")
            tk.Scale(row, from_=lo, to=hi, orient="horizontal", variable=var, length=260, bg=BG, fg=TEXT,
                     troughcolor=PANEL, highlightthickness=0, bd=0).pack(side="left")

        def save_voice():
            settings.set("groq_tts_voice", gvar.get())
            J.identity.update(tts_voice=kvar.get().split()[0] if kvar.get() else "bf_emma",
                              speech_speed=f"{speed.get():.2f}", urdu_voice=uvar.get().split()[0] if uvar.get()
                              else "ur-IN-GulNeural", urdu_pitch=f"{pitch.get():+d}Hz", urdu_rate=f"{rate.get():+d}%")
            self.add("sys", "Voice settings saved.")
        bar = tk.Frame(t, bg=BG)
        bar.pack(fill="x", pady=10, **pad)
        button(bar, "Save voice", save_voice, side="left")
        button(bar, "Test English", lambda: (save_voice(), J.say(
            f"Hello, I am {J.ASSISTANT_NAME}. This is how I sound.", show=False)), side="left")
        button(bar, "Test Urdu", lambda: (save_voice(), J.say(
            f"السلام علیکم، میں {J.ASSISTANT_NAME} ہوں۔ آپ کی کیا مدد کر سکتی ہوں؟", show=False)), side="left")

        # ---- Listening
        t = tab("Listening")
        head(t, "Listening")
        self.wake_var2 = check(t, f"Continuous listening: wake word “Hey {J.ASSISTANT_NAME}”", "wake_word",
                               lambda v: (self.wake_var.set(v), self._wake_toggle()), value=self.wake_var.get())
        check(t, "Conversation mode (listen for a follow-up without the wake word)", "conversation_mode",
              lambda v: (self.conv_var.set(v), self._conv_toggle()), value=self.conv_var.get())
        note(t, "Interrupt her any time: start talking, press Super+J, or Esc.")
        head(t, "Devices")
        devs = J.audio_devices()
        mics = ["System default"] + [n for i, n, mi, mo in devs if mi > 0]
        spks = ["System default"] + [n for i, n, mi, mo in devs if mo > 0]
        mvar, _ = combo(t, "Microphone", mics, settings.get("mic_device") or "System default", 40)
        svar, _ = combo(t, "Speaker", spks, settings.get("speaker_device") or "System default", 40)

        def save_devices():
            settings.set("mic_device", "" if mvar.get() == "System default" else mvar.get())
            settings.set("speaker_device", "" if svar.get() == "System default" else svar.get())
            J.apply_audio_devices()
            self.add("sys", "Devices saved. The speaker changes now; the microphone after a restart of Uziym.")
        button(t, "Save devices", save_devices)

        # ---- Alerts
        t = tab("Alerts")
        head(t, "On her own")
        check(t, f"Prayer alerts ({os.environ.get('PRAYER_ALERT_MINUTES', '10')} minutes before each prayer)",
              "prayer_alerts")
        check(t, "Morning briefing when the laptop starts (before noon)", "briefing_on_start")
        check(t, "Battery warnings (20% and 10%)", "battery_alerts")
        method = (os.environ.get("PRAYER_METHOD") or "karachi").capitalize()
        asr = (os.environ.get("PRAYER_ASR") or "hanafi").capitalize()
        note(t, f"City: {os.environ.get('CITY', 'Lahore')}  ·  Prayer times: {method} method, {asr} Asr. "
                "Change them in ~/jarvis/jarvis.conf.")

        # ---- Permissions
        t = tab("Permissions")
        head(t, "What she may do")
        note(t, "Level 1, automatic: open apps, read system information, screenshots, media, read files.\n"
                "Level 2, asks you (Yes / No): terminal commands, editing / moving files, installing packages, "
                "system settings, submitting web forms.\n"
                "Level 3, you must type “yes”: deleting files, shutdown / restart, closing programs by force, "
                "anything outside the allowed folders.")
        head(t, "Allowed folders")
        note(t, ", ".join(str(d) for d in J.permissions.allowed_dirs()) +
             "\n(ALLOWED_DIRS in jarvis.conf. Hidden folders and Uziym's own data always need level 3.)")
        button(t, "Show recent decisions", lambda: self.add("sys", self._recent_actions()))

        # ---- Appearance
        t = tab("Appearance")
        head(t, "Theme")
        radios(t, [(k, k.capitalize()) for k in THEMES], J.identity.get("theme") or "midnight",
               lambda v: (J.identity.update(theme=v), self.apply_theme(v)))

        # ---- About
        t = tab("About")
        head(t, J.APP_NAME)
        note(t, f"Main model: {J.GROQ_MODEL}  ·  Backup: {J.groq_llm.backup_model() or 'off'}\n"
                "Shortcuts: Super+J talk / stop  ·  Super+Shift+J dictation on/off\n"
                "Everything is explained in ~/jarvis/README.md.")
        tk.Button(w, text="Close", command=w.destroy, font=SMALL, bg=BORDER, fg=TEXT, relief="flat", bd=0,
                  padx=16, pady=5, activebackground=CYAN, cursor="hand2").pack(pady=10)

    def _recent_actions(self):
        try:
            lines = (HOME / "data" / "actions.log").read_text().strip().splitlines()[-8:]
        except Exception:
            return "No permission decisions yet."
        out = []
        for ln in lines:
            try:
                d = __import__("json").loads(ln)
                out.append(f"{d['time']}  L{d['level']}  {d['decision']}: {d['action']}")
            except Exception:
                pass
        return "Recent decisions:\n" + "\n".join(out) if out else "No permission decisions yet."

    # ------------------------------------------------ themes
    def apply_theme(self, name):
        global BG, PANEL, BORDER, CYAN
        new = THEMES.get(name, THEMES["midnight"])
        mapping = {BG.lower(): new["BG"], PANEL.lower(): new["PANEL"], BORDER.lower(): new["BORDER"],
                   CYAN.lower(): new["CYAN"]}
        BG, PANEL, BORDER, CYAN = new["BG"], new["PANEL"], new["BORDER"], new["CYAN"]
        STATE_COLOR["Ready"] = CYAN

        def walk(wdg):
            for opt in ("bg", "fg", "activebackground", "activeforeground", "selectcolor", "highlightbackground",
                        "insertbackground", "troughcolor"):
                try:
                    v = str(wdg.cget(opt)).lower()
                except tk.TclError:
                    continue
                if v in mapping:
                    try:
                        wdg.configure({opt: mapping[v]})
                    except tk.TclError:
                        pass
            for c in wdg.winfo_children():
                walk(c)
        walk(self.root)
        for tag in self.chat.tag_names():
            for opt in ("foreground", "background"):
                v = str(self.chat.tag_cget(tag, opt)).lower()
                if v in mapping:
                    self.chat.tag_configure(tag, **{opt: mapping[v]})
        self._blend_cache.clear()
        self._style_ttk()

    # ------------------------------------------------ permission dialog (permissions.py)
    def confirm(self, title, detail, level):
        """Called from any thread; shows the dialog on the Tk thread and waits for the answer."""
        if threading.current_thread() is threading.main_thread():
            return self._permission_dialog(title, detail, level)
        box = {"ok": False, "ev": threading.Event()}
        self.q.put(("perm", (title, detail, level, box)))
        box["ev"].wait(300)
        return box["ok"]

    def _permission_dialog(self, title, detail, level):
        if self.hidden or self.root.state() == "iconic":
            self.show()
        d = tk.Toplevel(self.root, bg=BG)
        d.title(f"{J.ASSISTANT_NAME} needs permission")
        d.transient(self.root)
        color = AMBER if level < 3 else RED
        tk.Label(d, text="Needs your OK" if level < 3 else "Needs explicit approval", fg=color, bg=BG,
                 font=FONT_B).pack(anchor="w", padx=18, pady=(14, 2))
        tk.Label(d, text=title[:1].upper() + title[1:], fg=TEXT, bg=BG, font=FONT, wraplength=520,
                 justify="left").pack(anchor="w", padx=18)
        if detail:
            tx = tk.Text(d, height=min(12, max(3, str(detail).count("\n") + 2)), width=70, bg=PANEL, fg=TEXT,
                         relief="flat", font=("DejaVu Sans Mono", 9), wrap="word")
            tx.insert("1.0", str(detail))
            tx.configure(state="disabled")
            tx.pack(fill="both", expand=True, padx=18, pady=8)
        res = {"ok": False}
        e = None
        if level >= 3:
            tk.Label(d, text='Type "yes" to allow:', fg=MUTED, bg=BG, font=SMALL).pack(anchor="w", padx=18)
            e = tk.Entry(d, bg=PANEL, fg=TEXT, insertbackground=TEXT, relief="flat", font=FONT)
            e.pack(anchor="w", padx=18, ipady=4)
            e.focus_set()

        def allow():
            if e is not None and e.get().strip().lower() != "yes":
                e.configure(bg=self._b(PANEL, RED, 0.35))
                return
            res["ok"] = True
            d.destroy()
        row = tk.Frame(d, bg=BG)
        row.pack(fill="x", padx=18, pady=12)
        tk.Button(row, text="Allow", command=allow, font=FONT_B, bg=color, fg=BG, relief="flat", bd=0, padx=16,
                  pady=5, cursor="hand2").pack(side="left")
        tk.Button(row, text="Don't allow", command=d.destroy, font=SMALL, bg=PANEL, fg=TEXT, relief="flat", bd=0,
                  padx=14, pady=5, cursor="hand2").pack(side="left", padx=10)
        d.bind("<Escape>", lambda ev: d.destroy())
        d.grab_set()
        d.lift()
        d.wait_window()
        return res["ok"]

    # ------------------------------------------------ top-bar icon
    def start_tray(self):
        try:
            out = subprocess.run(["gdbus", "call", "--session", "--dest", "org.freedesktop.DBus", "--object-path",
                                  "/org/freedesktop/DBus", "--method", "org.freedesktop.DBus.NameHasOwner",
                                  "org.kde.StatusNotifierWatcher"], capture_output=True, text=True, timeout=3).stdout
            if "true" not in out or not Path("/usr/bin/python3").exists():
                return
            self.tray = subprocess.Popen(["/usr/bin/python3", str(HOME / "tray_helper.py")], stdin=subprocess.PIPE,
                                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, bufsize=1,
                                         env={**os.environ, "ASSISTANT_NAME": J.ASSISTANT_NAME})
            threading.Thread(target=self._tray_reader, daemon=True).start()
            self.tray_send(f"wake {int(self.wake_var.get())}")
        except Exception:
            self.tray = None

    def _tray_reader(self):
        for line in self.tray.stdout:
            if line.strip():
                self.q.put(("tray", line.strip()))

    def tray_send(self, msg):
        if self.tray is not None and self.tray.poll() is None:
            try:
                self.tray.stdin.write(msg + "\n")
                self.tray.stdin.flush()
            except Exception:
                pass

    def tray_event(self, ev):
        if ev == "show":
            self.hide() if not self.hidden and self.root.state() != "iconic" else self.show()
        elif ev == "talk":
            threading.Thread(target=J.hotkey_talk, daemon=True).start()
        elif ev == "dictate":
            self.toggle_dictation()
        elif ev == "wake":
            self.wake_var.set(not self.wake_var.get())
            self._wake_toggle()
        elif ev == "quit":
            self.quit()

    def show(self):
        self.hidden = False
        self.root.deiconify()
        self.root.lift()
        self.root.attributes("-topmost", True)
        self.root.after(400, lambda: self.root.attributes("-topmost", False))
        self.root.focus_force()

    def hide(self):
        self.hidden = True
        self.root.withdraw()

    def on_close(self):
        if self.tray is not None and self.tray.poll() is None:
            self.hide()
            if not getattr(self, "_told_tray", False):
                self._told_tray = True
                subprocess.Popen(["notify-send", "-a", "Uziym", "Uziym is still running",
                                  f"{J.ASSISTANT_NAME} is in the top bar. Use its menu to show the window or quit."],
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            self.quit()

    def quit(self):
        try:
            if self.tray is not None:
                self.tray.terminate()
            if self.engine.pipeline:
                self.engine.pipeline.stop()
        finally:
            os._exit(0)

    def _clip_watch(self):
        """Clipboard history (memory only): look at the clipboard every 1.5 s."""
        try:
            J.system_control.clipboard_record(self.root.clipboard_get())
        except tk.TclError:
            pass
        self.root.after(1500, self._clip_watch)

    def _net_watch(self):
        while True:
            try:
                J.groq_llm.net_ok(max_age=25)
            except Exception:
                pass
            time.sleep(30)

    # ------------------------------------------------ main loop
    def tick(self):
        try:
            while True:
                kind, data = self.q.get_nowait()
                if kind in ("user", "jarvis", "sys"):
                    self.add(kind, data)
                    if kind == "user":
                        self.transcribing_until = 0
                elif kind == "ui":
                    k, text = data
                    if k == "jarvis":
                        self.add("jarvis", text)
                    elif k == "sys":
                        self.add("sys", text)
                    elif k == "agent":
                        kind2, _, detail = text.partition(": ")
                        if kind2 == "plan":
                            self.add("sys", "Plan:\n" + detail)
                        elif kind2 == "tool":
                            self.add("sys", "→ " + detail)
                            self.tool_status = ("Running " + detail.split("(")[0].replace("_", " ") + "…", time.time())
                        elif kind2 == "error":
                            self.add("sys", "Problem: " + detail)
                    elif k == "typed":
                        self.add("typed", "typed: " + text.replace("\n", " | ").strip())
                    elif k == "dictation":
                        self.dict_btn.configure(bg=VIOLET if text == "on" else PANEL,
                                                fg=BG if text == "on" else TEXT,
                                                text="Stop dictation" if text == "on" else "Dictation")
                        self.tray_send(f"dict {1 if text == 'on' else 0}")
                elif kind == "lists":
                    if self.lists_open:
                        self.render_lists()
                elif kind == "tray":
                    self.tray_event(data)
                elif kind == "show":
                    self.show()
                elif kind == "ready":
                    self.state = "Ready"
                    hint = (f"Say “Hey {J.ASSISTANT_NAME}”, press Super+J, click Talk (F2), or type below."
                            if self.engine.pipeline else "Type your question below.")
                    self.add("sys", "Ready. " + hint)
                    if self.engine.pipeline and J.GREETING:
                        self.add("jarvis", J.GREETING)
                elif kind == "error":
                    self.state = "Error"
                    self.add("sys", data)
                elif kind == "perm":
                    title, detail, level, box = data
                    try:
                        box["ok"] = self._permission_dialog(title, detail, level)
                    finally:
                        box["ev"].set()
                elif kind == "identity":
                    self.root.title(J.APP_NAME)
                    self.title_lbl.configure(text=".".join(J.APP_NAME.upper()))
                    self.name_lbl.configure(text=f"{J.ASSISTANT_NAME} · your Jarvis")
                    self.opt_checks[0].configure(text=f"Wake word “Hey {J.ASSISTANT_NAME}”")
                    self.tray_send(f"name {J.ASSISTANT_NAME}")
        except queue.Empty:
            pass

        now = time.time()
        offline = J.groq_llm.STATUS.get("offline")
        if self.state not in ("Starting", "Error"):
            if J.DICT.on:
                self.state = "Dictation"
            elif J.PTT.recording:
                self.state = "Listening"
            elif self.engine.busy:
                self.state = "Thinking"
            elif now < self.transcribing_until:
                self.state = "Transcribing"
            elif J.speaking():
                self.state = "Speaking"
            elif offline:
                self.state = "Offline"
            elif not self.wake_var.get():
                self.state = "Wake off"
            else:
                self.state = "Ready"
        label = {"Starting": "Starting…",
                 "Ready": f"Ready. Say “Hey {J.ASSISTANT_NAME}” or press Super+J.",
                 "Wake off": "Ready (wake word off). Press Super+J or click Talk.",
                 "Listening": ("Listening for a follow-up… (just keep talking)" if self.listen_source == "follow-up"
                               else "Listening… (stops when you stop talking)"),
                 "Transcribing": "Understanding…", "Thinking": "Thinking…",
                 "Speaking": "Speaking… (Esc or Super+J to stop)",
                 "Dictation": "Dictation on: speak and I'll type into the window you clicked. "
                              "Say “stop typing” to finish.",
                 "Offline": "Offline: I can still do time, prayer times, volume, apps, reminders and lists.",
                 "Error": "Error — see message"}[self.state]
        color = STATE_COLOR[self.state]
        self.status.configure(text=label, fg=color)
        last_backup = J.groq_llm.STATUS.get("last_backup", 0)
        ts = getattr(self, "tool_status", ("", 0))
        if self.state == "Thinking" and now - ts[1] < 30:
            self.sub.configure(text=ts[0], fg=AMBER)
        else:
            self.sub.configure(text=f"last answer came from the backup model ({J.groq_llm.backup_model()})"
                                    if now - last_backup < 90 else "", fg=MUTED)
        self.model_lbl.configure(text=f"Groq · {J.GROQ_MODEL}")
        self.talk.configure(text="■  Stop" if J.PTT.recording else "●  Talk",
                            bg=GREEN if J.PTT.recording else CYAN)
        ts = TRAY_STATE.get(self.state, "ready")
        if ts != self.tray_state:
            self.tray_state = ts
            self.tray_send(f"state {ts}")
        if not self.hidden:
            self.draw_orb(color, now)
            self.draw_meter()
        self.root.after(50, self.tick)

    def _b(self, c1, c2, f):
        key = (c1, c2, round(f, 2))
        if key not in self._blend_cache:
            self._blend_cache[key] = blend(c1, c2, f)
        return self._blend_cache[key]

    def draw_orb(self, color, now):
        """JARVIS-style reactor: glowing core that follows your voice / her voice, rotating rings."""
        c = self.orb
        c.delete("all")
        cx = cy = 66
        st = self.state
        speed = {"Listening": 5, "Thinking": 9, "Transcribing": 9, "Speaking": 4, "Dictation": 4}.get(st, 1.2)
        self.phase += 0.05 * speed
        if st in ("Listening", "Dictation"):
            level = min(1.0, J.LEVEL["rms"] * 9)
        elif st == "Speaking":
            level = min(1.0, J.speech_level() * 7)
        else:
            level = 0.0
        pulse = 0.5 + 0.5 * math.sin(self.phase)
        core = 15 + 3 * pulse + 13 * level
        for i, f in enumerate((0.10, 0.17, 0.26, 0.38)):          # soft glow
            r = core + (4 - i) * 7
            c.create_oval(cx - r, cy - r, cx + r, cy + r, fill=self._b(BG, color, f), outline="")
        c.create_oval(cx - core, cy - core, cx + core, cy + core, fill=color, outline="")
        hi = core * 0.45
        c.create_oval(cx - hi, cy - hi, cx + hi, cy + hi, fill=self._b(color, "#ffffff", 0.55), outline="")
        c.create_oval(cx - 62, cy - 62, cx + 62, cy + 62, outline=self._b(BG, color, 0.35), width=1)
        for i in range(12):                                         # segmented outer ring
            start = (self.phase * 22 + i * 30) % 360
            c.create_arc(cx - 56, cy - 56, cx + 56, cy + 56, start=start, extent=17, style="arc",
                         outline=self._b(BG, color, 0.85), width=3)
        for i in range(3):                                          # counter-rotating inner arcs
            start = (-self.phase * 45 + i * 120) % 360
            c.create_arc(cx - 46, cy - 46, cx + 46, cy + 46, start=start, extent=70, style="arc",
                         outline=self._b(BG, color, 0.6), width=2)
        for i in range(24):                                         # tick marks
            a = math.radians(i * 15)
            r1, r2 = 60, 64 if i % 2 else 66
            c.create_line(cx + r1 * math.cos(a), cy + r1 * math.sin(a), cx + r2 * math.cos(a),
                          cy + r2 * math.sin(a), fill=self._b(BG, color, 0.45))

    def draw_meter(self):
        m = self.meter
        m.delete("all")
        lvl = min(1.0, J.LEVEL["rms"] * 5)
        m.create_rectangle(0, 0, int(110 * lvl), 10, fill=GREEN if J.PTT.recording else CYAN, outline="")


def main():
    root = tk.Tk()
    if not J.acquire_instance_lock():
        root.withdraw()
        try:                                   # bring the running Uziym's window to the front
            import hotkey
            if "shown" in hotkey.send("show"):
                os._exit(0)
        except Exception:
            pass
        messagebox.showinfo(f"{J.APP_NAME} is already running",
                            f"{J.APP_NAME} ({J.ASSISTANT_NAME}) is already running (it starts at login).\n\n"
                            "Find it in the top bar, the dock or with Alt+Tab.")
        os._exit(0)
    J.start_background()
    try:
        app = App(root)
        if "--minimized" in GUI_ARGS:
            root.after(1500, (lambda: app.hide()) if app.tray is not None else root.iconify)
    except Exception:
        # launched from the app menu there is no terminal: show the error instead of vanishing
        import traceback
        err = traceback.format_exc()
        (HOME / "data").mkdir(exist_ok=True)
        (HOME / "data" / "gui-crash.log").write_text(err)
        root.withdraw()
        messagebox.showerror(f"{J.APP_NAME} failed to start",
                             err.strip().splitlines()[-1] + "\n\nDetails: ~/jarvis/data/gui-crash.log")
        os._exit(1)
    root.mainloop()


if __name__ == "__main__":
    main()
