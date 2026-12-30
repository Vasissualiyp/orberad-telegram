"""Answering a question: its choices are buttons, its parts are answered in one message."""

import re

import pytest

from asked import part, question
from harness import AppWorld


class W(AppWorld):
    def ask(self, prompt):
        self.channel.prompts[prompt.ref] = prompt
        self.agent(prompt.name, "waiting_input", since=0)
        self.says(f"/agent {prompt.name}")
        self.taps("Show what it asks")
        return self.alice.last()["mid"]


@pytest.fixture
def w(api, tmp_path):
    return W(api, tmp_path)


THREE = (
    part("q0", "Which file format?", title="Format"),
    part("q1", "What to export?", multi=True),
    part("q2", "How many rows?", kind="number"),
)


def test_one_choice_is_one_tap(w):
    prompt = question()
    mid = w.ask(prompt)
    assert "asks you" in w.last() and "Which file format?" in w.last()
    assert w.buttons(mid) == ["1 YAML", "2 TOML", "Write an answer"]
    assert w.taps("2 TOML", mid) == "Answered."
    (given,) = w.channel.answers
    assert given["shown"] == prompt.digest
    assert given["parts"] == [{"key": "q0", "values": ["TOML"], "text": ""}]
    assert "Answered: TOML" in w.last() and w.buttons(mid) == []


def test_several_parts_follow_each_other_in_one_message(w):
    prompt = question(*THREE)
    mid = w.ask(prompt)
    count = w.count()
    w.taps("1 YAML", mid)
    assert "Part 2 of 3" in w.last()
    assert w.taps("Next", mid) == "Choose at least one."
    w.taps("☐ 1 YAML", mid)
    w.taps("☐ 2 TOML", mid)
    w.taps("☑ 1 YAML", mid)
    assert "☑ 2 TOML" in w.buttons(mid) and "☐ 1 YAML" in w.buttons(mid)
    w.taps("Next", mid)
    w.taps("Write an answer", mid)
    w.says("four")
    assert "four" in w.last() and w.channel.answers == []
    w.taps("Send", mid)
    assert "Your answers" in w.last() and w.buttons(mid) == ["Send answers", "Start over"]
    w.taps("Send answers", mid)
    (given,) = w.channel.answers
    assert given["shown"] == prompt.digest  # of what was shown first
    assert [p["values"] for p in given["parts"]] == [["YAML"], ["TOML"], []]
    assert given["parts"][2]["text"] == "four"
    assert w.count() == count  # all of it in one message of the bot


def test_start_over_forgets_the_answers(w):
    mid = w.ask(question(part("q0"), part("q1", "Which day?")))
    w.taps("1 YAML", mid)
    w.taps("2 TOML", mid)
    w.taps("Start over", mid)
    assert "Part 1 of 2" in w.last() and w.channel.asked == []


def test_a_written_answer_is_shown_before_it_is_sent(w):
    mid = w.ask(question(part(kind="text")))
    w.says("too soon")
    assert "Nothing was sent" in w.last()
    w.taps("Write an answer", mid)
    w.says("the one by the gate")
    shown = next(m for m in w.alice.messages() if m["mid"] == mid)
    assert "the one by the gate" in shown["plain"] and w.buttons(mid) == ["Send", "Cancel"]
    assert w.channel.asked == []
    w.taps("Cancel", mid)
    assert (
        "the one by the gate" not in next(m for m in w.alice.messages() if m["mid"] == mid)["plain"]
    )


def test_only_the_next_message_within_ten_minutes_is_the_answer(w):
    mid = w.ask(question(part(kind="text")))
    w.taps("Write an answer", mid)
    w.clock.tick(601)
    w.says("late words")
    assert "Nothing was sent" in w.last()
    assert w.buttons(mid) == ["Cancel"] and w.channel.asked == []


def test_a_forwarded_message_is_not_an_answer(w):
    mid = w.ask(question(part(kind="text")))
    w.taps("Write an answer", mid)
    w.says("from elsewhere", forward_date=1)
    assert "Forwarded messages are not passed on." in w.last()
    assert w.buttons(mid) == ["Cancel"]


def test_a_changed_question_is_not_answered(w):
    mid = w.ask(question(part("q0"), part("q1", "Which day?")))
    w.taps("1 YAML", mid)
    w.channel.prompts["box1/linter"] = question(part("q0", "Which tree?"))
    w.taps("2 TOML", mid)
    w.taps("Send answers", mid)
    assert w.channel.answers == []
    assert "Which tree?" in w.last()


def test_a_question_too_long_for_a_message_is_answered_on_the_page(w):
    mid = w.ask(question(part(text="why " * 1500)))
    assert "does not fit" in w.last() and w.buttons(mid) == []


def test_names_only_shows_no_choices(api, tmp_path):
    w = W(api, tmp_path, names_only=True)
    mid = w.ask(question())
    assert w.buttons(mid) == [] and re.search("asks you", w.last())
    assert "YAML" not in w.api.everything() and "Which file" not in w.api.everything()


def test_a_reply_to_another_message_is_not_the_written_answer(w):
    mid = w.ask(question(part(kind="text")))
    w.says("/agents")
    other = w.alice.last()["mid"]
    w.taps("Write an answer", mid)
    w.says("meant for another", reply_to=other)
    shown = next(m for m in w.alice.messages() if m["mid"] == mid)
    assert "meant for another" not in shown["plain"] and w.buttons(mid) == ["Cancel"]
