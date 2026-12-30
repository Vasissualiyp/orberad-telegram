"""Sections with a time to live, button tokens, callback dedupe, and the told messages."""

import threading

from agentctl_core.kernel.store import JsonStore

from actl_telegram.state import TOLD_MAX, Memory, Told
from fakes import Clock


def memory():
    clock = Clock()
    return Memory(clock.now), clock


def test_a_section_lives_for_its_time():
    m, clock = memory()
    m.set("d1", "attach", {"ref": "box1/linter"}, 1800)
    assert m.get("d1", "attach") == {"ref": "box1/linter"}
    clock.tick(1801)
    assert m.get("d1", "attach") is None


def test_touch_slides_and_pop_takes_once():
    m, clock = memory()
    m.set("d1", "attach", "linter", 100)
    clock.tick(90)
    assert m.touch("d1", "attach", 100)
    clock.tick(90)
    assert m.pop("d1", "attach") == "linter"
    assert m.pop("d1", "attach") is None and not m.touch("d1", "attach", 1)


def test_chats_are_apart_and_forget_takes_tokens():
    m, _ = memory()
    m.set("d1", "pending", 1, 60)
    token = m.new_token("go", "d1")
    m.bind(token, 5)
    assert m.get("d2", "pending") is None
    m.forget("d1")
    assert m.get("d1", "pending") is None and m.token(token, "d1", 5) is None


def test_concurrent_writes_are_all_kept():
    m, _ = memory()
    threads = [threading.Thread(target=m.set, args=("d1", f"s{i}", i, 60)) for i in range(16)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert [m.get("d1", f"s{i}") for i in range(16)] == list(range(16))


def test_a_token_works_only_in_its_chat_on_its_message():
    m, _ = memory()
    token = m.new_token("build", "d1", choice=2)
    assert len(token) == 16 and len(f"v1|t|{token}".encode()) <= 64
    assert m.token(token, "d1", 7) is None  # not bound to a message yet
    m.bind(token, 7)
    record = m.token(token, "d1", 7)
    assert record["verb"] == "build" and record["choice"] == 2 and not record["used"]
    for chat, mid in (("d2", 7), ("d1", 8), ("d1", 0)):
        assert m.token(token, chat, mid) is None
    assert m.token("nope", "d1", 7) is None


def test_a_token_is_used_once_and_expires():
    m, clock = memory()
    token = m.new_token("build", "d1")
    assert m.use(token) is True
    assert m.use(token) is False and m.use("nope") is False
    late = m.new_token("build", "d1")
    m.bind(late, 3)
    clock.tick(3601)
    assert m.token(late, "d1", 3) is None and not m.use(late)


def test_revoking_a_message_ends_its_tokens_only():
    m, _ = memory()
    here, there = m.new_token("a", "d1"), m.new_token("a", "d1")
    m.bind(here, 3)
    m.bind(there, 4)
    m.revoke("d1", 3)
    assert m.token(here, "d1", 3) is None and m.token(there, "d1", 4)


def test_callback_ids_are_remembered_for_an_hour():
    m, clock = memory()
    assert m.seen_callback("c1") is False
    assert m.seen_callback("c1") is True
    clock.tick(3601)
    assert m.seen_callback("c1") is False


def test_told_round_trips_keeps_the_newest_and_is_private(tmp_path):
    path = tmp_path / "told.json"
    told = Told(JsonStore(path))
    for mid in range(TOLD_MAX + 3):
        told.add("d1", mid, ref="box1/linter", since="t1", kind="done")
    told.add("d2", 1, ref="box2/parser", since="t2", kind="error")
    assert len(told.entries("d1")) == TOLD_MAX
    assert told.by_mid("d1", 0) is None
    assert told.by_mid("d1", TOLD_MAX)["ref"] == "box1/linter"
    assert path.stat().st_mode & 0o077 == 0
    told.forget("d1")
    assert told.entries("d1") == [] and told.entries("d2")


def test_a_broken_told_file_is_empty(tmp_path):
    path = tmp_path / "told.json"
    path.write_text("{not json")
    told = Told(JsonStore(path))
    assert told.entries("d1") == []
    told.add("d1", 1, ref="box1/linter", since="t1", kind="done")
    assert told.by_mid("d1", 1)
    path.write_text('{"v": 1, "rev": 1, "d1": [{"mid": "1"}, 7, {"ref": "x"}]}')
    assert told.entries("d1") == []


def test_what_has_expired_is_not_kept():
    m, clock = memory()
    for n in range(50):
        m.set("d1", f"s{n}", n, 60)
    clock.tick(61)
    m.set("d1", "new", 1, 60)
    assert len(m._sections) == 1
