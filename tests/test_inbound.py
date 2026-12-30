"""Who is heard, and the order of the steps."""

import logging

import pytest

from fake_bot_api import BOB
from fakes import World
from orberad_telegram import update as updates
from orberad_telegram.chat import Reply, Tap
from orberad_telegram.inbound import STEPS, Inbound


class H(World):
    def __init__(self, api, **kwargs):
        super().__init__(api, **kwargs)
        self.ignored = 0
        self.inbound = Inbound(
            self.chat, self.links, self.memory, ignored=self.count, now=self.clock.now
        )
        self.device = self.link["alice"].device if "alice" in self.link else ""

    def count(self):
        self.ignored += 1

    def pump(self, *, late=False):
        """Handle what the person queued, as the poller would."""
        found = self.api.get_updates({"offset": 0})
        self.api._updates.clear()
        for raw in found:
            if parsed := updates.parse(raw):
                self.inbound.handle(parsed, late)

    def says(self, text, person=None, **kwargs):
        kwargs.setdefault("date", self.clock.now())
        mid = (person or self.api.alice).says(text, **kwargs)
        self.pump()
        return mid


@pytest.fixture
def h(api):
    return H(api)


def texts(h):
    return [m["plain"] for m in h.alice.messages()]


def test_nothing_registered_sends_nothing_anywhere(h):
    h.says("hi there")
    assert texts(h) == ["Nothing was sent. Reply to an agent's message, write @name, or /attach."]


def test_order_of_steps(h):
    seen = []
    for step in reversed(STEPS[1:]):
        h.inbound.register(step, lambda ctx, s=step: seen.append(s), priority=5)
    h.says("hi there")
    assert seen == list(STEPS[1:])


def test_first_claim_wins_and_priority(h):
    h.inbound.register("attach", lambda ctx: "low")
    h.inbound.register("attach", lambda ctx: "high", priority=10)
    h.inbound.register("reply", lambda ctx: "later")
    h.says("hi there")
    assert texts(h) == ["high"]


def test_empty_string_is_a_claim(h):
    h.inbound.register("pending", lambda ctx: "")
    h.inbound.register("attach", lambda ctx: "no")
    h.says("hi there")
    assert texts(h) == []


@pytest.mark.parametrize("step", ["bogus", "callback"])
def test_unknown_step_rejected(h, step):
    with pytest.raises(ValueError, match="unknown step"):
        h.inbound.register(step, lambda ctx: None)


def test_a_failing_step_neither_leaks_nor_falls_through(h, caplog):
    def bad(ctx):
        raise RuntimeError("secret words " + "of an agent")

    h.inbound.register("attach", bad)
    h.inbound.register("reply", lambda ctx: "delivered")
    h.says("hi there")
    assert texts(h) == ["That did not work."]
    assert "RuntimeError" in caplog.text and "secret words of" not in caplog.text


def test_a_refusal_of_core_is_shown_as_it_is(h):
    from orberad.kernel.errors import Refused

    def refuse(ctx):
        raise Refused("host_down", "box2 does not answer: try <orberad hosts>")

    h.inbound.register("attach", refuse)
    h.says("hi there")
    assert texts(h) == ["box2 does not answer: try <orberad hosts>"]


def test_forwarded_reaches_no_step(h):
    seen = []
    for step in STEPS[1:]:
        h.inbound.register(step, lambda ctx: seen.append(1))
    h.says("hi there", forward_date=1)
    assert texts(h) == ["Forwarded messages are not passed on."] and not seen


def test_an_old_command_is_not_run_and_a_very_old_message_is_silent(h):
    seen = []
    h.inbound.register("slash", lambda ctx: seen.append(ctx.late) or "ran")
    h.says("/agents", date=h.clock.now() - 601)
    assert not seen and "send it again" in texts(h)[0]
    h.says("/agents", date=h.clock.now() - 86401)
    assert len(texts(h)) == 1
    h.says("/agents", date=h.clock.now() - 599)
    assert seen == [False]


def test_late_text_skips_pending_and_says_it_is_late(h):
    seen = []
    h.inbound.register("pending", lambda ctx: seen.append("pending") or "no")
    h.inbound.register("attach", lambda ctx: seen.append(ctx.late) or "held")
    h.says("hi there", date=h.clock.now() - 700)
    assert seen == [True]


# -- strangers -----------------------------------------------------------------------------------


@pytest.mark.parametrize("text", ["hello", "/start", "/agents", "/start KMTW7349", "KMTW-7349"])
def test_a_stranger_gets_nothing_at_all(h, api, caplog, text):
    caplog.set_level(logging.DEBUG)
    h.says(text, person=api.bob)
    assert api.sent_to(BOB) == [] and h.ignored == 1
    assert str(BOB) not in caplog.text


def test_a_stranger_does_not_even_try_codes_while_none_waits(h, api):
    tried = []
    h.channel.redeem = lambda *a: tried.append(a)
    h.says("/start KMTW7349", person=api.bob)
    assert tried == []


@pytest.mark.parametrize("text", ["/start HXQD2345", "/pair HXQD2345", "HXQD2345", "HXQD-2345"])
def test_a_working_code_links(h, api, text):
    h.channel.codes[text.split()[-1]] = True
    h.says(text, person=api.bob)
    assert [m["plain"] for m in api.bob.messages()] == ["This chat is linked. /help"]
    assert h.links.of(BOB)


def test_a_wrong_code_is_met_with_silence(h, api):
    h.channel.codes["HXQD2345"] = True
    h.says("/start BAD23456", person=api.bob)
    assert api.sent_to(BOB) == [] and h.ignored == 1


def test_a_code_in_an_old_or_forwarded_message_is_not_tried(h, api):
    h.channel.codes["HXQD2345"] = True
    h.says("HXQD2345", person=api.bob, date=h.clock.now() - 700)
    h.says("HXQD2345", person=api.bob, forward_date=1)
    assert "HXQD2345" in h.channel.codes and api.sent_to(BOB) == []


def test_a_linked_chat_can_take_a_new_code(h):
    h.channel.codes["HXQD2345"] = True
    h.says("/pair HXQD2345")
    assert texts(h) == ["This chat is linked. /help"]
    assert h.device not in h.channel.devices


def test_a_linked_word_of_eight_letters_is_just_a_word(h):
    h.channel.codes["HXQD2345"] = True
    h.says("absolute")
    assert texts(h)[0].startswith("Nothing was sent") and h.device in h.channel.devices


def test_forty_updates_a_minute(h):
    h.inbound.register("rest", lambda ctx: "", priority=1)
    for _ in range(45):
        h.says("hi there")
    assert texts(h) == ["Too fast, not sent."]
    h.clock.tick(61)
    seen = []
    h.inbound.register("attach", lambda ctx: seen.append(1) or "")
    h.says("hi there")
    assert seen


# -- taps ----------------------------------------------------------------------------------------


def panel(h, *rows):
    mid = h.chat.reply(h.link["alice"], Reply("panel", list(rows)))
    return mid


def verbs(h):
    got = []
    h.inbound.register_verb("build", lambda ctx, record, token: got.append(record["job"]))
    return got


def test_a_verb_runs_with_its_record(h):
    got = verbs(h)
    panel(h, [Tap("Build", "build", {"job": 3})])
    h.alice.taps("Build")
    h.pump()
    assert got == [3] and h.api.calls("answerCallbackQuery")


def test_type_dispatch(h):
    got = []
    h.inbound.register_callback("n", lambda ctx, payload: got.append(payload))
    mid = panel(h, [("Jobs", "v1|n|jobs")])
    h.alice.press("v1|n|jobs", mid)
    h.alice.press("v1|zz|jobs", mid)
    h.alice.press("garbage", mid)
    h.pump()
    assert got == ["jobs"] and len(h.api.calls("answerCallbackQuery")) == 3


def test_the_same_callback_id_runs_once(h):
    got = []
    h.inbound.register_callback("n", lambda ctx, payload: got.append(payload))
    mid = panel(h, [("Jobs", "v1|n|jobs")])
    h.alice.press("v1|n|jobs", mid, "same")
    h.alice.press("v1|n|jobs", mid, "same")
    h.pump()
    assert got == ["jobs"]


@pytest.mark.parametrize("data", ["v1|t|AAAAAAAAAAAAAAAA", "v1|t|", "v1|t|" + "?" * 59])
def test_an_unknown_token_says_so_and_takes_the_buttons(h, data):
    got = verbs(h)
    mid = panel(h, [Tap("Build", "build", {"job": 3})])
    h.alice.press(data, mid)
    h.pump()
    assert not got and h.alice.buttons(mid) == []
    assert list(h.api.toasts.values()) == ["These buttons no longer work."]


def test_a_token_of_another_message_or_chat_runs_nothing(api):
    h = H(api, link=("alice", "bob"))
    got = verbs(h)
    panel(h, [Tap("Build", "build", {"job": 3})])
    other = h.chat.reply(h.link["alice"], "another")
    bobs = h.chat.reply(h.link["bob"], Reply("b", [[Tap("Build", "build", {"job": 9})]]))
    _, data = h.alice.button("Build")
    h.alice.press(data, other)
    api.bob.press(data, bobs)
    h.pump()
    assert not got
    h.alice.taps("Build")  # the owner's button was not spent by either
    h.pump()
    assert got == [3]


def test_a_new_keyboard_ends_the_old_tokens(h):
    got = verbs(h)
    mid = panel(h, [Tap("Build", "build", {"job": 3})])
    _, data = h.alice.button("Build")
    h.chat.edit(h.link["alice"], mid, "changed", [[Tap("Build", "build", {"job": 4})]])
    h.alice.press(data, mid)
    h.pump()
    assert not got


def test_a_late_tap_does_nothing(h):
    got = verbs(h)
    navigated = []
    h.inbound.register_callback("n", lambda ctx, payload: navigated.append(payload))
    mid = panel(h, [Tap("Build", "build", {"job": 3}), ("Jobs", "v1|n|jobs")])
    h.alice.taps("Build")
    h.alice.press("v1|n|jobs", mid)
    h.pump(late=True)
    assert not got and not navigated
    assert set(h.api.toasts.values()) == {"This tap came late. Nothing was done."}


def test_a_handler_that_fails_still_answers(h, caplog):
    def bad(ctx, payload):
        raise RuntimeError("x")

    h.inbound.register_callback("n", bad)
    h.alice.press("v1|n|a", panel(h))
    h.pump()
    assert list(h.api.toasts.values()) == ["That did not work."]


@pytest.mark.parametrize("text", ["continue", "/start continue", "absolute", "1234567890"[:8]])
def test_a_word_that_can_be_no_code_is_no_guess(h, api, text):
    h.channel.codes["HXQD2345"] = True
    tried = []
    h.channel.redeem = lambda *a: tried.append(a)
    h.says(text)
    h.says(text, person=api.bob)
    assert tried == []
