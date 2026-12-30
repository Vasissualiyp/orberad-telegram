"""The polling loop against the stand-in."""

import logging
import threading

import pytest

from fake_bot_api import BOT_ID
from fakes import Clock, Store
from orberad_telegram.botapi import Bot
from orberad_telegram.config import TokenError
from orberad_telegram.poll import Poller, locked
from orberad_telegram.status import Status


class Harness:
    def __init__(self, api, tmp_path, store=None):
        self.api, self.clock = api, Clock()
        self.store, self.state = store if store is not None else Store(), Store()
        self.status = Status(self.state, self.clock.now)
        self.status.persist = True
        self.got, self.ready = [], []
        self.poller = Poller(
            self.connect,
            lambda update, late: self.got.append((update.text or update.data, late)),
            status=self.status,
            store=self.store,
            lock=tmp_path / "poll.lock",
            ready=self.ready.append,
            monotonic=self.clock.now,
        )

    def connect(self):
        bot = Bot(self.api.token, self.api.url, resolve=lambda link: None)
        return bot, bot.me()

    def steps(self, n=1):
        return [self.poller.step() for _ in range(n)]

    @property
    def now_state(self):
        return self.status.snapshot()["state"]


@pytest.fixture
def h(api, tmp_path, monkeypatch):
    monkeypatch.setattr("orberad_telegram.poll.POLL_S", 0)
    return Harness(api, tmp_path)


def test_what_waited_is_backlog_and_what_comes_later_is_not(api, h):
    api.alice.says("while away")
    h.steps(2)
    api.alice.says("now")
    h.steps()
    assert h.got == [("while away", True), ("now", False)]
    assert h.now_state == "polling" and h.state.data["bot"] == "orberad_demo_bot"
    assert len(h.ready) == 1


def test_a_long_silence_makes_backlog_again(api, h):
    h.steps(2)
    h.clock.tick(61)
    api.alice.says("after the gap")
    h.steps()
    assert h.got == [("after the gap", True)]


def test_the_offset_is_stored_before_the_update_is_handled(api, h):
    seen = []
    h.poller.handle = lambda update, late: seen.append(h.store.data["offset"])
    uid = api.push({"message": api.alice.message("x")})
    h.steps()
    assert seen == [uid + 1] and h.store.data == {"bot": BOT_ID, "offset": uid + 1}


def test_a_handler_that_fails_does_not_repeat_the_update(api, h, caplog):
    def fail(update, late):
        h.got.append(update.text)
        raise RuntimeError("secret words " + "of an agent")

    h.poller.handle = fail
    api.alice.says("once")
    h.steps(3)
    assert h.got == ["once"] and "secret words of" not in caplog.text


def test_another_bot_starts_at_zero(api, tmp_path):
    h = Harness(api, tmp_path, Store({"bot": 5, "offset": 10**9}))
    h.steps()
    assert h.store.data["offset"] == 0
    same = Harness(api, tmp_path, Store({"bot": BOT_ID, "offset": 77}))
    same.steps()
    assert int(api.calls("getUpdates")[-1]["fields"]["offset"]) == 77


def test_group_messages_only_count(api, h):
    api.push({"message": {"chat": {"id": -5, "type": "group"}, "from": {"id": 5}}})
    h.steps()
    assert h.got == [] and h.status.snapshot()["ignored"] == 1


@pytest.mark.parametrize(
    "status, state, wait", [(409, "conflict", 60), (401, "bad_token", 300), (404, "bad_token", 300)]
)
def test_refusals_have_a_state_and_a_pause(api, h, status, state, wait):
    h.steps()
    api.fault("getUpdates", status)
    assert h.steps() == [wait] and h.now_state == state
    assert h.steps() == [0] and h.now_state == "polling"


def test_a_dead_service_backs_off_to_a_minute(api, h):
    h.steps()
    api.fault("getUpdates", 500, times=9)
    assert h.steps(9) == [1, 2, 4, 8, 16, 32, 60, 60, 60]
    assert h.now_state == "offline"
    assert h.steps() == [0]
    api.fault("getUpdates", 500)
    assert h.steps() == [1]


def test_429_waits_what_it_is_told(api, h):
    h.steps()
    api.fault("getUpdates", 429, {"ok": False, "parameters": {"retry_after": 30}})
    assert h.steps() == [30]


def test_no_token_says_why(api, h):
    def refuse():
        raise TokenError("the token file does not exist")

    h.poller.connect = refuse
    assert h.steps() == [30]
    assert h.now_state == "no_token" and "does not exist" in h.status.snapshot()["text"]
    assert not api.requests


def test_only_one_process_polls(api, h, tmp_path, monkeypatch):
    monkeypatch.setattr("orberad_telegram.poll.LOCK_EVERY_S", 0.05)
    stop = threading.Event()
    with locked(tmp_path / "poll.lock") as mine:
        assert mine
        h.status.persist = False
        thread = threading.Thread(target=h.poller.run, args=(stop,))
        thread.start()
        try:
            api.wait(lambda: h.now_state == "locked", 5)
            assert not api.requests and h.state.writes == 0
        finally:
            if h.now_state != "locked":
                stop.set()
    try:
        api.wait(lambda: api.calls("getUpdates"), 5)
    finally:
        stop.set()
        thread.join(12)
    assert not thread.is_alive()


def test_the_log_never_holds_the_token(api, h, caplog):
    caplog.set_level(logging.DEBUG)
    api.fault("getMe", 500, api.token)
    h.steps(2)
    assert api.token not in caplog.text + str(h.state.data)


def test_the_loop_stops_within_twelve_seconds(api, tmp_path):
    h = Harness(api, tmp_path)
    stop = threading.Event()
    thread = threading.Thread(target=h.poller.run, args=(stop,))
    thread.start()
    api.wait(lambda: len(api.calls("getUpdates")) >= 2)
    stop.set()
    thread.join(12)
    assert not thread.is_alive()


def test_forbidden_methods_are_in_no_source():
    import orberad_telegram

    root = orberad_telegram.__path__[0]
    from pathlib import Path

    for path in Path(root).rglob("*.py"):
        text = path.read_text()
        for word in ("deleteWebhook", "setWebhook", "logOut", '"close"'):
            assert word not in text, f"{word} in {path.name}"


@pytest.mark.parametrize("found", [[{"update_id": "x"}], [7, None], [{"update_id": 0}]])
def test_updates_that_lead_nowhere_do_not_spin(api, h, found):
    api.alice.says("first")
    h.steps(3)
    api.fault("getUpdates", 200, {"ok": True, "result": found}, times=2)
    assert h.steps(2) == [1, 2]
    assert h.steps() == [0]
