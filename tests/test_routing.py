"""Instant (no-AI) commands keep going to the right tool."""
import pytest

import daily_info, lists_memory, pc_control, reminders


@pytest.mark.parametrize("text,tool", [
    ("what's the weather", "weather"), ("when is maghrib", "prayer_times"), ("dollar rate", "currency"),
    ("urdu news", "news"), ("cricket score", "cricket"), ("good morning", "briefing"),
])
def test_daily_info(text, tool):
    assert daily_info.match_direct(text)[0] == tool


@pytest.mark.parametrize("text,tool", [
    ("new tab", "browser_keys"), ("show desktop", "browser_keys"), ("open downloads", "open_folder"),
    ("how much battery", "battery"), ("take a screenshot", "screenshot"), ("open firefox", "open_app"),
    ("whatsapp Ali: running late", "whatsapp"), ("read this", "selected_text"), ("volume up", "volume"),
])
def test_pc_control(text, tool):
    assert pc_control.match_direct(text)[0] == tool


def test_connect_wifi_is_not_bluetooth():
    assert pc_control.match_direct("connect to wifi") is None


def test_lists_and_memory():
    assert lists_memory.match_direct("add eggs and milk to my shopping list")[0] == "list_add"
    assert lists_memory.match_direct("remember that my car is white")[0] == "remember"
    assert lists_memory.match_direct("remember to call mom at 5") is None


def test_repeating_reminder():
    tool, args = reminders.match_direct("remind me every day at 10 pm to take medicine")
    assert tool == "set_reminder" and args["message"] == "take medicine" and args["at"] == "10 pm"
    out = reminders.set_reminder(args)
    assert "every day at 10:00 PM" in out
