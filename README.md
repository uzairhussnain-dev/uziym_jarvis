# Uziym: Fatima, your Jarvis (jarvise + Groq, Ubuntu)

**Uziym** is the app; **Fatima** is the assistant. She greets you with *"Hello, I am Fatima, your Jarvis."* and wakes on **"Hey Fatima"**. Names, greeting and wake words are set in `jarvis.conf` (`APP_NAME`, `ASSISTANT_NAME`, `GREETING`, `WAKE_NAMES`, `WAKE_HEY_JARVIS`).

**How "Hey Fatima" works:** there's no ready-made wake-word model for it. While idle, short spoken phrases are transcribed **locally** (faster-whisper `tiny.en`; nothing is sent online), and she wakes when a phrase **starts** with her name ("Hey/Hi/OK Fatima…", "Fatima, …"). If she hears just her name, a soft ding plays and she listens. "Hey Fatima, what's the time?" in one breath is answered directly. "My friend Fatima is coming" (name mid-sentence) is ignored. The old "hey jarvis" detector is off by default (`WAKE_HEY_JARVIS=0`) because it mis-fires on "hey Fatima". `WAKE_DEBUG=1` prints what the name spotter hears.


A voice assistant. Your speech is turned into text on this laptop (faster-whisper). The text goes to **Groq** (groq.com, *not* xAI/Grok) for the answer. The reply is spoken on this laptop (Kokoro, falling back to espeak-ng).

## Start it

**Window (GUI):** click **JARVIS** in the app menu, or run `~/jarvis/start-jarvis.sh --gui`.
- **Talk** button, **F2** or **Ctrl+Space:** start talking; press again to stop.
- **"Hey Jarvis":** wake word. You can switch it off with the checkbox.
- **Type and press Enter:** text question. "Speak typed answers" controls whether typed answers are read aloud.
- **Esc or "Stop speaking":** interrupt Jarvis.
- **The glowing orb shows Jarvis's state:** cyan means ready or speaking, green means listening, amber means thinking. Urdu messages are shown right-to-left.
- **Confirmations:** anything risky (writing files, running code) opens a pop-up asking your permission.

**Terminal:**

```bash
~/jarvis/start-jarvis.sh              # voice + text: say "hey jarvis" OR press Enter to talk
~/jarvis/start-jarvis.sh --text-only  # keyboard only, no mic or speaker
~/jarvis/start-jarvis.sh --check      # self-test: key, Groq, TTS, mic, wake word
~/jarvis/start-jarvis.sh --models     # list Groq models your key can use
```

There is also a **JARVIS** entry in your app menu (`~/.local/share/applications/jarvis.desktop`). It opens in a terminal.

**How to talk to it:**
- Type a question at `You:` and press Enter.
- Or press **Enter on an empty line**, speak, then press **Enter** again.
- Or say **"hey jarvis"** (on by default; turn off with `WAKE_WORD_ENABLED=0`), then your request. It stops listening after about 1.2 s of silence.
- Type `exit` to quit.

Spoken questions get spoken answers. Typed questions get text answers.

## Reminders, timers, conversation mode, start at login

**Reminders and timers.** When one is due, Jarvis shows a desktop notification, plays an alarm and says it out loud. Reminders are saved in `data/reminders.json`, so they survive restarts; any that came due while the laptop was off are announced at the next start.

| Say | Does |
|---|---|
| "remind me in 20 minutes to call Ali" / "remind me to drink water in 1 hour" | reminder after a delay |
| "remind me at 5:30 pm to pray Maghrib" / "remind me tomorrow at 9am to submit the report" | reminder at a time |
| "set a timer for 5 minutes" / "10 minute timer" | countdown |
| "what are my reminders" / "cancel all reminders" / "cancel reminder about Ali" | list / cancel |
| anything else ("remind me before Asr", Urdu) | the model works out the time |

**Conversation mode** (`CONVERSATION_MODE=1`, GUI checkbox). After Jarvis answers a *spoken* question, it keeps listening for `FOLLOWUP_SECONDS=6` seconds for a follow-up, with no "Hey Jarvis" needed. It remembers the context ("And what about Germany?"). Saying "thanks", "that's all", "bye", "بس" or "شکریہ" ends the conversation; staying silent ends it too.

**Start at login.** `~/.config/autostart/jarvis.desktop` (copy: `jarvis-autostart.desktop.example`) starts the GUI minimized 10 s after login. Only one Jarvis can run at a time: if it's already running, opening it again just tells you so.
- To turn off start at login: delete `~/.config/autostart/jarvis.desktop`, or switch it off under GNOME Tweaks → Startup Applications.

## Voice commands for your PC

Simple commands run instantly, with no Groq call:

| Say | Does |
|---|---|
| "open firefox", "open calculator", "open vs code", "open terminal", "open files" | launches an installed app |
| "open youtube.com" | opens the website |
| "play Mehndi Laga Ke Rakhna on YouTube", "youtube DDLJ songs" (or in Urdu: "یوٹیوب پر … کا گانا چلاؤ") | finds the top video and plays it in Firefox |
| "volume up" / "volume down" / "set volume to 40" / "mute" / "unmute" | speaker volume |
| "brightness up" / "brightness down" / "brightness 50" | screen brightness (never below 5%) |
| "play" / "pause" / "next song" / "previous song" | media in Firefox, Spotify, VLC and similar players |
| "lock screen" | locks the PC |
| "type Hello World", "write an email to my boss saying…", "… لکھو" | **types** the text into the window you click (2-second delay so you can click). Urdu is pasted for you (clipboard + Ctrl+V). |
| "copy meeting at 5 PM" | puts the text on the clipboard |

Natural phrasing ("make the screen a bit brighter", "how loud is it?") and Urdu go through the model, which picks the right tool. These tools are in `pc_control.py`.

The `browser` tool (Playwright, needs `venv/bin/playwright install chromium`) is invisible: Jarvis uses it in the background to read web pages. Anything you want to *see* opens in Firefox.

**How typing works on Wayland:** apps aren't allowed to type into other windows, so `type_helper.py` uses GNOME's official Remote Desktop permission, limited to the **keyboard only**. You allowed it once; the permission token is saved in `data/portal_token` (mode 600, never committed). **To revoke it, delete that file.** Jarvis then falls back to copying text for you to paste. Typing waits `TYPE_DELAY=2` seconds first. When you use the GUI's Talk button, click into the target window during that time, or the text goes into Jarvis's own window.

For safety, Jarvis **can't** run shell commands, delete files, shut down, or control the mouse and keyboard.

## Install from this repo (new machine)

```bash
sudo apt install -y python3-venv portaudio19-dev espeak-ng ffmpeg
git clone https://github.com/uzairhussnain-dev/uziym_jarvis.git ~/jarvis && cd ~/jarvis
python3 -m venv venv
venv/bin/pip install torch --index-url https://download.pytorch.org/whl/cpu
venv/bin/pip install "jarvise[all]==1.1.0" edge-tts arabic-reshaper python-bidi
venv/bin/pip install --no-deps openwakeword==0.6.0
venv/bin/python -c "import openwakeword.utils as u; u.download_models(model_names=['hey_jarvis'])"
venv/bin/playwright install chromium
mkdir -p models/kokoro && cd models/kokoro && for f in kokoro-v1.0.int8.onnx voices-v1.0.bin; do curl -fLO https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/$f; done; cd ~/jarvis
(umask 077; read -rsp "Groq API key: " k; echo; printf 'GROQ_API_KEY=%s\n' "$k" > .env; unset k)
./start-jarvis.sh --check
```

For the app-menu entry, copy `jarvis.desktop.example` to `~/.local/share/applications/jarvis.desktop` and replace `~` with your full home path. `.env` (your key), `venv/`, `models/` and `data/` (memory and logs) are listed in `.gitignore` and never committed.

## What was installed

| Item | Where |
|---|---|
| System packages: `portaudio19-dev` (libportaudio2), `espeak-ng` | apt |
| Python venv with CPU-only PyTorch, `jarvise[all]==1.1.0`, `openwakeword==0.6.0` (installed `--no-deps`, see below) | `~/jarvis/venv` |
| Groq API key (mode 600, only you can read it) | `~/jarvis/.env` |
| Settings that are not secret (model, wake word, voice, STT size) | `~/jarvis/jarvis.conf` |
| Kokoro TTS model and voices | `~/jarvis/models/kokoro/` |
| Launcher, wrapper, GUI, PC control, reminders, self-test | `start-jarvis.sh`, `jarvis_groq.py`, `jarvis_gui.py`, `pc_control.py`, `reminders.py`, `selftest.py` |
| Memory and logs, created by jarvise | `~/jarvis/data/` (`jarvis.log`, `MEMORY.md`, `chromadb/`) |

### Why there is a wrapper (`jarvis_groq.py`)

Plain `jarvise --way` has four problems on this laptop. The wrapper changes each one without editing the package:

1. **It asks for the provider, key and model every time.** It also saves the key to `./.env` in whatever folder you started it from, without restricting the file's permissions. The wrapper takes Groq, the key and the model from the files above instead.
2. **Its push-to-talk needs root.** jarvise uses the `keyboard` library, which reads `/dev/input` and reacts to Space and Enter in every app. The wrapper replaces it with Enter on an empty line inside the Jarvis terminal.
3. **It has no wake word.** The wrapper adds openWakeWord's `hey_jarvis` model, which runs locally.
4. **faster-whisper and PyAV 15+ don't work together.** jarvise's speech-to-text crashes with `open() got an unexpected keyword argument 'metadata_errors'`. The wrapper removes that option before it reaches PyAV.
5. **Groq responses sometimes came back empty.** The wrapper reads Groq's replies as UTF-8 (jarvise read them as Latin-1, which garbled characters). It also retries on 429, speaks Groq errors aloud instead of staying silent, and translates native tool calls into jarvise's text format. For voice, it speaks only the cleaned final answer, never the "Thought: / Action:" working notes.
6. **`get_time` gave the wrong time for other countries.** jarvise's version ignored the timezone and always returned this laptop's local time, unlabeled. The wrapper replaces it with a version that understands timezones (`{"timezone": "Asia/Kolkata"}`, or a country or city name like "India" or "Tokyo"), and the answer always says which timezone it is.
6b. **Interrupting Jarvis mid-sentence froze it.** jarvise's `AudioOutput.stop()` deadlocks: it holds a lock while waiting for the audio callback, which needs the same lock. The wrapper's replacement releases the lock first. The wake word is also ignored while Jarvis is speaking (plus 0.8 s), so its own voice can't trigger it. Press Enter to interrupt it.
6c. **Pressing Enter or saying the wake word cuts off Jarvis's speech before recording.** Otherwise the mic records Jarvis's own voice through the speakers.
7. **It looks for Kokoro files inside the venv, and goes silent if they are missing.** The wrapper points it to `~/jarvis/models/kokoro` and falls back to espeak-ng.

## Change the model, wake word, voice or STT

Edit `~/jarvis/jarvis.conf`:

```ini
GROQ_MODEL=qwen/qwen3.8-27b      # see: start-jarvis.sh --models
WAKE_WORD_ENABLED=1              # 0 = Enter push-to-talk only
WAKE_WORD_MODEL=hey_jarvis       # other built-ins: alexa, hey_mycroft, hey_rhasspy
WAKE_WORD_THRESHOLD=0.4          # raise to 0.5-0.7 if it triggers falsely, lower to 0.3 if it misses you
WAKE_SILENCE_SECONDS=1.2         # how long a pause ends your request
TTS_VOICE=bf_emma                # English voice: bf_emma (British female), af_heart, bm_lewis, bm_george, ...
#STT_MODEL=small                 # default: auto (tiny on CPU-only). small/medium = more accurate, slower
```

To use a custom wake word, train one with openWakeWord's notebook. Set `WAKE_WORD_MODEL` to the full path of the resulting `.onnx` file.

Model notes:
- **`qwen/qwen3.8-27b` is the default, and is the model jarvise was built for.** It reliably follows jarvise's text-based tool format, for example running `get_time` and then answering.
- **Don't use `openai/gpt-oss-*`.** They try to call tools in Groq's native format, which jarvise doesn't use. The result is empty replies: Jarvis "not responding". The wrapper translates some of those calls, but gpt-oss still often returns only internal reasoning and no answer.
- **The free tier limits Qwen to 1,000 *output* tokens per minute,** and Groq counts each reply's maximum length against that. jarvise sets no maximum, so even one request hit HTTP 429. The wrapper caps replies at `GROQ_MAX_TOKENS=350` and turns off Qwen's thinking step (`reasoning_effort: none`). A normal answer then uses about 50 tokens. If you still get 429s, wait a minute between questions.

## Speech recognition and Urdu

- **Speech recognition runs on Groq** (`whisper-large-v3-turbo`, `STT_ENGINE=groq`). Local Whisper `tiny` misheard accented English badly. It turned "capital of Pakistan" into "I will take you to the capital", and invented YouTube phrases ("see you in the next video") from background noise. Groq's version is accurate and takes about 1 s. Your recorded audio is sent to Groq; set `STT_ENGINE=local` to keep everything on the laptop.
- **Urdu:** with `STT_LANGUAGE=auto`, Jarvis accepts English and Urdu. Whisper often labels Urdu as Hindi, Arabic or Persian, or as low-confidence English. In those cases the wrapper re-transcribes as Urdu and keeps the more confident result. If you speak only Urdu, set `STT_LANGUAGE=ur`.
- **Replies come back in the language you spoke.** Urdu answers use Microsoft's neural voice **Gul** (`URDU_VOICE=ur-IN-GulNeural`), with a raised pitch for a "cute" sound (`URDU_PITCH=+32Hz`, `URDU_RATE=+10%`; use `+0Hz` / `+0%` for her natural voice). This needs internet, and the reply text is sent to Microsoft.
  - **Why not Uzma or Asad:** the Microsoft service rejects Western digits, Latin words ("YouTube", "Ctrl+V") and symbols inside Urdu text, and the Pakistan voices also fail randomly. The wrapper splits mixed replies, speaks English words with a matching English voice (`en-IN-NeerjaNeural`), converts digits to Urdu digits, generates all pieces in parallel with 3 retries, and falls back to espeak only for a single piece that still fails. Gul has been the most reliable voice.
  - `URDU_VOICE=espeak` keeps everything offline, but it sounds robotic. English answers use Kokoro, locally.
- **Spoken answers are kept to 1–2 sentences** (`REPLY_STYLE` in the wrapper), because Kokoro takes about 1.5 s per second of speech on this CPU.

## Rotate the Groq key

1. Create a new key at https://console.groq.com/keys and delete the old one there.
2. Replace the saved key. Your typing is hidden and the file stays private to you:
   ```bash
   (umask 077; read -rsp "New Groq API key: " k; echo; printf 'GROQ_API_KEY=%s\n' "$k" > ~/jarvis/.env; unset k); chmod 600 ~/jarvis/.env
   ```
3. Run `~/jarvis/start-jarvis.sh --check` to confirm it works.

The key in `~/jarvis/.env` takes priority over an exported `GROQ_API_KEY`.

## Troubleshooting

**Mic or audio**
- **Mic input is set to 60%.** At 100% (plus the built-in +6 dB boost) your voice clipped and the wake word was missed. To check or change it: `wpctl get-volume @DEFAULT_AUDIO_SOURCE@` / `wpctl set-volume @DEFAULT_AUDIO_SOURCE@ 0.6`.
- **Your built-in mic was muted system-wide during setup.** I unmuted it. If voice stops hearing you, check this first:
  ```bash
  wpctl get-volume @DEFAULT_AUDIO_SOURCE@   # shows [MUTED] if muted
  wpctl set-mute @DEFAULT_AUDIO_SOURCE@ 0 && amixer -c 0 -q sset Capture cap
  ```
- If Whisper hears "thank you, thank you…" when you said nothing, that is Whisper inventing text from background noise. Speak closer to the mic, or lower the input level in Settings → Sound.
- Check the hardware directly:
  ```bash
  arecord -d 3 -f S16_LE -r 16000 /tmp/t.wav && aplay /tmp/t.wav
  ```
- Pick the right input and output devices and check they're not muted: Settings → Sound, or run `wpctl status` (PipeWire).
- `start-jarvis.sh --check mic` prints the mic level. An RMS around 0.000 means the mic is silent or muted.
- Error `PortAudio library not found` or `OSError: cannot load library`:
  ```bash
  sudo apt install -y portaudio19-dev libportaudio2
  ```
- If Kokoro won't load, Jarvis uses espeak-ng, so you still get speech, in a robotic voice. Check that both files are in `~/jarvis/models/kokoro/`. To re-download them:
  ```bash
  cd ~/jarvis/models/kokoro && for f in kokoro-v1.0.int8.onnx voices-v1.0.bin; do curl -fLO https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/$f; done
  ```
- **Wake-word debugging:** start with `WAKE_DEBUG=1 ~/jarvis/start-jarvis.sh` to see the live score and mic level. After the wake word, recording stops after 1.2 s of quiet compared with your room's background noise, or after `WAKE_MAX_SECONDS=10`.
- If the wake word never fires, lower `WAKE_WORD_THRESHOLD` and speak clearly. Use `--verbose` to watch the logs.
- **Kokoro takes about 1.5 s per second of speech on this CPU,** so there's a short pause before Jarvis talks. For instant (robotic) speech, rename `~/jarvis/models/kokoro` so the espeak-ng fallback is used.
- **The first run is slow, about 60 s,** because the memory embedding and Whisper models download once. After that, startup takes about 15 s and answers about 1-4 s.

**Groq**
- If Jarvis is silent or replies with nothing, check `GROQ_MODEL`. gpt-oss models cause this (see Model notes). Use `qwen/qwen3.8-27b`.
- `401 Unauthorized`: the key is wrong or revoked. Rotate it (see above).
- `429 Too Many Requests`: you've hit the free-tier rate limit. Wait, or switch `GROQ_MODEL`.
- `404 model not found`: the model id isn't available to your key. Run `--models` and pick one from the list.
- Logs are in `~/jarvis/data/jarvis.log`.

**Frozen or stuck**
- If Jarvis stops responding, press Ctrl+C. If that doesn't work, run `pkill -f jarvis_groq.py` in another terminal.

**Python or install**
- `ModuleNotFoundError`: always start Jarvis with `start-jarvis.sh`, which activates the venv. To reinstall:
  ```bash
  ~/jarvis/venv/bin/pip install "jarvise[all]==1.1.0"
  ~/jarvis/venv/bin/pip install --no-deps openwakeword==0.6.0
  ```
  `--no-deps` matters. openwakeword 0.6 asks for `tflite-runtime`, which has no Python 3.12 build, so pip would otherwise fall back to 0.4.0, which is broken. Jarvis uses the ONNX backend, so tflite is never needed. `pip check` will mention the missing tflite-runtime; you can ignore it.
- To rebuild from scratch (removes `~/jarvis/venv` only):
  ```bash
  rm -rf ~/jarvis/venv && python3 -m venv ~/jarvis/venv
  ~/jarvis/venv/bin/pip install torch --index-url https://download.pytorch.org/whl/cpu
  ~/jarvis/venv/bin/pip install "jarvise[all]==1.1.0" && ~/jarvis/venv/bin/pip install --no-deps openwakeword==0.6.0
  ~/jarvis/venv/bin/python -c "import openwakeword.utils as u; u.download_models(model_names=['hey_jarvis'])"
  ```
- Warnings at startup about **Ollama not running** are harmless, because Jarvis uses Groq. Outlook/Google calendar and email tools need their own OAuth setup and are optional.

## Fallback

`jarvis-buddy` (PyPI) also talks to Groq, but it is text-only and lets the AI run shell commands with no confirmation. It is not installed. Use it only if jarvise breaks:

```bash
python3 -m venv ~/jarvis/buddy && ~/jarvis/buddy/bin/pip install jarvis-buddy
```

Then run `~/jarvis/buddy/bin/jarvis` and paste the key when it asks.
