import json
from pathlib import Path

import permissions as P


def test_level1_is_automatic_and_logged():
    assert P.request("open firefox", level=P.AUTO)
    log = [json.loads(l) for l in P.LOG.read_text().splitlines()]
    assert log[-1]["decision"] == "auto"


def test_level2_uses_confirmer(monkeypatch):
    asked = []
    monkeypatch.setattr(P, "CONFIRMER", [lambda t, d, l: asked.append((t, l)) or False])
    assert not P.request("run git push", "git push origin main", P.CONFIRM)
    assert asked == [("run git push", 2)]
    assert json.loads(P.LOG.read_text().splitlines()[-1])["decision"] == "denied"


def test_confirmer_crash_means_no(monkeypatch):
    monkeypatch.setattr(P, "CONFIRMER", [lambda *a: 1 / 0])
    assert not P.request("delete a file", level=P.EXPLICIT)


def test_paths(monkeypatch):
    home = Path.home()
    assert P.path_level(home / "Documents" / "a.txt") == P.AUTO
    assert P.path_level(home / ".ssh" / "id_rsa") == P.EXPLICIT          # hidden
    assert P.path_level("/etc/passwd") == P.EXPLICIT                      # outside allowed
    assert P.path_level(Path(P.__file__).parent / ".env") == P.EXPLICIT   # her own secrets
    monkeypatch.setenv("ALLOWED_DIRS", str(home / "Documents"))
    assert P.path_level(home / "Downloads" / "x.pdf") == P.EXPLICIT
