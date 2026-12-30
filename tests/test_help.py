"""Help is made from the registry: nothing the bot does is without it."""

import re

import pytest

from harness import AppWorld
from orberad_telegram import help, registry, say

REG = registry.load()
ENTRIES = [*REG.actions, *REG.pages, *REG.topics, "", "all", "states"]


def all_pages(arg):
    out, page, seen = [], 0, set()
    while True:
        reply = help.help_view(arg, page)
        if reply.html in seen:
            return out
        seen.add(reply.html)
        out.append(reply)
        page += 1


def balanced(text):
    stack = []
    for close, tag in re.findall(r"<(/?)(b|i|code|pre)>", text):
        if close:
            assert stack and stack.pop() == tag, text
        else:
            stack.append(tag)
    assert not stack, text


@pytest.mark.parametrize("arg", ENTRIES)
def test_every_page_of_help_fits_and_so_do_its_buttons(arg):
    for reply in all_pages(arg):
        assert say.units(reply.html) <= 4096
        balanced(reply.html)
        for row in reply.rows:
            assert len(row) <= 4
            assert all(len(data.encode()) <= 64 for _, data in row)


@pytest.mark.parametrize("action", [a for a in REG.actions.values() if a.command])
def test_every_command_says_how_it_is_used(action):
    text = help.help_view(action.command).html
    assert say.esc(action.summary) in text and f"/{action.command}" in text
    for example in action.examples:
        assert say.esc(example) in text
    for alias in action.aliases:
        assert f"/{alias}" in text


def test_the_index_names_topics_commands_and_what_stays_on_the_page():
    reply = help.help_view("")
    assert "/status" in reply.html and "on the page" in reply.html
    labels = [label for row in reply.rows for label, _ in row]
    assert {"Your agents", "Writing to an agent", "All commands"} <= set(labels)
    page = help.help_view("page").html
    for word in ("Stopping", "removing", "trusting", "models", "core settings", "page"):
        assert word in page


def test_states_are_explained():
    text = help.help_view("states").html
    assert "only its buttons answer it" in text and "at its limit" in text


def test_a_mistyped_topic_gets_a_suggestion_and_html_stays_text():
    assert "/status" in help.help_view("stauts").html
    text = help.help_view("<b>zzz").html
    assert "&lt;b&gt;zzz" in text


def test_long_listings_have_previous_and_next(monkeypatch):
    monkeypatch.setattr(help, "LIMIT", 300)
    first, second = help.help_view("all", 0), help.help_view("all", 1)
    labels = [label for row in first.rows for label, _ in row]
    assert "▶" in labels and "◀" not in labels and say.units(first.html) <= 300
    buttons = dict(b for row in second.rows for b in row)
    assert buttons["◀"] == "v1|h|all::0"


def test_help_in_a_chat_edits_in_place(api, tmp_path):
    w = AppWorld(api, tmp_path)
    w.says("/help")
    mid = w.alice.last()["mid"]
    w.taps("Your agents", mid)
    assert w.count() == 1 and "Your agents" in w.last()
    w.taps("⬅ Help", mid)
    assert w.count() == 1
    query = w.alice.press("v1|h|qq:none:0", mid)
    w.pump()
    assert w.api.toasts[query] == "This button has expired."


def test_the_question_mark_of_every_page_shows_its_help():
    for page in REG.pages.values():
        reply = help.page_help_view(page.id)
        assert say.esc(page.title) in reply.html
        assert ("⬅ Back", f"v1|n|{page.id}") in reply.rows[-1]
