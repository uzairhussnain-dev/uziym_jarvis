# Uziym upgrade: audit and plan

Written 2026-12-04 before any code changes. Status markers: **[done]** fully working, **[partial]**, **[todo]**, **[needs credentials]**.

## 1. Existing architecture (audit)

**Stack**
- **Language:** Python 3.12 in `~/jarvis/venv`.
- **Agent:** `jarvise` 1.1.0 (ReAct text agent), monkey-patched by `jarvis_groq.py`.
- **GUI:** Tkinter.
- **System helpers:** system `python3-gi` (GTK 3, Gio, WebKit2 4.1).
- **Desktop:** Ubuntu 24.04, GNOME 46 on **Wayland**, 4 CPU cores, 15 GB RAM, no GPU.

**Flow:** wake ("Hey Fatima", local tiny.en) / hotkey / button → Groq Whisper STT → `CommandRouter.route` (instant regex matchers in each module) → otherwise the jarvise ReAct agent on Groq (qwen, backup gpt-oss-120b) with text tool calls → tool → reply → Kokoro / edge-tts voice.

| Module | What it does today |
|---|---|
| `jarvis_groq.py` (1,400 lines) | Wrapper / engine: config, Groq provider, prompt context, tool registry, router, push-to-talk, wake spotter, conversation mode, dictation, TTS (Kokoro / Orpheus / Urdu edge-tts), Groq STT, control socket, single-instance lock. |
| `jarvis_gui.py` | Window: procedural orb, chat, Lists panel, Settings dialog, tray integration. |
| `groq_llm.py` | Groq chat with backup model, offline detection. |
| `pc_control.py` | Apps, websites, YouTube, volume, brightness, media, lock, typing, key shortcuts, battery, Bluetooth, file search/open, screenshot (key), DND, WhatsApp, selected text. |
| `daily_info.py` | Weather/AQI, prayer times + alerts, news, cricket, currency, briefing. |
| `lists_memory.py` | Lists; long-term facts injected into every prompt. |
| `reminders.py` | One-off and repeating reminders, timers, notification + sound + speech. |
| `type_helper.py` / `clip_helper.py` | Keyboard via the GNOME RemoteDesktop portal (keyboard-only permission); clipboard / selection. |
| `tray_helper.py`, `hotkey.py`, `settings.py`, `selftest.py` | Top-bar icon, Super+J shortcuts, persistent UI settings, self-test. |

**Hard limits found in the audit**
1. **No vision model on the Groq account.** `--models` lists only qwen3.8-27b, gpt-oss-20b/120b, allam, whisper and Orpheus TTS. Real image understanding is impossible with Groq-only until Groq adds one. Screen understanding will therefore be **OCR (tesseract) + a text model**, with a `VISION_MODEL` hook ready for later.
2. **Groq free tier:** 8,000 tokens a minute and 1,000 requests a day per model. Multi-step agent plans cost several calls each, so the agent must send only the tools relevant to a task.
3. **Wayland rules:**
   - **Keys and mouse:** apps cannot press keys or move the mouse without the RemoteDesktop portal. Keyboard is granted; the pointer needs a **new one-time Allow**.
   - **Screen capture:** needs the Screenshot portal or GNOME's own key.
   - **Windows:** apps cannot list or move other windows (no wmctrl), so window control goes through GNOME shortcuts.
4. **Missing system packages:** `tesseract-ocr` (needs `sudo apt`). Missing Python packages: pillow, pypdf, python-docx (plain pip in the venv).
5. **Earlier safety rules** blocked shell commands, file deletion and shutdown. The new brief allows them behind permission levels, so a permission layer must come **before** those features.

## 2. Gap analysis

| Brief section | Today | Gap |
|---|---|---|
| 2 Identity | name, wake names, greeting in `jarvis.conf`; read once at start | runtime renaming, personality, style, language, speed / pitch, theme; settings UI |
| 3 Avatar | procedural orb only | real animated character, states, lip-sync, customisation |
| 4 Voice | wake, VAD, interrupt, conversation mode, hotkey, dictation | mic / speaker selection, continuous-listening toggle wording |
| 5 OS control | apps, volume, brightness, BT, battery, keys, screenshot, lock, DND | close / minimise / maximise / workspaces, Wi-Fi, CPU / RAM / disk / processes, screen recording, restart / shutdown, mouse, clipboard manager |
| 6 Developer | none | projects, VS Code, terminal runner, git, error-fix loop |
| 7 Files | find + open only | create / move / copy / rename / delete, read PDF / DOCX / MD, zip, duplicates, organise |
| 8 Browser | jarvise invisible Playwright, open URLs | visible multi-step automation, forms, downloads |
| 9 Vision | none | screenshot (portal) + OCR + LLM explanation |
| 10 Memory | facts list | categories (projects, preferences, instructions, summaries), management UI |
| 11 Agent | jarvise ReAct, single loop | planner / executor / observer / recovery, progress updates |
| 12 Personal | media, YouTube, weather, time, timers, reminders | read notifications, clipboard history; calendar / email **[needs credentials]** |
| 13 UI | dark Tk window | settings dashboard with sections, tool-status panel, avatar |
| 15 Safety | ad-hoc (no risky tools) | 3-level permission system + audit log |
| 16 Tests | `selftest.py` + manual scripts | pytest suite (unit) + real-system integration scripts |

## 3. Plan (phases, each verified before the next)

| Phase | Content | Depends on |
|---|---|---|
| **1 Foundation** [done 2026-12-04] | `identity.py` (central, live-updating name / wake words / personality / style / language / voice / speed / pitch / theme); remove hard-coded names; **`permissions.py`** (levels 1–3, GUI + voice confirmation, audit log `data/actions.log`); tabbed Settings dashboard (Identity, Voice, Devices, Permissions, …); mic / speaker device selection; pytest scaffold | — |
| **2 Agent layer** [done 2026-12-04] | `agent/` package: intent → tool-group selection → plan → execute → observe → retry / recover → final answer, with Groq **native tool calling** (gpt-oss) and only the relevant tool groups per request (token budget); progress shown in the window; jarvise stays the fallback | 1 |
| **3 OS control** [done 2026-12-04] | window and workspace control (GNOME shortcuts via portal), close app (graceful, then confirm kill), Wi-Fi (nmcli), CPU / RAM / disk / processes (psutil), screen recording (GNOME built-in), restart / shutdown (level 3), clipboard history, mouse via portal pointer (new Allow) | 1 |
| **4 Files** | file agent limited to allowed folders: create, rename, move, copy, delete (confirmation, to Trash), read PDF / DOCX / TXT / MD, summarise, zip / unzip, duplicates, organise Downloads, recent files | 1, 2 |
| **5 Developer** | project registry (memory), open in VS Code, terminal runner (level 2, output captured, long-running servers as managed background jobs with stop / restart), git status / log / diff / branch / commit / pull / push, error → analyse → propose patch → approve → apply → run tests | 1, 2, 4 |
| **6 Browser** | visible Playwright browser with its own profile, multi-step tasks (navigate, read, extract, fill, download); confirmation before submitting forms, purchases or posting | 1, 2 |
| **7 Screen understanding** | Screenshot portal capture, tesseract OCR with word boxes, "what's on my screen / explain this error / read this page / where is the Save button" through the text model; `VISION_MODEL` hook | 1, sudo apt |
| **8 Avatar** | separate floating window (GTK + WebKit, transparent, resizable, movable, hide / show), character renderer chosen in Q1 below; states idle / listening / thinking / speaking / success / error / sleeping; mouth driven by the real speech audio amplitude; character packs in `avatars/` so more can be added | 1 |
| **9 Memory** | categorised memory (preferences, projects, apps, commands, instructions, conversation summaries), automatic project-location use, Memory tab to view / edit / delete | 1 |
| **10 Extras** | read desktop notifications aloud, clipboard manager; Gmail / Calendar after you create Google OAuth credentials | 1 |
| **11 QA + docs** | pytest unit tests per module, real integration tests on this laptop, README + this file updated with done / partial / not-done | all |

Permission levels (phase 1, enforced in code, not by the model):
- **Level 1, automatic:** open apps, read system info, screenshots, media, reading files in allowed folders.
- **Level 2, confirm:** terminal commands, editing source files, installing packages, system settings (Wi-Fi off, etc.), moving or overwriting files, form submission.
- **Level 3, explicit approval** (typed or clicked "Yes, do it", never voice-only): deleting files, shutdown / restart, killing processes, anything outside the allowed folders, account or security actions.
- **Never:** the model never runs a raw shell string. Commands go through a validator (allow-list of programs, dangerous-pattern block list such as `rm -rf /` or `mkfs`) and then the permission prompt.

## 4. Decisions needed from you

See the questions asked in the session: avatar technology and character, and the `sudo apt install tesseract-ocr` step.

## 5. Progress log

**Phase 1 (done, 2026-12-04)**
- **Built:** `identity.py`, `permissions.py`, the tabbed Settings dashboard (Identity, Voice, Listening, Alerts, Permissions, Appearance, About), live renaming without a restart, Kokoro voice and speed, Urdu voice / pitch / speed, mic and speaker choice, 4 live themes, the level-2 / level-3 permission dialogs (level 3 needs typed "yes") with an audit log, jarvise's own confirmations routed through it, and a pytest suite (27 tests).
- **Verified:**
  - All tests pass.
  - Real window: every tab renders.
  - Renaming to "Luna" updated the engine, wake matcher, AI instructions, header and dialogs live.
  - The level-3 dialog refused until "yes" was typed, and logged the decision.
- **Decisions recorded:** avatar = Live2D (free sample model, kept local); OCR via `sudo apt install -y tesseract-ocr tesseract-ocr-urd` (run by the user); plan order kept.

**Phase 2 (done, 2026-12-04)**
- **Built:** `agent/` package with `intent.py` (local tool-group selection, multi-step detection), `planner.py` (JSON plan for multi-step requests), `executor.py` (native tool-calling loop, permission check per call, 60 s timeouts, one retry on transient errors, stop after two failures of the same tool, summary after 8 steps) and `tools.py` (schemas from the tool descriptions, groups, argument-dependent permission levels). Also `groq_llm.chat_tools()` with the backup model, jarvise's `ReActAgent.run` replaced (with automatic fallback), progress shown in the window and terminal, and instant commands now also pass the permission check.
- **Verified with real Groq calls** (desktop actions replaced by recorders in the test):
  - Weather plus a reminder ran as parallel tool calls.
  - A follow-up ("And what about Islamabad?") kept the context.
  - A memory question was answered from memory.
  - A 3-step request got a plan and each step ran in order.
  - "Clear my shopping list" stopped at the permission check and was reported honestly.
  - An Urdu weather question got an Urdu answer.
- **Tests:** 16 new unit tests (scripted fake model: denial, two failures, unknown tool, offline), 43 in total, all passing.

**Phase 3 (done, 2026-12-04)**
- **Built:** `system_control.py` covering windows and workspaces (GNOME shortcuts), close app (polite, level 2), force stop (level 3, exact name, protected system families), system stats, top processes, Wi-Fi (off = level 2), screen recording (GNOME Screencast D-Bus held open by `recorder_helper.py`), power (suspend level 2; shutdown / restart / logout level 3), clipboard history (memory only, recorded by the window) and the mouse (`pointer_helper.py`: RemoteDesktop pointer + ScreenCast stream for absolute clicks). Instant phrases, agent groups and permission levels are wired in. `type_helper` now holds modifiers briefly, which GNOME needs for Super shortcuts.
- **Verified live on this laptop:**
  - A test window was maximised and restored (1854x1011 and back).
  - It was minimised: a screenshot pixel check showed it gone. This also confirmed the screenshot key.
  - A 2-second screen recording was made, then deleted.
  - Real CPU / RAM / disk, processes and Wi-Fi status were read.
  - Dummy programs were closed and force-stopped.
  - After the user granted the mouse permission, left click, double click, right click and scrolling all hit a test window.
- **Incident during testing:** a protection test stopped `gnome-shell-calendar-server` (a helper GNOME restarts automatically) because a name prefix matched. Fixed: exact names for force stop, protected prefixes, and the test now uses fake processes. The main desktop was not affected.
- **Tests:** 71 in total, all passing.
- **Not possible on Wayland:** listing or naming other windows. Planned via screen reading in Phase 7.
