"""
groq_llm.py — Groq chat calls with a backup model, plus an internet check.

Backup brain: Groq's free tier limits each model separately (about 8,000 tokens per
minute and 1,000 requests per day; qwen also only 1,000 *output* tokens per minute).
When the main model (GROQ_MODEL, qwen) is rate-limited or down, the same question
goes to BACKUP_MODEL (openai/gpt-oss-120b) instead of answering "rate limit".
After a 429 the main model is skipped until its limit resets.

Offline: if the internet is down, callers get OFFLINE_MSG at once instead of
waiting for timeouts.
"""
import json
import os
import re
import socket
import time
from pathlib import Path

import requests

API = "https://api.groq.com/openai/v1"
OFFLINE_MSG = ("I'm offline right now. Without internet I can still tell the time and prayer times, "
               "change the volume and brightness, open apps, set reminders and manage your lists.")
STATUS = {"last_model": "", "primary_blocked_until": 0.0, "offline": False, "last_backup": 0.0}
_NET = {"ok": True, "checked": 0.0}


# ---------------------------------------------------------------- key / models
def key():
    k = os.environ.get("GROQ_API_KEY", "").strip()
    if not k:
        try:
            from dotenv import dotenv_values
            k = (dotenv_values(Path(__file__).resolve().parent / ".env").get("GROQ_API_KEY") or "").strip()
        except Exception:
            k = ""
    return k


def primary_model():
    return os.environ.get("GROQ_MODEL", "qwen/qwen3.8-27b").strip()


def backup_model():
    m = os.environ.get("BACKUP_MODEL", "openai/gpt-oss-120b").strip()
    return "" if m.lower() in ("", "0", "off", "none") else m


# ---------------------------------------------------------------- internet check
def net_ok(max_age=20.0):
    """True if the internet looks reachable (cached for max_age seconds)."""
    now = time.time()
    if now - _NET["checked"] < max_age:
        return _NET["ok"]
    ok = False
    for host in ("1.1.1.1", "8.8.8.8"):          # plain IPs: no DNS wait when offline
        try:
            socket.create_connection((host, 443), timeout=1.5).close()
            ok = True
            break
        except OSError:
            continue
    _NET.update(ok=ok, checked=now)
    STATUS["offline"] = not ok
    return ok


def mark_offline():
    _NET.update(ok=False, checked=time.time())
    STATUS["offline"] = True


# ---------------------------------------------------------------- helpers
def strip_think(text):
    """Remove the model's hidden reasoning, including a stray closing </think> without an opening tag."""
    text = re.sub(r"<think>.*?</think>", "", text or "", flags=re.S)
    if "</think>" in text:
        text = text.split("</think>")[-1]
    return text.strip()


def failed_tool_call_to_text(err):
    """gpt-oss sometimes emits a *native* tool call (Groq error tool_use_failed).
    Turn it into jarvise's text format:  Action: tool_name: {json}"""
    try:
        call = json.loads(err.get("failed_generation") or "")
        if isinstance(call, list):
            call = call[0]
        name = str(call.get("name", "")).split(".")[-1]
        args = call.get("arguments", call.get("parameters", {}))
        if isinstance(args, str):
            args = json.loads(args or "{}")
        if name:
            return f"Action: {name}: {json.dumps(args)}"
    except Exception:
        pass
    return ""


def _payload(model, messages, max_tokens, temperature):
    p = {"model": model, "messages": messages, "temperature": temperature, "max_tokens": max_tokens}
    if model.startswith("qwen/"):
        p["reasoning_effort"] = "none"             # thinking wastes the tiny output budget
    elif "gpt-oss" in model:
        p["reasoning_effort"] = "low"
        p["max_tokens"] = max_tokens + 400         # its (hidden) reasoning counts as output
    return p


def _retry_after(r):
    try:
        v = float(r.headers.get("retry-after") or 0)
    except ValueError:
        v = 0.0
    if not v:                                       # "Please try again in 7.66s" / "in 2m30s"
        m = re.search(r"try again in (?:(\d+)m)?([\d.]+)s", r.text or "")
        if m:
            v = int(m.group(1) or 0) * 60 + float(m.group(2))
    return v or 10.0


def _human_wait(sec):
    sec = int(round(sec))
    if sec < 60:
        return f"{max(sec, 5)} seconds"
    if sec < 3600:
        m = round(sec / 60)
        return f"{m} minute{'s' if m != 1 else ''}"
    h = round(sec / 3600)
    return f"{h} hour{'s' if h != 1 else ''}"


def _content(r):
    r.encoding = "utf-8"
    msg = (r.json().get("choices") or [{}])[0].get("message") or {}
    content = msg.get("content") or ""
    if not content.strip() and msg.get("tool_calls"):
        fn = msg["tool_calls"][0].get("function", {})
        content = failed_tool_call_to_text({"failed_generation": json.dumps(
            {"name": fn.get("name"), "arguments": fn.get("arguments") or "{}"})})
    return strip_think(content)


# ---------------------------------------------------------------- main entry
def chat(messages, max_tokens=None, temperature=0.7, model=None, session=None, timeout=60, log=None):
    """Ask Groq. Returns (text, model_used). Never raises; problems come back as a
    short spoken-style message. model_used is "offline" / "limit" / "error" on failure."""
    max_tokens = int(max_tokens or os.environ.get("GROQ_MAX_TOKENS", "350"))
    if not net_ok():
        return OFFLINE_MSG, "offline"
    primary = model or primary_model()
    backup = backup_model()
    order = [primary]
    if backup and backup != primary:
        blocked = time.time() < STATUS["primary_blocked_until"] or os.environ.get("FORCE_BACKUP") == "1"
        order = [backup, primary] if blocked else [primary, backup]
    post = (session or requests).post
    headers = None if session is not None else {"Authorization": f"Bearer {key()}"}
    waits, last_err = [], ""
    for i, m in enumerate(order):
        is_last = i == len(order) - 1
        for attempt in range(3):
            try:
                r = post(f"{API}/chat/completions", json=_payload(m, messages, max_tokens, temperature),
                         headers=headers, timeout=timeout)
            except requests.exceptions.ConnectionError as e:
                if log:
                    log.error(f"Groq connection failed: {e}")
                mark_offline()
                return OFFLINE_MSG, "offline"
            except requests.exceptions.RequestException as e:
                last_err = f"{type(e).__name__}"
                break                                       # timeout: try the other model
            if r.status_code == 200:
                text = _content(r)
                if text:
                    STATUS["last_model"] = m
                    if m != primary:
                        STATUS["last_backup"] = time.time()
                        if log:
                            log.info(f"Answered by backup model {m}")
                    return text, m
                last_err = "empty reply"
                break
            if r.status_code == 429:
                wait = _retry_after(r)
                if m == primary:
                    STATUS["primary_blocked_until"] = time.time() + min(max(wait, 5.0), 120.0)
                if log:
                    log.warning(f"Groq rate limit on {m} (retry after {wait:.0f}s)")
                if is_last and wait <= 12 and attempt < 2:  # nothing else to try: short wait
                    time.sleep(max(wait, 1.5))
                    continue
                waits.append(wait)
                last_err = "rate"
                break
            try:
                err = r.json().get("error", {}) or {}
            except Exception:
                err = {"message": f"HTTP {r.status_code}"}
            if err.get("code") == "tool_use_failed":
                text = failed_tool_call_to_text(err)
                if text:
                    STATUS["last_model"] = m
                    return text, m
            last_err = str(err.get("message") or f"HTTP {r.status_code}")[:160]
            if log:
                log.error(f"Groq error on {m}: {last_err}")
            if r.status_code in (401, 403):
                return "Sorry, Groq rejected the API key. See 'Rotate the Groq key' in the README.", "error"
            break                                           # 400/404/5xx: try the other model
    if last_err == "rate" or (waits and last_err in ("", "empty reply")):
        return (f"Groq's free limit is used up for now. Please try again in {_human_wait(min(waits))}.",
                "limit")
    return f"Sorry, Groq returned an error: {last_err or 'no answer'}.", "error"


def ask(system, user, max_tokens=500, temperature=0.3):
    """One-shot question (used by tools: translate, fix grammar, summarise)."""
    msgs = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    return chat(msgs, max_tokens=max_tokens, temperature=temperature)


# ---------------------------------------------------------------- native tool calling (agent/)
def chat_tools(messages, tools, max_tokens=500, temperature=0.3, log=None, timeout=60):
    """Groq chat with native tool calling. Returns (message_dict, model_used).
    message_dict has "content" and maybe "tool_calls"; on failure model_used is
    "offline" / "limit" / "error" and content explains it. Same backup logic as chat()."""
    if not net_ok():
        return {"content": OFFLINE_MSG}, "offline"
    primary, backup = primary_model(), backup_model()
    order = [primary] + ([backup] if backup and backup != primary else [])
    if len(order) == 2 and (time.time() < STATUS["primary_blocked_until"] or os.environ.get("FORCE_BACKUP") == "1"):
        order.reverse()
    headers = {"Authorization": f"Bearer {key()}"}
    waits, last_err = [], ""
    for i, m in enumerate(order):
        payload = _payload(m, messages, max_tokens, temperature)
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"
        for attempt in range(3):
            try:
                r = requests.post(f"{API}/chat/completions", json=payload, headers=headers, timeout=timeout)
            except requests.exceptions.ConnectionError:
                mark_offline()
                return {"content": OFFLINE_MSG}, "offline"
            except requests.exceptions.RequestException as e:
                last_err = type(e).__name__
                break
            if r.status_code == 200:
                r.encoding = "utf-8"
                msg = (r.json().get("choices") or [{}])[0].get("message") or {}
                msg["content"] = strip_think(msg.get("content") or "")
                if msg.get("tool_calls") or msg["content"]:
                    STATUS["last_model"] = m
                    if m != primary:
                        STATUS["last_backup"] = time.time()
                    return msg, m
                last_err = "empty reply"
                break
            if r.status_code == 429:
                wait = _retry_after(r)
                if m == primary:
                    STATUS["primary_blocked_until"] = time.time() + min(max(wait, 5.0), 120.0)
                if log:
                    log.warning(f"Groq rate limit on {m} (retry after {wait:.0f}s)")
                if i == len(order) - 1 and wait <= 12 and attempt < 2:
                    time.sleep(max(wait, 1.5))
                    continue
                waits.append(wait)
                last_err = "rate"
                break
            try:
                err = r.json().get("error", {}) or {}
            except Exception:
                err = {}
            last_err = str(err.get("message") or f"HTTP {r.status_code}")[:200]
            if log:
                log.error(f"Groq error on {m}: {last_err}")
            if r.status_code in (401, 403):
                return {"content": "Sorry, Groq rejected the API key."}, "error"
            break
    if last_err == "rate":
        return {"content": f"Groq's free limit is used up for now. Please try again in {_human_wait(min(waits))}."}, "limit"
    return {"content": f"Sorry, Groq returned an error: {last_err or 'no answer'}."}, "error"
