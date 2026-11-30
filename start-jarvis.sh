#!/usr/bin/env bash
# Launch Uziym / Fatima (jarvise + Groq).
# Options: --gui --text-only --wake --verbose --models --check --hotkey-install --hotkey-remove
set -euo pipefail
J="$HOME/jarvis"
cd "$J"
source "$J/venv/bin/activate"
case "${1:-}" in
  --models)  # list Groq models available to your key (key never printed)
    exec python - <<'PY'
import requests
from dotenv import dotenv_values
import os
k = dotenv_values(os.path.expanduser("~/jarvis/.env")).get("GROQ_API_KEY") or os.environ.get("GROQ_API_KEY")
r = requests.get("https://api.groq.com/openai/v1/models", headers={"Authorization": f"Bearer {k}"}, timeout=20)
r.raise_for_status()
for m in sorted(x["id"] for x in r.json()["data"]): print(m)
PY
    ;;
  --check) shift; exec python "$J/selftest.py" "$@" ;;   # e.g. --check net prayer
  --gui)   shift; exec python "$J/jarvis_gui.py" "$@" ;;
  --hotkey-install) exec /usr/bin/python3 "$J/hotkey.py" --install ;;   # Super+J, Super+Shift+J
  --hotkey-remove)  exec /usr/bin/python3 "$J/hotkey.py" --remove ;;
esac
exec python "$J/jarvis_groq.py" "$@"
