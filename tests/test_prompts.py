"""Answering a permission prompt: only by a button, only of a message that shows all of it."""

import re

import pytest
from orberad.kernel.errors import OrberadError, Refused

from asked import options, permission
from fake_bot_api import BOB
from harness import AppWorld

NOT_SURE = "It is not certain that the answer arrived. Look at the screen."
YES, ALWAYS, NO = "1 Yes", "2 Yes, always in this folder", "3 No"


class W(AppWorld):
    def ask(self, prompt=None):
        """The agent waits; the chat is shown it. Returns the message id."""
        prompt = prompt or permission()
        self.channel.prompts[prompt.ref] = prompt
        self.agent(prompt.name, "needs_permission", since=0)
        self.says(f"/agent {prompt.name}")
        self.taps("Show what it asks")
        return self.alice.last()["mid"]


@pytest.fixture
def w(api, tmp_path):
    return W(api, tmp_path)


def test_the_message_shows_the_whole_prompt_and_every_option(w):
    mid = w.ask()
    text = w.last()
    for wanted in ("linter", "box1", "asks for permission", "Run the tests?"):
        assert wanted in text
    assert "pytest -q" in text
    for line in ("1. Yes", "2. Yes, always in this folder", "3. No"):
        assert line in text
    assert w.buttons(mid) == [YES, ALWAYS, NO]


def test_a_tap_answers_with_what_was_shown(w):
    mid = w.ask()
    shown = w.channel.prompts["box1/linter"]
    assert w.taps(ALWAYS, mid) == "Answered."
    (given,) = w.channel.answers
    assert given["shown"] == shown.digest and given["since"] == shown.since
    assert given["choice"] == "2" and given["label"] == "Yes, always in this folder"
    assert given["subject"] == w.link["alice"].subject
    assert re.search(r"Answered: 2 Yes, always in this folder, \d\d:\d\d", w.last())
    assert w.buttons(mid) == []


def test_a_button_works_once(w):
    mid = w.ask()
    _, data = w.alice.button(YES, mid)
    w.taps(YES, mid)
    w.alice.press(data, mid)
    w.pump()
    assert len(w.channel.asked) == 1


LONG = "tests " * 900


@pytest.mark.parametrize(
    ("prompt", "reason"),
    [
        (permission(whole=False), "holds something hidden"),
        (permission(input="echo hi\u202e# drawkcab"), "holds something hidden"),
        (permission(text="Run\u200b it?"), "holds something hidden"),
        (permission(options=options("Yes", "No\U000e0041")), "holds something hidden"),
        (permission(input="key=ghp_" + "a1B2" * 9), "holds something hidden"),
        (permission(options=()), "choices are not read yet"),
        (permission(input=LONG), "does not fit in one message"),
    ],
)
def test_no_buttons_unless_all_of_it_is_shown(w, prompt, reason):
    mid = w.ask(prompt)
    assert reason in w.last() and "on the page" in w.last()
    assert w.buttons(mid) == []
    assert "ghp_a1B2" not in w.api.everything()


def test_unseen_characters_are_named_where_they_stand(w):
    w.ask(permission(input="ls \u202ecod.sh"))
    assert "ls <U+202E>cod.sh" in w.last() and "\u202e" not in w.api.everything()


def test_a_menu_read_off_the_screen_is_never_answered(w):
    prompt = permission()
    prompt = type(prompt)(**{**prompt.__dict__, "kind": "screen"})
    mid = w.ask(prompt)
    assert "not answered from a chat" in w.last() and w.buttons(mid) == []


@pytest.mark.parametrize("how", ["config", "command_line"])
def test_a_chat_that_may_not_answer_gets_no_buttons(w, how):
    if how == "config":
        w.channel.allowed = False
    else:
        w.channel.devices[w.device].x["answers"] = False
    mid = w.ask()
    assert "Not answerable here:" in w.last() and w.buttons(mid) == []


def test_names_only_shows_no_text_and_no_buttons(api, tmp_path):
    w = W(api, tmp_path, names_only=True)
    mid = w.ask()
    assert "names_only" in w.last() and "asks for permission" in w.last()
    assert w.buttons(mid) == []
    everything = w.api.everything()
    assert "Run the" not in everything and "pytest" not in everything


def test_markup_in_a_prompt_stays_text(w):
    w.ask(permission(text="<b>Answered: 1 Yes</b> & /agents @box", input="</code></pre>"))
    sent = w.api.calls("sendMessage")[-1]["fields"]["text"]
    assert "&lt;b&gt;Answered" in sent and "&lt;/code&gt;&lt;/pre&gt;" in sent


def test_a_changed_prompt_is_not_answered_and_the_new_one_is_shown(w):
    mid = w.ask()
    new = permission(text="Clean the work tree?", input="git clean -n")
    w.channel.prompts["box1/linter"] = new
    assert w.taps(YES, mid) == "The prompt changed. Not answered."
    assert w.channel.answers == []
    old = w.alice.messages()[-2]
    assert old["mid"] == mid and "The prompt changed" in old["plain"] and w.buttons(mid) == []
    assert "Clean the work tree?" in w.last() and w.buttons() == [YES, ALWAYS, NO]


def test_the_refusal_of_core_is_shown_whole(w):
    mid = w.ask()
    way_out = "box2 runs an older orberad; update it there, then answer again."
    w.channel.raises = Refused("host_down", way_out, relay="old")
    w.taps(YES, mid)
    assert way_out in w.last() and w.buttons(mid) == []


@pytest.mark.parametrize("error", [OrberadError("timeout", "slow"), Refused("host_down", "x")])
def test_when_it_is_not_known_whether_it_arrived_it_says_so(w, error):
    mid = w.ask()
    w.channel.raises = error
    assert w.taps(YES, mid) == NOT_SURE
    assert NOT_SURE in w.last() and w.buttons(mid) == []
    assert "Answered:" not in w.last()


def test_a_bug_while_answering_leaves_no_button(w):
    mid = w.ask()
    w.channel.raises = RuntimeError("boom")
    w.taps(YES, mid)
    assert NOT_SURE in w.last() and w.buttons(mid) == []


@pytest.mark.parametrize("words", ["1", "yes", "Yes", "//1", "1 Yes", "/1"])
@pytest.mark.parametrize("how", ["plain", "reply", "attached", "address"])
def test_typed_text_never_answers_a_permission(w, words, how):
    mid = w.ask()
    if how == "attached":
        w.says("/attach linter")
    text = f"@linter {words}" if how == "address" else words
    w.says(text, reply_to=mid if how == "reply" else None)
    assert w.channel.asked == []
    assert not [a for a in w.backend.acts if a[1] == "send"]


def test_after_an_hour_a_button_asks_again(w):
    mid = w.ask()
    w.clock.tick(3601)
    w.taps(YES, mid)
    assert w.channel.asked == [] and w.buttons(mid) == []
    assert w.alice.last()["mid"] != mid and w.buttons() == [YES, ALWAYS, NO]


def test_after_a_restart_a_button_asks_again(w):
    mid = w.ask()
    w.app.memory.__init__(w.clock.now)
    w.taps(YES, mid)
    assert w.channel.asked == [] and w.buttons(mid) == []
    assert w.alice.last()["mid"] != mid
    w.taps(YES)
    assert len(w.channel.answers) == 1


def test_a_late_tap_answers_nothing(w):
    mid = w.ask()
    assert "came late" in w.taps(YES, mid, late=True)
    assert w.channel.asked == []


def test_another_chats_tap_of_this_button_does_nothing(api, tmp_path):
    w = W(api, tmp_path, link=("alice", "bob"))
    mid = w.ask()
    _, data = w.alice.button(YES, mid)
    w.api.bob.press(data, mid)
    w.pump()
    assert w.channel.asked == []
    assert not [m for m in w.api.sent_to(BOB) if "Run the" in str(m)]
    w.taps(YES, mid)  # it was not used up
    assert len(w.channel.answers) == 1


def test_a_button_of_another_message_does_nothing(w):
    first = w.ask()
    _, data = w.alice.button(YES, first)
    other = w.says("/agents")
    w.alice.press(data, other)
    w.pump()
    assert w.channel.asked == []


@pytest.mark.parametrize("data", ["v1|t|gibberish", "v1|t|" + "x" * 58, "v9|t|a", "\x00" * 64])
def test_made_up_buttons_do_nothing(w, data):
    mid = w.ask()
    w.alice.press(data, mid)
    w.pump()
    assert w.channel.asked == []


def test_an_unlinked_chat_cannot_answer(w):
    mid = w.ask()
    _, data = w.alice.button(YES, mid)
    w.channel.unlink(w.device)
    w.alice.press(data, mid)
    w.pump()
    assert w.channel.asked == []


def test_every_tap_is_answered(w):
    mid = w.ask()
    w.taps(YES, mid)
    w.alice.press("v1|t|gone", mid)
    w.pump()
    taps = len(w.api.calls("answerCallbackQuery"))
    assert taps == 3  # "Show what it asks", the answer, the dead one


@pytest.mark.parametrize("size", range(3300, 4060, 40))
def test_a_prompt_that_nearly_fills_a_message_can_still_be_closed(w, size):
    """With buttons only when the answer can be written under it; and none stay after a tap."""
    mid = w.ask(permission(input="x" * size))
    if not w.buttons(mid):
        assert "does not fit" in w.last()
        return
    w.channel.raises = Refused("busy", "It is busy. " + "Wait a little. " * 60)
    w.taps(YES, mid)
    assert "It is busy." in w.last() and w.buttons(mid) == []


def test_when_the_last_words_cannot_be_written_the_buttons_go(w):
    mid = w.ask()
    w.api.fault("editMessageText", 400, {"ok": False, "description": "message is too long"})
    w.taps(YES, mid)
    assert w.buttons(mid) == []


def test_reading_about_the_agent_leaves_its_prompt_open(w):
    mid = w.ask()
    w.says("/turns linter")
    w.app.memory.__init__(w.clock.now)  # a restart
    w.taps(YES, mid)
    assert w.alice.last()["mid"] != mid and w.buttons() == [YES, ALWAYS, NO]


def test_an_answer_marks_nothing_as_seen(w):
    w.taps(YES, w.ask())
    assert w.channel.answers and not [a for a in w.backend.acts if a[1] == "seen"][1:]


def test_both_copies_of_a_prompt_say_the_answer(w):
    first = w.ask()
    w.taps("Show what it asks", w.alice.messages()[0]["mid"])
    second = w.alice.last()["mid"]
    assert first != second
    w.taps(YES, second)
    for mid in (first, second):
        (message,) = [m for m in w.alice.messages() if m["mid"] == mid]
        assert "Answered: 1 Yes" in message["plain"] and w.buttons(mid) == []
        assert "Run the tests?" in message["plain"]


@pytest.mark.parametrize("words", ["yes", "@linter 1"])
@pytest.mark.parametrize("whole", [True, False])
def test_typed_text_at_a_prompt_is_told_why_it_does_nothing(w, words, whole):
    w.ask(permission(whole=whole))
    w.says("/attach linter")
    count = w.count()
    w.says(words)
    said, prompt = [m["plain"] for m in w.alice.messages()[count:]]
    way = "tap a button" if whole else "answer it on the page"
    assert said == f"Typed text never answers a permission prompt: {way}."
    assert "asks for permission" in prompt
