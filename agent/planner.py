"""
agent/planner.py — for multi-step requests, ask the model for a short numbered plan first.
The plan is shown to the user (progress) and given to the executor as guidance.
Single-step requests skip this (saves a Groq call).
"""
import json
import re

import groq_llm


def make_plan(text, tool_names, log=None):
    system = ("You plan tasks for a desktop voice assistant. Break the user's request into at most 6 short, "
              "concrete steps, in order. Use only these abilities: " + ", ".join(sorted(tool_names)) +
              ". Reply with ONLY a JSON array of strings, nothing else.")
    out, used = groq_llm.chat([{"role": "system", "content": system}, {"role": "user", "content": text}],
                              max_tokens=250, temperature=0.2, log=log)
    if used in ("offline", "limit", "error"):
        return []
    m = re.search(r"\[.*\]", out, re.S)
    try:
        steps = json.loads(m.group(0)) if m else []
    except Exception:
        steps = [s.strip(" -*0123456789.") for s in out.splitlines() if s.strip()]
    return [str(s).strip() for s in steps if str(s).strip()][:6]
