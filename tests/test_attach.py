"""Writing to an agent: attach, replies, @name, photos and held messages."""

import pytest
from orberad.kernel.errors import Refused

from asked import permission
from harness import AppWorld
from orberad_telegram import attach as attach_module
from orberad_telegram.inbound import Ctx
from orberad_telegram.update import Update

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 20
JPG = b"\xff\xd8\xff\xe0" + b"0" * 20


@pytest.fixture
def w(api, tmp_path):
    world = AppWorld(api, tmp_path)
    world.agent("linter")
    world.agent("parser", "idle", host="box2")
    return world


def tapped(w, mid: int) -> Ctx:
    update = Update(kind="callback", user_id=w.link["alice"].user, message_id=mid)
    return Ctx(update, w.link["alice"], w.app.chat)


def sends(w):
    return [(ref, args["text"]) for ref, action, args, _ in w.backend.acts if action == "send"]


def attach(w):
    w.says("/attach linter")
    assert "Attached" in w.last()


def test_attach_says_how_it_works(w):
    attach(w)
    for part in ("linter", "box1", "/detach", "//cmd"):
        assert part in w.last()
    w.says("/attach")
    assert "Attached to linter" in w.last()
    w.says("/detach")
    assert "Detached from linter" in w.last()
    w.says("/detach")
    assert w.last() == "Not attached."


def test_attach_to_nobody(w):
    w.says("/attach")
    assert "Not attached" in w.last()
    w.says("/attach nobody")
    assert "No agent is called nobody." in w.last()


def test_plain_text_goes_to_the_attached_agent(w):
    attach(w)
    w.says("how are the yaml?")
    assert sends(w) == [("box1/linter", "how are the yaml?")]
    assert "Sent to linter" in w.last()
    actor = w.backend.acts[-1][3]
    assert actor.human is False


def test_commands_stay_with_the_bot_and_two_slashes_go_to_the_agent(w):
    attach(w)
    w.says("/agents")
    assert sends(w) == []
    w.says("//review now")
    assert sends(w) == [("box1/linter", "/review now")]


def test_nobody_attached_nothing_is_sent(w):
    w.says("hello")
    assert sends(w) == [] and "Nothing was sent" in w.last()


def test_the_attachment_lasts_thirty_minutes_from_the_last_message(w):
    attach(w)
    w.clock.tick(29 * 60)
    w.says("one")
    w.clock.tick(29 * 60)
    w.says("two")
    w.clock.tick(31 * 60)
    w.says("three")
    assert [text for _, text in sends(w)] == ["one", "two"]


def test_a_reply_goes_to_the_agent_of_that_message(w):
    w.says("/agent parser")
    about = w.alice.last()["mid"]
    attach(w)
    w.says("check them", reply_to=about)
    assert sends(w) == [("box2/parser", "check them")]


def test_at_name_goes_there_and_does_not_attach(w):
    w.says("@PARSER check the links")
    assert sends(w) == [("box2/parser", "check the links")]
    w.says("and then?")
    assert "Nothing was sent" in w.last()


@pytest.mark.parametrize("text", ["@nobody hi", "carol@example.com", "@linter", "#linter hi"])
def test_what_names_no_agent_is_not_sent(w, text):
    w.says(text)
    assert sends(w) == []


def test_two_agents_of_that_name_are_offered(w):
    w.agent("linter", "idle", host="box2")
    w.says("@linter go on")
    assert "Which one?" in w.last() and sends(w) == []
    w.taps("linter on box2")
    assert sends(w) == [("box2/linter", "go on")]


def test_a_dead_agent_detaches(w):
    attach(w)
    w.backend.change("box1/linter", state="dead")
    w.says("hello")
    assert "Ended, detached" in w.last() and sends(w) == []
    w.says("hello")
    assert "Nothing was sent. Reply" in w.last()


def test_core_refusals_are_told(w):
    attach(w)
    w.backend.raises["send"] = Refused("busy", "It takes no message while it compacts.")
    w.says("hi")
    assert "Not sent: It takes no message while it compacts." in w.last()
    w.backend.raises["send"] = Refused("host_down", "box2 is away")
    w.says("hi")
    assert "not certain" in w.last()
    w.backend.raises["send"] = Refused("host_down", "Start the node on box2 first.", relay="off")
    w.says("hi")
    assert "Start the node on box2 first." in w.last()


def test_core_saying_a_prompt_waits_shows_it(w):
    w.channel.prompts["box1/linter"] = permission()
    w.backend.raises["send"] = Refused("permission_pending", "answer it first")
    w.says("@linter yes")
    assert "asks for permission" in w.last()


@pytest.mark.parametrize("late_by", [11 * 60, 3 * 3600])
def test_an_old_message_waits_for_send_now(w, late_by):
    attach(w)
    w.says("tag it today", date=w.clock.now() - late_by)
    assert "Held" in w.last() and sends(w) == []
    assert w.buttons() == ["Send now", "Drop"]
    mid, send = w.alice.button("Send now")
    w.taps("Send now")
    assert sends(w) == [("box1/linter", "tag it today")]
    w.alice.press(send, mid)
    w.pump()
    assert len(sends(w)) == 1 and w.buttons(mid) == []


def test_drop_drops(w):
    attach(w)
    w.says("tag it today", date=w.clock.now() - 700)
    mid, send = w.alice.button("Send now")
    w.taps("Drop", mid)
    w.alice.press(send, mid)
    w.pump()
    assert sends(w) == [] and "Dropped" in next(
        m["plain"] for m in w.alice.messages() if m["mid"] == mid
    )


def test_send_now_lasts_an_hour(w):
    attach(w)
    w.says("tag it today", date=w.clock.now() - 700)
    w.clock.tick(3601)
    w.taps("Send now")
    assert sends(w) == []


def test_a_message_older_than_a_day_is_not_even_answered(w):
    attach(w)
    count = w.count()
    w.says("tag it", date=w.clock.now() - 90_000)
    assert sends(w) == [] and w.count() == count


def test_twenty_messages_a_minute(w):
    attach(w)
    for n in range(20):
        w.says(f"m{n}")
    w.says("one too many")
    assert "Too fast" in w.last() and len(sends(w)) == 20
    w.clock.tick(61)
    w.says("again")
    assert len(sends(w)) == 21


def test_a_forwarded_message_is_not_passed_on(w):
    attach(w)
    w.says("from a friend", forward_date=1)
    assert sends(w) == [] and "Forwarded messages are not passed on." in w.last()


@pytest.mark.parametrize(("data", "name"), [(JPG, "photo.jpg"), (PNG, "photo.png")])
def test_a_photo_is_uploaded_and_sent(w, data, name):
    w.alice.sends_photo(data, "@linter look at the leaves", date=w.clock.now())
    w.pump()
    assert w.backend.uploads == [("box1/linter", name, data)]
    (ref, _, args, _), *_ = [a for a in w.backend.acts if a[1] == "send"]
    assert ref == "box1/linter" and args["text"] == "look at the leaves"
    assert args["attachments"][0]["rel"] == f"uploads/{name}"


def test_a_photo_without_caption_to_the_attached_agent(w):
    attach(w)
    w.alice.sends_photo(JPG, date=w.clock.now())
    w.pump()
    assert sends(w) == [("box1/linter", "See the attached image.")]


def test_what_is_no_picture_is_not_passed_on(w):
    attach(w)
    w.alice.sends_photo(b"%PDF-1.4 not a picture", date=w.clock.now())
    w.pump()
    assert w.backend.uploads == [] and sends(w) == []
    assert "no picture" in w.last()


def test_an_attach_button(w):
    w.says("/agent parser")
    w.taps("Attach")
    w.says("hi")
    assert sends(w) == [("box2/parser", "hi")]


def test_typed_text_never_reaches_a_prompt(w):
    attach(w)
    w.agent("linter", "needs_permission")
    w.says("yes")
    w.says("@linter 1")
    assert sends(w) == []


def test_one_decision_for_a_held_message(w):
    attach(w)
    w.says("tag it today", date=w.clock.now() - 700)
    mid, data = w.alice.button("Send now")
    record = w.app.memory.token(data.split("|")[2], w.device, mid)
    ctx = tapped(w, mid)
    for _ in range(2):  # two taps that both passed the button's own check
        attach_module._on_held(w.app, ctx, record, data.split("|")[2])
    assert sends(w) == [("box1/linter", "tag it today")]


def photo(w, caption="", **more):
    w.alice.sends_photo(JPG, caption, date=w.clock.now(), **more)
    w.pump()


def test_a_photo_as_reply_goes_to_that_agent(w):
    w.says("/agent parser")
    photo(w, "like this", reply_to=w.alice.last()["mid"])
    assert sends(w) == [("box2/parser", "like this")] and len(w.backend.uploads) == 1


def test_a_photo_with_only_a_name_goes_there(w):
    photo(w, "@parser")
    assert sends(w) == [("box2/parser", "See the attached image.")]


@pytest.mark.parametrize("caption", ["", "what is this", "@nobody look", "/status"])
def test_a_photo_for_nobody_is_not_sent(w, caption):
    photo(w, caption)
    assert sends(w) == [] and w.backend.uploads == []


def test_a_photo_too_large_is_said(w, monkeypatch):
    monkeypatch.setattr(attach_module, "FILE_MAX", 5)
    photo(w, "@linter look")
    assert "too large" in w.last() and sends(w) == [] and w.backend.uploads == []


def test_a_refused_photo_is_said(w):
    w.backend.raises["send"] = Refused("busy", "It takes no message while it compacts.")
    photo(w, "@linter look")
    assert "Not sent: It takes no message while it compacts." in w.last()


def test_a_name_that_nobody_has_is_said(w):
    w.says("@nobody hello")
    assert w.last() == "Nothing was sent. No agent is called nobody. /agents lists them."
    w.says("@lintr hello")
    assert "No agent is called lintr. Did you mean linter?" in w.last() and sends(w) == []


@pytest.mark.parametrize(("tap", "words"), [("Send now", "Sent."), ("Drop", "Dropped.")])
def test_a_held_message_says_what_became_of_it(w, tap, words):
    attach(w)
    w.says("tag it today", date=w.clock.now() - 700)
    mid = w.alice.last()["mid"]
    w.taps(tap)
    (message,) = [m for m in w.alice.messages() if m["mid"] == mid]
    assert message["plain"] == words and w.buttons(mid) == []


def test_a_held_message_that_is_refused_says_why(w):
    attach(w)
    w.says("tag it today", date=w.clock.now() - 700)
    w.backend.raises["send"] = Refused("busy", "It takes no message while it compacts.")
    mid = w.alice.last()["mid"]
    w.taps("Send now")
    (message,) = [m for m in w.alice.messages() if m["mid"] == mid]
    assert "Not sent: It takes no message while it compacts." in message["plain"]
