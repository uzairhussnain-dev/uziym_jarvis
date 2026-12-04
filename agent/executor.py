"""
agent/executor.py — the tool loop: ask Groq (native tool calling) -> run the tools it chose
(permission check, timeout, observation) -> feed results back -> repeat -> final answer.

Error recovery:
  * a tool that raises or times out returns "ERROR: ..." to the model, which can retry differently,
  * a transient failure (network / timeout) is retried once automatically,
  * the same tool failing twice in a row ends the task with an honest report,
  * Groq rate limits switch to the backup model (groq_llm.chat_tools).
"""
import json
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutTimeout

import groq_llm
import permissions as P
from agent.tools import describe_call, level_for

MAX_STEPS = 8
TOOL_TIMEOUT = 60
OBS_LIMIT = 1500
_pool = ThreadPoolExecutor(4, thread_name_prefix="tool")
_TRANSIENT = ("timed out", "timeout", "couldn't reach", "connection", "temporarily")


def _run_tool(spec, args):
    fut = _pool.submit(spec.fn, args)
    try:
        out = fut.result(timeout=TOOL_TIMEOUT)
    except FutTimeout:
        return f"ERROR: {spec.name} timed out after {TOOL_TIMEOUT}s"
    except Exception as e:
        return f"ERROR: {spec.name} failed: {type(e).__name__}: {e}"
    return str(out if out is not None else "done")


def execute(messages, specs, emit, log=None):
    """messages: system + history + user. specs: {name: ToolSpec} offered this turn.
    emit(kind, text) reports progress. Returns the final answer text."""
    tools = [s.definition() for s in specs.values()]
    failures = {}
    for step in range(MAX_STEPS):
        msg, used = groq_llm.chat_tools(messages, tools, log=log)
        if used in ("offline", "limit", "error"):
            return msg.get("content") or "Sorry, I couldn't get an answer."
        calls = msg.get("tool_calls") or []
        if not calls:
            return msg.get("content") or "Done."
        messages.append({"role": "assistant", "content": msg.get("content") or "", "tool_calls": calls})
        for call in calls:
            name = call.get("function", {}).get("name", "")
            try:
                args = json.loads(call.get("function", {}).get("arguments") or "{}") or {}
            except json.JSONDecodeError:
                args = {}
            spec = specs.get(name)
            if spec is None:
                result = f"ERROR: unknown tool {name}. Use only the tools provided."
            else:
                level = level_for(name, args)
                shown = describe_call(name, args)
                if not P.request(f"run {shown}", json.dumps(args, ensure_ascii=False, indent=1), level):
                    result = "The user did NOT allow this action. Do not retry it; tell the user it was not done."
                else:
                    emit("tool", shown)
                    t0 = time.time()
                    result = _run_tool(spec, args)
                    if result.startswith("ERROR") and any(w in result.lower() for w in _TRANSIENT):
                        emit("tool", f"retrying {name}")
                        result = _run_tool(spec, args)
                    emit("tool_done", f"{name} ({time.time() - t0:.1f}s)")
                    if result.startswith("ERROR"):
                        failures[name] = failures.get(name, 0) + 1
                        emit("error", result[:200])
                    else:
                        failures.pop(name, None)
            messages.append({"role": "tool", "tool_call_id": call.get("id", name), "name": name,
                             "content": result[:OBS_LIMIT]})
            if failures.get(name, 0) >= 2:
                return f"I couldn't finish: {name} failed twice. Last error: {result[6:200]}"
    # too many steps: ask for a summary without tools
    messages.append({"role": "user", "content": "Stop using tools now and tell me briefly what was done."})
    msg, _ = groq_llm.chat_tools(messages, None, log=log)
    return msg.get("content") or "I stopped after several steps."
