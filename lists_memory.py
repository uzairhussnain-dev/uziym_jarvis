"""
lists_memory.py — to-do / shopping lists and long-term memory about the user.

Lists  : ~/jarvis/data/lists.json        {"to-do": [...], "shopping": [...], "<any name>": [...]}
Memory : ~/jarvis/data/memory_facts.json [{"fact": "...", "added": "2026-11-30T20:00"}]

Remembered facts are added to every question sent to the model ("Things the user
asked you to remember"), so she uses them on her own, even after a restart.
"""
import difflib
import json
import re
import shutil
import threading
from datetime import datetime
from pathlib import Path

DATA = Path(__file__).resolve().parent / "data"
LISTS_FILE = DATA / "lists.json"
MEM_FILE = DATA / "memory_facts.json"
LISTENERS = []           # fn() - the window refreshes its Lists panel
_lock = threading.Lock()
MAX_FACTS_IN_PROMPT = 40


def _args(a):
    if isinstance(a, str):
        try:
            return json.loads(a or "{}")
        except Exception:
            return {"item": a, "fact": a, "query": a}
    return a or {}


def _read(f, default):
    try:
        return json.loads(f.read_text())
    except Exception:
        return default


def _write(f, data):
    DATA.mkdir(exist_ok=True)
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False))
    tmp.replace(f)


def _changed():
    for fn in list(LISTENERS):
        try:
            fn()
        except Exception:
            pass


# ================================================================ lists
CANON = {"todo": "to-do", "to do": "to-do", "to-do": "to-do", "todos": "to-do", "to-dos": "to-do",
         "task": "to-do", "tasks": "to-do", "things to do": "to-do",
         "shopping": "shopping", "shop": "shopping", "grocery": "shopping", "groceries": "shopping",
         "shopping list": "shopping", "grocery list": "shopping"}


def canon(name):
    n = re.sub(r"\s+", " ", str(name or "").lower()).strip(" .")
    n = re.sub(r"^(?:my|the)\s+", "", n)
    n = re.sub(r"\s*list$", "", n).strip()
    return CANON.get(n, n or "to-do")


def get_lists():
    with _lock:
        return _read(LISTS_FILE, {})


def _split_items(text, name):
    text = str(text or "").strip().strip(".")
    if not text:
        return []
    parts = [p.strip() for p in re.split(r",|;|\n", text) if p.strip()]
    if name == "shopping":                      # "eggs, milk and bread" -> 3 items
        out = []
        for p in parts:
            out += [x.strip() for x in re.split(r"\s+(?:and|&|aur)\s+", p) if x.strip()]
        parts = out
    return [re.sub(r"^(?:some|a|an)\s+", "", p) if name == "shopping" else p for p in parts]


def list_add(a):
    a = _args(a)
    name = canon(a.get("list") or a.get("name") or "to-do")
    items = a.get("items") or a.get("item") or a.get("text") or ""
    items = [str(x).strip() for x in items] if isinstance(items, list) else _split_items(items, name)
    items = [i for i in items if i]
    if not items:
        return f"What should I add to your {name} list?"
    with _lock:
        data = _read(LISTS_FILE, {})
        cur = data.setdefault(name, [])
        added = [i for i in items if i.lower() not in (x.lower() for x in cur)]
        cur.extend(added)
        _write(LISTS_FILE, data)
    _changed()
    if not added:
        return f"That's already on your {name} list."
    return f"Added {_join(added)} to your {name} list. It has {len(cur)} item{'s' if len(cur) != 1 else ''} now."


def _join(items):
    items = list(items)
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def list_show(a=None):
    a = _args(a)
    data = get_lists()
    name = a.get("list") or a.get("name")
    if not name or str(name).lower() in ("all", "lists", "my lists"):
        filled = {k: v for k, v in data.items() if v}
        if not filled:
            return "Your lists are empty."
        return " ".join(f"{k.capitalize()} list: {_join(v)}." for k, v in filled.items())
    name = canon(name)
    items = data.get(name) or []
    if not items:
        return f"Your {name} list is empty."
    return f"Your {name} list has {len(items)} item{'s' if len(items) != 1 else ''}: {_join(items)}."


def _find(items, q):
    q = q.lower().strip()
    for i, x in enumerate(items):
        if x.lower() == q:
            return i
    for i, x in enumerate(items):
        if q in x.lower() or x.lower() in q:
            return i
    best = difflib.get_close_matches(q, [x.lower() for x in items], n=1, cutoff=0.6)
    return [x.lower() for x in items].index(best[0]) if best else None


def list_remove(a):
    a = _args(a)
    q = str(a.get("item") or a.get("text") or "").strip().strip(".")
    with _lock:
        data = _read(LISTS_FILE, {})
        names = [canon(a["list"])] if a.get("list") else (["to-do", "shopping"] + [k for k in data
                                                                                  if k not in ("to-do", "shopping")])
        for name in names:
            items = data.get(name) or []
            if q.isdigit() and 1 <= int(q) <= len(items):
                idx = int(q) - 1
            else:
                idx = _find(items, q) if q else None
            if idx is not None:
                gone = items.pop(idx)
                _write(LISTS_FILE, data)
                break
        else:
            return f"I couldn't find '{q}' on your lists."
    _changed()
    return f"Removed {gone} from your {name} list."


def list_clear(a):
    a = _args(a)
    name = canon(a.get("list") or a.get("name") or "to-do")
    with _lock:
        data = _read(LISTS_FILE, {})
        n = len(data.get(name) or [])
        data[name] = []
        _write(LISTS_FILE, data)
    _changed()
    return f"Cleared your {name} list ({n} item{'s' if n != 1 else ''})." if n else f"Your {name} list was already empty."


def todo_summary():
    items = get_lists().get("to-do") or []
    if not items:
        return ""
    shown = items[:3]
    more = f", and {len(items) - 3} more" if len(items) > 3 else ""
    return f"On your to-do list: {', '.join(shown)}{more}."


# ================================================================ memory
def facts():
    with _lock:
        return _read(MEM_FILE, [])


def remember(a):
    a = _args(a)
    fact = a.get("fact") or a.get("text") or a.get("value") or ""
    if a.get("key") and a.get("value"):            # jarvise style {"key": ..., "value": ...}
        fact = f"{a['key']}: {a['value']}"
    fact = re.sub(r"\s+", " ", str(fact)).strip().rstrip(".")
    if not fact:
        return "What should I remember?"
    with _lock:
        items = _read(MEM_FILE, [])
        if any(f["fact"].lower() == fact.lower() for f in items):
            return "I already remember that."
        items.append({"fact": fact, "added": datetime.now().isoformat(timespec="minutes")})
        _write(MEM_FILE, items)
    _changed()
    return f"Okay, I'll remember that {_second_person(fact)}."


def _second_person(fact):
    """'my sister's birthday is 12 March' -> 'your sister's birthday is 12 March' (for the reply)."""
    swaps = {"my": "your", "i": "you", "i'm": "you're", "me": "you", "mine": "yours", "am": "are",
             "myself": "yourself", "i've": "you've", "i'll": "you'll", "i'd": "you'd"}
    return re.sub(r"\b(my|i|i'm|me|mine|am|myself|i've|i'll|i'd)\b",
                  lambda m: swaps[m.group(1).lower()], fact, flags=re.I)


def recall(a=None):
    a = _args(a)
    q = str(a.get("query") or a.get("key") or a.get("text") or "").lower().strip()
    items = facts()
    if not items:
        return "You haven't asked me to remember anything yet."
    if not q:
        return list_memories()
    words = [w for w in re.findall(r"[\w']+", q) if len(w) > 2 and w not in ("what", "the", "about", "you",
                                                                             "remember", "know", "does", "did")]
    hits = [f["fact"] for f in items if any(w in f["fact"].lower() for w in words)]
    if not hits:
        return f"I don't remember anything about {q}."
    return "You told me: " + "; ".join(_second_person(h) for h in hits[:5]) + "."


def list_memories(a=None):
    items = facts()
    if not items:
        return "You haven't asked me to remember anything yet."
    return (f"I remember {len(items)} thing{'s' if len(items) != 1 else ''}: "
            + "; ".join(_second_person(f["fact"]) for f in items[-15:]) + ".")


def forget(a):
    a = _args(a)
    q = str(a.get("query") or a.get("key") or a.get("fact") or a.get("text") or "").strip().lower().rstrip(".")
    with _lock:
        items = _read(MEM_FILE, [])
        if q in ("everything", "all", "everything about me", "all memories", "everything you know"):
            if not items:
                return "There was nothing to forget."
            try:
                shutil.copy(MEM_FILE, MEM_FILE.with_suffix(".bak.json"))
            except Exception:
                pass
            _write(MEM_FILE, [])
            _changed()
            return f"Done, I forgot all {len(items)} things. (A backup is in data/memory_facts.bak.json.)"
        q = re.sub(r"^(?:that|about|the fact that)\s+", "", q)
        idx = None
        if q:
            texts = [f["fact"].lower() for f in items]
            for i, t in enumerate(texts):
                if q in t or t in q:
                    idx = i
                    break
            if idx is None:
                words = set(re.findall(r"[\w']+", q)) - {"my", "the", "a", "is", "of", "your"}
                scored = [(len(words & set(re.findall(r"[\w']+", t))), i) for i, t in enumerate(texts)]
                best = max(scored, default=(0, None))
                idx = best[1] if best[0] >= 1 else None
        if idx is None:
            return f"I couldn't find anything about '{q}' in my memory."
        gone = items.pop(idx)
        _write(MEM_FILE, items)
    _changed()
    return f"Okay, I forgot that {_second_person(gone['fact'])}."


def prompt_block():
    """Text added to the model's instructions (empty if nothing is remembered)."""
    items = facts()[-MAX_FACTS_IN_PROMPT:]
    if not items:
        return ""
    lines = "\n".join(f"- {f['fact']}" for f in items)
    return ("## Things the user asked you to remember (written in the user's words: 'I/my' = the user)\n"
            + lines + "\nUse these when relevant; don't recite them unless asked.")


# ================================================================ tools + direct phrases
TOOLS = {
    "list_add": (list_add, 'Add to a list. Args: {"list": "shopping|to-do|<name>", "items": ["eggs"]}'),
    "list_show": (list_show, 'Read a list. Args: {"list": "to-do|shopping|all"}'),
    "list_remove": (list_remove, 'Remove / tick off a list item. Args: {"list": "shopping", "item": "eggs"}'),
    "list_clear": (list_clear, 'Empty a list. Args: {"list": "shopping"}'),
    "remember": (remember, 'Remember a fact about the user (permanent). Args: {"fact": "..."}'),
    "recall": (recall, 'Search remembered facts. Args: {"query": "..."}'),
    "list_memories": (list_memories, "List remembered facts. Args: {}"),
    "forget": (forget, 'Forget a remembered fact. Args: {"query": "..."}'),
}

_LIST = r"(?:my |the )?([\w' -]+?)(?: list)"
_TIME_HINT = re.compile(r"\b(?:at \d|in \d+|in an? |tomorrow|tonight|every |o'?clock|\d+ ?(?:am|pm)|minutes?|hours?)\b")


def match_direct(raw):
    t = raw.strip().rstrip(".!?").strip()
    low = t.lower()
    # ---- lists
    m = re.fullmatch(r"(?:please )?(?:add|put|write) (.+?) (?:to|on|in|onto|into) (?:my |the )?"
                     r"(to-?do|todo|to do|shopping|grocery|groceries|[\w'-]+)(?: list)?", t, flags=re.I)
    if m and (" list" in low or m.group(2).lower() in CANON):
        return "list_add", {"list": m.group(2), "item": m.group(1)}
    m = re.fullmatch(r"(?:what(?:'s| is| are)|what do i have|read(?: me)?|show(?: me)?|tell me|check|open)"
                     r"(?: (?:on|in))? (?:my |the )?(to-?do|todo|to do|shopping|grocery|[\w'-]+) list", low)
    if m:
        return "list_show", {"list": m.group(1)}
    if re.fullmatch(r"(?:what(?:'s| is| are) (?:on )?|read(?: me)? |show(?: me)? )?my (?:lists|tasks|to-?dos)", low):
        return "list_show", {"list": "all" if "lists" in low else "to-do"}
    m = re.fullmatch(r"(?:remove|delete|cross off|tick off|take|scratch) (.+?) (?:from|off|off of) (?:my |the )?"
                     r"(to-?do|todo|to do|shopping|grocery|groceries|[\w'-]+)(?: list)?", t, flags=re.I)
    if m:
        return "list_remove", {"list": m.group(2), "item": m.group(1)}
    m = re.fullmatch(r"mark (.+?) (?:as )?(?:done|complete|completed|finished)", t, flags=re.I)
    if m:
        return "list_remove", {"item": m.group(1)}
    m = re.fullmatch(r"(?:clear|empty|delete|erase) (?:my |the )?(to-?do|todo|to do|shopping|grocery|[\w'-]+) list",
                     low)
    if m:
        return "list_clear", {"list": m.group(1)}
    # ---- memory
    m = re.fullmatch(r"(?:please )?remember(?: that)?[,:]? (.+)", t, flags=re.I)
    if m and not re.match(r"(?:to|me)\b", m.group(1), flags=re.I) and not _TIME_HINT.search(m.group(1).lower()):
        return "remember", {"fact": m.group(1)}
    if re.fullmatch(r"what do you (?:remember|know)(?: about me)?|what have i (?:asked|told) you to remember|"
                    r"(?:list|show|read)(?: me)? (?:your |my )?memor(?:y|ies)", low):
        return "list_memories", {}
    m = re.fullmatch(r"(?:do you remember|what(?:'s| is| was)) (my .+)", low)
    if m and facts():
        hit = recall({"query": m.group(1)})
        if not hit.startswith("I don't remember"):
            return "recall", {"query": m.group(1)}
    m = re.fullmatch(r"forget(?: that| about| the fact that)? (.+)", low)
    if m and m.group(1) not in ("it", "that", "this", "about it"):
        return "forget", {"query": m.group(1)}
    return None
