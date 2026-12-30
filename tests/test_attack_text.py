"""An agent's words are the attacker's: markup, direction marks, a very long answer, a key that
lies across the place where a text is cut. And two chats that answer one prompt."""

import re

import pytest
from agentctl_core.kernel.errors import Refused

from actl_telegram import notifier, prompts, pusher, say
from asked import options, permission
from fake_bot_api import ALICE, units
from harness import AppWorld

KEY = "ghp_" + "a1B2" * 9
NAME = "<b>x</b> @bob /unpair"


@pytest.fixture
def w(api, tmp_path):
    return AppWorld(api, tmp_path, link=("alice", "bob"))


def nasty(padding: int) -> str:
    return "<a href='http://example.com'>tap</a> \u202e " + "&" * padding + KEY + " tail" * 20000


@pytest.mark.parametrize("padding", [0, 150, 2940, 2990, 3040])
def test_a_hostile_answer_stays_text_in_one_message(w, padding):
    w.agent(NAME, "done", unseen=True, title=nasty(padding), attention=nasty(padding))
    w.backend.say(f"box1/{NAME}", "please", nasty(padding))
    for command in ("/agents", "/inbox", f"/agent {NAME}", f"/turns {NAME}"):
        w.says(command)
    sent = [c["fields"]["text"] for c in w.api.calls("sendMessage")]
    assert sent
    for text in sent:
        assert "<a " not in text and "<b>x" not in text
        assert "\u202e" not in text
        assert KEY[:12] not in text
    for message in w.alice.messages():
        assert units(message["plain"]) <= 4096


def test_two_chats_answer_one_prompt_and_one_of_them_wins(w):
    prompt = permission()
    w.channel.prompts[prompt.ref] = prompt
    w.agent(prompt.name, "needs_permission")
    bob = w.api.bob
    for person in (w.alice, bob):
        w.says(f"/agent {prompt.name}", person=person)
        w.taps("Show what it asks", person=person)
    w.taps("1 Yes", w.alice.last()["mid"])
    w.taps("1 Yes", bob.last()["mid"], person=bob)
    assert len(w.channel.answers) == 1
    assert "The prompt changed" in bob.last()["plain"] or any(
        "The prompt changed" in m["plain"] for m in bob.messages()
    )


def made_up_key() -> str:
    """The shape of a private key, put together here: no key and nothing a scanner would take
    for one stands in this file."""
    return "\n".join(["-" * 5 + "BEGIN PRIVATE" + " KEY" + "-" * 5, *["madeUpKeyBody"] * 6, "$ ls"])


def test_the_body_of_a_key_on_the_screen_does_not_leave(w):
    w.agent("linter")
    w.backend.screens["box1/linter"] = made_up_key()
    w.says("/attach linter")
    pusher.tick(w.app)
    w.says("/screen linter 3")
    assert "working" in w.api.everything() and "Screen of" in w.api.everything()
    assert "madeUpKeyBody" not in w.api.everything()


def test_a_key_across_the_cut_of_a_note_does_not_leave(w):
    made = w.agent("linter", "done", unseen=True)
    w.backend.say(made.ref, "go", "x" * (notifier.BODY_MAX - 20) + " " + KEY)
    text = notifier.message(w.app, made, "done").html
    assert "xxx" in text and KEY[:12] not in text


NAMED = "/unpair @bob example.com"


def outside_code(html: str) -> str:
    return re.sub(r"<(code|pre)>.*?</\1>", "", html, flags=re.S)


def test_words_of_an_agent_are_never_a_link(w):
    """A command, a mention or an address is tappable anywhere but inside <code> and <pre>."""
    w.agent(NAMED, "done", unseen=True)
    w.backend.say(f"box1/{NAMED}", "go", "y" * 5000)
    w.app.chat.reply(w.link["alice"], pusher.final_message(w.app, w.backend.cards[f"box1/{NAMED}"]))
    w.agent("linter")
    w.backend.raises["send"] = Refused("busy", f"Not while {NAMED} runs.")
    w.says("@linter hello")
    w.channel.prompts["box1/linter"] = permission(options=options(NAMED))
    for error in (None, Refused("busy", f"Not while {NAMED} runs.")):
        prompts.show(w.app, w.link["alice"], "box1/linter")
        w.channel.raises = error or w.channel.raises
        w.taps(f"1 {NAMED}")
        w.channel.prompts["box1/linter"] = permission(options=options(NAMED))
    sent = [c["fields"]["text"] for c in w.api.sent_to(ALICE) if c["fields"].get("text")]
    assert sum(NAMED in text for text in sent) >= 4
    for text in sent:
        assert "/unpair" not in outside_code(text) and "@bob" not in outside_code(text), text


@pytest.mark.parametrize("char", ["\ufe0f", "\U000e0101", "\u2800", "\xa0", "\u3000"])
def test_a_character_core_spells_out_is_not_hidden_here(char):
    assert say.hides(f"rm{char}x")
    assert char not in say.clean(f"rm{char}x") and "<U+" in say.clean(char, show=True)


def test_a_space_of_another_kind_stays_a_space():
    assert say.clean("10\xa0000") == "10 000"
