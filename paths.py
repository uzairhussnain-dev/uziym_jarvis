"""
paths.py — where Uziym keeps its program files, settings, secrets and personal data.

                 installed app (Windows .exe)                 installed app (Linux)
  CODE           the bundled program folder                    (same)
  CONFIG_DIR     %APPDATA%\\Uziym          (jarvis.conf)        ~/.config/uziym
  DATA_DIR       %LOCALAPPDATA%\\Uziym\\data (reminders, ...)   ~/.local/share/uziym/data
  MODELS_DIR     %LOCALAPPDATA%\\Uziym\\models (voice models)   ~/.local/share/uziym/models
  Groq key       Windows Credential Manager (keyring)           ~/.config/uziym/.env (mode 600)

Running from a source checkout that already has its own jarvis.conf (the original ~/jarvis
setup) keeps everything inside that folder, exactly as before. UZIYM_HOME=<dir> forces a
single folder for everything (portable mode / tests).
"""
import os
import sys
from pathlib import Path

APP = "Uziym"
FROZEN = bool(getattr(sys, "frozen", False))
IS_WINDOWS = sys.platform.startswith("win")
IS_LINUX = sys.platform.startswith("linux")
IS_MAC = sys.platform == "darwin"
SOURCE_DIR = Path(__file__).resolve().parent
CODE = Path(getattr(sys, "_MEIPASS", SOURCE_DIR))            # bundled resources (PyInstaller)


def _dirs():
    forced = os.environ.get("UZIYM_HOME")
    if forced:
        base = Path(forced).expanduser()
        return base, base / "data", base / "models", False        # portable / test folder
    if not FROZEN and (SOURCE_DIR / "jarvis.conf").exists():
        return SOURCE_DIR, SOURCE_DIR / "data", SOURCE_DIR / "models", True        # legacy checkout
    if IS_WINDOWS:
        roaming = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
        local = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        return roaming / APP, local / APP / "data", local / APP / "models", False
    if IS_MAC:
        base = Path.home() / "Library" / "Application Support" / APP
        return base, base / "data", base / "models", False
    cfg = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / APP.lower()
    share = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / APP.lower()
    return cfg, share / "data", share / "models", False


CONFIG_DIR, DATA_DIR, MODELS_DIR, LEGACY = _dirs()
CONF_FILE = CONFIG_DIR / "jarvis.conf"          # the user's own settings (written by the setup wizard)
SECRETS_FILE = CONFIG_DIR / ".env"              # Groq key on Linux / legacy
DEFAULTS_FILE = CODE / "defaults.conf"          # neutral defaults shipped with the app
KOKORO_DIR = MODELS_DIR / "kokoro"
for _d in (CONFIG_DIR, DATA_DIR, MODELS_DIR):
    try:
        _d.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass


def data(name):
    return DATA_DIR / name


def load_config(override=False):
    """defaults.conf, then the user's jarvis.conf, into os.environ (real environment variables win
    unless override=True)."""
    try:
        from dotenv import dotenv_values
    except Exception:                                    # pragma: no cover
        return {}
    merged = {}
    for f in (DEFAULTS_FILE, CONF_FILE):
        if f.exists():
            merged.update({k: v for k, v in dotenv_values(f).items() if v is not None})
    for k, v in merged.items():
        if override:
            os.environ[k] = v
        else:
            os.environ.setdefault(k, v)
    return merged


def save_config(values):
    """Write / update keys in the user's jarvis.conf, keeping comments and other lines."""
    lines = CONF_FILE.read_text(encoding="utf-8").splitlines() if CONF_FILE.exists() else [
        "# Uziym settings (written by the setup wizard; safe to edit). Your Groq key is NOT stored here."]
    done = set()
    for i, ln in enumerate(lines):
        k = ln.split("=", 1)[0].strip()
        if "=" in ln and not ln.lstrip().startswith("#") and k in values:
            lines[i] = f"{k}={values[k]}"
            done.add(k)
    lines += [f"{k}={v}" for k, v in values.items() if k not in done]
    CONF_FILE.parent.mkdir(parents=True, exist_ok=True)
    CONF_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    for k, v in values.items():
        os.environ[k] = str(v)


# ---------------------------------------------------------------- Groq key
_KEYRING_SERVICE = "Uziym"


def _keyring():
    if not IS_WINDOWS and not os.environ.get("UZIYM_USE_KEYRING"):
        return None
    try:
        import keyring
        return keyring
    except Exception:
        return None


def get_key():
    k = os.environ.get("GROQ_API_KEY", "").strip()
    if k:
        return k
    kr = _keyring()
    if kr:
        try:
            k = (kr.get_password(_KEYRING_SERVICE, "GROQ_API_KEY") or "").strip()
            if k:
                return k
        except Exception:
            pass
    if SECRETS_FILE.exists():
        try:
            from dotenv import dotenv_values
            return (dotenv_values(SECRETS_FILE).get("GROQ_API_KEY") or "").strip()
        except Exception:
            return ""
    return ""


def set_key(key):
    """Store the key privately: Windows Credential Manager, else a mode-600 file."""
    key = key.strip()
    kr = _keyring()
    if kr:
        kr.set_password(_KEYRING_SERVICE, "GROQ_API_KEY", key)
    else:
        SECRETS_FILE.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(SECRETS_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(f"GROQ_API_KEY={key}\n")
        try:
            os.chmod(SECRETS_FILE, 0o600)
        except OSError:
            pass
    os.environ["GROQ_API_KEY"] = key


def setup_done():
    """True once the first-run wizard finished (the original ~/jarvis setup counts as done)."""
    if not get_key() or not CONF_FILE.exists():
        return False
    return LEGACY or "SETUP_DONE=1" in CONF_FILE.read_text(encoding="utf-8")
