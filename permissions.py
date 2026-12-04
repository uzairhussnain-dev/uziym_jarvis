"""
permissions.py — the safety layer every risky tool goes through. Enforced in code,
never left to the AI model.

  LEVEL 1  AUTO      open apps, read system info, screenshots, media, read files in allowed folders
  LEVEL 2  CONFIRM   terminal commands, editing / moving / overwriting files, installing packages,
                     system settings, submitting web forms           -> Yes / No pop-up
  LEVEL 3  EXPLICIT  deleting files, shutdown / restart, killing processes, anything outside the
                     allowed folders, account / security actions     -> you must TYPE "yes"

Every decision is written to data/actions.log (one JSON line each).
The window installs CONFIRMER (a dialog); without a window the terminal asks.
Allowed folders: ALLOWED_DIRS in jarvis.conf (default: your home folder, except hidden ones).
"""
import json
import os
import threading
import time
from pathlib import Path

AUTO, CONFIRM, EXPLICIT = 1, 2, 3
NAMES = {AUTO: "automatic", CONFIRM: "needs your OK", EXPLICIT: "needs explicit approval"}
LOG = Path(__file__).resolve().parent / "data" / "actions.log"
CONFIRMER = [None]      # fn(title: str, detail: str, level: int) -> bool   (set by the window)
ANNOUNCER = [None]      # fn(text) - she says "I need your permission..." (set by the engine)
_lock = threading.Lock()


def audit(action, detail, level, decision):
    try:
        LOG.parent.mkdir(exist_ok=True)
        with _lock, open(LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps({"time": time.strftime("%Y-%m-%d %H:%M:%S"), "action": action, "level": level,
                                "decision": decision, "detail": str(detail)[:500]}, ensure_ascii=False) + "\n")
    except Exception:
        pass


def _terminal_confirm(title, detail, level):
    try:
        print(f"\n[{NAMES[level]}] {title}\n{detail}")
        if level >= EXPLICIT:
            return input('Type "yes" to allow: ').strip().lower() == "yes"
        return input("Allow? [y/N] ").strip().lower() in ("y", "yes")
    except Exception:
        return False


def request(action, detail="", level=CONFIRM):
    """True if the action may run. Level 1 is always allowed (but still logged)."""
    if level <= AUTO:
        audit(action, detail, level, "auto")
        return True
    if ANNOUNCER[0]:
        try:
            ANNOUNCER[0](f"I need your permission to {action}. Please check the pop-up.")
        except Exception:
            pass
    fn = CONFIRMER[0] or _terminal_confirm
    try:
        ok = bool(fn(action, detail, level))
    except Exception:
        ok = False
    audit(action, detail, level, "allowed" if ok else "denied")
    return ok


DENIED = "Okay, I didn't do it, because it wasn't allowed."


# ---------------------------------------------------------------- folders
def allowed_dirs():
    raw = os.environ.get("ALLOWED_DIRS") or str(Path.home())
    return [Path(os.path.expanduser(p.strip())).resolve() for p in raw.split(",") if p.strip()]


def path_level(path, base=AUTO):
    """Raise the level for paths outside the allowed folders, or inside hidden / system ones."""
    try:
        p = Path(os.path.expanduser(str(path))).resolve()
    except Exception:
        return EXPLICIT
    inside = any(p == d or d in p.parents for d in allowed_dirs())
    hidden = any(part.startswith(".") for part in p.parts[len(Path.home().parts):]) if \
        Path.home() in p.parents else False
    protected = str(p).startswith(str(Path(__file__).resolve().parent / "data")) or p.name == ".env"
    if not inside or hidden or protected:
        return EXPLICIT
    return base
