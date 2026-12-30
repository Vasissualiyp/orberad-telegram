"""What the attached chat is told while its agent works and when it stops."""

import pytest

from asked import permission
from harness import AppWorld
from orberad_telegram import pusher


@pytest.fixture
def w(api, tmp_path):
    world = AppWorld(api, tmp_path)
    world.agent("linter")
    world.backend.screens["box1/linter"] = (
        "line a\nline b\nline c\n────────\nline d\n? for shortcuts"
    )
    return world


def attach(w):
    w.says("/attach linter")
    return w.count()


def move(w, state, **more):
    w.clock.tick(5)
    w.backend.change("box1/linter", state=state, word=state, state_since=f"{w.clock.now()}", **more)


def working(w):
    return [m for m in w.alice.messages() if "working" in m["plain"]]


def test_nothing_without_attach(w):
    pusher.tick(w.app)
    assert w.count() == 0


def test_what_was_already_so_is_not_told(w):
    w.backend.change("box1/linter", state="done", word="done")
    count = attach(w)
    pusher.tick(w.app)
    assert w.count() == count


def test_one_working_message_edited_at_most_every_20_s_and_30_times(w):
    count = attach(w)
    pusher.tick(w.app)
    assert w.count() == count + 1
    text = working(w)[-1]["plain"]
    assert "line d" in text and "line b" in text and "line a" not in text and "───" not in text
    w.backend.screens["box1/linter"] = "new line"
    w.clock.tick(11)
    pusher.tick(w.app)
    assert not w.api.calls("editMessageText")
    w.clock.tick(10)
    pusher.tick(w.app)
    assert len(w.api.calls("editMessageText")) == 1
    w.clock.tick(25)
    pusher.tick(w.app)  # unchanged: not edited
    assert len(w.api.calls("editMessageText")) == 1
    for n in range(60):
        w.backend.screens["box1/linter"] = f"row {n}"
        w.clock.tick(25)
        pusher.tick(w.app)
    assert len(w.api.calls("editMessageText")) == 30
    assert w.count() == count + 1


@pytest.mark.parametrize("state", ["error", "limited"])
def test_a_stop_says_what_stopped_it_and_not_the_last_answer(w, state):
    attach(w)
    w.backend.say("box1/linter", "go", "The export is ready.")
    move(w, state, attention="the service refused the request")
    pusher.tick(w.app)
    said = w.alice.last()["plain"]
    assert "the service refused the request" in said and "The export is ready." not in said


def test_the_final_answer_once_and_the_working_message_goes(w):
    attach(w)
    pusher.tick(w.app)
    progress = working(w)[-1]["mid"]
    w.backend.say("box1/linter", "go", "The export is ready.")
    move(w, "done")
    pusher.tick(w.app)
    assert "The export is ready." in w.last() and "Turns" in w.buttons()
    assert progress not in [m["mid"] for m in w.alice.messages()]
    count = w.count()
    pusher.tick(w.app)
    assert w.count() == count
    move(w, "working")
    pusher.tick(w.app)
    assert "working" in w.last()


def test_a_long_answer_is_cut_and_stays_text(w):
    attach(w)
    w.backend.say("box1/linter", "go", "<b>" + "y" * 5000)
    move(w, "done")
    pusher.tick(w.app)
    assert "/turns linter for more" in w.last() and "<b>" in w.last()
    assert len(w.last()) < 4096


def test_a_permission_is_shown_as_the_prompt_with_its_buttons(w):
    attach(w)
    w.channel.prompts["box1/linter"] = permission()
    move(w, "needs_permission")
    pusher.tick(w.app)
    assert "asks for permission" in w.last() and w.buttons()[0] == "1 Yes"


def test_an_ended_agent_is_said_and_detached(w):
    attach(w)
    move(w, "dead")
    pusher.tick(w.app)
    assert "Ended" in w.last() and "detached" in w.last()
    w.says("hello")
    assert "Nothing was sent" in w.last()


def test_names_only_tells_that_it_works_without_the_screen(api, tmp_path):
    w = AppWorld(api, tmp_path, names_only=True)
    w.agent("linter")
    w.backend.screens["box1/linter"] = "canaryword on the screen"
    w.backend.say("box1/linter", "go", "canaryword said")
    attach(w)
    pusher.tick(w.app)
    move(w, "done")
    pusher.tick(w.app)
    assert "canaryword" not in w.api.everything() and "done" in w.last()


def test_a_failure_does_not_stop_the_others(w, caplog):
    attach(w)
    w.backend.screen = None  # reading the screen fails
    pusher.tick(w.app)
    assert "not told" in caplog.text
