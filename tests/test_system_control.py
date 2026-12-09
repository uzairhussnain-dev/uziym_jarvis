"""Phase 3: routing, permission levels, and real (harmless) system operations on this laptop."""
import subprocess
import time
from pathlib import Path

import pytest

import permissions as P
import system_control as S
from agent.tools import level_for
import pytest  # noqa: E402
import sys as _sys  # noqa: E402

linux_only = pytest.mark.skipif(not _sys.platform.startswith('linux'), reason='Linux / GNOME only')


@pytest.mark.parametrize("text,tool,arg", [
    ("minimize this window", "window", "minimize"), ("next workspace", "window", "next_workspace"),
    ("cpu usage", "system_stats", None), ("how much ram is left", "system_stats", None),
    ("what's using my cpu", "top_processes", None), ("turn off wifi", "wifi", "off"),
    ("is wifi connected", "wifi", "status"), ("record my screen", "screen_record", "start"),
    ("stop recording", "screen_record", "stop"), ("shut down the laptop", "power", "shutdown"),
    ("restart", "power", "restart"), ("sleep", "power", "suspend"), ("close firefox", "close_app", None),
    ("force close chrome", "kill_process", None), ("clipboard history", "clipboard_history", None),
    ("paste item 2", "clipboard_paste", None), ("double click", "mouse", "double_click"),
    ("right click", "mouse", "right_click"), ("move the mouse left 300", "mouse", "move"),
])
def test_routing(text, tool, arg):
    hit = S.match_direct(text)
    assert hit and hit[0] == tool
    if arg:
        assert hit[1].get("action") == arg


def test_not_hijacked():
    assert S.match_direct("turn off bluetooth") is None
    assert S.match_direct("close this tab") is None and S.match_direct("close this window") is None


def test_levels():
    assert level_for("power", {"action": "shutdown"}) == P.EXPLICIT
    assert level_for("power", {"action": "suspend"}) == P.CONFIRM
    assert level_for("kill_process", {"name": "x"}) == P.EXPLICIT
    assert level_for("close_app", {"name": "x"}) == P.CONFIRM
    assert level_for("wifi", {"action": "off"}) == P.CONFIRM and level_for("wifi", {"action": "status"}) == P.AUTO
    assert level_for("system_stats", {}) == P.AUTO


def test_clipboard_history_memory_only():
    S.clipboard_clear()
    for t in ["one", "two", "one"]:
        S.clipboard_record(t)
    assert list(S.CLIP) == ["one", "two"]
    assert "1. one" in S.clipboard_history()


# ---------------- real operations (safe)
def test_real_stats():
    out = S.system_stats()
    assert "CPU" in out and "RAM" in out and "disk" in out
    assert "Top by memory" in S.top_processes({"by": "memory"})


@linux_only
def test_real_wifi_status():
    assert S.wifi({"action": "status"}).startswith("Wi-Fi is")


@linux_only
def test_real_close_and_kill_dummy(tmp_path):
    """Only touches dummy programs started here, under a unique name."""
    import shutil
    dummy = tmp_path / "uziymdummyproc"
    shutil.copy("/bin/sleep", dummy)
    p = subprocess.Popen([str(dummy), "300"])
    time.sleep(0.3)
    assert S.close_app({"name": "uziymdummyproc"}).startswith("Closed")
    assert p.wait(5) is not None
    q = subprocess.Popen(["bash", "-c", "trap '' TERM; sleep 300"])      # ignores the polite request
    time.sleep(0.3)
    out = S.kill_process({"name": str(q.pid)})
    assert out.startswith("Stopped") and q.wait(5) is not None


@linux_only
def test_real_screen_recording():
    assert S.screen_record({"action": "start"}).startswith("Recording")
    time.sleep(2)
    out = S.screen_record({"action": "stop"})
    f = S._REC["file"]
    assert "saved" in out and f.exists() and f.stat().st_size > 10000
    f.unlink()                                       # test file, not yours
