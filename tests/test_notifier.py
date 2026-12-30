"""One message each time an agent needs its person, and one edit when it was handled elsewhere."""

import pytest

from asked import permission, question
from harness import AppWorld, card, stamp
from orberad_telegram import pusher
from orberad_telegram.notifier import Notifier, kind_of
from orberad_telegram.state import Memory


class W(AppWorld):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.notifier = Notifier(self.app)

    def look(self, after=0):
        self.clock.tick(after)
        self.notifier.tick()
        return self.count()

    def turn(self, ref, state, **more):
        more.setdefault("word", state)
        self.backend.change(ref, state=state, state_since=stamp(self.clock.now()), **more)

    def message(self, mid):
        return next(m for m in self.alice.messages() if m["mid"] == mid)


@pytest.fixture
def w(api, tmp_path):
    world = W(api, tmp_path, web_url="https://box1.example.com")
    world.agent("linter", "working")
    world.look()
    return world


def done(w, text="The report is written."):
    w.backend.say("box1/linter", "go", text)
    w.turn("box1/linter", "done", unseen=True)


@pytest.mark.parametrize(
    ("changes", "kind"),
    [
        ({"state": "needs_permission"}, "permission"),
        ({"state": "waiting_input"}, "question"),
        ({"state": "error"}, "error"),
        ({"state": "limited"}, "limited"),
        ({"state": "done", "unseen": True}, "done"),
        ({"state": "done"}, ""),
        ({"state": "done", "unseen": True, "background": "1 shell"}, ""),
        ({"state": "done", "unseen": True, "word": "background"}, ""),
        ({"state": "working"}, ""),
        ({"state": "error", "main": False}, ""),
        ({"state": "error", "host_stale": True}, ""),
        ({"state": "error", "mark": "idle"}, ""),
        ({"state": "dead"}, ""),
    ],
)
def test_what_is_worth_telling(changes, kind):
    changes = dict(changes)
    assert kind_of(card("linter", changes.pop("state"), **changes)) == kind


def test_told_after_the_delay_once(w):
    done(w)
    assert w.look(5) == 0
    assert w.look(20) == 1
    assert "linter" in w.last() and "The report is written." in w.last()
    assert "Open page" in w.buttons() and "Turns" in w.buttons()
    assert w.look(30) == 1
    url = w.alice.last()["markup"][-1][0]["url"]
    assert url == "https://box1.example.com/app/agents/box1/linter"


def test_not_told_when_it_no_longer_holds(w):
    done(w)
    w.look(5)
    w.turn("box1/linter", "working")
    assert w.look(30) == 0


def test_what_was_already_old_when_first_seen_is_never_told(api, tmp_path):
    w = W(api, tmp_path)
    w.agent("linter", "error", since=w.clock.now() - 700)
    w.agent("parser", "error", since=w.clock.now() - 500)
    w.look()
    assert w.count() == 1 and "parser" in w.last()
    assert w.look(3600) == 1


def test_a_done_that_was_looked_at_is_not_told(w):
    done(w)
    w.turn("box1/linter", "done", unseen=False)
    assert w.look(30) == 0


def test_a_permission_is_the_prompt_itself_and_its_button_answers(w):
    w.turn("box1/linter", "needs_permission")
    w.channel.prompts["box1/linter"] = permission(since=w.backend.cards["box1/linter"].state_since)
    assert w.look(25) == 1
    assert "asks for permission" in w.last() and w.buttons()[0] == "1 Yes"
    assert "Open page" in w.buttons()
    w.taps("1 Yes")
    assert len(w.channel.answers) == 1
    count = w.count()
    w.turn("box1/linter", "working")
    w.look(5)
    assert w.count() == count and "Answered" in w.last()


def test_a_question_is_told_with_its_choices(w):
    w.turn("box1/linter", "waiting_input")
    w.channel.prompts["box1/linter"] = question(since=w.backend.cards["box1/linter"].state_since)
    w.look(25)
    assert "asks you" in w.last() and "1 YAML" in w.buttons()


@pytest.mark.parametrize("state", ["working", "idle"])
def test_handled_elsewhere_is_done_once(w, state):
    done(w)
    w.look(25)
    mid = w.alice.last()["mid"]
    w.turn("box1/linter", state)
    w.look(5)
    assert w.buttons(mid) == []
    requests = len(w.api.requests)
    w.look(5)
    w.look(3600)
    assert len(w.api.requests) == requests


def test_its_own_look_edits_nothing(w):
    done(w)
    w.look(25)
    w.taps("Turns")
    w.turn("box1/linter", "done", unseen=False)
    w.look(5)
    assert not w.api.calls("editMessageText")


def test_the_next_episode_replaces_the_message(w):
    done(w)
    w.look(25)
    first = w.alice.last()["mid"]
    w.turn("box1/linter", "working")
    w.look(5)
    done(w, "Second round done.")
    w.look(25)
    assert first not in [m["mid"] for m in w.alice.messages()]
    assert "Second round done." in w.last()


def test_an_old_or_undeletable_message_loses_its_buttons(w):
    w.turn("box1/linter", "error", attention="disk full")
    w.look(25)
    first = w.alice.last()["mid"]
    w.turn("box1/linter", "error", attention="disk full again")
    w.clock.tick(48 * 3600)
    w.notifier._first.clear()
    w.turn("box1/linter", "error")
    w.look(25)
    assert w.message(first) and w.buttons(first) == [] and not w.api.calls("deleteMessage")


def test_other_words_change_the_same_message(w):
    w.turn("box1/linter", "error", attention="disk full")
    w.look(25)
    w.look(3)
    w.backend.change("box1/linter", attention="disk still full")
    assert w.look(3) == 1 and "disk still full" in w.last()


@pytest.mark.parametrize("how", ["kind", "muted", "quiet"])
def test_switched_off_muted_and_quiet_send_nothing(w, how):
    if how == "kind":
        w.app.links.set_prefs(w.device, kinds={"done": False})
    elif how == "muted":
        w.says("/mute 30m")
    else:
        w.app.links.set_prefs(w.device, quiet=["00:00", "23:59"])
    count = w.count()
    done(w)
    assert w.look(25) == count


def test_after_quiet_time_one_inbox_message(w):
    w.agent("parser", "working")
    w.says("/mute 30m")
    count = w.count()
    for ref in ("box1/linter", "box1/parser"):
        w.turn(ref, "error")
    assert w.look(25) == count
    assert w.look(1800) == count + 1
    assert "Inbox" in w.last() and "linter" in w.last() and "parser" in w.last()
    assert w.look(30) == count + 1


def test_at_most_twenty_new_in_ten_minutes_then_one_count(w):
    for n in range(23):
        w.agent(f"job{n}", "working")
    w.look()
    for n in range(23):
        w.turn(f"box1/job{n}", "error")
    w.look(25)
    assert w.count() == 21 and w.last() == "3 more agents need you."
    w.look(3)
    assert w.count() == 21
    w.agent("extra", "error", since=w.clock.now() - 30)
    w.look(3)
    assert w.count() == 21 and w.last() == "4 more agents need you."
    w.taps("Inbox")
    assert "Inbox" in w.last()
    assert w.look(600) > 22


def test_the_attached_agent_is_left_to_the_attach_messages(w):
    w.says("/attach linter")
    count = w.count()
    done(w)
    assert w.look(25) == count


def test_a_blocked_chat_is_not_written_to(w):
    w.api.fault("sendMessage", 403, {"ok": False, "description": "Forbidden: bot was blocked"})
    done(w)
    w.look(25)
    assert w.app.links.blocked(w.device)
    calls = len(w.api.calls("sendMessage"))
    w.turn("box1/linter", "error")
    w.look(25)
    assert len(w.api.calls("sendMessage")) == calls


def test_names_only_tells_names_and_states(api, tmp_path):
    w = W(api, tmp_path, names_only=True)
    w.agent("linter", "working")
    w.look()
    w.backend.say("box1/linter", "go", "canaryword")
    w.turn("box1/linter", "error", attention="canaryword", title="canaryword", label="canaryword")
    w.look(25)
    assert "linter" in w.last() and "error" in w.last()
    assert "canaryword" not in w.api.everything()


def test_silence_that_kept_nothing_back_ends_without_a_message(w):
    w.app.links.set_prefs(w.device, kinds={"error": False})
    w.says("/mute 30m")
    w.turn("box1/linter", "error")
    count = w.count()
    w.look(25)
    assert w.look(1800) == count


def test_a_note_that_does_not_arrive_leaves_the_old_one(w):
    w.turn("box1/linter", "error", attention="disk full")
    w.look(25)
    first = w.alice.last()["mid"]
    w.turn("box1/linter", "error", attention="disk full again")
    w.look(5)
    w.api.fault("sendMessage", 500, times=2)
    w.look(20)
    assert [m["mid"] for m in w.alice.messages()] == [first]
    w.look(5)
    assert first not in [m["mid"] for m in w.alice.messages()] and "again" in w.last()


def test_what_was_skipped_is_forgotten_when_it_is_over(w):
    w.says("/mute 30m")
    w.turn("box1/linter", "error")
    w.look(25)
    w.look(1800)
    assert w.notifier._skip
    w.turn("box1/linter", "working")
    w.look(5)
    assert not w.notifier._skip


def test_names_only_sends_no_address_of_the_page(api, tmp_path):
    w = W(api, tmp_path, names_only=True, web_url="https://box1.example.com")
    w.agent("linter", "working")
    w.look()
    w.turn("box1/linter", "error")
    w.look(25)
    assert "linter" in w.last() and "example.com" not in w.api.everything()


def test_a_restart_does_not_edit_again(w):
    done(w)
    w.look(25)
    w.turn("box1/linter", "working")
    w.look(5)
    edits = len(w.api.requests)
    w.notifier, w.app.memory = Notifier(w.app), Memory(w.clock.now)
    w.look(5)
    assert len(w.api.requests) == edits


def test_a_failed_edit_is_not_tried_again(w):
    done(w)
    w.look(25)
    w.turn("box1/linter", "working")
    w.api.fault("editMessageText", 400, times=9)
    w.api.fault("editMessageReplyMarkup", 400, times=9)
    w.look(5)
    tried = len(w.api.requests)
    w.look(5)
    assert len(w.api.requests) == tried


def test_at_most_twenty_edits_a_minute(w):
    names = [f"job{n}" for n in range(30)]
    w.app.told._store.write(
        {
            w.device: [
                {"mid": 900 + n, "ref": f"box1/{name}", "since": "", "kind": "error"}
                for n, name in enumerate(names)
            ]
        }
    )

    def closed():
        return sum(bool(e.get("closed")) for e in w.app.told.entries(w.device))

    w.look()
    assert closed() == 20
    w.clock.tick(61)
    w.look()
    assert closed() == 30


def test_the_limit_kind_is_off_until_switched_on(w):
    w.turn("box1/linter", "limited", attention="usage limit")
    assert w.look(25) == 0
    w.app.links.set_prefs(w.device, kinds={"limited": True})
    assert w.look(3) == 1


def asks(w, ref="box1/linter"):
    """It asks for permission and the chat has been told; the message id."""
    w.turn(ref, "needs_permission")
    w.channel.prompts[ref] = permission(ref, since=w.backend.cards[ref].state_since)
    w.look(25)
    return w.alice.last()["mid"]


@pytest.mark.parametrize("kind", ["done", "error"])
def test_a_note_keeps_its_words_and_loses_its_buttons(w, kind):
    if kind == "done":
        done(w)
    else:
        w.turn("box1/linter", "error", attention="The report is written.")
    w.look(25)
    mid, before = w.alice.last()["mid"], w.last()
    w.turn("box1/linter", "working")
    w.look(5)
    assert w.message(mid)["plain"] == before and "The report is written." in before
    assert w.buttons(mid) == []


def test_a_prompt_handled_elsewhere_says_so_and_keeps_its_words(w):
    mid = asks(w)
    before = w.message(mid)["plain"]
    w.turn("box1/linter", "working")
    w.look(5)
    assert w.message(mid)["plain"] == f"{before}\nHandled elsewhere" and w.buttons(mid) == []


@pytest.mark.parametrize("which", [0, 1])
def test_an_agent_that_moves_on_at_once_is_answered_and_not_handled_elsewhere(
    w, monkeypatch, which
):
    w.app.links.set_prefs(w.device, kinds={"done": False})
    mids = [asks(w)]
    w.says("/agent linter")
    w.taps("Show what it asks", w.alice.last()["mid"])
    mids.append(w.alice.last()["mid"])
    answer = w.channel.answer

    def answered(*args, **kwargs):
        answer(*args, **kwargs)
        w.turn("box1/linter", "working")
        w.look()

    monkeypatch.setattr(w.channel, "answer", answered)
    w.taps("1 Yes", mids[which])
    assert "elsewhere" not in w.api.everything()
    for mid in mids:
        assert "Answered: 1 Yes" in w.message(mid)["plain"] and w.buttons(mid) == []


def test_a_prompt_answered_while_the_notifier_looks_is_not_written_over(w):
    mid = asks(w)
    (entry,) = [e for e in w.app.told.entries(w.device) if e["mid"] == mid]
    w.taps("1 Yes", mid)
    w.turn("box1/linter", "working")
    link = w.app.links.all()[0]
    w.notifier._follow(link, entry, w.backend.cards["box1/linter"], w.clock.now())
    assert "Answered: 1 Yes" in w.message(mid)["plain"] and "elsewhere" not in w.last()


def test_after_a_restart_a_prompt_handled_elsewhere_only_loses_its_buttons(w):
    mid = asks(w)
    before = w.message(mid)["plain"]
    w.app.memory.forget(w.device)
    w.turn("box1/linter", "working")
    w.look(5)
    assert w.message(mid)["plain"] == before and w.buttons(mid) == []


def test_a_changed_prompt_handled_elsewhere_keeps_its_new_words(w):
    mid = asks(w)
    w.look(3)
    since = w.backend.cards["box1/linter"].state_since
    w.channel.prompts["box1/linter"] = permission(text="Really run it?", since=since)
    w.look(3)
    w.turn("box1/linter", "working")
    w.look(3)
    assert "Really run it?" in w.message(mid)["plain"]
    assert "Handled elsewhere" in w.message(mid)["plain"]


@pytest.mark.parametrize("state", ["done", "limited"])
def test_what_the_attached_chat_was_told_is_not_told_again_after_detach(w, state):
    w.app.links.set_prefs(w.device, kinds={"limited": True})
    w.says("/attach linter")
    w.turn("box1/linter", state, unseen=True, attention="usage limit")
    pusher.tick(w.app)
    w.says("/detach")
    count = w.count()
    assert w.look(25) == count
    w.turn("box1/linter", "error", attention="disk full")
    assert w.look(25) == count + 1


def test_a_kind_that_is_off_is_told_only_while_attached(w):
    w.says("/attach linter")
    assert "/notify" in w.last()
    w.turn("box1/linter", "limited", attention="usage limit")
    pusher.tick(w.app)
    assert "at its limit" in w.last()
    w.turn("box1/linter", "working")
    w.says("/detach")
    count = w.count()
    w.turn("box1/linter", "limited", attention="usage limit")
    assert w.look(25) == count


@pytest.mark.parametrize(("state", "words"), [("error", "disk full"), ("limited", "usage limit")])
def test_a_note_shows_what_the_state_is_about(w, state, words):
    w.app.links.set_prefs(w.device, kinds={"limited": True})
    w.turn("box1/linter", state, attention=words, title="answer: YAML, please", task="a task")
    w.look(25)
    assert words in w.last() and "YAML" not in w.last() and "a task" not in w.last()


def test_one_more_agent_needs_you(w):
    for n in range(21):
        w.agent(f"job{n}", "working")
    w.look()
    for n in range(21):
        w.turn(f"box1/job{n}", "error")
    w.look(25)
    assert w.last() == "1 more agent needs you."
