"""The Bot API client against the stand-in."""

import json
import logging
import socket
import threading
import time
from dataclasses import dataclass

import pytest

from fake_bot_api import ALICE, BOB
from orberad_telegram.botapi import Bot, BotError, Unlinked, keyboard


@dataclass(frozen=True)
class Chat:
    chat: int


class Clock:
    def __init__(self):
        self.now, self.slept = 1000.0, []

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.now += seconds


def make_bot(api, clock=None, resolve=lambda link: link.chat, url=None):
    clock = clock or Clock()
    return Bot(
        api.token, url or api.url, resolve=resolve, monotonic=clock.monotonic, sleep=clock.sleep
    )


ALICE_CHAT, BOB_CHAT = Chat(ALICE), Chat(BOB)


def test_send_posts_html_without_preview_and_returns_the_id(api):
    mid = make_bot(api).send(ALICE_CHAT, "<b>box1</b> is &lt;up&gt;")
    (call,) = api.calls("sendMessage")
    assert call["result"]["message_id"] == mid
    assert call["fields"]["parse_mode"] == "HTML"
    assert json.loads(call["fields"]["link_preview_options"]) == {"is_disabled": True}
    assert api.alice.last()["plain"] == "box1 is <up>"


def test_a_chat_is_never_named_by_number(api):
    with pytest.raises(TypeError):
        make_bot(api).call("sendMessage", {"chat_id": ALICE, "text": "x"})
    assert not api.requests


def test_an_unlinked_chat_gets_nothing(api):
    bot = make_bot(api, resolve=lambda link: None)
    for act in (
        lambda: bot.send(ALICE_CHAT, "x"),
        lambda: bot.edit(ALICE_CHAT, 5, "x"),
        lambda: bot.edit_buttons(ALICE_CHAT, 5),
        lambda: bot.send_photo(ALICE_CHAT, b"png"),
    ):
        with pytest.raises(Unlinked):
            act()
    assert bot.delete(ALICE_CHAT, 5) is False
    assert not api.requests


def test_buttons_become_an_inline_keyboard(api):
    make_bot(api).send(
        ALICE_CHAT, "Checks", [[("Tests", "a"), ("Lint", "b")], [("Map", {"url": "https://box2/"})]]
    )
    markup = json.loads(api.calls("sendMessage")[0]["fields"]["reply_markup"])
    assert markup["inline_keyboard"] == [
        [{"text": "Tests", "callback_data": "a"}, {"text": "Lint", "callback_data": "b"}],
        [{"text": "Map", "url": "https://box2/"}],
    ]
    assert keyboard(None) is None


@pytest.mark.parametrize("data", ["", "x" * 65, "é" * 33])
def test_callback_data_outside_1_to_64_bytes_is_rejected(data):
    with pytest.raises(ValueError, match="64"):
        keyboard([[("Go", data)]])


def test_edit_delete_answer_and_commands(api):
    bot = make_bot(api)
    mid = bot.send(ALICE_CHAT, "Build", [[("Yes", "y")]])
    assert bot.edit(ALICE_CHAT, mid, "Built", [[("Yes", "y")]]) is True
    assert bot.edit(ALICE_CHAT, mid, "Built", [[("Yes", "y")]]) is False  # not modified
    assert bot.edit_buttons(ALICE_CHAT, mid) is True
    assert api.alice.buttons(mid) == []
    assert bot.delete(ALICE_CHAT, mid) is True
    assert bot.delete(ALICE_CHAT, mid) is False
    assert bot.answer_callback("q1", "d" * 300, alert=True) is True
    assert len(api.toasts["q1"]) == 200
    assert bot.answer_callback("q1") is False  # answered already: no exception
    bot.set_commands([("checks", "x" * 400)])
    assert api.commands == [{"command": "checks", "description": "x" * 256}]


def test_a_photo_and_its_caption(api):
    make_bot(api).send_photo(ALICE_CHAT, b"\x89PNG-data", "the <b>map</b>")
    (call,) = api.calls("sendPhoto")
    assert call["files"]["photo"] == b"\x89PNG-data"
    assert api.alice.last()["plain"] == "the map"


def test_one_message_a_second_to_one_chat(api):
    clock = Clock()
    bot = make_bot(api, clock)
    bot.send(ALICE_CHAT, "one")
    bot.send(BOB_CHAT, "two")
    assert clock.slept == []
    bot.send(ALICE_CHAT, "three")
    assert clock.slept == [1.0]
    bot.answer_callback("q2")  # a toast never waits for the chat
    assert clock.slept == [1.0]


@pytest.mark.parametrize("asked, waited", [(1, 1), (30, 30), (100000, 300), (0, 1)])
def test_429_stops_all_sending_and_is_retried_once(api, asked, waited):
    clock = Clock()
    bot = make_bot(api, clock)
    body = {"ok": False, "description": "Too Many Requests", "parameters": {"retry_after": asked}}
    api.fault("sendMessage", 429, body, times=2)
    with pytest.raises(BotError) as failed:
        bot.send(ALICE_CHAT, "x")
    assert (failed.value.status, failed.value.retry_after) == (429, waited)
    assert len(api.calls("sendMessage")) == 2
    assert clock.slept == [waited]
    bot.send(BOB_CHAT, "y")  # another chat waits as well
    assert clock.slept == [waited, waited]


def test_a_429_that_passes_is_not_an_error(api):
    api.fault("sendMessage", 429, {"ok": False, "parameters": {"retry_after": 2}})
    assert make_bot(api).send(ALICE_CHAT, "x")


def test_a_send_is_tried_twice_and_a_read_once(api):
    bot = make_bot(api)
    api.fault("sendMessage", 500, times=5)
    api.fault("getUpdates", 500, times=5)
    with pytest.raises(BotError):
        bot.send(ALICE_CHAT, "x")
    with pytest.raises(BotError):
        bot.updates(0, 0)
    assert len(api.calls("sendMessage")) == 2
    assert len(api.calls("getUpdates")) == 1


def test_a_server_error_that_passes_on_the_second_try(api):
    api.fault("sendMessage", 502, "<html>Bad gateway</html>")
    assert make_bot(api).send(ALICE_CHAT, "x")


@pytest.mark.parametrize("body", ["<html>hello</html>", "[1]", '{"ok": "yes"}', "[" * 100000])
def test_an_answer_that_is_not_the_bot_api(api, body):
    api.fault("getMe", 200, body)
    with pytest.raises(BotError, match="not JSON of the Bot API"):
        make_bot(api).me()


def test_an_endless_answer_is_cut(api):
    api.fault("getMe", 200, "endless")
    with pytest.raises(BotError, match=r"too large|too long"):
        make_bot(api).me()


def test_a_redirect_is_not_followed(api):
    seen = []
    other = socket.create_server(("127.0.0.1", 0))
    other.settimeout(0.3)
    target = f"http://127.0.0.1:{other.getsockname()[1]}/x"
    api.fault("getMe", 302, "", headers={"Location": target})
    with other:
        with pytest.raises(BotError) as failed:
            make_bot(api).me()
        with pytest.raises(TimeoutError):
            seen.append(other.accept())
    assert failed.value.status == 302 and not seen


def test_the_proxy_of_the_environment_is_not_used(api, monkeypatch):
    for name in ("http_proxy", "HTTP_PROXY", "https_proxy", "ALL_PROXY"):
        monkeypatch.setenv(name, "http://127.0.0.1:9")
    for name in ("no_proxy", "NO_PROXY"):
        monkeypatch.delenv(name, raising=False)
    assert make_bot(api).me()["username"] == "orberad_demo_bot"


def test_the_token_is_in_no_error_log_or_repr(api, caplog):
    caplog.set_level(logging.DEBUG)
    bot = make_bot(api)
    dead = socket.create_server(("127.0.0.1", 0))
    port = dead.getsockname()[1]
    dead.close()
    seen = [repr(bot), str(bot)]
    api.fault("sendMessage", 400, {"ok": False, "description": f"bad /bot{api.token}/x"})
    api.fault("getMe", 500, f"oops {api.token}")
    for failing in (
        lambda: bot.send(ALICE_CHAT, "x"),
        bot.me,
        make_bot(api, url=f"http://127.0.0.1:{port}").me,
        lambda: make_bot(api, url=f"http://127.0.0.1:{port}").send(ALICE_CHAT, "x"),
    ):
        with pytest.raises(BotError) as failed:
            failing()
        error = failed.value
        assert error.__cause__ is None and (error.__suppress_context__ or not error.__context__)
        seen += [str(error), repr(error), error.description]
    text = "\n".join([*seen, caplog.text])
    assert api.token not in text and api.token.split(":")[1] not in text


def test_a_file_is_fetched_and_bounded(api):
    bot = make_bot(api)
    file_id = api.add_file(b"a line" * 100)
    assert bot.get_file(file_id) == b"a line" * 100
    with pytest.raises(BotError, match="too large"):
        bot.get_file(file_id, limit=10)
    with pytest.raises(BotError):
        bot.get_file("file_404")


@pytest.mark.parametrize("path", ["../../etc/x", "a?b=1", "a b", "/abs", "a/%2e%2e/b", ""])
def test_a_file_path_that_leaves_the_bots_files_is_not_asked_for(api, path):
    api.fault("getFile", 200, {"ok": True, "result": {"file_path": path}})
    with pytest.raises(BotError, match="no usable file path"):
        make_bot(api).get_file("file_1")
    assert not api.calls("file")


def test_updates_long_poll(api):
    bot = make_bot(api)
    later = threading.Timer(0.2, api.alice.says, ["hello"])
    later.start()
    begun = time.monotonic()
    (update,) = bot.updates(0, 5)
    assert update["message"]["text"] == "hello" and time.monotonic() - begun < 4
    assert bot.updates(update["update_id"] + 1, 0) == []
    later.join()
    assert json.loads(api.calls("getUpdates")[0]["fields"]["allowed_updates"]) == [
        "message",
        "callback_query",
    ]


def test_a_link_that_ends_while_a_message_waits_gets_nothing(api):
    clock, linked = Clock(), [True]
    bot = make_bot(api, clock, resolve=lambda link: link.chat if linked else None)
    bot.send(ALICE_CHAT, "one")
    rest = clock.sleep

    def sleep(seconds):
        rest(seconds)
        linked.clear()

    bot._sleep = sleep
    with pytest.raises(Unlinked):
        bot.send(ALICE_CHAT, "two")
    linked.append(True)
    api.fault("sendMessage", 429, {"ok": False, "parameters": {"retry_after": 9}})
    with pytest.raises(Unlinked):
        bot.send(BOB_CHAT, "three")
    assert [m["plain"] for m in api.alice.messages()] == ["one"] and not api.bob.messages()


@pytest.mark.parametrize("asked", ["1e999", "-1e999", "NaN", '"x"', "[]"])
def test_a_429_without_a_usable_number_waits_a_second(api, asked):
    clock = Clock()
    body = '{"ok": false, "parameters": {"retry_after": ASKED}}'.replace("ASKED", asked)
    api.fault("sendMessage", 429, body)
    assert make_bot(api, clock).send(ALICE_CHAT, "x")
    assert clock.slept == [1]


@pytest.mark.parametrize("result", [None, [], {"message_id": None}, "x"])
def test_a_sent_message_without_an_id_is_a_failure_with_a_name(api, result):
    api.fault("sendMessage", 200, {"ok": True, "result": result})
    with pytest.raises(BotError, match="no message id"):
        make_bot(api).send(ALICE_CHAT, "x")
