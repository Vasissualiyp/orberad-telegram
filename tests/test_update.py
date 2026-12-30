"""Parsing updates, and who is dropped before anything looks at them."""

import pytest

from fake_bot_api import ALICE
from orberad_telegram.update import parse

PERSON = {"id": ALICE, "is_bot": False, "first_name": "Alice"}
PRIVATE = {"id": ALICE, "type": "private"}


def message(**extra):
    base = {
        "message_id": 41,
        "from": PERSON,
        "chat": PRIVATE,
        "date": 1900000000,
        "text": "hi there",
    }
    return {"update_id": 7, "message": {**base, **extra}}


def callback(data="v1|n|home", **extra):
    query = {
        "id": "cb-1",
        "from": PERSON,
        "message": {"message_id": 40, "chat": PRIVATE},
        "data": data,
    }
    return {"update_id": 8, "callback_query": {**query, **extra}}


def test_a_message():
    u = parse(message())
    assert (u.kind, u.text, u.user_id, u.update_id, u.message_id) == (
        "message",
        "hi there",
        ALICE,
        7,
        41,
    )
    assert u.image_file_ids == () and u.reply_to == 0 and not u.forwarded


def test_the_largest_photo_and_its_caption():
    sizes = [
        {"file_id": "small_1", "width": 10, "height": 10},
        {"file_id": "large-2", "width": 90, "height": 90},
    ]
    u = parse(message(text=None, caption="the jobs", photo=sizes))
    assert u.text == "the jobs" and u.image_file_ids == ("large-2",)


@pytest.mark.parametrize("file_id", ["bad id;x", "../up", "a" * 201, 7])
def test_a_photo_with_an_odd_id_is_left_out(file_id):
    photo = [{"file_id": file_id, "width": 1, "height": 1}]
    assert parse(message(photo=photo)).image_file_ids == ()


def test_reply_and_long_text():
    u = parse(message(text="x" * 20000, reply_to_message={"message_id": 30}))
    assert u.reply_to == 30 and len(u.text) == 8192


def test_a_callback():
    u = parse(callback())
    assert (u.kind, u.data, u.message_id, u.callback_id) == ("callback", "v1|n|home", 40, "cb-1")


@pytest.mark.parametrize(
    "change", [{"data": None}, {"id": ""}, {"message": None}, {"data": "x" * 65}]
)
def test_a_callback_that_lacks_something_is_dropped(change):
    assert parse(callback(**change)) is None


@pytest.mark.parametrize(
    "extra",
    [
        {"chat": {"id": -1002000000001, "type": "supergroup"}},
        {"chat": {"id": -42, "type": "group"}},
        {"chat": {"id": ALICE, "type": "group"}},
        {"chat": {"id": -1001, "type": "channel"}},
        {"chat": {"id": ALICE + 1, "type": "private"}},
        {"from": {"id": ALICE + 1, "is_bot": False}},
        {"from": {"id": ALICE, "is_bot": True}},
        {"from": {"id": ALICE}},
        {"sender_chat": {"id": -1001, "type": "channel"}},
        {"via_bot": {"id": 5, "is_bot": True}},
        {"from": None},
    ],
)
def test_only_a_person_in_their_private_chat(extra):
    assert parse(message(**extra)) is None


@pytest.mark.parametrize(
    "change",
    [
        {"message": {"message_id": 40, "chat": {"id": -42, "type": "group"}}},
        {"message": {"message_id": 40, "chat": {"id": ALICE + 1, "type": "private"}}},
        {"from": {"id": ALICE + 1, "is_bot": False}},
    ],
)
def test_a_tap_only_from_the_persons_own_chat(change):
    assert parse(callback(**change)) is None


@pytest.mark.parametrize("key", ["forward_origin", "forward_date", "forward_from"])
def test_forwarded_is_flagged(key):
    assert parse(message(**{key: 1})).forwarded


def test_garbage():
    for raw in (None, "x", {}, {"update_id": 1, "edited_message": {}}, {"message": "x"}):
        assert parse(raw) is None


def test_age_in_seconds():
    assert parse(message()).age(1900000300) == 300
    assert parse(callback()).age(1900000300) == 0
