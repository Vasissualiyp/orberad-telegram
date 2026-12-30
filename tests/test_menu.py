"""The panel of buttons, typed commands, and flows that ask and confirm."""

import pytest
from orberad.kernel.errors import Refused

from harness import AppWorld
from orberad_telegram import menu

STALE = "Expired or already handled, start again."


@pytest.fixture
def w(api, tmp_path):
    return AppWorld(api, tmp_path)


def test_menu_has_buttons_that_fit(w):
    w.says("/menu")
    assert "Menu" in w.last()
    assert {"Inbox", "Agents", "New agent", "Help", "?"} <= set(w.buttons())
    assert "⬅ Back" not in w.buttons()
    for row in w.alice.last()["markup"]:
        assert all(len(b["callback_data"].encode()) <= 64 for b in row)


def test_the_command_list_is_published_from_the_registry(w):
    menu.publish_commands(w.app.bot)
    assert {"menu", "help", "new", "inbox"} <= {c["command"] for c in w.api.commands}


def test_navigation_edits_the_same_message(w):
    w.says("/menu")
    mid = w.alice.last()["mid"]
    w.taps("This chat", mid)
    assert w.count() == 1
    w.taps("⬅ Back", mid)
    assert w.count() == 1 and "Menu" in w.last()


def test_an_unknown_page_or_action_is_a_toast(w):
    w.says("/menu")
    mid = w.alice.last()["mid"]
    for data in ("v1|n|nowhere", "v1|a|nowhere"):
        query = w.alice.press(data, mid)
        w.pump()
        assert w.api.toasts[query] == "This button has expired."


def test_a_command_for_another_bot_is_left_alone(w):
    w.says("/menu@some_other_bot")
    assert w.count() == 0
    w.says("/menu@Orberad_Demo_Bot")
    assert w.count() == 1


def test_an_unknown_command_suggests_a_close_one(w):
    w.says("/stauts")
    assert "Did you mean /status?" in w.last()
    assert not w.backend.acts


def to_confirmation(w, prompt="check the yaml"):
    w.says("/new")
    assert "Where?" in w.last()
    w.taps("demo-project on box1")
    w.taps("Claude")
    w.says(prompt)
    assert "Confirm" in w.last() and prompt in w.last()


def test_a_flow_asks_confirms_and_runs_once(w):
    to_confirmation(w)
    assert w.backend.started == []
    mid, data = w.alice.button("✅ Do it")
    w.taps("✅ Do it")
    assert [s.prompt for s in w.backend.started] == ["check the yaml"]
    query = w.alice.press(data, mid)
    w.pump()
    assert len(w.backend.started) == 1 and w.api.toasts[query]


def test_edit_restarts_and_cancel_ends(w):
    to_confirmation(w)
    w.taps("✏ Edit")
    assert "Where?" in w.last()
    w.taps("✖ Cancel")
    w.says("later words")
    assert "Nothing was sent" in w.last() and w.backend.started == []


def test_slash_cancel_ends_and_nothing_takes_the_next_message(w):
    w.says("/new")
    w.says("/cancel")
    assert w.last() == "✖ Cancelled."
    w.says("demo-project on box1")
    assert "Nothing was sent" in w.last()


def test_a_typed_choice_must_be_one_of_the_buttons(w):
    w.says("/new")
    w.says("the moon")
    assert "Choose one of the buttons" in w.last()
    w.says("DEMO-PROJECT on box1")
    assert "Which kind?" in w.last()


def test_an_open_question_lasts_ten_minutes(w):
    w.says("/new")
    w.clock.tick(601)
    w.says("demo-project on box1")
    assert "Nothing was sent" in w.last()


def test_a_confirmation_lasts_ten_minutes(w):
    to_confirmation(w)
    w.clock.tick(601)
    assert w.taps("✅ Do it") == "These buttons no longer work."
    assert w.backend.started == []


def test_the_button_of_an_abandoned_flow_does_nothing(w):
    w.says("/new")
    old = w.alice.button("✖ Cancel")
    w.says("/new")
    query = w.alice.press(old[1], old[0])
    w.pump()
    assert w.api.toasts[query] == STALE
    w.says("demo-project on box1")
    assert "Which kind?" in w.last()


def test_another_command_runs_while_a_question_is_open(w):
    w.says("/new")
    w.says("/agents")
    assert "No agents running" in w.last()


def test_a_refusal_of_core_is_shown_as_it_is(w):
    w.backend.raises["start"] = Refused("busy", "Too many agents run here; end one first.")
    to_confirmation(w)
    w.taps("✅ Do it")
    assert "Too many agents run here; end one first." in w.last()


def test_names_only_starts_no_agent_from_the_chat(api, tmp_path):
    w = AppWorld(api, tmp_path, names_only=True)
    w.says("/new")
    assert "names_only" in w.last()
    assert "demo-project" not in w.api.everything()
