"""Starting an agent from the chat, and continuing limited ones."""

from dataclasses import replace

import pytest
from agentctl_core.kernel.errors import Refused
from agentctl_core.model.agent import Limit

from actl_telegram import newagent
from actl_telegram.inbound import Ctx
from actl_telegram.update import Update
from harness import AppWorld


@pytest.fixture
def w(api, tmp_path):
    return AppWorld(api, tmp_path)


def limited(w, name, ends_in):
    return w.agent(name, "limited", limit=Limit(reset_at=w.clock.now() + ends_in))


def continued(w):
    return [a[0] for a in w.backend.acts if a[1] == "continue"]


def test_a_new_agent_in_a_folder_core_offers(w):
    w.says("/new")
    assert w.buttons()[:2] == ["demo-tools on box2", "demo-project on box1"]
    w.taps("demo-tools on box2")
    assert w.buttons()[0] == "Claude"
    w.taps("Codex")
    w.says("count the lines")
    assert "codex in /srv/demo-tools on box2" in w.last()
    w.taps("✅ Do it")
    (spec,) = w.backend.started
    assert (spec.kind, spec.cwd, spec.host) == ("codex", "/srv/demo-tools", "box2")
    assert spec.prompt == "count the lines" and spec.actor.human is False
    assert "Started runner" in w.last()


def test_a_folder_of_this_computer_is_started_here(w):
    w.says("/new")
    w.taps("demo-project on box1")
    w.taps("Claude")
    w.says("go")
    w.taps("✅ Do it")
    assert w.backend.started[0].host is None


def test_a_typed_path_is_no_place(w):
    w.says("/new")
    w.says("/etc")
    w.says("../..")
    assert "Choose one of the buttons" in w.last() and w.backend.started == []


def test_continue_only_those_whose_limit_ended(w):
    limited(w, "linter", -60)
    limited(w, "parser", 3600)
    w.says("/continue")
    assert "linter" in w.last() and "parser" not in w.last() and continued(w) == []
    w.taps("✅ Do it")
    assert continued(w) == ["box1/linter"] and "Continue sent to linter" in w.last()


def test_nothing_to_continue(w):
    w.says("/continue")
    assert w.last() == newagent.NOTHING and w.buttons() == []


def test_a_refusal_is_said_per_agent(w):
    limited(w, "linter", -60)
    w.backend.raises["continue"] = Refused("busy", "Wait a minute.")
    w.says("/continue")
    w.taps("✅ Do it")
    assert "linter: Wait a minute." in w.last()


def test_one_agent_from_its_button_asks_first_and_runs_once(w):
    card = limited(w, "linter", 3600)
    w.backend.put(replace(card, limit=Limit(reset_at=w.clock.now() - 1)))
    w.says("/agent linter")
    w.taps("Continue")
    assert 'Send "continue" to linter?' in w.last() and continued(w) == []
    mid, data = w.alice.button("✅ Do it")
    w.taps("✅ Do it")
    w.alice.press(data, mid)
    w.pump()
    assert continued(w) == ["box1/linter"]


def test_two_taps_that_both_pass_continue_once(w):
    limited(w, "linter", -60)
    token = w.app.memory.new_token("resume_do", w.device, 600, ref="box1/linter")
    update = Update(kind="callback", user_id=w.link["alice"].user, message_id=1)
    ctx = Ctx(update, w.link["alice"], w.app.chat)
    for _ in range(2):
        newagent._on_do(w.app, ctx, {"ref": "box1/linter"}, token)
    assert continued(w) == ["box1/linter"]


def test_continue_acts_on_what_was_shown_and_no_more(w):
    limited(w, "linter", -60)
    limited(w, "parser", 60)
    w.says("/continue")
    assert "parser" not in w.last()
    w.clock.tick(120)
    w.taps("✅ Do it")
    assert continued(w) == ["box1/linter"]
