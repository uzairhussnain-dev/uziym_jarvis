"""Agent layer: tool schemas, intent groups, and the executor loop with a scripted model."""
import json

import pytest

import groq_llm
import permissions as P
from agent import executor, intent, tools


def test_schema_from_description():
    short, sch = tools.schema_from_description(
        'Volume. Args: {"action": "get|up|down|set|mute|unmute", "level": 0-100}')
    assert short == "Volume."
    assert sch["properties"]["action"]["enum"] == ["get", "up", "down", "set", "mute", "unmute"]
    assert sch["properties"]["level"]["type"] == "number"
    _, sch = tools.schema_from_description('Add to a list. Args: {"list": "shopping|to-do|<name>", "items": ["eggs"]}')
    assert sch["properties"]["items"]["type"] == "array"
    assert "enum" not in sch["properties"]["list"]           # free text allowed (<name>)


def test_strip_think():
    assert groq_llm.strip_think("<think>x</think>Hi") == "Hi"
    assert groq_llm.strip_think("draft\n</think>\nFinal answer.") == "Final answer."


@pytest.mark.parametrize("text,group", [("what's the weather in Karachi", "info"), ("remind me at 5", "reminders"),
                                        ("set volume to 30", "system"), ("whatsapp Ali", "comms"),
                                        ("کل لاہور کا موسم کیسا ہوگا", "info"), ("scroll down", "keys")])
def test_intent_groups(text, group):
    assert group in intent.select_groups(text)


def test_followup_reuses_previous_groups():
    assert "info" in intent.select_groups("and in Islamabad?", history_groups=["info"])


def test_multi_step():
    assert intent.is_multi_step("Open youtube, then set the volume to 30, and after that add milk to my list")
    assert not intent.is_multi_step("what time is it")


def test_level_for_dangerous_args():
    assert tools.level_for("cancel_reminder", {"which": "all"}) == P.CONFIRM
    assert tools.level_for("cancel_reminder", {"which": "2"}) == P.AUTO
    assert tools.level_for("forget", {"query": "everything"}) == P.CONFIRM


class Script:
    """Fake groq_llm.chat_tools: returns the scripted messages in order."""
    def __init__(self, *msgs):
        self.msgs, self.seen = list(msgs), []

    def __call__(self, messages, tools_, **kw):
        self.seen.append([m.get("role") for m in messages])
        return self.msgs.pop(0), "test-model"


def call(name, args, cid="c1"):
    return {"id": cid, "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}


def spec(name, fn):
    return tools.ToolSpec(name, fn, name, {"type": "object", "properties": {}}, ("core",))


def test_executor_runs_tool_then_answers(monkeypatch):
    got = []
    s = Script({"content": "", "tool_calls": [call("weather", {"city": "Karachi"})]}, {"content": "It is 25 degrees."})
    monkeypatch.setattr(groq_llm, "chat_tools", s)
    out = executor.execute([{"role": "user", "content": "weather?"}],
                           {"weather": spec("weather", lambda a: got.append(a) or "25 degrees")}, lambda *a: None)
    assert out == "It is 25 degrees." and got == [{"city": "Karachi"}]
    assert s.seen[1][-1] == "tool"                       # the result was fed back


def test_denied_action_is_not_run(monkeypatch):
    ran = []
    monkeypatch.setattr(P, "CONFIRMER", [lambda *a: False])
    s = Script({"content": "", "tool_calls": [call("list_clear", {"list": "shopping"})]}, {"content": "Not done."})
    monkeypatch.setattr(groq_llm, "chat_tools", s)
    out = executor.execute([], {"list_clear": spec("list_clear", lambda a: ran.append(a))}, lambda *a: None)
    assert ran == [] and out == "Not done."


def test_two_failures_stop_the_task(monkeypatch):
    def boom(a):
        raise RuntimeError("disk full")
    s = Script({"content": "", "tool_calls": [call("save", {})]}, {"content": "", "tool_calls": [call("save", {})]})
    monkeypatch.setattr(groq_llm, "chat_tools", s)
    out = executor.execute([], {"save": spec("save", boom)}, lambda *a: None)
    assert "failed twice" in out and "disk full" in out


def test_unknown_tool_reported_to_model(monkeypatch):
    s = Script({"content": "", "tool_calls": [call("rm_rf", {})]}, {"content": "I can't do that."})
    monkeypatch.setattr(groq_llm, "chat_tools", s)
    msgs = []
    assert executor.execute(msgs, {}, lambda *a: None) == "I can't do that."
    assert "unknown tool" in msgs[-1]["content"]


def test_offline_message_passthrough(monkeypatch):
    monkeypatch.setattr(groq_llm, "chat_tools", lambda *a, **k: ({"content": groq_llm.OFFLINE_MSG}, "offline"))
    assert executor.execute([], {}, lambda *a: None) == groq_llm.OFFLINE_MSG
