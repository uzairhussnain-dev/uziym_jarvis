# Uziym: Fatima, your Jarvis

**Uziym** is the app, **Fatima** is the assistant. She is a voice assistant for this Ubuntu laptop, built on the `jarvise` package and **Groq** (groq.com, *not* xAI/Grok). She understands English and Urdu, answers out loud, and can control the laptop.

She greets you with *"Hello, I am Fatima, your Jarvis."* Names, greeting and wake words are set in `jarvis.conf` (`APP_NAME`, `ASSISTANT_NAME`, `GREETING`, `WAKE_NAMES`).

## Install on Windows (for anyone)

1. **Download `Uziym-Setup.exe`** from this repository's **Releases** page: the release called "Uziym for Windows (latest build)".
2. **Run it.** It installs for your user only, with no admin rights needed, and adds **Uziym** to the Start menu.
3. **The setup wizard opens on first start** and asks for everything Uziym needs:
   - **Your own free Groq API key.** Get it at [console.groq.com/keys](https://console.groq.com/keys). The wizard checks it with Groq before continuing, then stores it in the **Windows Credential Manager**. It's never written to a file or uploaded.
   - **Your assistant:** name, wake word ("Hey <name>"), English voice, answer language (auto / English / Urdu).
   - **Your city:** looked up online. It's used for the weather and (optionally) prayer times, with the calculation method suggested for your country.
   - **Microphone and speaker,** with a live mic test and a test tone.
   - **The voice download** (~200 MB, once).
   - **Start at login** and the keyboard shortcuts.
4. **Talk:** say *"Hey <name>"*, press **Ctrl+Alt+J** (Ctrl+Alt+Shift+J for dictation), or type in the window. Uziym lives in the **notification area** (tray) next to the clock.

**Where Windows keeps Uziym's files:**
- **Settings:** `%APPDATA%\Uziym\jarvis.conf`
- **Your data** (reminders, lists, memory): `%LOCALAPPDATA%\Uziym\data`
- **Voice models:** `%LOCALAPPDATA%\Uziym\models`
- **Run setup again:** Start menu → **Uziym setup (run again)**.

**How the installer is made.** It's built and tested automatically on a real Windows machine by GitHub Actions ([`.github/workflows/windows.yml`](.github/workflows/windows.yml)) on every push. The release includes the test reports `smoke-exe.json` and `smoke-source.json`. Every check is real:
- the engine and router
- the voice is synthesised, and the offline recogniser hears it back
- clipboard, Start-menu apps, screenshots, windows, battery, keyring
- a real Groq answer, if the repository has a `GROQ_API_KEY` secret

**What differs on Windows:**
- **Shortcuts:** Ctrl+Alt+J instead of Super+J.
- **Typing Urdu:** typed directly, with no clipboard step.
- **Windows can be listed** by name.
- **Wi-Fi on/off, Bluetooth and Focus assist** open the matching Windows Settings page. Windows doesn't let apps switch them without admin rights.
- **Screen recording:** use Win+Alt+R (Xbox Game Bar).
- **Not available on Windows:** the "Hey Jarvis" extra model, and screen reading (Phase 7, Linux first).

**Building it yourself:**
```powershell
py -3.12 -m pip install -r requirements-windows.txt pyinstaller
pyinstaller uziym.spec                    # -> dist\Uziym\Uziym.exe
iscc installer.iss                        # -> Output\Uziym-Setup.exe (Inno Setup 6)
dist\Uziym\Uziym.exe --selftest report.json
```

## Contents

1. [Start and stop](#1-start-and-stop)
2. [How to talk to her](#2-how-to-talk-to-her)
3. [Everything she can do](#3-everything-she-can-do): [weather](#31-weather-and-air-quality), [prayer times](#32-prayer-times-and-prayer-alerts), [news and cricket](#33-news-and-cricket), [currency](#34-dollar-rate-and-currency), [morning briefing](#35-morning-briefing), [dictation](#36-dictation-type-what-you-say), [selected text](#37-selected-text-read-translate-fix-summarize), [reminders](#38-reminders-and-timers), [lists](#39-to-do-and-shopping-lists), [memory](#310-memory-she-remembers-you), [browser keys](#311-browser-and-keyboard-by-voice), [battery and Bluetooth](#312-battery-and-bluetooth), [files](#313-files-and-folders), [screenshot and Do Not Disturb](#314-screenshot-and-do-not-disturb), [WhatsApp](#315-whatsapp), [apps, YouTube, volume, typing](#316-apps-websites-youtube-volume-brightness-media-lock-typing), [time and date](#317-time-and-date)
4. [The window](#4-the-window)
5. [Voices](#5-voices)
6. [Backup brain and Groq's free limits](#6-backup-brain-and-groqs-free-limits)
7. [Offline mode](#7-offline-mode)
8. [Settings reference](#8-settings-reference)
9. [Privacy: what goes where](#9-privacy-what-goes-where)
10. [Install, internals and troubleshooting](#10-install-internals-and-troubleshooting)

---

## 1. Start and stop

| How | What happens |
|---|---|
| **At login** | Uziym starts by itself, minimized, about 10 s after you log in (`~/.config/autostart/jarvis.desktop`). |
| **App menu** | Click **Uziym**. If it's already running, this just brings its window to the front. |
| **Super+J** | If Uziym isn't running, the shortcut starts it. |
| **Terminal** | `~/jarvis/start-jarvis.sh --gui` (window) or `~/jarvis/start-jarvis.sh` (terminal only). |

- **Only one Uziym runs at a time**, so she never answers twice.
- **Closing the window** hides it to the **top bar** (the orb icon at the top right). She keeps listening and still gives reminders and alerts. To quit, open the top-bar icon's menu and choose **Quit Uziym**.
- If the top-bar icon isn't available, closing the window quits Uziym.
- **To stop starting at login**, delete `~/.config/autostart/jarvis.desktop`, or switch it off in GNOME Tweaks → Startup Applications.

Terminal options:

```bash
~/jarvis/start-jarvis.sh                  # voice + text in the terminal ("Hey Fatima", or Enter to talk)
~/jarvis/start-jarvis.sh --gui            # the window
~/jarvis/start-jarvis.sh --text-only      # keyboard only, no mic or speaker
~/jarvis/start-jarvis.sh --check          # self-test: key, Groq, voice, mic, wake word, internet sources
~/jarvis/start-jarvis.sh --models         # list the Groq models your key can use
~/jarvis/start-jarvis.sh --hotkey-install # add the Super+J / Super+Shift+J shortcuts (already done)
~/jarvis/start-jarvis.sh --hotkey-remove  # remove them
```

## 2. How to talk to her

| Way | How |
|---|---|
| **"Hey Fatima"** | Say it, wait for the short **ding**, then speak. Or say it all in one breath: *"Hey Fatima, what's the weather?"* |
| **Super+J** (keyboard shortcut) | Works in any app. Press it, hear the ding, speak. She stops listening when you stop talking. |
| **Talk button / F2 / Ctrl+Space** | In the window. Same as Super+J. |
| **Type** | Type in the box at the bottom of the window and press Enter. |
| **Enter** (terminal version) | Press Enter on an empty line, speak, press Enter again. |

**Stopping her:** press **Super+J** while she is talking, or **Esc** / **Stop speaking** in the window. Starting to talk to her also stops her.

**Conversation mode** (on by default). After she answers a *spoken* question, she listens for about 6 seconds for a follow-up, with no "Hey Fatima" needed. She remembers the context, so *"And in Karachi?"* works. Saying "thanks", "that's all", "bye", "بس" or "شکریہ" ends the conversation; staying silent ends it too. Switch it off with the checkbox in the window.

**How "Hey Fatima" works.** While she's idle, short phrases you say are transcribed **on the laptop** (faster-whisper `tiny.en`, nothing is sent online). She wakes only when a phrase **starts** with her name ("Hey/Hi/OK Fatima…", "Fatima, …"). "My friend Fatima is coming" is ignored. `WAKE_DEBUG=1 ~/jarvis/start-jarvis.sh` prints what this check hears. The old "hey jarvis" detector is off (`WAKE_HEY_JARVIS=0`) because it fired on "hey Fatima".

**Urdu.** Speak Urdu and she replies in Urdu, with her Urdu voice. All features work in Urdu: Urdu requests go to the AI model, which picks the right tool, for example *"کل لاہور کا موسم کیسا ہوگا؟"* or *"مغرب کب ہے؟"*. The instant phrases in the tables below are English.

---

## 3. Everything she can do

Most commands in the tables below are recognized **instantly on the laptop**, with no AI call. They are fast and don't use your Groq allowance; many even work offline. Anything else, such as other wording, Urdu, or general questions, goes to the AI model, which uses the same tools.

### 3.1 Weather and air quality

| Say | She answers |
|---|---|
| "What's the weather?" / "How's the weather today?" | Now and today, plus **air quality (AQI)**: *"Right now in Lahore it's 16 degrees and clear. Today: 11 to 23 degrees, no rain expected. Air quality is very unhealthy (AQI 273), so wear a mask and limit time outside."* |
| "Weather tomorrow" / "Will it rain tomorrow?" | Tomorrow's forecast with the chance of rain. |
| "What's the weather in Karachi?" / "...in Islamabad tomorrow" | Any city. Pakistani cities are found first. |
| "What's the air quality?" / "How is the smog today?" | Current weather with AQI. |

- **Source:** [Open-Meteo](https://open-meteo.com), which is free and needs no key. Only the city's coordinates are sent.
- **Your city:** `CITY=Lahore`, `CITY_LAT`, `CITY_LON` in `jarvis.conf`.
- **AQI meaning (US scale):** 0–50 good, 51–100 moderate, 101–150 unhealthy for sensitive people, 151–200 unhealthy, 201–300 very unhealthy, over 300 hazardous.

### 3.2 Prayer times and prayer alerts

| Say | She answers |
|---|---|
| "Prayer times" / "Namaz timings" / "Prayer times for tomorrow" | All of today's times, and which prayer is next. |
| "When is Maghrib?" / "Asr time" / "What time is Fajr tomorrow?" | One prayer, with how long until it. Spellings like zuhr, zohar, asar and magrib work too. |
| "Next prayer" / "When is the next namaz?" | The next prayer and how long until it. |
| "When is sehri?" / "When is iftar?" | Fajr and Maghrib. |
| "Maghrib time in Karachi" | Another city. |

**Alerts.** Ten minutes before each prayer you get a desktop notification and a soft chime, and she says *"Maghrib is in 10 minutes, at 4:59 PM."*
- Switch alerts off or on in the window: **Settings → Prayer alerts**.
- Choose which prayers get alerts with `PRAYER_ALERTS=fajr,dhuhr,asr,maghrib,isha`. Remove `fajr` if you don't want a spoken alert early in the morning.
- Change how early with `PRAYER_ALERT_MINUTES=10`.

**How the times are worked out.** They're calculated on the laptop, so they work **offline**, using the same maths as aladhan.com and most prayer apps.
- **Method:** University of Islamic Sciences, Karachi (`PRAYER_METHOD=karachi`), with **Hanafi** Asr (`PRAYER_ASR=hanafi`). Checked against aladhan.com for Lahore on 30 Nov 2026, where every time matched to the minute.
- **Other methods:** `mwl`, `isna`, `egypt`, `makkah`, `jafari` (Shia, Fiqh Jafaria), `tehran`. `PRAYER_ASR=standard` gives the earlier (Shafi'i) Asr.
- **If your mosque is a few minutes different,** add offsets: `PRAYER_ADJUST=fajr:+2,isha:-3`.
- **On Fridays,** Dhuhr is called "Dhuhr (Jummah day)". The alert is for the start of Dhuhr, not your mosque's Jummah time.

### 3.3 News and cricket

| Say | She answers |
|---|---|
| "What's the news?" / "Top headlines" | The top 5 headlines from **Dawn**. |
| "Pakistan news" / "Sports news" / "Business news" / "World news" | Headlines for that topic, from Dawn. |
| "Urdu news" / "News in Urdu" | Headlines from **BBC Urdu** (Geo Urdu if BBC is down), read in her Urdu voice. |
| "Cricket score" / "What's the Pakistan score?" | Live scores from **ESPNcricinfo**. She reads Pakistan's match if one is on; otherwise up to 3 other matches. |
| "India score" / "Is there any cricket match today?" | Another team / what's live. |

- Scores are read like *"Pakistan: 245 for 6, batting. Australia: 290 all out."*
- The feed has scores only. It doesn't include overs or "needs X runs".

### 3.4 Dollar rate and currency

| Say | She answers |
|---|---|
| "Dollar rate" / "What's the euro rate today?" / "Riyal rate" | One unit in Pakistani rupees. |
| "How much is 100 dollars in rupees?" | *"100 US dollars is about 27,649 Pakistani rupees at today's rate."* |
| "Convert 5000 rupees to dollars" / "How many rupees is 50 riyals?" | Any direction. |

- **Currencies:** dollars, rupees (Pakistani; say "Indian rupees" for INR), euros, pounds, Saudi riyals, UAE dirhams, Kuwaiti dinars, Qatari riyals, yuan, yen, Canadian and Australian dollars, lira, ringgit, taka, afghani, francs.
- **Source:** open.er-api.com. These are daily *mid-market* rates; the open-market (dealer) rate in Pakistan can differ by a few rupees.
- Gold prices aren't available.

### 3.5 Morning briefing

Say **"Good morning"**, **"Briefing"** or **"What's my day like?"**. She tells you:
- the date
- the weather and air quality
- the prayer times left today
- your reminders for today
- the first items on your to-do list
- the top 3 news headlines

She also gives the briefing **by herself** the first time Uziym starts each day before noon, normally when you log in. Switch that off in **Settings → Morning briefing**, or with `BRIEFING_ON_START=0`. It speaks for about 30–40 seconds; press Super+J or Esc to stop her.

### 3.6 Dictation (type what you say)

1. Say **"Start typing"**, or press **Super+Shift+J**, or click **Dictation** in the window.
2. Click where the text should go: WhatsApp, Word, a browser box, anything.
3. Speak normally. After each pause, what you said is **typed for you**, in English or **Urdu**.
4. Say **"Stop typing"** (or "stop", "that's all", "بس"), or press **Super+Shift+J** or **Super+J**.

| Say while dictating | Does |
|---|---|
| "new line" / "new paragraph" | Presses Enter once / twice. |
| "comma", "full stop", "question mark", "exclamation mark" | Types the punctuation. Whisper also adds punctuation on its own. |
| "delete that" / "scratch that" / "undo" | Deletes the last piece she typed. |
| "stop typing" | Ends dictation. |

How it behaves:
- **A pause of about 0.9 s ends a phrase** (`DICTATION_PAUSE_SECONDS`).
- **After 60 s of silence, dictation stops by itself** (`DICTATION_TIMEOUT`).
- **While dictating she doesn't answer questions.** The window and the top-bar icon turn **violet**, and each typed piece is shown in the window.
- **Urdu is typed via the clipboard** (copy + Ctrl+V), so it works in any app. Whatever was on the clipboard gets replaced.
- **It needs internet.** Groq Whisper does the speech recognition, because the offline one is too inaccurate for typing.
- **It uses the keyboard permission you gave once** (see [typing](#316-apps-websites-youtube-volume-brightness-media-lock-typing)).

### 3.7 Selected text: read, translate, fix, summarize

Highlight text anywhere (a web page, a document, a message) and say:

| Say | Does |
|---|---|
| "Read this" / "Read the selected text" | Reads it aloud. Urdu text is read in her Urdu voice. Up to about 3,000 characters. |
| "Translate this" / "Translate this to Urdu" / "...to English" | Speaks the translation, shows it in the window, and **copies** it, so Ctrl+V pastes it. Urdu text goes to English, and anything else to Urdu, unless you name a language. |
| "Translate this and type it" | Types the translation **over** your selection. |
| "Fix the grammar" / "Correct this" / "Proofread this" | **Types the corrected text over your selection.** Use it in an editable box (an email or message you're writing). |
| "Summarize this" / "Explain this" | A short spoken summary or simple explanation. |

- If nothing is highlighted, she uses what you last **copied**.
- Translate, fix and summarize use the AI model (Groq).

### 3.8 Reminders and timers

When one is due you get a desktop notification and an alarm sound, and she says it out loud.

| Say | Does |
|---|---|
| "Remind me in 20 minutes to call Ali" / "Remind me to drink water in 1 hour" | Reminder after a delay. |
| "Remind me at 5:30 pm to pray Maghrib" / "Remind me tomorrow at 9am to submit the report" | Reminder at a time. |
| **"Remind me every day at 10 pm to take medicine"** | **Repeating**, every day. |
| "Remind me to drink water every 2 hours" | Repeats every N hours or minutes. |
| "Remind me every weekday at 9 am to check email" / "...every weekend at 10" | Monday to Friday / Saturday and Sunday. |
| "Every Friday at 1 pm remind me to go for Jummah" / "...every Monday and Thursday at 6 pm" | Chosen days. |
| "Remind me every morning to exercise" | Morning 9 AM, afternoon 3 PM, evening 6 PM, night 9 PM. |
| "Set a timer for 5 minutes" / "10 minute timer" | Countdown. |
| "What are my reminders?" | Lists them, repeating ones too. |
| "Cancel reminder about medicine" / "Cancel all reminders" | Cancels them; this stops a repeating one for good. |

- **Saving:** reminders are kept in `data/reminders.json`, so they survive restarts.
- **Missed reminders:** if the laptop was off when one was due, she tells you at the next start: *"You missed a reminder…"*. A repeating one is then scheduled for its next time.

### 3.9 To-do and shopping lists

| Say | Does |
|---|---|
| "Add eggs, milk and bread to my shopping list" | Adds 3 items. |
| "Put call Ali on my to-do list" / "Add submit report to my todo list" | Adds a task. A to-do item isn't split at "and". |
| "Add Inception to my movies list" | Any list name works; a new list is created. |
| "What's on my shopping list?" / "Read my to-do list" / "Show my lists" | Reads them. |
| "Remove milk from my shopping list" / "Mark call Ali as done" | Removes an item. |
| "Clear my shopping list" | Empties a list. |

- **In the window**, click **Lists** to see every list. Tick an item when it's done, or type a new one and press Enter.
- The morning briefing mentions your to-do list.
- Lists are saved in `data/lists.json`.

### 3.10 Memory (she remembers you)

| Say | Does |
|---|---|
| "Remember that my sister's birthday is 12 March" / "Remember my car is a white Corolla" | Saves it permanently. |
| "When is my sister's birthday?" / "What's my sister's name?" | She uses what you told her, even after a restart. |
| "What do you remember about me?" | Lists everything. |
| "Forget my car" / "Forget everything" | Deletes one fact or all of them. "Forget everything" first saves a backup in `data/memory_facts.bak.json`. |

- **How it works:** saved facts (`data/memory_facts.json`) are added to every question she sends to the AI, so she uses them by herself. For example, ask *"What should I gift my sister?"* in March.
- **What gets used:** the latest 40 facts.
- **Not for secrets:** don't save passwords. Facts are sent to Groq along with your questions.
- **"Remember to call mom at 5"** (with a time) is treated as a reminder request, not a fact.

### 3.11 Browser and keyboard by voice

These press keys in the window that's in front, usually your browser.

| Say | Key |
|---|---|
| "New tab" / "Close tab" / "Reopen closed tab" | Ctrl+T / Ctrl+W / Ctrl+Shift+T |
| "Next tab" / "Previous tab" | Ctrl+Tab / Ctrl+Shift+Tab |
| "Go back" / "Go forward" / "Refresh" | Alt+Left / Alt+Right / F5 |
| "Scroll down" / "Scroll up" / "Go to the top" / "Go to the bottom" | Page Down / Page Up / Ctrl+Home / Ctrl+End |
| "Full screen" (again to exit) | F11 |
| "Zoom in" / "Zoom out" / "Reset zoom" | Ctrl+= / Ctrl+- / Ctrl+0 |
| "New window" / "Private window" / "Close this window" | Ctrl+N / Ctrl+Shift+P / Alt+F4 |
| "Switch window" / "Show desktop" | Alt+Tab / Super+D |
| "Press enter" / "Press escape" / "Undo" / "Select all" / "Save it" | Enter / Esc / Ctrl+Z / Ctrl+A / Ctrl+S |
| "Press control shift T" / "Press alt F4" / "Press F5" | Any key combination. |

- With conversation mode on, you can keep going without the wake word: *"Hey Fatima, scroll down"* … *"scroll down"* … *"go back"*.
- **Use "Hey Fatima" or Super+J for these.** If you click the Talk button, the Uziym window is the one in front, so the keys go there.

### 3.12 Battery and Bluetooth

| Say | Does |
|---|---|
| "How much battery?" / "Battery" / "Is the laptop charging?" | *"Battery is at 76% and charging, full in about 40 minutes."* or *"...about 3 hours left."* |
| "Turn on Bluetooth" / "Turn off Bluetooth" / "Bluetooth status" | Bluetooth on/off, and what's connected. |
| "Connect my earbuds" / "Connect my headphones" / "Connect BGT" | Turns Bluetooth on if needed and connects a **paired** device. Words like earbuds, headphones or speaker pick your audio device. |
| "Disconnect my earbuds" | Disconnects. |

- **Battery warnings.** While unplugged, at **20%** and **10%** you get a notification and a warning sound, and she says *"Battery is low, 20 percent. Please plug in the charger."* Change the levels with `BATTERY_WARN_LEVELS=20,10`, or switch warnings off in **Settings**.
- **New Bluetooth devices** must be paired once in Settings → Bluetooth. After that, voice can connect them.

### 3.13 Files and folders

| Say | Does |
|---|---|
| "Open downloads" / "Open my documents folder" / "Open pictures" / "Open screenshots" | Opens the folder in Files. |
| "Open my CV" / "Open my resume" | Finds the best matching file in Desktop, Documents, Downloads, Pictures, Music or Videos and opens it. CV and resume count as the same thing. |
| "Open the PDF I downloaded today" / "...yesterday" / "...this week" | The newest matching file in Downloads. |
| "Find my CV" / "Where is my assignment?" / "Find the invoice files" | Tells you the names and folders instead of opening. |

- **Types you can say:** pdf, word, document, excel, powerpoint, slides, photo or picture or image, screenshot, video, song or music, zip, notes.
- **What gets searched:** your normal folders, up to 6 folders deep. Hidden folders and program folders (venv, node_modules and similar) are skipped.
- **Read-only:** she only *opens* files. She never moves or deletes them.

### 3.14 Screenshot and Do Not Disturb

| Say | Does |
|---|---|
| "Take a screenshot" | Whole screen, using GNOME's own Shift+Print. |
| "Take a screenshot of this window" | The window in front (Alt+Print). |
| "Turn on do not disturb" / "Focus mode" | Notification pop-ups are hidden. |
| "Turn off do not disturb" | Pop-ups are back. |

- **Screenshots** are saved in **Pictures → Screenshots**, and the screenshot is also copied, so you can paste it straight away.
- **Do Not Disturb still lets her speak.** Reminders and prayer alerts are still spoken and play their sound; only the pop-ups are hidden.

### 3.15 WhatsApp

1. **Save a contact once:** *"Save contact Ali 0300 1234567"* or *"Save Sara's number +92 321 7654321"*.
2. **Send:** *"WhatsApp Ali: I'm coming in 10 minutes"*, *"Send a WhatsApp message to Ali saying I'll be late"*, or *"WhatsApp Ali I'm coming"*.
3. She opens **WhatsApp Web** in Firefox with the message already typed. **Check it, then press Enter**, or say "press enter".

| Say | Does |
|---|---|
| "Open WhatsApp chat with Ali" | Opens the chat with no message. |
| "List my contacts" / "Delete contact Ali" | Manage contacts. |

- **She never sends by herself.** You always press Enter, so a misheard message can't go out.
- **Numbers:** Pakistani numbers like 0300… become +92 300…. For other countries, say the number with its country code.
- **Where contacts are kept:** `data/contacts.json`, on this laptop only.
- **First time:** WhatsApp Web must be logged in once in Firefox (scan the QR code with your phone). If WhatsApp Web is already open in another tab, WhatsApp asks you to click **Use here**.

### 3.16 Apps, websites, YouTube, volume, brightness, media, lock, typing

| Say | Does |
|---|---|
| "Open Firefox" / "Open calculator" / "Open VS Code" / "Open terminal" | Launches an installed app. If there's no such app, she tries a folder or file with that name. |
| "Open youtube.com" | Opens the website. |
| "Play Mehndi Laga Ke Rakhna on YouTube" / "YouTube DDLJ songs" | Plays the top video in Firefox. |
| "Volume up" / "Volume down" / "Set volume to 40" / "Mute" / "Unmute" | Speaker volume. |
| "Brightness up" / "Brightness down" / "Brightness 50" | Screen brightness, never below 5%. |
| "Play" / "Pause" / "Next song" / "Previous song" | Media in Firefox, Spotify, VLC and similar players. |
| "Lock screen" | Locks the laptop. |
| "Type Hello World" / "Write an email to my boss saying…" / "… لکھو" | **Types** the text into the window you click. It waits 2 seconds (`TYPE_DELAY`) so you can click first. Urdu is pasted for you. |
| "Copy meeting at 5 PM" | Puts the text on the clipboard. |

**How typing works on Wayland.** Apps normally can't press keys in other windows. `type_helper.py` uses GNOME's official Remote Desktop permission, limited to the **keyboard only**. You allowed it once, and the token is saved in `data/portal_token` (mode 600, never committed). **To revoke it, delete that file.** After that, typing falls back to copying the text, and dictation and browser keys stop working.

**For safety, she can't** run shell commands, run code, delete or move files, shut down, send messages by herself, or control the mouse.

### 3.17a Windows, programs, system, Wi-Fi, recording, power, clipboard, mouse

| Say | Does | Permission |
|---|---|---|
| "Minimize this window" / "Maximize" / "Restore the window" | GNOME shortcuts on the window in front | automatic |
| "Next workspace" / "Previous workspace" / "Move this window to the next workspace" / "Show all windows" / "Show apps" | workspaces and overview | automatic |
| "Close Firefox" / "Quit VS Code" | asks the program to close, so it can save or ask you | **Yes / No** |
| "Force close Chrome" / "Kill chrome" | stops it (only if closing didn't work) | **type "yes"** |
| "CPU usage" / "How much RAM is left?" / "Disk space" / "Laptop temperature" | CPU, RAM, disk, temperature, uptime | automatic |
| "What's using my CPU?" / "Top processes by memory" | the 5 heaviest programs | automatic |
| "Wi-Fi status" / "List Wi-Fi networks" / "Turn on Wi-Fi" | Wi-Fi | automatic |
| "Turn off Wi-Fi" | Wi-Fi off (she warns that she'll be offline) | **Yes / No** |
| "Record my screen" / "Stop recording" | GNOME's recorder, saved in **Videos → Screencasts**; stops by itself after an hour | automatic |
| "Sleep" / "Suspend" | sleep | **Yes / No** |
| "Shut down the laptop" / "Restart" / "Log out" | after 4 seconds | **type "yes"** |
| "Clipboard history" / "Paste item 2" / "Clear clipboard history" | the last 25 things you copied | automatic |
| "Click" / "Double click" / "Right click" / "Move the mouse left 300" / "Move the mouse to the middle" / "Scroll down with the mouse" | mouse | automatic |

- **Protected programs:** the desktop itself, system services (gnome-*, gsd-*, pipewire, systemd, …) and Uziym can never be closed or stopped by voice. Force-stopping needs the exact program name.
- **Clipboard history** is kept **only in memory** while the window runs. It's never written to disk, and it's empty after a restart.
- **The mouse** uses GNOME's Remote Desktop + screen-share permission. You allowed it once, and the token is in `data/portal_token_pointer` (delete it to revoke). With it, clicks can go to exact screen positions, which Phase 7 (screen reading) will use for *"click the Save button"*.
- **Wayland limit:** apps can't list other windows or read their titles, so "which windows are open?" will come with screen reading (Phase 7).

### 3.17 Time and date

| Say | She answers |
|---|---|
| "What time is it?" / "What's the date?" / "What day is it?" | Instantly, also offline. |
| "What time is it in Dubai?" / "...in India" / "...in London" | Any country, city or timezone. |

---

## 4. The window

**The orb** shows what she's doing:

| Colour | Meaning |
|---|---|
| **Cyan** | Ready. |
| **Green** | Listening. The core grows with your voice. |
| **Amber** | Understanding or thinking. |
| **Blue** | Speaking. The core moves with her voice. |
| **Violet** | Dictation is on. |
| **Grey** | Wake word off. |
| **Red** | Offline, or an error. |

**Buttons:**

| Button | Does |
|---|---|
| **Talk** (F2, Ctrl+Space) | Start listening. |
| **Dictation** | Start or stop dictation. |
| **Lists** | Show your lists on the right. Tick an item when it's done; type a new one and press Enter. |
| **Settings** | See below. |
| **Stop speaking** (Esc) | Interrupt her. |
| **Clear** | Clear the chat. |

**Settings window** (tabs):
- **Identity:** name, app name, wake words, greeting, personality, answer length (short / normal / detailed), answer language (auto / English / Urdu). **Save identity** applies everything at once, with no restart: wake words, how she introduces herself, the window, the top-bar icon.
- **Voice:** Kokoro or Groq English voice, which Kokoro voice (12 voices), speaking speed, Urdu voice, Urdu pitch and speed, with **Test English** / **Test Urdu**.
- **Listening:** continuous listening (wake word), conversation mode, **microphone and speaker** choice. The speaker changes at once; the microphone after restarting Uziym.
- **Alerts:** prayer alerts, morning briefing, battery warnings.
- **Permissions:** the three safety levels, the allowed folders, and your recent decisions.
- **Appearance:** themes Midnight, Ocean, Sakura and Emerald, applied live.

**Permission levels.** Every risky action goes through `permissions.py`; the model can't skip it.
- **Level 1, automatic:** open apps, read information, screenshots, media.
- **Level 2, a Yes / No pop-up:** terminal commands, changing or moving files, installing packages, system settings, submitting forms.
- **Level 3, you must type "yes":** deleting files, shutdown or restart, closing programs by force, anything outside `ALLOWED_DIRS` (default: your home folder; hidden folders and Uziym's own data always count as level 3).
- **Log:** every decision is written to `data/actions.log`.

- **Saved:** your choices are kept in `data/settings.json` and override `jarvis.conf`.

**Top-bar icon:** an orb in the top-right corner, coloured like the window's orb. Its menu has: show/hide window, talk, start/stop dictation, wake word on/off, and quit.
- It needs Ubuntu's **AppIndicators** extension, which is on by default.
- If you don't see the icon, check that the extension is on in the Extensions app, or run `gnome-extensions enable ubuntu-appindicators@ubuntu.com`.

**Other:**
- Urdu messages are shown right-to-left in Noto Naskh Arabic.
- Anything risky that the AI wants to do opens a pop-up asking your permission.

## 5. Voices

**English, two choices** (Settings → English voice, or say *"use the new voice"* / *"use the old voice"*):

1. **Emma** (`ENGLISH_VOICE=kokoro`, default). Kokoro runs on the laptop, offline and unlimited. Long answers are spoken sentence by sentence, so she starts talking sooner.
2. **Groq's Orpheus voice** (`ENGLISH_VOICE=groq`). More natural, but online. Voices: `GROQ_TTS_VOICE=hannah`, `autumn` or `diana` (female); `austin`, `daniel` or `troy` (male).
   - **Turn it on once:** Groq needs the account owner to accept this model's terms. Open https://console.groq.com/playground?model=canopylabs%2Forpheus-v1-english while logged in, accept, then say *"use the new voice"* and press **Test voice**.
   - **Until then,** she keeps using Emma and tells you why.
   - **Free-tier limits** are about 10 requests a minute and 100 a day, roughly 50–100 answers a day. When they run out, she switches back to Emma for a while by herself.
   - **Long texts** (over 600 characters, such as the news or the briefing) always use Emma.

**Urdu:** Microsoft's neural voice **Gul** (`URDU_VOICE=ur-IN-GulNeural`), with a raised pitch for a "cute" sound (`URDU_PITCH=+32Hz`, `URDU_RATE=+10%`; use `+0Hz` / `+0%` for her natural voice).
- **Needs internet.** The reply text is sent to Microsoft. Offline, or with `URDU_VOICE=espeak`, she uses espeak, which sounds robotic.
- **Why not Uzma or Asad:** Microsoft rejects Western digits, Latin words ("YouTube", "Ctrl+V") and symbols inside Urdu text, and the Pakistani voices also fail randomly.
- **How mixed replies are handled:**
  - English words are spoken with a matching English voice (`en-IN-NeerjaNeural`).
  - Digits become Urdu digits.
  - All pieces are made in parallel, with 3 tries each.
  - espeak is used only for a single piece that still fails.

**Speech recognition** is Groq `whisper-large-v3-turbo` (`STT_ENGINE=groq`); your recorded audio is sent to Groq.
- **Language:** with `STT_LANGUAGE=auto` it accepts English and Urdu. Urdu that Whisper mislabels as Hindi, Arabic or Persian, or as low-confidence English, is re-checked as Urdu.
- **Offline,** the laptop's own Whisper (tiny) is used automatically.

## 6. Backup brain and Groq's free limits

**Free-tier limits.** Groq's free tier allows each model about **8,000 tokens per minute** and **1,000 requests per day**. The main model also has only 1,000 *output* tokens a minute. One question with a tool uses 2 requests of about 1,500 tokens each, so asking many questions quickly used to end in "rate limit".

**What Uziym does about it:**
- **Backup brain.** When the main model (`GROQ_MODEL=qwen/qwen3.8-27b`) is rate-limited or has a problem, the same question goes to **`BACKUP_MODEL=openai/gpt-oss-120b`**, which has its own separate allowance. The main model is then skipped until its limit resets, usually under a minute. Backup answers can use tools too.
  - The window shows *"last answer came from the backup model"* when that happens.
  - `BACKUP_MODEL=off` turns this off.
- **Instant commands use no allowance.** Almost everything in section 3 is recognized on the laptop without any AI call.
- **A smaller tool list.** Every tool's description is sent with every question, so the descriptions are short. jarvise tools that can't work here were removed: Outlook and Gmail (no login set up), multi-agent, planner, the code runner and research. The tool list went from about 1,560 to about 980 tokens per question.
- **If both models are out,** she says how long to wait: *"Groq's free limit is used up for now. Please try again in 40 seconds."*

### How she thinks (the agent)
Questions that aren't instant commands go to Uziym's own agent (`agent/`), which uses Groq's **native tool calling**:
1. **Intent (local, free):** works out which tool groups the request needs (weather / reminders / apps / system / keys / lists / WhatsApp / web …), and sends only those tools to Groq. That keeps each question small for the free limit.
2. **Plan:** a request with several steps (*"open YouTube, then set the volume to 30, and after that add milk to my shopping list"*) first gets a short plan. The plan appears in the window.
3. **Execute:** she calls the tools, several in a row or at the same time. Each call is shown in the window as `→ weather(city="Karachi")`, and the status line says what's running.
4. **Observe and recover:** tool results go back to the model. A failed tool is reported to the model, which may try another way. A network or timeout failure is retried once. The same tool failing twice stops the task with an honest message. Rate limits switch to the backup model.
5. **Answer:** she never claims something was done if a tool failed or you didn't allow it.

**Follow-ups and safety:**
- **Follow-ups:** she keeps the last 4 exchanges, so *"And in Islamabad?"* works.
- **Permissions:** every tool call, and every instant command, passes the permission levels first. For example, *"clear my shopping list"* asks you.
- **Switching back:** `AGENT_ENGINE=jarvise` in `jarvis.conf` switches back to the old jarvise text loop. If the new agent ever crashes, she falls back to jarvise by herself.

## 7. Offline mode

If the internet is down, she notices within seconds. The window shows **Offline** with a red orb.
- **What still works:** "Hey Fatima" and the hotkey; time and date; **prayer times**; volume, brightness, media and lock; opening apps, folders and files; reminders and timers; lists and memory; battery and Bluetooth; browser keys and screenshots.
- **How:** speech is recognized by the laptop's own Whisper, which is less accurate, and English replies use Emma.
- **What needs internet:** questions to the AI, weather, news, cricket, currency, translation, dictation and the Urdu voice. If you ask for one of these, she says she's offline instead of waiting for timeouts.

## 8. Settings reference

All of these live in `~/jarvis/jarvis.conf`, which has no secrets. Restart Uziym after editing it.

| Setting | Default | What it does |
|---|---|---|
| `APP_NAME`, `ASSISTANT_NAME`, `GREETING`, `GREET_ON_START` | Uziym, Fatima, … | Names and the greeting. |
| `WAKE_NAMES` | fatima | Names that wake her (comma-separated). |
| `WAKE_WORD_ENABLED`, `WAKE_HEY_JARVIS` | 1, 0 | Wake word on; old "hey jarvis" detector off. |
| `WAKE_WAIT_SECONDS`, `WAKE_SILENCE_SECONDS`, `WAKE_MAX_SECONDS` | 5, 1.2, 10 | How long she waits for you to start, the pause that ends your request, and the longest request. |
| `CONVERSATION_MODE`, `FOLLOWUP_SECONDS` | 1, 6 | Follow-up listening. |
| `GROQ_MODEL`, `BACKUP_MODEL`, `GROQ_MAX_TOKENS` | qwen/qwen3.8-27b, openai/gpt-oss-120b, 350 | Models. |
| `STT_ENGINE`, `STT_LANGUAGE` | groq, auto | Speech recognition. |
| `TTS_VOICE`, `ENGLISH_VOICE`, `GROQ_TTS_VOICE` | bf_emma, kokoro, hannah | English voices. |
| `URDU_VOICE`, `URDU_PITCH`, `URDU_RATE` | ur-IN-GulNeural, +32Hz, +10% | Urdu voice. |
| `CITY`, `CITY_LAT`, `CITY_LON`, `CITY_TZ`, `HOME_COUNTRY` | Lahore, 31.5204, 74.3587, Asia/Karachi, PK | Your location. If you change `CITY`, also change or delete the coordinates. |
| `PRAYER_METHOD`, `PRAYER_ASR`, `PRAYER_ADJUST` | karachi, hanafi, (empty) | Prayer-time calculation. |
| `PRAYER_ALERTS_ENABLED`, `PRAYER_ALERT_MINUTES`, `PRAYER_ALERTS` | 1, 10, all five | Prayer alerts. |
| `BRIEFING_ON_START` | 1 | Morning briefing at the first start before noon. |
| `BATTERY_ALERTS`, `BATTERY_WARN_LEVELS` | 1, 20,10 | Battery warnings. |
| `TYPE_DELAY` | 2 | Seconds before "type …" starts typing. |
| `PERSONALITY`, `RESPONSE_STYLE`, `REPLY_LANGUAGE` | friendly…, short, auto | Personality and answer style (also in Settings → Identity). |
| `SPEECH_SPEED`, `THEME` | 1.0, midnight | Kokoro speed; window theme. |
| `ALLOWED_DIRS` | ~ | Folders she may work in without level-3 approval. |
| `AGENT_ENGINE` | native | `native` (agent/, tool calling) or `jarvise` (old text loop). |
| `DICTATION_PAUSE_SECONDS`, `DICTATION_TIMEOUT` | 0.9, 60 | Dictation. |

**Personal data** is in `~/jarvis/data/`, which is never committed to git:

| File | Contents |
|---|---|
| `reminders.json` | Reminders. |
| `lists.json` | Lists. |
| `memory_facts.json` | What she remembers about you. |
| `contacts.json` | WhatsApp contacts. |
| `settings.json` | Choices made in the window. |
| `prayer_alerts.json` | Which prayer alerts were already given today. |
| `briefing.json` | The last briefing date. |
| `geo_cache.json` | City coordinates that were looked up. |
| `portal_token` | The keyboard permission. |
| `jarvis.sock` | The hotkey socket. |
| `jarvis.lock` | The single-instance lock. |
| `jarvis.log` | The log. |

**Keyboard shortcuts** were added with `start-jarvis.sh --hotkey-install`. They are GNOME custom shortcuts, so you can change the keys in Settings → Keyboard → Keyboard Shortcuts → Custom Shortcuts, under "Uziym: talk / stop" and "Uziym: dictation on/off".

## 9. Privacy: what goes where

| Data | Goes to |
|---|---|
| "Hey Fatima" check | Nowhere; it runs on the laptop. |
| Your voice when she's listening (after the wake word, hotkey or Talk) and while dictating | Groq (speech recognition). |
| Your questions, saved facts (memory), the current date and city | Groq (AI model). |
| English replies, only with the Groq voice | Groq. With Emma, nothing leaves the laptop. |
| Urdu replies | Microsoft (Urdu voice). |
| City coordinates | Open-Meteo (weather). |
| Feed downloads | Dawn, BBC, ESPNcricinfo, open.er-api (no personal data). |
| Prayer times, reminders, lists, contacts, files, battery, Bluetooth, keys | Stay on the laptop. |

The Groq key lives only in `~/jarvis/.env` (mode 600) and is never printed, logged or committed.

---

## 10. Install, internals and troubleshooting

### Install from this repo (new machine)

```bash
sudo apt install -y python3-venv portaudio19-dev espeak-ng ffmpeg python3-gi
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
./start-jarvis.sh --hotkey-install
```

For the app-menu entry, copy `jarvis.desktop.example` to `~/.local/share/applications/jarvis.desktop`. For start at login, copy `jarvis-autostart.desktop.example` to `~/.config/autostart/jarvis.desktop`. In both, replace `~` with your full home path. `.env` (your key), `venv/`, `models/` and `data/` are listed in `.gitignore` and never committed.

### Files

| File | What it is |
|---|---|
| `start-jarvis.sh` | Launcher (see section 1 for options). |
| `jarvis_groq.py` | The engine: wraps `jarvise`, adds Groq, voices, wake word, conversation mode, dictation, hotkey socket, backup brain, offline mode. |
| `jarvis_gui.py` | The window. |
| `tray_helper.py` | The top-bar icon (StatusNotifierItem over D-Bus, system python3-gi). |
| `hotkey.py` | What Super+J / Super+Shift+J run; installs and removes the shortcuts. |
| `groq_llm.py` | Groq chat with the backup model, plus the internet check. |
| `daily_info.py` | Weather, air quality, prayer times and alerts, news, cricket, currency, briefing. |
| `lists_memory.py` | Lists and memory. |
| `reminders.py` | Reminders, repeating reminders, timers, notifications and sounds. |
| `pc_control.py` | Apps, websites, YouTube, volume, brightness, media, lock, typing, browser keys, battery, Bluetooth, files, screenshot, Do Not Disturb, WhatsApp, selected text. |
| `type_helper.py` | Types and presses keys through GNOME's Remote Desktop permission (keyboard only). |
| `clip_helper.py` | Clipboard and selected text. |
| `settings.py` | Settings changed in the window. |
| `identity.py` | Name, wake words, personality, style, language, voices, speed, theme: one place, live updates. |
| `permissions.py` | Safety levels 1–3, confirmation dialogs, `data/actions.log`. |
| `agent/` | The agent: `intent.py` (tool groups, multi-step?), `planner.py`, `executor.py` (tool loop, permissions, retries), `tools.py` (schemas, groups, levels). |
| `system_control.py` | Windows, workspaces, closing / force-stopping programs, CPU / RAM / disk, processes, Wi-Fi, screen recording, power, clipboard history, mouse. |
| `pointer_helper.py`, `recorder_helper.py` | Mouse via the GNOME portals; screen recording via GNOME's recorder (system python3-gi). |
| `engine.py` | The app's engine (Windows + Linux, no jarvise): voice in/out, one mic stream, router, agent, dictation, hotkeys, single instance. |
| `paths.py`, `defaults.conf` | Per-user folders and private key storage; neutral defaults shipped with the app. |
| `setup_wizard.py` | First-run setup (key, name, city, mic, downloads, start-up). |
| `win_platform.py` | Windows versions of typing, keys, mouse, volume, brightness, clipboard, windows, Wi-Fi, power, tray / hotkeys, autostart. |
| `smoke_test.py`, `uziym.spec`, `installer.iss`, `requirements-*.txt` | Real self-test, PyInstaller recipe, Windows installer, dependencies. |
| `tests/` | `venv/bin/python -m pytest tests` (runs on temporary data, never your real files). |
| `docs/UPGRADE_PLAN.md` | Audit and phase plan for the big upgrade. |
| `selftest.py` | `--check`. |

### Why there is a wrapper (`jarvis_groq.py`)

Plain `jarvise --way` doesn't work well on this laptop. The wrapper fixes each problem without editing the package:

1. **It asks for the provider, key and model every time**, and saves the key to `./.env` without restricting permissions. The wrapper reads Groq settings from the files above instead.
2. **Its push-to-talk needs root** (the `keyboard` library reads `/dev/input` and reacts in every app). The wrapper uses Enter, the hotkey and the Talk button instead.
3. **It has no wake word.** The wrapper adds "Hey Fatima" (local name check).
4. **faster-whisper and PyAV 15+ clash** (`open() got an unexpected keyword argument 'metadata_errors'`). The wrapper removes that option.
5. **Groq replies sometimes came back empty or garbled.** The wrapper reads UTF-8, handles 429s with the backup model, translates native tool calls into jarvise's text format, and speaks only the final answer.
6. **`get_time` ignored timezones.** The wrapper replaces it.
7. **Interrupting her froze the app** (`AudioOutput.stop()` deadlock). The wrapper releases the lock first.
8. **She heard her own voice.** The wake word ignores audio while she speaks. Her voice also no longer raises the room-noise level, which used to make "Hey Fatima" fail right after she spoke.
9. **Kokoro files were looked for inside the venv.** The wrapper points to `~/jarvis/models/kokoro`, with espeak as the fallback.

### Model notes

- **Use `qwen/qwen3.8-27b` as the main model.** It reliably follows jarvise's text tool format.
- **Don't use `openai/gpt-oss-*` as the main model.** They try native tool calls, which caused empty replies. They're fine as the *backup*, because the wrapper translates those calls.
- **The main model's reply cap is `GROQ_MAX_TOKENS=350`, and Qwen's thinking step is off,** because Groq counts the reply cap against the 1,000 output-tokens-a-minute limit.

### Rotate the Groq key

1. Create a new key at https://console.groq.com/keys and delete the old one there.
2. Replace the saved key. Your typing is hidden and the file stays private:
   ```bash
   (umask 077; read -rsp "New Groq API key: " k; echo; printf 'GROQ_API_KEY=%s\n' "$k" > ~/jarvis/.env; unset k); chmod 600 ~/jarvis/.env
   ```
3. Run `~/jarvis/start-jarvis.sh --check`.

### Troubleshooting

**She doesn't react to "Hey Fatima"**
- Check the wake-word checkbox (or Settings), and that the orb isn't grey.
- Use **Super+J** instead in noisy rooms.
- `WAKE_DEBUG=1 ~/jarvis/start-jarvis.sh` shows what the local check hears.
- Mic input is set to 60% (at 100% your voice clipped). Check it with `wpctl get-volume @DEFAULT_AUDIO_SOURCE@`; change it with `wpctl set-volume @DEFAULT_AUDIO_SOURCE@ 0.6`. If the mic is muted: `wpctl set-mute @DEFAULT_AUDIO_SOURCE@ 0`.

**Super+J does nothing**
- Run `~/jarvis/start-jarvis.sh --hotkey-install` again.
- Check Settings → Keyboard → Custom Shortcuts.
- Pressing it when Uziym isn't running starts Uziym.

**No top-bar icon:** `gnome-extensions enable ubuntu-appindicators@ubuntu.com`, then restart Uziym. The icon also disappears while the screen is locked; that's normal.

**Dictation, browser keys, screenshot or "type" do nothing**
- These need the keyboard permission (`data/portal_token`).
- If you deleted it, say *"type hello"* once and click **Allow** in GNOME's pop-up.
- Dictation also needs internet.

**"Read this" says nothing is selected:** highlight the text again (some apps clear the selection when you click elsewhere), or copy it with Ctrl+C.

**Prayer times are a few minutes off from your mosque:** use `PRAYER_ADJUST` (section 3.2). Check `CITY_LAT` / `CITY_LON` if you moved city.

**Weather, news, cricket or currency say "couldn't get…":** check the internet. These free services are sometimes slow from Pakistan; she waits up to about 10 s.

**"Groq's free limit is used up":** wait the time she says. Asking many AI questions in a row uses the per-minute limit; instant commands don't.

**Groq errors**
- `401`: the key is wrong or revoked; rotate it.
- `404 model not found`: run `--models` and choose one from the list.
- Logs: `~/jarvis/data/jarvis.log`.

**Audio**
- Test the mic and speaker: `arecord -d 3 -f S16_LE -r 16000 /tmp/t.wav && aplay /tmp/t.wav`.
- `PortAudio library not found`: `sudo apt install -y portaudio19-dev libportaudio2`.
- **Kokoro missing:** she speaks with espeak instead. Re-download the files:
  ```bash
  cd ~/jarvis/models/kokoro && for f in kokoro-v1.0.int8.onnx voices-v1.0.bin; do curl -fLO https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/$f; done
  ```
- **Whisper hears "thank you…" from silence:** that's background noise. Speak closer, or lower the mic level.

**Window won't open:** if Uziym is already running, opening it again brings that window to the front. Start-up errors are written to `~/jarvis/data/gui-crash.log`.

**Frozen:** quit from the top-bar icon. If that doesn't work, run `pkill -f jarvis_gui.py` (or `pkill -f jarvis_groq.py` for the terminal version).

**Python or install problems**
- Always start with `start-jarvis.sh`, which uses the venv.
- Reinstall:
  ```bash
  ~/jarvis/venv/bin/pip install "jarvise[all]==1.1.0" && ~/jarvis/venv/bin/pip install --no-deps openwakeword==0.6.0
  ```
- `--no-deps` matters. openwakeword 0.6 asks for `tflite-runtime`, which has no Python 3.12 build. Ignore that warning from `pip check`.
- Warnings about **Ollama not running** are harmless, because Uziym uses Groq.

### Fallback

`jarvis-buddy` (PyPI) also talks to Groq, but it is text-only and lets the AI run shell commands with no confirmation. It is not installed. Use it only if jarvise breaks:

```bash
python3 -m venv ~/jarvis/buddy && ~/jarvis/buddy/bin/pip install jarvis-buddy
```
