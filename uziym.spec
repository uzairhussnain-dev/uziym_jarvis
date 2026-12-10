# PyInstaller recipe for the Windows app:  pyinstaller uziym.spec   ->  dist/Uziym/Uziym.exe
# (folder build: starts fast; the installer in installer.iss packs it into Uziym-Setup.exe)
from PyInstaller.utils.hooks import collect_all

datas, binaries, hidden = [("assets", "assets"), ("defaults.conf", ".")], [], []
for pkg in ["numpy", "faster_whisper", "ctranslate2", "kokoro_onnx", "espeakng_loader", "phonemizer", "onnxruntime",
            "language_tags", "segments", "edge_tts", "pystray", "pynput", "pycaw", "comtypes", "winotify",
            "screen_brightness_control", "_sounddevice_data", "sounddevice", "tzdata", "av", "tokenizers",
            "arabic_reshaper", "bidi", "duckduckgo_search", "keyring", "certifi", "webrtcvad", "huggingface_hub",
            "soundfile", "_soundfile_data", "pypdf", "docx", "tzlocal", "psutil"]:
    try:
        d, b, h = collect_all(pkg)
        datas += d
        binaries += b
        hidden += h
    except Exception as e:                       # package not installed: report, keep going
        print(f"collect_all({pkg}) skipped: {e}")

hidden += ["numpy._core._exceptions", "numpy._core._multiarray_umath", "engine", "setup_wizard", "win_platform", "smoke_test", "agent", "agent.tools", "agent.intent",
           "agent.planner", "agent.executor", "keyring.backends.Windows", "pynput.keyboard._win32",
           "pynput.mouse._win32", "pystray._win32", "tkinter", "tkinter.ttk", "tkinter.messagebox"]

a = Analysis(["jarvis_gui.py"], pathex=["."], datas=datas, binaries=binaries, hiddenimports=hidden,
             excludes=["torch", "chromadb", "playwright", "jarvise", "brain", "voice", "main", "memory",
                       "matplotlib", "pandas", "scipy", "IPython", "jarvis_groq", "tray_helper", "type_helper",
                       "pointer_helper", "recorder_helper", "clip_helper", "hotkey", "gi"],
             noarchive=False)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="Uziym", icon="assets/uziym.ico", console=False,
          upx=False)
coll = COLLECT(exe, a.binaries, a.datas, name="Uziym", upx=False)
