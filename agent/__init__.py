"""
agent — Uziym's reasoning layer (Groq native tool calling).

    intent.py    which tool groups a request needs (local, no AI call); is it multi-step?
    planner.py   short plan for multi-step requests (shown as progress)
    executor.py  tool loop with permission checks, timeouts, retries, error reports
    tools.py     registered tools -> Groq tool definitions, groups, permission levels

Agent.run(text) is used instead of jarvise's text ReAct loop (AGENT_ENGINE=native, default);
AGENT_ENGINE=jarvise switches back. Any crash here falls back to jarvise automatically.
"""
import threading
from collections import deque

from agent import executor, intent, planner, tools

LISTENERS = []      # fn(kind, text): "plan", "tool", "tool_done", "error" - the window shows progress


def emit(kind, text):
    for fn in list(LISTENERS):
        try:
            fn(kind, text)
        except Exception:
            pass


class Agent:
    def __init__(self, registry, system_prompt_fn, log=None):
        self.specs = tools.build(registry)
        self.system_prompt_fn = system_prompt_fn      # -> persona + style + date + memory facts
        self.log = log
        self.history = deque(maxlen=8)                # last 4 exchanges (follow-ups like "and in Karachi?")
        self.last_groups = []
        self.lock = threading.Lock()

    def offered(self, groups):
        return {n: s for n, s in self.specs.items() if set(s.groups) & set(groups)}

    def run(self, text, extra_context=""):
        with self.lock:
            groups = intent.select_groups(text, self.last_groups)
            specs = self.offered(groups)
            system = self.system_prompt_fn()
            if extra_context:
                system += "\n\n## Relevant context\n" + extra_context[:1500]
            if intent.is_multi_step(text):
                steps = planner.make_plan(text, list(specs), self.log)
                if steps:
                    emit("plan", "\n".join(f"{i}. {s}" for i, s in enumerate(steps, 1)))
                    system += "\n\n## Plan for this request (follow it, adapt if a step fails)\n" + \
                              "\n".join(f"{i}. {s}" for i, s in enumerate(steps, 1))
            system += ("\n\nUse the tools when needed (several in a row if the task needs it). After tools run, "
                       "answer from their results; never claim something was done if a tool failed or was not "
                       "allowed.")
            messages = [{"role": "system", "content": system}, *self.history, {"role": "user", "content": text}]
            answer = executor.execute(messages, specs, emit, self.log).strip()
            self.history.extend([{"role": "user", "content": text}, {"role": "assistant", "content": answer}])
            self.last_groups = [g for g in groups if g != "core"]
            return answer

    def reset(self):
        self.history.clear()
        self.last_groups = []
