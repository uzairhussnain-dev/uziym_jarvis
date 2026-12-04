import identity


def test_defaults():
    assert identity.name() == "Fatima"
    assert identity.wake_names() == ["fatima"]
    assert identity.greeting() == "Hello, I am Fatima, your Jarvis."


def test_rename_updates_everything():
    seen = []
    identity.on_change(seen.append)
    changed = identity.update(assistant_name="Luna", wake_names="luna, mika")
    assert set(changed) == {"assistant_name", "wake_names"} and seen[-1] == changed
    assert identity.name() == "Luna"
    assert identity.wake_names() == ["luna", "mika"]
    assert "You are Luna" in identity.persona_prompt()
    assert identity.greeting() == "Hello, I am Luna, your Jarvis."
    rx = identity.name_prefix_rx()
    assert rx.sub("", "Hey Mika, what time is it") == "what time is it"
    assert rx.sub("", "my friend luna is here") == "my friend luna is here"


def test_style_and_language():
    identity.update(response_style="detailed", reply_language="ur")
    p = identity.style_prompt()
    assert "Urdu" in p and "detailed" in p


def test_speed_is_clamped():
    identity.update(speech_speed="9")
    assert identity.speech_speed() == 1.5
