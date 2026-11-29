#!/usr/bin/env python3
"""
jarvis_gui.py — desktop window for Jarvis (Tkinter).

Uses the same engine and fixes as the terminal version (jarvis_groq.py):
Groq LLM + Groq Whisper, Kokoro / Urdu neural voices, wake word, PC control.

  Talk button / F2 / Ctrl+Space : push-to-talk (click to start, click again to stop)
  "Hey Jarvis"                  : wake word (toggle in the window)
  Type + Enter                  : text question
Run:  ~/jarvis/start-jarvis.sh --gui      (or the JARVIS app-menu entry)
"""
import math
import os
import queue
import re
import sys
import threading
import time
from pathlib import Path

HOME = Path(__file__).resolve().parent
sys.path.insert(0, str(HOME))
os.chdir(HOME)

from dotenv import dotenv_values  # noqa: E402

_conf = dotenv_values(HOME / "jarvis.conf")
WAKE_DEFAULT = (_conf.get("WAKE_WORD_ENABLED") or "1") == "1"
os.environ["WAKE_WORD_ENABLED"] = "1"          # always start the listener; GUI toggles it
GUI_ARGS = sys.argv[1:]                         # e.g. --minimized (saved before we reset argv)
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
EMOJI_RX = re.compile("[\U0001F000-\U0001FFFF\u2300-\u23FF\u2600-\u27BF\u2B00-\u2BFF\uFE0F\u200D]")

# ---------------------------------------------------------------- theme
BG, PANEL, BORDER = "#0b1220", "#111a2e", "#1e2a44"
TEXT, MUTED = "#e5e7eb", "#8b97ad"
CYAN, GREEN, AMBER, RED = "#22d3ee", "#34d399", "#fbbf24", "#f87171"
STATE_COLOR = {"Starting": MUTED, "Ready": CYAN, "Listening": GREEN, "Transcribing": AMBER,
               "Thinking": AMBER, "Speaking": CYAN, "Error": RED}
FONT = ("Noto Sans", 11)
FONT_B = ("Noto Sans", 11, "bold")
FONT_UR = ("Noto Naskh Arabic", 15)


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
        box = {"ok": False, "ev": threading.Event()}
        self.q.put(("confirm", (message, risk_level, box)))
        box["ev"].wait(120)
        return box["ok"]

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
            threading.Thread(target=J.PTT.press, args=("button",), daemon=True).start()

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
        J.PTT.listeners.append(self._on_ptt)
        J.reminders.LISTENERS.append(lambda text: self.q.put(("sys", text)))

        root.title(J.APP_NAME)
        root.geometry("760x640")
        root.minsize(560, 460)
        root.configure(bg=BG)

        # header
        head = tk.Frame(root, bg=BG)
        head.pack(fill="x", padx=18, pady=(14, 6))
        self.orb = tk.Canvas(head, width=74, height=74, bg=BG, highlightthickness=0)
        self.orb.pack(side="left")
        titles = tk.Frame(head, bg=BG)
        titles.pack(side="left", padx=14)
        tk.Label(titles, text=".".join(J.APP_NAME.upper()), fg=TEXT, bg=BG,
                 font=("Noto Sans", 20, "bold")).pack(anchor="w")
        tk.Label(titles, text=f"{J.ASSISTANT_NAME} · your Jarvis", fg=MUTED, bg=BG,
                 font=("Noto Sans", 10)).pack(anchor="w")
        self.status = tk.Label(titles, text="Starting…", fg=MUTED, bg=BG, font=FONT)
        self.status.pack(anchor="w")
        self.meter = tk.Canvas(head, width=120, height=10, bg=PANEL, highlightthickness=0)
        self.meter.pack(side="right", pady=(30, 0))
        tk.Label(head, text="mic", fg=MUTED, bg=BG, font=("Noto Sans", 9)).pack(side="right", padx=6, pady=(28, 0))

        # bottom rows are packed first (side=bottom) so they never get pushed off-screen
        opt = tk.Frame(root, bg=BG)
        opt.pack(side="bottom", fill="x", padx=18, pady=(0, 12))
        row = tk.Frame(root, bg=BG)
        row.pack(side="bottom", fill="x", padx=18, pady=(4, 6))

        # transcript
        box = tk.Frame(root, bg=BORDER, padx=1, pady=1)
        box.pack(fill="both", expand=True, padx=18, pady=6)
        self.chat = tk.Text(box, bg=PANEL, fg=TEXT, wrap="word", font=FONT, relief="flat",
                            padx=14, pady=12, insertbackground=TEXT, state="disabled",
                            spacing1=2, spacing3=6, cursor="arrow", height=8,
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
        for text, var, cmd in [(f"Wake word “Hey {J.ASSISTANT_NAME}”", self.wake_var, self._wake_toggle),
                               ("Conversation mode", self.conv_var, self._conv_toggle),
                               ("Speak typed answers", self.speak_var, None)]:
            tk.Checkbutton(opt, text=text, variable=var, command=cmd, bg=BG, fg=MUTED,
                           selectcolor=PANEL, activebackground=BG, activeforeground=TEXT,
                           font=("Noto Sans", 10), highlightthickness=0, bd=0).pack(side="left", padx=(0, 14))
        for text, cmd in [("Clear", self.clear), ("Stop speaking", self.engine.stop_speaking)]:
            tk.Button(opt, text=text, command=cmd, font=("Noto Sans", 10), bg=BG, fg=MUTED,
                      activebackground=PANEL, activeforeground=TEXT, relief="flat", bd=0,
                      cursor="hand2").pack(side="right", padx=(10, 0))
        tk.Label(opt, text=f"Groq · {J.GROQ_MODEL}", fg=MUTED, bg=BG,
                 font=("Noto Sans", 9)).pack(side="right", padx=10)

        for seq in ("<F2>", "<Control-space>"):
            root.bind(seq, lambda e: self.engine.toggle_talk())
        root.bind("<Escape>", lambda e: self.engine.stop_speaking())
        root.protocol("WM_DELETE_WINDOW", self.quit)

        self.add("sys", f"Starting {J.APP_NAME}… the first launch can take up to a minute.")
        self.engine.start()
        self.entry.focus_set()
        self.tick()

    # ------------------------------------------------ helpers
    def add(self, who, text):
        text = EMOJI_RX.sub("", text).strip()
        self.chat.configure(state="normal")
        if who == "sys":
            self.chat.insert("end", text + "\n", "sys")
        else:
            self.chat.insert("end", ("You" if who == "user" else J.ASSISTANT_NAME) + "\n",
                             "you_l" if who == "user" else "jar_l")
            tag = "you" if who == "user" else "jar"
            if URDU_RX.search(text):
                self.chat.insert("end", shape(text) + "\n", (tag, "urdu"))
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

    def _conv_toggle(self):
        J.FOLLOW["enabled"] = self.conv_var.get()

    def _on_ptt(self, event, source):          # called from audio threads
        if event == "processing":
            self.transcribing_until = time.time() + 6
        elif event == "cancelled":
            self.transcribing_until = 0
        elif event == "listening":
            self.listen_source = source

    def quit(self):
        try:
            if self.engine.pipeline:
                self.engine.pipeline.stop()
        finally:
            os._exit(0)

    # ------------------------------------------------ main loop
    def tick(self):
        try:
            while True:
                kind, data = self.q.get_nowait()
                if kind in ("user", "jarvis", "sys"):
                    self.add(kind, data)
                    if kind == "user":
                        self.transcribing_until = 0
                elif kind == "ready":
                    self.state = "Ready"
                    hint = f"Say “Hey {J.ASSISTANT_NAME}”, click Talk (F2), or type below." if self.engine.pipeline \
                        else "Type your question below."
                    self.add("sys", "Ready. " + hint)
                    if self.engine.pipeline and J.GREETING:
                        self.add("jarvis", J.GREETING)
                elif kind == "error":
                    self.state = "Error"
                    self.add("sys", data)
                elif kind == "confirm":
                    msg, risk, box = data
                    box["ok"] = messagebox.askyesno(f"{J.ASSISTANT_NAME} needs permission",
                                                    f"{msg}\n\nRisk: {str(risk).upper()}. Allow?",
                                                    icon="warning", parent=self.root)
                    box["ev"].set()
        except queue.Empty:
            pass

        now = time.time()
        if self.state not in ("Starting", "Error"):
            if J.PTT.recording:
                self.state = "Listening"
            elif self.engine.busy:
                self.state = "Thinking"
            elif now < self.transcribing_until:
                self.state = "Transcribing"
            elif J.speaking():
                self.state = "Speaking"
            else:
                self.state = "Ready"
        label = {"Starting": "Starting…", "Ready": "Ready", "Listening": ("Listening for a follow-up… (just keep talking)" if self.listen_source == "follow-up"
                              else "Listening… (click Talk to stop)"),
                 "Transcribing": "Understanding…", "Thinking": "Thinking…", "Speaking": "Speaking… (Esc to stop)",
                 "Error": "Error — see message"}[self.state]
        color = STATE_COLOR[self.state]
        self.status.configure(text=label, fg=color)
        self.talk.configure(text="■  Stop" if J.PTT.recording else "●  Talk",
                            bg=GREEN if J.PTT.recording else CYAN)
        self.draw_orb(color, now)
        self.draw_meter()
        self.root.after(60, self.tick)

    def draw_orb(self, color, now):
        c = self.orb
        c.delete("all")
        cx = cy = 37
        speed = {"Listening": 6, "Thinking": 9, "Transcribing": 9, "Speaking": 5}.get(self.state, 1.5)
        self.phase += 0.06 * speed
        level = min(1.0, J.LEVEL["rms"] * 6) if self.state == "Listening" else 0
        pulse = 0.5 + 0.5 * math.sin(self.phase)
        r_out = 30 + 4 * pulse * (1 if self.state != "Ready" else 0.4) + 4 * level
        c.create_oval(cx - r_out, cy - r_out, cx + r_out, cy + r_out, outline=color, width=2)
        for i in range(3):                      # rotating arc segments
            start = (self.phase * 40 + i * 120) % 360
            c.create_arc(cx - 23, cy - 23, cx + 23, cy + 23, start=start, extent=70,
                         style="arc", outline=color, width=3)
        r_in = 10 + 3 * pulse
        c.create_oval(cx - r_in, cy - r_in, cx + r_in, cy + r_in, fill=color, outline="")

    def draw_meter(self):
        m = self.meter
        m.delete("all")
        lvl = min(1.0, J.LEVEL["rms"] * 5)
        m.create_rectangle(0, 0, int(120 * lvl), 10, fill=GREEN if J.PTT.recording else CYAN, outline="")


def main():
    root = tk.Tk()
    if not J.acquire_instance_lock():
        root.withdraw()
        messagebox.showinfo(f"{J.APP_NAME} is already running",
                            f"{J.APP_NAME} ({J.ASSISTANT_NAME}) is already running (it starts at login).\n\n"
                            "Find its window in the dock or with Alt+Tab.")
        os._exit(0)
    J.reminders.start()
    try:
        App(root)
        if "--minimized" in GUI_ARGS:
            root.after(1500, root.iconify)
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
