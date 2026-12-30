"""/notify, /mute and /unpair."""

import pytest

from harness import AppWorld


@pytest.fixture
def w(api, tmp_path):
    return AppWorld(api, tmp_path)


def prefs(w):
    return w.app.links.prefs(w.device)


def test_kinds_are_switched_by_buttons(w):
    w.says("/notify")
    assert "permission prompts" in w.last() and "at a limit" not in w.last()
    mid = w.alice.last()["mid"]
    w.taps("✅ Finished", mid)
    assert prefs(w)["kinds"]["done"] is False and "▫ Finished" in w.buttons(mid)
    w.taps("▫ At a limit", mid)
    assert prefs(w)["kinds"]["limited"] is True


def test_quiet_hours(w):
    w.says("/notify quiet 23:00-06:30")
    assert prefs(w)["quiet"] == ["23:00", "06:30"] and "23:00 to 06:30" in w.last()
    w.says("/notify quiet 25:00-99:99")
    assert "Usage" in w.last() and prefs(w)["quiet"] == ["23:00", "06:30"]
    w.says("/notify quiet off")
    assert prefs(w)["quiet"] is None


def test_mute_and_unmute(w):
    w.says("/mute 30m")
    assert "Muted until" in w.last() and prefs(w)["muted_until"]
    w.says("/mute off")
    assert prefs(w)["muted_until"] is None
    w.says("/mute forever")
    assert "Usage: /mute" in w.last()
    mid = w.says("/mute")
    w.taps("Mute 2 h")
    assert prefs(w)["muted_until"] and mid


def test_unpair_asks_and_then_unlinks(w):
    w.says("/unpair")
    assert "Unlink this chat?" in w.last() and w.app.links.all()
    w.taps("✅ Do it")
    assert not w.app.links.all()
    assert "This chat is unlinked." in [m["plain"] for m in w.alice.messages()]
    count = w.count()
    w.says("/agents")
    assert w.count() == count


def test_mute_shows_the_buttons_and_unmute_only_while_muted(w):
    w.says("/mute 30m")
    assert "Unmute" in w.buttons() and "Mute 2 h" in w.buttons()
    w.clock.tick(1801)
    w.says("/notify")
    assert "Unmute" not in w.buttons() and "Mute 2 h" in w.buttons()
    w.says("/mute 30m")
    mid = w.alice.last()["mid"]
    w.taps("Unmute", mid)
    assert "Unmute" not in w.buttons(mid)
