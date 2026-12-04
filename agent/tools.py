"""
agent/tools.py — turns the registered tools into Groq native tool definitions.

Every tool already registered for jarvise (pc_control, reminders, daily_info, lists_memory,
engine tools, jarvise's own web_search / browser / system_monitor) becomes a ToolSpec with:
  * a JSON schema derived from the "Args: {...}" example in its description,
  * a group (only the groups a request needs are sent to Groq - token budget),
  * a permission level (permissions.py), raised for dangerous argument values.
"""
import json
import re
from dataclasses import dataclass, field

import permissions as P

GROUPS = {
    "core": ["get_time", "get_date", "remember", "recall", "web_search"],
    "info": ["weather", "prayer_times", "news", "cricket", "currency", "briefing"],
    "reminders": ["set_reminder", "set_timer", "list_reminders", "cancel_reminder"],
    "lists": ["list_add", "list_show", "list_remove", "list_clear", "list_memories", "forget"],
    "apps": ["open_app", "open_website", "play_youtube", "open_folder", "find_file"],
    "system": ["volume", "brightness", "media", "lock_screen", "battery", "bluetooth", "do_not_disturb",
               "screenshot", "system_monitor", "system_stats", "top_processes", "wifi", "power", "screen_record",
               "close_app", "kill_process", "window"],
    "keys": ["type_text", "copy_text", "browser_keys", "press_keys", "selected_text", "dictation", "window",
             "clipboard_history", "clipboard_paste", "clipboard_clear"],
    "mouse": ["mouse", "window"],
    "comms": ["whatsapp", "save_contact", "remove_contact", "list_contacts"],
    "web": ["web_search", "browser"],
    "settings": ["set_english_voice"],
}
# tools never offered to the native agent (replaced by better ones, or need setup we don't have)
HIDDEN = {"filesystem", "get_working_directory"}
LEVELS = {"list_clear": P.CONFIRM, "remove_contact": P.CONFIRM, "lock_screen": P.AUTO,
          "close_app": P.CONFIRM, "kill_process": P.EXPLICIT}


def level_for(name, args):
    """Permission level for one call (some arguments make a call riskier)."""
    lvl = LEVELS.get(name, P.AUTO)
    if name == "forget" and str(args.get("query", "")).strip().lower() in ("everything", "all", "everything about me"):
        lvl = P.CONFIRM
    if name == "cancel_reminder" and str(args.get("which", "")).lower() in ("all", "everything"):
        lvl = P.CONFIRM
    if name == "power":
        lvl = P.CONFIRM if str(args.get("action", "")).lower() in ("suspend", "sleep") else P.EXPLICIT
    if name == "wifi" and str(args.get("action", "")).lower() in ("off", "disable"):
        lvl = P.CONFIRM
    if name == "window" and args.get("action") == "close":
        lvl = P.CONFIRM
    if name == "browser_keys" and args.get("action") == "close_window":
        lvl = P.CONFIRM
    if name == "press_keys" and re.search(r"alt\+f4|ctrl\+alt\+(delete|backspace)|super\+l", str(args.get("keys", "")), re.I):
        lvl = P.CONFIRM
    return lvl


@dataclass
class ToolSpec:
    name: str
    fn: object
    description: str
    schema: dict = field(default_factory=dict)
    groups: tuple = ()

    def definition(self):
        return {"type": "function", "function": {"name": self.name, "description": self.description,
                                                 "parameters": self.schema}}


_ARG_RX = re.compile(r'"(\w+)":\s*("(?:[^"\\]|\\.)*"|\[[^\]]*\]|\{\}|-?[\d.]+(?:-\d+)?|true|false)')


def schema_from_description(desc):
    """'Weather. Args: {"city": "Lahore", "when": "now|tomorrow"}' -> (short description, JSON schema)."""
    m = re.search(r"Args:\s*(\{.*)", desc, re.S)
    short = desc[:m.start()].strip() if m else desc.strip()
    props = {}
    if m:
        tail = m.group(1)
        extra = re.sub(r"^\{.*?\}\s*", "", tail, count=1, flags=re.S).strip(" .;")
        if extra:
            short += " " + extra
        for key, raw in _ARG_RX.findall(tail.split("} OR")[0] if "} OR" in tail else tail):
            if key in props:
                continue
            if raw.startswith('"'):
                val = raw[1:-1]
                opts = [o for o in val.split("|") if o]
                if len(opts) > 1 and all(re.fullmatch(r"[\w\-]+", o) for o in opts):
                    props[key] = {"type": "string", "enum": opts}
                else:
                    props[key] = {"type": "string", "description": f"e.g. {val}"}
            elif raw.startswith("["):
                props[key] = {"type": "array", "items": {"type": "string"}}
            elif raw in ("true", "false"):
                props[key] = {"type": "boolean"}
            elif raw == "{}":
                props[key] = {"type": "object"}
            else:
                props[key] = {"type": "number"}
        if "} OR" in tail:                            # set_reminder: two alternative shapes
            for key, raw in _ARG_RX.findall(tail):
                props.setdefault(key, {"type": "string"} if raw.startswith('"') else {"type": "number"})
    return short, {"type": "object", "properties": props}


def build(registry):
    """jarvise ToolRegistry -> {name: ToolSpec}."""
    by_group = {}
    for g, names in GROUPS.items():
        for n in names:
            by_group.setdefault(n, []).append(g)
    specs = {}
    for name, info in registry.tools.items():
        if name in HIDDEN:
            continue
        short, schema = schema_from_description(info.get("desc", ""))
        if name == "set_reminder":
            schema["properties"]["repeat"] = {"type": "string", "description": "daily | weekdays | weekends | "
                                                                                "friday | 2 hours (optional)"}
        specs[name] = ToolSpec(name, info["func"], short[:300] or name, schema, tuple(by_group.get(name, ["misc"])))
    return specs


def describe_call(name, args):
    if not args:
        return name
    parts = ", ".join(f"{k}={json.dumps(v, ensure_ascii=False)}" for k, v in args.items())
    return f"{name}({parts[:200]})"
